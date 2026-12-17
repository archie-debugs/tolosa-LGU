import json
import io
import csv
import re
from datetime import date, datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status, UploadFile, File, Form, Body
from pydantic import BaseModel, Field
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
from fastapi import Query
from sqlalchemy import Integer, String, cast, exc, exists, func, or_, select, text, update
from sqlalchemy.orm import Session
from .. import models, schemas, stages
from ..database import get_db
from ..core import LGU_TIMEZONE, UPLOAD_DIR, lgu_today, TEMP_UPLOAD_DIR, bulk_registration_audit, normalize_user_role, record_audit_log, require_permission, user_has_permission
from ..auth_jwt import create_download_token, create_preview_token, decode_download_token, decode_preview_token
from ..authentication import authenticate_access_token, bearer_token, ensure_active_user, get_current_user, reject_sb_members
from .measure_stages import add_stage_change, registration_stage, stage_summary
from ..retention import MAX_EXTENSION_MONTHS, extend_retention, retain_until
from .settings import max_upload_bytes, retention_months, too_large, transit_overdue_hours, upload_type_problem
from ..tracking_numbers import DOCUMENT_TYPES, file_name_type_problem, next_tracking_number, standard_document_type, tracking_numbers_for_query
import uuid
import threading
import time
from collections import deque
from urllib.parse import quote, unquote, urlparse
import hashlib
import mimetypes
import os
import qrcode
import secrets
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader

router = APIRouter(prefix="/documents", tags=["documents"], dependencies=[Depends(reject_sb_members)])
public_qr_router = APIRouter(tags=["public-qr"])

QR_IMAGE_DIR = os.path.join(UPLOAD_DIR, "qr")

# Anonymous QR lookups write audit entries, so each client is limited to keep the audit
# log from being flooded. In-memory, per backend process.
PUBLIC_QR_RATE_LIMIT_PER_MINUTE = int(os.getenv("PUBLIC_QR_RATE_LIMIT_PER_MINUTE", "30"))
_public_qr_lookups: dict[str, deque] = {}
_public_qr_lookups_lock = threading.Lock()


def _allow_public_qr_lookup(client_key: str) -> bool:
    now = time.monotonic()
    window_start = now - 60
    with _public_qr_lookups_lock:
        for key in [key for key, stamps in _public_qr_lookups.items() if not stamps or stamps[-1] < window_start]:
            del _public_qr_lookups[key]
        stamps = _public_qr_lookups.setdefault(client_key, deque())
        while stamps and stamps[0] < window_start:
            stamps.popleft()
        if len(stamps) >= PUBLIC_QR_RATE_LIMIT_PER_MINUTE:
            return False
        stamps.append(now)
        return True
TITLE_YEAR_PATTERN = r"(?i)series[[:space:]]*:?[[:space:]]*((19|20)[0-9]{2})"
LEGISLATIVE_NUMBER_PATTERN = re.compile(r"(?i)\b(?:ordinance|resolution)\s+(?:no\.?|number)\s*[:#]?\s*([0-9]+)\b")

# bulk registration settings
ALLOWED_EXTENSIONS = {".pdf", ".doc", ".docx"}
ALLOWED_MIME_TYPES = {"application/pdf", "application/msword", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
# The most Max Upload Size may be set to; the setting itself is the limit (max_upload_bytes).
MAX_FILE_SIZE = 100 * 1024 * 1024
# Photos or scans of a document's pages. The web app stages them like documents, and they are stored
# as PDFs (_images_to_pdf), so everything after registering sees an ordinary PDF.
IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png"}
STAGED_EXTENSIONS = ALLOWED_EXTENSIONS | IMAGE_EXTENSIONS
IMAGE_MAX_SIDE = 2000  # pixels: enough to read and print a page, far smaller than a phone photo
# Upload slots made for visitors without an account (routes/public_submissions.py).
PUBLIC_UPLOAD_PURPOSES = {"public_submission", "qr_image", "feedback"}


def _is_image(filename: str) -> bool:
    return os.path.splitext((filename or "").lower())[1] in IMAGE_EXTENSIONS


def _pdf_name(filename: str) -> str:
    return f"{os.path.splitext(filename)[0]}.pdf"


def _images_to_pdf(contents: list[bytes]) -> bytes:
    """One PDF with a page per image, in order: turned upright as the camera recorded, and shrunk."""
    from PIL import Image, ImageOps, UnidentifiedImageError

    pages = []
    try:
        for content in contents:
            image = ImageOps.exif_transpose(Image.open(io.BytesIO(content)))
            if image.mode in ("RGBA", "LA", "P"):
                image = image.convert("RGBA")
                flat = Image.new("RGB", image.size, "white")  # see-through parts print white, not black
                flat.paste(image, mask=image.getchannel("A"))
                image = flat
            image = image.convert("RGB")
            image.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE))
            pages.append(image)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("The image could not be read. Choose a JPG or PNG photo or scan of the document.") from error
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150, quality=80)
    return out.getvalue()


def _is_allowed_file(filename: str, content_type: str | None) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if not filename:
        errors.append("Missing filename")
        return False, errors
    name = os.path.basename(filename)
    _, ext = os.path.splitext(name.lower())
    if ext not in ALLOWED_EXTENSIONS:
        errors.append("Unsupported file extension")
    if content_type and content_type not in ALLOWED_MIME_TYPES:
        # don't treat mime mismatch as fatal if extension is correct, but warn
        errors.append("Unexpected MIME type")
    return (len(errors) == 0), errors


AVATAR_EXTENSIONS = {".jpg", ".jpeg", ".png"}


def _tmp_meta(safe_name: str) -> dict:
    """A temporary upload's metadata (uploader, original name); empty when there is none."""
    try:
        with open(os.path.join(TEMP_UPLOAD_DIR, f"{safe_name}.meta.json"), "r", encoding="utf-8") as mf:
            return json.load(mf)
    except Exception:
        return {}


def _require_upload_permission(user):
    """Registering documents, attaching or replacing a document's file, or uploading a MOA for SB Members."""
    if not (user_has_permission(user, "set_documents_for_sb_members") or user_has_permission(user, "edit_documents")):
        require_permission(user, "register_documents")


@router.put("/uploads/tmp/{tmp_name}")
async def upload_tmp_file(tmp_name: str, request: Request, token: str | None = Query(default=None), upload_token: str | None = Query(default=None), db: Session = Depends(get_db)):
    """Accept raw PUT uploads from the browser FilePicker.upload() into TEMP_UPLOAD_DIR.
    The `tmp_name` should be a safe basename generated by the client.
    """
    # Authentication flows supported:
    # 1) Standard JWT in Authorization header -> identify user and require permission
    # 2) upload_token query parameter -> must match a server-created upload metadata file that ties the tmp_name to a specific user
    # 3) BACKEND_AUTH_TOKEN is retained only as an optional dev fallback (not recommended)
    auth_user = None
    env_token = os.getenv("BACKEND_AUTH_TOKEN")
    provided_token = token or request.query_params.get("token")
    provided_upload_token = upload_token or request.query_params.get("upload_token")

    # First, try upload_token path (pre-signed per-user upload)
    try:
        if provided_upload_token:
            # read metadata file for tmp_name
            safe_name = os.path.basename(tmp_name)
            meta_path = os.path.join(TEMP_UPLOAD_DIR, f"{safe_name}.meta.json")
            if not os.path.exists(meta_path):
                raise HTTPException(status_code=401, detail="Upload token invalid or expired")
            try:
                with open(meta_path, "r", encoding="utf-8") as mf:
                    meta = json.load(mf)
            except Exception:
                raise HTTPException(status_code=401, detail="Upload token invalid")
            # verify token and expiry
            if meta.get("upload_token") != provided_upload_token:
                raise HTTPException(status_code=401, detail="Upload token mismatch")
            expires_at = meta.get("expires_at", 0)
            if time.time() > expires_at:
                raise HTTPException(status_code=401, detail="Upload token expired")
            if meta.get("consumed_at"):
                raise HTTPException(status_code=401, detail="Upload token already used")
            # A public visitor's slot (routes/public_submissions.py) has no user; its token is the whole permission.
            if meta.get("purpose") not in PUBLIC_UPLOAD_PURPOSES:
                # find the user by username stored in meta
                username = meta.get("username")
                if username:
                    auth_user = db.query(models.User).filter(models.User.username == username).first()
                if not auth_user:
                    raise HTTPException(status_code=401, detail="Upload token user not found")
                ensure_active_user(auth_user)
                # enforce permission for resolved user; a profile picture needs none (create_tmp_uploads checked its type)
                if meta.get("purpose") != "avatar":
                    _require_upload_permission(auth_user)
        else:
            # fallback to Authorization/JWT path
            auth_header = request.headers.get("authorization") or request.headers.get("Authorization")
            if provided_token and not (env_token and provided_token == env_token):
                auth_user = authenticate_access_token(db, bearer_token(provided_token) or provided_token)
            elif auth_header:
                auth_user = authenticate_access_token(db, bearer_token(auth_header) or auth_header)
            # allow optional env token for dev fallback
            if not auth_user and env_token and provided_token == env_token:
                # dev fallback accepted but do not set auth_user
                pass
            else:
                if not auth_user:
                    raise HTTPException(status_code=401, detail="Not authenticated")
                _require_upload_permission(auth_user)
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Not authenticated")
    existing_meta = _tmp_meta(os.path.basename(tmp_name))
    if existing_meta and existing_meta.get("username") != getattr(auth_user, "username", None):
        raise HTTPException(status_code=403, detail="This upload belongs to someone else")
    try:
        safe_name = os.path.basename(tmp_name)
        if not safe_name:
            raise HTTPException(status_code=400, detail="Invalid upload name")
        # enforce allowed extension
        _, ext = os.path.splitext(safe_name.lower())
        if ext not in STAGED_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported file extension")
        if existing_meta.get("purpose") != "avatar" and upload_type_problem(db, safe_name):
            raise HTTPException(status_code=400, detail=upload_type_problem(db, safe_name))

        body = await request.body()
        size = len(body)
        if size == 0:
            raise HTTPException(status_code=400, detail="Empty upload")
        if size > max_upload_bytes(db):
            raise HTTPException(status_code=413, detail=too_large(db))

        os.makedirs(TEMP_UPLOAD_DIR, exist_ok=True)
        dest_path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
        with open(dest_path, "wb") as fh:
            fh.write(body)

        # if upload used upload_token flow, metadata file already exists; otherwise, create a simple meta file linking this tmp to the uploader for later validation/confirm
        meta_path = os.path.join(TEMP_UPLOAD_DIR, f"{safe_name}.meta.json")
        if not os.path.exists(meta_path):
            meta = {
                "tmp_name": safe_name,
                "original_filename": safe_name,
                "username": getattr(auth_user, "username", None),
                "upload_token": provided_upload_token or None,
                "created_at": int(time.time()),
                "expires_at": int(time.time()) + (10 * 60),
                "consumed_at": None,
                "consumed_by": None,
            }
            try:
                with open(meta_path, "w", encoding="utf-8") as mf:
                    json.dump(meta, mf)
            except Exception:
                pass
        elif provided_upload_token:
            try:
                with open(meta_path, "r", encoding="utf-8") as mf:
                    existing_meta = json.load(mf)
                existing_meta["consumed_at"] = int(time.time())
                existing_meta["consumed_by"] = getattr(auth_user, "username", None)
                existing_meta["upload_token"] = None
                with open(meta_path, "w", encoding="utf-8") as mf:
                    json.dump(existing_meta, mf)
            except Exception:
                pass

        return {"ok": True, "tmp_name": safe_name, "size": size}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@router.post("/bulk-register/validate_tmp")
def validate_bulk_register_tmp(payload: dict = Body(...), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Validate temporary uploaded files by name (these files must exist in TEMP_UPLOAD_DIR)."""
    require_permission(current_user, "register_documents")
    tmp_names = payload.get("tmp_names") or []
    if not isinstance(tmp_names, list) or not tmp_names:
        raise HTTPException(status_code=400, detail="tmp_names list is required")

    results = []
    total = 0
    valid_count = 0
    invalid_count = 0
    for idx, tmp in enumerate(tmp_names, start=1):
        total += 1
        safe_name = os.path.basename(tmp or "")
        path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
        errors = []
        if not os.path.exists(path):
            errors.append("Temporary file not found")
            invalid_count += 1
            results.append({"index": idx, "filename": safe_name, "valid": False, "errors": errors})
            continue
        try:
            size = os.path.getsize(path)
            if size == 0:
                errors.append("Empty file")
            if size > max_upload_bytes(db):
                errors.append(too_large(db))
            _, ext = os.path.splitext(safe_name.lower())
            if ext not in STAGED_EXTENSIONS:
                errors.append("Unsupported file extension")
            elif upload_type_problem(db, safe_name):
                errors.append(upload_type_problem(db, safe_name))

            if errors:
                invalid_count += 1
                results.append({"index": idx, "filename": safe_name, "valid": False, "errors": errors})
            else:
                valid_count += 1
                results.append({"index": idx, "filename": safe_name, "valid": True, "size": size, "tmp_name": safe_name})
        except Exception as exc:
            invalid_count += 1
            results.append({"index": idx, "filename": safe_name or f"file_{idx}", "valid": False, "errors": [str(exc)]})

    return {"total_files": total, "valid_files": valid_count, "invalid_files": invalid_count, "files": results}


@router.post("/uploads/create_tmp_uploads")
def create_tmp_uploads(payload: dict = Body(...), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Create server-side temporary upload entries and return per-file upload URLs with short-lived upload tokens.
    Payload: {"files": [{"filename": "...", "size": 123}, ...]}
    """
    # Everyone may upload their own profile picture (POST /auth/me/avatar); documents need an upload permission.
    avatar = payload.get("purpose") == "avatar"
    if not avatar:
        _require_upload_permission(current_user)
    files = payload.get("files") or []
    if not isinstance(files, list) or not files or (avatar and len(files) != 1):
        raise HTTPException(status_code=400, detail="files list required")

    os.makedirs(TEMP_UPLOAD_DIR, exist_ok=True)
    results = []
    for f in files:
        filename = f.get("filename") or ""
        safe_basename = os.path.basename(filename)
        _, ext = os.path.splitext(safe_basename.lower())
        if ext not in (AVATAR_EXTENSIONS if avatar else STAGED_EXTENSIONS):
            results.append({"filename": filename, "ok": False, "reason": "Unsupported extension"})
            continue
        if not avatar and upload_type_problem(db, safe_basename):
            results.append({"filename": filename, "ok": False, "reason": upload_type_problem(db, safe_basename)})
            continue
        # generate tmp name and upload token
        tmp_name = f"tmp_{int(time.time())}_{secrets.token_hex(8)}_{safe_basename}"
        upload_token = uuid.uuid4().hex
        expires_at = int(time.time()) + (10 * 60)  # 10 minutes
        meta = {
            "tmp_name": tmp_name,
            "original_filename": safe_basename,
            "username": getattr(current_user, "username", None),
            "upload_token": upload_token,
            "created_at": int(time.time()),
            "expires_at": expires_at,
            "consumed_at": None,
            "consumed_by": None,
            "purpose": "avatar" if avatar else "document",
        }
        meta_path = os.path.join(TEMP_UPLOAD_DIR, f"{tmp_name}.meta.json")
        try:
            with open(meta_path, "w", encoding="utf-8") as mf:
                json.dump(meta, mf)
        except Exception as exc:
            results.append({"filename": filename, "ok": False, "reason": f"meta write error: {exc}"})
            continue

        upload_url = f"/documents/uploads/tmp/{quote(tmp_name)}?upload_token={upload_token}"
        # return full absolute URL
        # The browser sends the file, so the link must be the address it reaches, not 127.0.0.1.
        full_url = _public_base_url() + upload_url
        results.append({"filename": filename, "ok": True, "tmp_name": tmp_name, "upload_url": full_url, "upload_token": upload_token})

    return {"files": results}


@router.post("/bulk-register/confirm_tmp")
def confirm_bulk_register_tmp(payload: dict = Body(...), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Confirm and create Document records from temporary uploaded files.
    Payload: {"tmp_names": [...], optional metadata fields }
    """
    require_permission(current_user, "register_documents")
    tmp_names = payload.get("tmp_names") or []
    if not isinstance(tmp_names, list) or not tmp_names:
        raise HTTPException(status_code=400, detail="tmp_names list is required")
    safe_tmp_names = [os.path.basename(tmp or "") for tmp in tmp_names]
    if any(not name for name in safe_tmp_names) or len(set(safe_tmp_names)) != len(safe_tmp_names):
        raise HTTPException(status_code=400, detail="Each uploaded document must have a unique temporary file name.")
    # The single-document form may send several photos or scans of one document's pages: the first
    # carries the document's details and the rest join it as later pages of one PDF.
    pages_by_tmp_name = {}
    if payload.get("combine_images") is True and len(safe_tmp_names) > 1:
        pages_by_tmp_name[safe_tmp_names[0]] = safe_tmp_names[1:]
        tmp_names = safe_tmp_names = safe_tmp_names[:1]

    year_by_tmp_name = {}
    title_by_tmp_name = {}
    number_by_tmp_name = {}
    document_specs = payload.get("documents")
    if isinstance(document_specs, list):
        if len(document_specs) != len(safe_tmp_names):
            raise HTTPException(status_code=400, detail="Legislative Year is required for every document.")
        for spec in document_specs:
            if not isinstance(spec, dict):
                raise HTTPException(status_code=400, detail="Each document requires a Legislative Year.")
            safe_name = os.path.basename(spec.get("tmp_name") or "")
            if safe_name not in safe_tmp_names or safe_name in year_by_tmp_name:
                raise HTTPException(status_code=400, detail="Document year entries must match the uploaded files.")
            year_by_tmp_name[safe_name] = _parse_legislative_year(spec.get("series_year"))
            title_by_tmp_name[safe_name] = (spec.get("title") or "").strip() or None
            number_by_tmp_name[safe_name] = (str(spec.get("document_number") or "")).strip() or None
    elif isinstance(payload.get("series_years"), list):
        years = payload["series_years"]
        if len(years) != len(safe_tmp_names):
            raise HTTPException(status_code=400, detail="Legislative Year is required for every document.")
        year_by_tmp_name = {
            name: _parse_legislative_year(year)
            for name, year in zip(safe_tmp_names, years)
        }
    elif payload.get("series_year") is not None:
        common_year = _parse_legislative_year(payload.get("series_year"))
        year_by_tmp_name = {name: common_year for name in safe_tmp_names}
    else:
        raise HTTPException(status_code=400, detail="Legislative Year is required for every document.")

    missing_years = [name for name in safe_tmp_names if year_by_tmp_name.get(name) is None]
    if missing_years:
        raise HTTPException(
            status_code=400,
            detail=f"A valid Legislative Year is required for: {', '.join(missing_years)}",
        )

    _require_registration_details(**{key: payload.get(key) for key, _label in REGISTRATION_DETAILS})
    placement = _registration_placement(
        db, current_user,
        office_id=payload.get("office_id"), office_name=payload.get("current_office"),
        category=payload.get("category"), document_type=payload.get("document_type"), due_date=payload.get("due_date"),
    )
    type_name = placement["document_type"]
    # Multiple registration says so; the single-document form also registers its file through here.
    multiple = payload.get("multiple") is True
    allow_duplicate_number = payload.get("allow_duplicate_number") is True
    title = payload.get("title")
    description = payload.get("description")
    assigned_to = payload.get("assigned_to")
    action_required = (payload.get("action_required") or "").strip() or None
    author = payload.get("author")
    priority = payload.get("priority") or "Medium"
    public_allowed = payload.get("public_allowed", True) is not False
    # The single-document form sends the stage it was registered at; bulk import leaves it out.
    requested_stage = (payload.get("stage") or "").strip() or None
    if requested_stage:
        registration_stage(type_name, requested_stage, None, number_was_typed=False)

    created = []
    failed = []
    duplicates = []

    _ensure_upload_dirs()

    for idx, tmp in enumerate(tmp_names, start=1):
        safe_name = os.path.basename(tmp or "")
        tmp_path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
        if not os.path.exists(tmp_path):
            failed.append({"index": idx, "tmp_name": safe_name, "filename": safe_name, "reason": "Temporary file not found"})
            continue
        meta = _tmp_meta(safe_name)
        # Only the person who uploaded the file may register it.
        if meta.get("username") != current_user.username:
            failed.append({"index": idx, "tmp_name": safe_name, "filename": safe_name, "reason": "Temporary file not found"})
            continue
        original_filename = os.path.basename(meta.get("original_filename") or safe_name)
        try:

            with open(tmp_path, "rb") as fh:
                content = fh.read()
            page_paths = _staged_pages(current_user, pages_by_tmp_name.get(safe_name) or [])
            stored_name = safe_name
            if page_paths or _is_image(original_filename):
                if not all(_is_image(name) for name in [original_filename, *(_staged_name(path) for path in page_paths)]):
                    raise Exception("Only photos or scans (JPG, PNG) of one document's pages can be joined into one PDF.")
                pages = [content]
                for page_path in page_paths:
                    with open(page_path, "rb") as fh:
                        pages.append(fh.read())
                content = _images_to_pdf(pages)
                original_filename, stored_name = _pdf_name(original_filename), _pdf_name(safe_name)
            size = len(content)
            if size == 0:
                raise Exception("Empty file")
            if size > max_upload_bytes(db):
                raise Exception(too_large(db))
            checksum = hashlib.sha256(content).hexdigest()
            duplicate_documents = _documents_with_checksum(db, checksum)
            if duplicate_documents:
                duplicates.append({"index": idx, "filename": original_filename, "checksum": checksum, "documents": [doc.tracking_number for doc in duplicate_documents]})
                failed.append({"index": idx, "tmp_name": safe_name, "filename": original_filename, "reason": _duplicate_reason(duplicate_documents), "duplicate": True, "checksum": checksum})
                continue

            base_title = os.path.splitext(original_filename)[0]
            doc_title = (title_by_tmp_name.get(safe_name) or title or base_title or f"Document {idx}").strip()
            # Multiple registration holds one type: a file named for another type stays out.
            type_problem = file_name_type_problem(type_name, base_title, doc_title) if multiple else None
            if type_problem:
                failed.append({"index": idx, "tmp_name": safe_name, "filename": original_filename, "reason": type_problem})
                continue
            inferred_number = _extract_legislative_number(original_filename or doc_title)
            document_number = (number_by_tmp_name.get(safe_name) or payload.get("document_number") or inferred_number or "").strip() or None
            series_year = year_by_tmp_name[safe_name]
            stage_fields = {}
            if requested_stage:
                typed_number = number_by_tmp_name.get(safe_name) or payload.get("document_number")
                try:
                    stage_fields["stage"], document_number = registration_stage(
                        type_name, requested_stage, document_number, number_was_typed=bool(typed_number))
                except HTTPException as exc:
                    failed.append({"index": idx, "tmp_name": safe_name, "filename": original_filename, "reason": exc.detail})
                    continue
            # Without a stage, a measure with no number starts at Filed and needs none yet.
            stage_now = stage_fields.get("stage") or registration_stage(type_name, None, document_number, number_was_typed=True)[0]
            number_problem = _number_problem(type_name, stage_now, document_number)
            if number_problem:
                failed.append({"index": idx, "tmp_name": safe_name, "filename": original_filename, "reason": number_problem})
                continue

            if not allow_duplicate_number:
                same_number = _documents_with_number(db, type_name, document_number, series_year)
                if same_number:
                    detail = _duplicate_number_detail(same_number)
                    failed.append({
                        "index": idx, "tmp_name": safe_name, "filename": original_filename, "reason": detail["message"],
                        "duplicate_number": True, "documents": detail["documents"],
                    })
                    continue

            doc = _new_registered_document(
                db, current_user, placement,
                title=doc_title, document_number=document_number, series_year=series_year, description=description,
                assigned_to=assigned_to, action_required=action_required, author=author, priority=priority,
                public_allowed=public_allowed, **stage_fields,
            )

            # move file from tmp to uploads
            safe_stored = f"{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{os.path.basename(stored_name)}"
            dest_path = os.path.join(UPLOAD_DIR, safe_stored)
            with open(dest_path, "wb") as fh:
                fh.write(content)

            db.add(models.Attachment(
                document_id=doc.id,
                original_filename=original_filename,
                stored_path=dest_path,
                mime_type=mimetypes.guess_type(original_filename)[0],
                size=size,
                checksum=checksum,
            ))
            doc.attachment_name = safe_stored
            db.commit()
            db.refresh(doc)
            _record_registration(db, current_user, doc)

            created.append({"index": idx, "tmp_name": safe_name, "id": doc.id, "tracking_number": doc.tracking_number, "filename": original_filename})

            # remove tmp file
            try:
                os.remove(tmp_path)
            except Exception:
                pass
            _remove_staged(page_paths)
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            failed.append({"index": idx, "tmp_name": safe_name, "filename": original_filename or f"file_{idx}", "reason": str(exc)})

    # audit
    bulk_action, bulk_details = bulk_registration_audit(len(tmp_names), len(created), failed)
    try:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", None),
            action=bulk_action,
            target_type="Document",
            target_id=None,
            details=bulk_details,
        )
    except Exception:
        pass

    return {"success": len(failed) == 0, "total": len(tmp_names), "registered": len(created), "failed": len(failed), "documents": created, "errors": failed, "duplicates": duplicates}


@router.post("/bulk-register/validate")
def validate_bulk_register(files: list[UploadFile] = File(...), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Validate uploaded files for bulk registration. Files are saved temporarily for inspection by the client if desired.
    This endpoint does NOT create Document records; it only validates files and stores them in a temporary location.
    """
    require_permission(current_user, "register_documents")
    os.makedirs(TEMP_UPLOAD_DIR, exist_ok=True)

    results = []
    total = 0
    valid_count = 0
    invalid_count = 0
    for idx, f in enumerate(files, start=1):
        total += 1
        filename = getattr(f, "filename", None) or ""
        content_type = getattr(f, "content_type", None)
        try:
            # read up to MAX_FILE_SIZE + 1 to detect oversize
            content = f.file.read(MAX_FILE_SIZE + 1)
            size = len(content)
            is_allowed, errors = _is_allowed_file(filename, content_type)
            if upload_type_problem(db, filename):
                errors.append(upload_type_problem(db, filename))
            if size == 0:
                errors.append("Empty file")
            if size > max_upload_bytes(db):
                errors.append(too_large(db))
            valid = len(errors) == 0 and is_allowed
            if valid:
                valid_count += 1
                # save to temporary file for possible later confirm; name safely
                safe_name = f"tmp_{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{os.path.basename(filename)}"
                tmp_path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
                with open(tmp_path, "wb") as fh:
                    fh.write(content)
                with open(f"{tmp_path}.meta.json", "w", encoding="utf-8") as mf:
                    json.dump({"tmp_name": safe_name, "original_filename": os.path.basename(filename), "username": current_user.username}, mf)
                results.append({"index": idx, "filename": filename, "valid": True, "size": size, "tmp_name": safe_name})
            else:
                invalid_count += 1
                results.append({"index": idx, "filename": filename, "valid": False, "errors": errors})
        except Exception as exc:
            invalid_count += 1
            results.append({"index": idx, "filename": filename or f"file_{idx}", "valid": False, "errors": [str(exc)]})
        finally:
            try:
                f.file.close()
            except Exception:
                pass

    return {"total_files": total, "valid_files": valid_count, "invalid_files": invalid_count, "files": results}


@router.post("/bulk-register/confirm")
def confirm_bulk_register(files: list[UploadFile] = File(...),
                          title: str | None = Form(None),
                          series_years: list[int] = Form(...),
                          description: str | None = Form(None),
                          category: str | None = Form(None),
                          document_type: str | None = Form(None),
                          office_id: int | None = Form(None),
                          current_office: str | None = Form(None),
                          assigned_to: str | None = Form(None),
                          action_required: str | None = Form(None),
                          author: str | None = Form(None),
                          priority: str | None = Form("Medium"),
                          due_date: str | None = Form(None),
                          db: Session = Depends(get_db),
                          current_user: models.User = Depends(get_current_user)):
    """Process bulk registration: create Document records and store attachments.
    Returns per-file results and overall summary.
    """
    require_permission(current_user, "register_documents")
    if len(series_years) != len(files):
        raise HTTPException(status_code=400, detail="Legislative Year is required for every document.")
    validated_years = [_require_legislative_year(year) for year in series_years]
    _require_registration_details(document_type=document_type, category=category, due_date=due_date,
                                  assigned_to=assigned_to, action_required=action_required, author=author)
    placement = _registration_placement(
        db, current_user, office_id=office_id, office_name=current_office, category=category, document_type=document_type,
        due_date=due_date,
    )
    _ensure_upload_dirs()

    created = []
    failed = []
    duplicates = []

    for idx, f in enumerate(files, start=1):
        filename = getattr(f, "filename", None) or ""
        content_type = getattr(f, "content_type", None)
        try:
            content = f.file.read(MAX_FILE_SIZE + 1)
            size = len(content)
            is_allowed, errors = _is_allowed_file(filename, content_type)
            if upload_type_problem(db, filename):
                errors.append(upload_type_problem(db, filename))
            if size == 0:
                errors.append("Empty file")
            if size > max_upload_bytes(db):
                errors.append(too_large(db))
            if not is_allowed or errors:
                raise Exception("; ".join(errors))
            checksum = hashlib.sha256(content).hexdigest()
            duplicate_documents = _documents_with_checksum(db, checksum)
            if duplicate_documents:
                duplicates.append({"index": idx, "filename": filename, "checksum": checksum, "documents": [doc.tracking_number for doc in duplicate_documents]})
                failed.append({"index": idx, "filename": filename, "reason": _duplicate_reason(duplicate_documents), "duplicate": True, "checksum": checksum})
                continue

            # attempt to create document record
            base_title = os.path.splitext(os.path.basename(filename))[0]
            doc_title = (title or base_title or f"Document {idx}").strip()
            type_problem = file_name_type_problem(placement["document_type"], base_title, doc_title)
            if type_problem:
                raise Exception(type_problem)
            inferred_number = _extract_legislative_number(filename or doc_title)
            document_number = (inferred_number or "").strip() or None
            series_year = validated_years[idx - 1]
            stage_now, _ = registration_stage(placement["document_type"], None, document_number, number_was_typed=True)
            number_problem = _number_problem(placement["document_type"], stage_now, document_number)
            if number_problem:
                raise Exception(f"{number_problem} Put it in the file name, e.g. \"Memo No. 5.pdf\".")

            doc = _new_registered_document(
                db, current_user, placement,
                title=doc_title, document_number=document_number, series_year=series_year, description=description,
                assigned_to=assigned_to, action_required=(action_required or "").strip() or None, author=author, priority=priority,
            )

            # save file to uploads dir
            safe_name = f"{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{os.path.basename(filename)}"
            dest_path = os.path.join(UPLOAD_DIR, safe_name)
            with open(dest_path, "wb") as fh:
                fh.write(content)

            # create attachment row
            att = models.Attachment(
                document_id=doc.id,
                original_filename=filename,
                stored_path=dest_path,
                mime_type=content_type or mimetypes.guess_type(filename)[0],
                size=size,
                checksum=checksum,
            )
            db.add(att)
            doc.attachment_name = safe_name
            db.commit()
            db.refresh(doc)
            _record_registration(db, current_user, doc)

            created.append({"index": idx, "id": doc.id, "tracking_number": doc.tracking_number, "filename": filename})
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            failed.append({"index": idx, "filename": filename or f"file_{idx}", "reason": str(exc)})
        finally:
            try:
                f.file.close()
            except Exception:
                pass

    # record audit log for the bulk operation
    bulk_action, bulk_details = bulk_registration_audit(len(files), len(created), failed)
    try:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", None),
            action=bulk_action,
            target_type="Document",
            target_id=None,
            details=bulk_details,
        )
    except Exception:
        pass

    return {"success": len(failed) == 0, "total": len(files), "registered": len(created), "failed": len(failed), "documents": created, "errors": failed, "duplicates": duplicates}


def _assign_system_tracking_number(db: Session, doc: models.Document) -> str:
    """Give `doc` the next number in its type's series; a number it had before still finds it."""
    previous = doc.tracking_number
    tracking_number = next_tracking_number(db, doc.document_type)
    if previous and not previous.startswith("PENDING-"):
        db.add(models.DocumentTrackingNumberAlias(document_id=doc.id, tracking_number=previous))
    doc.tracking_number = tracking_number
    db.add(doc)
    db.flush()
    return tracking_number


def _extract_legislative_number(value: str | None) -> str | None:
    match = LEGISLATIVE_NUMBER_PATTERN.search(value or "")
    return match.group(1) if match else None


def _parse_legislative_year(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        year = value
    elif isinstance(value, str) and re.fullmatch(r"\d{4}", value.strip()):
        year = int(value.strip())
    else:
        return None
    return year if 1000 <= year <= datetime.now(timezone.utc).year else None


def _require_legislative_year(value) -> int:
    year = _parse_legislative_year(value)
    if year is not None:
        return year
    if value in (None, ""):
        raise HTTPException(status_code=400, detail="Legislative Year is required.")
    raise HTTPException(status_code=400, detail="Legislative Year must be a valid four-digit year.")


def _documents_with_checksum(db: Session, checksum: str):
    return (
        db.query(models.Document)
        .join(models.Attachment, models.Attachment.document_id == models.Document.id)
        .filter(models.Attachment.checksum == checksum)
        .order_by(models.Document.tracking_number.asc())
        .all()
    )


def _duplicate_reason(documents: list[models.Document]) -> str:
    references = ", ".join(doc.tracking_number for doc in documents)
    return f"Duplicate PDF content detected; identical file already exists in document(s): {references}"


def _registration_office(db: Session, current_user: models.User, office_id=None, office_name: str | None = None) -> models.Office | None:
    """The office a new document starts in.

    Employees register only into their own office. A Super Admin may choose any active
    office and otherwise uses their own. Offices are never created here.
    """
    requested = None
    asked = office_id not in (None, "") or bool((office_name or "").strip())
    if office_id not in (None, ""):
        try:
            requested = db.get(models.Office, int(office_id))
        except (TypeError, ValueError):
            requested = None
    elif asked:
        requested = db.query(models.Office).filter(func.lower(models.Office.name) == office_name.strip().lower()).first()

    own_office_id = getattr(current_user, "office_id", None)
    if normalize_user_role(getattr(current_user, "role", None)) != "Super Administrator":
        if own_office_id is None:
            raise HTTPException(status_code=403, detail="Your account is not assigned to an office. Ask the Super Admin to assign one before registering documents.")
        if asked and (requested is None or requested.id != own_office_id):
            raise HTTPException(status_code=403, detail="You can only register documents into your own office.")
        return db.get(models.Office, own_office_id)

    if asked:
        if requested is None or not requested.is_active:
            raise HTTPException(status_code=400, detail="Choose an active office for the document.")
        return requested
    return db.get(models.Office, own_office_id) if own_office_id is not None else None


# A document is always one of the three types; a category is typed in.
DEFINITION_MAX_LENGTH = 120
DOCUMENT_TYPE_REQUIRED = "Choose the document type: Ordinance, Resolution or Letter Request."


def _typed_name(value: str | None, label: str) -> str | None:
    """A typed category: trimmed and single-spaced."""
    name = " ".join((value or "").split())
    if not name:
        return None
    if len(name) > DEFINITION_MAX_LENGTH:
        raise HTTPException(status_code=400, detail=f"{label} can be at most {DEFINITION_MAX_LENGTH} characters.")
    return name


def _document_type(value: str | None) -> str:
    """The standard spelling of a document type; anything but the three is refused."""
    name = standard_document_type(value)
    if name is None:
        raise HTTPException(status_code=400, detail=DOCUMENT_TYPE_REQUIRED)
    return name


def _names_in_use(db: Session, column) -> list[str]:
    """Values already on documents, most used first, to suggest when registering or editing."""
    rows = (db.query(column, func.count(models.Document.id)).filter(column.isnot(None), column != "")
            .group_by(column).order_by(func.count(models.Document.id).desc(), column.asc()).limit(30).all())
    return [name for name, _count in rows]


def _definition_options(db: Session) -> dict:
    return {"document_types": list(DOCUMENT_TYPES), "categories": _names_in_use(db, models.Document.category)}


DUE_DATE_ERROR = "Due date must be a date like 2026-11-05."


def _parse_due_date(value) -> date | None:
    """A YYYY-MM-DD due date, or None when blank."""
    if value is None or isinstance(value, date):
        return value
    text_value = str(value).strip()
    if not text_value:
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text_value):
        raise HTTPException(status_code=400, detail=DUE_DATE_ERROR)
    try:
        return date.fromisoformat(text_value)
    except ValueError:
        raise HTTPException(status_code=400, detail=DUE_DATE_ERROR)


REGISTRATION_DETAILS = (("document_type", "Document type"), ("assigned_to", "Referred to"),
                        ("action_required", "Action required"), ("author", "Author"))


def _require_registration_details(**values) -> None:
    """Everything on the registration form but the description and due date must be filled in."""
    missing = [label for key, label in REGISTRATION_DETAILS if not str(values.get(key) or "").strip()]
    if missing:
        raise HTTPException(status_code=400, detail=f"Fill in the required fields: {', '.join(missing)}.")


def _number_problem(document_type: str | None, stage: str | None, number: str | None) -> str | None:
    """A number is only required on a measure registered as already approved or adopted."""
    if number:
        return None
    kind = stages.measure_kind(document_type)
    if kind and stages.is_enacted(kind, stage):
        return "Number is required."
    return None


def _registration_placement(db: Session, current_user: models.User, *, office_id=None, office_name=None, category=None, document_type=None, due_date=None) -> dict:
    """Check where a new document goes and what it is, before anything is written."""
    return {
        "due_date": _parse_due_date(due_date),
        "office": _registration_office(db, current_user, office_id, office_name),
        "category": _typed_name(category, "Category"),
        "document_type": _document_type(document_type),
    }


def _comparable_number(value: str | None) -> str:
    text_value = (value or "").strip().lower()
    return str(int(text_value)) if text_value.isdigit() else text_value


def _documents_with_number(db: Session, document_type: str | None, document_number: str | None, series_year: int | None) -> list[models.Document]:
    """Documents of the same type, legislative number and year."""
    number = _comparable_number(document_number)
    if not number or series_year is None:
        return []
    query = db.query(models.Document).filter(models.Document.series_year == series_year)
    if (document_type or "").strip():
        query = query.filter(func.lower(models.Document.document_type) == document_type.strip().lower())
    else:
        query = query.filter(or_(models.Document.document_type.is_(None), models.Document.document_type == ""))
    return [doc for doc in query.order_by(models.Document.tracking_number.asc()) if _comparable_number(doc.document_number) == number]


def _duplicate_number_detail(documents: list[models.Document]) -> dict:
    references = ", ".join(doc.tracking_number for doc in documents)
    return {
        "message": f"The same type, number and year is already registered as {references}.",
        "duplicate_number": True,
        "documents": [doc.tracking_number for doc in documents],
    }


def _new_registered_document(db: Session, current_user: models.User, placement: dict, **fields) -> models.Document:
    """Create a document with its tracking number, QR code, starting office and, for a measure, its stage.

    `stage` is the stage chosen on the registration form; without one (bulk import), a measure
    with a number starts enacted and one without starts at Filed.
    """
    office = placement["office"]
    category = placement["category"]
    type_name = placement["document_type"]
    if "stage" in fields:
        stage = fields["stage"]
    else:
        stage, _ = registration_stage(type_name, None, fields.get("document_number"), number_was_typed=True)
    doc = models.Document(
        tracking_number=f"PENDING-{uuid.uuid4().hex}",
        document_number=fields.get("document_number"),
        series_year=fields.get("series_year"),
        title=fields["title"],
        description=(fields.get("description") or None),
        category=category,
        document_type=type_name,
        current_office=office.name if office else None,
        current_office_id=office.id if office else None,
        originating_office=office.name if office else None,
        originating_office_id=office.id if office else None,
        assigned_to=(fields.get("assigned_to") or None),
        action_required=(fields.get("action_required") or None),
        author=(fields.get("author") or None),
        status="Approved",
        priority=(fields.get("priority") or "Medium"),
        due_date=placement.get("due_date"),
        is_public=False,
        public_allowed=fields.get("public_allowed", True),
        date_registered=lgu_today().isoformat(),
        qr_code_value=None,
        created_by=getattr(current_user, "username", None),
    )
    _assign_system_tracking_number(db, doc)
    if office:
        _ensure_document_office_association(db, doc.id, office.id)
    if stage:
        add_stage_change(db, doc, stage, user=current_user, effective_on=lgu_today(), note="Registered at this stage")
    db.commit()
    db.refresh(doc)
    doc.qr_code_value = _compute_qr_payload(doc)
    db.commit()
    db.refresh(doc)
    _ensure_qr_png(doc, doc.qr_code_value)
    return doc


def _record_registration(db: Session, current_user: models.User, doc: models.Document) -> None:
    where = f" in {doc.current_office}" if doc.current_office else ""
    file_note = "" if doc.attachment_name else " without a file"
    record_audit_log(
        db,
        actor=getattr(current_user, "username", None),
        action="DOCUMENT_REGISTERED",
        target_type="Document",
        target_id=doc.tracking_number,
        details=f"Registered {doc.tracking_number} \"{doc.title}\"{where}{file_note}",
    )


@router.get("/registration/options")
def registration_options(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """What the registration form may offer this user: offices, categories and document types."""
    require_permission(current_user, "register_documents")
    own_office_id = getattr(current_user, "office_id", None)
    if normalize_user_role(getattr(current_user, "role", None)) == "Super Administrator":
        offices = db.query(models.Office).filter(models.Office.is_active.is_(True)).order_by(models.Office.name.asc()).all()
        locked = False
    else:
        own = db.get(models.Office, own_office_id) if own_office_id is not None else None
        offices = [own] if own else []
        locked = True

    return {
        "offices": [{"id": office.id, "name": office.name} for office in offices],
        "default_office_id": own_office_id if any(office.id == own_office_id for office in offices) else None,
        "office_locked": locked,
        **_definition_options(db),
        "measure_stages": {kind: stages.registration_stages(kind) for kind in stages.PATHS},
        "enacted_stages": {kind: stages.ENACTED[kind] for kind in stages.PATHS},
    }


@router.get("/edit-options")
def edit_options(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Document types and categories the edit form may offer or suggest."""
    require_permission(current_user, "edit_documents")
    return _definition_options(db)


@router.get("/registration/duplicates")
def registration_duplicates(
    document_type: str | None = Query(default=None),
    document_number: str | None = Query(default=None),
    series_year: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Documents a new registration would duplicate by type, number and year."""
    require_permission(current_user, "register_documents")
    matches = _documents_with_number(db, document_type, document_number, series_year)
    return {"documents": [{"id": doc.id, "tracking_number": doc.tracking_number, "title": doc.title} for doc in matches]}


@router.get("/attachments/duplicates")
def list_duplicate_attachments(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_documents")
    duplicate_rows = (
        db.query(models.Attachment.checksum)
        .filter(models.Attachment.checksum.isnot(None))
        .group_by(models.Attachment.checksum)
        .having(func.count(models.Attachment.id) > 1)
        .all()
    )
    groups = []
    for (checksum,) in duplicate_rows:
        attachments = db.query(models.Attachment).filter(models.Attachment.checksum == checksum).all()
        groups.append({
            "checksum": checksum,
            "attachments": [
                {"attachment_id": attachment.id, "document_id": attachment.document_id, "original_filename": attachment.original_filename}
                for attachment in attachments
            ],
        })
    return {"groups": groups, "total_groups": len(groups)}


def _add_remark(doc: models.Document, text: str, user) -> None:
    """Add a remark to `doc`'s history and make it the document's current remark."""
    if not doc.remark_entries and (doc.remarks or "").strip():
        # A remark from before the history existed is kept as its first entry.
        doc.remark_entries.append(models.DocumentRemark(
            text=doc.remarks, author=doc.created_by, author_id=doc.created_by_id, created_at=doc.updated_at or doc.created_at,
        ))
    doc.remark_entries.append(models.DocumentRemark(
        text=text, author=getattr(user, "username", None), author_id=getattr(user, "id", None),
    ))
    doc.remarks = text


def _remark_history(doc: models.Document) -> list[dict]:
    """Every remark on `doc`, newest first. A remark from before the history existed shows on its own."""
    try:
        entries = list(doc.remark_entries)
    except Exception:
        entries = []
    if entries:
        return [{"id": r.id, "text": r.text, "author": r.author, "created_at": r.created_at} for r in entries]
    if (doc.remarks or "").strip():
        return [{"id": None, "text": doc.remarks, "author": doc.created_by, "created_at": None}]
    return []


def _serialize_document(doc: models.Document):
    payload = {
        "id": doc.id,
        "tracking_number": doc.tracking_number,
        "qr_token": getattr(doc, "qr_token", None),
        "canonical_qr_url": _compute_qr_payload(doc) if getattr(doc, "qr_token", None) else None,
        "document_number": doc.document_number,
        "series_year": doc.series_year,
        "title": doc.title,
        "description": doc.description,
        "document_type": doc.document_type,
        "category": doc.category,
        "originating_office": doc.originating_office,
        "current_office": doc.current_office,
        "assigned_to": doc.assigned_to,
        "status": doc.status,
        "priority": doc.priority,
        "is_public": bool(doc.is_public),
        "public_allowed": doc.public_allowed is not False,
        "remarks": doc.remarks,
        "remark_history": _remark_history(doc),
        "action_required": doc.action_required,
        "author": doc.author,
        "session": doc.session,
        "date_registered": doc.date_registered,
        "attachment_name": doc.attachment_name,
        "qr_code_value": doc.qr_code_value,
        "created_by": doc.created_by,
        "created_by_id": getattr(doc, "created_by_id", None),
        "document_type_id": getattr(doc, "document_type_id", None),
        "category_id": getattr(doc, "category_id", None),
        "originating_office_id": getattr(doc, "originating_office_id", None),
        "current_office_id": getattr(doc, "current_office_id", None),
        "due_date": doc.due_date.isoformat() if doc.due_date else None,
        "stage": doc.stage,
        "archived": bool(doc.archived),
        "archived_at": doc.archived_at,
        "archived_by": doc.archived_by,
        "date_archived": doc.archived_at.isoformat() if doc.archived_at else None,
        "created_at": doc.created_at,
        "updated_at": doc.updated_at,
    }
    # include normalized history rows
    try:
        hist_rows = db_session = None
        from ..database import SessionLocal
        db_session = SessionLocal()
        rows = (
            db_session.query(models.DocumentHistory)
            .filter(models.DocumentHistory.document_id == doc.id)
            .order_by(models.DocumentHistory.created_at.asc())
            .all()
        )
        payload["history_rows"] = [
            {
                "id": r.id,
                "action": r.action,
                "actor": r.actor,
                "from_office": r.from_office,
                "to_office": r.to_office,
                "notes": r.notes,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    except Exception:
        payload["history_rows"] = []
    finally:
        try:
            if db_session:
                db_session.close()
        except Exception:
            pass
    # include attachments metadata (stored_path hidden for security)
    try:
        db_session = SessionLocal()
        atts = db_session.query(models.Attachment).filter(models.Attachment.document_id == doc.id).all()
        payload["attachments"] = [
            {"id": a.id, "original_filename": a.original_filename, "mime_type": a.mime_type, "size": a.size, "checksum": a.checksum} for a in atts
        ]
    except Exception:
        payload["attachments"] = []
    finally:
        try:
            if db_session:
                db_session.close()
        except Exception:
            pass
    return payload


def _extract_qr_token_from_value(qr_value: str | None) -> str | None:
    if qr_value is None:
        return None
    candidate = str(qr_value).strip()
    if not candidate:
        return None
    if "://" in candidate:
        parsed = urlparse(candidate)
        path = parsed.path or ""
        marker = path.lower().find("/qr/")
        if marker >= 0:
            # Slice the original path: QR tokens are case-sensitive.
            candidate = path[marker + len("/qr/"):]
        else:
            candidate = path.rsplit("/", 1)[-1]
    if candidate.startswith("/"):
        candidate = candidate.lstrip("/")
    candidate = unquote(candidate).strip().strip("/")
    if not candidate:
        return None
    return candidate


def _find_document_by_qr_or_tracking(db: Session, qr_value: str):
    if not qr_value:
        return None
    qr_text = str(qr_value).strip()
    if not qr_text:
        return None
    normalized_value = qr_text.upper()

    token_value = _extract_qr_token_from_value(qr_text)
    if token_value:
        token_match = db.query(models.Document).filter(models.Document.qr_token == token_value).first()
        if token_match is not None:
            return token_match

    current = db.query(models.Document).filter(models.Document.tracking_number == normalized_value).first()
    if current is not None:
        return current

    current_qr = db.query(models.Document).filter(models.Document.qr_code_value == qr_text).first()
    if current_qr is not None:
        return current_qr

    # "ORD-12" or "ord 12" means ORD-000012; a bare "12" counts only when one series has it.
    numbers = {normalized_value, *tracking_numbers_for_query(qr_text)}
    matches = db.query(models.Document).filter(models.Document.tracking_number.in_(numbers)).limit(2).all()
    if len(matches) == 1:
        return matches[0]

    aliases = (
        db.query(models.DocumentTrackingNumberAlias)
        .filter(models.DocumentTrackingNumberAlias.tracking_number.in_(numbers))
        .limit(2)
        .all()
    )
    if len(aliases) != 1 or matches:
        return None
    return db.query(models.Document).filter(models.Document.id == aliases[0].document_id).first()


# The backend address as the viewer's browser reaches it (QR codes, preview and download links).
def _public_base_url() -> str:
    backend_url = (
        os.getenv("PUBLIC_BASE_URL")
        or os.getenv("BACKEND_PUBLIC_URL")
        or os.getenv("BACKEND_URL")
        or os.getenv("PUBLIC_BACKEND_URL")
        or os.getenv("API_BASE_URL")
        or "http://127.0.0.1:8001"
    ).strip().rstrip("/")
    return backend_url or "http://127.0.0.1:8001"


def _compute_qr_payload(doc: models.Document) -> str:
    qr_token = (getattr(doc, "qr_token", None) or "").strip()
    if not qr_token:
        raise HTTPException(status_code=500, detail="Document has no stable QR token")
    return f"{_public_base_url()}/qr/{quote(str(qr_token), safe='')}"


def _qr_image_path_for_document(doc: models.Document, payload: str) -> str:
    os.makedirs(QR_IMAGE_DIR, exist_ok=True)
    safe_tracking = (doc.tracking_number or f"DOC-{doc.id}").strip().replace(os.sep, "_").replace("/", "_")
    payload_digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return os.path.join(QR_IMAGE_DIR, f"{safe_tracking}_{payload_digest}.png")


def _ensure_qr_png(doc: models.Document, payload: str | None = None, *, force: bool = False) -> str:
    payload = payload or _compute_qr_payload(doc)
    image_path = _qr_image_path_for_document(doc, payload)
    os.makedirs(QR_IMAGE_DIR, exist_ok=True)
    try:
        if force or not os.path.exists(image_path):
            qr_img = qrcode.make(payload)
            qr_img.save(image_path, format="PNG")
    except Exception:
        raise HTTPException(status_code=500, detail="Unable to generate the QR PNG image")
    return image_path


def _render_qr_label_pdf(documents: list[models.Document]):
    buffer = io.BytesIO()
    page_width, page_height = letter

    # The chosen QR label density is a compact, scan-friendly 4 x 6 page layout.
    # It prevents the QR from consuming too much page area while still leaving
    # enough room for the metadata below it.
    margin = 24
    columns = 4
    rows = 6

    label_width = (page_width - (margin * 2)) / columns
    label_height = (page_height - (margin * 2)) / rows

    # Keep the QR code in a forgiving size range for standard printer output.
    qr_side = min(52, label_width - 24, (label_height * 0.48))
    if qr_side < 40:
        qr_side = 40

    pdf = canvas.Canvas(buffer, pagesize=letter)

    for index, doc in enumerate(documents):
        if index > 0 and index % (columns * rows) == 0:
            pdf.showPage()

        local_index = index % (columns * rows)
        col = local_index % columns
        row_from_top = local_index // columns

        label_left = margin + col * label_width
        label_bottom = page_height - margin - (row_from_top + 1) * label_height

        qr_x = label_left + (label_width - qr_side) / 2
        qr_y = label_bottom + label_height - 24 - qr_side

        # Draw QR in the upper part of the label cell so the metadata is below it.
        value = _compute_qr_payload(doc) if (doc.qr_token or "").strip() else (doc.tracking_number or f"DOC-{doc.id}")
        qr_img = qrcode.make(str(value))
        qr_buffer = io.BytesIO()
        qr_img.save(qr_buffer, format="PNG")
        qr_buffer.seek(0)
        image = ImageReader(qr_buffer)

        pdf.drawImage(
            image,
            qr_x,
            qr_y,
            width=qr_side,
            height=qr_side,
            mask="auto",
        )

        text_y = label_bottom + 12
        pdf.setFont("Helvetica-Bold", 8)
        pdf.drawString(label_left + 8, text_y, f"{doc.tracking_number or 'No tracking'}")

        text_y += 13
        pdf.setFont("Helvetica", 7)
        title = (doc.title or "Untitled")[:38]
        pdf.drawString(label_left + 8, text_y, title)

        text_y += 12
        office = doc.current_office or "No location"
        pdf.drawString(label_left + 8, text_y, office)

    pdf.save()
    buffer.seek(0)
    return buffer


def _get_history_event_timestamp(item: dict):
    if item is None:
        return ""
    if item.get("created_at"):
        return str(item.get("created_at"))
    if item.get("date") and item.get("time"):
        return f"{item.get('date')} {item.get('time')}"
    if item.get("date"):
        return item.get("date")
    return ""


# Fields the system sets; an edit may send them back unchanged but never change them.
SYSTEM_MANAGED_FIELDS = ("created_by", "qr_code_value", "attachment_name", "date_registered")
OFFICE_EDIT_REFUSALS = {
    "current_office": "A document moves to another office only by passing it (Pass), so the trail records the move.",
    "originating_office": "The originating office is set at registration and cannot be edited.",
}


def _same_name(a, b) -> bool:
    return (a or "").strip().lower() == (b or "").strip().lower()


def _edited_reference(current_name, current_id, name, label):
    """(name, id) for an edited category or type: unchanged keeps its old link; None clears."""
    if not (name or "").strip():
        return None, None
    if _same_name(name, current_name):
        return current_name, current_id
    return _typed_name(name, label), None


def _tracking_number_conditions(search: str) -> list:
    """Search conditions for a tracking number: a current one, or one a document had before its type changed."""
    numbers = tracking_numbers_for_query(search)
    earlier = select(models.DocumentTrackingNumberAlias.document_id).where(
        models.DocumentTrackingNumberAlias.tracking_number.in_([search.strip().upper(), *numbers]))
    return [models.Document.tracking_number.in_(numbers), models.Document.id.in_(earlier)]


def _ensure_document_office_association(db: Session, document_id: int, office_id: int | None) -> None:
    if office_id is None:
        return
    existing = db.query(models.DocumentOffice.id).filter(
        models.DocumentOffice.document_id == document_id,
        models.DocumentOffice.office_id == office_id,
    ).first()
    if existing is None:
        db.add(models.DocumentOffice(document_id=document_id, office_id=office_id))


def _parse_document_date_filter(value: str, is_end: bool = False) -> str:
    """Normalize a document-date filter to an ISO date for date_registered."""
    text = str(value).strip()
    if re.fullmatch(r"\d{4}", text):
        year = int(text)
        if year < 1 or year > 9999:
            raise HTTPException(status_code=400, detail=f"Invalid document date: {value}. Use YYYY or YYYY-MM-DD.")
        return f"{year:04d}-{'12-31' if is_end else '01-01'}"

    for date_format in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, date_format).strftime("%Y-%m-%d")
        except ValueError:
            continue

    raise HTTPException(status_code=400, detail=f"Invalid document date: {value}. Use YYYY or YYYY-MM-DD.")


def _document_title_year_expression():
    """Use structured series year, falling back to legacy title parsing."""
    return func.coalesce(models.Document.series_year, cast(func.substring(models.Document.title, TITLE_YEAR_PATTERN), Integer))


def _is_year_only_filter(value: str) -> bool:
    return bool(re.fullmatch(r"\d{4}", str(value).strip()))


def _is_current_date_filter(value: str) -> bool:
    return str(value).strip().lower() == "current_date"


def _serialize_office_document(doc: models.Document):
    return {
        "id": doc.id,
        "tracking_number": doc.tracking_number,
        "qr_token": doc.qr_token,
        "canonical_qr_url": _compute_qr_payload(doc) if doc.qr_token else None,
        "document_number": doc.document_number,
        "series_year": doc.series_year,
        "title": doc.title,
        "description": doc.description,
        "document_type": doc.document_type,
        "category": doc.category,
        "originating_office": doc.originating_office,
        "date_registered": doc.date_registered,
        "attachment_name": doc.attachment_name,
        "qr_code_value": doc.qr_code_value,
        "due_date": doc.due_date.isoformat() if doc.due_date else None,
        "stage": doc.stage,
        "archived": bool(doc.archived),
        "archived_at": doc.archived_at,
        "created_at": doc.created_at,
        "updated_at": doc.updated_at,
    }


def _office_tracking_document(doc: models.Document):
    """What an office sees of a document it does not hold (not yet received, or passed on):
    enough to track it, none of its contents."""
    return {
        "id": doc.id,
        "tracking_number": doc.tracking_number,
        "title": doc.title,
        "document_number": doc.document_number,
        "series_year": doc.series_year,
        "tracking_only": True,
    }


def _resolve_office_monitoring_id(db: Session, current_user: models.User, requested_office_id: int | None) -> int:
    assigned_office_id = getattr(current_user, "office_id", None)
    # A Super Administrator may monitor any active office, whether or not they have one of their own.
    if requested_office_id is None or normalize_user_role(getattr(current_user, "role", None)) != "Super Administrator":
        if assigned_office_id is None:
            raise HTTPException(status_code=403, detail="Office assignment required")
        return assigned_office_id
    office = db.query(models.Office).filter(
        models.Office.id == requested_office_id,
        models.Office.is_active.is_(True),
    ).first()
    if office is None:
        raise HTTPException(status_code=404, detail="Office not found")
    return office.id


@router.get("/office", response_model=schemas.PaginatedDocumentResponse)
@router.get("/my-office", response_model=schemas.PaginatedDocumentResponse)
def list_office_documents(
    search: str | None = Query(default=None),
    status: str | None = None,
    document_type: str | None = None,
    year: int | None = Query(default=None, ge=1, le=9999),
    receipt_status: str | None = Query(default=None),
    office_id: int | None = Query(default=None, ge=1),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_documents")
    monitoring_office_id = _resolve_office_monitoring_id(db, current_user, office_id)

    if search and not user_has_permission(current_user, "search_office_documents"):
        raise HTTPException(status_code=403, detail="Permission denied")
    office_document_ids = db.query(models.DocumentOffice.document_id).filter(
        models.DocumentOffice.office_id == monitoring_office_id
    )
    query = db.query(models.Document).filter(
        models.Document.id.in_(office_document_ids),
        models.Document.archived.is_(False),
    )

    if search:
        like = f"%{search}%"
        search_conditions = [
            models.Document.tracking_number.ilike(like),
            models.Document.document_number.ilike(like),
            cast(models.Document.series_year, String).ilike(like),
            models.Document.title.ilike(like),
            models.Document.document_type.ilike(like),
        ]
        search_conditions.extend(_tracking_number_conditions(search))
        query = query.filter(or_(*search_conditions))
    if status:
        query = query.filter(models.Document.status == status)
    if document_type:
        query = query.filter(models.Document.document_type == document_type)
    if year is not None:
        query = query.filter(models.Document.series_year == year)
    if receipt_status:
        normalized_receipt_status = receipt_status.strip().lower().replace(" ", "_")
        received_ids = db.query(models.DocumentReceipt.document_id).filter(
            models.DocumentReceipt.office_id == monitoring_office_id
        )
        if normalized_receipt_status == "received":
            query = query.filter(models.Document.id.in_(received_ids))
        elif normalized_receipt_status in {"not_received", "not_yet_received"}:
            query = query.filter(~models.Document.id.in_(received_ids))
        else:
            raise HTTPException(status_code=400, detail="Invalid receipt_status filter")

    sort_columns = {
        "created_at": models.Document.created_at,
        "updated_at": models.Document.updated_at,
        "title": models.Document.title,
        "tracking_number": models.Document.tracking_number,
        "status": models.Document.status,
        "document_type": models.Document.document_type,
        "series_year": models.Document.series_year,
    }
    sort_column = sort_columns.get(sort_by, models.Document.created_at)
    if sort_by == "tracking_number":
        sequence_expression = cast(func.substring(models.Document.tracking_number, r"([0-9]+)$"), Integer)
        sort_expression = sequence_expression.asc() if sort_order.lower() == "asc" else sequence_expression.desc()
    else:
        sort_expression = sort_column.asc() if sort_order.lower() == "asc" else sort_column.desc()

    total = query.count()
    total_pages = (total + page_size - 1) // page_size
    docs = query.order_by(sort_expression, models.Document.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    document_ids = [doc.id for doc in docs]
    receipts = db.query(models.DocumentReceipt).filter(
        models.DocumentReceipt.document_id.in_(document_ids),
        models.DocumentReceipt.office_id == monitoring_office_id,
    ).all() if document_ids else []
    receipts_by_document_id = {receipt.document_id: receipt for receipt in receipts}
    items = []
    super_admin = normalize_user_role(getattr(current_user, "role", None)) == "Super Administrator"
    for doc in docs:
        holds = super_admin or _office_holds_document(db, doc, monitoring_office_id)
        item = _serialize_office_document(doc) if holds else {
            **_office_tracking_document(doc), "archived": bool(doc.archived), "created_at": doc.created_at,
        }
        receipt = receipts_by_document_id.get(doc.id)
        item["office_receipt_status"] = receipt.status if receipt else "Not Yet Received"
        item["office_receipt_confirmed_at"] = receipt.confirmed_at if receipt else None
        items.append(item)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "available_years": [],
    }


@router.get("/office/received-count")
def count_received_office_documents(
    office_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_documents")
    monitoring_office_id = _resolve_office_monitoring_id(db, current_user, office_id)
    total = (
        db.query(func.count(models.Document.id))
        .filter(
            models.Document.archived.is_(False),
            or_(
                models.Document.current_office_id == monitoring_office_id,
                exists().where(
                    models.DocumentOffice.document_id == models.Document.id,
                    models.DocumentOffice.office_id == monitoring_office_id,
                ),
                exists().where(
                    models.DocumentReceipt.document_id == models.Document.id,
                    models.DocumentReceipt.office_id == monitoring_office_id,
                    models.DocumentReceipt.status == "Received",
                ),
                exists().where(
                    models.DocumentHandoff.document_id == models.Document.id,
                    models.DocumentHandoff.receiving_office_id == monitoring_office_id,
                    models.DocumentHandoff.status == "Received",
                ),
            ),
        )
        .scalar()
    ) or 0
    return {"office_id": monitoring_office_id, "total": total}


def _associated_with_office(db: Session, office_id: int):
    """Documents an office may open: ones it is associated with, or ones sent to it."""
    return or_(
        models.Document.id.in_(
            db.query(models.DocumentOffice.document_id).filter(models.DocumentOffice.office_id == office_id)
        ),
        models.Document.id.in_(
            db.query(models.DocumentHandoff.document_id).filter(
                models.DocumentHandoff.receiving_office_id == office_id,
                models.DocumentHandoff.status.in_(("Pending Receipt", "Received")),
            )
        ),
    )


@router.get("/office/{document_id:int}")
def get_office_document(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_office_document_details")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required")
    doc = db.query(models.Document).filter(
        models.Document.id == document_id,
        _associated_with_office(db, current_user.office_id),
    ).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found or not associated with your office")
    holds = _office_holds_document(db, doc, current_user.office_id)
    payload = _serialize_office_document(doc) if holds else _office_tracking_document(doc)
    receipt = db.query(models.DocumentReceipt).filter(
        models.DocumentReceipt.document_id == document_id,
        models.DocumentReceipt.office_id == current_user.office_id,
    ).first()
    payload["office_receipt_status"] = receipt.status if receipt else "Not Yet Received"
    payload["office_receipt_confirmed_at"] = receipt.confirmed_at if receipt else None
    return payload


def _held_by_office(office_id: int):
    """Documents in an office's custody, by the same rule handoffs use: the recorded
    current office, or the office association when no current office is recorded."""
    return or_(
        models.Document.current_office_id == office_id,
        (models.Document.current_office_id.is_(None)) & exists().where(
            models.DocumentOffice.document_id == models.Document.id,
            models.DocumentOffice.office_id == office_id,
        ),
    )


def _pending_handoffs(db: Session):
    return (
        db.query(models.DocumentHandoff)
        .join(models.Document, models.Document.id == models.DocumentHandoff.document_id)
        .filter(models.DocumentHandoff.status == "Pending Receipt", models.Document.archived.is_(False))
    )


@router.get("/office/queue")
def office_queue(
    office_id: int | None = Query(default=None, ge=1),
    search: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """An office's work: documents waiting for it to receive, documents it holds,
    documents it sent that are not received yet, and its recent activity."""
    require_permission(current_user, "view_office_documents")
    monitoring_office_id = _resolve_office_monitoring_id(db, current_user, office_id)
    if search and not user_has_permission(current_user, "search_office_documents"):
        raise HTTPException(status_code=403, detail="Permission denied")
    office = db.get(models.Office, monitoring_office_id)
    now = datetime.now(timezone.utc)
    overdue_hours = transit_overdue_hours(db)
    day_start = _lgu_day_start_utc()
    order = (models.DocumentHandoff.sent_at.asc(), models.DocumentHandoff.id.asc())

    incoming = [
        _pending_handoff_item(row, now, overdue_hours)
        for row in _pending_handoffs(db).filter(models.DocumentHandoff.receiving_office_id == monitoring_office_id).order_by(*order)
    ]
    outgoing = [
        _pending_handoff_item(row, now, overdue_hours)
        for row in _pending_handoffs(db).filter(models.DocumentHandoff.sending_office_id == monitoring_office_id).order_by(*order)
    ]

    sent_away = db.query(models.DocumentHandoff.document_id).filter(
        models.DocumentHandoff.status == "Pending Receipt",
        models.DocumentHandoff.sending_office_id == monitoring_office_id,
    )
    holding_query = db.query(models.Document).filter(
        models.Document.archived.is_(False),
        _held_by_office(monitoring_office_id),
        ~models.Document.id.in_(sent_away),
    )
    if search and search.strip():
        like = f"%{search.strip()}%"
        conditions = [
            models.Document.tracking_number.ilike(like),
            models.Document.document_number.ilike(like),
            models.Document.title.ilike(like),
            models.Document.document_type.ilike(like),
        ]
        conditions.extend(_tracking_number_conditions(search))
        holding_query = holding_query.filter(or_(*conditions))
    holding_total = holding_query.count()
    held_docs = holding_query.order_by(models.Document.updated_at.desc(), models.Document.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    held_ids = [doc.id for doc in held_docs]
    received_at = dict(
        db.query(models.DocumentReceipt.document_id, func.max(models.DocumentReceipt.confirmed_at))
        .filter(models.DocumentReceipt.office_id == monitoring_office_id, models.DocumentReceipt.document_id.in_(held_ids))
        .group_by(models.DocumentReceipt.document_id)
        .all()
    ) if held_ids else {}
    holding = [
        {
            **_document_brief(doc),
            "document_type": doc.document_type,
            "document_number": doc.document_number,
            "series_year": doc.series_year,
            "received_at": _utc_iso(received_at.get(doc.id)),
            "since": _utc_iso(received_at.get(doc.id) or doc.created_at),
        }
        for doc in held_docs
    ]

    # Documents this office passed on and another office received: tracked, not opened, to the end.
    passed_on, tracked_ids = [], set()
    delivered = (
        db.query(models.DocumentHandoff)
        .filter(models.DocumentHandoff.sending_office_id == monitoring_office_id, models.DocumentHandoff.status == "Received")
        .order_by(models.DocumentHandoff.sent_at.desc(), models.DocumentHandoff.id.desc())
    )
    for row in delivered:
        doc = row.document
        if doc is None or doc.id in tracked_ids or _office_holds_document(db, doc, monitoring_office_id):
            continue
        tracked_ids.add(doc.id)
        in_transit = db.query(models.DocumentHandoff).filter(
            models.DocumentHandoff.document_id == doc.id, models.DocumentHandoff.status == "Pending Receipt",
        ).first()
        passed_on.append({
            **_document_brief(doc),
            "to_office": row.receiving_office.name if row.receiving_office else None,
            "sent_at": _utc_iso(row.sent_at),
            "now_at": "Archived" if doc.archived else (
                f"In transit → {in_transit.receiving_office.name}" if in_transit and in_transit.receiving_office else doc.current_office
            ),
        })
        if len(passed_on) >= PASSED_ON_LIMIT:
            break

    feed_size = 15
    events = _handoff_events(db.query(models.DocumentHandoff).filter(
        or_(models.DocumentHandoff.sending_office_id == monitoring_office_id, models.DocumentHandoff.receiving_office_id == monitoring_office_id)
    ).order_by(models.DocumentHandoff.sent_at.desc()).limit(feed_size))
    events += [_receipt_event(row) for row in db.query(models.DocumentReceipt).filter(
        models.DocumentReceipt.office_id == monitoring_office_id
    ).order_by(models.DocumentReceipt.confirmed_at.desc()).limit(feed_size)]
    events += [_action_event(row) for row in db.query(models.DocumentAction).filter(
        models.DocumentAction.office_id == monitoring_office_id
    ).order_by(models.DocumentAction.performed_at.desc()).limit(feed_size)]
    # every "at" is UTC ISO text, so it sorts chronologically
    events.sort(key=lambda event: event["at"] or "", reverse=True)

    return {
        "passed_on": passed_on,
        "office": {"id": monitoring_office_id, "name": office.name if office else None},
        "own_office": monitoring_office_id == getattr(current_user, "office_id", None),
        "overdue_hours": overdue_hours,
        "summary": {
            "incoming": len(incoming),
            "incoming_overdue": sum(1 for item in incoming if item["overdue"]),
            "holding": holding_total,
            "outgoing": len(outgoing),
            "outgoing_overdue": sum(1 for item in outgoing if item["overdue"]),
            "received_today": db.query(models.DocumentReceipt).filter(
                models.DocumentReceipt.office_id == monitoring_office_id, models.DocumentReceipt.confirmed_at >= day_start
            ).count(),
            "sent_today": db.query(models.DocumentHandoff).filter(
                models.DocumentHandoff.sending_office_id == monitoring_office_id, models.DocumentHandoff.sent_at >= day_start
            ).count(),
        },
        "incoming": incoming,
        "holding": {"items": holding, "total": holding_total, "page": page, "page_size": page_size,
                    "total_pages": (holding_total + page_size - 1) // page_size},
        "outgoing": outgoing,
        "recent_activity": events[:feed_size],
    }


@router.get("/office/overview")
def office_overview(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Every active office's workload at a glance, for the Super Administrator's Office Dashboard."""
    if normalize_user_role(getattr(current_user, "role", None)) != "Super Administrator":
        raise HTTPException(status_code=403, detail="Super Administrator access required")
    now = datetime.now(timezone.utc)
    overdue_hours = transit_overdue_hours(db)
    offices = db.query(models.Office).filter(models.Office.is_active.is_(True)).order_by(models.Office.name.asc()).all()
    pending = _pending_handoffs(db).all()
    items = []
    for office in offices:
        incoming = [row for row in pending if row.receiving_office_id == office.id]
        outgoing_ids = {row.document_id for row in pending if row.sending_office_id == office.id}
        held_ids = {document_id for (document_id,) in db.query(models.Document.id).filter(models.Document.archived.is_(False), _held_by_office(office.id))}
        items.append({
            "id": office.id,
            "name": office.name,
            "office_code": office.office_code,
            "incoming": len(incoming),
            "incoming_overdue": sum(1 for row in incoming if _pending_handoff_item(row, now, overdue_hours)["overdue"]),
            "holding": len(held_ids - outgoing_ids),
            "outgoing": len(outgoing_ids),
        })
    return {"overdue_hours": overdue_hours, "items": items}


@router.get("/office/history")
def list_office_history(
    office_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_history")
    monitoring_office_id = _resolve_office_monitoring_id(db, current_user, office_id)
    rows = (
        db.query(models.DocumentReceipt)
        .join(models.DocumentOffice, models.DocumentOffice.document_id == models.DocumentReceipt.document_id)
        .filter(models.DocumentReceipt.office_id == monitoring_office_id)
        .filter(models.DocumentOffice.office_id == monitoring_office_id)
        .order_by(models.DocumentReceipt.confirmed_at.desc())
        .all()
    )
    return {
        "office_id": monitoring_office_id,
        "items": [_serialize_document_receipt(row) for row in rows],
        "total": len(rows),
    }


@router.get("", response_model=schemas.PaginatedDocumentResponse)
def list_documents(
    search: str | None = Query(default=None),
    status: str | None = None,
    document_type: str | None = None,
    page_type: str | None = Query(default=None, description="A type's own page: its counts and filter values cover only that type"),
    category: str | None = None,
    current_office: str | None = None,
    stage: str | None = None,
    year: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    priority: str | None = None,
    location: str | None = Query(default=None, description="in_transit or at_office"),
    visibility: str | None = Query(default=None, description="public or private"),
    public_allowed: bool | None = Query(default=None),
    has_attachment: bool | None = Query(default=None),
    archived_by: str | None = Query(default=None),
    archived_within_days: int | None = Query(default=None, ge=1, le=3660),
    archived: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
    sort_by: str = Query(default="created_at"),
    sort_order: str = Query(default="desc"),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_documents")
    query = db.query(models.Document)
    if archived is not None:
        query = query.filter(models.Document.archived.is_(archived))
    else:
        query = query.filter(models.Document.archived.is_(False))
    if page_type:
        query = query.filter(models.Document.document_type == page_type)
    in_transit = exists().where(
        models.DocumentHandoff.document_id == models.Document.id,
        models.DocumentHandoff.status == "Pending Receipt",
    )
    with_attachment = exists().where(models.Attachment.document_id == models.Document.id)
    # Counts over the whole list, before search and filters, for the screen's summary.
    summary = {
        "total": query.count(),
        "in_transit": query.filter(in_transit).count(),
        "public": query.filter(models.Document.is_public.is_(True)).count(),
        "without_attachment": query.filter(~with_attachment).count(),
    }
    available_statuses = sorted(value for (value,) in query.with_entities(models.Document.status).distinct() if value)
    available_document_types = sorted(value for (value,) in query.with_entities(models.Document.document_type).distinct() if value)
    available_categories = sorted(value for (value,) in query.with_entities(models.Document.category).distinct() if value)
    available_offices = sorted(value for (value,) in query.with_entities(models.Document.current_office).distinct() if value)
    available_stages = sorted((value for (value,) in query.with_entities(models.Document.stage).distinct() if value),
                              key=lambda value: stages.ORDER.index(value) if value in stages.ORDER else len(stages.ORDER))
    available_archivers = []
    if archived:
        recent_cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        summary["archived_last_30_days"] = query.filter(models.Document.archived_at >= recent_cutoff).count()
        available_archivers = sorted(value for (value,) in query.with_entities(models.Document.archived_by).distinct() if value)
    available_year_query = db.query(func.min(_document_title_year_expression()))
    if archived is not None:
        available_year_query = available_year_query.filter(models.Document.archived.is_(archived))
    else:
        available_year_query = available_year_query.filter(models.Document.archived.is_(False))
    if page_type:
        available_year_query = available_year_query.filter(models.Document.document_type == page_type)
    oldest_year = available_year_query.scalar()
    current_year = datetime.now(timezone.utc).year
    available_years = list(range(oldest_year, current_year + 1)) if oldest_year else [current_year]
    if search:
        like = f"%{search.lower()}%"
        search_conditions = [
            models.Document.tracking_number.ilike(like),
            models.Document.document_number.ilike(like),
            cast(models.Document.series_year, String).ilike(like),
            models.Document.title.ilike(like),
            models.Document.description.ilike(like),
            models.Document.document_type.ilike(like),
            models.Document.category.ilike(like),
            models.Document.originating_office.ilike(like),
            models.Document.current_office.ilike(like),
            models.Document.assigned_to.ilike(like),
            models.Document.status.ilike(like),
            models.Document.remarks.ilike(like),
            models.Document.author.ilike(like),
            models.Document.session.ilike(like),
            models.Document.created_by.ilike(like),
        ]
        search_conditions.extend(_tracking_number_conditions(search))
        query = query.filter(or_(*search_conditions))
    if status:
        query = query.filter(models.Document.status == status)
    if document_type:
        query = query.filter(models.Document.document_type == document_type)
    if category:
        query = query.filter(models.Document.category == category)
    if current_office:
        query = query.filter(models.Document.current_office == current_office)
    if stage:
        query = query.filter(models.Document.stage == stage)
    if priority:
        query = query.filter(models.Document.priority == priority)
    if location == "in_transit":
        query = query.filter(in_transit)
    elif location == "at_office":
        query = query.filter(~in_transit)
    elif location:
        raise HTTPException(status_code=400, detail="Invalid location: use in_transit or at_office.")
    if visibility in ("public", "private"):
        query = query.filter(models.Document.is_public.is_(visibility == "public"))
    elif visibility:
        raise HTTPException(status_code=400, detail="Invalid visibility: use public or private.")
    if public_allowed is not None:
        query = query.filter(models.Document.public_allowed.is_(public_allowed))
    if has_attachment is not None:
        query = query.filter(with_attachment if has_attachment else ~with_attachment)
    if archived_by:
        query = query.filter(models.Document.archived_by == archived_by)
    if archived_within_days:
        query = query.filter(models.Document.archived_at >= datetime.now(timezone.utc) - timedelta(days=archived_within_days))
    if year:
        year_text = str(year).strip()
        if not re.fullmatch(r"\d{4}", year_text):
            raise HTTPException(status_code=400, detail="Invalid year: use a 4-digit year.")
        title_year = _document_title_year_expression()
        query = query.filter(title_year == int(year_text))
    if start_date:
        if _is_year_only_filter(start_date):
            query = query.filter(_document_title_year_expression() >= int(str(start_date).strip()))
        else:
            query = query.filter(models.Document.date_registered >= _parse_document_date_filter(start_date))
    if end_date:
        if _is_current_date_filter(end_date):
            query = query.filter(_document_title_year_expression() <= datetime.now(timezone.utc).year)
        elif _is_year_only_filter(end_date):
            query = query.filter(_document_title_year_expression() <= int(str(end_date).strip()))
        else:
            query = query.filter(models.Document.date_registered <= _parse_document_date_filter(end_date, is_end=True))

    sort_columns = {
        "created_at": models.Document.created_at,
        "updated_at": models.Document.updated_at,
        "title": models.Document.title,
        "tracking_number": models.Document.tracking_number,
        "status": models.Document.status,
        "priority": models.Document.priority,
        "archived_at": models.Document.archived_at,
    }
    sort_column = sort_columns.get(sort_by, models.Document.created_at)
    if sort_by == "tracking_number":
        sequence_expression = cast(func.substring(models.Document.tracking_number, r"([0-9]+)$"), Integer)
        sort_expression = sequence_expression.asc() if sort_order.lower() == "asc" else sequence_expression.desc()
    else:
        sort_expression = sort_column.asc() if sort_order.lower() == "asc" else sort_column.desc()
    total = query.count()
    total_pages = max(1, (total + page_size - 1) // page_size)
    docs = (
        query.order_by(sort_expression, models.Document.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
        .all()
    )
    handoffs = {
        row.document_id: row
        for row in db.query(models.DocumentHandoff).filter(
            models.DocumentHandoff.document_id.in_([doc.id for doc in docs]),
            models.DocumentHandoff.status == "Pending Receipt",
        )
    } if docs else {}
    retention = retention_months(db) if archived else {}
    items = []
    for doc in docs:
        item = _serialize_document(doc)
        if archived:
            until = retain_until(doc, retention)
            item["retain_until"] = until.isoformat() if until else None
        handoff = handoffs.get(doc.id)
        item["in_transit_to"] = handoff.receiving_office.name if handoff and handoff.receiving_office else None
        item["in_transit_since"] = _as_utc(handoff.sent_at) if handoff else None
        items.append(item)
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": total_pages,
        "available_years": available_years,
        "available_statuses": available_statuses,
        "available_archivers": available_archivers,
        "available_document_types": available_document_types,
        "available_categories": available_categories,
        "available_offices": available_offices,
        "available_stages": available_stages,
        "summary": summary,
    }




@router.get("/{document_id:int}", response_model=schemas.DocumentResponse)
def get_document(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_document_details")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return _serialize_document(doc)


@router.put("/{document_id:int}", response_model=schemas.DocumentResponse)
def update_document(document_id: int, payload: schemas.DocumentUpdate, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "edit_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    if payload.tracking_number is not None and payload.tracking_number != doc.tracking_number:
        raise HTTPException(status_code=400, detail="Tracking numbers are generated automatically and cannot be changed.")

    data = payload.model_dump(exclude_unset=True)
    # Remarks are never overwritten or cleared: new text is added to the history as a new remark.
    new_remark = (data.pop("new_remark", None) or "").strip()
    typed_remark = (data.pop("remarks", None) or "").strip()
    if not new_remark and typed_remark != (doc.remarks or "").strip():
        new_remark = typed_remark
    # The edit form sends None for a cleared field; required columns cannot be cleared.
    for field, label in (("title", "Title"), ("status", "Status"), ("priority", "Priority"), ("is_public", "Public visibility")):
        if field in data and (data[field] is None or (isinstance(data[field], str) and not data[field].strip())):
            raise HTTPException(status_code=400, detail=f"{label} is required.")
    if "series_year" in data:
        data["series_year"] = _require_legislative_year(data["series_year"])
    if "due_date" in data:
        data["due_date"] = _parse_due_date(data["due_date"])
    for field in SYSTEM_MANAGED_FIELDS:
        if field in data and data[field] != getattr(doc, field):
            raise HTTPException(status_code=400, detail="This field is managed by the system and cannot be edited.")
    for field, message in OFFICE_EDIT_REFUSALS.items():
        if field in data and not (data[field] and _same_name(data[field], getattr(doc, field))):
            raise HTTPException(status_code=400, detail=message)
    references = {}
    if "category" in data:
        references["category"] = _edited_reference(doc.category, doc.category_id, data["category"], "Category")
    retyped = False
    if "document_type" in data:
        type_name = _document_type(data["document_type"])
        retyped = type_name != doc.document_type
        references["document_type"] = (type_name, None) if retyped else (doc.document_type, doc.document_type_id)
    previous_visibility = bool(doc.is_public)
    if "public_allowed" in data and data["public_allowed"] is None:
        raise HTTPException(status_code=400, detail="Okay for public is required.")
    allowed = data.get("public_allowed", doc.public_allowed is not False)
    if not allowed:
        # A document not for public can never be public: switching it off makes a public one private.
        if data.get("is_public"):
            raise HTTPException(status_code=400, detail="This document is set as not for public, so it cannot be made public.")
    if "is_public" in data and data["is_public"] != previous_visibility:
        require_permission(current_user, "manage_public_visibility")
    if not allowed and previous_visibility:
        data["is_public"] = False  # no visibility permission needed: it is only ever taken off public
    # apply simple fields
    for field, value in data.items():
        if field in ("document_type", "category", "originating_office", "current_office", *SYSTEM_MANAGED_FIELDS):
            continue
        setattr(doc, field, value)
    # None clears both the name and its link.
    if "category" in references:
        doc.category, doc.category_id = references["category"]
    if "document_type" in references:
        doc.document_type, doc.document_type_id = references["document_type"]
    if new_remark:
        _add_remark(doc, new_remark, current_user)
        data["remarks"] = new_remark
    previous_tracking_number = doc.tracking_number
    if retyped:
        # The number always matches the type, so a new type means the next number in its series.
        _assign_system_tracking_number(db, doc)

    db.commit()
    db.refresh(doc)
    if retyped:
        _ensure_qr_png(doc, doc.qr_code_value or None)
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="TRACKING_NUMBER_CHANGED",
            target_type="document",
            target_id=str(doc.id),
            details=f"{previous_tracking_number} is now {doc.tracking_number} after its type changed to {doc.document_type}",
        )
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="DOCUMENT_UPDATED",
        target_type="document",
        target_id=str(doc.id),
        details=f"Updated document {doc.tracking_number}; fields={','.join(sorted(data.keys()))}",
    )
    if "is_public" in data and bool(doc.is_public) != previous_visibility:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="DOCUMENT_VISIBILITY_CHANGED",
            target_type="document",
            target_id=str(doc.id),
            details=f"Set {doc.tracking_number} public visibility to {'public' if doc.is_public else 'private'}",
        )
    return _serialize_document(doc)


@router.post("/register", response_model=schemas.DocumentResponse)
def register_document(
    title: str = Form(...),
    document_number: Optional[str] = Form(None),
    series_year: Optional[int] = Form(None),
    description: Optional[str] = Form(None),
    category: Optional[str] = Form(None),
    document_type: Optional[str] = Form(None),
    office_id: Optional[int] = Form(None),
    current_office: Optional[str] = Form(None),
    assigned_to: Optional[str] = Form(None),
    action_required: Optional[str] = Form(None),
    author: Optional[str] = Form(None),
    priority: Optional[str] = Form("Medium"),
    due_date: Optional[str] = Form(None),
    allow_duplicate_number: bool = Form(False),
    tracking_number: Optional[str] = Form(None),
    stage: Optional[str] = Form(None),
    public_allowed: bool = Form(True),
    file: UploadFile | None = File(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "register_documents")

    title = (title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Title is required")

    series_year = _require_legislative_year(series_year)

    if (tracking_number or "").strip():
        raise HTTPException(status_code=400, detail="Tracking numbers are generated automatically.")
    _require_registration_details(document_type=document_type, category=category, due_date=due_date,
                                  assigned_to=assigned_to, action_required=action_required, author=author)

    placement = _registration_placement(
        db, current_user, office_id=office_id, office_name=current_office, category=category, document_type=document_type,
        due_date=due_date,
    )

    inferred_number = _extract_legislative_number(file.filename if file and file.filename else title)
    typed_number = (document_number or "").strip() or None
    stage, document_number = registration_stage(
        placement["document_type"], stage,
        typed_number or (inferred_number or "").strip() or None, number_was_typed=typed_number is not None,
    )
    number_problem = _number_problem(placement["document_type"], stage, document_number)
    if number_problem:
        raise HTTPException(status_code=400, detail=number_problem)

    uploaded_content = None
    uploaded_checksum = None
    original_filename = os.path.basename(file.filename or "") if file is not None else None
    if file is not None:
        _, ext = os.path.splitext(original_filename.lower())
        if ext not in ALLOWED_EXTENSIONS:
            raise HTTPException(status_code=400, detail="Unsupported file type. Upload a PDF, DOC, or DOCX file.")
        if upload_type_problem(db, original_filename):
            raise HTTPException(status_code=400, detail=upload_type_problem(db, original_filename))
        uploaded_content = file.file.read(MAX_FILE_SIZE + 1)
        if len(uploaded_content) > max_upload_bytes(db):
            raise HTTPException(status_code=413, detail=too_large(db))
        uploaded_checksum = hashlib.sha256(uploaded_content).hexdigest()
        duplicate_documents = _documents_with_checksum(db, uploaded_checksum)
        if duplicate_documents:
            raise HTTPException(status_code=409, detail=_duplicate_reason(duplicate_documents))

    if not allow_duplicate_number:
        type_name = placement["document_type"]
        same_number = _documents_with_number(db, type_name, document_number, series_year)
        if same_number:
            raise HTTPException(status_code=409, detail=_duplicate_number_detail(same_number))

    try:
        doc = _new_registered_document(
            db, current_user, placement,
            title=title, document_number=document_number, series_year=series_year, description=description,
            assigned_to=assigned_to, action_required=(action_required or "").strip() or None, author=author, priority=priority, stage=stage,
            public_allowed=public_allowed,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if file is not None:
        try:
            os.makedirs(UPLOAD_DIR, exist_ok=True)
            content = uploaded_content or b""
            safe_name = f"{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{original_filename}"
            dest_path = os.path.join(UPLOAD_DIR, safe_name)
            with open(dest_path, "wb") as fh:
                fh.write(content)
            doc.attachment_name = safe_name
            db.add(models.Attachment(
                document_id=doc.id,
                original_filename=original_filename,
                stored_path=dest_path,
                mime_type=file.content_type or mimetypes.guess_type(original_filename)[0],
                size=len(content),
                checksum=uploaded_checksum,
            ))
            db.commit()
        except Exception as exc:
            db.rollback()
            raise HTTPException(status_code=500, detail=f"Failed to save uploaded file: {exc}")

    db.refresh(doc)
    _record_registration(db, current_user, doc)
    db.refresh(doc)
    return _serialize_document(doc)


@router.post("/{document_id:int}/qr")
def regenerate_qr(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "generate_qr_codes")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    payload = _compute_qr_payload(doc)
    _ensure_qr_png(doc, payload, force=True)
    doc.qr_code_value = payload
    db.commit()
    db.refresh(doc)

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="QR_GENERATED",
        target_type="document",
        target_id=str(doc.id),
        details=f"Generated QR payload for {doc.tracking_number}",
    )

    return {
        "document_id": doc.id,
        "tracking_number": doc.tracking_number,
        "qr_payload": payload,
        "qr_image_url": f"/documents/{doc.id}/qr-image",
        "status": "generated",
    }




@router.get("/{document_id:int}/qr-image")
def get_document_qr_image(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_qr_tracking")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    payload = _compute_qr_payload(doc)
    if doc.qr_code_value != payload:
        # The server's address changed since the link was stored. Refreshing it is housekeeping,
        # not an edit, so updated_at keeps its value instead of taking the model's onupdate.
        db.execute(
            update(models.Document)
            .where(models.Document.id == doc.id)
            .values(qr_code_value=payload, updated_at=models.Document.updated_at)
        )
        db.commit()
    image_path = _ensure_qr_png(doc, payload)
    if not os.path.exists(image_path):
        raise HTTPException(status_code=404, detail="QR image not found")

    return FileResponse(image_path, media_type="image/png")


# The most passed-on documents the Office Dashboard lists for tracking.
PASSED_ON_LIMIT = 20
# A pending handoff older than this is flagged as overdue on the QR Tracking screen.
# A pending handoff that ended without receipt; custody never moved, so the sender still holds the document.
CLOSED_HANDOFF_STATUSES = ("Cancelled", "Returned")
# A scan is a lookup on the QR Tracking screen or a scanned link opened by office staff.
QR_SCAN_RECOGNIZED = ("QR_SCAN_SUCCESS", "OFFICE_QR_ACCESS", "OFFICE_QR_ACCESS_DENIED")
QR_SCAN_UNRECOGNIZED = ("QR_SCAN_UNRECOGNIZED", "OFFICE_QR_ACCESS_FAILED")
QR_SCAN_ACTIONS = QR_SCAN_RECOGNIZED + QR_SCAN_UNRECOGNIZED


QR_REPEAT_SCAN_MINUTES = 5
QR_CARD_LIST_SIZE = 10  # items a clicked count card lists on the QR Tracking screen
QR_ACTIVITY_SIZES = (10, 20, 30)  # how many recent activities the QR Tracking screen may show


def _without_repeat_scans(logs):
    """Scan logs, oldest first, less the ones that repeat the same person's scan of the same code
    within QR_REPEAT_SCAN_MINUTES of their previous one."""
    last_seen, kept = {}, []
    window = timedelta(minutes=QR_REPEAT_SCAN_MINUTES)
    for log in logs:
        key = (log.actor, str(log.target_id))
        previous = last_seen.get(key)
        last_seen[key] = log.created_at
        if previous is None or log.created_at - previous > window:
            kept.append(log)
    return kept


def _lgu_day_start_utc() -> datetime:
    now_local = datetime.now(LGU_TIMEZONE)
    return now_local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)


def _as_utc(value: datetime | None) -> datetime | None:
    """Stored times are UTC; SQLite returns them without a zone and PostgreSQL may use the session's."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def _utc_iso(value: datetime | None) -> str | None:
    value = _as_utc(value)
    return value.isoformat() if value else None


def _document_brief(doc: models.Document | None) -> dict:
    if doc is None:
        return {"document_id": None, "tracking_number": None, "title": None}
    return {"document_id": doc.id, "tracking_number": doc.tracking_number, "title": doc.title}


def _employee_name(user: models.User | None) -> str | None:
    return (user.full_name or user.username) if user else None


def _handoff_event(row: models.DocumentHandoff) -> dict:
    return {
        "type": "sent",
        "at": _utc_iso(row.sent_at),
        "office": row.sending_office.name if row.sending_office else None,
        "to_office": row.receiving_office.name if row.receiving_office else None,
        "actor": _employee_name(row.sending_employee),
        "detail": None,
        **_document_brief(row.document),
    }


def _closed_handoff_event(row: models.DocumentHandoff) -> dict:
    """The sender cancelling a handoff, or the receiver returning it, before receipt."""
    returned = row.status == "Returned"
    sender = row.sending_office.name if row.sending_office else None
    receiver = row.receiving_office.name if row.receiving_office else None
    return {
        "type": "returned" if returned else "cancelled",
        "at": _utc_iso(row.closed_at),
        # The acting office first: the receiver returns it to the sender; the sender cancels it towards the receiver.
        "office": receiver if returned else sender,
        "to_office": sender if returned else receiver,
        "actor": _employee_name(row.closed_by),
        "detail": row.close_reason,
        **_document_brief(row.document),
    }


def _handoff_events(rows) -> list[dict]:
    events = []
    for row in rows:
        events.append(_handoff_event(row))
        if row.status in CLOSED_HANDOFF_STATUSES and row.closed_at is not None:
            events.append(_closed_handoff_event(row))
    return events


def _receipt_event(row: models.DocumentReceipt) -> dict:
    return {
        "type": "received",
        "at": _utc_iso(row.confirmed_at),
        "office": row.office.name if row.office else None,
        "to_office": None,
        "actor": _employee_name(row.confirmed_by),
        "detail": None,
        **_document_brief(row.document),
    }


def _action_event(row: models.DocumentAction) -> dict:
    return {
        "type": "action",
        "at": _utc_iso(row.performed_at),
        "office": row.office.name if row.office else None,
        "to_office": None,
        "actor": _employee_name(row.employee),
        "detail": row.action_type + (f": {row.notes}" if row.notes else ""),
        **_document_brief(row.document),
    }


def _pending_handoff_item(row: models.DocumentHandoff, now: datetime, overdue_hours: int) -> dict:
    sent_at = _as_utc(row.sent_at)
    hours_waiting = round((now - sent_at).total_seconds() / 3600, 1) if sent_at else None
    return {
        **_document_brief(row.document),
        "handoff_id": row.id,
        "from_office": row.sending_office.name if row.sending_office else None,
        "to_office": row.receiving_office.name if row.receiving_office else None,
        "sent_by": _employee_name(row.sending_employee),
        "sent_at": _utc_iso(row.sent_at),
        "hours_waiting": hours_waiting,
        "overdue": hours_waiting is not None and hours_waiting >= overdue_hours,
    }


@router.get("/qr/monitor")
def monitor_qr(limit: int = 10, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Operational summary for the QR Tracking screen: today's movement, documents in transit, recent activity.
    `limit` is how many recent activities to show: 10, 20 or 30."""
    require_permission(current_user, "view_qr_tracking")
    day_start = _lgu_day_start_utc()
    now = datetime.now(timezone.utc)
    overdue_hours = transit_overdue_hours(db)

    def scans_today(actions):
        logs = (
            db.query(models.AuditLog)
            .filter(models.AuditLog.action.in_(actions), models.AuditLog.created_at >= day_start)
            .order_by(models.AuditLog.created_at.asc())
            .all()
        )
        return len(_without_repeat_scans(logs))

    pending = (
        db.query(models.DocumentHandoff)
        .join(models.Document, models.Document.id == models.DocumentHandoff.document_id)
        .filter(models.DocumentHandoff.status == "Pending Receipt", models.Document.archived.is_(False))
        .order_by(models.DocumentHandoff.sent_at.asc(), models.DocumentHandoff.id.asc())
        .all()
    )
    in_transit = [_pending_handoff_item(row, now, overdue_hours) for row in pending]

    feed_size = limit if limit in QR_ACTIVITY_SIZES else QR_ACTIVITY_SIZES[0]
    events = _handoff_events(db.query(models.DocumentHandoff).order_by(models.DocumentHandoff.sent_at.desc()).limit(feed_size))
    events += [_receipt_event(row) for row in db.query(models.DocumentReceipt).order_by(models.DocumentReceipt.confirmed_at.desc()).limit(feed_size)]
    events += [_action_event(row) for row in db.query(models.DocumentAction).order_by(models.DocumentAction.performed_at.desc()).limit(feed_size)]
    scan_logs = (
        db.query(models.AuditLog)
        .filter(models.AuditLog.action.in_(QR_SCAN_ACTIONS))
        .order_by(models.AuditLog.created_at.desc())
        .limit(feed_size * 4)
        .all()
    )
    events += _scan_events(db, _without_repeat_scans(scan_logs[::-1])[::-1][:feed_size])
    # every "at" is UTC ISO text, so it sorts chronologically
    events.sort(key=lambda event: event["at"] or "", reverse=True)

    # Each "today" count card lists its own latest items when it is clicked.
    def today(model, column):
        return db.query(model).filter(column >= day_start).order_by(column.desc()).limit(QR_CARD_LIST_SIZE)

    scans_since_today = (
        db.query(models.AuditLog)
        .filter(models.AuditLog.action.in_(QR_SCAN_ACTIONS), models.AuditLog.created_at >= day_start)
        .order_by(models.AuditLog.created_at.desc())
        .limit(QR_CARD_LIST_SIZE * 4)
        .all()
    )
    card_lists = {
        "sent_today": [_handoff_event(row) for row in today(models.DocumentHandoff, models.DocumentHandoff.sent_at)],
        "received_today": [_receipt_event(row) for row in today(models.DocumentReceipt, models.DocumentReceipt.confirmed_at)],
        "actions_today": [_action_event(row) for row in today(models.DocumentAction, models.DocumentAction.performed_at)],
        "scans_today": _scan_events(db, _without_repeat_scans(scans_since_today[::-1])[::-1][:QR_CARD_LIST_SIZE]),
    }

    return {
        "generated_at": now.isoformat(),
        "overdue_hours": overdue_hours,
        "summary": {
            "active_documents": db.query(models.Document).filter(models.Document.archived.is_(False)).count(),
            "in_transit": len(in_transit),
            "overdue": sum(1 for item in in_transit if item["overdue"]),
            "sent_today": db.query(models.DocumentHandoff).filter(models.DocumentHandoff.sent_at >= day_start).count(),
            "received_today": db.query(models.DocumentReceipt).filter(models.DocumentReceipt.confirmed_at >= day_start).count(),
            "actions_today": db.query(models.DocumentAction).filter(models.DocumentAction.performed_at >= day_start).count(),
            "scans_today": scans_today(QR_SCAN_RECOGNIZED),
            "unrecognized_today": scans_today(QR_SCAN_UNRECOGNIZED),
        },
        "in_transit": in_transit,
        "recent_activity": events[:feed_size],
        "card_lists": card_lists,
    }


def _scan_events(db: Session, scan_logs) -> list[dict]:
    """Scan audit entries as activity events, with the scanned document when it was recognized."""
    scanned_ids = {int(log.target_id) for log in scan_logs if log.action in QR_SCAN_RECOGNIZED and str(log.target_id or "").isdigit()}
    scanned_docs = {doc.id: doc for doc in db.query(models.Document).filter(models.Document.id.in_(scanned_ids))} if scanned_ids else {}
    events = []
    for log in scan_logs:
        recognized = log.action in QR_SCAN_RECOGNIZED
        doc = scanned_docs.get(int(log.target_id)) if recognized and str(log.target_id or "").isdigit() else None
        events.append({
            "type": "scan" if recognized else "unrecognized",
            "at": _utc_iso(log.created_at),
            "office": None,
            "to_office": None,
            "actor": log.actor,
            "detail": None if recognized else f"Unrecognized code: {log.target_id}",
            **_document_brief(doc),
        })
    return events


@public_qr_router.get("/qr/{qr_value:path}")
def public_lookup_qr_by_value(qr_value: str, request: Request, db: Session = Depends(get_db)):
    accepted_types = request.headers.get("accept", "").split(",")
    for accepted_type in accepted_types:
        media_type, *parameters = accepted_type.split(";")
        if media_type.strip().lower() not in {"text/html", "application/xhtml+xml"}:
            continue
        quality = 1.0
        for parameter in parameters:
            name, separator, value = parameter.partition("=")
            if name.strip().lower() == "q" and separator:
                try:
                    quality = float(value.strip())
                except ValueError:
                    quality = 0.0
                break
        if quality > 0:
            frontend_url = os.getenv("FRONTEND_PUBLIC_URL", "").strip().rstrip("/")
            if not frontend_url:
                raise HTTPException(status_code=503, detail="Frontend public URL is not configured")
            frontend_qr_url = f"{frontend_url}/qr/{quote(qr_value, safe='')}"
            return RedirectResponse(frontend_qr_url, status_code=status.HTTP_307_TEMPORARY_REDIRECT)

    client_key = request.client.host if request.client else "unknown"
    if not _allow_public_qr_lookup(client_key):
        raise HTTPException(status_code=429, detail="Too many QR lookups. Please wait a minute and try again.")

    # Unauthenticated callers must present the unguessable QR token; sequential tracking
    # numbers would let anyone enumerate private and archived documents.
    token_value = _extract_qr_token_from_value(qr_value)
    doc = db.query(models.Document).filter(models.Document.qr_token == token_value).first() if token_value else None
    if not doc:
        record_audit_log(
            db,
            actor="Public QR Scanner",
            action="QR_SCAN_UNRECOGNIZED",
            target_type="qr_lookup",
            target_id=str(qr_value),
            details="QR identifier was not matched to a document",
        )
        raise HTTPException(status_code=404, detail="QR code not recognized")

    record_audit_log(
        db,
        actor="Public QR Scanner",
        action="QR_SCAN_SUCCESS",
        target_type="document",
        target_id=str(doc.id),
        details=f"QR lookup resolved to {doc.tracking_number}",
    )

    return {
        "document_id": doc.id,
        "tracking_number": doc.tracking_number,
        "title": doc.title,
        "document_type": doc.document_type,
        "current_office": doc.current_office,
        "stage": stage_summary(db, doc),
        "qr_token": doc.qr_token,
        "qr_payload": doc.qr_code_value or _compute_qr_payload(doc),
    }


def _resolve_office_qr_access(db: Session, current_user: models.User, qr_value: str):
    # A Super Administrator may open any scanned document, whatever office it is at or they belong to.
    super_admin = normalize_user_role(getattr(current_user, "role", None)) == "Super Administrator"
    if not super_admin and getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required for QR access")

    require_permission(current_user, "scan_qr")
    require_permission(current_user, "view_office_document_details")

    doc = _find_document_by_qr_or_tracking(db, qr_value)
    if not doc:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="OFFICE_QR_ACCESS_FAILED",
            target_type="qr_lookup",
            target_id=str(qr_value),
            details="QR identifier was not matched to a document",
        )
        raise HTTPException(status_code=404, detail="QR code not recognized")

    if super_admin:
        latest_handoff = db.query(models.DocumentHandoff).filter(
            models.DocumentHandoff.document_id == doc.id,
        ).order_by(models.DocumentHandoff.id.desc()).first()
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="OFFICE_QR_ACCESS",
            target_type="document",
            target_id=str(doc.id),
            details=f"Super Administrator QR access granted for {doc.tracking_number}",
        )
        return {
            "document_id": doc.id,
            "tracking_number": doc.tracking_number,
            "title": doc.title,
            "document_type": doc.document_type,
            "document_number": doc.document_number,
            "series_year": doc.series_year,
            "status": doc.status,
            "description": doc.description,
            "office_name": doc.current_office,
            "office_id": doc.current_office_id,
            "handoff_status": latest_handoff.status if latest_handoff else None,
            "assigned_to": doc.assigned_to,
            "author": doc.author,
            "qr_token": doc.qr_token,
            "qr_payload": doc.qr_code_value or _compute_qr_payload(doc),
        }

    office_handoff = db.query(models.DocumentHandoff).filter(
        models.DocumentHandoff.document_id == doc.id,
        models.DocumentHandoff.receiving_office_id == current_user.office_id,
        models.DocumentHandoff.status.in_(("Pending Receipt", "Received")),
    ).order_by(models.DocumentHandoff.id.desc()).first()
    # The office holding it (the one that registered it, say) scans it to pass it on.
    if office_handoff is None and not _office_holds_document(db, doc, current_user.office_id):
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="OFFICE_QR_ACCESS_DENIED",
            target_type="document",
            target_id=str(doc.id),
            details=f"No pending handoff exists for document {doc.id} at office {current_user.office_id}",
        )
        raise HTTPException(status_code=403, detail="This document is not pending receipt at your office")

    office_name = db.query(models.Office.name).filter(models.Office.id == current_user.office_id).scalar()
    if not office_name:
        raise HTTPException(status_code=403, detail="This document is not pending receipt at your office")

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="OFFICE_QR_ACCESS",
        target_type="document",
        target_id=str(doc.id),
        details=f"Office-scoped QR access granted for {doc.tracking_number}",
    )

    return {
        "document_id": doc.id,
        "tracking_number": doc.tracking_number,
        "title": doc.title,
        "document_type": doc.document_type,
        "document_number": doc.document_number,
        "series_year": doc.series_year,
        "status": doc.status,
        "description": doc.description,
        "office_name": office_name,
        "office_id": current_user.office_id,
        "handoff_status": office_handoff.status if office_handoff else None,
        "assigned_to": doc.assigned_to,
        "author": doc.author,
        "qr_token": doc.qr_token,
        "qr_payload": doc.qr_code_value or _compute_qr_payload(doc),
    }


def _serialize_document_receipt(row: models.DocumentReceipt):
    from ..database import SessionLocal
    db_session = SessionLocal()
    try:
        user = db_session.query(models.User).filter(models.User.id == row.confirmed_by_user_id).first()
        office = db_session.query(models.Office).filter(models.Office.id == row.office_id).first()
    finally:
        db_session.close()
    return {
        "id": row.id,
        "document_id": row.document_id,
        "office_id": row.office_id,
        "handoff_id": row.handoff_id,
        "office_name": office.name if office else None,
        "status": row.status,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "confirmed_by": {
            "id": user.id,
            "full_name": user.full_name or user.username,
            "username": user.username,
        } if user else None,
        "confirmed_by_user_id": row.confirmed_by_user_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def _serialize_document_action(row: models.DocumentAction):
    return {
        "id": row.id,
        "document_id": row.document_id,
        "office_id": row.office_id,
        "employee_id": row.employee_id,
        "handoff_id": row.handoff_id,
        "action_type": row.action_type,
        "notes": row.notes,
        "office_name": row.office.name if row.office else None,
        "employee_name": (
            row.employee.full_name or row.employee.username
            if row.employee
            else None
        ),
        "performed_at": row.performed_at.isoformat() if row.performed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _serialize_handoff(row: models.DocumentHandoff):
    sending_office = row.sending_office
    receiving_office = row.receiving_office
    sending_employee = row.sending_employee
    return {
        "id": row.id,
        "document_id": row.document_id,
        "sending_office_id": row.sending_office_id,
        "receiving_office_id": row.receiving_office_id,
        "sending_employee_id": row.sending_employee_id,
        "sending_office_name": sending_office.name if sending_office else None,
        "receiving_office_name": receiving_office.name if receiving_office else None,
        "sending_employee_name": sending_employee.full_name or sending_employee.username if sending_employee else None,
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        "status": row.status,
        "closed_at": row.closed_at.isoformat() if row.closed_at else None,
        "closed_by_name": _employee_name(row.closed_by),
        "close_reason": row.close_reason,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


@router.post("/{document_id:int}/handoffs")
def create_document_handoff(
    document_id: int,
    payload: schemas.DocumentHandoffCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required")
    if normalize_user_role(getattr(current_user, "role", None)) not in {"Employee", "Super Administrator"}:
        raise HTTPException(status_code=403, detail="Employee or Super Administrator access required")
    require_permission(current_user, "pass_office_documents")

    doc = db.query(models.Document).filter(models.Document.id == document_id).with_for_update().first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.archived:
        raise HTTPException(status_code=400, detail="Archived documents cannot be handed off")
    if db.query(models.Attachment.id).filter(models.Attachment.document_id == document_id).first() is None:
        raise HTTPException(status_code=400, detail="Attach the document's file before passing it on.")

    # Only the office currently holding the document may pass it on. Documents without a
    # recorded current office fall back to their office association.
    if doc.current_office_id is not None:
        holds_document = doc.current_office_id == current_user.office_id
    else:
        holds_document = db.query(models.DocumentOffice.id).filter(
            models.DocumentOffice.document_id == document_id,
            models.DocumentOffice.office_id == current_user.office_id,
        ).with_for_update().first() is not None
    if not holds_document:
        raise HTTPException(status_code=403, detail="This document is not currently held by your office")

    receiving_office = db.query(models.Office).filter(models.Office.id == payload.receiving_office_id).first()
    if receiving_office is None:
        raise HTTPException(status_code=404, detail="Receiving office not found")
    if not receiving_office.is_active:
        raise HTTPException(status_code=400, detail="Receiving office is inactive")
    if receiving_office.id == current_user.office_id:
        raise HTTPException(status_code=400, detail="Document cannot be handed off to the same office")

    pending = (
        db.query(models.DocumentHandoff)
        .filter(models.DocumentHandoff.document_id == document_id, models.DocumentHandoff.status == "Pending Receipt")
        .with_for_update()
        .first()
    )
    if pending is not None:
        raise HTTPException(status_code=409, detail="A pending receipt handoff already exists for this document")

    handoff = models.DocumentHandoff(
        document_id=document_id,
        sending_office_id=current_user.office_id,
        receiving_office_id=payload.receiving_office_id,
        sending_employee_id=current_user.id,
        sent_at=datetime.now(timezone.utc),
        status="Pending Receipt",
    )
    try:
        db.add(handoff)
        db.flush()
        db.refresh(handoff)
    except exc.IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=409, detail="A pending receipt handoff already exists for this document") from error

    result = _serialize_handoff(handoff)
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="DOCUMENT_HANDOFF_CREATED",
        target_type="document_handoff",
        target_id=str(handoff.id),
        details=f"Document {document_id} handed off from office {current_user.office_id} to office {payload.receiving_office_id}",
    )
    return result


def _close_pending_handoff(db: Session, handoff_id: int, current_user: models.User, status: str, reason: str | None) -> dict:
    """End a pending handoff without receipt. The sending office cancels it; the receiving office returns it.
    Custody only moves on receipt, so either way the sending office still holds the document."""
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required")
    reason = (reason or "").strip() or None
    if status == "Returned" and reason is None:
        raise HTTPException(status_code=400, detail="Say why the document is being returned.")

    handoff = db.query(models.DocumentHandoff).filter(models.DocumentHandoff.id == handoff_id).with_for_update().first()
    if handoff is None:
        raise HTTPException(status_code=404, detail="Handoff not found")
    acting_office_id = handoff.sending_office_id if status == "Cancelled" else handoff.receiving_office_id
    if acting_office_id != current_user.office_id:
        if status == "Cancelled":
            raise HTTPException(status_code=403, detail="Only the office that sent this document can cancel the handoff")
        raise HTTPException(status_code=403, detail="Only the office this document was sent to can return it")
    if handoff.status != "Pending Receipt":
        raise HTTPException(status_code=409, detail=f"This handoff is already {handoff.status.lower()}")

    now = datetime.now(timezone.utc)
    handoff.status = status
    handoff.closed_at = now
    handoff.closed_by_user_id = current_user.id
    handoff.close_reason = reason
    handoff.updated_at = now
    db.flush()
    db.refresh(handoff)

    result = _serialize_handoff(handoff)
    verb = "cancelled by office" if status == "Cancelled" else "returned by office"
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="DOCUMENT_HANDOFF_CANCELLED" if status == "Cancelled" else "DOCUMENT_HANDOFF_RETURNED",
        target_type="document_handoff",
        target_id=str(handoff.id),
        details=f"Handoff of document {handoff.document_id} {verb} {current_user.office_id}" + (f": {reason}" if reason else ""),
    )
    return result


@router.post("/handoffs/{handoff_id:int}/cancel")
def cancel_document_handoff(
    handoff_id: int,
    payload: schemas.DocumentHandoffClose,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """The sending office takes back a handoff that has not been received, e.g. one sent to the wrong office."""
    require_permission(current_user, "pass_office_documents")
    return _close_pending_handoff(db, handoff_id, current_user, "Cancelled", payload.reason)


@router.post("/handoffs/{handoff_id:int}/return")
def return_document_handoff(
    handoff_id: int,
    payload: schemas.DocumentHandoffClose,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """The receiving office declines a handoff instead of receiving it, with a reason."""
    require_permission(current_user, "confirm_document_receipt")
    return _close_pending_handoff(db, handoff_id, current_user, "Returned", payload.reason)


@router.get("/office/handoffs")
def list_office_handoffs(
    direction: str = Query(default="incoming"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    office_id: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_documents")
    monitoring_office_id = _resolve_office_monitoring_id(db, current_user, office_id)

    normalized_direction = (direction or "incoming").strip().lower()
    if normalized_direction not in {"incoming", "sent"}:
        raise HTTPException(status_code=400, detail="direction must be 'incoming' or 'sent'")

    query = db.query(models.DocumentHandoff).join(models.Document, models.Document.id == models.DocumentHandoff.document_id)
    if normalized_direction == "incoming":
        query = query.filter(models.DocumentHandoff.receiving_office_id == monitoring_office_id)
    else:
        query = query.filter(models.DocumentHandoff.sending_office_id == monitoring_office_id)
    query = query.order_by(models.DocumentHandoff.sent_at.desc(), models.DocumentHandoff.id.desc())

    total = query.count()
    rows = query.offset((page - 1) * page_size).limit(page_size).all()
    items = []
    for row in rows:
        payload = _serialize_handoff(row)
        payload["document_title"] = row.document.title if row.document else None
        payload["tracking_number"] = row.document.tracking_number if row.document else None
        payload["other_office_id"] = row.receiving_office_id if row.sending_office_id == monitoring_office_id else row.sending_office_id
        payload["other_office_name"] = row.receiving_office.name if row.sending_office_id == monitoring_office_id and row.receiving_office else row.sending_office.name if row.sending_office else None
        items.append(payload)

    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
    }


@router.get("/{document_id:int}/handoffs")
def list_document_handoffs(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_history")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required")

    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    handoff_access = db.query(models.DocumentHandoff.id).filter(
        models.DocumentHandoff.document_id == document_id,
    ).filter(
        (models.DocumentHandoff.sending_office_id == current_user.office_id)
        | (models.DocumentHandoff.receiving_office_id == current_user.office_id)
    ).first()
    if handoff_access is None:
        office_link = db.query(models.DocumentOffice.id).filter(
            models.DocumentOffice.document_id == document_id,
            models.DocumentOffice.office_id == current_user.office_id,
        ).first()
        if office_link is None:
            raise HTTPException(status_code=403, detail="You are not authorized to view handoff history for this document")

    rows = (
        db.query(models.DocumentHandoff)
        .filter(models.DocumentHandoff.document_id == document_id)
        .filter(
            (models.DocumentHandoff.sending_office_id == current_user.office_id)
            | (models.DocumentHandoff.receiving_office_id == current_user.office_id)
        )
        .order_by(models.DocumentHandoff.sent_at.asc(), models.DocumentHandoff.id.asc())
        .all()
    )
    items = []
    for row in rows:
        linked_receipt = (
            db.query(models.DocumentReceipt)
            .filter(models.DocumentReceipt.handoff_id == row.id)
            .first()
        )
        item = _serialize_handoff(row)
        item["linked_receipt"] = None
        if linked_receipt:
            item["linked_receipt"] = {
                "id": linked_receipt.id,
                "receiving_employee_id": linked_receipt.confirmed_by_user_id,
                "receiving_employee_name": linked_receipt.confirmed_by.full_name or linked_receipt.confirmed_by.username if linked_receipt.confirmed_by else None,
                "received_at": linked_receipt.confirmed_at.isoformat() if linked_receipt.confirmed_at else None,
                "office_id": linked_receipt.office_id,
            }
        items.append(item)

    return {
        "document_id": document_id,
        "tracking_number": doc.tracking_number,
        "document_title": doc.title,
        "items": items,
        "total": len(items),
    }


@router.post("/qr/{qr_value:path}/receipt")
def confirm_document_receipt(qr_value: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "scan_qr")
    require_permission(current_user, "confirm_document_receipt")
    require_permission(current_user, "view_office_document_details")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required for receipt confirmation")

    # Receiving takes the document's QR token, which only the printed QR code carries, so an
    # office can receive a document only once the paper is in hand. Tracking numbers are refused.
    token_value = _extract_qr_token_from_value(qr_value)
    doc = db.query(models.Document).filter(models.Document.qr_token == token_value).first() if token_value else None
    if not doc:
        if _find_document_by_qr_or_tracking(db, qr_value):
            raise HTTPException(status_code=400, detail="Scan the document's QR code to receive it")
        raise HTTPException(status_code=404, detail="QR code not recognized")

    handoff = (
        db.query(models.DocumentHandoff)
        .filter(
            models.DocumentHandoff.document_id == doc.id,
            models.DocumentHandoff.receiving_office_id == current_user.office_id,
            models.DocumentHandoff.status == "Pending Receipt",
        )
        .with_for_update()
        .first()
    )
    if handoff is None:
        # A repeated scan by the office that already received (and still holds) the document
        # is answered idempotently instead of being treated as an access violation.
        if doc.current_office_id == current_user.office_id:
            previous_receipt = (
                db.query(models.DocumentReceipt)
                .join(models.DocumentHandoff, models.DocumentHandoff.id == models.DocumentReceipt.handoff_id)
                .filter(
                    models.DocumentReceipt.document_id == doc.id,
                    models.DocumentReceipt.office_id == current_user.office_id,
                    models.DocumentHandoff.status == "Received",
                )
                .order_by(models.DocumentReceipt.confirmed_at.desc(), models.DocumentReceipt.id.desc())
                .first()
            )
            if previous_receipt is not None:
                return {"status": "already_confirmed", "receipt": _serialize_document_receipt(previous_receipt), "message": "Receipt already confirmed for this handoff."}
        raise HTTPException(status_code=403, detail="This document is not pending receipt at your office")

    existing = (
        db.query(models.DocumentReceipt)
        .filter(models.DocumentReceipt.handoff_id == handoff.id)
        .first()
    )
    if existing is not None:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="DOCUMENT_RECEIPT_ALREADY_CONFIRMED",
            target_type="document_receipt",
            target_id=str(existing.id),
            details=f"Duplicate confirmation blocked for handoff {handoff.id}",
        )
        return {"status": "already_confirmed", "receipt": _serialize_document_receipt(existing), "message": "Receipt already confirmed for this handoff."}

    receipt = models.DocumentReceipt(
        document_id=doc.id,
        office_id=current_user.office_id,
        handoff_id=handoff.id,
        confirmed_by_user_id=current_user.id,
        status="Received",
        confirmed_at=datetime.now(timezone.utc),
    )
    try:
        db.add(receipt)
        db.flush()
        handoff.status = "Received"
        handoff.updated_at = datetime.now(timezone.utc)
        # Receipt transfers custody: the receiving office now holds the document and may pass
        # it on. The sending office keeps its association so its history stays visible.
        receiving_office = db.query(models.Office).filter(models.Office.id == current_user.office_id).first()
        doc.current_office_id = current_user.office_id
        doc.current_office = receiving_office.name if receiving_office else doc.current_office
        _ensure_document_office_association(db, doc.id, current_user.office_id)
        db.flush()
    except exc.IntegrityError as error:
        db.rollback()
        existing = db.query(models.DocumentReceipt).filter(models.DocumentReceipt.handoff_id == handoff.id).first()
        if existing is not None:
            return {"status": "already_confirmed", "receipt": _serialize_document_receipt(existing), "message": "Receipt already confirmed for this handoff."}
        raise HTTPException(status_code=409, detail="Receipt confirmation could not be completed due to a duplicate handoff confirmation.") from error

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="DOCUMENT_RECEIPT_CONFIRMED",
        target_type="document",
        target_id=str(doc.id),
        details=f"Document {doc.id} receipt confirmed by office {current_user.office_id} user {current_user.id} via handoff {handoff.id}",
    )

    return {
        "status": "confirmed",
        "receipt": _serialize_document_receipt(receipt),
        "message": "Receipt confirmed.",
    }


@router.post("/qr/{qr_value:path}/actions", response_model=schemas.DocumentActionResponse)
def create_document_action(
    qr_value: str,
    payload: schemas.DocumentActionCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "scan_qr")
    require_permission(current_user, "view_office_document_details")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required for document actions")

    doc = _find_document_by_qr_or_tracking(db, qr_value)
    if not doc:
        raise HTTPException(status_code=404, detail="QR code not recognized")

    handoff = (
        db.query(models.DocumentHandoff)
        .filter(
            models.DocumentHandoff.document_id == doc.id,
            models.DocumentHandoff.receiving_office_id == current_user.office_id,
            models.DocumentHandoff.status == "Received",
        )
        .order_by(models.DocumentHandoff.updated_at.desc(), models.DocumentHandoff.id.desc())
        .with_for_update()
        .first()
    )
    if handoff is None:
        raise HTTPException(status_code=403, detail="This document has not been received by your office")

    receipt = (
        db.query(models.DocumentReceipt)
        .filter(
            models.DocumentReceipt.document_id == doc.id,
            models.DocumentReceipt.office_id == current_user.office_id,
            models.DocumentReceipt.handoff_id == handoff.id,
            models.DocumentReceipt.status == "Received",
        )
        .first()
    )
    if receipt is None:
        raise HTTPException(status_code=403, detail="A completed receipt is required before recording an action")
    if not _office_holds_document(db, doc, current_user.office_id):
        raise HTTPException(status_code=403, detail="This document is no longer held by your office")

    action = models.DocumentAction(
        document_id=doc.id,
        office_id=current_user.office_id,
        employee_id=current_user.id,
        handoff_id=handoff.id,
        action_type=payload.action_type,
        notes=payload.notes,
        performed_at=datetime.now(timezone.utc),
    )
    db.add(action)
    db.flush()
    db.refresh(action)

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="DOCUMENT_ACTION_RECORDED",
        target_type="document_action",
        target_id=str(action.id),
        details=f"Document {doc.id} action {action.action_type} recorded by office {current_user.office_id}",
    )
    result = _serialize_document_action(action)
    result["message"] = "Document action recorded."
    return result


@router.get("/{document_id:int}/actions")
def list_document_actions(
    document_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "view_office_history")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required for action history")

    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    access = db.query(models.DocumentHandoff.id).filter(
        models.DocumentHandoff.document_id == document_id,
        (
            (models.DocumentHandoff.sending_office_id == current_user.office_id)
            | (models.DocumentHandoff.receiving_office_id == current_user.office_id)
        ),
    ).first()
    if access is None:
        office_link = db.query(models.DocumentOffice.id).filter(
            models.DocumentOffice.document_id == document_id,
            models.DocumentOffice.office_id == current_user.office_id,
        ).first()
        if office_link is None:
            raise HTTPException(status_code=403, detail="You are not authorized to view action history for this document")

    rows = (
        db.query(models.DocumentAction)
        .filter(
            models.DocumentAction.document_id == document_id,
            models.DocumentAction.office_id == current_user.office_id,
        )
        .order_by(models.DocumentAction.performed_at.asc(), models.DocumentAction.id.asc())
        .all()
    )
    return {
        "document_id": document_id,
        "tracking_number": doc.tracking_number,
        "document_title": doc.title,
        "items": [_serialize_document_action(row) for row in rows],
        "total": len(rows),
    }


@router.get("/{document_id:int}/receipts")
def list_document_receipts(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_office_history")
    if getattr(current_user, "office_id", None) is None:
        raise HTTPException(status_code=403, detail="Office assignment required for receipt history")

    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    office_link = db.query(models.DocumentOffice.id).filter(
        models.DocumentOffice.document_id == document_id,
        models.DocumentOffice.office_id == current_user.office_id,
    ).first()
    if office_link is None:
        raise HTTPException(status_code=403, detail="You are not authorized to view receipt history for this document office")

    rows = (
        db.query(models.DocumentReceipt)
        .filter(
            models.DocumentReceipt.document_id == document_id,
            models.DocumentReceipt.office_id == current_user.office_id,
        )
        .order_by(models.DocumentReceipt.confirmed_at.asc())
        .all()
    )
    return {
        "document_id": document_id,
        "document_tracking_number": getattr(doc, "tracking_number", None),
        "document_title": getattr(doc, "title", None),
        "office_id": current_user.office_id,
        "receipts": [_serialize_document_receipt(row) for row in rows],
    }


# Registered before the /qr/{qr_value:path} routes, which would otherwise capture "labels".
@router.get("/qr/labels")
def generate_qr_labels(ids: str | None = Query(default=None), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "print_qr_codes")
    query = db.query(models.Document).filter(models.Document.archived.is_(False))
    if ids:
        id_list = [int(item.strip()) for item in str(ids).split(",") if item.strip().isdigit()]
        if id_list:
            query = query.filter(models.Document.id.in_(id_list))
    documents = query.order_by(models.Document.id.asc()).all()
    if not documents:
        raise HTTPException(status_code=404, detail="No documents found for QR label generation")
    pdf_buffer = _render_qr_label_pdf(documents)
    return StreamingResponse(
        pdf_buffer,
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=qr_labels.pdf"},
    )


@router.post("/qr/labels/download-token")
def create_qr_labels_download_token(payload: dict = Body(...), db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """A short-lived link to the QR labels of the selected documents."""
    require_permission(current_user, "print_qr_codes")
    raw_ids = payload.get("ids") if isinstance(payload, dict) else None
    ids = sorted({int(value) for value in (raw_ids or []) if str(value).strip().isdigit()})
    if not ids:
        raise HTTPException(status_code=400, detail="Select at least one document.")
    if not db.query(models.Document.id).filter(models.Document.id.in_(ids), models.Document.archived.is_(False)).first():
        raise HTTPException(status_code=404, detail="No documents found for QR label generation")
    token = create_download_token({"sub": current_user.username, "qr_label_ids": ids})
    return {"download_url": f"{_public_base_url()}/documents/qr/labels/file?download_token={quote(token, safe='')}"}


@router.get("/qr/labels/file")
def download_qr_labels_by_link(download_token: str = Query(...), db: Session = Depends(get_db)):
    payload = decode_download_token(download_token)
    ids = payload.get("qr_label_ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=403, detail="Link does not match QR labels")
    user = db.query(models.User).filter(models.User.username == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Link user not found")
    ensure_active_user(user)
    require_permission(user, "print_qr_codes")
    documents = (
        db.query(models.Document)
        .filter(models.Document.id.in_(ids), models.Document.archived.is_(False))
        .order_by(models.Document.id.asc())
        .all()
    )
    if not documents:
        raise HTTPException(status_code=404, detail="No documents found for QR label generation")
    return StreamingResponse(
        _render_qr_label_pdf(documents),
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=qr_labels.pdf"},
    )


def _scan_document(db: Session, current_user: models.User, qr_value: str, record: bool = True) -> models.Document:
    """Resolve a scanned QR code or typed tracking number.

    Only a QR code counts as a scan: its link (a phone camera or a USB scanner gives that) or its
    token. A typed tracking number is a lookup and is not recorded, nor is a document opened from
    a list (`record` off). An unmatched value counts as an unrecognized scan only when it is a link."""
    doc = _find_document_by_qr_or_tracking(db, qr_value)
    scanned = doc is not None and bool(doc.qr_token) and doc.qr_token == _extract_qr_token_from_value(qr_value)
    if not doc:
        if record and "/qr/" in str(qr_value).lower():
            record_audit_log(
                db,
                actor=getattr(current_user, "username", "System"),
                action="QR_SCAN_UNRECOGNIZED",
                target_type="qr_lookup",
                target_id=str(qr_value),
                details="QR identifier was not matched to a document",
            )
        raise HTTPException(status_code=404, detail="QR code not recognized")
    if record and scanned:
        record_audit_log(
            db,
            actor=getattr(current_user, "username", "System"),
            action="QR_SCAN_SUCCESS",
            target_type="document",
            target_id=str(doc.id),
            details=f"QR lookup resolved to {doc.tracking_number}",
        )
    return doc


def _office_holds_document(db: Session, doc: models.Document, office_id: int | None) -> bool:
    """Whether an office has the document now: by the custody rule handoffs use, and
    neither archived nor on its way to another office."""
    if office_id is None or doc.archived:
        return False
    if doc.current_office_id is not None:
        holds = doc.current_office_id == office_id
    else:
        holds = db.query(models.DocumentOffice.id).filter(
            models.DocumentOffice.document_id == doc.id,
            models.DocumentOffice.office_id == office_id,
        ).first() is not None
    in_transit = db.query(models.DocumentHandoff.id).filter(
        models.DocumentHandoff.document_id == doc.id,
        models.DocumentHandoff.status == "Pending Receipt",
    ).first() is not None
    return holds and not in_transit


def _document_trail(db: Session, doc: models.Document, actions_of_office: int | None = None) -> tuple[list[dict], dict]:
    """Every tracking event of a document, newest first, and where it is now.
    With `actions_of_office`, only that office's actions are included."""
    handoffs = db.query(models.DocumentHandoff).filter(models.DocumentHandoff.document_id == doc.id).all()
    actions = db.query(models.DocumentAction).filter(models.DocumentAction.document_id == doc.id)
    if actions_of_office is not None:
        actions = actions.filter(models.DocumentAction.office_id == actions_of_office)
    events = _handoff_events(handoffs)
    events += [_receipt_event(row) for row in db.query(models.DocumentReceipt).filter(models.DocumentReceipt.document_id == doc.id)]
    events += [_action_event(row) for row in actions]
    first_handoff = min(handoffs, key=lambda row: row.id, default=None)
    registered_at = doc.originating_office or (
        first_handoff.sending_office.name if first_handoff and first_handoff.sending_office else doc.current_office
    )
    events.append({
        "type": "registered",
        "at": _utc_iso(doc.created_at),
        "office": registered_at,
        "to_office": None,
        "actor": doc.created_by,
        "detail": None,
        **_document_brief(doc),
    })
    events.sort(key=lambda event: event["at"] or "", reverse=True)

    pending = next((row for row in handoffs if row.status == "Pending Receipt"), None)
    if doc.archived:
        location = {"state": "archived", "office": doc.current_office, "to_office": None, "since": _utc_iso(doc.archived_at), "actor": doc.archived_by}
    elif pending is not None:
        location = {
            "state": "in_transit",
            "office": pending.sending_office.name if pending.sending_office else None,
            "to_office": pending.receiving_office.name if pending.receiving_office else None,
            "since": _utc_iso(pending.sent_at),
            "actor": _employee_name(pending.sending_employee),
        }
    elif doc.current_office:
        last_move = next((event for event in events if event["type"] in ("received", "registered")), None)
        location = {
            "state": "held",
            "office": doc.current_office,
            "to_office": None,
            "since": last_move["at"] if last_move else None,
            "actor": last_move["actor"] if last_move else None,
        }
    else:
        location = {"state": "unrouted", "office": None, "to_office": None, "since": _utc_iso(doc.created_at), "actor": None}
    return events, location


@router.get("/qr/{qr_value:path}/trail")
def qr_tracking_trail(qr_value: str, scan: bool = True, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Where a scanned document is now and every office it has passed through, newest first.
    `scan=false` opens a document picked from a list, which is not counted as a scan."""
    require_permission(current_user, "view_qr_tracking")
    doc = _scan_document(db, current_user, qr_value, record=scan)
    events, location = _document_trail(db, doc)
    return {
        "document": {
            "id": doc.id,
            "tracking_number": doc.tracking_number,
            "title": doc.title,
            "document_type": doc.document_type,
            "document_number": doc.document_number,
            "series_year": doc.series_year,
            "status": doc.status,
        },
        "location": location,
        "events": events,
    }


@router.get("/{document_id:int}/overview")
def document_overview(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Everything the document details screen shows: the document, where it is, its trail,
    and what the current user's office can do with it now.

    Users who may view any document get the full record and trail. Office staff get the
    office view of documents associated with their office, with only their office's actions.
    """
    full_access = user_has_permission(current_user, "view_document_details")
    office_id = getattr(current_user, "office_id", None)
    if not full_access and not user_has_permission(current_user, "view_office_document_details"):
        raise HTTPException(status_code=403, detail="Permission denied")
    query = db.query(models.Document).filter(models.Document.id == document_id)
    if not full_access:
        if office_id is None:
            raise HTTPException(status_code=403, detail="Office assignment required")
        query = query.filter(_associated_with_office(db, office_id))
    doc = query.first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    holds = _office_holds_document(db, doc, office_id)
    if full_access:
        document = _serialize_document(doc)
        if doc.archived:
            until = retain_until(doc, retention_months(db))
            document["retain_until"] = until.isoformat() if until else None
    elif not holds:
        # Not received yet, or passed on: the office may track it but not open it.
        document = _office_tracking_document(doc)
    else:
        document = _serialize_office_document(doc)
        document["attachments"] = [
            {"id": row.id, "original_filename": row.original_filename, "mime_type": row.mime_type, "size": row.size}
            for row in db.query(models.Attachment).filter(models.Attachment.document_id == doc.id)
        ]
    events, location = _document_trail(db, doc, actions_of_office=None if full_access else office_id)

    sent_here = office_id is not None and not doc.archived and db.query(models.DocumentHandoff.id).filter(
        models.DocumentHandoff.document_id == doc.id,
        models.DocumentHandoff.receiving_office_id == office_id,
        models.DocumentHandoff.status == "Pending Receipt",
    ).first() is not None
    received_here = holds and db.query(models.DocumentReceipt.id).filter(
        models.DocumentReceipt.document_id == doc.id,
        models.DocumentReceipt.office_id == office_id,
        models.DocumentReceipt.status == "Received",
    ).first() is not None
    office_staff = user_has_permission(current_user, "scan_qr") and user_has_permission(current_user, "view_office_document_details")
    can = {
        "receive": sent_here and office_staff and user_has_permission(current_user, "confirm_document_receipt"),
        "pass": holds
        and normalize_user_role(getattr(current_user, "role", None)) in {"Employee", "Super Administrator"}
        and user_has_permission(current_user, "pass_office_documents"),
        # Actions belong to a receipt, so the registering office records none until it receives the document back.
        "record_action": received_here and office_staff,
    }
    return {"document": document, "location": location, "events": events, "can": can}


@router.get("/qr/{qr_value:path}/office")
@router.get("/qr/{qr_value:path}/office-access")
def lookup_office_qr_by_value(qr_value: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    return _resolve_office_qr_access(db, current_user, qr_value)


@router.get("/qr/{qr_value:path}")
def lookup_qr_by_value(qr_value: str, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "view_qr_tracking")

    if qr_value.strip().lower() == "monitor":
        return monitor_qr(db=db, current_user=current_user)

    doc = _scan_document(db, current_user, qr_value)
    return {
        "document_id": doc.id,
        "tracking_number": doc.tracking_number,
        "title": doc.title,
        "document_type": doc.document_type,
        "current_office": doc.current_office,
        "qr_payload": doc.qr_code_value,
    }


@router.delete("/{document_id:int}")
def delete_document(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "archive_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if doc.archived:
        return {"message": "Document is already archived"}
    pending = (
        db.query(models.DocumentHandoff)
        .filter(models.DocumentHandoff.document_id == doc.id, models.DocumentHandoff.status == "Pending Receipt")
        .first()
    )
    if pending:
        receiver = pending.receiving_office.name if pending.receiving_office else "the receiving office"
        raise HTTPException(status_code=409, detail=f"{doc.tracking_number} is in transit to {receiver}. Archive it after it is received.")

    doc.archived = True
    doc.archived_at = datetime.now(timezone.utc)
    doc.archived_by = getattr(current_user, "username", None)
    db.commit()
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="ARCHIVE_DOCUMENT",
        target_type="document",
        target_id=str(doc.id),
        details=f"Archived document {doc.tracking_number}: {doc.title}",
    )
    return {"message": "Document archived successfully"}


@router.post("/{document_id:int}/restore")
def restore_document(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "restore_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    doc.archived = False
    doc.archived_at = None
    doc.archived_by = None
    doc.retention_extended_until = None
    db.commit()
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="RESTORE_ARCHIVED_DOCUMENT",
        target_type="document",
        target_id=str(doc.id),
        details=f"Restored archived document {doc.tracking_number}: {doc.title}",
    )
    return {"message": "Document restored successfully"}


class RetentionExtension(BaseModel):
    months: int = Field(ge=1, le=MAX_EXTENSION_MONTHS)


@router.post("/{document_id:int}/retention/extend")
def extend_document_retention(document_id: int, payload: RetentionExtension, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Keep an archived document longer instead of deleting it when its retention period ends."""
    require_permission(current_user, "delete_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    try:
        until = extend_retention(db, doc, payload.months, datetime.now(timezone.utc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="EXTEND_DOCUMENT_RETENTION",
        target_type="document",
        target_id=str(doc.id),
        details=f"Extended retention of {doc.tracking_number} by {payload.months} month(s), to {until.date().isoformat()}",
    )
    return {"message": "Retention extended.", "retain_until": until.isoformat()}


@router.delete("/{document_id:int}/permanent")
def permanently_delete_document(document_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "delete_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if not doc.archived:
        raise HTTPException(status_code=400, detail="Archive the document before deleting it permanently.")

    tracking_number = doc.tracking_number
    title = doc.title
    attachments = db.query(models.Attachment).filter(models.Attachment.document_id == doc.id).all()
    stored_paths = [attachment.stored_path for attachment in attachments if attachment.stored_path]
    for attachment in attachments:
        db.delete(attachment)

    db.delete(doc)
    db.commit()
    # Only now: if the delete had failed, the document would still need its files.
    for path in stored_paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="PERMANENT_DELETE_ARCHIVED_DOCUMENT",
        target_type="document",
        target_id=str(document_id),
        details=f"Permanently deleted archived document {tracking_number}: {title}",
    )
    return {"message": "Archived document permanently deleted."}


@router.get("/{document_id:int}/attachments/{attachment_id:int}")
def download_attachment(document_id: int, attachment_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "download_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    attachment = db.query(models.Attachment).filter(models.Attachment.id == attachment_id, models.Attachment.document_id == document_id).first()
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")

    if not attachment.stored_path or not os.path.isabs(attachment.stored_path):
        raise HTTPException(status_code=500, detail="Invalid attachment path")
    if not os.path.exists(attachment.stored_path):
        raise HTTPException(status_code=404, detail="Attachment file not found")

    return FileResponse(
        attachment.stored_path,
        filename=attachment.original_filename,
        media_type=attachment.mime_type or "application/octet-stream",
    )


def _checked_upload(db: Session, current_user, file: UploadFile | None, tmp_name: str | None, replacing_id: int | None = None):
    """The upload's name, type, bytes, checksum and its staged temp files, refused if it is not an allowed, new file.

    The file comes in the request, or, from the browser app, as `tmp_name`: a file this user staged
    through /uploads/create_tmp_uploads (the web app cannot send the bytes itself).
    """
    staged = []
    if tmp_name:
        safe_name = os.path.basename(tmp_name)
        tmp_path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
        meta = _tmp_meta(safe_name)
        # Only the person who uploaded the file may use it.
        if not safe_name or not os.path.isfile(tmp_path) or meta.get("username") != current_user.username:
            raise HTTPException(status_code=404, detail="Uploaded file not found. Upload it again.")
        filename = os.path.basename(meta.get("original_filename") or safe_name)
        content_type = mimetypes.guess_type(filename)[0]
        with open(tmp_path, "rb") as handle:
            content = handle.read(MAX_FILE_SIZE + 1)
        staged = [tmp_path, f"{tmp_path}.meta.json"]
    elif file is not None:
        filename = os.path.basename(file.filename or "")
        content_type = getattr(file, "content_type", None)
        content = file.file.read(MAX_FILE_SIZE + 1)
    else:
        raise HTTPException(status_code=400, detail="Choose a file to upload.")
    if upload_type_problem(db, filename):
        raise HTTPException(status_code=400, detail=upload_type_problem(db, filename))
    if _is_image(filename) and content:
        try:
            content = _images_to_pdf([content])
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        filename, content_type = _pdf_name(filename), "application/pdf"
    valid, validation_errors = _is_allowed_file(filename, content_type)
    if not valid:
        raise HTTPException(status_code=400, detail="; ".join(validation_errors))

    if not content:
        raise HTTPException(status_code=400, detail="Empty file")
    if len(content) > max_upload_bytes(db):
        raise HTTPException(status_code=413, detail=too_large(db))

    checksum = hashlib.sha256(content).hexdigest()
    duplicate = db.query(models.Attachment).filter(models.Attachment.checksum == checksum)
    if replacing_id is not None:
        duplicate = duplicate.filter(models.Attachment.id != replacing_id)
    duplicate = duplicate.first()
    if duplicate:
        duplicate_doc = db.query(models.Document).filter(models.Document.id == duplicate.document_id).first()
        reference = duplicate_doc.tracking_number if duplicate_doc else str(duplicate.document_id)
        raise HTTPException(status_code=409, detail=f"Duplicate file content detected in document {reference}")
    return filename, content_type, content, checksum, staged


def _staged_name(path: str) -> str:
    """The name a staged file was chosen with."""
    return os.path.basename(_tmp_meta(os.path.basename(path)).get("original_filename") or path)


def _staged_pages(current_user, tmp_names: list[str]) -> list[str]:
    """The paths of this user's staged page files, refused like a missing file if any is gone or not theirs."""
    paths = []
    for name in tmp_names:
        path = os.path.join(TEMP_UPLOAD_DIR, os.path.basename(name))
        if not os.path.isfile(path) or _tmp_meta(os.path.basename(name)).get("username") != current_user.username:
            raise Exception("Temporary file not found")
        paths.append(path)
    return paths


def _remove_staged(paths):
    for path in paths:
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


@router.post("/{document_id:int}/attachments")
def attach_file(
    document_id: int,
    file: UploadFile | None = File(None),
    tmp_name: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    """Add the file to a document registered without one."""
    require_permission(current_user, "edit_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    if db.query(models.Attachment).filter(models.Attachment.document_id == document_id).first():
        raise HTTPException(status_code=409, detail="This document already has a file. Use Replace file to change it.")

    filename, content_type, content, checksum, staged = _checked_upload(db, current_user, file, tmp_name)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    stored_name = f"{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{filename}"
    path = os.path.join(UPLOAD_DIR, stored_name)
    try:
        with open(path, "wb") as handle:
            handle.write(content)
        attachment = models.Attachment(
            document_id=doc.id, original_filename=filename, stored_path=path,
            mime_type=content_type or mimetypes.guess_type(filename)[0], size=len(content), checksum=checksum,
        )
        db.add(attachment)
        doc.attachment_name = stored_name
        db.commit()
        db.refresh(attachment)
    except Exception as exc:
        db.rollback()
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=f"Failed to attach the file: {exc}") from exc
    _remove_staged(staged)

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="ADD_DOCUMENT_ATTACHMENT",
        target_type="document",
        target_id=str(doc.id),
        details=f"Attached a file to {doc.tracking_number}: {filename}",
    )
    return {
        "message": "File attached successfully",
        "document_id": doc.id,
        "attachment_id": attachment.id,
        "original_filename": attachment.original_filename,
        "checksum": attachment.checksum,
    }


@router.post("/{document_id:int}/attachments/{attachment_id:int}/replace")
def replace_attachment(
    document_id: int,
    attachment_id: int,
    file: UploadFile | None = File(None),
    tmp_name: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_current_user),
):
    require_permission(current_user, "edit_documents")
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    attachment = (
        db.query(models.Attachment)
        .filter(models.Attachment.id == attachment_id, models.Attachment.document_id == document_id)
        .first()
    )
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")

    filename, content_type, content, checksum, staged = _checked_upload(db, current_user, file, tmp_name, replacing_id=attachment_id)
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    stored_name = f"{int(datetime.now(timezone.utc).timestamp())}_{secrets.token_hex(8)}_{filename}"
    new_path = os.path.join(UPLOAD_DIR, stored_name)
    old_path = attachment.stored_path
    try:
        with open(new_path, "wb") as handle:
            handle.write(content)

        attachment.original_filename = filename
        attachment.stored_path = new_path
        attachment.mime_type = content_type or mimetypes.guess_type(filename)[0]
        attachment.size = len(content)
        attachment.checksum = checksum
        doc.attachment_name = stored_name
        db.commit()
        db.refresh(attachment)
        db.refresh(doc)
    except Exception as exc:
        db.rollback()
        try:
            if os.path.exists(new_path):
                os.remove(new_path)
        except OSError:
            pass
        raise HTTPException(status_code=500, detail=f"Failed to replace attachment: {exc}") from exc
    _remove_staged(staged)

    if old_path and old_path != new_path:
        try:
            if os.path.exists(old_path):
                os.remove(old_path)
        except OSError:
            pass

    record_audit_log(
        db,
        actor=getattr(current_user, "username", "System"),
        action="REPLACE_DOCUMENT_ATTACHMENT",
        target_type="document",
        target_id=str(doc.id),
        details=f"Replaced attachment for {doc.tracking_number}: {filename}",
    )
    return {
        "message": "Attachment replaced successfully",
        "document_id": doc.id,
        "attachment_id": attachment.id,
        "original_filename": attachment.original_filename,
        "checksum": attachment.checksum,
    }


def _stored_attachment(db: Session, document_id: int, attachment_id: int, pdf_only: bool = False) -> models.Attachment:
    doc = db.query(models.Document).filter(models.Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    attachment = db.query(models.Attachment).filter(models.Attachment.id == attachment_id, models.Attachment.document_id == document_id).first()
    if not attachment:
        raise HTTPException(status_code=404, detail="Attachment not found")
    if pdf_only and (attachment.mime_type or "").lower() != "application/pdf" and not (attachment.original_filename or "").lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="PDF preview is only available for PDF attachments")
    if not attachment.stored_path or not os.path.isabs(attachment.stored_path) or not os.path.exists(attachment.stored_path):
        raise HTTPException(status_code=404, detail="Attachment file not found")
    return attachment


def _file_token_user(db: Session, payload: dict, document_id: int, attachment_id: int) -> models.User:
    if payload.get("document_id") != document_id or payload.get("attachment_id") != attachment_id:
        raise HTTPException(status_code=403, detail="Link does not match attachment")
    user = db.query(models.User).filter(models.User.username == payload.get("sub")).first()
    if not user:
        raise HTTPException(status_code=401, detail="Link user not found")
    ensure_active_user(user)
    return user


@router.post("/{document_id:int}/attachments/{attachment_id:int}/preview-token")
def create_attachment_preview_token(document_id: int, attachment_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    if not (user_has_permission(current_user, "download_documents") or user_has_permission(current_user, "print_documents")):
        raise HTTPException(status_code=403, detail="Permission denied")
    _stored_attachment(db, document_id, attachment_id, pdf_only=True)
    token = create_preview_token({"sub": current_user.username, "document_id": document_id, "attachment_id": attachment_id})
    return {"preview_url": f"{_public_base_url()}/documents/{document_id}/attachments/{attachment_id}/preview?preview_token={quote(token, safe='')}"}


@router.get("/{document_id:int}/attachments/{attachment_id:int}/preview")
def preview_attachment(document_id: int, attachment_id: int, preview_token: str = Query(...), db: Session = Depends(get_db)):
    user = _file_token_user(db, decode_preview_token(preview_token), document_id, attachment_id)
    if not (user_has_permission(user, "download_documents") or user_has_permission(user, "print_documents")):
        raise HTTPException(status_code=403, detail="Permission denied")
    attachment = _stored_attachment(db, document_id, attachment_id, pdf_only=True)
    return FileResponse(
        attachment.stored_path,
        filename=attachment.original_filename,
        media_type="application/pdf",
        content_disposition_type="inline",
    )


# The admin app runs in the viewer's browser, so a download has to be a link that browser
# opens; saving the file from the app would put it on the machine running the app.
@router.post("/{document_id:int}/attachments/{attachment_id:int}/download-token")
def create_attachment_download_token(document_id: int, attachment_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "download_documents")
    _stored_attachment(db, document_id, attachment_id)
    token = create_download_token({"sub": current_user.username, "document_id": document_id, "attachment_id": attachment_id})
    return {"download_url": f"{_public_base_url()}/documents/{document_id}/attachments/{attachment_id}/download?download_token={quote(token, safe='')}"}


@router.get("/{document_id:int}/attachments/{attachment_id:int}/download")
def download_attachment_by_link(document_id: int, attachment_id: int, download_token: str = Query(...), db: Session = Depends(get_db)):
    user = _file_token_user(db, decode_download_token(download_token), document_id, attachment_id)
    require_permission(user, "download_documents")
    attachment = _stored_attachment(db, document_id, attachment_id)
    return FileResponse(
        attachment.stored_path,
        filename=attachment.original_filename,
        media_type=attachment.mime_type or "application/octet-stream",
    )


@router.get("/template")
def download_import_template(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    require_permission(current_user, "import_documents")
    try:
        import openpyxl
    except Exception:
        raise HTTPException(status_code=500, detail="Server missing openpyxl for template generation")

    try:
        wb = openpyxl.Workbook()
        ws = wb.active
        headers = [
            "Tracking Number",
            "Title",
            "Document Type",
            "Category",
            "Description",
            "Origin Office",
            "Current Office",
            "Current Holder",
            "Status",
            "Author",
            "Session",
            "Date Registered",
            "Remarks",
        ]
        ws.append(headers)
        stream = io.BytesIO()
        wb.save(stream)
        stream.seek(0)
        return StreamingResponse(
            stream,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=documents_import_template.xlsx"},
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


def _parse_rows_from_file(file: UploadFile) -> list[dict]:
    name = (file.filename or "").lower()
    content = file.file.read()
    rows = []
    if name.endswith(".csv") or name.endswith(".txt"):
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        for r in reader:
            rows.append(r)
    else:
        try:
            import openpyxl
        except Exception:
            raise HTTPException(status_code=500, detail="Server missing openpyxl for xlsx parsing")
        wb = openpyxl.load_workbook(filename=io.BytesIO(content), data_only=True)
        ws = wb.active
        header = None
        for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if idx == 1:
                header = [str(c).strip() if c is not None else "" for c in row]
                continue
            if not header:
                continue
            data = {}
            empty = True
            for h, cell in zip(header, row):
                if cell is not None and str(cell).strip() != "":
                    empty = False
                data[h or ""] = str(cell).strip() if cell is not None else ""
            if empty:
                continue
            rows.append(data)
    return rows


# Legacy import preview endpoint removed: import-by-file workflow deprecated


def _ensure_upload_dirs():
    os.makedirs(UPLOAD_DIR, exist_ok=True)


# Removed separate upload page — uploads are handled inline via the admin frontend FilePicker


# Legacy import endpoints removed: import-by-file and temp upload workflow deprecated
