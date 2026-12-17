import os
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from Backends.backend import models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine
from Backends.backend.main import app


os.environ.setdefault("JWT_SECRET_KEY", "test-secret-key")
os.environ.setdefault("DATABASE_URL", "sqlite:///./test_audit_logs_pagination.sqlite")


models.Base.metadata.create_all(bind=engine)


def seed_data():
    db = SessionLocal()
    try:
        # Every table, children first: rows other tests left can point at these users (PostgreSQL enforces that).
        for table in reversed(models.Base.metadata.sorted_tables):
            db.execute(table.delete())

        admin = models.User(
            username="adminuser",
            hashed_password=get_password_hash("adminpass"),
            role="Super Administrator",
            permissions="['*']",
            status="Active",
            is_active=True,
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)

        now = datetime.utcnow()
        for idx in range(5):
            created = now - timedelta(days=idx)
            db.add(
                models.AuditLog(
                    actor="alice" if idx % 2 == 0 else "bob",
                    action="DOCUMENT_CREATE" if idx % 2 == 0 else "DOCUMENT_UPDATE",
                    target_type="Documents" if idx % 2 == 0 else "Archives",
                    target_id=f"DOC-{100 + idx}",
                    details=f"Document {idx} processed for audit logs.",
                    created_at=created,
                )
            )
        db.commit()
    finally:
        db.close()


def test_audit_logs_support_pagination_and_summary_data():
    seed_data()
    client = TestClient(app)

    login = client.post("/auth/login", data={"username": "adminuser", "password": "adminpass"})
    assert login.status_code == 200, login.text
    token = login.json()["access_token"]

    response = client.get(
        "/audit/logs",
        headers={"Authorization": f"Bearer {token}"},
        params={"page": 1, "limit": 2, "search": "DOC", "date_range": "all_time"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["page"] == 1
    assert payload["limit"] == 2
    assert payload["total"] >= 3
    assert payload["pages"] >= 1
    assert len(payload["items"]) <= 2
    assert "summary" in payload
    assert "filters" in payload
    assert "items" in payload


def sign_in(client, username="adminuser", password="adminpass"):
    login = client.post("/auth/login", data={"username": username, "password": password})
    assert login.status_code == 200, login.text
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def test_export_link_downloads_the_filtered_log_as_csv():
    from urllib.parse import urlsplit

    seed_data()
    client = TestClient(app)
    db = SessionLocal()
    db.add(models.AuditLog(actor="alice", action="LOGIN_FAILED", target_type="Auth", details="Wrong password.",
                           created_at=datetime.utcnow() - timedelta(days=60)))
    db.commit()
    db.close()
    headers = sign_in(client)

    link = client.post("/audit/logs/export/link", headers=headers, json={"user": "alice", "date_range": "last_30_days"})
    assert link.status_code == 200, link.text
    url = urlsplit(link.json()["url"])
    assert url.path == "/audit/logs/export/file"

    # The browser opens the link without the app's sign-in; it gets only what the screen's filters show.
    download = TestClient(app).get(f"{url.path}?{url.query}")
    assert download.status_code == 200, download.text
    assert "audit_logs.csv" in download.headers["content-disposition"]
    rows = download.text.strip().splitlines()
    assert rows[0].startswith("id,created_at,actor,action")
    assert len(rows) == 1 + 3 and all(",alice," in row for row in rows[1:])  # alice's 3 recent entries, not the 60-day-old one

    failed = client.post("/audit/logs/export/link", headers=headers, json={"status": "Failed", "date_range": "all_time"}).json()["url"]
    failed_rows = TestClient(app).get(urlsplit(failed).path + "?" + urlsplit(failed).query).text.strip().splitlines()
    assert len(failed_rows) == 2 and "LOGIN_FAILED" in failed_rows[1]


def test_export_needs_the_export_permission_and_its_own_kind_of_link():
    from Backends.backend.auth_jwt import create_download_token

    seed_data()
    db = SessionLocal()
    db.add(models.User(username="viewer", hashed_password=get_password_hash("viewerpass"), role="Employee",
                       permissions="['view_audit_logs']", status="Active", is_active=True))
    db.commit()
    db.close()
    client = TestClient(app)

    assert client.post("/audit/logs/export/link", headers=sign_in(client, "viewer", "viewerpass"), json={}).status_code == 403
    stolen = create_download_token({"sub": "viewer", "audit_export": {}})
    assert client.get("/audit/logs/export/file", params={"download_token": stolen}).status_code == 403
    other = create_download_token({"sub": "adminuser", "print_list": {"year": 2026}})
    assert client.get("/audit/logs/export/file", params={"download_token": other}).status_code == 403
