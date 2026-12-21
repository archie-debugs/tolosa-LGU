"""#210: owner status and switches; Administrators keep the switches only while no owner exists."""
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
        db.add_all([account("owner", "System Owner"), account("boss", "Administrator"), account("clerk", "Employee")])
        db.commit()
    yield


def headers(username):
    extra = CONSOLE if username == "owner" else {}
    response = client.post("/auth/login", data={"username": username, "password": "pw123456"}, headers=extra)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}", **extra}


def remove_owner():
    with SessionLocal() as db:
        db.query(models.User).filter(models.User.username == "owner").delete()
        db.commit()


def test_the_owner_sees_the_status_with_google_and_the_portal():
    report = client.get("/owner/status", headers=headers("owner")).json()
    assert {"database", "storage", "backup", "audit", "google_sign_in", "public_portal"} <= set(report["components"])
    assert report["maintenance_mode"] is False and report["public_portal_enabled"] is True
    assert client.get("/owner/status", headers=headers("boss")).status_code == 403


def test_the_owner_turns_maintenance_on_and_only_owners_get_in():
    owner = headers("owner")
    boss = headers("boss")
    report = client.put("/owner/switches", json={"maintenance_mode": True}, headers=owner).json()
    assert report["maintenance_mode"] is True
    assert client.get("/auth/me", headers=boss).status_code == 401  # signed out at the next click
    assert client.post("/auth/login", data={"username": "boss", "password": "pw123456"}).status_code != 200
    assert client.get("/owner/status", headers=owner).status_code == 200
    with SessionLocal() as db:
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "OWNER_SWITCH_CHANGED").count() == 1


def test_administrators_cant_change_the_switches_once_an_owner_exists():
    boss = headers("boss")
    answer = client.get("/system-settings", headers=boss).json()
    assert answer["switches_with_owner"] is True
    client.put("/system-settings", json={"settings": {"maintenance_mode": True, "public_portal_enabled": False,
                                                      "system_name": "Renamed"}}, headers=boss)
    settings = client.get("/system-settings", headers=boss).json()["settings"]
    assert settings["maintenance_mode"] is False and settings["public_portal_enabled"] is True
    assert settings["system_name"] == "Renamed"  # the rest still saves


def test_without_an_owner_administrators_keep_the_switches_and_maintenance_access():
    remove_owner()
    boss = headers("boss")
    assert client.get("/system-settings", headers=boss).json()["switches_with_owner"] is False
    client.put("/system-settings", json={"settings": {"maintenance_mode": True}}, headers=boss)
    assert client.get("/system-settings", headers=boss).json()["settings"]["maintenance_mode"] is True
    assert client.get("/auth/me", headers=boss).status_code == 200  # nobody is left unable to turn it off
    assert client.post("/auth/login", data={"username": "clerk", "password": "pw123456"}).status_code != 200
