import os
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from .. import models
from ..backups import backup_health
from ..core import get_current_admin_user
from ..database import engine, get_db
from ..routes.analytics import _storage_information

router = APIRouter()


def _status_from_bool(value: bool) -> str:
    return "operational" if value else "warning"


@router.get("/")
def root():
    return {"status": "SB Tolosa System Engine Live"}


@router.get("/system-health")
def system_health(
    db: Session = Depends(get_db),
    current_admin: models.User = Depends(get_current_admin_user),
):
    return health_report(db, current_admin.username)


def health_report(db: Session, username: str) -> dict:
    """Database, storage, audit, backup, sign-in and maintenance, each operational, warning or unavailable."""
    maintenance_mode = False
    try:
        maintenance_setting = db.query(models.SystemSetting).filter(models.SystemSetting.key == "maintenance_mode").first()
        if maintenance_setting is not None and maintenance_setting.value is not None:
            maintenance_mode = str(maintenance_setting.value).strip().lower() == "true"
    except Exception:
        maintenance_mode = False

    db_status = "operational"
    db_detail = "Database connection healthy"
    migration_version = None
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception as exc:
        db_status = "unavailable"
        db_detail = str(exc)
    else:
        # The Alembic revision the database is on; None when it was never stamped.
        try:
            with engine.connect() as connection:
                migration_version = connection.execute(text("SELECT version_num FROM alembic_version LIMIT 1")).scalar()
        except Exception:
            migration_version = None

    storage = _storage_information()
    storage_status = str(storage.get("status") or "warning").lower()
    if storage_status not in {"operational", "ok", "healthy"}:
        storage_status = "warning" if storage_status != "unavailable" else "unavailable"

    audit_failures = db.query(models.AuditLog).filter(
        models.AuditLog.action.ilike("%fail%")
        | models.AuditLog.action.ilike("%error%")
        | models.AuditLog.action.ilike("%deny%")
        | models.AuditLog.action.ilike("%reject%")
        | models.AuditLog.action.ilike("%expired%")
    ).count()
    audit_status = "operational" if audit_failures == 0 else "warning"

    components = {
        "database": {
            "status": db_status,
            "detail": db_detail,
        },
        "storage": {
            "status": storage_status,
            "detail": storage,
        },
        "audit": {
            "status": audit_status,
            "detail": {"failed_events": audit_failures},
        },
        "backup": backup_health(),
        "authentication": {
            "status": "operational",
            "detail": {"authenticated_user": username},
        },
        "maintenance": {
            "status": _status_from_bool(not maintenance_mode),
            "detail": {"maintenance_mode": maintenance_mode},
        },
    }

    component_states = [component["status"] for component in components.values()]
    if any(status == "unavailable" for status in component_states):
        overall_status = "degraded"
    elif any(status == "warning" for status in component_states):
        overall_status = "warning"
    else:
        overall_status = "operational"

    return {
        "status": overall_status,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "maintenance_mode": maintenance_mode,
        "migration_version": migration_version,
        "components": components,
        "alerts": [
            {"component": "maintenance", "message": "Maintenance mode is enabled"}
        ] if maintenance_mode else [],
    }
