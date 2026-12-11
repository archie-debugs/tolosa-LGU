"""Feedback: bug reports, suggestions and questions from staff, SB Members and public visitors.

Anyone logged in sends through POST /feedback; a public visitor through POST /public/feedback (rate
limited). A screenshot goes up first through the public upload slot with purpose "feedback". Only the
Super Admin lists feedback, opens screenshots and marks it Read or Resolved.
"""

import os
import secrets
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..auth_jwt import create_download_token, decode_download_token
from ..authentication import ensure_active_user, get_current_user
from ..core import UPLOAD_DIR, normalize_user_role, record_audit_log
from ..database import get_db
from .documents import _public_base_url
from .public_submissions import IMAGE_EXTENSIONS, _iso, _limit, _take_upload
from .settings import max_upload_bytes, require_public_portal, too_large

FEEDBACK_DIR = os.path.join(UPLOAD_DIR, "feedback")
KINDS = ("Bug", "Suggestion", "Question")
STATUSES = ("New", "Read", "Resolved")

router = APIRouter(prefix="/feedback", tags=["feedback"])
public_router = APIRouter(prefix="/public/feedback", tags=["feedback"])


class FeedbackRequest(BaseModel):
    kind: str = Field(..., pattern="^(Bug|Suggestion|Question)$")
    message: str = Field(..., max_length=5000)
    screen: str = Field("", max_length=120)
    name: str = Field("", max_length=120)
    contact: str = Field("", max_length=120)
    tmp_name: str | None = None


class StatusRequest(BaseModel):
    status: str = Field(..., pattern="^(New|Read|Resolved)$")


def view(item: models.Feedback) -> dict:
    return {
        "id": item.id, "kind": item.kind, "message": item.message, "screen": item.screen,
        "username": item.username, "role": item.role, "name": item.name, "contact": item.contact,
        "has_screenshot": bool(item.screenshot_path), "submitted_at": _iso(item.submitted_at),
        "status": item.status, "handled_by": item.handled_by, "handled_at": _iso(item.handled_at),
    }


def _super_admin(user: models.User):
    if normalize_user_role(getattr(user, "role", None)) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Only the Super Admin can read feedback.")


def _store_screenshot(db: Session, tmp_name: str) -> tuple[str, str]:
    tmp_path, original = _take_upload(tmp_name, "feedback")
    try:
        extension = os.path.splitext(original.lower())[1]
        if extension not in IMAGE_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Use a JPG or PNG screenshot.")
        if os.path.getsize(tmp_path) > max_upload_bytes(db):
            raise HTTPException(status_code=400, detail=too_large(db))
        os.makedirs(FEEDBACK_DIR, exist_ok=True)
        stored = os.path.join(FEEDBACK_DIR, f"{secrets.token_hex(12)}{extension}")
        os.replace(tmp_path, stored)
        return stored, original
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def _save(db: Session, payload: FeedbackRequest, user: models.User | None) -> dict:
    message = payload.message.strip()
    if not message:
        raise HTTPException(status_code=400, detail="Write your feedback.")
    path = original = None
    if payload.tmp_name:
        path, original = _store_screenshot(db, payload.tmp_name)
    item = models.Feedback(
        kind=payload.kind, message=message, screen=payload.screen.strip() or None,
        username=user.username if user else None, role=normalize_user_role(user.role) if user else None,
        # A logged-in sender is known by their account; only a visitor's name and contact are kept.
        name=None if user else (payload.name.strip() or None), contact=None if user else (payload.contact.strip() or None),
        screenshot_path=path, original_filename=original,
    )
    db.add(item)
    db.flush()
    record_audit_log(db, actor=user.username if user else "Public", action="FEEDBACK_RECEIVED", target_type="feedback",
                     target_id=str(item.id), details=f"{item.kind} sent{' from ' + item.screen if item.screen else ''}")
    db.commit()
    return {"id": item.id, "status": item.status}


@router.post("")
def send_feedback(payload: FeedbackRequest, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return _save(db, payload, current_user)


@public_router.post("", dependencies=[Depends(require_public_portal)])
def send_public_feedback(payload: FeedbackRequest, request: Request, db: Session = Depends(get_db)):
    _limit(request, "feedback")
    return _save(db, payload, None)


@router.get("")
def list_feedback(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _super_admin(current_user)
    return {"items": [view(item) for item in db.query(models.Feedback).order_by(models.Feedback.id.desc())]}


def _get(db: Session, feedback_id: int) -> models.Feedback:
    item = db.get(models.Feedback, feedback_id)
    if not item:
        raise HTTPException(status_code=404, detail="Feedback not found")
    return item


@router.post("/{feedback_id}/status")
def set_status(feedback_id: int, payload: StatusRequest, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _super_admin(current_user)
    item = _get(db, feedback_id)
    if item.status != payload.status:
        item.status, item.handled_by, item.handled_at = payload.status, current_user.username, datetime.now(timezone.utc)
        record_audit_log(db, actor=current_user.username, action="FEEDBACK_STATUS_CHANGED", target_type="feedback",
                         target_id=str(item.id), details=f"{item.kind} marked {payload.status}")
        db.commit()
    return view(item)


@router.post("/{feedback_id}/screenshot-token")
def screenshot_link(feedback_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _super_admin(current_user)
    item = _get(db, feedback_id)
    if not item.screenshot_path or not os.path.isfile(item.screenshot_path):
        raise HTTPException(status_code=404, detail="No screenshot was sent with this feedback.")
    token = create_download_token({"sub": current_user.username, "feedback_id": feedback_id})
    return {"download_url": f"{_public_base_url()}/feedback/{feedback_id}/screenshot?download_token={quote(token, safe='')}"}


@router.get("/{feedback_id}/screenshot")
def open_screenshot(feedback_id: int, download_token: str = Query(...), db: Session = Depends(get_db)):
    payload = decode_download_token(download_token)
    if payload.get("feedback_id") != feedback_id:
        raise HTTPException(status_code=403, detail="Link does not match this screenshot")
    user = db.query(models.User).filter(models.User.username == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Link user not found")
    ensure_active_user(user)
    _super_admin(user)
    item = _get(db, feedback_id)
    if not item.screenshot_path or not os.path.isfile(item.screenshot_path):
        raise HTTPException(status_code=404, detail="No screenshot was sent with this feedback.")
    return FileResponse(item.screenshot_path, filename=item.original_filename or "screenshot.png", content_disposition_type="inline")
