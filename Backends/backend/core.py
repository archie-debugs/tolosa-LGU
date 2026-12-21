import ast
from fastapi import Depends, HTTPException
from passlib.context import CryptContext
from sqlalchemy.orm import Session
from datetime import date, datetime, timedelta, timezone
import os
import json
import re
import tempfile
from . import models
from .authentication import get_current_user_for_user_management
from .database import get_db

# Current guidance for pbkdf2-sha256 is 600,000 rounds. Older, weaker hashes count as needing an
# update and are re-hashed at the next successful login. Tests set fewer rounds to run quickly.
PASSWORD_HASH_ROUNDS = int(os.getenv("PASSWORD_HASH_ROUNDS", "600000"))
pwd_context = CryptContext(
    schemes=["pbkdf2_sha256"], deprecated="auto",
    pbkdf2_sha256__default_rounds=PASSWORD_HASH_ROUNDS, pbkdf2_sha256__min_rounds=PASSWORD_HASH_ROUNDS,
)


def _default_document_storage_dir() -> str:
    base = os.getenv("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "sb_tolosa_tracking", "documents")


# Stored attachments are official records, so they live in a persistent folder outside the
# repository (DOCUMENT_STORAGE_DIR, or a per-user application data folder). Only in-progress
# browser uploads belong in the system temp area, which the OS may clean at any time.
UPLOAD_DIR = os.path.abspath(os.getenv("DOCUMENT_STORAGE_DIR", "").strip() or _default_document_storage_dir())
TEMP_UPLOAD_DIR = os.path.abspath(
    os.getenv("TEMP_UPLOAD_DIR", "").strip() or os.path.join(tempfile.gettempdir(), "sb_tolosa_tracking", "tmp")
)
# Attachments stored before DOCUMENT_STORAGE_DIR existed; scripts/migrate_attachment_storage.py moves them.
LEGACY_UPLOAD_DIR = os.path.abspath(os.path.join(tempfile.gettempdir(), "sb_tolosa_tracking", "uploads"))


def get_password_hash(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def bulk_registration_audit(submitted: int, created: int, failures: list) -> tuple[str, str]:
    """(action, details) for a bulk registration: a sentence a person can read, and a _FAILED action
    when nothing was registered, so the audit log shows it as Failed."""
    action = "BULK_DOCUMENT_REGISTRATION_FAILED" if failures and not created else "BULK_DOCUMENT_REGISTRATION"
    text = f"Registered {created} of {submitted} document(s)."
    if failures:
        reasons = "; ".join(f"{(f or {}).get('filename') or 'a file'}: {(f or {}).get('reason') or 'unknown reason'}" for f in failures)
        text += f" Not registered: {reasons}"
    return action, text


def describe_audit_details(action: str | None, details: str | None) -> tuple[str | None, str | None]:
    """Older bulk-registration entries stored their details as JSON; show them as the same sentence."""
    if (action or "") != "BULK_DOCUMENT_REGISTRATION" or not (details or "").startswith("{"):
        return action, details
    try:
        data = json.loads(details)
        return bulk_registration_audit(int(data["submitted"]), int(data["created"]), list(data.get("failures") or []))
    except (ValueError, KeyError, TypeError):
        return action, details


def record_audit_log(
    db: Session,
    *,
    actor: str,
    action: str,
    target_type: str | None = None,
    target_id: str | None = None,
    details: str | None = None,
    commit: bool = True,
):
    """Record an audit entry.

    By default the entry is committed immediately, together with anything else pending in
    the session; that keeps denial and failure entries even when the caller then raises.
    Pass commit=False inside a multi-step write so the entry commits (or rolls back) with
    the caller's own transaction.
    """
    audit_log = models.AuditLog(
        actor=actor,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details,
    )
    db.add(audit_log)
    if not commit:
        db.flush()
        return audit_log
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(audit_log)
    return audit_log


OWNER_ROLE = "System Owner"


def _ensure_first_account(role, env_prefix, permissions, action) -> None:
    """Create the first `role` account from <env_prefix>_USERNAME/<env_prefix>_PASSWORD.

    Runs only while no active `role` account exists, and never modifies existing
    accounts, so it cannot reset a password or re-enable a deactivated user.
    """
    from .database import SessionLocal

    db = SessionLocal()
    try:
        has_active = db.query(models.User.id).filter(
            models.User.role == role,
            models.User.is_active.is_(True),
            models.User.status == "Active",
        ).first() is not None
        if has_active:
            return

        username = os.getenv(f"{env_prefix}_USERNAME", "").strip()
        password = os.getenv(f"{env_prefix}_PASSWORD", "")
        if not username or not password:
            print(
                f"WARNING: No active {role} exists. Set {env_prefix}_USERNAME and "
                f"{env_prefix}_PASSWORD to create one at startup."
            )
            return
        if len(password) < 8:
            raise RuntimeError(f"{env_prefix}_PASSWORD must be at least 8 characters")
        if db.query(models.User.id).filter(models.User.username == username).first() is not None:
            raise RuntimeError(
                f"{env_prefix}_USERNAME '{username}' already belongs to an account; "
                "activate it or choose a different username"
            )

        db.add(models.User(
            username=username,
            hashed_password=get_password_hash(password),
            role=role,
            permissions=str(permissions),
            status="Active",
            is_active=True,
            full_name=f"Initial {role}",
        ))
        db.commit()
        record_audit_log(
            db,
            actor="System",
            action=action,
            target_type="User",
            target_id=username,
            details=f"Initial {role} created from environment configuration",
        )
    finally:
        db.close()


def ensure_default_super_admin_account() -> None:
    _ensure_first_account("Administrator", "INITIAL_ADMIN", ["*"], "INITIAL_SUPER_ADMIN_CREATED")


def ensure_default_owner_account() -> None:
    """The first System Owner (#208), from INITIAL_OWNER_USERNAME/INITIAL_OWNER_PASSWORD."""
    _ensure_first_account(OWNER_ROLE, "INITIAL_OWNER", [], "INITIAL_OWNER_CREATED")


# The System Owner is not in DEFAULT_ROLE_PERMISSIONS, so Users & Roles never offers it.
VALID_ROLES = {"Administrator", "Employee", "SB Member", OWNER_ROLE}
LEGACY_ROLE_MAP = {
    "admin": "Administrator",
    "administrator": "Administrator",
    "super administrator": "Administrator",  # the name until #207
    "employee": "Employee",
    "sb member": "SB Member",
    "staff": "Employee",
    "secretary / vice mayor": "Employee",
    "secretary": "Employee",
}
DEFAULT_ROLE_PERMISSIONS = {
    "Administrator": ["*"],
    "Employee": [
        "view_dashboard",
        "view_documents",
        "search_documents",
        "filter_documents",
        "view_document_details",
        "pass_office_documents",
        "edit_documents",
        "register_documents",
        "archive_documents",
        "restore_documents",
        "import_documents",
        "export_documents",
        "download_documents",
        "print_documents",
        "update_document_status",
        "generate_qr_codes",
        "print_qr_codes",
        "view_qr_tracking",
        "set_documents_for_sb_members",
        "manage_members_and_committees",
        "change_measure_stage",
        "manage_sessions",
        "view_audit_logs",
        "export_audit_logs",
        "view_analytics",
        "export_analytics",
    ],
    "SB Member": [
        "view_documents",
        "search_documents",
        "filter_documents",
        "view_document_details",
        "download_documents",
        "print_documents",
    ],
}

# "Today" for Today's Documents is the LGU's calendar day, not the server's or UTC's.
# The Philippines is UTC+8 all year (no daylight saving).
LGU_UTC_OFFSET_HOURS = float(os.getenv("LGU_UTC_OFFSET_HOURS", "8"))
LGU_TIMEZONE = timezone(timedelta(hours=LGU_UTC_OFFSET_HOURS))


def lgu_today() -> date:
    return datetime.now(LGU_TIMEZONE).date()

USER_MANAGEMENT_PERMISSIONS = {
    "view_users",
    "create_users",
    "edit_users",
    "reset_passwords",
    "activate_users",
    "deactivate_users",
    "delete_users",
    "assign_roles",
    "manage_permissions",
}
UI_PERMISSIONS = {
    "delete_documents",
    "modify_system_settings",
    "manage_public_visibility",
    "handle_public_submissions",
}
OFFICE_WORKFLOW_PERMISSIONS = {
    "view_office_documents",
    "search_office_documents",
    "view_office_document_details",
    "scan_qr",
    "pass_office_documents",
    "confirm_document_receipt",
    "view_office_history",
}
# Every employee except an office user has these, and they cannot be turned off.
EMPLOYEE_BASE_PERMISSIONS = frozenset({
    "view_documents",
    "search_documents",
    "filter_documents",
    "view_document_details",
    "download_documents",
    "print_documents",
})
VALID_PERMISSIONS = {
    permission
    for permissions in DEFAULT_ROLE_PERMISSIONS.values()
    for permission in permissions
    if permission != "*"
} | USER_MANAGEMENT_PERMISSIONS | UI_PERMISSIONS | OFFICE_WORKFLOW_PERMISSIONS

# Shown on the public homepage until an Administrator edits them in Settings.
DEFAULT_HOMEPAGE_ANNOUNCEMENTS = [
    {"category": "PUBLIC NOTICE", "title": "Public sessions and notices", "date": "", "details": ""},
    {"category": "LEGISLATIVE UPDATE", "title": "Official records and updates", "date": "", "details": ""},
]

DEFAULT_SYSTEM_SETTINGS = {
    # Shown on the login page, the public pages' footer and the browser tab.
    "organization_name": "Municipality of Tolosa",
    "system_name": "Legislative Document Tracking Management System",
    # Organization Information: shown on the public homepage (and the login page, for the logo).
    "organization_address": "Municipal Hall, Tolosa, Leyte",
    "contact_phone": "",
    "contact_email": "",
    # Technical Support: who staff contact when the system has a problem; shown in Settings → About.
    "support_email": "",
    "support_phone": "",
    "organization_logo": "",  # a PNG as base64, set through POST /system-settings/logo; "" keeps the seal
    "public_portal_enabled": True,
    "maintenance_mode": False,
    "session_timeout_minutes": 60,
    "upload_max_size_mb": 25,
    # How long a document may be in transit (sent, not yet received) before it counts as overdue.
    "transit_overdue_hours": 24,
    "allowed_file_types": ["pdf", "doc", "docx", "jpg", "jpeg", "png"],
    "homepage_announcements": DEFAULT_HOMEPAGE_ANNOUNCEMENTS,
    # How many months an archived document of each type is kept before it is due for deletion; None keeps it permanently.
    "retention_months": {"Ordinance": None, "Resolution": 120, "Letter Request": 10},
}

SYSTEM_SETTING_TYPES = {
    "organization_name": str,
    "system_name": str,
    "organization_address": str,
    "contact_phone": str,
    "contact_email": str,
    "support_email": str,
    "support_phone": str,
    "organization_logo": str,
    "public_portal_enabled": bool,
    "maintenance_mode": bool,
    "session_timeout_minutes": int,
    "upload_max_size_mb": int,
    "transit_overdue_hours": int,
    "allowed_file_types": list,
    "homepage_announcements": list,
    "retention_months": dict,
}

ROLE_DEFINITIONS = {
    role: tuple(permissions)
    for role, permissions in DEFAULT_ROLE_PERMISSIONS.items()
}


def normalize_user_role(role: str | None) -> str:
    # A missing role must never grant access: return "" so role and permission checks fail closed.
    if role is None:
        return ""
    normalized = str(role).strip()
    if not normalized:
        return ""
    lowered = normalized.lower()
    if lowered in LEGACY_ROLE_MAP:
        return LEGACY_ROLE_MAP[lowered]
    for valid_role in VALID_ROLES:
        if valid_role.lower() == lowered:
            return valid_role
    return normalized


def normalize_permission_name(permission: str | None) -> str:
    if permission is None:
        return ""
    return str(permission).strip().lower().replace(" ", "_")


def normalize_permissions(value) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return set()
        parsed = None
        if text.startswith("[") or text.startswith("{"):
            try:
                parsed = json.loads(text)
            except Exception:
                try:
                    parsed = ast.literal_eval(text)
                except Exception:
                    parsed = None
        if parsed is None:
            parsed = [item.strip() for item in re.split(r"[\s,]+", text) if item.strip()]
        if isinstance(parsed, str):
            parsed = [parsed]
        if isinstance(parsed, (list, tuple, set)):
            return {normalize_permission_name(item) for item in parsed}
        if isinstance(parsed, dict):
            return {normalize_permission_name(item) for item in parsed.keys()}
        return {normalize_permission_name(str(parsed))}
    if isinstance(value, (list, tuple, set)):
        return {normalize_permission_name(item) for item in value}
    if isinstance(value, dict):
        return {normalize_permission_name(item) for item in value.keys()}
    return {normalize_permission_name(str(value))}


def validate_permissions(value) -> list[str]:
    permissions = normalize_permissions(value)
    invalid = sorted(permission for permission in permissions if permission not in VALID_PERMISSIONS and permission != "*")
    if invalid:
        raise HTTPException(status_code=400, detail=f"Unknown permission(s): {', '.join(invalid)}")
    return sorted(permissions)


def get_default_permissions_for_role(role: str | None) -> list[str]:
    normalized = normalize_user_role(role)
    return list(DEFAULT_ROLE_PERMISSIONS.get(normalized, []))


# A new account gets a placeholder email the user replaces with their own and verifies with Google
# in Settings. ".invalid" is reserved (RFC 2606), so mail to it can never reach anyone.
TEMPORARY_EMAIL_DOMAIN = "temporary.sbtolosa.invalid"


def temporary_email(username: str) -> str:
    return f"{re.sub(r'[^A-Za-z0-9._-]', '-', username)}@{TEMPORARY_EMAIL_DOMAIN}"


def is_temporary_email(email) -> bool:
    return str(email or "").strip().lower().endswith("@" + TEMPORARY_EMAIL_DOMAIN)


def is_office_user(role, office_id, permissions) -> bool:
    """An office user account: an Employee with an office and nothing beyond the office workflow
    permissions. It may only ever hold office permissions."""
    return (normalize_user_role(role) == "Employee" and office_id not in (None, "")
            and normalize_permissions(permissions) <= OFFICE_WORKFLOW_PERMISSIONS)


def is_outside_office(office) -> bool:
    """An office that isn't the main office: its employees only ever get office permissions."""
    return office is not None and not getattr(office, "is_main", False)


def in_outside_office(user) -> bool:
    return normalize_user_role(getattr(user, "role", None)) == "Employee" and is_outside_office(getattr(user, "office", None))


def user_has_permission(user: models.User, permission: str) -> bool:
    if user is None:
        return False
    role = normalize_user_role(getattr(user, "role", None))
    if role == "Administrator":
        return True
    if role not in VALID_ROLES or role == OWNER_ROLE:  # owners do no office work, whatever is saved
        return False
    normalized_permission = normalize_permission_name(permission)
    if normalized_permission in OFFICE_WORKFLOW_PERMISSIONS and (
        role != "Employee" or getattr(user, "office_id", None) is None
    ):
        return False
    # An outside office only works its own documents, whatever was saved on the account.
    if normalized_permission not in OFFICE_WORKFLOW_PERMISSIONS and in_outside_office(user):
        return False
    # SB Members are read-only, whatever was saved on their account.
    if role == "SB Member" and normalized_permission not in DEFAULT_ROLE_PERMISSIONS["SB Member"]:
        return False
    permissions = normalize_permissions(getattr(user, "permissions", None))
    if "*" in permissions:
        return True
    return normalized_permission in permissions


def get_current_admin_user(current_user: models.User = Depends(get_current_user_for_user_management)):
    if normalize_user_role(current_user.role) != "Administrator":
        raise HTTPException(status_code=403, detail="Administrator access required")
    return current_user


def require_user_management_permission(permission: str):
    def dependency(current_user: models.User = Depends(get_current_user_for_user_management)):
        require_permission(current_user, permission)
        return current_user

    return dependency


def require_user_role(user: models.User, allowed_roles: set[str]):
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if normalize_user_role(getattr(user, "role", None)) == "Administrator":
        return
    if normalize_user_role(getattr(user, "role", None)) not in allowed_roles:
        raise HTTPException(status_code=403, detail="Access denied")


def require_permission(user: models.User, permission: str):
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    if normalize_user_role(getattr(user, "role", None)) == "Administrator":
        return
    if not user_has_permission(user, permission):
        raise HTTPException(status_code=403, detail="Permission denied")


def get_current_owner(current_user: models.User = Depends(get_current_user_for_user_management)):
    """For owner-only routes (#206): System Owners only, never Administrators."""
    if normalize_user_role(current_user.role) != OWNER_ROLE:
        raise HTTPException(status_code=403, detail="System Owner access required")
    return current_user


def is_owner(user) -> bool:
    return normalize_user_role(getattr(user, "role", None)) == OWNER_ROLE
