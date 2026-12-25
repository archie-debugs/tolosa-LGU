"""#214: the owner log lists every owner action; Administrators read it in Audit Logs."""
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
    return models.User(username=username, hashed_password=get_password_hash("pw123456"), role=role,
                       permissions="['*']" if role == "Administrator" else "[]", status="Active", is_active=True)


@pytest.fixture(autouse=True)
def people(monkeypatch):
    monkeypatch.setenv("OWNER_CONSOLE_KEY", KEY)
    with SessionLocal() as db:
        db.query(models.UserSession).delete()
        db.query(models.AuditLog).delete()
        db.query(models.SystemSetting).delete()
        db.query(models.User).delete()
        db.add_all([account("owner", "System Owner"), account("boss", "Administrator")])
        db.commit()
    yield


def headers(username):
    extra = CONSOLE if username == "owner" else {}
    response = client.post("/auth/login", data={"username": username, "password": "pw123456"}, headers=extra)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}", **extra}


def test_every_owner_action_is_in_the_owner_log_and_administrators_can_read_it():
    owner, boss = headers("owner"), headers("boss")
    client.put("/owner/switches", json={"public_portal_enabled": False}, headers=owner)
    client.post("/owner/administrators", headers=owner, json={"full_name": "New Admin", "username": "newadmin",
                                                              "email": "new.admin@gmail.com", "password": "Str0ng!pass9"})
    client.put("/owner/settings", json={"session_timeout_minutes": 30}, headers=owner)
    client.put("/system-settings", json={"settings": {"system_name": "Renamed"}}, headers=boss)  # not an owner action

    log = client.get("/owner/log", params={"date_range": "all_time"}, headers=owner).json()
    actions = [item["action"] for item in log["items"]]
    assert {"OWNER_LOGIN", "OWNER_SWITCH_CHANGED", "OWNER_ADMIN_CREATED", "OWNER_SETTING_CHANGED"} <= set(actions)
    assert all(item["actor"] == "owner" for item in log["items"]) and all(item["created_at"] for item in log["items"])
    assert set(log["actions"]) == set(actions)
    only = client.get("/owner/log", params={"date_range": "all_time", "action": "OWNER_LOGIN"}, headers=owner).json()
    assert [item["action"] for item in only["items"]] == ["OWNER_LOGIN"]

    staff = client.get("/audit/logs", params={"date_range": "all_time", "owner_actions": "true", "limit": 100}, headers=boss).json()
    assert sorted(item["action"] for item in staff["items"]) == sorted(actions)
    assert client.get("/owner/log", headers=boss).status_code == 403
