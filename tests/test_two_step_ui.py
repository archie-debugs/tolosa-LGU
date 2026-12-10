import base64

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
import flet as ft

from frontend.admin.two_step import login_needs_code, open_turn_off_dialog, open_turn_on_dialog, two_step_row
from tests.test_account_menu_ui import DummyPage, find, texts, walk

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\nfake").decode("ascii")


class Api:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path, kwargs))
        if path in self.fail:
            raise Exception(self.fail[path])
        if path == "/auth/two-step/setup":
            return {"secret": "ABCDEFGHIJKLMNOP", "uri": "otpauth://totp/x", "qr_png_base64": PNG}
        if path == "/auth/two-step/enable":
            return {"recovery_codes": ["aaaaa-11111", "bbbbb-22222"]}
        return {"two_step_enabled": False}


def press(dialog, label):
    button = next(b for b in walk(dialog) if label in texts(b) or getattr(b, "text", None) == label)
    button.on_click(None)


def test_turning_on_shows_the_qr_then_the_recovery_codes():
    page, dialog, api, done = DummyPage(), ft.AlertDialog(), Api(), []
    open_turn_on_dialog(page, dialog, api, on_done=lambda: done.append(True))

    assert dialog.open is True
    assert find(dialog.content, ft.Image)
    assert "ABCDEFGHIJKLMNOP" in " ".join(texts(dialog))
    code = find(dialog.content, ft.TextField)[0]
    # Authenticator apps show "123 456"; a length limit would count the space, so the press checks for 6 digits instead
    assert code.input_filter.regex_string == r"[0-9 ]" and code.max_length is None
    code.value = " 123 456 "
    press(dialog, "Turn on")

    assert api.calls[-1] == ("POST", "/auth/two-step/enable", {"json": {"code": "123456"}})
    shown = " ".join(texts(dialog))
    assert "aaaaa-11111" in shown and "bbbbb-22222" in shown
    assert done == []
    press(dialog, "I saved them")
    assert dialog.open is False
    assert done == [True]


def test_turning_on_checks_the_code_and_shows_the_backend_reason():
    page, dialog = DummyPage(), ft.AlertDialog()
    api = Api(fail={"/auth/two-step/enable": "That code is not right."})
    open_turn_on_dialog(page, dialog, api, on_done=lambda: None)

    press(dialog, "Turn on")
    assert "Enter the 6-digit code from your app." in texts(dialog)
    assert [c[1] for c in api.calls] == ["/auth/two-step/setup"]

    find(dialog.content, ft.TextField)[0].value = "654321"
    press(dialog, "Turn on")
    assert "That code is not right." in texts(dialog)
    assert dialog.open is True


def test_setup_failure_is_explained():
    page, dialog = DummyPage(), ft.AlertDialog()
    open_turn_on_dialog(page, dialog, Api(fail={"/auth/two-step/setup": "Two-step login is available to Super Admins."}), on_done=lambda: None)
    assert "Two-step login is available to Super Admins." in texts(dialog)
    assert not find(dialog.content, ft.Image)


def test_turning_off_needs_the_password_and_a_code():
    page, dialog, api, done = DummyPage(), ft.AlertDialog(), Api(), []
    open_turn_off_dialog(page, dialog, api, on_done=lambda: done.append(True))
    password, code = find(dialog.content, ft.TextField)

    press(dialog, "Turn off")
    assert "Enter your password and a code." in texts(dialog)
    assert api.calls == []

    password.value, code.value = "pw123", "123456"
    press(dialog, "Turn off")
    assert api.calls == [("POST", "/auth/two-step/disable", {"json": {"password": "pw123", "code": "123456"}})]
    assert dialog.open is False
    assert done == [True]


def test_the_security_row_says_whether_it_is_on():
    page, dialog = DummyPage(), ft.AlertDialog()
    off = two_step_row(page, dialog, Api(), {"two_step_enabled": False}, on_changed=lambda: None)
    assert "Off" in texts(off) and "Turn on" in " ".join(texts(off) + [getattr(b, "text", "") or "" for b in walk(off)])

    on = two_step_row(page, dialog, Api(), {"two_step_enabled": True, "two_step_recovery_codes_left": 3}, on_changed=lambda: None)
    assert "On · 3 recovery codes left" in texts(on)


class Response:
    def __init__(self, status, headers):
        self.status_code, self.headers = status, headers


def test_login_knows_when_the_backend_asks_for_a_code():
    assert login_needs_code(Response(401, {"X-Two-Step": "required"}))
    assert not login_needs_code(Response(401, {}))
    assert not login_needs_code(Response(200, {}))


def test_a_super_admin_without_two_step_sets_it_up_at_login():
    from frontend.admin.two_step import login_needs_setup, open_required_setup_dialog

    class Res:
        status_code, headers = 401, {"X-Two-Step": "setup"}

    assert login_needs_setup(Res()) and not login_needs_code(Res())
    page, dialog, sent, done = DummyPage(), ft.AlertDialog(), [], []
    answers = ["That code is not right.", {"access_token": "t", "recovery_codes": ["ccccc-33333"]}]
    setup = {"message": "Super Admin accounts must use two-step login.", "secret": "ABCDEFGHIJKLMNOP", "qr_png_base64": PNG}
    open_required_setup_dialog(page, dialog, setup, send_code=lambda code: sent.append(code) or answers.pop(0), on_done=done.append)

    assert "ABCDEFGHIJKLMNOP" in " ".join(texts(dialog)) and find(dialog.content, ft.Image)
    box = find(dialog.content, ft.TextField)[0]
    assert box.input_filter.regex_string == r"[0-9 ]" and box.max_length is None
    box.value = "111 111"
    press(dialog, "Turn on and log in")
    assert "That code is not right." in texts(dialog) and done == []
    press(dialog, "Turn on and log in")
    assert "ccccc-33333" in " ".join(texts(dialog))
    press(dialog, "I saved them")
    assert sent == ["111111", "111111"] and done == [{"access_token": "t", "recovery_codes": ["ccccc-33333"]}]


def test_reset_two_step_is_offered_only_for_accounts_using_it_and_to_those_allowed():
    from frontend.admin.users_roles import _user_actions_menu

    def labels(user, reset):
        menu = _user_actions_menu(user, None, None, None, None, reset_two_step=reset)
        return [item.content.value for item in menu.items]

    assert "Reset Two-Step" in labels({"two_step_enabled": True}, lambda user: None)
    assert "Reset Two-Step" not in labels({"two_step_enabled": False}, lambda user: None)
    assert "Reset Two-Step" not in labels({"two_step_enabled": True}, None)


class Answer:
    def __init__(self, header, detail):
        self.status_code, self.headers, self.detail = 401, {"X-Two-Step": header}, detail

    def json(self):
        return {"detail": self.detail}


GOOGLE_STEP = {"message": "Confirm it's you", "google_url": "https://accounts.google.com/o/oauth2/v2/auth?x", "ticket": "t1"}


def test_google_is_offered_first_or_after_the_code():
    from frontend.admin.two_step import login_needs_google

    assert login_needs_google(Answer("google", GOOGLE_STEP))
    assert login_needs_google(Answer("required", GOOGLE_STEP)) and login_needs_code(Answer("required", GOOGLE_STEP))
    assert not login_needs_google(Answer("required", "Enter the 6-digit code from your authenticator app."))


def test_continue_with_google_opens_google_and_logs_in_once_it_confirms():
    import threading

    from frontend.admin.two_step import open_second_step_dialog

    page, dialog, opened = DummyPage(), ft.AlertDialog(), []
    page.launch_url = opened.append
    answers = [None, None, {"access_token": "t"}]
    payloads = []
    open_second_step_dialog(page, dialog, GOOGLE_STEP, code_first=False, send_code=None,
                            check_google=lambda ticket: answers.pop(0), poll_seconds=0.01, on_done=payloads.append)

    assert not find(dialog.content, ft.TextField)  # no code box without the authenticator
    press(dialog, "Continue with Google")
    for _ in range(200):
        if dialog.open is False:
            break
        threading.Event().wait(0.01)
    assert dialog.open is False and payloads == []  # the workspace waits until the browser has closed the dialog
    dialog.on_dismiss(None)
    dialog.on_dismiss(None)
    assert opened == [GOOGLE_STEP["google_url"]] and payloads == [{"access_token": "t"}]


def test_with_the_authenticator_the_code_comes_first():
    from frontend.admin.two_step import open_second_step_dialog

    page, dialog, sent, payloads = DummyPage(), ft.AlertDialog(), [], []
    open_second_step_dialog(page, dialog, GOOGLE_STEP, code_first=True, check_google=lambda ticket: None,
                            send_code=lambda code: sent.append(code) or {"access_token": "t"}, on_done=payloads.append)

    assert "Continue with Google instead" in [getattr(b, "text", None) for b in walk(dialog)]
    find(dialog.content, ft.TextField)[0].value = " 123 456 "
    press(dialog, "Log in")
    assert sent == ["123456"] and payloads == [{"access_token": "t"}]
