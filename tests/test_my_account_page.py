import frontend.admin.app  # noqa: F401  (flet compatibility shims)
import flet as ft

from frontend.admin.my_account import build_my_account_view
from frontend.admin.system_help import click_handlers
from tests.test_account_menu_ui import DummyPage
from tests.test_settings_pages import walk, words

ME = {"id": 7, "username": "ana", "full_name": "Ana Bautista", "email": "ana@gmail.com", "email_verified": True, "role": "Employee",
      "office": "Treasury Office", "status": "Active", "created_at": "2026-10-22T05:19:00+00:00",
      "permissions": ["view_documents", "edit_documents"]}


def view(**profile):
    done = []
    page = build_my_account_view(DummyPage(), profile={**ME, **profile}, pages=["Dashboard", "Documents", "Settings"],
                                 edit_profile=lambda: done.append("edit"), change_password=lambda: done.append("password"),
                                 open_settings=lambda: done.append("settings"))
    return page, done


def press(control):
    handlers = click_handlers(control) if isinstance(control, ft.Container) else [control.on_click]
    for handler in handlers:
        handler(None)


def tab(page, label):
    return next(c for c in walk(page) if isinstance(c, ft.Container) and isinstance(c.content, ft.Text) and c.content.value == label
                and click_handlers(c))


def panel(page, label):
    return next(c for c in walk(page) if getattr(c, "data", None) == f"account-tab:{label}")


def test_the_header_names_the_account_and_its_buttons_open_the_dialogs():
    page, done = view()
    shown = words(page)
    assert "Ana Bautista" in shown and "#7" in shown and "October 22, 2026" in shown and "● Active" in shown
    for label in ("Change password", "Edit profile"):
        press(next(c for c in walk(page) if getattr(c, "text", None) == label))
    press(next(c for c in walk(page) if getattr(c, "text", None) == "Settings"))
    assert done == ["password", "edit", "settings"]


def test_overview_buttons_open_their_tabs_and_only_one_tab_shows():
    page, _ = view()
    assert panel(page, "Overview").visible and not panel(page, "Security").visible
    press(next(c for c in walk(panel(page, "Overview")) if getattr(c, "text", None) == "Manage"))
    assert panel(page, "Security").visible and not panel(page, "Overview").visible
    press(tab(page, "Access & permissions"))
    access = panel(page, "Access & permissions")
    assert access.visible and {"Dashboard", "Documents", "Settings", "Edit documents", "View documents"} <= set(words(access))


def test_the_profile_shows_the_phone_number_or_says_there_is_none_yet():
    page, _ = view()
    assert "No phone number yet" in words(page)
    page, _ = view(phone="0917 123 4567")
    assert "0917 123 4567 · Not verified yet" in words(page)
    page, _ = view(phone="0917 123 4567", phone_verified=True)
    assert "0917 123 4567 · Verified" in words(page)


def test_a_super_administrator_has_full_access_and_logs_in_with_google():
    page = build_my_account_view(DummyPage(), profile={**ME, "role": "Super Administrator"}, pages=["Users & Roles"],
                                 edit_profile=lambda: None, change_password=lambda: None)
    shown = words(page)
    assert "Super Administrator has full access to every module." in shown and "Continue with Google" in shown
    unverified = words(build_my_account_view(DummyPage(), profile={**ME, "email_verified": False}, pages=[],
                                             edit_profile=lambda: None, change_password=lambda: None))
    assert "Starts once your Gmail is verified" in unverified


def test_the_my_account_tour_points_at_the_header_and_the_tabs():
    from frontend.admin import system_help
    page, _ = view()
    tags = {getattr(c, "data", None) for c in walk(page)}
    targets = system_help.targets_for("My Account")
    assert set(targets) <= tags and len(targets) == len(system_help.tour_for("My Account"))
