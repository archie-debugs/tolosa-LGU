"""#210: the owner app's Help (? or F1) and "Show me how", the shared help layer with audience "owner"."""
import flet as ft

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
from frontend.admin import system_help
from frontend.owner.shell import build_shell
from tests.test_account_menu_ui import DummyPage, click, walk
from tests.test_system_help import Key, button, tappable, texts

DATA = {
    "/owner/status": {"status": "operational", "maintenance_mode": False, "public_portal_enabled": True,
                      "components": {key: {"status": "operational", "detail": "ok"} for key in
                                     ("database", "storage", "backup", "audit", "google_sign_in", "public_portal")}},
    "/owner/administrators": [{"id": 1, "full_name": "Boss", "username": "boss", "email": "boss@gmail.com",
                               "email_verified": True, "status": "Active", "locked": False, "last_login": None}],
    "/owner/backups": {"backup_dir": "B", "mirror_dir": "M", "running": False, "backups": [
        {"name": "2026-12-26_1000_manual", "kind": "manual", "created_at": "2026-12-26T10:00:00", "mirrored": True,
         "size_bytes": 1, "storage_files": 1, "complete": True}]},
    "/owner/settings": {"session_timeout_minutes": 60, "upload_max_size_mb": 25, "allowed_file_types": ["pdf"],
                        "retention_months": {"Ordinance": None, "Resolution": 120, "Letter Request": 10}},
    "/owner/log": {"items": [{"created_at": "2026-12-26T10:00:00", "actor": "owner", "action": "OWNER_LOGIN",
                              "target": "owner", "details": "signed in"}], "actions": ["OWNER_LOGIN"]},
}
SCREENS = ["Status", "Administrators", "Backups", "Settings", "Owner log"]


def shell():
    page = DummyPage()
    view = build_shell(page, lambda method, path, **kwargs: DATA[path], {"username": "owner"}, lambda **_: None)
    page.controls = [view]
    view.data()
    body = next(c for c in walk(view) if getattr(c, "data", None) == "tour-screen").content
    body.scroll_to = lambda **_: None  # needs a browser
    return page, view


def open_screen(view, name):
    click(next(c for c in walk(view) if isinstance(c, ft.Container) and c.data == name))


def walk_tour(page):
    page.on_keyboard_event(Key("F1"))
    layer = page.controls[0].controls[-1]
    click(tappable(layer, "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    seen = []
    while True:
        lit = next(c for c in walk(page.controls[0]) if str(getattr(c, "key", None) or "").startswith("tour-step-"))
        seen.append(lit.content.data)
        if any(getattr(c, "text", None) == "Done" for c in walk(tour())):
            click(button(tour(), "Done"))
            return seen
        click(button(tour(), "Next"))


def test_each_owner_screen_tour_lights_up_its_own_sections():
    page, view = shell()
    for name in SCREENS:
        open_screen(view, name)
        assert walk_tour(page) == system_help.OWNER_TOUR_TARGETS[name], name


def test_owner_help_has_articles_for_each_screen_and_no_report_tab():
    for name in SCREENS:
        assert len(system_help.targets_for(name, "owner")) == len(system_help.tour_for(name, audience="owner")), name
        assert any(name in article["screens"] for article in system_help.OWNER_ARTICLES), name
    page, view = shell()
    page.on_keyboard_event(Key("F1"))
    tabs = [getattr(c, "text", None) for c in walk(page.controls[0].controls[-1])]
    assert "Report" not in tabs and "What's new" in tabs
