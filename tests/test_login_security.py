import pytest
from passlib.hash import pbkdf2_sha256

from Backends.backend import models
from Backends.backend.core import PASSWORD_HASH_ROUNDS
from Backends.backend.database import SessionLocal
from Backends.backend.routes import auth as auth_routes
from tests.test_two_step_login import audit_actions, client, clock, login, now_code  # noqa: F401  (fixtures)


def bearer(response):
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def required(monkeypatch):
    monkeypatch.setenv("REQUIRE_SUPER_ADMIN_TWO_STEP", "1")
    monkeypatch.delenv("TWO_STEP_EXEMPT_USERS", raising=False)


def test_an_admin_password_reset_signs_the_account_out_everywhere(client):
    clerk = bearer(login(client, username="clerk"))
    admin = bearer(login(client))
    with SessionLocal() as db:
        clerk_id = db.query(models.User).filter_by(username="clerk").one().id

    reset = client.post(f"/auth/users/{clerk_id}/reset-password", headers=admin,
                        json={"new_password": "Bright-river-42", "confirm_password": "Bright-river-42"})

    assert reset.status_code == 200, reset.text
    assert client.get("/auth/me", headers=clerk).status_code == 401
    assert login(client, username="clerk", password="Bright-river-42").status_code == 200


def test_an_unknown_username_still_checks_a_password_hash(client, monkeypatch):
    checked = []
    real = auth_routes.verify_password
    monkeypatch.setattr(auth_routes, "verify_password", lambda password, hashed: checked.append(hashed) or real(password, hashed))

    assert login(client, username="nobody", password="whatever1").status_code == 401
    assert checked == [auth_routes.DUMMY_HASH]


def test_a_weaker_old_hash_is_strengthened_at_the_next_login(client):
    with SessionLocal() as db:
        db.query(models.User).filter_by(username="clerk").one().hashed_password = pbkdf2_sha256.using(rounds=500).hash("pw123")
        db.commit()

    assert login(client, username="clerk").status_code == 200

    with SessionLocal() as db:
        stored = db.query(models.User).filter_by(username="clerk").one().hashed_password
    assert pbkdf2_sha256.from_string(stored).rounds == PASSWORD_HASH_ROUNDS
    assert login(client, username="clerk").status_code == 200


@pytest.mark.parametrize("password", ["Password123", "TOLOSA2026"])
def test_common_passwords_are_refused(client, password):
    clerk = bearer(login(client, username="clerk"))
    response = client.post("/auth/me/password", headers=clerk,
                           json={"current_password": "pw123", "new_password": password, "confirm_password": password})
    assert response.status_code == 400


def test_the_username_itself_is_refused():
    with pytest.raises(Exception) as refused:
        auth_routes.validate_reset_password("JuanDelaCruz", "juandelacruz")
    assert "less common" in str(refused.value.detail)
    assert auth_routes.validate_reset_password("Bright-river-42", "juandelacruz") == "Bright-river-42"


def test_a_super_admin_sets_up_two_step_before_getting_a_session(client, clock, required):
    first = login(client)
    assert first.status_code == 401 and first.headers["X-Two-Step"] == "setup"
    setup = first.json()["detail"]
    assert setup["secret"] and setup["qr_png_base64"] and "access_token" not in first.json()

    wrong = login(client, code="000000")
    assert wrong.status_code == 401 and wrong.headers["X-Two-Step"] == "setup"
    assert wrong.json()["detail"]["secret"] == setup["secret"]  # the same QR until it's set up
    assert "FAILED_LOGIN" in audit_actions("admin")

    done = login(client, code=now_code(setup["secret"]))
    assert done.status_code == 200, done.text
    assert len(done.json()["recovery_codes"]) == 10
    clock()
    later = login(client)
    assert later.status_code == 401 and later.headers["X-Two-Step"] == "required"


def test_employees_and_exempt_super_admins_log_in_with_a_password(client, required, monkeypatch):
    assert login(client, username="clerk").status_code == 200
    monkeypatch.setenv("TWO_STEP_EXEMPT_USERS", "someone, ADMIN")
    assert "recovery_codes" not in bearer(login(client)) and login(client).status_code == 200
