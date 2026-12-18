"""The login's Google steps: Verify your Gmail (an account whose Gmail isn't verified yet), then
Continue with Google at every later login."""

import threading
import time

import flet as ft

from frontend.admin.registration import (
    _Notice, _dialog_width, _field_style, _labelled, _primary_button, _section, _style_dialog, error_detail,
)
from frontend.admin.tracking_ui import TrackingWidgets


def _open(page, dialog, title, body, actions, *, subtitle=None, icon=ft.Icons.SHIELD_OUTLINED, on_close=None):
    ui = TrackingWidgets(page)
    content = ft.Column(body, tight=True, spacing=14, scroll=ft.ScrollMode.AUTO)
    _style_dialog(dialog, ui, title, content, actions, min(520, _dialog_width(page, False)),
                  subtitle=subtitle, icon=icon, on_close=on_close or (lambda: _close(page, dialog)))
    if dialog not in page.overlay:
        page.overlay.append(dialog)
    dialog.open = True
    page.update()


def _close(page, dialog):
    dialog.open = False
    page.update()


def _show(page, message, text):
    message.value = text
    page.update()


def login_needs_google(response):
    """True when POST /auth/login accepted the password and asks for Continue with Google (X-Two-Step: google)."""
    if response.status_code != 401 or response.headers.get("X-Two-Step") != "google":
        return False
    try:
        detail = response.json().get("detail")
    except ValueError:
        return False
    return isinstance(detail, dict) and bool(detail.get("google_url"))


def open_second_step_dialog(page, dialog, step, *, check_google, on_done, poll_seconds=2, wait_minutes=10):
    """The second login step: Continue with Google.

    `step` is the login answer's detail (message, google_url, ticket). `check_google(ticket)` asks whether
    Google has confirmed: the login payload, a message to show, or None while still waiting.
    `on_done(payload)` opens the workspace.
    """
    ui = TrackingWidgets(page)
    message = _Notice()
    waiting = ft.Text("", size=13, color=ui.muted_color())
    stop = threading.Event()
    polling = []

    def close():
        stop.set()
        _close(page, dialog)

    def done_after_close(payload):
        """Google usually confirms while this tab is in the background, where the browser holds the
        dialog's close until the tab is back; drawing the workspace before that leaves the dialog
        stuck on top. So the workspace opens once the dialog reports it is gone."""
        opened = []

        def dismissed(_=None):
            if not opened:
                opened.append(True)
                on_done(payload)

        dialog.on_dismiss = dismissed
        close()

    def poll():
        deadline = time.monotonic() + wait_minutes * 60
        while not stop.wait(poll_seconds):
            result = check_google(step["ticket"])
            if isinstance(result, dict):
                return done_after_close(result)
            if isinstance(result, str) or time.monotonic() > deadline:
                stop.set()
                waiting.value = ""
                return _show(page, message, result if isinstance(result, str) else "Google sign-in took too long. Close this and log in again.")

    def continue_with_google(_=None):
        page.launch_url(step["google_url"])
        waiting.value = "Finish signing in with Google in the new tab. This window continues by itself."
        page.update()
        if not polling:
            polling.append(threading.Thread(target=poll, daemon=True))
            polling[0].start()

    _open(page, dialog, "Confirm it's you", [
        _section(ui, ft.Icons.ACCOUNT_CIRCLE_OUTLINED, "Continue with Google", [
            ui.hint("Sign in to the Google account for the email on your account. No code is needed."),
            _primary_button("Continue with Google", ft.Icons.LOGIN, continue_with_google),
            waiting,
        ]),
        message.box,
    ], [ft.TextButton("Cancel", on_click=lambda _: close())],
        subtitle="Your password is right. One more step to log in.", icon=ft.Icons.VERIFIED_USER_OUTLINED, on_close=close)


def _needs_new_email(account):
    return not account.get("email") or bool(account.get("email_temporary"))


def open_verify_gmail_dialog(page, dialog, api, account, *, on_verified, on_log_out, poll_seconds=3, wait_minutes=15):
    """After the password of an account whose Gmail isn't verified: nothing else opens until it is.

    `api(method, path, **kwargs)` calls the main backend with this login's token (JSON body, or raises with
    the backend's detail). `account` is GET /auth/me. Without a usable email the person types their Gmail
    first. Once Google confirms, the backend signs the login out and `on_verified()` runs, for the next
    login with Continue with Google; `on_log_out()` ends it without verifying.
    """
    ui = TrackingWidgets(page)
    message = _Notice()
    waiting = ft.Text("", size=13, color=ui.muted_color())
    stop = threading.Event()
    polling = []
    state = {"account": account}
    email = ft.TextField(hint_text="yourname@gmail.com", value="" if _needs_new_email(account) else account.get("email"),
                         keyboard_type=ft.KeyboardType.EMAIL, **_field_style(ui))
    shown_email = ft.Text(account.get("email") or "", size=14, weight=ft.FontWeight.W_600, selectable=True)
    email_part = ft.Column([
        _labelled(ui, email, "Your Gmail", ft.Icons.ALTERNATE_EMAIL, required=True),
        ui.hint("The Gmail or Google account you use. It will be checked by signing in to it."),
    ], spacing=6, tight=True, visible=_needs_new_email(account))
    shown_part = ft.Column([ui.hint("Your Gmail:"), shown_email], spacing=2, tight=True, visible=not _needs_new_email(account))

    def finish(then):
        if stop.is_set():
            return
        stop.set()
        _close(page, dialog)
        then()

    def poll():
        deadline = time.monotonic() + wait_minutes * 60
        while not stop.wait(poll_seconds):
            try:
                verified = api("GET", "/auth/me").get("email_verified")
            except Exception:
                verified = True  # verifying signed this login out
            if verified:
                return finish(on_verified)
            if time.monotonic() > deadline:
                waiting.value = ""
                polling.clear()
                return _show(page, message, "Google sign-in took too long. Press Verify with Google again.")

    def save_email():
        """The typed Gmail, saved to the account first when it isn't the one on file."""
        value = (email.value or "").strip()
        if not value:
            raise ValueError("Type your Gmail first.")
        if value == state["account"].get("email"):
            return
        current = state["account"]
        state["account"] = api("PUT", "/auth/me", json={"full_name": current.get("full_name") or current.get("username"), "email": value})
        shown_email.value = value

    def verify(_=None):
        message.value = ""
        try:
            if email_part.visible:
                save_email()
            url = api("POST", "/auth/me/email/google")["url"]
        except Exception as exc:
            return _show(page, message, str(exc) if isinstance(exc, ValueError) else error_detail(exc)[0])
        page.launch_url(url)
        waiting.value = "Finish signing in with Google in the new tab. This window continues by itself."
        page.update()
        if not polling:
            polling.append(threading.Thread(target=poll, daemon=True))
            polling[0].start()

    email.on_submit = verify
    _open(page, dialog, "Verify your Gmail first", [
        _section(ui, ft.Icons.MARK_EMAIL_READ_OUTLINED, "Verify with Google", [
            ui.hint("Before you can use the system, confirm your Gmail once by signing in to it with Google. "
                    "You will then be logged out: log in again, and after your password you will continue with Google."),
            email_part,
            shown_part,
            _primary_button("Verify with Google", ft.Icons.VERIFIED_USER_OUTLINED, verify),
            waiting,
        ]),
        message.box,
    ], [ft.TextButton("Log out", on_click=lambda _: finish(on_log_out))],
        subtitle="Your password is right. One more thing before you start.", icon=ft.Icons.MARK_EMAIL_READ_OUTLINED,
        on_close=lambda: finish(on_log_out))
