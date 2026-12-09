from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import pytest

from Backends.backend import models
from Backends.backend.database import SessionLocal
from tests.test_profile_email_settings import google_answers, google_env
from tests.test_two_step_login import audit_actions, client, clock, login, now_code  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def required(monkeypatch):
    monkeypatch.setenv("REQUIRE_TWO_STEP", "1")
    monkeypatch.delenv("TWO_STEP_EXEMPT_USERS", raising=False)
    google_env(monkeypatch)


def give_email(username, email="clerk@gmail.com"):
    with SessionLocal() as db:
        db.query(models.User).filter_by(username=username).update({"email": email})
        db.commit()


def google_step(client, username="clerk"):
    asked = login(client, username=username)
    assert asked.status_code == 401, asked.text
    return asked


def come_back_from_google(client, google_url, monkeypatch, email):
    google_answers(monkeypatch, email=email)
    state = parse_qs(urlparse(google_url).query)["state"][0]
    return client.get("/auth/google/callback", params={"code": "abc", "state": state})


def test_an_employee_with_a_gmail_continues_with_google_and_gets_one_session(client, monkeypatch):
    give_email("clerk")
    asked = google_step(client)
    assert asked.headers["X-Two-Step"] == "google"
    detail = asked.json()["detail"]
    assert parse_qs(urlparse(detail["google_url"]).query)["login_hint"] == ["clerk@gmail.com"]

    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 409  # not yet
    page = come_back_from_google(client, detail["google_url"], monkeypatch, "Clerk@gmail.com")
    assert "You're signed in" in page.text

    done = client.post("/auth/login/google", json={"ticket": detail["ticket"]})
    assert done.status_code == 200 and done.json()["access_token"]
    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 400  # one use
    with SessionLocal() as db:
        assert db.query(models.User).filter_by(username="clerk").one().email_verified_at is not None
    assert "GOOGLE_SECOND_STEP" in audit_actions("clerk")


def test_another_google_account_is_refused_and_counts_as_a_failed_login(client, monkeypatch):
    give_email("clerk")
    detail = google_step(client).json()["detail"]

    page = come_back_from_google(client, detail["google_url"], monkeypatch, "someone@gmail.com")

    assert "Not signed in" in page.text
    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 409
    assert "FAILED_LOGIN" in audit_actions("clerk")


def test_an_expired_or_unknown_ticket_gives_no_session(client, monkeypatch):
    give_email("clerk")
    detail = google_step(client).json()["detail"]
    come_back_from_google(client, detail["google_url"], monkeypatch, "clerk@gmail.com")
    with SessionLocal() as db:
        db.query(models.LoginTicket).update({"expires_at": datetime.now(timezone.utc) - timedelta(minutes=1)})
        db.commit()

    assert client.post("/auth/login/google", json={"ticket": detail["ticket"]}).status_code == 400
    assert client.post("/auth/login/google", json={"ticket": "made-up"}).status_code == 400


def test_without_a_real_email_the_authenticator_setup_is_the_way_in(client):
    assert google_step(client).headers["X-Two-Step"] == "setup"


def test_with_the_authenticator_on_the_code_comes_first_and_google_is_offered_too(client, clock, monkeypatch):
    secret = google_step(client).json()["detail"]["secret"]
    assert login(client, username="clerk", code=now_code(secret)).status_code == 200
    clock()
    give_email("clerk")

    asked = google_step(client)
    assert asked.headers["X-Two-Step"] == "required"
    assert asked.json()["detail"]["message"].startswith("Enter the 6-digit code")
    assert asked.json()["detail"]["google_url"]
    assert login(client, username="clerk", code=now_code(secret)).status_code == 200
