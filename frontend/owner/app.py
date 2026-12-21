"""The System Owner app (#206): its own sign-in, on its own port, never behind the public Funnel.

Every request to the backend carries OWNER_CONSOLE_KEY (X-Owner-Console), which only programs on this PC
know: that is what lets an owner sign in at all, so a password and Gmail alone are useless from outside.
It listens on 127.0.0.1 unless OWNER_FRONTEND_HOST says otherwise (e.g. this PC's Tailscale address).
The owner screens come in #210; for now a signed-in owner sees who they are and can log out.
"""
import os
import sys
from pathlib import Path

import flet as ft
import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

if not hasattr(ft, "Colors"):
    ft.Colors = ft.colors
if not hasattr(ft, "Icons"):
    ft.Icons = ft.icons

if not hasattr(ft, "Button"):  # the shared dialogs' module expects it (the staff app sets a fuller one)
    ft.Button = ft.FilledButton
from frontend.admin.two_step import login_needs_google, open_second_step_dialog, open_verify_gmail_dialog  # noqa: E402

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8001").rstrip("/")
OWNER_KEY = os.getenv("OWNER_CONSOLE_KEY", "").strip()
RED = "#b3261e"


def detail_of(response, default):
    try:
        detail = response.json().get("detail", default)
    except ValueError:
        return default
    return detail.get("message", default) if isinstance(detail, dict) else detail


def main(page: ft.Page):
    page.title = "System Owner · SB Tolosa"
    page.padding = 0
    page.bgcolor = "#f3eded"
    session = {}  # kept in memory only: reloading the page signs the owner out

    def call(method, path, **kwargs):
        headers = {"X-Owner-Console": OWNER_KEY}
        if session.get("access_token"):
            headers["Authorization"] = f"Bearer {session['access_token']}"
        return requests.request(method, f"{BACKEND_URL}{path}", headers=headers, timeout=15, **kwargs)

    def api(method, path, **kwargs):
        """For the shared Gmail dialog: raises with the backend's message."""
        response = call(method, path, **kwargs)
        if response.status_code >= 400:
            raise Exception(detail_of(response, response.text))
        return response.json() if response.content else {}

    def show(view):
        page.controls[:] = [view]
        page.update()

    def log_out(_=None, notice=""):
        if session.get("access_token"):
            try:
                call("POST", "/auth/logout")
            except requests.RequestException:
                pass
        session.clear()
        show_login(notice)

    def signed_in(payload):
        session.update(payload)
        me = api("GET", "/auth/me")
        show(ft.Container(ft.Column([
            ft.Icon(ft.Icons.SHIELD_OUTLINED, size=44, color=RED),
            ft.Text(f"Signed in as {me.get('full_name') or me.get('username')}", size=22, weight=ft.FontWeight.BOLD),
            ft.Text(f"{me.get('role')} · every Administrator was told you signed in.", color=ft.Colors.GREY_700),
            ft.Text("The owner screens (status, Administrators, backups, settings, owner log) come next.", color=ft.Colors.GREY_700),
            ft.OutlinedButton("Log out", icon=ft.Icons.LOGOUT, on_click=log_out),
        ], spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True),
            alignment=ft.alignment.center, expand=True))

    def verify_gmail(payload):
        """No owner screens until the Gmail is verified; verifying signs the owner out, then they log in with Google."""
        session.update(payload)
        try:
            account = api("GET", "/auth/me")
        except Exception as ex:
            return log_out(notice=str(ex))
        open_verify_gmail_dialog(page, ft.AlertDialog(), api, account,
                                 on_verified=lambda: log_out(notice="Your Gmail is verified. Log in again, then continue with Google."),
                                 on_log_out=log_out)

    def show_login(notice=""):
        username = ft.TextField(label="Owner username", autofocus=True)
        password = ft.TextField(label="Password", password=True, can_reveal_password=True)
        message = ft.Text(notice, size=12, color=ft.Colors.GREEN_700 if notice else RED)
        device = {"device": getattr(page, "client_user_agent", None) or "", "ip": getattr(page, "client_ip", None) or ""}

        def fail(text):
            message.value, message.color = text, RED
            page.update()

        def sign_in(_=None):
            if not OWNER_KEY:
                return fail("OWNER_CONSOLE_KEY isn't set in .env on this PC, so owners can't sign in.")
            if not (username.value or "").strip() or not password.value:
                return fail("Fill in both fields.")
            try:
                res = call("POST", "/auth/login", data={"username": username.value.strip(), "password": password.value, **device})
            except requests.RequestException as ex:
                return fail(f"Can't reach the backend: {ex}")
            if login_needs_google(res):
                def check_google(ticket):
                    try:
                        answer = call("POST", "/auth/login/google", json={"ticket": ticket, **device})
                    except requests.RequestException:
                        return None
                    if answer.status_code == 409:
                        return None
                    return answer.json() if answer.status_code == 200 else detail_of(answer, "Log in again.")
                return open_second_step_dialog(page, ft.AlertDialog(), res.json()["detail"], check_google=check_google, on_done=signed_in)
            if res.status_code != 200:
                return fail(detail_of(res, "Invalid credentials."))
            payload = res.json()
            verify_gmail(payload) if payload.get("verify_gmail") else signed_in(payload)

        password.on_submit = sign_in
        show(ft.Container(ft.Container(ft.Column([
            ft.Icon(ft.Icons.SHIELD_OUTLINED, size=44, color=RED),
            ft.Text("System Owner", size=24, weight=ft.FontWeight.BOLD),
            ft.Text("Not for office staff. Staff sign in at the normal login page.", size=12, color=ft.Colors.GREY_700),
            username, password, message,
            ft.FilledButton("Sign in, then Continue with Google", icon=ft.Icons.LOGIN, on_click=sign_in,
                            style=ft.ButtonStyle(bgcolor=RED)),
            ft.Text("Every owner sign-in is shown to all Administrators.", size=11, color=ft.Colors.GREY_600),
        ], spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True),
            width=380, padding=28, bgcolor=ft.Colors.WHITE, border_radius=14, border=ft.border.only(top=ft.BorderSide(6, RED))),
            alignment=ft.alignment.center, expand=True))

    show_login()


if __name__ == "__main__":
    ft.app(target=main, view=ft.AppView.WEB_BROWSER, host=os.getenv("OWNER_FRONTEND_HOST", "127.0.0.1"),
           port=int(os.getenv("OWNER_FRONTEND_PORT", "8560")))
