"""Complaints and documents sent in from the public site, and how their senders track them.

A sender has no account. Their tracking link and QR hold the submission's secret token; the
reference number only works together with the contact they gave. The tracking page shows the
reference, subject, their text and the Submitted -> Viewed -> Received dates, never the name,
contact or file. Staff with handle_public_submissions see everything in Public Submissions.
"""

import io
import json
import os
import re
import secrets
import threading
import time
from collections import deque
from datetime import datetime, timezone
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
import qrcode
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..auth_jwt import create_download_token, decode_download_token
from ..authentication import ensure_active_user, get_current_user
from ..core import TEMP_UPLOAD_DIR, UPLOAD_DIR, record_audit_log, require_permission
from ..database import get_db
from .documents import _images_to_pdf, _public_base_url
from .settings import max_upload_bytes, require_public_portal, too_large

PERMISSION = "handle_public_submissions"
SUBMISSIONS_DIR = os.path.join(UPLOAD_DIR, "public_submissions")
FILE_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
PREFIXES = {"Complaint": "CMP", "Document": "SUB"}
NOT_FOUND = "No submission matches. Check the reference number and the email or phone you gave."

# Sending is closed with the public portal; tracking stays open, like QR scanning.
router = APIRouter(prefix="/public/submissions", tags=["public-submissions"])
staff_router = APIRouter(prefix="/public-submissions", tags=["public-submissions"])

# Per visitor, per minute, in memory (per backend process), like the public QR lookups.
# shortcut: visitors through the Tailscale Funnel may all share one address, so these are per site there; add a captcha if spam starts.
LIMITS = {"slot": 20, "submit": 10, "track": 60, "feedback": 5}
_hits: dict[tuple[str, str], deque] = {}
_hits_lock = threading.Lock()


def _visitor(request: Request) -> str:
    """The visitor's address. The public pages call from the frontend server on this computer, which
    passes its visitor's address along; only a call from this computer may name one."""
    host = request.client.host if request.client else "unknown"
    if host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return request.headers.get("x-visitor-ip", "").strip()[:64] or host
    return host


def _limit(request: Request, bucket: str):
    key = (bucket, _visitor(request))
    now = time.monotonic()
    with _hits_lock:
        for old in [old for old, stamps in _hits.items() if not stamps or stamps[-1] < now - 60]:
            del _hits[old]
        stamps = _hits.setdefault(key, deque())
        while stamps and stamps[0] < now - 60:
            stamps.popleft()
        if len(stamps) >= LIMITS[bucket]:
            raise HTTPException(status_code=429, detail="Too many tries. Please wait a minute and try again.")
        stamps.append(now)


def _tracking_url(token: str) -> str:
    base = os.getenv("FRONTEND_PUBLIC_URL", "").strip().rstrip("/") or "http://127.0.0.1:8550"
    return f"{base}/track/{quote(token, safe='')}"


def _token_from_text(text: str) -> str | None:
    """The token in one of our tracking links (or a bare token)."""
    match = re.search(r"/track/([A-Za-z0-9_-]{20,64})/?$", (text or "").strip()) or re.fullmatch(r"([A-Za-z0-9_-]{20,64})", (text or "").strip())
    return match.group(1) if match else None


def normalize_contact(value: str) -> str:
    """An email or phone as typed, compared without case, spaces, dashes or brackets."""
    return re.sub(r"[\s()\-]", "", (value or "").strip().lower())


def _iso(value):
    if value is None:
        return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).isoformat()


def tracking_view(sub: models.PublicSubmission) -> dict:
    """What the sender sees: never the name, contact or file."""
    return {
        "reference": sub.reference,
        "kind": sub.kind,
        "subject": sub.subject,
        "details": sub.details,
        "submitted_at": _iso(sub.submitted_at),
        "viewed_at": _iso(sub.viewed_at),
        "received_at": _iso(sub.received_at),
    }


def staff_view(sub: models.PublicSubmission) -> dict:
    return {
        **tracking_view(sub),
        "id": sub.id,
        "name": sub.name,
        "contact": sub.contact,
        "has_file": bool(sub.stored_path),
        "original_filename": sub.original_filename,
        "viewed_by": sub.viewed_by,
        "received_by": sub.received_by,
    }


# ---- Public: upload a file, send, track ----

class SlotRequest(BaseModel):
    filename: str = Field(..., min_length=1, max_length=255)
    purpose: str = Field("public_submission", pattern="^(public_submission|qr_image|feedback)$")


@router.post("/upload-slot")
def create_upload_slot(payload: SlotRequest, request: Request):
    """A one-use address the visitor's browser sends one file to (PUT /documents/uploads/tmp/...)."""
    _limit(request, "slot")
    original = os.path.basename(payload.filename)
    extension = os.path.splitext(original.lower())[1]
    allowed = FILE_EXTENSIONS if payload.purpose == "public_submission" else IMAGE_EXTENSIONS  # a QR or a screenshot is a picture
    if extension not in allowed:
        raise HTTPException(status_code=400, detail={
            "public_submission": "Use a PDF, JPG or PNG file.", "qr_image": "Use a JPG or PNG picture of the QR.",
            "feedback": "Use a JPG or PNG screenshot.",
        }[payload.purpose])
    os.makedirs(TEMP_UPLOAD_DIR, exist_ok=True)
    tmp_name = f"tmp_{int(time.time())}_{secrets.token_hex(8)}{extension}"
    upload_token = secrets.token_hex(16)
    meta = {
        "tmp_name": tmp_name, "original_filename": original, "username": None, "upload_token": upload_token,
        "created_at": int(time.time()), "expires_at": int(time.time()) + 10 * 60,
        "consumed_at": None, "consumed_by": None, "purpose": payload.purpose,
    }
    with open(os.path.join(TEMP_UPLOAD_DIR, f"{tmp_name}.meta.json"), "w", encoding="utf-8") as handle:
        json.dump(meta, handle)
    return {
        "tmp_name": tmp_name,
        "upload_url": f"{_public_base_url()}/documents/uploads/tmp/{quote(tmp_name)}?upload_token={upload_token}",
    }


def _take_upload(tmp_name: str, purpose: str) -> tuple[str, str]:
    """(path, original name) of an uploaded public file, which the caller then moves or deletes."""
    safe_name = os.path.basename(tmp_name or "")
    path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
    try:
        with open(f"{path}.meta.json", "r", encoding="utf-8") as handle:
            meta = json.load(handle)
    except Exception:
        meta = {}
    if not safe_name or meta.get("purpose") != purpose or meta.get("username") is not None or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Uploaded file not found. Upload it again.")
    try:
        os.remove(f"{path}.meta.json")  # one use
    except OSError:
        pass
    return path, os.path.basename(meta.get("original_filename") or safe_name)


class SubmissionRequest(BaseModel):
    kind: str = Field(..., pattern="^(Complaint|Document)$")
    name: str = Field(..., max_length=120)
    contact: str = Field(..., max_length=120)
    subject: str = Field("", max_length=200)
    details: str = Field("", max_length=5000)
    tmp_name: str | None = None


@router.post("", dependencies=[Depends(require_public_portal)])
def submit(payload: SubmissionRequest, request: Request, db: Session = Depends(get_db)):
    _limit(request, "submit")
    name, contact = payload.name.strip(), payload.contact.strip()
    subject, details = payload.subject.strip(), payload.details.strip()
    problems = []
    if not name:
        problems.append("Enter your full name.")
    if "@" not in contact and len(re.sub(r"\D", "", contact)) < 7:
        problems.append("Enter an email address or a phone number.")
    if payload.kind == "Complaint" and not details:
        problems.append("Describe your complaint.")
    if payload.kind == "Document" and not subject:
        problems.append("Enter the document's title.")
    if payload.kind == "Document" and not payload.tmp_name:
        problems.append("Attach the document (PDF, JPG or PNG).")
    if problems:
        raise HTTPException(status_code=400, detail=" ".join(problems))

    stored_path = original_filename = None
    if payload.tmp_name:
        tmp_path, original_filename = _take_upload(payload.tmp_name, "public_submission")
        try:
            extension = os.path.splitext(original_filename.lower())[1]
            if extension not in FILE_EXTENSIONS:
                raise HTTPException(status_code=400, detail="Use a PDF, JPG or PNG file.")
            if os.path.getsize(tmp_path) > max_upload_bytes(db):
                raise HTTPException(status_code=400, detail=too_large(db))
            os.makedirs(SUBMISSIONS_DIR, exist_ok=True)
            stored_path = os.path.join(SUBMISSIONS_DIR, f"{secrets.token_hex(12)}.pdf")
            if extension in IMAGE_EXTENSIONS:
                with open(tmp_path, "rb") as handle:
                    try:
                        content = _images_to_pdf([handle.read()])
                    except ValueError as error:
                        raise HTTPException(status_code=400, detail=str(error)) from error
                with open(stored_path, "wb") as handle:
                    handle.write(content)
                original_filename = os.path.splitext(original_filename)[0] + ".pdf"
            else:
                with open(tmp_path, "rb") as handle:
                    if not handle.read(5).startswith(b"%PDF"):
                        raise HTTPException(status_code=400, detail="That file is not a PDF.")
                os.replace(tmp_path, stored_path)
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    sub = models.PublicSubmission(
        kind=payload.kind, name=name, contact=contact, subject=subject or None, details=details or None,
        original_filename=original_filename, stored_path=stored_path,
    )
    db.add(sub)
    db.flush()
    sub.reference = f"{PREFIXES[sub.kind]}-{sub.id:06d}"
    record_audit_log(db, actor="Public", action="PUBLIC_SUBMISSION_RECEIVED", target_type="public_submission",
                     target_id=sub.reference, details=f"{sub.kind} sent from the public site")
    db.commit()
    db.refresh(sub)
    return {**tracking_view(sub), "token": sub.token, "tracking_url": _tracking_url(sub.token)}


@router.get("/track/{token}")
def track(token: str, request: Request, db: Session = Depends(get_db)):
    _limit(request, "track")
    sub = db.query(models.PublicSubmission).filter(models.PublicSubmission.token == token).first() if _token_from_text(token) else None
    if not sub:
        raise HTTPException(status_code=404, detail="This tracking link isn't valid.")
    return {**tracking_view(sub), "tracking_url": _tracking_url(sub.token)}


@router.get("/track/{token}/qr.png")
def tracking_qr(token: str, request: Request, download: bool = Query(default=False), db: Session = Depends(get_db)):
    """The tracking link as a QR picture, to show on screen or save (?download=1)."""
    _limit(request, "track")
    sub = db.query(models.PublicSubmission).filter(models.PublicSubmission.token == token).first() if _token_from_text(token) else None
    if not sub:
        raise HTTPException(status_code=404, detail="This tracking link isn't valid.")
    out = io.BytesIO()
    qrcode.make(_tracking_url(sub.token), box_size=10, border=4).save(out, format="PNG")
    disposition = "attachment" if download else "inline"
    return Response(out.getvalue(), media_type="image/png", headers={
        "Content-Disposition": f'{disposition}; filename="{sub.reference}-tracking-qr.png"',
        "Cache-Control": "no-store",
    })


class LookupRequest(BaseModel):
    reference: str = Field(..., max_length=40)
    contact: str = Field(..., max_length=120)


@router.post("/lookup")
def lookup(payload: LookupRequest, request: Request, db: Session = Depends(get_db)):
    """Reference number plus the contact given when sending; a wrong pair says only 'not found'."""
    _limit(request, "track")
    sub = db.query(models.PublicSubmission).filter(models.PublicSubmission.reference == payload.reference.strip().upper()).first()
    if not sub or not payload.contact.strip() or normalize_contact(sub.contact) != normalize_contact(payload.contact):
        raise HTTPException(status_code=404, detail=NOT_FOUND)
    return {**tracking_view(sub), "token": sub.token, "tracking_url": _tracking_url(sub.token)}


class QrImageRequest(BaseModel):
    tmp_name: str


@router.post("/read-qr")
def read_qr(payload: QrImageRequest, request: Request, db: Session = Depends(get_db)):
    """A saved picture of a tracking QR, uploaded through an upload slot (purpose qr_image)."""
    _limit(request, "track")
    path, _ = _take_upload(payload.tmp_name, "qr_image")
    try:
        import zxingcpp
        from PIL import Image, UnidentifiedImageError

        try:
            texts = [result.text for result in zxingcpp.read_barcodes(Image.open(path))]
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
            raise HTTPException(status_code=400, detail="That picture could not be read. Choose a JPG or PNG of the QR.")
    finally:
        if os.path.exists(path):
            os.remove(path)
    if not texts:
        raise HTTPException(status_code=400, detail="No QR code was found in that picture.")
    tokens = [token for token in (_token_from_text(text) for text in texts if "/track/" in text) if token]
    sub = db.query(models.PublicSubmission).filter(models.PublicSubmission.token == tokens[0]).first() if tokens else None
    if not sub:
        raise HTTPException(status_code=404, detail="Not a submission QR.")
    return {**tracking_view(sub), "token": sub.token, "tracking_url": _tracking_url(sub.token)}


# ---- Staff: Public Submissions ----

def _staff(current_user):
    require_permission(current_user, PERMISSION)
    return current_user


def _get(db: Session, submission_id: int) -> models.PublicSubmission:
    sub = db.get(models.PublicSubmission, submission_id)
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    return sub


@staff_router.get("")
def list_submissions(kind: str | None = Query(default=None, pattern="^(Complaint|Document)$"),
                     db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _staff(current_user)
    query = db.query(models.PublicSubmission)
    if kind:
        query = query.filter(models.PublicSubmission.kind == kind)
    return {"items": [staff_view(sub) for sub in query.order_by(models.PublicSubmission.id.desc()).all()]}


@staff_router.post("/{submission_id}/view")
def mark_viewed(submission_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Opening a submission: the first time sets Viewed, for the sender's tracking page."""
    _staff(current_user)
    sub = _get(db, submission_id)
    if sub.viewed_at is None:
        sub.viewed_at, sub.viewed_by = datetime.now(timezone.utc), current_user.username
        record_audit_log(db, actor=current_user.username, action="PUBLIC_SUBMISSION_VIEWED",
                         target_type="public_submission", target_id=sub.reference, details=f"{sub.kind} opened")
        db.commit()
    return staff_view(sub)


@staff_router.post("/{submission_id}/receive")
def mark_received(submission_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _staff(current_user)
    sub = _get(db, submission_id)
    if sub.received_at is None:
        now = datetime.now(timezone.utc)
        if sub.viewed_at is None:
            sub.viewed_at, sub.viewed_by = now, current_user.username
        sub.received_at, sub.received_by = now, current_user.username
        record_audit_log(db, actor=current_user.username, action="PUBLIC_SUBMISSION_RECEIVED_BY_STAFF",
                         target_type="public_submission", target_id=sub.reference, details=f"{sub.kind} marked received")
        db.commit()
    return staff_view(sub)


@staff_router.post("/{submission_id}/download-token")
def create_file_link(submission_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    _staff(current_user)
    sub = _get(db, submission_id)
    if not sub.stored_path or not os.path.isfile(sub.stored_path):
        raise HTTPException(status_code=404, detail="No file was sent with this submission.")
    token = create_download_token({"sub": current_user.username, "public_submission_id": submission_id})
    return {"download_url": f"{_public_base_url()}/public-submissions/{submission_id}/file?download_token={quote(token, safe='')}"}


@staff_router.get("/{submission_id}/file")
def open_file(submission_id: int, download_token: str = Query(...), db: Session = Depends(get_db)):
    payload = decode_download_token(download_token)
    if payload.get("public_submission_id") != submission_id:
        raise HTTPException(status_code=403, detail="Link does not match this file")
    user = db.query(models.User).filter(models.User.username == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Link user not found")
    ensure_active_user(user)
    require_permission(user, PERMISSION)
    sub = _get(db, submission_id)
    if not sub.stored_path or not os.path.isfile(sub.stored_path):
        raise HTTPException(status_code=404, detail="No file was sent with this submission.")
    return FileResponse(sub.stored_path, filename=sub.original_filename or f"{sub.reference}.pdf",
                        media_type="application/pdf", content_disposition_type="inline")
