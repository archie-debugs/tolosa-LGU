import frontend.admin.app  # noqa: F401  (Flet shims)
import flet as ft

from frontend.admin.system_help import click_handlers, walk as walk_controls
from frontend.admin.users_roles import build_users_roles_table, login_history_dialog, menu_labels, _user_actions_menu

USERS = [
    {"id": 1, "full_name": "Maria", "username": "maria", "phone": "0917 123 4567", "phone_verified": False},
    {"id": 2, "full_name": "Jose", "username": "jose", "phone": "0918 555 0101", "phone_verified": True},
    {"id": 3, "full_name": "Ana", "username": "ana", "phone": None},
]


def walk(root):
    """walk_controls, also through a DataTable's headings and cells."""
    for control in walk_controls(root):
        yield control
        if isinstance(control, ft.DataTable):
            for part in [c.label for c in control.columns] + [cell.content for row in control.rows for cell in row.cells]:
                yield from walk(part)


def texts(control):
    return [c.value for c in walk(control) if isinstance(c, ft.Text)]


def buttons(control):
    return {c.text: c for c in walk(control) if isinstance(c, ft.TextButton)}


def table(**kwargs):
    noop = lambda _u: None  # noqa: E731
    return build_users_roles_table(USERS, noop, noop, noop, noop, **kwargs)


def test_the_table_shows_each_number_and_whether_it_is_verified():
    shown = texts(table())
    assert {"Phone", "Phone check", "0917 123 4567", "Not verified", "Verified", "No number"} <= set(shown)
    assert not {"Verify", "Undo"} & set(buttons(table()))  # only Super Administrators get the buttons


def test_a_super_admin_gets_verify_for_unchecked_numbers_and_undo_for_verified_ones():
    calls = []
    for phone in (False, True):
        found = buttons(table(phone=phone, phone_check=lambda user, action: calls.append((user["username"], action))))
        for button in found.values():
            for handler in click_handlers(button) or [button.on_click]:
                handler(None)
    assert calls == [("maria", "verified"), ("jose", "unverified")] * 2



def test_a_super_admin_has_login_history_in_the_actions_menu():
    noop = lambda _u: None  # noqa: E731
    assert "Login History" not in menu_labels(_user_actions_menu(USERS[0], noop, noop, noop, noop))
    opened = []
    menu = _user_actions_menu(USERS[0], noop, noop, noop, noop, login_history=opened.append)
    next(item for item in menu.items if item.content and "Login History" in texts(item.content)).on_click(None)
    assert opened == [USERS[0]]


def test_the_actions_menu_has_icons_groups_and_a_red_delete():
    noop = lambda _u: None  # noqa: E731
    menu = _user_actions_menu({**USERS[0], "locked": True, "two_step_enabled": True}, noop, noop, noop, noop,
                              unlock_user=noop, reset_two_step=noop, login_history=noop)
    shown = [item.content and menu_labels(ft.PopupMenuButton(items=[item]))[0] for item in menu.items]
    # Dividers (None) split viewing, sign-in fixes and Delete.
    assert shown == ["View", "Edit", None, "Reset Password", "Unlock Login", "Reset Two-Step", "Login History", None, "Delete"]
    assert all(isinstance(item.content.controls[0], ft.Icon) for item in menu.items if item.content)
    delete = menu.items[-1].content.controls
    assert delete[0].color == delete[1].color == ft.Colors.RED_600


def test_the_login_history_dialog_shows_more_a_page_at_a_time():
    entry = {"at": "2026-12-17T01:00:00+00:00", "result": "Signed in", "device": "Chrome on Windows", "ip": "100.1.2.3"}
    asked = []

    def load(offset):
        asked.append(offset)
        return {"items": [entry] * 2, "more": offset == 0}

    class Page:
        width = 1280
        theme_mode = ft.ThemeMode.LIGHT
    dialog = login_history_dialog(Page(), USERS[0], load, lambda: None)
    more = next(c for c in walk(dialog.content) if isinstance(c, ft.TextButton) and c.text == "Show more")
    assert more.visible and texts(dialog.content).count("Chrome on Windows · 100.1.2.3") == 2
    more.on_click(None)
    assert asked == [0, 2] and not more.visible and texts(dialog.content).count("Chrome on Windows · 100.1.2.3") == 4
