from datetime import datetime, timedelta, timezone
import csv
import io
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..database import get_db
from .. import models
from ..auth_jwt import create_download_token, decode_download_token
from ..authentication import ensure_active_user, get_current_user
from ..core import LGU_TIMEZONE, describe_audit_details, require_permission
from .documents import _public_base_url

def _entered_datetime(value: str) -> datetime:
    """A date or time typed into a filter, read as LGU local time unless it carries a zone."""
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=LGU_TIMEZONE)


router = APIRouter()


def _derive_status_value(action: str | None) -> str:
    if not action:
        return "Success"
    action_upper = str(action).upper()
    if any(token in action_upper for token in ["FAIL", "ERROR", "DENY", "REJECT", "BLOCK", "EXPIRED"]):
        return "Failed"
    return "Success"


def _filtered_logs(db: Session, *, search=None, user=None, action=None, module=None, target_id=None, status=None,
                   date_range=None, from_date=None, to_date=None, owner_actions=False):
    """The audit log narrowed by the screen's search and filters; no date_range means every date.
    owner_actions: only what System Owner accounts did, the owner log (#214)."""
    query = db.query(models.AuditLog)
    if owner_actions:
        owners = db.query(models.User.username).filter(models.User.role == "System Owner")
        query = query.filter(models.AuditLog.actor.in_(owners.scalar_subquery()))

    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.filter(
            or_(
                models.AuditLog.actor.ilike(like),
                models.AuditLog.action.ilike(like),
                models.AuditLog.target_type.ilike(like),
                models.AuditLog.target_id.ilike(like),
                models.AuditLog.details.ilike(like),
            )
        )

    if user:
        query = query.filter(models.AuditLog.actor == user)
    if action:
        query = query.filter(models.AuditLog.action == action)
    if module:
        query = query.filter(models.AuditLog.target_type == module)
    if target_id:
        query = query.filter(models.AuditLog.target_id == target_id)
    if status:
        normalized_status = str(status).strip().lower()
        if normalized_status == "failed":
            query = query.filter(
                or_(
                    models.AuditLog.action.ilike("%fail%"),
                    models.AuditLog.action.ilike("%error%"),
                    models.AuditLog.action.ilike("%deny%"),
                    models.AuditLog.action.ilike("%reject%"),
                    models.AuditLog.action.ilike("%expired%"),
                )
            )
        elif normalized_status == "success":
            query = query.filter(
                ~or_(
                    models.AuditLog.action.ilike("%fail%"),
                    models.AuditLog.action.ilike("%error%"),
                    models.AuditLog.action.ilike("%deny%"),
                    models.AuditLog.action.ilike("%reject%"),
                    models.AuditLog.action.ilike("%expired%"),
                )
            )

    now = datetime.now(timezone.utc)
    if date_range == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end = now.replace(hour=23, minute=59, second=59, microsecond=999999)
        query = query.filter(models.AuditLog.created_at >= start, models.AuditLog.created_at <= end)
    elif date_range == "yesterday":
        day = (now - timedelta(days=1)).date()
        start = datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc)
        end = datetime.combine(day, datetime.max.time().replace(tzinfo=timezone.utc), tzinfo=timezone.utc)
        query = query.filter(models.AuditLog.created_at >= start, models.AuditLog.created_at <= end)
    elif date_range == "last_7_days":
        start = now - timedelta(days=6)
        query = query.filter(models.AuditLog.created_at >= start)
    elif date_range == "last_30_days":
        start = now - timedelta(days=29)
        query = query.filter(models.AuditLog.created_at >= start)
    elif date_range == "this_month":
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        query = query.filter(models.AuditLog.created_at >= start)
    elif date_range == "last_month":
        first_of_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last_month = first_of_this_month - timedelta(days=1)
        start = last_month.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end = first_of_this_month - timedelta(microseconds=1)
        query = query.filter(models.AuditLog.created_at >= start, models.AuditLog.created_at <= end)
    elif date_range == "custom_range":
        if from_date:
            try:
                from_dt = _entered_datetime(from_date)
                query = query.filter(models.AuditLog.created_at >= from_dt)
            except ValueError:
                pass
        if to_date:
            try:
                to_dt = _entered_datetime(to_date)
                query = query.filter(models.AuditLog.created_at <= to_dt)
            except ValueError:
                pass
    # all_time: no date filter
    return query, now


@router.get("/audit/logs")
def list_audit_logs(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    page: int = Query(1, ge=1),
    limit: int = Query(25, ge=1, le=100),
    search: str | None = Query(None),
    date_range: str | None = Query("today"),
    user: str | None = Query(None),
    action: str | None = Query(None),
    module: str | None = Query(None),
    target_id: str | None = Query(None),
    affected_document: str | None = Query(None),
    affected_account: str | None = Query(None),
    status: str | None = Query(None),
    from_date: str | None = Query(None),
    to_date: str | None = Query(None),
    owner_actions: bool = Query(False),
):
    require_permission(current_user, "view_audit_logs")

    query, now = _filtered_logs(db, search=search, user=user, action=action, module=module,
                                target_id=target_id or affected_document or affected_account, status=status,
                                date_range=date_range, from_date=from_date, to_date=to_date, owner_actions=owner_actions)

    total = query.count()
    pages = max(1, (total + limit - 1) // limit) if total else 1
    page = min(page, pages)
    offset = (page - 1) * limit

    audit_logs = query.order_by(models.AuditLog.created_at.desc()).offset(offset).limit(limit).all()

    all_logs = db.query(models.AuditLog).all()
    total_activities = len(all_logs)
    today = sum(1 for item in all_logs if item.created_at and item.created_at.date() == now.date())
    week_start = now.date() - timedelta(days=now.weekday())
    this_week = sum(1 for item in all_logs if item.created_at and item.created_at.date() >= week_start)
    this_month = sum(1 for item in all_logs if item.created_at and item.created_at.year == now.year and item.created_at.month == now.month)
    failed_actions = sum(1 for item in all_logs if _derive_status_value(item.action) == "Failed")

    all_items = [
        {
            "id": audit_log.id,
            "created_at": audit_log.created_at.isoformat() if audit_log.created_at else None,
            "actor": audit_log.actor,
            "action": audit_log.action,
            "target": (
                f"{audit_log.target_type}:{audit_log.target_id}"
                if audit_log.target_type or audit_log.target_id
                else None
            ),
            "target_type": audit_log.target_type,
            "target_id": audit_log.target_id,
            "details": describe_audit_details(audit_log.action, audit_log.details)[1],
            "module": audit_log.target_type,
            # An older bulk registration that registered nothing counts as Failed, like new ones.
            "status": _derive_status_value(describe_audit_details(audit_log.action, audit_log.details)[0]),
            "role": None,
            "ip_address": None,
            "metadata": {},
        }
        for audit_log in audit_logs
    ]

    return {
        "page": page,
        "limit": limit,
        "total": total,
        "pages": pages,
        "items": all_items,
        "summary": {
            "total_activities": total_activities,
            "today": today,
            "this_week": this_week,
            "this_month": this_month,
            "failed_actions": failed_actions,
        },
        "filters": {
            "users": sorted({item.actor for item in all_logs if item.actor}),
            "modules": sorted({item.target_type for item in all_logs if item.target_type}),
            "actions": sorted({item.action for item in all_logs if item.action}),
            "statuses": ["Success", "Failed"],
        },
    }


EXPORT_FILTERS = ("search", "user", "action", "module", "target_id", "status", "date_range", "from_date", "to_date", "owner_actions")


class ExportLinkRequest(BaseModel):
    """The screen's search and filters, as it sends them to /audit/logs."""
    search: str | None = None
    user: str | None = None
    action: str | None = None
    module: str | None = None
    target_id: str | None = None
    status: str | None = None
    date_range: str | None = None
    from_date: str | None = None
    to_date: str | None = None
    owner_actions: bool | None = None


def _export_csv(db: Session, **filters) -> StreamingResponse:
    """Every entry the filters match, newest first, as audit_logs.csv. From and To without a date range
    still narrow it, as they did before the date range was added."""
    if not filters.get("date_range") and (filters.get("from_date") or filters.get("to_date")):
        filters["date_range"] = "custom_range"
    query, _ = _filtered_logs(db, **filters)
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["id", "created_at", "actor", "action", "target_type", "target_id", "status", "details"])
    for item in query.order_by(models.AuditLog.created_at.desc()).all():
        shown_action, shown_details = describe_audit_details(item.action, item.details)
        writer.writerow([
            item.id,
            item.created_at.isoformat() if item.created_at else "",
            item.actor,
            item.action,
            item.target_type or "",
            item.target_id or "",
            _derive_status_value(shown_action),
            shown_details or "",
        ])
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_logs.csv", "Cache-Control": "no-store"},
    )


@router.get("/audit/logs/export")
def export_audit_logs(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
    search: str | None = Query(None),
    user: str | None = Query(None),
    action: str | None = Query(None),
    module: str | None = Query(None),
    target_id: str | None = Query(None),
    status: str | None = Query(None),
    date_range: str | None = Query(None),
    from_date: str | None = Query(None),
    to_date: str | None = Query(None),
    owner_actions: bool = Query(False),
):
    require_permission(current_user, "export_audit_logs")
    return _export_csv(db, search=search, user=user, action=action, module=module, target_id=target_id, status=status,
                       date_range=date_range, from_date=from_date, to_date=to_date, owner_actions=owner_actions)


@router.post("/audit/logs/export/link")
def create_export_link(payload: ExportLinkRequest, current_user: models.User = Depends(get_current_user)):
    """A short-lived link to the CSV for the viewer's browser to download, since it can't send the app's sign-in."""
    require_permission(current_user, "export_audit_logs")
    filters = {key: value for key, value in payload.model_dump().items() if value not in (None, "")}
    token = create_download_token({"sub": current_user.username, "audit_export": filters})
    return {"url": f"{_public_base_url()}/audit/logs/export/file?download_token={quote(token, safe='')}"}


@router.get("/audit/logs/export/file")
def export_audit_logs_by_link(download_token: str = Query(...), db: Session = Depends(get_db)):
    payload = decode_download_token(download_token)
    filters = payload.get("audit_export")
    if not isinstance(filters, dict):
        raise HTTPException(status_code=403, detail="Link is not an audit log export link")
    user = db.query(models.User).filter(models.User.username == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Link user not found")
    ensure_active_user(user)
    require_permission(user, "export_audit_logs")
    return _export_csv(db, **{key: filters.get(key) for key in EXPORT_FILTERS})
