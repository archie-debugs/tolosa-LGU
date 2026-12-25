"""The single path from a bearer access token to an authenticated user.

Every service and every role- or permission-specific dependency builds on
`authenticate_access_token`, so the checks (valid token, existing and active user, live
registered session) cannot drift apart between them again.
"""

import hmac
import json
import os
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from . import models
from .auth_jwt import decode_access_token
from .database import get_db

# auto_error=False so a missing token gets the same 401 as every other failure below.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login", auto_error=False)


class AccountNotAuthenticated(HTTPException):
    """No usable account: the token is missing, or its user is unknown or inactive.

    Kept distinct from token and session failures so user-management routes can keep
    answering these with 403, as they did before authentication was shared.
    """

    def __init__(self, detail: str):
        super().__init__(status_code=401, detail=detail)


DEFAULT_IDLE_MINUTES = 60


MAINTENANCE_MESSAGE = "The system is under maintenance. Please try again later."


def maintenance_on(db: Session) -> bool:
    """Maintenance Mode: only System Owners may log in or use the system (see check_maintenance)."""
    raw = db.query(models.SystemSetting.value).filter(models.SystemSetting.key == "maintenance_mode").scalar()
    return str(raw).strip().lower() == "true"


def owner_exists(db: Session) -> bool:
    """An active System Owner account exists: from then on the owner, not the Administrators, has the
    Maintenance Mode and Public portal switches (#210)."""
    return db.query(models.User.id).filter(models.User.role == "System Owner", models.User.is_active.is_(True),
                                           models.User.status == "Active").first() is not None


def check_maintenance(db: Session, user: models.User) -> None:
    """While Maintenance Mode is on only System Owners get in, and Administrators too while no owner exists,
    so someone can always turn it off. Older accounts may still say "admin" (core.LEGACY_ROLE_MAP; core imports
    this module, so not imported here)."""
    role = (user.role or "").strip().lower()
    if role == "system owner" or not maintenance_on(db):
        return
    if role in {"administrator", "super administrator", "admin"} and not owner_exists(db):
        return
    raise AccountNotAuthenticated(MAINTENANCE_MESSAGE)


# The request's path, set by each app's middleware (remember_request_path), so a session that still has
# to verify its Gmail reaches only the steps for that. None outside a request: no gate.
request_path: ContextVar[str | None] = ContextVar("request_path", default=None)
# True when the request came from the owner app on this PC (#209): it sends OWNER_CONSOLE_KEY, which
# nobody reaching the backend through the public Funnel knows.
owner_console: ContextVar[bool] = ContextVar("owner_console", default=False)
VERIFY_GMAIL_PATHS = {"/auth/me", "/auth/me/email/google", "/auth/logout", "/auth/refresh"}
VERIFY_GMAIL_FIRST = "Verify your Gmail first, then log in again."
CHANGE_PASSWORD_FIRST = "Change your temporary password first."
CHANGE_PASSWORD_PATHS = VERIFY_GMAIL_PATHS | {"/auth/me/password"}
# "admin" and "super administrator" are older names of Administrator (core.LEGACY_ROLE_MAP).
GOOGLE_STEP_ROLES = {"system owner", "administrator", "super administrator", "admin", "employee", "sb member"}
# A System Owner (#206) reaches only their own account and the owner's routes, never the staff or SB Member ones.
OWNER_PATHS = VERIFY_GMAIL_PATHS | {"/auth/me/password", "/auth/me/preferences", "/auth/me/sessions",
                                    "/auth/me/sessions/sign-out-others", "/auth/me/logins"}
OWNER_ONLY = "System Owners use the owner pages only."
OWNER_SIGN_IN_HERE = "System Owners sign in on the owner page."
OWNERS_ONLY_HERE = "This sign-in is for System Owners only."


def from_owner_console(headers) -> bool:
    key = os.getenv("OWNER_CONSOLE_KEY", "").strip()  # unset: nobody can sign in as an owner
    sent = headers.get("x-owner-console", "") or ""
    return bool(key) and hmac.compare_digest(sent.encode(), key.encode())


def check_sign_in_door(user) -> None:
    """Owners sign in only through the owner app, and the owner app signs in only owners."""
    if request_path.get() is None:
        return  # outside a request
    owner = (user.role or "").strip().lower() == "system owner"
    if owner != owner_console.get():
        raise HTTPException(status_code=403, detail=OWNER_SIGN_IN_HERE if owner else OWNERS_ONLY_HERE)


def owner_may_open(path: str) -> bool:
    return path in OWNER_PATHS or path.startswith("/owner/")


def google_step_applies(user) -> bool:
    """Staff and SB Members confirm each login with Google, unless REQUIRE_TWO_STEP is off or the
    username is in TWO_STEP_EXEMPT_USERS."""
    if os.getenv("REQUIRE_TWO_STEP", "1").strip().lower() in {"0", "false", "no"}:
        return False
    exempt = {name.strip().lower() for name in os.getenv("TWO_STEP_EXEMPT_USERS", "").split(",") if name.strip()}
    return (user.role or "").strip().lower() in GOOGLE_STEP_ROLES and user.username.lower() not in exempt


def must_verify_gmail(user) -> bool:
    """True while the account may only verify its Gmail: Google is set up here and the email isn't verified yet."""
    google_set_up = os.getenv("GOOGLE_CLIENT_ID", "").strip() and os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    return bool(google_set_up) and user.email_verified_at is None and google_step_applies(user)


async def remember_request_path(request, call_next):
    """HTTP middleware for both backends: lets authenticate_access_token see which route is asked for."""
    token = request_path.set(request.url.path)
    console = owner_console.set(from_owner_console(request.headers))
    try:
        return await call_next(request)
    finally:
        request_path.reset(token)
        owner_console.reset(console)


def idle_minutes(db: Session) -> int:
    """The Session Timeout setting: minutes without any request after which a session ends."""
    raw = db.query(models.SystemSetting.value).filter(models.SystemSetting.key == "session_timeout_minutes").scalar()
    try:
        return max(5, int(json.loads(raw))) if raw is not None else DEFAULT_IDLE_MINUTES
    except (TypeError, ValueError):
        return DEFAULT_IDLE_MINUTES


def end_if_idle(db: Session, session: models.UserSession, now: datetime) -> None:
    """Revoke `session` and refuse the request when it has been unused for longer than the Session Timeout."""
    last = session.last_activity
    if last is None:
        return
    last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
    minutes = idle_minutes(db)
    if now - last > timedelta(minutes=minutes):
        session.revoked_at, session.revoke_reason = now, "idle timeout"
        db.commit()
        raise HTTPException(status_code=401, detail=f"Signed out after {minutes} minutes without activity. Log in again.")


def validate_registered_session(db: Session, payload: dict, user: models.User) -> None:
    # Every access token must belong to a registered session, so logout, deactivation and
    # administrator revocation always take effect.
    session_id = payload.get("session_id")
    if not session_id:
        raise HTTPException(status_code=401, detail="Session is no longer active")
    session = db.query(models.UserSession).filter(
        models.UserSession.session_id == session_id,
        models.UserSession.user_id == user.id,
    ).first()
    now = datetime.now(timezone.utc)
    expires_at = session.expires_at.replace(tzinfo=timezone.utc) if session and session.expires_at and session.expires_at.tzinfo is None else (session.expires_at if session else None)
    if not session or session.revoked_at or not expires_at or expires_at <= now:
        raise HTTPException(status_code=401, detail="Session is no longer active")
    end_if_idle(db, session, now)
    session.last_activity = now


def session_user(db: Session, payload: dict) -> models.User | None:
    """The account a token's session belongs to. The session, not the username in the token,
    says whose it is, so renaming a user does not sign them out."""
    session_id = payload.get("session_id")
    if not session_id:
        return None
    session = db.query(models.UserSession).filter(models.UserSession.session_id == session_id).first()
    return session.user if session else None


def ensure_active_user(user: models.User | None) -> models.User:
    if not user:
        raise AccountNotAuthenticated("User not found")
    if not getattr(user, "is_active", False) or getattr(user, "status", None) != "Active":
        raise AccountNotAuthenticated("User no longer active")
    return user


def bearer_token(authorization: str | None) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def authenticate_access_token(db: Session, token: str | None) -> models.User:
    """Return the active user behind `token`, or raise 401."""
    if not token:
        raise AccountNotAuthenticated("Authentication required")
    payload = decode_access_token(token)
    username = payload.get("sub")
    if not username:
        raise AccountNotAuthenticated("Invalid token payload")
    user = ensure_active_user(session_user(db, payload) or db.query(models.User).filter(models.User.username == username).first())
    validate_registered_session(db, payload, user)
    check_maintenance(db, user)  # signed out at the next click
    path = request_path.get()
    if path is not None and (user.role or "").strip().lower() == "system owner" and not (owner_console.get() and owner_may_open(path)):
        raise HTTPException(status_code=403, detail=OWNER_ONLY)
    if path is not None and path not in VERIFY_GMAIL_PATHS and must_verify_gmail(user):
        raise HTTPException(status_code=403, detail=VERIFY_GMAIL_FIRST)
    if path is not None and path not in CHANGE_PASSWORD_PATHS and getattr(user, "must_change_password", False):
        raise HTTPException(status_code=403, detail=CHANGE_PASSWORD_FIRST)
    return user


def get_current_user(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> models.User:
    return authenticate_access_token(db, token)


def reject_sb_members(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> None:
    """SB Members open only the documents set for them, through the SB Member service.

    Routes without a token (public QR scans, download links) pass; a bad token is left to the route.
    """
    if not token:
        return
    try:
        user = authenticate_access_token(db, token)
    except HTTPException:
        return
    if (getattr(user, "role", None) or "").strip().lower() == "sb member":
        raise HTTPException(status_code=403, detail="SB Members can only open the documents set for them in the SB Member app")


def get_current_user_for_user_management(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> models.User:
    """Like get_current_user, but answers a missing, unknown or inactive account with 403."""
    try:
        return authenticate_access_token(db, token)
    except AccountNotAuthenticated as exc:
        raise HTTPException(status_code=403, detail="Authenticated user required") from exc
