"""Logins are confirmed with Google: an account first verifies its Gmail (and is signed out), then every
later login is the password and Continue with Google."""

from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine
from Backends.SBmem_backend.main import app as sb_member_app
from tests.test_profile_email_settings import google_answers, google_env

models.Base.metadata.create_all(bind=engine)


@pytest.fixture
def client():
    with SessionLocal() as db:
        for table in reversed(models.Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.add_all([
            models.User(username="admin", hashed_password=get_password_hash("pw123"), role="Super Administrator",
                        permissions="['*']", status="Active", is_active=True),
            models.User(username="clerk", hashed_password=get_password_hash("pw123"), role="Employee",
                        permissions="['view_documents']", status="Active", is_active=True),
            models.User(username="member", hashed_password=get_password_hash("pw123"), role="SB Member",
                        permissions="['view_documents']", status="Active", is_active=True),
        ])
        db.commit()
    return TestClient(main.app)


@pytest.fixture(autouse=True)
def required(monkeypatch):
    monkeypatch.setenv("REQUIRE_TWO_STEP", "1")
    monkeypatch.delenv("TWO_STEP_EXEMPT_USERS", raising=False)
    google_env(monkeypatch)


def login(client, username="admin", password="pw123"):
    return client.post("/auth/login", data={"username": username, "password": password})


def bearer(response):
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def audit_actions(username):
    with SessionLocal() as db:
        return [row.action for row in db.query(models.AuditLog).filter_by(target_id=username).order_by(models.AuditLog.id)]


def give_email(username, email="clerk@gmail.com", verified=True):
    with SessionLocal() as db:
        db.query(models.User).filter_by(username=username).update(
            {"email": email, "email_verified_at": datetime.now(timezone.utc) if verified else None})
        db.commit()


def come_back_from_google(client, google_url, monkeypatch, email):
    google_answers(monkeypatch, email=email)
    state = parse_qs(urlparse(google_url).query)["state"][0]
    return client.get("/auth/google/callback", params={"code": "abc", "state": state})


def test_a_verified_gmail_continues_with_google_and_gets_one_session(client, monkeypatch):
    give_email("clerk")
    asked = login(client, username="clerk")
    assert asked.status_code == 401 and asked.headers["X-Two-Step"] == "google"
    detail = asked.json()["detail"]
    assert parse_qs(urlparse(detail["google_url"]).query)["login_hint"] == ["clerk@gmail.com"]
    assert "access_token" not in asked.json()

    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 409  # not yet
    page = come_back_from_google(client, detail["google_url"], monkeypatch, "Clerk@gmail.com")
    assert "You're signed in" in page.text

    done = client.post("/auth/login/google", json={"ticket": detail["ticket"]})
    assert done.status_code == 200 and done.json()["access_token"] and not done.json()["verify_gmail"]
    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 400  # one use
    assert "GOOGLE_SECOND_STEP" in audit_actions("clerk")


def test_another_google_account_is_refused_and_counts_as_a_failed_login(client, monkeypatch):
    give_email("clerk")
    detail = login(client, username="clerk").json()["detail"]

    page = come_back_from_google(client, detail["google_url"], monkeypatch, "someone@gmail.com")

    assert "Not signed in" in page.text and "staff" not in page.text
    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 409
    assert "FAILED_LOGIN" in audit_actions("clerk")


def test_an_expired_or_unknown_ticket_gives_no_session(client, monkeypatch):
    give_email("clerk")
    detail = login(client, username="clerk").json()["detail"]
    come_back_from_google(client, detail["google_url"], monkeypatch, "clerk@gmail.com")
    with SessionLocal() as db:
        db.query(models.LoginTicket).update({"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)})
        db.commit()

    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 400
    assert client.post("/auth/login/google", json={"ticket": "made-up"}).status_code == 400


def test_without_a_verified_gmail_the_login_can_only_verify_it_then_is_signed_out(client, monkeypatch):
    first = login(client)  # no email at all
    assert first.json()["verify_gmail"] is True
    headers = bearer(first)

    assert client.get("/documents", headers=headers).status_code == 403
    assert client.get("/auth/users", headers=headers).json()["detail"] == "Verify your Gmail first, then log in again."
    me = client.get("/auth/me", headers=headers).json()
    assert me["verify_gmail"] is True and not me["email_verified"]
    assert client.post("/auth/me/email/google", headers=headers).status_code == 400  # no Gmail yet

    saved = client.put("/auth/me", headers=headers, json={"full_name": "Admin", "email": "admin@gmail.com"})
    assert saved.status_code == 200, saved.text
    url = client.post("/auth/me/email/google", headers=headers).json()["url"]
    page = come_back_from_google(client, url, monkeypatch, "admin@gmail.com")

    assert "log in again" in page.text
    assert client.get("/auth/me", headers=headers).status_code == 401  # signed out
    again = login(client)
    assert again.status_code == 401 and again.headers["X-Two-Step"] == "google"
    assert "EMAIL_VERIFIED" in audit_actions(str(me["id"]))


def test_an_sb_member_verifies_first_and_cannot_open_documents_until_then(client, monkeypatch):
    headers = bearer(login(client, username="member"))
    member_client = TestClient(sb_member_app)
    assert member_client.get("/me", headers=headers).status_code == 403
    assert client.get("/auth/me", headers=headers).json()["verify_gmail"] is True

    give_email("member", "member@gmail.com")
    assert login(client, username="member").headers["X-Two-Step"] == "google"


def test_the_authenticator_is_gone(client):
    headers = bearer(login(client, username="clerk"))
    for path in ("/auth/two-step/setup", "/auth/two-step/enable", "/auth/two-step/disable"):
        assert client.post(path, headers=headers).status_code in (404, 405)
    assert "two_step_enabled" not in client.get("/auth/me", headers=headers).json()


def test_no_google_step_when_it_is_turned_off_exempt_or_google_is_not_set_up(client, monkeypatch):
    monkeypatch.setenv("TWO_STEP_EXEMPT_USERS", "someone, ADMIN")
    assert login(client).json()["verify_gmail"] is False
    monkeypatch.delenv("TWO_STEP_EXEMPT_USERS")
    monkeypatch.setenv("REQUIRE_TWO_STEP", "0")
    give_email("admin", "admin@gmail.com")
    assert login(client).status_code == 200
    monkeypatch.setenv("REQUIRE_TWO_STEP", "1")
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    plain = login(client, username="clerk")
    assert plain.status_code == 200 and plain.json()["verify_gmail"] is False
