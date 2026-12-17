import frontend.admin.app  # noqa: F401  (Flet shims)
import flet as ft

from frontend.admin.system_help import click_handlers, walk as walk_controls
from frontend.admin.users_roles import build_users_roles_table, phone_check_dialog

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
    assert calls == [("maria", "verify"), ("jose", "unverified")] * 2


def test_the_dialog_links_to_call_and_text_and_records_what_they_said():
    results = []
    dialog = phone_check_dialog(USERS[0], results.append, lambda: results.append("closed"))
    links = {c.text: c.url for c in walk(dialog.content) if isinstance(c, ft.OutlinedButton)}
    assert links == {"Call": "tel:09171234567", "Text": "sms:09171234567"}
    for action in dialog.actions:
        action.on_click(None)
    assert results == ["wrong_number", "closed", "verified"]
