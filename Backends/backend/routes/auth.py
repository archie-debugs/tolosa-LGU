import base64
import json
import io
import os
import re
import uuid
from typing import Literal
from datetime import timedelta

import qrcode
from fastapi import APIRouter, Depends, Form, Header, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from datetime import datetime, timezone
from ..database import get_db
from .. import login_lockout, models, two_step
from ..core import (
    get_password_hash,
    pwd_context,
    verify_password,
    record_audit_log,
    get_current_admin_user,
    normalize_user_role,
    normalize_permissions,
    validate_permissions,
    get_default_permissions_for_role,
    OFFICE_WORKFLOW_PERMISSIONS,
    EMPLOYEE_BASE_PERMISSIONS,
    is_temporary_email,
    is_office_user,
    is_outside_office,
    require_permission,
    require_user_management_permission,
    user_has_permission,
)
from ..authentication import check_maintenance, end_if_idle, get_current_user, get_current_user_for_user_management, oauth2_scheme, session_user
from ..auth_jwt import create_access_token, create_refresh_token, decode_access_token, decode_refresh_token
from .council import POSITIONS as COUNCIL_POSITIONS

router = APIRouter()

OUTSIDE_OFFICE_ONLY = "Accounts in an outside office can only have office permissions."


class UserUpdate(BaseModel):
    full_name: str
    username: str
    email: str
    office_id: int | None = None
    role: str
    status: str
    permissions: list[str] = []
    sb_position: str | None = None
    # Only used when the username changes: the admin is asked whether to sign the user out.
    log_out_everywhere: bool = False


class PasswordReset(BaseModel):
    new_password: str
    confirm_password: str


class ProfileUpdate(BaseModel):
    full_name: str = ""
    email: str = ""
    phone: str | None = None  # None leaves it as it is; "" removes it


# Settings -> Preferences: each one's choices, the first being the default. The frontend has the same list.
PREFERENCE_OPTIONS = {
    "appearance": ("Light", "Dark", "System Default"),
    "landing_page": ("Dashboard", "Documents", "QR Tracking"),
    "records_per_page": ("10", "25", "50", "100"),
    "guided_tours": ("Enable", "Disable"),
    "table_density": ("Comfortable", "Compact"),
    "date_format": ("Mon DD, YYYY", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM-DD"),
    "time_format": ("12-hour", "24-hour"),
    "font_size": ("Small", "Medium", "Large"),
    "sidebar": ("Expanded", "Collapsed"),
}
PREFERENCE_DEFAULTS = {"font_size": "Medium"}  # where the default is not the first choice
# Free text rather than a choice: the screens whose guided tour already played, joined by "|".
# "*" (everyone's start) means all of them: tours only play by themselves after Reset tutorials sets "".
TOURS_SEEN = "tours_seen"
TOURS_SEEN_LIMIT = 4000


def _preferences(user):
    try:
        saved = json.loads(user.preferences or "{}")
    except ValueError:
        saved = {}
    chosen = {key: saved.get(key) if saved.get(key) in choices else PREFERENCE_DEFAULTS.get(key, choices[0])
              for key, choices in PREFERENCE_OPTIONS.items()}
    seen = saved.get(TOURS_SEEN)
    return {**chosen, TOURS_SEEN: seen if isinstance(seen, str) else "*"}


class PhoneCheck(BaseModel):
    result: Literal["verified", "unverified"]


def _sb_position(role, position):
    """The SB position an account keeps: only SB Members have one. Accounts made before it was asked have none."""
    position = (position or "").strip()
    if role != "SB Member" or not position:
        return None
    if position not in COUNCIL_POSITIONS:
        raise HTTPException(status_code=400, detail=f"SB position must be one of: {', '.join(COUNCIL_POSITIONS)}")
    return position


EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# A phone as people type it, e.g. 0917 123 4567 or +63 917-123-4567: 7 to 15 digits.
PHONE_PATTERN = re.compile(r"^\+?[\d\s()\-]+$")
PHONE_HELP = "Enter a valid phone number, such as 0917 123 4567."


def valid_phone(phone: str) -> bool:
    return bool(PHONE_PATTERN.match(phone)) and 7 <= sum(ch.isdigit() for ch in phone) <= 15


class PasswordChange(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


# The passwords guessed first. Compared ignoring case.
COMMON_PASSWORDS = {
    "password", "password1", "password12", "password123", "passw0rd", "p@ssw0rd", "p@ssword", "12345678", "123456789",
    "1234567890", "11111111", "00000000", "87654321", "12341234", "abcd1234", "abc12345", "qwerty12", "qwerty123",
    "qwertyuiop", "1q2w3e4r", "asdfghjkl", "admin123", "admin1234", "administrator", "welcome1", "welcome123",
    "letmein1", "iloveyou", "iloveyou1", "sunshine", "princess", "football", "baseball", "superman", "trustno1",
    "changeme", "default1", "tolosa", "tolosa123", "tolosa2025", "tolosa2026", "tolosaleyte", "leyte123",
    "sangguniang", "sangguniangbayan", "sbtolosa", "lgutolosa", "municipality", "philippines",
}


def validate_reset_password(password: str, username: str | None = None) -> str:
    normalized = password or ""
    if len(normalized) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters long")
    if not normalized.strip():
        raise HTTPException(status_code=400, detail="Password cannot be blank")
    if normalized.strip().lower() in COMMON_PASSWORDS or (username and normalized.strip().lower() == username.strip().lower()):
        raise HTTPException(status_code=400, detail="Choose a less common password. It can't be your username or a well-known password.")
    return normalized


def _check_grantable(admin: models.User, role: str, permissions, already=()) -> None:
    """Who may give what: "*" belongs to the Super Administrator role alone, and anyone else
    may only give permissions they have themselves (those the account already had are kept)."""
    if role != "Super Administrator" and "*" in permissions:
        raise HTTPException(status_code=400, detail="All permissions (*) come only with the Super Administrator role")
    beyond = sorted(set(permissions) - set(already) - {"*"})
    if beyond and not user_has_permission(admin, "manage_permissions"):
        raise HTTPException(status_code=403, detail="You need the Manage Permissions permission to give permissions")
    not_held = [permission for permission in beyond if not user_has_permission(admin, permission)]
    if not_held:
        raise HTTPException(status_code=403, detail=f"You can only give permissions you have yourself: {', '.join(not_held)}")


def _revoke_user_sessions(db: Session, user_id: int, reason: str) -> None:
    db.query(models.UserSession).filter(
        models.UserSession.user_id == user_id,
        models.UserSession.revoked_at.is_(None),
    ).update({"revoked_at": datetime.now(timezone.utc), "revoke_reason": reason}, synchronize_session=False)


@router.post("/auth/register")
async def register_user(
    request: Request,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("create_users")),
):
    # Accept JSON body (preferred) or fall back to query/form parameters for backward compatibility.
    try:
        data = await request.json()
        if not isinstance(data, dict):
            data = {}
    except Exception:
        # No JSON body provided; fall back to query params / form data
        data = dict(request.query_params)

    username = data.get("username")
    password = data.get("password")
    full_name = data.get("full_name")
    email = data.get("email")
    office_id = data.get("office_id")
    role = data.get("role", "Employee")
    permissions = data.get("permissions")

    if not username or not password or not full_name:
        raise HTTPException(status_code=400, detail="Full name, username, and password are required")

    username = str(username).strip()
    if not username:
        raise HTTPException(status_code=400, detail="Full name, username, and password are required")
    # Every new account starts with the person's own email and phone; the user verifies the email with Google in Settings.
    email = str(email or "").strip()
    if not email:
        raise HTTPException(status_code=400, detail="Email is required.")
    if not EMAIL_PATTERN.match(email) or is_temporary_email(email):
        raise HTTPException(status_code=400, detail="Enter the person's own email address.")
    phone = str(data.get("phone") or "").strip()
    if not phone:
        raise HTTPException(status_code=400, detail="Phone number is required.")
    if not valid_phone(phone):
        raise HTTPException(status_code=400, detail=PHONE_HELP)
    validate_reset_password(password, username)
    normalized_role = normalize_user_role(role)
    if normalized_role not in {"Super Administrator", "Employee", "SB Member"}:
        raise HTTPException(status_code=400, detail="Invalid role")
    sb_position = _sb_position(normalized_role, data.get("sb_position"))

    existing_user = db.query(models.User).filter(models.User.username == username).first()
    if existing_user:
        raise HTTPException(status_code=409, detail=f"Username '{username}' already exists")

    office = None
    if office_id not in (None, ""):
        if normalize_user_role(current_admin.role) != "Super Administrator":
            raise HTTPException(status_code=403, detail="Only a Super Administrator can assign an office")
        try:
            office = db.query(models.Office).filter(models.Office.id == int(office_id)).first()
        except (TypeError, ValueError):
            office = None
        if not office or not office.is_active:
            raise HTTPException(status_code=400, detail="An active office is required")
    outside_office = normalized_role == "Employee" and is_outside_office(office)

    office_assignment_requested = office_id not in (None, "")
    if "permissions" in data:
        permission_list = validate_permissions(permissions)
    elif normalized_role == "Employee" and office_assignment_requested:
        permission_list = sorted(OFFICE_WORKFLOW_PERMISSIONS)
    elif normalized_role == "Employee":
        # An employee gets only what was chosen for them; none chosen means none.
        permission_list = []
    else:
        permission_list = get_default_permissions_for_role(normalized_role)
    if normalized_role == "Super Administrator":
        if normalize_user_role(current_admin.role) != "Super Administrator":
            raise HTTPException(status_code=403, detail="Only a Super Administrator can create a Super Administrator")
        permission_list = ["*"]
    elif outside_office:
        if not set(permission_list) <= OFFICE_WORKFLOW_PERMISSIONS:
            raise HTTPException(status_code=400, detail=OUTSIDE_OFFICE_ONLY)
    elif normalized_role == "Employee" and not is_office_user(normalized_role, office_id, permission_list):
        permission_list = sorted(set(permission_list) | EMPLOYEE_BASE_PERMISSIONS)

    if normalized_role != "Super Administrator" and "permissions" in data:
        _check_grantable(current_admin, normalized_role, permission_list, already=EMPLOYEE_BASE_PERMISSIONS)

    try:
        new_user = models.User(
            username=username,
            hashed_password=get_password_hash(password),
            full_name=full_name,
            email=email,
            phone=phone,
            office_id=office.id if office else None,
            role=normalized_role,
            sb_position=sb_position,
            permissions=str(permission_list),
            status="Active",
            is_active=True,
        )
        db.add(new_user)
        db.commit()
        db.refresh(new_user)
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Registration failed: {exc}") from exc

    record_audit_log(
        db,
        actor=current_admin.username,
        action="USER_REGISTERED",
        target_type="User",
        target_id=str(new_user.id),
        details=f"{current_admin.username} created account {new_user.username} for role {normalized_role}",
    )
    if new_user.office_id is not None:
        record_audit_log(
            db,
            actor=current_admin.username,
            action="USER_OFFICE_ASSIGNED",
            target_type="User",
            target_id=str(new_user.id),
            details=f"{current_admin.username} assigned {new_user.username} to office {new_user.office_id}",
        )

    return {
        "message": "User registered successfully",
        "id": new_user.id,
        "username": new_user.username,
        "full_name": new_user.full_name,
        "email": new_user.email,
        "phone": new_user.phone,
        "role": new_user.role,
        "office_id": new_user.office_id,
        "sb_position": new_user.sb_position,
        "permissions": permission_list,
    }


@router.get("/auth/users")
def list_users(
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("view_users")),
):
    users = db.query(models.User).order_by(models.User.id.asc()).all()
    return [
        {
            "id": user.id,
            "full_name": getattr(user, "full_name", None) or user.username,
            "username": user.username,
            "email": getattr(user, "email", None) or None,
            "email_verified": user.email_verified_at is not None,
            "phone": user.phone or None,
            "phone_verified": bool(user.phone and user.phone_verified_at),
            "office_id": getattr(user, "office_id", None),
            "department": user.office.name if getattr(user, "office", None) else None,
            "role": normalize_user_role(user.role),
            "sb_position": user.sb_position,
            "status": getattr(user, "status", "Active"),
            "locked": login_lockout.is_username_locked(db, user.username),
            "two_step_enabled": bool(user.totp_secret),
            "permissions": sorted(list(normalize_permissions(getattr(user, "permissions", None)))),
            "last_login": user.last_login.isoformat() if user.last_login else None,
            "created": user.created_at.isoformat() if user.created_at else None,
        }
        for user in users
    ]


@router.get("/auth/roles")
def list_roles(
    current_admin: models.User = Depends(require_user_management_permission("view_users")),
):
    from ..core import ROLE_DEFINITIONS

    return [
        {"name": role, "permissions": list(permissions)}
        for role, permissions in ROLE_DEFINITIONS.items()
    ]


@router.get("/auth/offices")
def list_user_offices(
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("view_users")),
):
    return [
        {"id": office.id, "name": office.name, "office_code": office.office_code, "is_main": bool(office.is_main)}
        for office in db.query(models.Office)
        .filter(models.Office.is_active.is_(True))
        .order_by(models.Office.name.asc())
        .all()
    ]


@router.put("/auth/users/{user_id}")
def update_user(
    user_id: int,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("edit_users")),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    normalized_role = normalize_user_role(payload.role)
    target_is_super_admin = normalize_user_role(user.role) == "Super Administrator"
    if target_is_super_admin and normalize_user_role(current_admin.role) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Only a Super Administrator can modify a Super Administrator account")
    if target_is_super_admin and normalized_role != "Super Administrator":
        raise HTTPException(status_code=400, detail="A Super Administrator role cannot be removed through user editing")
    if not target_is_super_admin and normalized_role not in {"Employee", "SB Member"}:
        raise HTTPException(status_code=400, detail="Invalid role")
    normalized_status = payload.status.strip().capitalize()
    if normalized_status not in {"Active", "Inactive"}:
        raise HTTPException(status_code=400, detail="Status must be Active or Inactive")
    if not payload.username.strip() or not payload.full_name.strip() or not payload.email.strip():
        raise HTTPException(status_code=400, detail="Full name, email, and username are required")
    if not EMAIL_PATTERN.match(payload.email.strip()):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")

    supplied_fields = getattr(payload, "model_fields_set", None)
    if supplied_fields is None:
        supplied_fields = getattr(payload, "__fields_set__", set())
    # Older clients don't send sb_position; an SB Member then keeps the one on file.
    sb_position = _sb_position(normalized_role, payload.sb_position if "sb_position" in supplied_fields else user.sb_position)

    if normalized_role != normalize_user_role(user.role):
        require_permission(current_admin, "assign_roles")
    office_id_supplied = "office_id" in supplied_fields
    next_office_id = payload.office_id if office_id_supplied else user.office_id
    requested_permissions = validate_permissions(payload.permissions)
    if not target_is_super_admin and normalized_role == "Employee":
        next_office = db.get(models.Office, next_office_id) if next_office_id is not None else None
        if is_outside_office(next_office):
            if not set(requested_permissions) <= OFFICE_WORKFLOW_PERMISSIONS:
                raise HTTPException(status_code=400, detail=OUTSIDE_OFFICE_ONLY)
        else:
            requested_permissions = sorted(set(requested_permissions) | EMPLOYEE_BASE_PERMISSIONS)
    if not target_is_super_admin and set(requested_permissions) != normalize_permissions(user.permissions):
        require_permission(current_admin, "manage_permissions")
        _check_grantable(current_admin, normalized_role, requested_permissions,
                         already=normalize_permissions(user.permissions) | EMPLOYEE_BASE_PERMISSIONS)
    office_changed = next_office_id != user.office_id
    office = user.office if not office_changed else None
    if office_changed:
        if normalize_user_role(current_admin.role) != "Super Administrator":
            raise HTTPException(status_code=403, detail="Only a Super Administrator can change an office assignment")
        if next_office_id is not None:
            office = db.query(models.Office).filter(models.Office.id == next_office_id).first()
            if not office:
                raise HTTPException(status_code=400, detail="Office not found")
            if not office.is_active:
                raise HTTPException(status_code=400, detail="Inactive offices cannot be assigned")

    duplicate = db.query(models.User).filter(models.User.username == payload.username.strip(), models.User.id != user_id).first()
    if duplicate:
        raise HTTPException(status_code=409, detail="Username already exists")

    previous_role = normalize_user_role(user.role)
    previous_permissions = normalize_permissions(user.permissions)
    previous_office_id = user.office_id
    previous_username = user.username
    user.full_name = payload.full_name.strip()
    user.username = payload.username.strip()
    if user.email != payload.email.strip():
        user.email_verified_at = None
    user.email = payload.email.strip()
    user.office_id = office.id if office else None
    user.role = normalized_role
    user.sb_position = sb_position
    user.permissions = str(["*"] if target_is_super_admin else requested_permissions)
    user.status = normalized_status
    user.is_active = normalized_status == "Active"
    if not user.is_active:
        _revoke_user_sessions(db, user.id, "account_deactivated")
    elif user.username != previous_username and payload.log_out_everywhere:
        _revoke_user_sessions(db, user.id, "username_changed")
    db.commit()
    if previous_office_id != user.office_id:
        record_audit_log(
            db,
            actor=current_admin.username,
            action="USER_OFFICE_CHANGED",
            target_type="User",
            target_id=str(user.id),
            details=f"{current_admin.username} changed {user.username} office from {previous_office_id} to {user.office_id}",
        )
    if normalized_role != previous_role:
        record_audit_log(
            db,
            actor=current_admin.username,
            action="USER_ROLE_CHANGED",
            target_type="User",
            target_id=str(user.id),
            details=f"{current_admin.username} changed {user.username} role from {previous_role} to {normalized_role}",
        )
    if set(requested_permissions) != previous_permissions and not target_is_super_admin:
        record_audit_log(
            db,
            actor=current_admin.username,
            action="USER_PERMISSIONS_CHANGED",
            target_type="User",
            target_id=str(user.id),
            details=f"{current_admin.username} changed permissions for {user.username}",
        )
    record_audit_log(
        db,
        actor=current_admin.username,
        action="USER_UPDATED",
        target_type="User",
        target_id=str(user.id),
        details=f"{current_admin.username} updated account {user.username}",
    )
    return {"message": "User updated successfully", "id": user.id}


@router.delete("/auth/users/{user_id}")
def delete_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("delete_users")),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if normalize_user_role(user.role) == "Super Administrator":
        if normalize_user_role(current_admin.role) != "Super Administrator":
            raise HTTPException(status_code=403, detail="Only a Super Administrator can delete a Super Administrator account")
        active_super_admins = db.query(models.User).filter(
            models.User.role == "Super Administrator",
            models.User.is_active.is_(True),
            models.User.status == "Active",
        ).count()
        if user.is_active and user.status == "Active" and active_super_admins <= 1:
            raise HTTPException(status_code=400, detail="The final active Super Administrator cannot be deleted")

    username = user.username
    db.query(models.UserSession).filter(models.UserSession.user_id == user_id).delete(synchronize_session=False)
    db.delete(user)
    db.commit()
    record_audit_log(
        db,
        actor=current_admin.username,
        action="USER_DELETED",
        target_type="User",
        target_id=str(user_id),
        details=f"{current_admin.username} deleted account {username}",
    )
    return {"message": "User deleted successfully", "id": user_id}


@router.post("/auth/users/{user_id}/status")
def update_user_status(
    user_id: int,
    status: str = Form(...),
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_user_for_user_management),
):
    normalized_status = status.strip().capitalize()
    if normalized_status not in {"Active", "Inactive"}:
        raise HTTPException(status_code=400, detail="Status must be Active or Inactive")

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    require_permission(current_admin, "activate_users" if normalized_status == "Active" else "deactivate_users")
    if normalize_user_role(user.role) == "Super Administrator":
        if normalize_user_role(current_admin.role) != "Super Administrator":
            raise HTTPException(status_code=403, detail="Only a Super Administrator can modify a Super Administrator account")
    if normalize_user_role(user.role) == "Super Administrator" and normalized_status == "Inactive":
        active_super_admins = db.query(models.User).filter(
            models.User.role == "Super Administrator",
            models.User.is_active.is_(True),
            models.User.status == "Active",
        ).count()
        if user.status == "Active" and user.is_active and active_super_admins <= 1:
            raise HTTPException(status_code=400, detail="The final active Super Administrator cannot be deactivated")

    user.status = normalized_status
    user.is_active = normalized_status == "Active"
    if not user.is_active:
        _revoke_user_sessions(db, user.id, "account_deactivated")
    db.commit()
    record_audit_log(
        db,
        actor=current_admin.username,
        action=f"USER_{normalized_status.upper()}",
        target_type="User",
        target_id=str(user.id),
        details=f"{current_admin.username} changed {user.username} status to {normalized_status}",
    )
    return {"message": f"User {normalized_status.lower()} successfully", "id": user.id, "status": normalized_status}


@router.post("/auth/users/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    payload: PasswordReset,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("reset_passwords")),
):
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="Passwords do not match")

    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if normalize_user_role(user.role) == "Super Administrator" and normalize_user_role(current_admin.role) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Only a Super Administrator can reset a Super Administrator password")
    password = validate_reset_password(payload.new_password, user.username)

    user.hashed_password = get_password_hash(password)
    user.password_changed_at = datetime.now(timezone.utc)
    # Whoever was signed in as this account (perhaps why it was reset) is signed out.
    _revoke_user_sessions(db, user.id, "password reset by admin")
    db.commit()
    record_audit_log(
        db,
        actor=current_admin.username,
        action="USER_PASSWORD_RESET",
        target_type="User",
        target_id=str(user.id),
        details=f"{current_admin.username} reset the password for account {user.username}",
    )
    return {"message": "User password reset successfully", "id": user.id}


def _my_account(user: models.User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": getattr(user, "full_name", None) or None,
        "email": getattr(user, "email", None) or None,
        "email_verified": user.email_verified_at is not None,
        "email_temporary": is_temporary_email(user.email),
        "phone": user.phone or None,
        "phone_verified": bool(user.phone and user.phone_verified_at),
        "avatar": user.avatar or None,
        "role": normalize_user_role(user.role),
        "office": user.office.name if getattr(user, "office", None) else None,
        "status": getattr(user, "status", None) or "Active",
        "permissions": sorted(normalize_permissions(getattr(user, "permissions", None))),
        "last_login": user.last_login.isoformat() if user.last_login else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "two_step_enabled": bool(getattr(user, "totp_secret", None)),
        "two_step_recovery_codes_left": two_step.recovery_codes_left(getattr(user, "totp_recovery_codes", None)),
        "two_step_required": two_step_required(user),
        "password_changed_at": user.password_changed_at.isoformat() if user.password_changed_at else None,
        "preferences": _preferences(user),
    }


@router.get("/auth/me")
def read_my_account(current_user: models.User = Depends(get_current_user)):
    """The signed-in account, for the profile menu and My Account."""
    return _my_account(current_user)


@router.put("/auth/me")
def update_my_account(
    payload: ProfileUpdate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Change your own name, email and phone. Username, role, office and permissions stay with the Super Admin."""
    full_name = (payload.full_name or "").strip()
    email = (payload.email or "").strip()
    if not full_name:
        raise HTTPException(status_code=400, detail="Full name is required.")
    if not email:
        raise HTTPException(status_code=400, detail="Email is required.")
    if not EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    phone = None if payload.phone is None else payload.phone.strip()
    if phone and not valid_phone(phone):
        raise HTTPException(status_code=400, detail=PHONE_HELP)

    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    if is_temporary_email(email) and email != user.email:
        raise HTTPException(status_code=400, detail="Enter your own email address.")
    fields = (("full_name", full_name), ("email", email), *((("phone", phone or None),) if phone is not None else ()))
    changed = [field for field, value in fields if getattr(user, field) != value]
    if "email" in changed:
        user.email_verified_at = None  # the new address has to be verified again
    if "phone" in changed:
        user.phone_verified_at = None  # a new number is checked again
    for field, value in fields:
        setattr(user, field, value)
    db.commit()
    db.refresh(user)
    if changed:
        record_audit_log(
            db,
            actor=user.username,
            action="PROFILE_UPDATED",
            target_type="User",
            target_id=str(user.id),
            details=f"{user.username} updated their own profile; fields={','.join(changed)}",
        )
    return _my_account(user)


@router.put("/auth/me/preferences")
def update_my_preferences(changes: dict[str, str], db: Session = Depends(get_db),
                          current_user: models.User = Depends(get_current_user)):
    """Change some of your preferences; the others stay. Returns all of them."""
    for key, value in changes.items():
        if key == TOURS_SEEN:
            if len(value) > TOURS_SEEN_LIMIT:
                raise HTTPException(status_code=400, detail="Too many tours to remember.")
            continue
        if value not in PREFERENCE_OPTIONS.get(key, ()):
            raise HTTPException(status_code=400, detail=f"{value!r} is not a choice for {key}.")
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    user.preferences = json.dumps({**_preferences(user), **changes})
    db.commit()
    return _preferences(user)


@router.post("/auth/me/password")
def change_my_password(
    payload: PasswordChange,
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Change your own password; your other sessions are signed out, this one stays."""
    if not verify_password(payload.current_password or "", current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Your current password is incorrect.")
    if payload.new_password != payload.confirm_password:
        raise HTTPException(status_code=400, detail="The new passwords do not match.")
    password = validate_reset_password(payload.new_password, current_user.username)
    if verify_password(password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Choose a password different from your current one.")

    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    user.hashed_password = get_password_hash(password)
    user.password_changed_at = datetime.now(timezone.utc)
    this_session = decode_access_token(token).get("session_id")
    db.query(models.UserSession).filter(
        models.UserSession.user_id == user.id,
        models.UserSession.revoked_at.is_(None),
        models.UserSession.session_id != this_session,
    ).update({"revoked_at": datetime.now(timezone.utc), "revoke_reason": "password changed"}, synchronize_session=False)
    record_audit_log(
        db,
        actor=user.username,
        action="PASSWORD_CHANGED",
        target_type="User",
        target_id=str(user.id),
        details=f"{user.username} changed their password; other sessions were signed out",
    )
    return {"message": "Your password has been changed."}


@router.post("/auth/users/{user_id}/unlock")
def unlock_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_admin_user),
):
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    record_audit_log(
        db,
        actor=current_admin.username,
        action="ACCOUNT_UNLOCKED",
        target_type="Auth",
        target_id=user.username,
        details=f"{current_admin.username} cleared the login lockout for {user.username}",
    )
    return {"message": "Login lockout cleared", "id": user.id}


@router.post("/auth/users/{user_id}/phone-check")
def check_user_phone(
    user_id: int,
    payload: PhoneCheck,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_admin_user),
):
    """A Super Administrator marks the number verified (after checking it with the user), or undoes that."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if not user.phone:
        raise HTTPException(status_code=400, detail="This account has no phone number.")
    user.phone_verified_at = datetime.now(timezone.utc) if payload.result == "verified" else None
    record_audit_log(db, actor=current_admin.username, action="PHONE_CHECKED", target_type="User", target_id=str(user.id),
                     details=f"{current_admin.username} marked {user.username}'s phone {user.phone} as {payload.result}",
                     commit=False)
    db.commit()
    return {"id": user.id, "phone": user.phone, "phone_verified": payload.result == "verified"}


@router.post("/auth/users/{user_id}/two-step/reset")
def reset_user_two_step(
    user_id: int,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(require_user_management_permission("reset_passwords")),
):
    """For a lost phone: clears the account's two-step login and signs it out; it sets up a new
    authenticator at its next login."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if normalize_user_role(user.role) == "Super Administrator" and normalize_user_role(current_admin.role) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Only a Super Administrator can reset a Super Administrator's two-step login")
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="This account has not set up two-step login.")
    _clear_two_step(user)
    db.query(models.LoginTicket).filter(models.LoginTicket.user_id == user.id).delete(synchronize_session=False)
    _revoke_user_sessions(db, user.id, "two-step login reset by admin")
    record_audit_log(db, actor=current_admin.username, action="TWO_STEP_RESET", target_type="Auth", target_id=user.username,
                     details=f"{current_admin.username} reset two-step login for {user.username}", commit=False)
    db.commit()
    return {"message": "Two-step login reset", "id": user.id}


TWO_STEP_HEADER = {"X-Two-Step": "required"}
TWO_STEP_SETUP_HEADER = {"X-Two-Step": "setup"}
TWO_STEP_GOOGLE_HEADER = {"X-Two-Step": "google"}
GOOGLE_ASK = "Confirm it's you: continue with the Google account for the email on your staff account."
TWO_STEP_SETUP_ASK = ("Staff accounts must use two-step login. Scan the QR with an authenticator app, "
                      "then enter the 6-digit code it shows.")
# Accounts that log into the staff workspace; SB Members log in with a password alone.
TWO_STEP_ROLES = {"Super Administrator", "Employee"}
DUMMY_HASH = get_password_hash("not-anyone's-password")


def two_step_required(user) -> bool:
    """Super Admins and Employees must use two-step login, except usernames in TWO_STEP_EXEMPT_USERS."""
    if os.getenv("REQUIRE_TWO_STEP", "1").strip().lower() in {"0", "false", "no"}:
        return False
    exempt = {name.strip().lower() for name in os.getenv("TWO_STEP_EXEMPT_USERS", "").split(",") if name.strip()}
    return normalize_user_role(user.role) in TWO_STEP_ROLES and user.username.lower() not in exempt
TWO_STEP_ASK = "Enter the 6-digit code from your authenticator app."
TWO_STEP_WRONG = "That code is not right. Check your authenticator app and try again."


def _record_failed_login(db, username, details):
    record_audit_log(db, actor=username, action="FAILED_LOGIN", target_type="Auth", target_id=username, details=details)
    if login_lockout.recent_failure_count(db, username) == login_lockout.LOGIN_MAX_FAILURES:
        record_audit_log(
            db,
            actor="System",
            action="ACCOUNT_LOCKED",
            target_type="Auth",
            target_id=username,
            details=f"Locked for {login_lockout.LOGIN_LOCKOUT_MINUTES} minutes after {login_lockout.LOGIN_MAX_FAILURES} failed logins",
        )


def _accept_code(db, user, code):
    """Use up `code` (authenticator or recovery) for `user`; False if it is wrong or already used."""
    step = two_step.matching_step(user.totp_secret, code, user.totp_last_step)
    if step is not None:
        user.totp_last_step = step
        return True
    if two_step.looks_like_recovery_code(code):
        remaining = two_step.use_recovery_code(user.totp_recovery_codes, code)
        if remaining is not None:
            user.totp_recovery_codes = remaining
            record_audit_log(
                db, actor=user.username, action="TWO_STEP_RECOVERY_CODE_USED", target_type="Auth", target_id=user.username,
                details=f"Recovery code used; {two_step.recovery_codes_left(remaining)} left", commit=False,
            )
            return True
    return False


def _check_login_code(db, user, code, google_offer=None):
    """The second step of login: a missing code asks for one (with Continue with Google as the other way
    in, when offered), a wrong one counts as a failed login."""
    if not (code or "").strip():
        detail = {"message": TWO_STEP_ASK, **google_offer} if google_offer else TWO_STEP_ASK
        raise HTTPException(status_code=401, detail=detail, headers=TWO_STEP_HEADER)
    if not _accept_code(db, user, code):
        db.rollback()
        _record_failed_login(db, user.username, "Wrong two-step code")
        raise HTTPException(status_code=401, detail=TWO_STEP_WRONG, headers=TWO_STEP_HEADER)


def _set_up_two_step_at_login(db, user, code):
    """An account without two-step that must use it sets it up before getting a session: without a code the answer
    is the QR to scan, and the right code turns it on. Returns the new recovery codes."""
    if not user.totp_pending_secret:
        user.totp_pending_secret = two_step.new_secret()
        db.commit()
    code = (code or "").strip()
    step = two_step.matching_step(user.totp_pending_secret, code) if code else None
    if step is None:
        if code:
            _record_failed_login(db, user.username, "Wrong two-step code while setting it up")
        raise HTTPException(status_code=401, headers=TWO_STEP_SETUP_HEADER, detail={
            "message": TWO_STEP_WRONG if code else TWO_STEP_SETUP_ASK,
            **_setup_details(user.totp_pending_secret, user.username),
        })
    return _turn_on_two_step(db, user, step)


class TwoStepCode(BaseModel):
    code: str = ""


class TwoStepOff(BaseModel):
    password: str = ""
    code: str = ""


def _require_super_admin(user):
    if normalize_user_role(user.role) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Two-step login is available to Super Admins.")


@router.post("/auth/two-step/setup")
def start_two_step_setup(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """A new secret to scan; it is not used for login until /auth/two-step/enable confirms a code."""
    _require_super_admin(current_user)
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    if user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step login is already on.")
    secret = two_step.new_secret()
    user.totp_pending_secret = secret
    db.commit()
    return _setup_details(secret, user.username)


def _setup_details(secret, username):
    """What an authenticator app needs: the key, its otpauth link and that link as a QR picture."""
    uri = two_step.setup_uri(secret, username)
    buffer = io.BytesIO()
    qrcode.make(uri).save(buffer, format="PNG")
    return {"secret": secret, "uri": uri, "qr_png_base64": base64.b64encode(buffer.getvalue()).decode("ascii")}


def _turn_on_two_step(db, user, step):
    """Make the confirmed pending secret the account's own; returns its new recovery codes (shown once)."""
    codes, hashes = two_step.new_recovery_codes()
    user.totp_secret, user.totp_pending_secret = user.totp_pending_secret, None
    user.totp_last_step = step
    user.totp_enabled_at = datetime.now(timezone.utc)
    user.totp_recovery_codes = hashes
    record_audit_log(db, actor=user.username, action="TWO_STEP_ENABLED", target_type="Auth", target_id=user.username,
                     details="Two-step login turned on", commit=False)
    return codes


@router.post("/auth/two-step/enable")
def enable_two_step(payload: TwoStepCode, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _require_super_admin(current_user)
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    if user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step login is already on.")
    if not user.totp_pending_secret:
        raise HTTPException(status_code=400, detail="Start the setup first.")
    step = two_step.matching_step(user.totp_pending_secret, payload.code)
    if step is None:
        raise HTTPException(status_code=400, detail=TWO_STEP_WRONG)
    codes = _turn_on_two_step(db, user, step)
    db.commit()
    return {"recovery_codes": codes}


def _clear_two_step(user):
    user.totp_secret = user.totp_pending_secret = user.totp_enabled_at = None
    user.totp_last_step = user.totp_recovery_codes = None


@router.post("/auth/two-step/disable")
def disable_two_step(payload: TwoStepOff, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    if not user.totp_secret:
        raise HTTPException(status_code=400, detail="Two-step login is not on.")
    if not verify_password(payload.password or "", user.hashed_password):
        raise HTTPException(status_code=400, detail="Your password is not right.")
    if not _accept_code(db, user, payload.code):
        db.rollback()
        raise HTTPException(status_code=400, detail=TWO_STEP_WRONG)
    _clear_two_step(user)
    db.commit()
    record_audit_log(db, actor=user.username, action="TWO_STEP_DISABLED", target_type="Auth", target_id=user.username,
                     details="Two-step login turned off")
    return {"two_step_enabled": False}


@router.post("/auth/login")
def login_user(
    username: str = Form(...),
    password: str = Form(...),
    code: str = Form(""),
    device: str = Form(""),
    ip: str = Form(""),
    db: Session = Depends(get_db),
):
    """`device` and `ip` are the browser's user agent and address: the frontend server makes this request,
    so only it knows them. They are shown in Settings → Security and decide the new-device alert."""
    if not username or not password:
        raise HTTPException(status_code=400, detail="Username and password are required")

    # Checked before the password so a locked username is refused even with the right password.
    if login_lockout.is_username_locked(db, username):
        record_audit_log(db, actor=username, action="LOGIN_BLOCKED", target_type="Auth", target_id=username, details="Login refused while locked out")
        raise HTTPException(status_code=429, detail=login_lockout.lockout_message(), headers=login_lockout.retry_after_header())

    user = db.query(models.User).filter(models.User.username == username).first()
    # An unknown username still checks a hash, so the time taken doesn't tell which usernames exist.
    if not verify_password(password, user.hashed_password if user else DUMMY_HASH) or not user:
        _record_failed_login(db, username, "Failed login attempt")
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if pwd_context.needs_update(user.hashed_password):
        user.hashed_password = get_password_hash(password)  # saved with this login

    _check_account_open(user)

    recovery_codes = None
    if user.totp_secret or two_step_required(user):
        # Continue with Google is offered whenever the account has a real email; with the authenticator
        # on, the code is asked first and Google is the other way in.
        offer = None
        if not (code or "").strip():
            from .profile import google_login_offer  # profile imports this module

            offer = google_login_offer(db, user)
        if user.totp_secret:
            _check_login_code(db, user, code, offer)
        elif offer:
            raise HTTPException(status_code=401, headers=TWO_STEP_GOOGLE_HEADER, detail={"message": GOOGLE_ASK, **offer})
        else:
            recovery_codes = _set_up_two_step_at_login(db, user, code)
    return _start_session(db, user, recovery_codes, device=(device, ip))


def _check_account_open(user):
    if getattr(user, "status", "Active") == "Pending":
        raise HTTPException(status_code=403, detail="Your account is awaiting administrator approval.")
    if getattr(user, "status", "Active") == "Rejected":
        raise HTTPException(status_code=403, detail="Your registration request has been rejected. Please contact the system administrator.")
    if getattr(user, "status", "Active") == "Inactive" or not getattr(user, "is_active", True):
        raise HTTPException(status_code=403, detail="Your account has been deactivated.")


class GoogleLoginTicket(BaseModel):
    ticket: str = ""
    device: str = ""
    ip: str = ""


@router.post("/auth/login/google")
def finish_google_login(payload: GoogleLoginTicket, db: Session = Depends(get_db)):
    """The login screen asks here while its user signs in to Google: 409 until Google confirms, then the session."""
    from .profile import approved_login_ticket

    found = approved_login_ticket(db, payload.ticket)
    if found is None or found[0] is None:
        raise HTTPException(status_code=400, detail="This sign-in has expired. Log in again.")
    user, approved = found
    if not approved:
        raise HTTPException(status_code=409, detail="Waiting for Google sign-in.")
    if login_lockout.is_username_locked(db, user.username):
        raise HTTPException(status_code=429, detail=login_lockout.lockout_message(), headers=login_lockout.retry_after_header())
    _check_account_open(user)
    return _start_session(db, user, device=(payload.device, payload.ip))


def device_name(user_agent):
    """A user agent as a person would say it, e.g. "Chrome on Windows"."""
    agent = user_agent or ""
    browser = next((name for key, name in (("Edg/", "Edge"), ("OPR/", "Opera"), ("Firefox/", "Firefox"), ("Chrome/", "Chrome"),
                                          ("Safari/", "Safari")) if key in agent), None)
    system = next((name for key, name in (("Android", "Android"), ("iPhone", "iPhone"), ("iPad", "iPad"), ("Windows", "Windows"),
                                         ("Mac OS", "Mac"), ("Linux", "Linux")) if key in agent), None)
    if browser and system:
        return f"{browser} on {system}"
    return browser or system or "Unknown device"


def _start_session(db, user, recovery_codes=None, device=("", "")):
    check_maintenance(db, user)  # every way of logging in ends here
    """Record the login and give the account a new session and its tokens. A login from a browser the
    account has not used before is logged as NEW_DEVICE_LOGIN, which the user is notified of."""
    user_agent, ip_address = ((device[0] or "").strip()[:400] or None), ((device[1] or "").strip()[:64] or None)
    used_before = db.query(models.UserSession.user_agent).filter(models.UserSession.user_id == user.id).distinct().all()
    if used_before and user_agent and user_agent not in {agent for (agent,) in used_before}:
        record_audit_log(db, actor=user.username, action="NEW_DEVICE_LOGIN", target_type="Auth", target_id=user.username,
                         details=f"Signed in from a new device: {device_name(user_agent)}" + (f" ({ip_address})" if ip_address else ""),
                         commit=False)
    record_audit_log(
        db,
        actor=user.username,
        action="USER_LOGIN",
        target_type="Auth",
        target_id=user.username,
        details="Successful login",
        commit=False,
    )
    # This represents the user's most recent authenticated activity.
    # We intentionally update it on both credentialed login and refresh so it tracks
    # the latest time the user successfully re-established trust, not merely the
    # first time they ever signed in.
    user.last_login = datetime.now(timezone.utc)

    session_id = str(uuid.uuid4())
    session_now = datetime.now(timezone.utc)
    db.add(models.UserSession(
        session_id=session_id,
        user_id=user.id,
        created_at=session_now,
        last_activity=session_now,
        expires_at=session_now + timedelta(days=7),
        user_agent=user_agent,
        ip_address=ip_address,
    ))
    db.commit()
    access_token = create_access_token({"sub": user.username, "session_id": session_id})
    refresh_token = create_refresh_token({"sub": user.username, "session_id": session_id})

    role = normalize_user_role(user.role)
    permissions = list(normalize_permissions(getattr(user, "permissions", None)))
    if not permissions:
        permissions = get_default_permissions_for_role(role)

    return {
        "message": "Login successful",
        "username": user.username,
        "role": role,
        "permissions": permissions,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "bearer",
        **({"recovery_codes": recovery_codes} if recovery_codes else {}),
    }


@router.post("/auth/refresh")
def refresh_access_token(
    refresh_token: str = Form(...),
    db: Session = Depends(get_db),
):
    if not refresh_token:
        raise HTTPException(status_code=400, detail="Refresh token is required")

    payload = decode_refresh_token(refresh_token)
    username = payload.get("sub")
    if not username:
        raise HTTPException(status_code=401, detail="Refresh token invalid")

    user = session_user(db, payload) or db.query(models.User).filter(models.User.username == username).first()
    session_id = payload.get("session_id")
    session = db.query(models.UserSession).filter(
        models.UserSession.session_id == session_id,
        models.UserSession.user_id == user.id if user else False,
    ).first() if session_id else None
    expires_at = session.expires_at.replace(tzinfo=timezone.utc) if session and session.expires_at and session.expires_at.tzinfo is None else (session.expires_at if session else None)
    if not session or session.revoked_at or not expires_at or expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Session is no longer active")
    end_if_idle(db, session, datetime.now(timezone.utc))
    if not user or not getattr(user, "is_active", True) or getattr(user, "status", "Active") != "Active":
        raise HTTPException(status_code=401, detail="User no longer active")

    # Refresh is treated as a successful authenticated activity event. This keeps the
    # field aligned with the current rule: last authenticated activity, including
    # re-validating a persisted session.
    user.last_login = datetime.now(timezone.utc)
    db.commit()

    role = normalize_user_role(user.role)
    permissions = list(normalize_permissions(getattr(user, "permissions", None)))
    if not permissions:
        permissions = get_default_permissions_for_role(role)

    return {
        "access_token": create_access_token({"sub": user.username, "session_id": session_id}),
        "refresh_token": create_refresh_token({"sub": user.username, "session_id": session_id}),
        "username": user.username,
        "role": role,
        "permissions": permissions,
        "token_type": "bearer",
    }


@router.post("/auth/logout")
def logout_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    db: Session = Depends(get_db),
):
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Authentication required")
    from ..auth_jwt import decode_access_token

    payload = decode_access_token(authorization.split(" ", 1)[1].strip())
    session_id = payload.get("session_id")
    username = payload.get("sub")
    if session_id:
        session = db.query(models.UserSession).filter(models.UserSession.session_id == session_id).first()
        if session and not session.revoked_at:
            session.revoked_at = datetime.now(timezone.utc)
            session.revoke_reason = "logout"
            db.commit()
            record_audit_log(db, actor=username or "unknown", action="SESSION_REVOKED", target_type="Session", target_id=session_id, details="User logged out")
    return {"message": "Logged out successfully"}


def _live_sessions(db, user_id):
    now = datetime.now(timezone.utc)
    return db.query(models.UserSession).filter(
        models.UserSession.user_id == user_id, models.UserSession.revoked_at.is_(None), models.UserSession.expires_at > now,
    ).order_by(models.UserSession.last_activity.desc()).all()


@router.get("/auth/me/sessions")
def list_my_sessions(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db),
                     current_user: models.User = Depends(get_current_user)):
    """Where you are signed in now; `current` marks this browser."""
    this_session = decode_access_token(token).get("session_id")
    return [{
        "device": device_name(session.user_agent), "ip": session.ip_address,
        "signed_in_at": session.created_at.isoformat(), "last_active": session.last_activity.isoformat(),
        "current": session.session_id == this_session,
    } for session in _live_sessions(db, current_user.id)]


@router.post("/auth/me/sessions/sign-out-others")
def sign_out_my_other_sessions(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db),
                               current_user: models.User = Depends(get_current_user)):
    this_session = decode_access_token(token).get("session_id")
    others = [session for session in _live_sessions(db, current_user.id) if session.session_id != this_session]
    now = datetime.now(timezone.utc)
    for session in others:
        session.revoked_at, session.revoke_reason = now, "signed out from another device"
    record_audit_log(db, actor=current_user.username, action="SESSIONS_SIGNED_OUT", target_type="Auth", target_id=current_user.username,
                     details=f"Signed out of {len(others)} other device{'' if len(others) == 1 else 's'}", commit=False)
    db.commit()
    return {"signed_out": len(others)}


def _login_history(db, user, offset, limit):
    """`user`'s sign-ins (each session) and failed or blocked attempts, newest first: one page of them,
    and whether there are older ones."""
    offset, limit = max(0, offset), min(max(1, limit), 100)
    wanted = offset + limit + 1  # one more than the page shows says whether there are more
    signed_in = [{"at": _aware(session.created_at).isoformat(), "result": "Signed in", "device": device_name(session.user_agent),
                  "ip": session.ip_address}
                 for session in db.query(models.UserSession).filter(models.UserSession.user_id == user.id)
                 .order_by(models.UserSession.created_at.desc()).limit(wanted)]
    results = {"FAILED_LOGIN": "Wrong password", "LOGIN_BLOCKED": "Blocked while locked", "ACCOUNT_LOCKED": "Locked after failed logins"}
    failed = [{"at": _aware(entry.created_at).isoformat(), "result": results[entry.action], "device": None, "ip": None}
              for entry in db.query(models.AuditLog).filter(models.AuditLog.target_id == user.username,
                                                            models.AuditLog.action.in_(list(results)))
              .order_by(models.AuditLog.created_at.desc()).limit(wanted)]
    both = sorted(signed_in + failed, key=lambda item: item["at"], reverse=True)
    return {"items": both[offset:offset + limit], "more": len(both) > offset + limit}


@router.get("/auth/me/logins")
def list_my_logins(limit: int = 5, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Your latest sign-ins and failed attempts; a Super Administrator sees the whole list in Users & Roles."""
    return _login_history(db, current_user, 0, limit)


@router.get("/auth/users/{user_id}/logins")
def list_user_logins(user_id: int, offset: int = 0, limit: int = 20, db: Session = Depends(get_db),
                     current_admin: models.User = Depends(get_current_admin_user)):
    """A user's whole login history, a page at a time, for a Super Administrator."""
    user = db.query(models.User).filter(models.User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return _login_history(db, user, offset, limit)


def _aware(value):
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@router.get("/auth/sessions")
def list_active_sessions(
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_admin_user),
):
    now = datetime.now(timezone.utc)
    sessions = db.query(models.UserSession).filter(
        models.UserSession.revoked_at.is_(None),
        models.UserSession.expires_at > now,
    ).order_by(models.UserSession.last_activity.desc()).all()
    return [{
        "id": session.id,
        "session_id": session.session_id,
        "username": session.user.username if session.user else None,
        "role": normalize_user_role(session.user.role) if session.user else None,
        "created_at": session.created_at.isoformat(),
        "last_activity": session.last_activity.isoformat(),
        "expires_at": session.expires_at.isoformat(),
    } for session in sessions]


@router.post("/auth/sessions/{session_id}/revoke")
def revoke_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_admin_user),
):
    session = db.query(models.UserSession).filter(models.UserSession.session_id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    if session.user and normalize_user_role(session.user.role) == "Super Administrator":
        raise HTTPException(status_code=403, detail="Super Administrator sessions cannot be revoked.")
    if not session.revoked_at:
        session.revoked_at = datetime.now(timezone.utc)
        session.revoke_reason = "administrator_revocation"
        db.commit()
        record_audit_log(db, actor=current_admin.username, action="SESSION_REVOKED", target_type="Session", target_id=session_id, details="Administrator revoked session")
    return {"message": "Session revoked"}
