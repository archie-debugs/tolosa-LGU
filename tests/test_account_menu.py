import pytest
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import get_password_hash, verify_password
from Backends.backend.database import SessionLocal, engine

models.Base.metadata.create_all(bind=engine)


@pytest.fixture
def client():
    with SessionLocal() as db:
        for table in reversed(models.Base.metadata.sorted_tables):
            db.execute(table.delete())
        treasury = models.Office(name="Treasury Office", office_code="TRE")
        db.add(treasury)
        db.flush()
        db.add_all([
            models.User(username="ana", full_name="Ana Bautista", email="ana@example.com",
                        hashed_password=get_password_hash("pw123456"), role="Employee",
                        permissions="['view_documents']", status="Active", is_active=True, office_id=treasury.id),
            models.User(username="admin", hashed_password=get_password_hash("pw123456"), role="Super Administrator",
                        permissions="['*']", status="Active", is_active=True),
        ])
        db.commit()
    return TestClient(main.app)


def login(client, username="ana", password="pw123456"):
    return client.post("/auth/login", data={"username": username, "password": password})


def headers_for(client, username="ana", password="pw123456"):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def change_password(client, headers, current="pw123456", new="newpass99", confirm=None):
    return client.post("/auth/me/password", headers=headers, json={
        "current_password": current, "new_password": new, "confirm_password": new if confirm is None else confirm,
    })


def test_me_returns_the_signed_in_account_with_its_office(client):
    response = client.get("/auth/me", headers=headers_for(client))

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["username"] == "ana"
    assert body["full_name"] == "Ana Bautista"
    assert body["email"] == "ana@example.com"
    assert body["role"] == "Employee"
    assert body["office"] == "Treasury Office"
    assert body["status"] == "Active"
    assert "hashed_password" not in body


def test_me_without_an_office_or_full_name(client):
    body = client.get("/auth/me", headers=headers_for(client, "admin")).json()

    assert body["office"] is None
    assert body["full_name"] is None
    assert body["role"] == "Super Administrator"


def test_me_requires_a_signed_in_user(client):
    assert client.get("/auth/me").status_code == 401


def test_change_password_replaces_the_password_and_audits_without_plaintext(client):
    response = change_password(client, headers_for(client))

    assert response.status_code == 200, response.text
    assert "newpass99" not in response.text
    assert login(client).status_code == 401
    assert login(client, password="newpass99").status_code == 200
    with SessionLocal() as db:
        user = db.query(models.User).filter_by(username="ana").one()
        assert verify_password("newpass99", user.hashed_password)
        audit = db.query(models.AuditLog).filter_by(action="PASSWORD_CHANGED").one()
        assert audit.actor == "ana"
        assert "newpass99" not in (audit.details or "") and "pw123456" not in (audit.details or "")


def test_change_password_rejects_a_wrong_current_password(client):
    response = change_password(client, headers_for(client), current="not-it")

    assert response.status_code == 400
    assert response.json()["detail"] == "Your current password is incorrect."
    assert login(client).status_code == 200


@pytest.mark.parametrize("new, confirm, message", [
    ("newpass99", "different", "The new passwords do not match."),
    ("short", "short", "Password must be at least 8 characters long"),
    ("        ", "        ", "Password cannot be blank"),
    ("pw123456", "pw123456", "Choose a password different from your current one."),
])
def test_change_password_validates_the_new_password(client, new, confirm, message):
    response = change_password(client, headers_for(client), new=new, confirm=confirm)

    assert response.status_code == 400
    assert response.json()["detail"] == message
    assert login(client).status_code == 200


def test_change_password_signs_out_other_sessions_but_keeps_this_one(client):
    this_session = headers_for(client)
    other_session = headers_for(client)

    assert change_password(client, this_session).status_code == 200

    assert client.get("/auth/me", headers=this_session).status_code == 200
    assert client.get("/auth/me", headers=other_session).status_code == 401


def test_change_password_requires_a_signed_in_user(client):
    assert change_password(client, {}).status_code == 401


def update_me(client, headers, **payload):
    return client.put("/auth/me", headers=headers, json=payload)


def test_update_me_changes_your_own_name_and_email_and_audits_it(client):
    response = update_me(client, headers_for(client), full_name="  Ana B. Reyes ", email="ana.reyes@example.com")

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["full_name"], body["email"], body["office"]) == ("Ana B. Reyes", "ana.reyes@example.com", "Treasury Office")
    with SessionLocal() as db:
        user = db.query(models.User).filter_by(username="ana").one()
        assert (user.full_name, user.email, user.role) == ("Ana B. Reyes", "ana.reyes@example.com", "Employee")
        audit = db.query(models.AuditLog).filter_by(action="PROFILE_UPDATED").one()
        assert audit.actor == "ana"


@pytest.mark.parametrize("payload, message", [
    ({"full_name": "  ", "email": "ana@example.com"}, "Full name is required."),
    ({"full_name": "Ana", "email": ""}, "Email is required."),
    ({"full_name": "Ana", "email": "not-an-email"}, "Enter a valid email address."),
])
def test_update_me_validates_name_and_email(client, payload, message):
    response = update_me(client, headers_for(client), **payload)

    assert response.status_code == 400
    assert response.json()["detail"] == message


def test_update_me_cannot_change_role_office_or_username(client):
    response = update_me(client, headers_for(client), full_name="Ana", email="ana@example.com",
                         role="Super Administrator", username="boss", office_id=None, permissions=["*"])

    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        user = db.query(models.User).filter_by(full_name="Ana").one()
        assert (user.username, user.role, user.office_id is not None) == ("ana", "Employee", True)


def test_update_me_requires_a_signed_in_user(client):
    assert update_me(client, {}, full_name="Ana", email="ana@example.com").status_code == 401


def test_update_me_sets_keeps_and_removes_your_phone_number(client):
    headers = headers_for(client)
    me = dict(full_name="Ana", email="ana@example.com")
    assert client.get("/auth/me", headers=headers).json()["phone"] is None

    assert update_me(client, headers, **me, phone=" 0917 123 4567 ").json()["phone"] == "0917 123 4567"
    assert update_me(client, headers, **me).json()["phone"] == "0917 123 4567"  # an older form without the field keeps it
    assert update_me(client, headers, **me, phone="").json()["phone"] is None

    for wrong in ("call me", "123", "0917-123-4567-8901-23"):
        response = update_me(client, headers, **me, phone=wrong)
        assert response.status_code == 400 and response.json()["detail"] == "Enter a valid phone number, such as 0917 123 4567."


def test_a_super_admin_marks_a_phone_verified_and_a_new_number_needs_checking_again(client):
    ana, admin = headers_for(client), headers_for(client, "admin")
    me = dict(full_name="Ana", email="ana@example.com")
    ana_id = client.get("/auth/me", headers=ana).json()["id"]

    def check(result, headers=admin):
        return client.post(f"/auth/users/{ana_id}/phone-check", headers=headers, json={"result": result})

    assert check("verified").json()["detail"] == "This account has no phone number."
    update_me(client, ana, **me, phone="0917 123 4567")
    assert check("verified", headers=ana).status_code == 403  # not something you do for yourself
    assert check("verified").json()["phone_verified"] is True
    assert client.get("/auth/me", headers=ana).json()["phone_verified"] is True
    listed = next(u for u in client.get("/auth/users", headers=admin).json() if u["id"] == ana_id)
    assert (listed["phone"], listed["phone_verified"]) == ("0917 123 4567", True)

    update_me(client, ana, **me, phone="0917 123 4567")  # same number: stays verified
    assert client.get("/auth/me", headers=ana).json()["phone_verified"] is True
    assert update_me(client, ana, **me, phone="0918 000 1111").json()["phone_verified"] is False

    check("verified")
    assert check("unverified").json()["phone_verified"] is False
    assert check("wrong_number").status_code == 422


CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
IPHONE = "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/604.1"


def device_login(client, agent, ip="100.1.2.3", password="pw123456"):
    return client.post("/auth/login", data={"username": "ana", "password": password, "device": agent, "ip": ip})


def bearer(response):
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_your_devices_and_signing_out_the_others(client):
    laptop = bearer(device_login(client, CHROME))
    phone = bearer(device_login(client, IPHONE, ip="100.9.9.9"))

    sessions = client.get("/auth/me/sessions", headers=laptop).json()
    assert [(s["device"], s["ip"], s["current"]) for s in sessions] == [
        ("Safari on iPhone", "100.9.9.9", False), ("Chrome on Windows", "100.1.2.3", True)]

    assert client.post("/auth/me/sessions/sign-out-others", headers=laptop).json() == {"signed_out": 1}
    assert client.get("/auth/me", headers=phone).status_code == 401
    assert [s["current"] for s in client.get("/auth/me/sessions", headers=laptop).json()] == [True]


def test_login_history_lists_sign_ins_and_failed_attempts_newest_first(client):
    bearer(device_login(client, CHROME))
    assert device_login(client, CHROME, password="wrong").status_code == 401
    headers = bearer(device_login(client, CHROME))
    history = client.get("/auth/me/logins", headers=headers).json()
    assert [(h["result"], h["device"]) for h in history["items"]] == [
        ("Signed in", "Chrome on Windows"), ("Wrong password", None), ("Signed in", "Chrome on Windows")]
    assert history["more"] is False


def test_settings_gets_the_latest_five_and_a_super_admin_pages_through_the_rest(client):
    for _ in range(7):
        bearer(device_login(client, CHROME))
    ana = bearer(device_login(client, CHROME))
    mine = client.get("/auth/me/logins", headers=ana).json()
    assert len(mine["items"]) == 5 and mine["more"] is True

    ana_id = client.get("/auth/me", headers=ana).json()["id"]
    admin = headers_for(client, "admin")
    first = client.get(f"/auth/users/{ana_id}/logins", headers=admin, params={"limit": 6}).json()
    rest = client.get(f"/auth/users/{ana_id}/logins", headers=admin, params={"offset": 6, "limit": 6}).json()
    assert (len(first["items"]), first["more"], len(rest["items"]), rest["more"]) == (6, True, 2, False)
    assert client.get(f"/auth/users/{ana_id}/logins", headers=ana).status_code == 403


def test_a_sign_in_from_a_new_device_notifies_the_account(client):
    headers = bearer(device_login(client, CHROME))
    bearer(device_login(client, CHROME))  # the same browser again: no alert
    assert not [i for i in client.get("/notifications", headers=headers).json()["items"] if i["kind"] == "security"]

    bearer(device_login(client, IPHONE, ip="100.9.9.9"))
    alerts = [i for i in client.get("/notifications", headers=headers).json()["items"] if i["kind"] == "security"]
    assert len(alerts) == 1 and alerts[0]["title"] == "New sign-in to your account"
    assert "Safari on iPhone (100.9.9.9)" in alerts[0]["message"]
    admin = headers_for(client, "admin")
    assert not [i for i in client.get("/notifications", headers=admin).json()["items"] if i["kind"] == "security"]


def test_the_password_change_date_is_kept(client):
    headers = headers_for(client)
    assert client.get("/auth/me", headers=headers).json()["password_changed_at"] is None
    assert change_password(client, headers).status_code == 200
    assert client.get("/auth/me", headers=headers).json()["password_changed_at"]


def test_preferences_start_at_the_defaults_and_save_only_real_choices(client):
    headers = headers_for(client)
    from Backends.backend.routes.auth import PREFERENCE_OPTIONS
    from frontend.admin.preferences import OPTIONS, default
    assert {k: tuple(v) for k, v in OPTIONS.items()} == PREFERENCE_OPTIONS  # the frontend offers what the backend accepts
    assert client.get("/auth/me", headers=headers).json()["preferences"] == {**{key: default(key) for key in OPTIONS}, "tours_seen": "*"}
    saved = client.put("/auth/me/preferences", headers=headers, json={"appearance": "Dark", "records_per_page": "50"}).json()
    assert (saved["appearance"], saved["records_per_page"], saved["landing_page"]) == ("Dark", "50", "Dashboard")
    for wrong in ({"appearance": "Purple"}, {"font": "Large"}):
        assert client.put("/auth/me/preferences", headers=headers, json=wrong).status_code == 400
    assert client.get("/auth/me", headers=headers).json()["preferences"]["appearance"] == "Dark"


def test_the_screens_whose_tour_played_are_kept_and_can_be_cleared(client):
    headers = headers_for(client)
    saved = client.put("/auth/me/preferences", headers=headers, json={"tours_seen": "Dashboard|Documents"}).json()
    assert saved["tours_seen"] == "Dashboard|Documents"
    assert client.put("/auth/me/preferences", headers=headers, json={"tours_seen": "x" * 4001}).status_code == 400
    assert client.put("/auth/me/preferences", headers=headers, json={"tours_seen": ""}).json()["tours_seen"] == ""
