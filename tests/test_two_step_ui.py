import threading

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
import flet as ft

from frontend.admin.two_step import login_needs_google, open_second_step_dialog, open_verify_gmail_dialog
from tests.test_account_menu_ui import DummyPage, find, texts, walk


def press(dialog, label):
    button = next(b for b in walk(dialog) if label in texts(b) or getattr(b, "text", None) == label)
    button.on_click(None)


def wait_until(condition):
    for _ in range(300):
        if condition():
            return True
        threading.Event().wait(0.01)
    return False


class Answer:
    def __init__(self, header, detail):
        self.status_code, self.headers, self.detail = 401, {"X-Two-Step": header}, detail

    def json(self):
        return {"detail": self.detail}


GOOGLE_STEP = {"message": "Confirm it's you", "google_url": "https://accounts.google.com/o/oauth2/v2/auth?x", "ticket": "t1"}


def test_the_login_knows_when_google_is_asked_for():
    assert login_needs_google(Answer("google", GOOGLE_STEP))
    assert not login_needs_google(Answer("required", GOOGLE_STEP))  # the authenticator's old answer
    assert not login_needs_google(Answer("google", "no link"))


def test_continue_with_google_opens_google_and_logs_in_once_it_confirms():
    page, dialog, opened = DummyPage(), ft.AlertDialog(), []
    page.launch_url = opened.append
    answers = [None, None, {"access_token": "t"}]
    payloads = []
    open_second_step_dialog(page, dialog, GOOGLE_STEP, check_google=lambda ticket: answers.pop(0), poll_seconds=0.01,
                            on_done=payloads.append)

    assert not find(dialog.content, ft.TextField)  # no code box
    press(dialog, "Continue with Google")
    assert wait_until(lambda: dialog.open is False)
    assert payloads == []  # the workspace waits until the browser has closed the dialog
    dialog.on_dismiss(None)
    dialog.on_dismiss(None)
    assert opened == [GOOGLE_STEP["google_url"]] and payloads == [{"access_token": "t"}]


class Api:
    """The main backend for a login that must verify its Gmail; Google confirms on the `confirm_after`-th check."""

    def __init__(self, account, confirm_after=2, fail=None):
        self.account, self.calls, self.checks, self.confirm_after, self.fail = dict(account), [], 0, confirm_after, fail or {}

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path in self.fail:
            raise Exception(self.fail[path])
        if (method, path) == ("PUT", "/auth/me"):
            self.account.update(kwargs["json"], email_temporary=False)
            return self.account
        if path == "/auth/me/email/google":
            return {"url": "https://accounts.google.com/verify"}
        self.checks += 1
        if self.checks >= self.confirm_after:
            raise Exception("Session is no longer active")  # verifying signed the login out
        return {**self.account, "email_verified": False}


def test_a_gmail_on_file_is_verified_then_the_login_is_signed_out():
    page, dialog, opened, events = DummyPage(), ft.AlertDialog(), [], []
    page.launch_url = opened.append
    api = Api({"full_name": "Clerk", "email": "clerk@gmail.com", "email_verified": False})
    open_verify_gmail_dialog(page, dialog, api, api.account, on_verified=lambda: events.append("verified"),
                             on_log_out=lambda: events.append("out"), poll_seconds=0.01)

    assert dialog.open is True and dialog.modal is True
    assert "clerk@gmail.com" in texts(dialog)
    press(dialog, "Verify with Google")
    assert opened == ["https://accounts.google.com/verify"]
    assert wait_until(lambda: events)
    assert events == ["verified"] and dialog.open is False
    assert ("PUT", "/auth/me") not in [(m, p) for m, p, _ in api.calls]


def test_without_a_gmail_it_is_typed_and_saved_first():
    page, dialog, events = DummyPage(), ft.AlertDialog(), []
    page.launch_url = lambda url: None
    api = Api({"full_name": "Manny", "email": "manny@sample.com", "email_temporary": True}, confirm_after=99)
    open_verify_gmail_dialog(page, dialog, api, api.account, on_verified=lambda: events.append("verified"),
                             on_log_out=lambda: events.append("out"), poll_seconds=0.01)

    press(dialog, "Verify with Google")
    assert "Type your Gmail first." in texts(dialog) and api.calls == []
    find(dialog.content, ft.TextField)[0].value = " manny@gmail.com "
    press(dialog, "Verify with Google")
    assert api.calls[0] == ("PUT", "/auth/me", {"json": {"full_name": "Manny", "email": "manny@gmail.com"}})
    assert api.calls[1][:2] == ("POST", "/auth/me/email/google")

    press(dialog, "Log out")
    assert events == ["out"] and dialog.open is False


def test_the_backend_reason_is_shown():
    page, dialog = DummyPage(), ft.AlertDialog()
    api = Api({"full_name": "Clerk", "email": "clerk@gmail.com"},
              fail={"/auth/me/email/google": "Verifying with Google isn't set up on this server yet."})
    open_verify_gmail_dialog(page, dialog, api, api.account, on_verified=lambda: None, on_log_out=lambda: None)
    press(dialog, "Verify with Google")
    assert "Verifying with Google isn't set up on this server yet." in texts(dialog) and dialog.open is True


def test_users_and_roles_no_longer_offers_reset_two_step():
    from frontend.admin.users_roles import _user_actions_menu

    menu = _user_actions_menu({"two_step_enabled": True}, None, None, None, None)
    assert "Reset Two-Step" not in [item.content.value for item in menu.items]
