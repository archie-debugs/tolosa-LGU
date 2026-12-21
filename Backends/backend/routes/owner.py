"""The System Owner's routes (#206). Only owners, only from the owner app (authentication.owner_may_open)."""
import os

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import login_lockout, models
from ..core import get_current_owner, get_password_hash, is_temporary_email, normalize_user_role, record_audit_log
from ..database import get_db
from .auth import EMAIL_PATTERN, _revoke_user_sessions, validate_reset_password
from .settings import OWNER_SWITCHES, _load_settings, store_setting
from .status import health_report

router = APIRouter(prefix="/owner", tags=["owner"])


@router.get("/status")
def owner_status(db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """The system-health report, plus Google sign-in and the public portal, and the two switches."""
    report = health_report(db, owner.username)
    settings = _load_settings(db)
    google = bool(os.getenv("GOOGLE_CLIENT_ID", "").strip() and os.getenv("GOOGLE_CLIENT_SECRET", "").strip())
    report["components"]["google_sign_in"] = {
        "status": "operational" if google else "warning",
        "detail": "Set up: logins are confirmed with Google" if google else "Not set up: logins take the password alone",
    }
    report["components"]["public_portal"] = {
        "status": "operational" if settings["public_portal_enabled"] else "warning",
        "detail": "Open: the homepage and QR tracking" if settings["public_portal_enabled"] else "Closed to the public",
    }
    report["public_portal_enabled"] = settings["public_portal_enabled"]
    return report


class Switches(BaseModel):
    maintenance_mode: bool | None = None
    public_portal_enabled: bool | None = None


@router.put("/switches")
def set_switches(payload: Switches, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """Maintenance Mode and Public portal; each change is in the owner log (OWNER_SWITCH_CHANGED)."""
    current = _load_settings(db)
    for key in OWNER_SWITCHES:
        value = getattr(payload, key)
        if value is not None and value != current[key]:
            store_setting(db, key, value, owner.username, action="OWNER_SWITCH_CHANGED")
    db.commit()
    return owner_status(db, owner)


# --- Administrators (#211) ---

def _administrators(db):
    return [user for user in db.query(models.User).order_by(models.User.id.asc()).all()
            if normalize_user_role(user.role) == "Administrator"]


def _administrator(db, user_id):
    user = db.get(models.User, user_id)
    if user is None or normalize_user_role(user.role) != "Administrator":
        raise HTTPException(status_code=404, detail="Administrator not found")
    return user


def _active(user):
    return bool(user.is_active) and user.status == "Active"


def _row(db, user):
    return {"id": user.id, "full_name": user.full_name or user.username, "username": user.username,
            "email": user.email, "email_verified": user.email_verified_at is not None,
            "status": "Active" if _active(user) else "Disabled",
            "locked": login_lockout.is_username_locked(db, user.username),
            "last_login": user.last_login.isoformat() if user.last_login else None}


def _log(db, owner, action, user, details, target_type="User"):
    record_audit_log(db, actor=owner.username, action=action, target_type=target_type, target_id=user.username, details=details)


@router.get("/administrators")
def list_administrators(db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    return [_row(db, user) for user in _administrators(db)]


class NewAdministrator(BaseModel):
    full_name: str
    username: str
    email: str
    password: str


@router.post("/administrators")
def add_administrator(payload: NewAdministrator, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """They verify the Gmail with Google at first sign-in (authentication.must_verify_gmail)."""
    full_name, username, email = payload.full_name.strip(), payload.username.strip(), payload.email.strip()
    if not full_name or not username:
        raise HTTPException(status_code=400, detail="Name and username are required.")
    if not EMAIL_PATTERN.match(email) or is_temporary_email(email):
        raise HTTPException(status_code=400, detail="Enter the person's own Gmail.")
    validate_reset_password(payload.password, username)
    if db.query(models.User).filter(models.User.username == username).first():
        raise HTTPException(status_code=409, detail=f"Username '{username}' already exists")
    user = models.User(username=username, hashed_password=get_password_hash(payload.password), full_name=full_name,
                       email=email, role="Administrator", permissions=str(["*"]), status="Active", is_active=True)
    db.add(user)
    db.commit()
    _log(db, owner, "OWNER_ADMIN_CREATED", user, f"{owner.username} added Administrator {username}")
    return _row(db, user)


@router.post("/administrators/{user_id}/unlock")
def unlock_administrator(user_id: int, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    user = _administrator(db, user_id)
    # login_lockout counts failures from the last Auth ACCOUNT_UNLOCKED entry.
    _log(db, owner, "ACCOUNT_UNLOCKED", user, f"{owner.username} cleared the login lockout for {user.username}", target_type="Auth")
    return _row(db, user)


@router.post("/administrators/{user_id}/disable")
def disable_administrator(user_id: int, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    user = _administrator(db, user_id)
    if _active(user) and sum(_active(other) for other in _administrators(db)) <= 1:
        raise HTTPException(status_code=400, detail="This is the last active Administrator. Add another one first.")
    user.status, user.is_active = "Inactive", False
    _revoke_user_sessions(db, user.id, "disabled by the System Owner")
    db.commit()
    _log(db, owner, "OWNER_ADMIN_DISABLED", user, f"{owner.username} disabled Administrator {user.username}")
    return _row(db, user)


@router.post("/administrators/{user_id}/enable")
def enable_administrator(user_id: int, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    user = _administrator(db, user_id)
    user.status, user.is_active = "Active", True
    db.commit()
    _log(db, owner, "OWNER_ADMIN_ENABLED", user, f"{owner.username} enabled Administrator {user.username}")
    return _row(db, user)
