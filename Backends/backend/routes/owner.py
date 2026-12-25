"""The System Owner's routes (#206). Only owners, only from the owner app (authentication.owner_may_open)."""
import importlib.util
import json
import os
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import backups, login_lockout, models
from ..core import UPLOAD_DIR, describe_audit_details, get_current_owner, get_password_hash, is_temporary_email, normalize_user_role, record_audit_log
from ..database import engine, get_db
from ..schema import run_database_migrations
from .audit import _filtered_logs
from .auth import EMAIL_PATTERN, _revoke_user_sessions, validate_reset_password
from .settings import OWNER_SETTINGS, OWNER_SWITCHES, _load_settings, store_setting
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
    """At first sign-in they verify the Gmail with Google (authentication.must_verify_gmail), then change the
    temporary password (must_change_password)."""
    full_name, username, email = payload.full_name.strip(), payload.username.strip(), payload.email.strip()
    if not full_name or not username:
        raise HTTPException(status_code=400, detail="Name and username are required.")
    if not EMAIL_PATTERN.match(email) or is_temporary_email(email):
        raise HTTPException(status_code=400, detail="Enter the person's own Gmail.")
    validate_reset_password(payload.password, username)
    if db.query(models.User).filter(models.User.username == username).first():
        raise HTTPException(status_code=409, detail=f"Username '{username}' already exists")
    user = models.User(username=username, hashed_password=get_password_hash(payload.password), full_name=full_name,
                       email=email, role="Administrator", permissions=str(["*"]), status="Active", is_active=True,
                       must_change_password=True)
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


# --- Backups and technical settings (#212) ---

def _backup_script():
    """scripts/backup.py, the same code the nightly task runs (scripts is not a package)."""
    path = Path(__file__).resolve().parents[3] / "scripts" / "backup.py"
    spec = importlib.util.spec_from_file_location("sb_tolosa_backup_script", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_backing_up = threading.Lock()


def _backup_row(folder, mirror):
    try:
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {}
    kind = next((kind for kind in ("manual", "nightly", "before_restore") if f"_{kind}" in folder.name), "other")
    return {"name": folder.name, "kind": kind, "created_at": manifest.get("created_at"),
            "mirrored": bool(mirror) and (Path(mirror) / folder.name).is_dir(),
            "size_bytes": (manifest.get("dump_bytes") or 0) + (manifest.get("storage_bytes") or 0),
            "storage_files": manifest.get("storage_files"), "complete": bool(manifest)}


@router.get("/backups")
def list_backups(owner: models.User = Depends(get_current_owner)):
    """Finished backup folders, newest first, and whether each was copied to the mirror."""
    dest, mirror = backups.BACKUP_DIR, backups.BACKUP_MIRROR_DIR
    folders = [path for path in dest.iterdir() if path.is_dir() and not path.name.endswith(".partial")] if dest.is_dir() else []
    rows = sorted((_backup_row(folder, mirror) for folder in folders), key=lambda row: (row["created_at"] or "", row["name"]), reverse=True)
    return {"backup_dir": str(dest), "mirror_dir": str(mirror) if mirror else None, "running": _backing_up.locked(), "backups": rows}


@router.post("/backups")
def back_up_now(db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """Runs the nightly backup now, as a _manual folder (never removed by the nightly clean-up), then mirrors it."""
    if not _backing_up.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A backup is already running. Wait for it to finish.")
    try:
        script = _backup_script()
        database_url = os.getenv("DATABASE_URL", "").strip()
        try:
            if not database_url:
                raise script.BackupFailed("DATABASE_URL is not set in .env")
            folder = script.run_backup(database_url, UPLOAD_DIR, backups.BACKUP_DIR, kind="manual")
        except script.BackupFailed as exc:
            record_audit_log(db, actor=owner.username, action="OWNER_BACKUP_FAILED", target_type="Backup",
                             target_id="manual", details=f"Back up now failed: {exc}")
            raise HTTPException(status_code=500, detail=f"The backup failed: {exc}") from exc
        mirror_problem = None
        if backups.BACKUP_MIRROR_DIR:
            try:
                script.mirror_backup(folder, backups.BACKUP_MIRROR_DIR)
            except script.BackupFailed as exc:
                mirror_problem = str(exc)
        record_audit_log(db, actor=owner.username, action="OWNER_BACKUP_CREATED", target_type="Backup", target_id=folder.name,
                         details=f"{owner.username} backed up now: {folder.name}"
                                 + (f"; copying it to the mirror failed: {mirror_problem}" if mirror_problem else ""))
        return {**_backup_row(folder, backups.BACKUP_MIRROR_DIR), "mirror_problem": mirror_problem}
    finally:
        _backing_up.release()


@router.get("/settings")
def get_owner_settings(db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    settings = _load_settings(db)
    return {key: settings[key] for key in OWNER_SETTINGS}


@router.put("/settings")
def set_owner_settings(payload: dict, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """Session timeout, largest upload, allowed file types and retention; each change is in the owner log."""
    unknown = set(payload) - set(OWNER_SETTINGS)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Not an owner setting: {sorted(unknown)[0]}")
    current = _load_settings(db)
    for key, value in payload.items():
        if value != current[key]:
            store_setting(db, key, value, owner.username, action="OWNER_SETTING_CHANGED")
    db.commit()
    return get_owner_settings(db, owner)


# --- Owner log (#214): what owner accounts did; Administrators read it at /audit/logs?owner_actions=true ---

@router.get("/log")
def owner_log(date_range: str = "last_30_days", action: str | None = None, from_date: str | None = None,
              to_date: str | None = None, limit: int = 200, db: Session = Depends(get_db),
              owner: models.User = Depends(get_current_owner)):
    """Newest first; `actions` lists every kind in the whole owner log, for the filter."""
    query, _ = _filtered_logs(db, owner_actions=True, action=action or None, date_range=date_range,
                              from_date=from_date, to_date=to_date)
    rows = query.order_by(models.AuditLog.created_at.desc()).limit(max(1, min(limit, 500))).all()
    kinds, _ = _filtered_logs(db, owner_actions=True)
    return {"items": [{"created_at": row.created_at.isoformat() if row.created_at else None, "actor": row.actor,
                       "action": row.action, "target": row.target_id,
                       "details": describe_audit_details(row.action, row.details)[1]} for row in rows],
            "actions": sorted({row.action for row in kinds.with_entities(models.AuditLog.action).distinct()})}


# --- Restore (#213) ---

class RestoreRequest(BaseModel):
    confirm: str


def _backup_folder(name):
    folder = backups.BACKUP_DIR / name
    if Path(name).name != name or name.endswith(".partial") or not (folder / "manifest.json").is_file():
        raise HTTPException(status_code=404, detail="That backup isn't in the list.")
    return folder


@router.post("/backups/{name}/restore")
def restore(name: str, payload: RestoreRequest, db: Session = Depends(get_db), owner: models.User = Depends(get_current_owner)):
    """Maintenance Mode on, a _before_restore backup of right now (the way back), then the database and the
    document files from `name`. Maintenance Mode is turned on again afterwards (the backup had its own value),
    and the owner turns it off once they have checked the system. Everyone, the owner too, signs in again."""
    if payload.confirm != "RESTORE":
        raise HTTPException(status_code=400, detail="Type RESTORE to confirm.")
    folder, actor = _backup_folder(name), owner.username  # the owner row goes stale once the database is replaced
    if not _backing_up.acquire(blocking=False):
        raise HTTPException(status_code=409, detail="A backup or restore is already running. Wait for it to finish.")
    try:
        script = _backup_script()
        database_url = os.getenv("DATABASE_URL", "").strip()
        store_setting(db, "maintenance_mode", True, actor, action="OWNER_SWITCH_CHANGED")
        db.commit()
        try:
            if not database_url:
                raise script.BackupFailed("DATABASE_URL is not set in .env")
            safety = script.run_backup(database_url, UPLOAD_DIR, backups.BACKUP_DIR, kind="before_restore")
        except script.BackupFailed as exc:
            record_audit_log(db, actor=actor, action="OWNER_RESTORE_FAILED", target_type="Backup", target_id=name,
                             details=f"Not restored: the backup of the current state failed ({exc}). Nothing was changed.")
            raise HTTPException(status_code=500, detail=f"Nothing was changed: the backup of right now failed ({exc}).") from exc
        if backups.BACKUP_MIRROR_DIR:
            try:
                script.mirror_backup(safety, backups.BACKUP_MIRROR_DIR)
            except script.BackupFailed:
                pass  # the local copy is the way back; the failure is in backup.log and on the Status screen
        db.close()
        engine.dispose()  # this process's pooled connections, so the restore isn't waiting on them
        try:
            script.restore_backup(database_url, UPLOAD_DIR, folder)
            run_database_migrations()  # an older backup has an older schema
        except Exception as exc:
            db.rollback()
            store_setting(db, "maintenance_mode", True, actor, action="OWNER_SWITCH_CHANGED")  # in case it half-ran
            db.commit()
            record_audit_log(db, actor=actor, action="OWNER_RESTORE_FAILED", target_type="Backup", target_id=name,
                             details=f"Restoring {name} failed: {exc}. The state just before is in {safety.name}.")
            raise HTTPException(status_code=500, detail=f"The restore failed: {exc} To go back, restore {safety.name}.") from exc
        store_setting(db, "maintenance_mode", True, actor, action="OWNER_SWITCH_CHANGED")
        db.commit()
        record_audit_log(db, actor=actor, action="OWNER_RESTORED", target_type="Backup", target_id=name,
                         details=f"{actor} restored {name}; the state just before is in {safety.name}")
        return {"restored": name, "safety_backup": safety.name}
    finally:
        _backing_up.release()
