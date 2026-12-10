"""Two-step login in My Account: turn it on with an authenticator app, or turn it off."""

import base64
import threading
import time

import flet as ft

from frontend.admin.document_details import IMAGE_TAKES_BASE64
from frontend.admin.registration import (
    _STATE, _Notice, _dialog_width, _field_style, _labelled, _primary_button, _section, _style_dialog, error_detail,
)
from frontend.admin.tracking_ui import TrackingWidgets


def login_needs_code(response):
    """True when POST /auth/login accepted the password and now wants the 6-digit code."""
    return response.status_code == 401 and response.headers.get("X-Two-Step") == "required"


def _code(field):
    return "".join((field.value or "").split())


def _open(page, dialog, title, body, actions, *, subtitle=None, icon=ft.Icons.SHIELD_OUTLINED, tall=False):
    """`tall` bodies scroll inside a fixed height, so the QR step fits short windows."""
    ui = TrackingWidgets(page)
    content = ft.Column(body, tight=True, spacing=14, scroll=ft.ScrollMode.AUTO)
    if tall:
        content.height = min(560, (page.height or 800) - 200)
    _style_dialog(dialog, ui, title, content, actions, min(520, _dialog_width(page, False)),
                  subtitle=subtitle, icon=icon, on_close=lambda: _close(page, dialog))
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


def _danger_button(text, icon, on_click):
    """_primary_button in red, for turning protection off."""
    button = _primary_button(text, icon, on_click)
    button.style.bgcolor = {_STATE.DISABLED: ft.Colors.BLUE_GREY_200, _STATE.DEFAULT: ft.Colors.RED_700}
    return button


def _code_box(ui, values):
    """The setup key or the recovery codes, in a tinted box that is easy to copy from."""
    return ft.Container(
        ft.Column(
            [ft.Text(value, size=15, weight=ft.FontWeight.W_600, font_family="Consolas", selectable=True, color=ui.heading_color()) for value in values],
            spacing=4,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=12,
        border_radius=8,
        bgcolor=ui.tone("#E8F1FD", "#1E2B38"),
        border=ft.border.all(1, ui.line_color()),
        alignment=ft.Alignment(0, 0),
    )


def open_turn_on_dialog(page, dialog, api, *, on_done):
    """Scan the QR, confirm one code, then show the recovery codes once.

    `api(method, path, **kwargs)` returns the JSON body or raises with the backend's detail.
    """
    ui = TrackingWidgets(page)
    cancel = ft.TextButton("Cancel", on_click=lambda _: _close(page, dialog))
    try:
        setup = api("POST", "/auth/two-step/setup")
    except Exception as exc:
        problem = _Notice()
        problem.value = error_detail(exc)[0]
        _open(page, dialog, "Turn on two-step login", [problem.box], [cancel])
        return

    code = ft.TextField(hint_text="123456", autofocus=True, max_length=6, input_filter=ft.NumbersOnlyInputFilter(), keyboard_type=ft.KeyboardType.NUMBER, **_field_style(ui))
    message = _Notice()

    def turn_on():
        value = _code(code)
        if len(value) != 6 or not value.isdigit():
            _show(page, message, "Enter the 6-digit code from your app.")
            return
        try:
            body = api("POST", "/auth/two-step/enable", json={"code": value})
        except Exception as exc:
            _show(page, message, error_detail(exc)[0])
            return
        _show_recovery_codes(page, dialog, body.get("recovery_codes") or [], on_done)

    _open(page, dialog, "Turn on two-step login", _setup_steps(ui, setup, code, message),
          [cancel, _primary_button("Turn on", ft.Icons.SHIELD_OUTLINED, lambda _: turn_on())],
          subtitle="Ask for a code from your phone each time you log in.", tall=True)


def _setup_steps(ui, setup, code, message):
    """Scan the QR (or type the key), then enter a code: the body of both setup dialogs."""
    image = (ft.Image(src_base64=setup["qr_png_base64"], width=180, height=180) if IMAGE_TAKES_BASE64
             else ft.Image(src=base64.b64decode(setup["qr_png_base64"]), width=180, height=180))
    return [
        _section(ui, ft.Icons.QR_CODE_SCANNER, "1 · Scan the QR code", [
            ui.hint("Scan this with an authenticator app such as Google Authenticator or Microsoft Authenticator."),
            ft.Row([ft.Container(image, padding=8, bgcolor=ft.Colors.WHITE, border_radius=8)], alignment=ft.MainAxisAlignment.CENTER),
            ui.hint("Can't scan? Type this key into the app:"),
            _code_box(ui, [setup["secret"]]),
        ]),
        _section(ui, ft.Icons.PIN_OUTLINED, "2 · Enter the code", [
            _labelled(ui, code, "6-digit code", ft.Icons.PIN_OUTLINED, required=True),
            ui.hint("The code the app shows for this account."),
        ]),
        message.box,
    ]


def _show_recovery_codes(page, dialog, codes, then):
    """The recovery codes, shown once; `then()` runs when they are saved."""
    ui = TrackingWidgets(page)

    def finish():
        _close(page, dialog)
        then()

    _open(page, dialog, "Save your recovery codes", [
        _section(ui, ft.Icons.VPN_KEY_OUTLINED, "Recovery codes", [
            ui.hint("Each code works once, in place of the 6-digit code, if you lose your phone. "
                    "Write them down or print them now: they will not be shown again."),
            _code_box(ui, codes),
        ]),
    ], [_primary_button("I saved them", ft.Icons.CHECK, lambda _: finish())],
        subtitle="Two-step login is now on.", icon=ft.Icons.VERIFIED_USER_OUTLINED)


def login_needs_setup(response):
    """True when POST /auth/login accepted a Super Admin's password but two-step must be set up first."""
    return response.status_code == 401 and response.headers.get("X-Two-Step") == "setup"


def open_required_setup_dialog(page, dialog, setup, *, send_code, on_done):
    """Set up two-step login at a Super Admin's login, before any session.

    `setup` is the login answer's detail (message, secret, qr_png_base64). `send_code(code)` logs in
    again with the code and returns the login payload, or a message to show. `on_done(payload)` runs
    once the recovery codes are saved.
    """
    ui = TrackingWidgets(page)
    code = ft.TextField(hint_text="123456", autofocus=True, max_length=6, input_filter=ft.NumbersOnlyInputFilter(), keyboard_type=ft.KeyboardType.NUMBER, **_field_style(ui))
    message = _Notice()

    def confirm():
        value = _code(code)
        if len(value) != 6 or not value.isdigit():
            _show(page, message, "Enter the 6-digit code from your app.")
            return
        result = send_code(value)
        if not isinstance(result, dict):
            _show(page, message, result)
            return
        _show_recovery_codes(page, dialog, result.get("recovery_codes") or [], lambda: on_done(result))

    code.on_submit = lambda _: confirm()
    _open(page, dialog, "Set up two-step login", _setup_steps(ui, setup, code, message), [
        ft.TextButton("Cancel", on_click=lambda _: _close(page, dialog)),
        _primary_button("Turn on and log in", ft.Icons.SHIELD_OUTLINED, lambda _: confirm()),
    ], subtitle=setup.get("message") or "Super Admin accounts must use two-step login.", tall=True)


def open_turn_off_dialog(page, dialog, api, *, on_done):
    ui = TrackingWidgets(page)
    field_style = _field_style(ui)
    password = ft.TextField(hint_text="Your password", password=True, can_reveal_password=True, autofocus=True, **field_style)
    code = ft.TextField(hint_text="123456 or a recovery code", **field_style)
    message = _Notice()

    def turn_off():
        if not password.value or not _code(code):
            _show(page, message, "Enter your password and a code.")
            return
        try:
            api("POST", "/auth/two-step/disable", json={"password": password.value, "code": _code(code)})
        except Exception as exc:
            _show(page, message, error_detail(exc)[0])
            return
        _close(page, dialog)
        on_done()

    _open(page, dialog, "Turn off two-step login", [
        _section(ui, ft.Icons.LOCK_OUTLINE, "Confirm it's you", [
            _labelled(ui, password, "Password", ft.Icons.KEY, required=True),
            _labelled(ui, code, "6-digit code or recovery code", ft.Icons.PIN_OUTLINED, required=True),
        ]),
        message.box,
    ], [
        ft.TextButton("Cancel", on_click=lambda _: _close(page, dialog)),
        _danger_button("Turn off", ft.Icons.REMOVE_MODERATOR_OUTLINED, lambda _: turn_off()),
    ], subtitle="You will log in with your password alone.", icon=ft.Icons.REMOVE_MODERATOR_OUTLINED)


def two_step_row(page, dialog, api, account, *, on_changed, label_color=None):
    """The My Account security row: on or off, and the button to change it."""
    enabled = bool(account.get("two_step_enabled"))
    if enabled:
        left = account.get("two_step_recovery_codes_left") or 0
        status = f"On · {left} recovery code{'' if left == 1 else 's'} left"
        button = ft.OutlinedButton("Turn off", icon=ft.Icons.REMOVE_MODERATOR_OUTLINED,
                                   on_click=lambda _: open_turn_off_dialog(page, dialog, api, on_done=on_changed))
    else:
        status = "Off"
        button = ft.OutlinedButton("Turn on", icon=ft.Icons.SHIELD_OUTLINED,
                                   on_click=lambda _: open_turn_on_dialog(page, dialog, api, on_done=on_changed))
    return ft.Row([
        ft.Text("Two-step login", size=12, color=label_color, width=120),
        ft.Text(status, size=13, weight=ft.FontWeight.W_500,
                color=ft.Colors.GREEN_700 if enabled else None),
        button,
    ], spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def login_needs_google(response):
    """True when the login offers Continue with Google: first (X-Two-Step: google), or after a code
    (X-Two-Step: required, with a Google link)."""
    if response.status_code != 401 or response.headers.get("X-Two-Step") not in {"google", "required"}:
        return False
    try:
        detail = response.json().get("detail")
    except ValueError:
        return False
    return isinstance(detail, dict) and bool(detail.get("google_url"))


def open_second_step_dialog(page, dialog, step, *, code_first, send_code, check_google, on_done, poll_seconds=2, wait_minutes=10):
    """The second login step with Continue with Google. With the authenticator on (`code_first`) the code
    comes first and Google is the other way in; otherwise Continue with Google is the way in.

    `step` is the login answer's detail (message, google_url, ticket). `send_code(code)` logs in with a
    code; `check_google(ticket)` asks whether Google has confirmed. Both return the login payload, or a
    message to show (check_google returns None while still waiting). `on_done(payload)` opens the workspace.
    """
    ui = TrackingWidgets(page)
    message = _Notice()
    waiting = ft.Text("", size=13, color=ui.muted_color())
    stop = threading.Event()
    polling = []

    def close():
        stop.set()
        _close(page, dialog)

    def done(payload):
        close()
        on_done(payload)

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

    google_button = (ft.TextButton("Continue with Google instead", icon=ft.Icons.LOGIN, on_click=continue_with_google) if code_first
                     else _primary_button("Continue with Google", ft.Icons.LOGIN, continue_with_google))
    body, actions = [], [ft.TextButton("Cancel", on_click=lambda _: close())]
    if code_first:
        code = ft.TextField(hint_text="123456 or a recovery code", autofocus=True, **_field_style(ui))

        def log_in(_=None):
            value = _code(code)
            if not value:
                _show(page, message, "Enter the 6-digit code from your authenticator app.")
                return
            result = send_code(value)
            if isinstance(result, dict):
                return done(result)
            _show(page, message, result)

        code.on_submit = log_in
        body.append(_section(ui, ft.Icons.PIN_OUTLINED, "Code from your authenticator app", [
            _labelled(ui, code, "6-digit code or recovery code", ft.Icons.PIN_OUTLINED, required=True),
            ui.hint("Open your authenticator app and type the code it shows for LGU Tolosa."),
        ]))
        actions.append(_primary_button("Log in", ft.Icons.LOGIN, log_in))
    body.append(_section(ui, ft.Icons.ACCOUNT_CIRCLE_OUTLINED, "Or use Google" if code_first else "Continue with Google", [
        ui.hint("Sign in to the Google account for the email on your staff account. No code is needed."),
        google_button,
        waiting,
    ]))
    body.append(message.box)
    _open(page, dialog, "Confirm it's you", body, actions,
          subtitle="Your password is right. One more step to log in.", icon=ft.Icons.VERIFIED_USER_OUTLINED)
