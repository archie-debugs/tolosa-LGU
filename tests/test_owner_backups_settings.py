"""#212: the owner's Backups screen and technical settings; Administrators lose those settings once an owner exists."""
import sqlite3

import pytest
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import backups, models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine
from Backends.backend.routes import owner as owner_routes

models.Base.metadata.create_all(bind=engine)
client = TestClient(main.app)
KEY = "test-owner-console-key"
CONSOLE = {"X-Owner-Console": KEY}


def account(username, role):
    return models.User(username=username, hashed_password=get_password_hash("pw123456"), role=role,
                       permissions="['*']" if role == "Administrator" else "[]", status="Active", is_active=True)


@pytest.fixture(autouse=True)
def people(monkeypatch, tmp_path):
    monkeypatch.setenv("OWNER_CONSOLE_KEY", KEY)
    database = tmp_path / "copy_me.db"
    sqlite3.connect(database).close()
    storage = tmp_path / "storage"
    storage.mkdir()
    (storage / "a.pdf").write_bytes(b"%PDF")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.setattr(owner_routes, "UPLOAD_DIR", str(storage))
    monkeypatch.setattr(backups, "BACKUP_DIR", tmp_path / "backups")
    monkeypatch.setattr(backups, "BACKUP_MIRROR_DIR", tmp_path / "mirror")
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


def test_back_up_now_shows_in_the_list_with_its_mirror_status():
    owner = headers("owner")
    assert client.get("/owner/backups", headers=owner).json()["backups"] == []
    made = client.post("/owner/backups", headers=owner)
    assert made.status_code == 200, made.text
    assert made.json()["kind"] == "manual" and made.json()["mirrored"] is True
    listed = client.get("/owner/backups", headers=owner).json()["backups"]
    assert [(row["name"], row["kind"], row["mirrored"], row["storage_files"]) for row in listed] == [
        (made.json()["name"], "manual", True, 1)]
    with SessionLocal() as db:
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "OWNER_BACKUP_CREATED").count() == 1
    assert client.get("/owner/backups", headers=headers("boss")).status_code == 403


def test_a_failed_backup_is_reported_and_logged(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    answer = client.post("/owner/backups", headers=headers("owner"))
    assert answer.status_code == 500 and "DATABASE_URL" in answer.json()["detail"]
    with SessionLocal() as db:
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "OWNER_BACKUP_FAILED").count() == 1


def test_the_owner_sets_the_technical_settings_and_administrators_cant():
    owner, boss = headers("owner"), headers("boss")
    saved = client.put("/owner/settings", headers=owner, json={"session_timeout_minutes": 30, "allowed_file_types": ["jpg"],
                                                              "retention_months": {"Letter Request": 24}})
    assert saved.status_code == 200, saved.text
    assert saved.json()["session_timeout_minutes"] == 30 and saved.json()["allowed_file_types"] == ["jpg", "pdf"]
    assert saved.json()["retention_months"]["Letter Request"] == 24
    assert client.put("/owner/settings", headers=owner, json={"system_name": "x"}).status_code == 400
    assert client.put("/owner/settings", headers=owner, json={"upload_max_size_mb": 500}).status_code == 400

    client.put("/system-settings", headers=boss, json={"settings": {"session_timeout_minutes": 99, "system_name": "Renamed"}})
    settings = client.get("/system-settings", headers=boss).json()["settings"]
    assert settings["session_timeout_minutes"] == 30 and settings["system_name"] == "Renamed"
    assert client.get("/owner/settings", headers=boss).status_code == 403


def test_restore_needs_restore_typed_and_a_listed_backup():
    owner = headers("owner")
    name = client.post("/owner/backups", headers=owner).json()["name"]
    assert client.post(f"/owner/backups/{name}/restore", json={"confirm": "restore"}, headers=owner).status_code == 400
    assert client.post("/owner/backups/..%5Cx/restore", json={"confirm": "RESTORE"}, headers=owner).status_code == 404
    assert client.post(f"/owner/backups/{name}/restore", json={"confirm": "RESTORE"}, headers=headers("boss")).status_code == 403


def test_restore_backs_up_first_and_leaves_maintenance_on(monkeypatch):
    migrated = []
    monkeypatch.setattr(owner_routes, "run_database_migrations", lambda: migrated.append(True))
    owner = headers("owner")
    name = client.post("/owner/backups", headers=owner).json()["name"]
    done = client.post(f"/owner/backups/{name}/restore", json={"confirm": "RESTORE"}, headers=owner)
    assert done.status_code == 200, done.text
    assert done.json()["safety_backup"].endswith("_before_restore") and migrated == [True]
    kinds = {row["name"]: row["kind"] for row in client.get("/owner/backups", headers=owner).json()["backups"]}
    listed = client.get("/owner/backups", headers=owner).json()["backups"]
    safety = next(row for row in listed if row["name"] == done.json()["safety_backup"])
    assert safety["mirrored"] is True
    assert [row["created_at"] for row in listed] == sorted((row["created_at"] for row in listed), reverse=True)  # newest first
    assert kinds[done.json()["safety_backup"]] == "before_restore"
    with SessionLocal() as db:
        assert db.query(models.AuditLog).filter(models.AuditLog.action == "OWNER_RESTORED").count() == 1
        row = db.query(models.SystemSetting).filter(models.SystemSetting.key == "maintenance_mode").one()
        assert row.value == "true"
