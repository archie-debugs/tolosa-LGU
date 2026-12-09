"""The public site's File a Complaint / Submit a Document form and Track My Submission page.

Built by build_public_portal inside its header and footer, in its look (`ui`). The browser sends
any file straight to the backend through a one-use upload slot, as staff registration does.
"""

import os
from datetime import datetime

import flet as ft
import requests

from frontend import theme
from frontend.admin.registration import PickerFiles, upload_finished

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8001").rstrip("/")
UNREACHABLE = "The system can't be reached right now. Please try again later."
STEPS = [
    ("Submitted", "submitted_at", "We have your submission."),
    ("Viewed", "viewed_at", "A staff member has opened it."),
    ("Received", "received_at", "The Sangguniang Bayan office has officially received it."),
]


def call(page, method, path, **kwargs):
    """(True, body) or (False, a message to show)."""
    headers = {"X-Visitor-IP": str(getattr(page, "client_ip", "") or "")}  # the backend limits tries per visitor
    try:
        response = requests.request(method, f"{BACKEND_URL}{path}", headers=headers, timeout=20, **kwargs)
    except requests.RequestException:
        return False, UNREACHABLE
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.ok:
        return True, body
    detail = body.get("detail") if isinstance(body, dict) else None
    return False, detail if isinstance(detail, str) else "Please check the form and try again."


def browser_url(path):
    """A backend address the visitor's browser reaches (as public_portal.public_pdf_url)."""
    return (os.getenv("PUBLIC_BASE_URL") or BACKEND_URL).strip().rstrip("/") + path


def when(value):
    if not value:
        return ""
    try:
        moment = datetime.fromisoformat(value).astimezone()
    except ValueError:
        return value
    return moment.strftime("%B %d, %Y, %I:%M %p").replace(" 0", " ")


def picker_for(page):
    """One file picker for the public pages, replacing an earlier page's."""
    page.overlay[:] = [item for item in page.overlay if getattr(item, "data", None) != "public-picker"]
    picker = ft.FilePicker()
    picker.data = "public-picker"
    page.overlay.append(picker)
    return PickerFiles(page, picker)


def upload(page, files, name, purpose, then, fail):
    """Send the picked file `name` to a new upload slot, then call then(tmp_name)."""
    ok, slot = call(page, "POST", "/public/submissions/upload-slot", json={"filename": name, "purpose": purpose})
    if not ok:
        return fail(slot)
    done = []

    def progress(_, value, error):
        if done:
            return
        if error:
            done.append(True)
            fail("The file could not be uploaded. It may be too large; try a smaller one.")
        elif upload_finished(value):
            done.append(True)
            then(slot["tmp_name"])

    files.upload([(name, slot["upload_url"])], progress)


def show_tracking(page, token, open_view):
    """Open `token`'s tracking page at its own address. Going there draws it (frontend/app.py), so it is
    drawn here only when the address is already that one: drawing it both ways showed it twice."""
    route = f"/track/{token}"
    if getattr(page, "route", None) == route or not hasattr(page, "go"):
        open_view("track", token=token)
    else:
        page.go(route)


def submit_body(page, ui, kind, open_view):
    files = picker_for(page)
    state = {"file": None, "tmp": None, "busy": False}
    is_complaint = kind == "Complaint"

    def field(**kwargs):
        return ft.TextField(bgcolor=ui.surface, filled=True, **ui.field_style, **kwargs)

    name, contact = field(), field(hint_text="e.g. juan@email.com or 0917 123 4567")
    subject = field()
    details = field(multiline=True, min_lines=5, max_length=5000)
    file_text = ft.Text("Optional" if is_complaint else "Required: one PDF, or a JPG or PNG photo", size=12, color=ui.muted)
    message = ft.Text("", size=13, color=ft.Colors.RED_700)

    def picked(chosen):
        state["file"], state["tmp"] = chosen[0]["name"], None
        file_text.value, file_text.color = chosen[0]["name"], ui.navy
        page.update()

    def fail(text):
        state["busy"] = False
        message.value, message.color = text, ft.Colors.RED_700
        page.update()

    def finish(tmp_name):
        state["tmp"] = tmp_name
        ok, body = call(page, "POST", "/public/submissions", json={
            "kind": kind, "name": name.value or "", "contact": contact.value or "",
            "subject": subject.value or "", "details": details.value or "", "tmp_name": tmp_name,
        })
        if not ok:
            if "Upload it again" in body:
                state["tmp"] = None
            return fail(body)
        page.data = {**(page.data if isinstance(page.data, dict) else {}), "just_sent": body["token"]}
        show_tracking(page, body["token"], open_view)

    def send(_=None):
        if state["busy"]:
            return
        state["busy"] = True
        message.value, message.color = "Sending…", ui.muted
        page.update()
        if state["file"] and not state["tmp"]:
            upload(page, files, state["file"], "public_submission", finish, fail)
        else:
            finish(state["tmp"])

    def switch(to):
        return lambda _: open_view("submit", kind=to)

    choice = ft.Row(
        [
            theme.primary_button("Complaint", icon=ft.Icons.REPORT_OUTLINED, height=40) if is_complaint
            else ui.outlined_button("Complaint", ft.Icons.REPORT_OUTLINED, switch("Complaint")),
            theme.primary_button("Document", icon=ft.Icons.DESCRIPTION_OUTLINED, height=40) if not is_complaint
            else ui.outlined_button("Document", ft.Icons.DESCRIPTION_OUTLINED, switch("Document")),
        ],
        spacing=10,
        wrap=True,
    )
    form = ui.card(
        ft.Column(
            [
                ft.Row(
                    [
                        ui.icon_badge(ft.Icons.REPORT_OUTLINED if is_complaint else ft.Icons.DESCRIPTION_OUTLINED),
                        ft.Column(
                            [
                                ft.Text("Your complaint" if is_complaint else "Your document", size=16, weight=ft.FontWeight.BOLD, color=ui.navy),
                                ft.Text("Fields marked * are required. Only the office sees your name and contact.", size=12, color=ui.muted),
                            ],
                            spacing=1,
                            tight=True,
                            expand=True,
                        ),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        ft.Text("Already sent something?", size=13, color=ui.muted),
                        ft.TextButton("Track your submission", icon=ft.Icons.QR_CODE_2, on_click=lambda _: open_view("track"),
                                      style=ft.ButtonStyle(color=ui.label_blue)),
                    ],
                    spacing=4,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ui.labelled("What are you sending?", choice),
                ft.Divider(height=8, color=ui.line),
                ui.labelled("Full name *", name),
                ui.labelled("Email or phone number *", contact),
                ui.labelled("Subject" if is_complaint else "Document title *", subject),
                ui.labelled("Complaint details *" if is_complaint else "Description", details),
                ui.labelled(
                    "Attachment (PDF, JPG or PNG)" + ("" if is_complaint else " *"),
                    ft.Row(
                        [
                            ui.outlined_button("Choose file", ft.Icons.ATTACH_FILE, lambda _: files.pick(False, picked, ("pdf", "jpg", "jpeg", "png"))),
                            ft.Container(file_text, expand=True),
                        ],
                        spacing=12,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ),
                ft.Container(height=2),
                theme.primary_button("Send", on_click=send, icon=ft.Icons.SEND_OUTLINED, height=44),
                message,
            ],
            spacing=12,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        padding=20,
    )
    return ft.Container(form, width=720)


def _status_card(ui, item):
    steps = []
    for label, key, meaning in STEPS:
        reached = bool(item.get(key))
        steps.append(ft.Row(
            [
                ft.Icon(ft.Icons.CHECK_CIRCLE if reached else ft.Icons.RADIO_BUTTON_UNCHECKED,
                        color=ft.Colors.GREEN_600 if reached else ui.muted, size=26),
                ft.Column(
                    [
                        ft.Text(label, size=15, weight=ft.FontWeight.BOLD, color=ui.navy if reached else ui.muted),
                        ft.Text(f"{meaning} {when(item.get(key))}" if reached else "Not yet", size=12, color=ui.muted),
                    ],
                    spacing=1,
                    tight=True,
                    expand=True,
                ),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ))
    return ui.card(
        ft.Column(
            [
                ui.eyebrow(f"{item['kind'].upper()}  •  {item['reference']}"),
                ft.Text(item.get("subject") or item["kind"], size=20, weight=ft.FontWeight.BOLD, color=ui.navy),
                *([ft.Text(item["details"], size=14, color=ui.ink, selectable=True)] if item.get("details") else []),
                ft.Divider(height=8, color=ui.line),
                *steps,
            ],
            spacing=12,
        ),
        padding=20,
    )


def _qr_card(page, ui, token, link):
    picture = browser_url(f"/public/submissions/track/{token}/qr.png")
    copied = ft.Text("", size=12, color=ft.Colors.GREEN_700)

    def copy(_):
        try:
            page.set_clipboard(link)
            copied.value = "Link copied."
        except Exception:
            copied.value = "Select the link above and copy it."
        page.update()

    return ui.card(
        ft.Column(
            [
                ft.Text("Save this to check your status", size=16, weight=ft.FontWeight.BOLD, color=ui.navy),
                ft.Text("Scan the QR or open the link any time. Keep it private: anyone with it can see this page.", size=12, color=ui.muted),
                ft.Container(ft.Image(src=picture, width=200, height=200), alignment=ft.Alignment(0, 0)),
                ft.Text(link, size=12, color=ui.label_blue, selectable=True),
                ft.Row(
                    [
                        ui.outlined_button("Download QR", ft.Icons.DOWNLOAD_OUTLINED, lambda _: page.launch_url(picture + "?download=1")),
                        ui.outlined_button("Copy link", ft.Icons.LINK, copy),
                    ],
                    spacing=10,
                    wrap=True,
                ),
                copied,
            ],
            spacing=10,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        padding=20,
    )


def tracking_body(page, ui, token, open_view):
    ok, item = call(page, "GET", f"/public/submissions/track/{token}")
    if not ok:
        return ft.Column([
            ui.card(ft.Text(item, size=14, color=ui.ink), padding=20),
            ui.outlined_button("Find my submission another way", ft.Icons.SEARCH, lambda _: open_view("track")),
        ], spacing=14, width=720)
    state = page.data if isinstance(page.data, dict) else {}
    just_sent = state.pop("just_sent", None) == token
    banner = ui.card(
        ft.Row(
            [
                ft.Icon(ft.Icons.CHECK_CIRCLE, color=ft.Colors.GREEN_600, size=30),
                ft.Column(
                    [
                        ft.Text(f"Sent! Your reference number is {item['reference']}.", size=16, weight=ft.FontWeight.BOLD, color=ui.navy),
                        ft.Text("Save the QR or link below. You can also find this page with the reference number and the email or phone you gave.", size=12, color=ui.muted),
                    ],
                    spacing=2,
                    tight=True,
                    expand=True,
                ),
            ],
            spacing=12,
        ),
        padding=16,
    ) if just_sent else None
    return ft.ResponsiveRow(
        [
            *([ft.Container(banner, col={"xs": 12})] if banner else []),
            ft.Container(_status_card(ui, item), col={"xs": 12, "md": 7}),
            ft.Container(_qr_card(page, ui, token, item["tracking_url"]), col={"xs": 12, "md": 5}),
            ft.Container(ui.outlined_button("Check again", ft.Icons.REFRESH, lambda _: open_view("track", token=token)), col={"xs": 12}),
        ],
        spacing=20,
        run_spacing=20,
    )


def find_body(page, ui, open_view):
    """Track My Submission without the link: a saved QR picture, or reference number + contact."""
    files = picker_for(page)
    qr_message = ft.Text("", size=13, color=ft.Colors.RED_700)
    reference, contact = (ft.TextField(bgcolor=ui.surface, filled=True, **ui.field_style) for _ in range(2))
    reference.hint_text, reference.capitalization = "e.g. CMP-000012", ft.TextCapitalization.CHARACTERS
    lookup_message = ft.Text("", size=13, color=ft.Colors.RED_700)

    def say(target, text, color=ft.Colors.RED_700):
        target.value, target.color = text, color
        page.update()

    def read_qr(tmp_name):
        ok, body = call(page, "POST", "/public/submissions/read-qr", json={"tmp_name": tmp_name})
        if not ok:
            return say(qr_message, body)
        show_tracking(page, body["token"], open_view)

    def qr_picked(chosen):
        say(qr_message, "Reading the QR…", ui.muted)
        upload(page, files, chosen[0]["name"], "qr_image", read_qr, lambda text: say(qr_message, text))

    def find(_=None):
        ok, body = call(page, "POST", "/public/submissions/lookup", json={"reference": reference.value or "", "contact": contact.value or ""})
        if not ok:
            return say(lookup_message, body)
        show_tracking(page, body["token"], open_view)

    contact.on_submit = find

    def section(icon, title, hint, *controls):
        return ui.card(
            ft.Column(
                [
                    ft.Row(
                        [
                            ui.icon_badge(icon),
                            ft.Column([ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=ui.navy), ft.Text(hint, size=12, color=ui.muted)],
                                      spacing=1, tight=True, expand=True),
                        ],
                        spacing=12,
                    ),
                    ft.Divider(height=8, color=ui.line),
                    *controls,
                ],
                spacing=12,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            padding=20,
        )

    return ft.ResponsiveRow(
        [
            ft.Container(section(
                ft.Icons.QR_CODE_2, "Upload your saved QR",
                "Choose the QR picture you downloaded or screenshotted. Scanning it with your phone camera works too.",
                ui.outlined_button("Choose QR picture", ft.Icons.IMAGE_OUTLINED, lambda _: files.pick(False, qr_picked, ("jpg", "jpeg", "png")), height=44),
                qr_message,
            ), col={"xs": 12, "md": 6}),
            ft.Container(section(
                ft.Icons.TAG, "Use your reference number",
                "Enter the reference number with the email or phone number you gave when sending.",
                ui.labelled("Reference number", reference),
                ui.labelled("Email or phone number", contact),
                theme.primary_button("Track", on_click=find, icon=ft.Icons.SEARCH, height=44),
                lookup_message,
            ), col={"xs": 12, "md": 6}),
        ],
        spacing=20,
        run_spacing=20,
        vertical_alignment=ft.CrossAxisAlignment.START,
    )
