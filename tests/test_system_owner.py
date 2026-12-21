"""The System Owner role (#208): owners reach only their own account; Administrators can't see or manage owners."""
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


@pytest.fixture(autouse=True)
def people():
    with SessionLocal() as db:
        db.query(models.UserSession).delete()
        db.query(models.AuditLog).delete()
        db.query(models.SystemSetting).delete()
        db.query(models.User).delete()
        db.add_all([account("owner", "System Owner", "['*']"), account("boss", "Administrator", "['*']"),
                    account("clerk", "Employee", "['view_documents']")])
        db.commit()
    yield


def headers(username):
    response = client.post("/auth/login", data={"username": username, "password": "pw123456"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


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


def test_maintenance_mode_admits_owners_and_administrators_only():
    with SessionLocal() as db:
        db.add(models.SystemSetting(key="maintenance_mode", value="true"))
        db.commit()
    assert client.post("/auth/login", data={"username": "clerk", "password": "pw123456"}).status_code != 200
    assert client.get("/auth/me", headers=headers("owner")).status_code == 200
    assert client.get("/auth/me", headers=headers("boss")).status_code == 200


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
