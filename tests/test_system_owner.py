"""The System Owner role (#208) and its sign-in (#209): owners reach only their own account, only from the owner app
(which sends OWNER_CONSOLE_KEY); Administrators can't see or manage owners, and are told when one signs in."""
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import ensure_default_owner_account, get_current_owner, get_password_hash, user_has_permission
from Backends.backend.database import SessionLocal, engine

models.Base.metadata.create_all(bind=engine)
client = TestClient(main.app)


def account(username, role, permissions="[]"):
    return models.User(username=username, hashed_password=get_password_hash("pw123456"), role=role,
                       permissions=permissions, status="Active", is_active=True)


KEY = "test-owner-console-key"
CONSOLE = {"X-Owner-Console": KEY}


@pytest.fixture(autouse=True)
def people(monkeypatch):
    monkeypatch.setenv("OWNER_CONSOLE_KEY", KEY)
    with SessionLocal() as db:
        db.query(models.UserSession).delete()
        db.query(models.AuditLog).delete()
        db.query(models.SystemSetting).delete()
        db.query(models.User).delete()
        db.add_all([account("owner", "System Owner", "['*']"), account("boss", "Administrator", "['*']"),
                    account("clerk", "Employee", "['view_documents']")])
        db.commit()
    yield


def sign_in(username, extra=None):
    return client.post("/auth/login", data={"username": username, "password": "pw123456"}, headers=extra or {})


def headers(username):
    """Signed-in headers; an owner signs in, and keeps asking, through the owner app."""
    extra = CONSOLE if username == "owner" else {}
    response = sign_in(username, extra)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}", **extra}


def user_id(username):
    with SessionLocal() as db:
        return db.query(models.User).filter(models.User.username == username).one().id


def test_an_owner_reaches_their_own_account_and_nothing_else():
    owner = headers("owner")
    assert client.get("/auth/me", headers=owner).status_code == 200
    assert client.get("/auth/me/sessions", headers=owner).status_code == 200
    for path in ("/auth/users", "/documents/edit-options", "/notifications", "/system-health", "/system-settings"):
        response = client.get(path, headers=owner)
        assert response.status_code == 403, path
        assert response.json()["detail"] == "System Owners use the owner pages only.", path


def test_an_owner_has_no_office_permissions_even_with_a_star_saved():
    with SessionLocal() as db:
        owner = db.query(models.User).filter(models.User.username == "owner").one()
        assert not user_has_permission(owner, "view_documents")
        assert get_current_owner(owner) is owner
        with pytest.raises(HTTPException):
            get_current_owner(db.query(models.User).filter(models.User.username == "boss").one())


def test_administrators_cannot_see_or_manage_owner_accounts():
    boss = headers("boss")
    owner_session = headers("owner")
    listed = {user["username"] for user in client.get("/auth/users", headers=boss).json()}
    assert listed == {"boss", "clerk"}
    target = user_id("owner")
    assert client.post(f"/auth/users/{target}/status", data={"status": "Inactive"}, headers=boss).status_code == 404
    assert client.post(f"/auth/users/{target}/unlock", headers=boss).status_code == 404
    assert client.delete(f"/auth/users/{target}", headers=boss).status_code == 404
    sessions = client.get("/auth/sessions", headers=boss).json()
    assert "owner" not in {session["username"] for session in sessions}
    with SessionLocal() as db:
        session_id = db.query(models.UserSession).join(models.User).filter(models.User.username == "owner").first().session_id
    assert client.post(f"/auth/sessions/{session_id}/revoke", headers=boss).status_code == 404
    assert client.get("/auth/me", headers=owner_session).status_code == 200  # still signed in


def test_users_and_roles_never_offers_the_owner_role():
    roles = {role["name"] for role in client.get("/auth/roles", headers=headers("boss")).json()}
    assert "System Owner" not in roles


def test_maintenance_mode_admits_only_owners_once_one_exists():
    with SessionLocal() as db:
        db.add(models.SystemSetting(key="maintenance_mode", value="true"))
        db.commit()
    assert client.post("/auth/login", data={"username": "clerk", "password": "pw123456"}).status_code != 200
    assert client.get("/auth/me", headers=headers("owner")).status_code == 200
    assert sign_in("boss").status_code == 401  # #210: the owner has the switch now (see test_owner_status.py)


def test_the_first_owner_comes_from_the_environment_once(monkeypatch):
    with SessionLocal() as db:
        db.query(models.User).filter(models.User.username == "owner").delete()
        db.commit()
    monkeypatch.setenv("INITIAL_OWNER_USERNAME", "firstowner")
    monkeypatch.setenv("INITIAL_OWNER_PASSWORD", "long-enough-pw")
    ensure_default_owner_account()
    ensure_default_owner_account()  # an active owner exists now: nothing more is created
    with SessionLocal() as db:
        owners = db.query(models.User).filter(models.User.role == "System Owner").all()
        assert [owner.username for owner in owners] == ["firstowner"]
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "INITIAL_OWNER_CREATED").count() == 1


def test_owners_sign_in_only_through_the_owner_app():
    assert sign_in("owner").json()["detail"] == "System Owners sign in on the owner page."
    assert sign_in("owner", {"X-Owner-Console": "a guess"}).json()["detail"] == "System Owners sign in on the owner page."
    assert sign_in("owner", CONSOLE).status_code == 200


def test_the_owner_app_signs_in_owners_only():
    for username in ("boss", "clerk"):
        response = sign_in(username, CONSOLE)
        assert response.status_code == 403
        assert response.json()["detail"] == "This sign-in is for System Owners only."
    assert sign_in("boss").status_code == 200  # the staff login is unchanged


def test_without_a_key_on_this_pc_nobody_signs_in_as_an_owner(monkeypatch):
    monkeypatch.setenv("OWNER_CONSOLE_KEY", "")
    assert sign_in("owner", {"X-Owner-Console": ""}).status_code == 403


def test_an_owner_token_is_useless_without_the_owner_app():
    owner = headers("owner")
    token_only = {"Authorization": owner["Authorization"]}
    assert client.get("/auth/me", headers=owner).status_code == 200
    assert client.get("/auth/me", headers=token_only).json()["detail"] == "System Owners use the owner pages only."
    refresh = sign_in("owner", CONSOLE).json()["refresh_token"]
    assert client.post("/auth/refresh", data={"refresh_token": refresh}).status_code == 403
    assert client.post("/auth/refresh", data={"refresh_token": refresh}, headers=CONSOLE).status_code == 200


def test_administrators_are_told_when_an_owner_signs_in():
    headers("owner")
    titles = [item["title"] for item in client.get("/notifications", headers=headers("boss")).json()["items"]]
    assert "A System Owner signed in" in titles
    clerk_titles = [item["title"] for item in client.get("/notifications", headers=headers("clerk")).json()["items"]]
    assert "A System Owner signed in" not in clerk_titles
