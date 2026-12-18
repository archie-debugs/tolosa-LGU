"""Your own profile picture, and proving your email is yours by signing in to Google with it.

Google: POST /auth/me/email/google returns Google's sign-in link; Google sends the browser back to
GET /auth/google/callback, which asks Google (server to server, with the client secret) which account
signed in. The email is verified when that Google account's email is the one on the profile.
Setup: GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET from a Google Cloud OAuth client ("Web application"),
whose authorized redirect URI is GOOGLE_REDIRECT_URI (default: PUBLIC_BASE_URL + /auth/google/callback).
"""

import base64
import hashlib
import html
import io
import os
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import jwt
import requests
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import models
from ..auth_jwt import ALGORITHM, SECRET_KEY
from ..authentication import get_current_user, must_verify_gmail
from ..core import is_temporary_email, record_audit_log
from ..database import get_db
from .auth import _my_account, _record_failed_login, _revoke_user_sessions
from .documents import AVATAR_EXTENSIONS, TEMP_UPLOAD_DIR, _public_base_url, _remove_staged, _tmp_meta

router = APIRouter()

AVATAR_PIXELS = 256
AVATAR_MAX_BYTES = 10 * 1024 * 1024
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_ISSUERS = {"accounts.google.com", "https://accounts.google.com"}
STATE_MINUTES = 15
LOGIN_TICKET_MINUTES = 10


class AvatarUpload(BaseModel):
    tmp_name: str = Field(..., min_length=1)


@router.post("/auth/me/avatar")
def set_my_avatar(payload: AvatarUpload, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    """Your profile picture, from a JPG or PNG you staged with purpose "avatar": cropped square, 256 pixels."""
    safe_name = os.path.basename(payload.tmp_name)
    tmp_path = os.path.join(TEMP_UPLOAD_DIR, safe_name)
    meta = _tmp_meta(safe_name)
    # Only the person who uploaded the file may use it.
    if not safe_name or not os.path.isfile(tmp_path) or meta.get("username") != current_user.username:
        raise HTTPException(status_code=404, detail="Uploaded picture not found. Upload it again.")
    if os.path.splitext(safe_name.lower())[1] not in AVATAR_EXTENSIONS or os.path.getsize(tmp_path) > AVATAR_MAX_BYTES:
        _remove_staged([tmp_path, f"{tmp_path}.meta.json"])
        raise HTTPException(status_code=400, detail="Use a JPG or PNG picture of up to 10 MB.")
    try:
        with Image.open(tmp_path) as picture:
            picture = ImageOps.fit(ImageOps.exif_transpose(picture).convert("RGB"), (AVATAR_PIXELS, AVATAR_PIXELS))
            out = io.BytesIO()
            picture.save(out, "JPEG", quality=85)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise HTTPException(status_code=400, detail="That file can't be read as a picture. Use a JPG or PNG.") from error
    finally:
        _remove_staged([tmp_path, f"{tmp_path}.meta.json"])
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    user.avatar = base64.b64encode(out.getvalue()).decode("ascii")
    record_audit_log(db, actor=user.username, action="PROFILE_PICTURE_CHANGED", target_type="User", target_id=str(user.id),
                     details=f"{user.username} changed their profile picture", commit=False)
    db.commit()
    db.refresh(user)
    return _my_account(user)


@router.delete("/auth/me/avatar")
def remove_my_avatar(db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    user = db.query(models.User).filter(models.User.id == current_user.id).one()
    if user.avatar:
        user.avatar = None
        record_audit_log(db, actor=user.username, action="PROFILE_PICTURE_REMOVED", target_type="User", target_id=str(user.id),
                         details=f"{user.username} removed their profile picture", commit=False)
        db.commit()
        db.refresh(user)
    return _my_account(user)


def _google():
    """(client id, client secret, redirect URI), or None when Google verification is not set up."""
    client_id, secret = os.getenv("GOOGLE_CLIENT_ID", "").strip(), os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not client_id or not secret:
        return None
    return client_id, secret, os.getenv("GOOGLE_REDIRECT_URI", "").strip() or f"{_public_base_url()}/auth/google/callback"


@router.post("/auth/me/email/google")
def start_google_verification(current_user: models.User = Depends(get_current_user)):
    """The Google sign-in link that verifies your email; it works for STATE_MINUTES minutes."""
    google = _google()
    if google is None:
        raise HTTPException(status_code=503, detail="Verifying with Google isn't set up on this server yet. Tell a Super Administrator.")
    if is_temporary_email(current_user.email) or not current_user.email:
        raise HTTPException(status_code=400, detail="First change the temporary email to your own Gmail or Google address (Edit profile).")
    if current_user.email_verified_at is not None:
        raise HTTPException(status_code=400, detail="Your email is already verified.")
    client_id, _, redirect_uri = google
    state = jwt.encode({
        "purpose": "verify_email", "uid": current_user.id, "email": current_user.email,
        "exp": datetime.now(timezone.utc) + timedelta(minutes=STATE_MINUTES),
    }, SECRET_KEY, algorithm=ALGORITHM)
    query = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": "openid email",
             "state": state, "login_hint": current_user.email, "prompt": "select_account"}
    return {"url": f"{GOOGLE_AUTH_URL}?{urlencode(query)}"}


def _google_account(google, code):
    """The Google account that signed in, from Google's token endpoint; a str says why it couldn't be confirmed."""
    client_id, secret, redirect_uri = google
    try:
        response = requests.post(GOOGLE_TOKEN_URL, timeout=10, data={
            "code": code, "client_id": client_id, "client_secret": secret, "redirect_uri": redirect_uri, "grant_type": "authorization_code",
        })
        response.raise_for_status()
        # Straight from Google's token endpoint over TLS, so its signature needs no check (OpenID Connect Core 3.1.3.7).
        account = jwt.decode(response.json()["id_token"], options={"verify_signature": False})
    except (requests.RequestException, KeyError, ValueError, jwt.InvalidTokenError):
        return "Google couldn't be reached to confirm your account. Try again in a moment."
    if (account.get("aud") != client_id or account.get("iss") not in GOOGLE_ISSUERS
            or float(account.get("exp") or 0) < datetime.now(timezone.utc).timestamp()):
        return "Google's answer couldn't be confirmed. Try again."
    return account


def _ticket_hash(ticket: str) -> str:
    return hashlib.sha256(ticket.encode("utf-8")).hexdigest()


def google_login_offer(db: Session, user: models.User) -> dict | None:
    """A Continue-with-Google second step for `user` ({"google_url", "ticket"}), or None when the account
    has no real email or Google isn't set up. Only the login screen holds the ticket."""
    google = _google()
    if google is None or not user.email or is_temporary_email(user.email):
        return None
    now = datetime.now(timezone.utc)
    db.query(models.LoginTicket).filter(
        (models.LoginTicket.user_id == user.id) | (models.LoginTicket.expires_at < now)
    ).delete(synchronize_session=False)
    ticket, state_id = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    db.add(models.LoginTicket(user_id=user.id, ticket_hash=_ticket_hash(ticket), state_id=state_id,
                              expires_at=now + timedelta(minutes=LOGIN_TICKET_MINUTES)))
    db.commit()
    client_id, _, redirect_uri = google
    state = jwt.encode({"purpose": "login", "state_id": state_id, "uid": user.id, "email": user.email,
                        "exp": now + timedelta(minutes=LOGIN_TICKET_MINUTES)}, SECRET_KEY, algorithm=ALGORITHM)
    query = {"client_id": client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": "openid email",
             "state": state, "login_hint": user.email, "prompt": "select_account"}
    return {"google_url": f"{GOOGLE_AUTH_URL}?{urlencode(query)}", "ticket": ticket}


def approved_login_ticket(db: Session, ticket: str):
    """(user, approved) for a login screen's ticket, or None when it is unknown or expired."""
    row = db.query(models.LoginTicket).filter(models.LoginTicket.ticket_hash == _ticket_hash(ticket or "")).first()
    if row is None:
        return None
    expires = row.expires_at if row.expires_at.tzinfo else row.expires_at.replace(tzinfo=timezone.utc)
    if expires < datetime.now(timezone.utc):
        return None
    user = db.get(models.User, row.user_id)
    if row.approved_at is not None:
        db.delete(row)  # one use
        db.commit()
        return user, True
    return user, False


def _finish_google_login(db, claims, code, error):
    """Google's answer to a login's second step: approve the waiting ticket when the account matches."""
    def page(ok, message):
        return _html("You're signed in" if ok else "Not signed in", "#15803d" if ok else "#b91c1c", [message])

    google = _google()
    row = db.query(models.LoginTicket).filter(models.LoginTicket.state_id == claims.get("state_id")).first()
    user = db.get(models.User, claims.get("uid"))
    if google is None or row is None or user is None or row.user_id != user.id or user.email != claims.get("email"):
        return page(False, "This sign-in has expired. Go back to the system and log in again.")
    if error or not code:
        return page(False, "Google sign-in was cancelled. Go back to the system to try again or use another way.")
    account = _google_account(google, code)
    if isinstance(account, str):
        return page(False, account)
    google_email = str(account.get("email") or "")
    if not account.get("email_verified") or google_email.lower() != (user.email or "").lower():
        _record_failed_login(db, user.username, f"Continue with Google used another account ({google_email or 'unknown'})")
        return page(False, f"You signed in to Google as {google_email or 'another account'}, which isn't the email on your "
                           "account. Go back and choose the right Google account.")
    now = datetime.now(timezone.utc)
    row.approved_at = now
    if user.email_verified_at is None:
        user.email_verified_at = now
    record_audit_log(db, actor=user.username, action="GOOGLE_SECOND_STEP", target_type="Auth", target_id=user.username,
                     details=f"Confirmed the login with Google as {google_email}", commit=False)
    db.commit()
    return page(True, "Go back to the system's tab: it opens your workspace in a moment. You can close this tab.")


@router.get("/auth/google/callback", response_class=HTMLResponse)
def finish_google_verification(code: str | None = Query(default=None), state: str | None = Query(default=None),
                               error: str | None = Query(default=None), db: Session = Depends(get_db)):
    """Where Google sends the browser back: verifying an email, or a login's second step."""
    google = _google()
    try:
        claims = jwt.decode(state or "", SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        return _page(False, "This verification link has expired. Go back to Settings and press Verify with Google again.")
    if claims.get("purpose") == "login":
        return _finish_google_login(db, claims, code, error)
    if claims.get("purpose") != "verify_email" or google is None:
        return _page(False, "This verification link isn't valid. Go back to Settings and try again.")
    if error or not code:
        return _page(False, "Google sign-in was cancelled. Go back to Settings to try again.")
    user = db.query(models.User).filter(models.User.id == claims.get("uid")).first()
    if user is None or user.email != claims.get("email"):
        return _page(False, "Your email changed after you started. Go back to Settings and verify the new one.")
    account = _google_account(google, code)
    if isinstance(account, str):
        return _page(False, account)
    google_email = str(account.get("email") or "")
    if not account.get("email_verified") or google_email.lower() != (user.email or "").lower():
        return _page(False, f"You signed in to Google as {google_email or 'another account'}, not {user.email}. "
                            "Sign in with the Google account for that email, or change your email in Settings.")
    first_login_step = must_verify_gmail(user)  # verified during a login that could do nothing else
    user.email_verified_at = datetime.now(timezone.utc)
    record_audit_log(db, actor=user.username, action="EMAIL_VERIFIED", target_type="User", target_id=str(user.id),
                     details=f"{user.username} verified {user.email} with Google", commit=False)
    if first_login_step:
        # Signed out everywhere: the next login confirms with Google.
        _revoke_user_sessions(db, user.id, "gmail verified")
    db.commit()
    if first_login_step:
        return _page(True, f"{user.email} is verified. Go back to the system and log in again: "
                           "after your password you will continue with Google. You can close this tab.")
    return _page(True, f"{user.email} is verified. You can close this tab and go back to the system.")


PRIVACY = [
    "This system belongs to the Sangguniang Bayan of the Municipality of Tolosa and is used by its staff to track legislative documents.",
    "When you press Verify with Google, or Continue with Google while logging in, Google tells the system the email address "
    "of the Google account you signed in with. The system only checks that it matches the email on your profile and records "
    "the time it was verified or used to log in. "
    "It asks for nothing else from your Google account, and keeps no Google password or token.",
    "Your name, username, email, profile picture and sign-in activity are kept to run your account and the audit log, "
    "are seen only by the system's administrators, and are never sold or shared.",
    "Questions or requests to correct or remove your information: contact the SB Secretariat of the Municipality of Tolosa.",
]


@router.get("/privacy", tags=["public"], response_class=HTMLResponse)
def privacy_policy():
    """The privacy policy Google's sign-in screen links to."""
    return _html("Privacy Policy", "#0c4279", PRIVACY)


# A draft for the SB Secretariat to review.
TERMS = [
    "This system belongs to the Sangguniang Bayan of the Municipality of Tolosa. Staff use it to register, route and track "
    "legislative documents; the public uses it to track their submissions and read public records.",
    "Staff accounts are for official work only. Keep your password and two-step login code to yourself, and don't let anyone "
    "else use your account. Everything done with it is recorded in the audit log under your name.",
    "Upload only documents that belong in the system, and keep their details accurate. Don't try to reach records, "
    "accounts or settings your role doesn't give you.",
    "Public records here are provided for information. The signed original kept by the SB Secretariat is the official copy.",
    "Accounts that break these terms may be suspended. Questions: contact the SB Secretariat of the Municipality of Tolosa.",
]


@router.get("/terms", tags=["public"], response_class=HTMLResponse)
def terms_of_use():
    """The terms Settings → About links to."""
    return _html("Terms of Use", "#0c4279", TERMS)


def _page(ok: bool, message: str) -> HTMLResponse:
    """The page Google's redirect lands on."""
    color, title = ("#15803d", "Email verified") if ok else ("#b91c1c", "Not verified")
    return _html(title, color, [message])


def _html(title: str, color: str, paragraphs: list[str]) -> HTMLResponse:
    """A small standalone page; its own CSP lets just its one inline style run."""
    nonce = secrets.token_urlsafe(16)
    text = "".join(f"<p>{html.escape(p)}</p>" for p in paragraphs)
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style nonce="{nonce}">
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#eef3fb;font-family:Segoe UI,Roboto,Arial,sans-serif;color:#0f2a4a}}
main{{background:#fff;border-radius:18px;padding:36px 32px;max-width:440px;margin:16px;box-shadow:0 10px 30px rgba(12,66,121,.12);text-align:center}}
h1{{color:{color};font-size:24px;margin:0 0 12px}}p{{font-size:15px;line-height:1.6;margin:0 0 10px}}
</style></head><body><main><h1>{title}</h1>{text}</main></body></html>"""
    return HTMLResponse(body, headers={"Content-Security-Policy": f"default-src 'none'; style-src 'nonce-{nonce}'"})
