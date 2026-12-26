"""#211: the owner manages Administrator accounts; Users & Roles can't, once an owner exists."""
import pytest
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine

models.Base.metadata.create_all(bind=engine)
client = TestClient(main.app)
KEY = "test-owner-console-key"
CONSOLE = {"X-Owner-Console": KEY}


def account(username, role):
    return models.User(username=username, hashed_password=get_password_hash("pw123456"), role=role, full_name=username,
                       permissions="['*']" if role == "Administrator" else "[]", status="Active", is_active=True)


@pytest.fixture(autouse=True)
def people(monkeypatch):
    monkeypatch.setenv("OWNER_CONSOLE_KEY", KEY)
    with SessionLocal() as db:
        db.query(models.UserSession).delete()
        db.query(models.AuditLog).delete()
        db.query(models.SystemSetting).delete()
        db.query(models.User).delete()
        db.add_all([account("owner", "System Owner"), account("boss", "Administrator"), account("clerk", "Employee")])
        db.commit()
    yield


def headers(username):
    extra = CONSOLE if username == "owner" else {}
    response = client.post("/auth/login", data={"username": username, "password": "pw123456"}, headers=extra)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}", **extra}


def audited(action):
    with SessionLocal() as db:
        return [row.target_id for row in db.query(models.AuditLog).filter(models.AuditLog.action == action)]


def admin_id(username):
    with SessionLocal() as db:
        return db.query(models.User).filter(models.User.username == username).one().id


def add(owner, username):
    return client.post("/owner/administrators", headers=owner, json={
        "full_name": f"New {username}", "username": username, "email": f"{username}@gmail.com", "password": "Strong-pass-91"})


def test_the_owner_lists_and_adds_administrators():
    owner = headers("owner")
    assert [row["username"] for row in client.get("/owner/administrators", headers=owner).json()] == ["boss"]
    added = add(owner, "second")
    assert added.status_code == 200 and added.json()["status"] == "Active"
    assert audited("OWNER_ADMIN_CREATED") == ["second"]
    assert add(owner, "second").status_code == 409
    assert client.post("/auth/login", data={"username": "second", "password": "Strong-pass-91"}).status_code == 200
    assert client.get("/owner/administrators", headers=headers("boss")).status_code == 403


def test_disable_signs_them_out_and_enable_lets_them_back():
    owner = headers("owner")
    add(owner, "second")
    boss = headers("boss")
    assert client.post(f"/owner/administrators/{admin_id('boss')}/disable", headers=owner).json()["status"] == "Disabled"
    assert client.get("/auth/me", headers=boss).status_code == 401
    assert client.post("/auth/login", data={"username": "boss", "password": "pw123456"}).status_code != 200
    assert client.post(f"/owner/administrators/{admin_id('boss')}/enable", headers=owner).json()["status"] == "Active"
    assert client.post("/auth/login", data={"username": "boss", "password": "pw123456"}).status_code == 200
    assert audited("OWNER_ADMIN_DISABLED") == ["boss"] and audited("OWNER_ADMIN_ENABLED") == ["boss"]


def test_the_last_active_administrator_cant_be_disabled():
    response = client.post(f"/owner/administrators/{admin_id('boss')}/disable", headers=headers("owner"))
    assert response.status_code == 400 and "last active Administrator" in response.json()["detail"]


def test_unlock_clears_the_lockout():
    for _ in range(5):
        client.post("/auth/login", data={"username": "boss", "password": "wrong"})
    owner = headers("owner")
    assert client.get("/owner/administrators", headers=owner).json()[0]["locked"] is True
    assert client.post(f"/owner/administrators/{admin_id('boss')}/unlock", headers=owner).json()["locked"] is False
    assert audited("ACCOUNT_UNLOCKED") == ["boss"]


def test_only_administrators_are_managed_here():
    assert client.post(f"/owner/administrators/{admin_id('clerk')}/disable", headers=headers("owner")).status_code == 404


def test_users_and_roles_cant_touch_administrators_once_an_owner_exists():
    owner = headers("owner")
    add(owner, "second")
    boss = headers("boss")
    second = admin_id("second")
    assert client.post(f"/auth/users/{second}/status", data={"status": "Inactive"}, headers=boss).status_code == 403
    assert client.delete(f"/auth/users/{second}", headers=boss).status_code == 403
    assert client.post(f"/auth/users/{second}/reset-password", headers=boss,
                       json={"new_password": "Other-pass-77", "confirm_password": "Other-pass-77"}).status_code == 403
    assert client.post("/auth/register", headers=boss, json={"username": "third", "password": "Strong-pass-91",
                       "full_name": "Third", "email": "third@gmail.com", "role": "Administrator"}).status_code == 403
    # Employees stay theirs
    assert client.post(f"/auth/users/{admin_id('clerk')}/status", data={"status": "Inactive"}, headers=boss).status_code == 200


def test_without_an_owner_users_and_roles_still_manages_administrators():
    with SessionLocal() as db:
        db.add(account("second", "Administrator"))
        db.query(models.User).filter(models.User.username == "owner").delete()
        db.commit()
    boss = headers("boss")
    assert client.post(f"/auth/users/{admin_id('second')}/status", data={"status": "Inactive"}, headers=boss).status_code == 200


def test_a_new_administrator_must_change_the_temporary_password_first():
    add(headers("owner"), "second")
    login = client.post("/auth/login", data={"username": "second", "password": "Strong-pass-91"})
    assert login.json()["change_password"] is True
    new = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/auth/me", headers=new).json()["change_password"] is True
    blocked = client.get("/documents", headers=new)
    assert blocked.status_code == 403 and "temporary password" in blocked.json()["detail"]
    changed = client.post("/auth/me/password", headers=new, json={
        "current_password": "Strong-pass-91", "new_password": "Brand-new-pass-77", "confirm_password": "Brand-new-pass-77"})
    assert changed.status_code == 200, changed.text
    assert client.get("/documents", headers=new).status_code != 403  # the same session now opens the rest
    assert client.post("/auth/login", data={"username": "second", "password": "Brand-new-pass-77"}).json()["change_password"] is False
    assert client.post("/auth/login", data={"username": "boss", "password": "pw123456"}).json()["change_password"] is False
