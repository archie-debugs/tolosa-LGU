"""The System Owner's routes (#206). Only owners, only from the owner app (authentication.owner_may_open)."""
import os

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models
from ..core import get_current_owner
from ..database import get_db
from .settings import OWNER_SWITCHES, _load_settings, store_setting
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
