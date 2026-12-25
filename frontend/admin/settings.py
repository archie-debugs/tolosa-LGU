"""Settings: one page for Administrators and one for Employees.

The backend decides what each role may do; these pages only show the controls the role can use.
Nobody changes their own role, office or permissions here: an Administrator sets those in Users & Roles.
"""

import inspect
from datetime import datetime

import flet as ft

from frontend.admin.registration import _field_style, _primary_button, error_detail, upload_finished

from frontend.admin import preferences
from frontend.admin.system_help import VERSION, WHATS_NEW
from frontend.frontend_public.submissions import browser_url
from frontend.help_feedback import help_body
from frontend.admin.tracking_ui import TrackingWidgets, local_time

LABEL_WIDTH = 150
# Newer Flet versions renamed the dropdown's change event to on_select.
DROPDOWN_EVENT = "on_select" if "on_select" in inspect.signature(ft.Dropdown.__init__).parameters else "on_change"
# What each document type is kept for after it is archived, until an Administrator changes it; None is permanent.
DEFAULT_RETENTION_MONTHS = {"Ordinance": None, "Resolution": 120, "Letter Request": 10}
RETENTION_UNITS = ("Years", "Months", "Permanent")

DEFAULT_SYSTEM_SETTINGS = {
    "organization_name": "LGU Tolosa",
    "system_name": "LGU Tolosa Legislative Document Tracking System",
    "organization_address": "Municipal Hall, Tolosa, Leyte",
    "contact_phone": "",
    "contact_email": "",
    "support_email": "",
    "support_phone": "",
    "organization_logo": "",
    "public_portal_enabled": True,
    "maintenance_mode": False,
    "session_timeout_minutes": 60,
    "upload_max_size_mb": 25,
    "transit_overdue_hours": 24,
    "allowed_file_types": ["doc", "docx", "jpeg", "jpg", "pdf", "png"],
}
SYSTEM_DESCRIPTION = ("Registers, routes and tracks the Sangguniang Bayan's ordinances, resolutions and letter requests from "
                      "office to office, and publishes public records for anyone to read.")
# PDF Upload Settings: what staff may upload besides PDF (always allowed).
UPLOAD_TYPE_CHOICES = (("Word files (.doc, .docx)", ("doc", "docx")), ("Photos and scans (.jpg, .png)", ("jpg", "jpeg", "png")))

# Pages an Administrator reaches from Settings: (icon, heading, what it is for, sidebar label).
ADMIN_PAGES = [
    (ft.Icons.PEOPLE_ALT_OUTLINED, "User & Permission Management",
     "Create employee accounts, assign roles and offices, and set permissions.", "Users & Roles"),
    (ft.Icons.LOCATION_CITY_OUTLINED, "Office Management",
     "Add, edit, activate and deactivate offices (in Users & Roles).", "Users & Roles"),
    (ft.Icons.SECURITY_OUTLINED, "Active Sessions",
     "See who is signed in and sign out a session.", "Active Sessions"),
    (ft.Icons.HISTORY_OUTLINED, "Audit Logs",
     "Review administrative and security events.", "Audit Logs"),
    (ft.Icons.CAMPAIGN_OUTLINED, "Homepage Announcements",
     "Edit the announcements shown on the public homepage.", "Announcements"),
]


def format_datetime(value):
    local = local_time(value)
    return preferences.when_text(local) if local else "Not recorded"


def initials(profile):
    name = profile.get("full_name") or profile.get("username") or "?"
    return "".join(part[0] for part in name.split()[:2]).upper() or "?"


def build_employee_settings_view(page, *, profile, change_password, edit_profile=None, api=None, files=None, reload=None):
    """`profile` is GET /auth/me. `change_password()` opens the existing dialog; `edit_profile()` opens My Account.
    With `api` the system's link and QR code can be shared; with `files` (a PickerFiles) and `reload()` (rebuilds Settings) also the picture and email verification."""
    ui = TrackingWidgets(page)
    return _settings_page(ui, "Manage your profile, password and preferences.", [
        ("Profile", [_profile_card(ui, profile, edit_profile,
                                   note="Your role, office and permissions are managed by an Administrator.",
                                   account=_Account(page, api, files, reload) if api and files and reload else None)]),
        ("Security", _security_cards(page, ui, api, profile, change_password, super_admin=False)),
        ("Preferences", [_preferences_card(page, ui, api, reload)]),
        ("About", [about_card(page, ui, api), *([share_system_card(page, ui, api)] if api else [])]),
    ])


def build_member_settings_view(page, *, api, profile, change_password, edit_profile, position=None, reload=None):
    """An SB Member's Settings, in the Member Workspace: their profile, password and devices, the preferences that
    change the member screens, and About with the members' manual. `position` is their council position, if any.
    No photo upload: picture uploads go through the documents service, which SB Members can't use.
    `reload()` rebuilds Settings (after Appearance changes, or Check again for the email)."""
    ui = TrackingWidgets(page)
    return _settings_page(ui, "Manage your profile, password and preferences.", [
        ("Profile", [_profile_card(ui, profile, edit_profile, account=_Account(page, api, None, reload) if reload else None,
                                   photos=False, place=("Position", position or "SB Member"),
                                   note="Your role and position are set by the SB Secretariat.")]),
        ("Security", _security_cards(page, ui, api, profile, change_password, super_admin=False, member=True)),
        ("Preferences", [_preferences_card(page, ui, api, reload, rows=MEMBER_PREFERENCE_ROWS, member=True)]),
        ("About", [about_card(page, ui, api, audience="member")]),
    ])


def build_super_admin_settings_view(page, *, api, profile, change_password, open_page, pages,
                                    edit_profile=None, files=None, reload=None):
    """`api(method, path, **kwargs)` returns parsed JSON or raises with the backend's detail.
    `open_page(label)` opens a sidebar page; `pages` are the labels this user has.
    `files` (a PickerFiles) and `reload()` (rebuilds Settings) add the profile picture and email verification.
    `edit_profile()` opens My Account, where the name and email are changed."""
    ui = TrackingWidgets(page)
    links = [entry for entry in ADMIN_PAGES if entry[3] in pages]
    return _settings_page(ui, "Manage your account, administration and system configuration.", [
        ("Profile", [_profile_card(ui, profile, edit_profile,
                                   account=_Account(page, api, files, reload) if files and reload else None)]),
        ("Security", _security_cards(page, ui, api, profile, change_password, super_admin=True)),
        ("Preferences", [_preferences_card(page, ui, api, reload)]),
        ("Administration", [_card(ui, "Administration", "User, office, session and audit management have their own pages.",
                                  ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED, [_admin_link(ui, entry, open_page) for entry in links] or [
                                      ui.empty_box("Your account has none of the administration pages.")])]),
        ("System", [_system_configuration_card(page, ui, api, files), _retention_card(page, ui, api), _storage_card(page, ui, api)]),
        ("About", [about_card(page, ui, api), share_system_card(page, ui, api), _system_information_card(ui, api)]),
    ])


def _security_cards(page, ui, api, profile, change_password, *, super_admin, member=False):
    """The Security tab: password and sign-in settings, where you are signed in, and your recent logins.
    Without `api` (only in tests) the devices and history cards are left out."""
    muted = ui.muted_color()
    changed = profile.get("password_changed_at")
    rows = [
        _row(ui, "Password", ft.Row([
            ft.OutlinedButton("Change password", icon=ft.Icons.LOCK_RESET, on_click=lambda _: change_password()),
            ft.Text(f"Last changed {format_datetime(changed)}" if changed else "Not changed since the account was made",
                    size=12, color=muted),
        ], spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)),
    ]
    rows += [
        _text_row(ui, "Two-step login", "After your password, each login is confirmed by signing in to your verified Gmail "
                                        "with Google (Continue with Google)."),
        _row(ui, "Email", ft.Row([_email_status(ui, profile), *([] if profile.get("email_verified") else [
            ft.Text("Verify it in the Profile tab.", size=12, color=muted)])], spacing=10, tight=True)),
        _text_row(ui, "Account recovery", (
            "Forgot your password? Another Administrator can reset it."
            if super_admin else
            "Forgot your password? Use Forgot password on the login page, or ask the SB Secretariat to reset it." if member else
            "Forgot your password? An Administrator can reset it in Users & Roles.")),
        *([] if member else [_text_row(ui, "Sign-in alerts", "On: you get a notification when your account signs in from a new "
                                                             "device or is locked after failed logins.")]),
        _row(ui, "Last login", _value(ui, format_datetime(profile.get("last_login")))),
    ]
    cards = [_card(ui, "Password & Sign-in", "Your password and how to get back in." if member else
                   "Your password, two-step login and how to get back in.", ft.Icons.SHIELD_OUTLINED, rows)]
    if api is not None:
        cards += [_devices_card(page, ui, api, super_admin), _login_history_card(ui, api, super_admin)]
    return cards


def _text_row(ui, label, text):
    """_row for a long sentence: it wraps inside the row (a wrapping Row cannot hold an expanding Text)."""
    return ft.Row([ft.Text(label, size=12, color=ui.muted_color(), width=LABEL_WIDTH),
                   ft.Text(text, size=12, color=ui.body_color(), expand=True)], spacing=12)


def _load(api, path):
    try:
        return api("GET", path) or [], None
    except Exception as exc:
        return [], str(exc)


def _devices_card(page, ui, api, super_admin):
    """Where this account is signed in now, with Sign out of all other devices."""
    holder = ft.Column(spacing=10)

    def fill():
        sessions, problem = _load(api, "/auth/me/sessions")
        others = sum(not s.get("current") for s in sessions)
        lines = []
        for s in sessions:
            phone = any(word in (s.get("device") or "") for word in ("Android", "iPhone", "iPad"))
            lines.append(ft.Row([
                ft.Icon(ft.Icons.SMARTPHONE if phone else ft.Icons.COMPUTER, color=ui.accent()),
                ft.Column([
                    ft.Row([_value(ui, s.get("device") or "Unknown device"),
                            *([ui.chip("This device", ft.Colors.GREEN_700)] if s.get("current") else [])], spacing=8, tight=True),
                    ft.Text(" · ".join(part for part in (s.get("ip"), f"Active {format_datetime(s.get('last_active'))}") if part),
                            size=12, color=ui.muted_color()),
                ], spacing=2, expand=True),
            ], vertical_alignment=ft.CrossAxisAlignment.CENTER))
        holder.controls = [
            *(lines or [ui.empty_box(f"Couldn't load your devices: {problem}" if problem else "No signed-in devices.")]),
            ft.Row([ft.OutlinedButton("Sign out of all other devices", icon=ft.Icons.LOGOUT, disabled=not others,
                                      on_click=sign_out_others)]),
            _note(ui, "Changing your password also signs you out everywhere else."
                  + (" See everyone's sessions in Active Sessions." if super_admin else "")),
        ]

    def sign_out_others(_):
        try:
            done = api("POST", "/auth/me/sessions/sign-out-others").get("signed_out", 0)
            message = f"Signed out of {done} other device{'' if done == 1 else 's'}."
        except Exception as exc:
            message = f"Couldn't sign out the other devices: {exc}"
        fill()
        if ui.page:
            ui.page.snack_bar = ft.SnackBar(ft.Text(message), open=True)
            ui.page.update()

    fill()
    return _card(ui, "Your Devices", "Where your account is signed in now.", ft.Icons.DEVICES_OUTLINED, [holder])


LOGINS_SHOWN = 5


def login_row(ui, entry):
    """One login: when, what happened (green when signed in) and from where."""
    ok = entry.get("result") == "Signed in"
    return ft.Row([
        ft.Text(format_datetime(entry.get("at")), size=12, color=ui.body_color(), width=LABEL_WIDTH),
        ui.chip(entry.get("result") or "-", ft.Colors.GREEN_700 if ok else ft.Colors.RED_700),
        ft.Text(" · ".join(part for part in (entry.get("device"), entry.get("ip")) if part), size=12, color=ui.muted_color(),
                expand=True),
    ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _login_history_card(ui, api, super_admin):
    """The latest few logins only; the whole list is in Users & Roles, for an Administrator."""
    try:
        logins, problem = (api("GET", "/auth/me/logins", params={"limit": LOGINS_SHOWN}) or {}).get("items") or [], None
    except Exception as exc:
        logins, problem = [], str(exc)
    full_list = ("See anyone's full history in Users & Roles: ⋮ → Login History." if super_admin
                 else "An Administrator can see your full history.")
    return _card(ui, "Login History", f"Your {LOGINS_SHOWN} latest sign-ins and failed attempts.", ft.Icons.HISTORY, [
        *([login_row(ui, entry) for entry in logins] or [
            ui.empty_box(f"Couldn't load your login history: {problem}" if problem else "No logins yet.")]),
        ft.Text(full_list, size=12, color=ui.muted_color()),
        _note(ui, "See a sign-in you don't recognise? Change your password, then sign out of all other devices.", ft.Icons.WARNING_AMBER),
    ])


def _settings_page(ui, subtitle, tabs):
    """A title, a bar of tabs and the chosen tab's cards. `tabs` are (label, cards); the first shows first.
    Each tab is tagged ("tour-tab", its cards' tour tags…) so "Show me how" can open the tab a step talks about."""
    panels = [ft.Column(cards, spacing=16, visible=i == 0) for i, (_, cards) in enumerate(tabs)]
    buttons = []

    def choose(index):
        for i, (panel, button) in enumerate(zip(panels, buttons)):
            panel.visible = i == index
            paint(button, i == index)
        if ui.page:
            ui.page.update()

    def paint(button, active):
        button.bgcolor = ui.card_color() if active else None
        button.shadow = ft.BoxShadow(blur_radius=4, color=ft.Colors.with_opacity(0.12, ft.Colors.BLACK)) if active else None
        button.content.weight = ft.FontWeight.W_600 if active else ft.FontWeight.W_500
        button.content.color = ui.heading_color() if active else ui.muted_color()

    for i, (label, cards) in enumerate(tabs):
        button = ft.Container(ft.Text(label, size=13), padding=ft.Padding(14, 8, 14, 8), border_radius=8,
                              on_click=lambda _, i=i: choose(i), ink=True,
                              data=("tour-tab", *(card.data for card in cards if isinstance(card.data, str))))
        paint(button, i == 0)
        buttons.append(button)
    return ft.Column([
        ft.Column([
            ft.Text("Settings", size=28, weight=ft.FontWeight.BOLD, color=ui.heading_color()),
            ft.Text(subtitle, size=13, color=ui.muted_color()),
        ], spacing=4),
        ft.Container(ft.Row(buttons, spacing=4, scroll=ft.ScrollMode.AUTO), padding=4, border_radius=12,
                     bgcolor=ui.tone("#EEF1F5", "#1B2430"), border=ft.border.all(1, ui.line_color())),
        *panels,
    ], spacing=16)


def _card(ui, title, subtitle, icon, rows):
    return ft.Container(
        data=tour_key(title),  # what "Show me how" scrolls to and lights up
        content=ft.Column([ui.card_title(title, icon, subtitle=subtitle), ft.Divider(height=1, color=ui.line_color()), *rows], spacing=14),
        padding=20,
        bgcolor=ui.card_color(),
        border=ft.border.all(1, ui.line_color()),
        border_radius=18,
    )


def tour_key(title):
    return "tour-settings-" + title.lower().replace(" ", "-")


def _row(ui, label, control):
    return ft.Row([
        ft.Text(label, size=12, color=ui.muted_color(), width=LABEL_WIDTH),
        control,
    ], spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _value(ui, text, color=None):
    return ft.Text(text, size=13, weight=ft.FontWeight.W_500, color=color or ui.body_color())


def _status(ui, status):
    """A status as a coloured chip: green when it is working, amber when it needs attention, red otherwise."""
    status = str(status or "unknown")
    key = status.lower()
    color = ft.Colors.GREEN_700 if key in {"operational", "ok", "active"} else ft.Colors.AMBER_800 if key in {"warning", "manual"} else ft.Colors.RED_700
    return ft.Row([ft.Container(width=8, height=8, border_radius=4, bgcolor=color), ui.chip(status.title(), color)], spacing=6, tight=True,
                  vertical_alignment=ft.CrossAxisAlignment.CENTER)


def _note(ui, text, icon=ft.Icons.INFO_OUTLINE):
    return ft.Container(
        content=ft.Row([ft.Icon(icon, size=16, color=ui.accent()), ft.Text(text, size=12, color=ui.body_color(), expand=True)], spacing=10,
                       vertical_alignment=ft.CrossAxisAlignment.START),
        padding=ft.Padding(12, 10, 12, 10),
        bgcolor=ui.tint(),
        border_radius=10,
    )


def profile_picture(profile, size=72):
    """The profile picture as a circle, or the name's initials when there is none."""
    if profile.get("avatar"):
        return ft.Container(
            content=ft.Image(src_base64=profile["avatar"], width=size, height=size, fit=ft.ImageFit.COVER),
            width=size, height=size, border_radius=size / 2, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )
    return ft.Container(
        content=ft.Text(initials(profile), size=round(size / 3), weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
        width=size, height=size, border_radius=size / 2,
        alignment=ft.Alignment(0, 0),
        gradient=ft.LinearGradient(begin=ft.Alignment(-1, -1), end=ft.Alignment(1, 1), colors=["#1A56B5", "#0E3A86"]),
    )


class _Account:
    """Changing your profile picture and verifying your email with Google, from the profile card."""

    def __init__(self, page, api, files, reload):
        self.page, self.api, self.files, self.reload = page, api, files, reload
        self.message = ft.Text("", size=12, visible=False)

    def say(self, text, error=True):
        self.message.value, self.message.visible = text, bool(text)
        self.message.color = ft.Colors.RED_700 if error else ft.Colors.GREEN_700
        self.page.update()

    def pick_picture(self, _=None):
        self.files.pick(False, self.picked, extensions=["jpg", "jpeg", "png"])

    def picked(self, chosen):
        if not chosen:
            return
        item = chosen[0]
        try:
            created = self.api("POST", "/documents/uploads/create_tmp_uploads",
                               json={"purpose": "avatar", "files": [{"filename": item["name"], "size": item["size"]}]})
        except Exception as exc:
            self.say(f"The picture could not be prepared for upload: {error_detail(exc)[0]}")
            return
        staged = (created.get("files") or [{}])[0]
        if not staged.get("ok"):
            self.say("Use a JPG or PNG picture.")
            return
        self.say("Uploading…", error=False)
        done = []

        def on_progress(name, value, error):
            if done:
                return
            if error:
                done.append(True)
                self.say(f"The upload failed: {error}")
            elif upload_finished(value):
                done.append(True)
                self.save_picture(staged["tmp_name"])

        self.files.upload([(item["name"], staged["upload_url"])], on_progress)

    def save_picture(self, tmp_name):
        try:
            self.api("POST", "/auth/me/avatar", json={"tmp_name": tmp_name})
        except Exception as exc:
            self.say(f"Unable to save the picture: {error_detail(exc)[0]}")
            return
        self.reload()

    def remove_picture(self, _=None):
        try:
            self.api("DELETE", "/auth/me/avatar")
        except Exception as exc:
            self.say(f"Unable to remove the picture: {error_detail(exc)[0]}")
            return
        self.reload()

    def verify_with_google(self, _=None):
        try:
            link = self.api("POST", "/auth/me/email/google")["url"]
        except Exception as exc:
            self.say(error_detail(exc)[0])
            return
        self.page.launch_url(link)
        self.say("Finish signing in to Google in the new tab, then press Check again.", error=False)


def _email_status(ui, profile):
    if profile.get("email_temporary"):
        return ui.chip("Temporary", ft.Colors.RED_700)
    if profile.get("email_verified"):
        return ui.chip("Verified", ft.Colors.GREEN_700)
    return ui.chip("Not verified", ft.Colors.AMBER_800)


def _verify_email_box(ui, profile, account):
    """What the user still has to do to verify their email, with the buttons to do it."""
    if profile.get("email_temporary"):
        text = ("Your account was made with a temporary email. Press Edit profile and change it to your own Gmail or "
                "Google email, then verify it here with Google.")
    else:
        text = "Prove this email is yours: press Verify with Google and sign in to Google with this email."
    return ft.Column([
        _note(ui, text, ft.Icons.MARK_EMAIL_UNREAD_OUTLINED),
        ft.Row([
            ft.FilledButton("Verify with Google", icon=ft.Icons.VERIFIED_USER_OUTLINED, on_click=account.verify_with_google,
                            disabled=bool(profile.get("email_temporary"))),
            ft.OutlinedButton("Check again", icon=ft.Icons.REFRESH, on_click=lambda _: account.reload()),
        ], spacing=8, wrap=True),
    ], spacing=10)


def _labelled_field(ui, label, field, below=None):
    return ft.Column([ft.Text(label, size=12, weight=ft.FontWeight.W_600, color=ui.body_color()), field, *([below] if below else [])],
                     spacing=6, col={"xs": 12, "sm": 6, "xl": 3})


def phone_status(profile):
    """The line under your phone number: verified, waiting for a call, or how to add one."""
    if not profile.get("phone"):
        return "Add one with Edit profile."
    if profile.get("phone_verified"):
        return "Verified by an Administrator."
    return "Not verified yet. An Administrator will call or text it to confirm."


def _profile_card(ui, profile, edit_profile, note=None, account=None, photos=True, place=None):
    """Your picture and account, read-only; `edit_profile()` (My Account) is where the name and email change.
    `photos=False` leaves out Upload new photo; `place` is (label, value) shown in place of the Office."""
    style = _field_style(ui)

    def read_only(value, missing=None):
        return ft.TextField(value=value, hint_text=missing, read_only=True, **{**style, "bgcolor": ui.tone("#F4F6F9", "#1B2430")})

    photo = [profile_picture(profile)]
    if account and photos:
        photo += [
            ft.OutlinedButton("Upload new photo", on_click=account.pick_picture,
                              style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10))),
            *([ft.TextButton("Remove", on_click=account.remove_picture)] if profile.get("avatar") else []),
            ft.Text("JPG or PNG.", size=12, color=ui.muted_color()),
        ]
    hint = ("Press Edit profile to change your name, email and phone number." if place else
            "Press Edit profile to change your name, email and phone number in My Account.")
    if note:
        hint = f"{hint} {note}"
    return ft.Container(
        data=tour_key("My Profile"),
        content=ft.Column([
            ft.Column([
                ft.Text("My Profile", size=17, weight=ft.FontWeight.BOLD, color=ui.heading_color()),
                ft.Text("This is how other people see you.", size=12, color=ui.muted_color()),
            ], spacing=2),
            ft.Row(photo, spacing=16, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ft.ResponsiveRow([
                _labelled_field(ui, "Full name", read_only(profile.get("full_name") or "Not provided")),
                _labelled_field(ui, "Email", read_only(profile.get("email") or "Not provided"), ft.Row([_email_status(ui, profile)])),
                _labelled_field(ui, "Phone number", read_only(profile.get("phone") or "", "No phone number yet"),
                                ft.Text(phone_status(profile), size=11, color=ui.muted_color())),
                _labelled_field(ui, "Username", read_only(profile.get("username") or "Not provided")),
                _labelled_field(ui, "Account created", read_only(format_datetime(profile.get("created_at")))),
                _labelled_field(ui, "Role", read_only(profile.get("role") or "Not provided")),
                _labelled_field(ui, *(place[0], read_only(place[1])) if place else ("Office", read_only(profile.get("office") or "Not assigned"))),
            ], spacing=16, run_spacing=16),
            *([_verify_email_box(ui, profile, account)] if account and not profile.get("email_verified") else []),
            *([account.message] if account else []),
            _note(ui, hint),
            ft.Divider(height=1, color=ui.line_color()),
            ft.Row([
                _primary_button("Edit profile", ft.Icons.EDIT_OUTLINED, lambda _: edit_profile()),
            ], alignment=ft.MainAxisAlignment.END, visible=bool(edit_profile)),
        ], spacing=20),
        padding=24,
        bgcolor=ui.card_color(),
        border=ft.border.all(1, ui.line_color()),
        border_radius=18,
    )


# Settings -> Preferences: (key, name, what it changes, icon). The choices are preferences.OPTIONS.
PREFERENCE_ROWS = [
    ("font_size", "Font Size", "Text size across the workspace.", ft.Icons.FORMAT_SIZE),
    ("appearance", "Appearance", "Light or dark screens, or follow this device. Night mode in your profile menu changes it too.",
     ft.Icons.CONTRAST),
    ("landing_page", "Default Landing Page", "The page you see right after logging in.", ft.Icons.HOME_OUTLINED),
    ("sidebar", "Sidebar Behavior", "Whether the sidebar starts with names or as icons only (on a computer). "
                                    "Its button at the top switches it any time.", ft.Icons.VIEW_SIDEBAR_OUTLINED),
    ("records_per_page", "Records per Page", "Rows per page in Documents and Users & Roles.", ft.Icons.FORMAT_LIST_NUMBERED),
    ("guided_tours", "Guided Tours", 'The "Show me how this screen works" tour in Help. Reset tutorials plays '
                                     "each screen's tour again the next time you open it.", ft.Icons.HELP_OUTLINE),
    ("table_density", "Table Density", "Row height in tables and lists.", ft.Icons.TABLE_ROWS_OUTLINED),
    ("date_format", "Date Format", "How dates are written in lists, details and logs.", ft.Icons.CALENDAR_MONTH_OUTLINED),
    ("time_format", "Time Format", "How times are written.", ft.Icons.SCHEDULE),
]
# What an SB Member can change: their workspace has no tables, page sizes or other landing pages.
MEMBER_PREFERENCE_ROWS = [
    ("font_size", "Font Size", "Text size across your workspace.", ft.Icons.FORMAT_SIZE),
    ("appearance", "Appearance", "Light or dark screens, or follow this device. Night mode in your profile menu changes it too.",
     ft.Icons.CONTRAST),
    ("sidebar", "Sidebar Behavior", "Whether the sidebar starts with names or as icons only (on a computer). "
                                    "Its button at the top switches it any time.", ft.Icons.VIEW_SIDEBAR_OUTLINED),
    ("guided_tours", "Guided Tours", 'The "Show me how this screen works" tour in Help (the ? at the top). Reset tutorials '
                                     "plays each screen's tour again the next time you open it.", ft.Icons.HELP_OUTLINE),
    ("date_format", "Date Format", "How dates are written on your documents and sessions.", ft.Icons.CALENDAR_MONTH_OUTLINED),
    ("time_format", "Time Format", "How times are written.", ft.Icons.SCHEDULE),
]
PREVIEW_MOMENT = datetime(2026, 12, 17, 14, 30)


def _pills(ui, key, chosen, pick):
    def pill(option):
        on = option == chosen
        return ft.Container(
            ft.Text(option, size=15, weight=ft.FontWeight.W_600, color=ft.Colors.WHITE if on else ui.body_color()),
            padding=ft.Padding(18, 10, 18, 10), border_radius=22, bgcolor=ft.Colors.BLUE_700 if on else ui.card_color(),
            border=ft.border.all(1, ft.Colors.BLUE_700 if on else ui.line_color()),
            on_click=None if on else (lambda _, value=option: pick(key, value)), tooltip=None if on else f"Use {option}",
        )
    return ft.Row([pill(option) for option in preferences.OPTIONS[key]], spacing=10, run_spacing=10, wrap=True)


def _preferences_preview(ui, chosen, member=False):
    """A small copy of the workspace drawn with the chosen preferences; `member` draws the Member Workspace."""
    dark = chosen["appearance"] == "Dark" or (chosen["appearance"] == "System Default" and ui.page is not None
                                              and getattr(ui.page, "platform_brightness", None) == ft.Brightness.DARK)
    bg, ink, line = ("#111827", "#E5E7EB", "#374151") if dark else ("#FFFFFF", "#1F2937", "#E5E7EB")
    pad = 4 if chosen["table_density"] == "Compact" and not member else 10
    slim = chosen["sidebar"] == "Collapsed"
    pages = [("Dashboard", ft.Icons.DASHBOARD_OUTLINED), ("Documents", ft.Icons.DESCRIPTION_OUTLINED), ("QR Tracking", ft.Icons.QR_CODE_2)]
    if member:
        pages = [("Dashboard", ft.Icons.DASHBOARD_OUTLINED), ("Today's Documents", ft.Icons.EVENT_NOTE_OUTLINED),
                 ("Sessions", ft.Icons.EVENT_AVAILABLE_OUTLINED)]
        chosen = {**chosen, "landing_page": "Dashboard"}  # a member always starts on the Dashboard
    sidebar = ft.Container(ft.Column([
        ft.Container(ft.Row([ft.Icon(icon, size=19, color=ft.Colors.WHITE),
                             *([] if slim else [ft.Text(label, size=14, color=ft.Colors.WHITE)])], spacing=8,
                            alignment=ft.MainAxisAlignment.CENTER if slim else ft.MainAxisAlignment.START),
                     padding=9, border_radius=10, tooltip=label if slim else None,
                     bgcolor=ft.Colors.with_opacity(0.25, ft.Colors.WHITE) if label == chosen["landing_page"] else None)
        for label, icon in pages], spacing=6), width=64 if slim else 170, bgcolor="#1D4ED8", padding=10)
    when = PREVIEW_MOMENT.strftime(f"{preferences.DATE_PATTERNS[chosen['date_format']][0]} "
                                   f"{preferences.TIME_PATTERNS[chosen['time_format']]}")
    rows = [ft.Container(ft.Row([ft.Text(f"SB-00{n}", size=14, color=ink, expand=True, no_wrap=True), ft.Text(when, size=13, color=ink)]),
                         padding=ft.Padding(8, pad, 8, pad),
                         border=ft.Border(bottom=ft.BorderSide(1, line))) for n in range(1, 5)]
    body = ft.Column([
        ft.Row([ft.Text(chosen["landing_page"], size=19, weight=ft.FontWeight.BOLD, color=ink, expand=True),
                *([ft.Icon(ft.Icons.HELP_OUTLINE, size=20, color="#60A5FA" if dark else "#1D4ED8",
                           tooltip="Show me how is on")] if chosen["guided_tours"] == "Enable" else [])]),
        *rows,
        *([] if member else [ft.Text(f"Showing 1-{chosen['records_per_page']} of 240", size=13, color=ink)]),
    ], spacing=2, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    return ft.Column([
        ft.Text("Preview", size=15, weight=ft.FontWeight.W_600, color=ui.muted_color()),
        ft.Container(ft.Row([sidebar, ft.Container(body, padding=14, expand=True)], spacing=0,
                            vertical_alignment=ft.CrossAxisAlignment.STRETCH),
                     bgcolor=bg, border_radius=14, border=ft.border.all(1, line), height=320, clip_behavior=ft.ClipBehavior.HARD_EDGE),
        ft.Text("Your workspace opens on the Dashboard." if member else "After you log in you land on the highlighted page.",
                size=14, color=ui.muted_color()),
    ], spacing=10)


def _preferences_card(page, ui, api, reload=None, rows=PREFERENCE_ROWS, member=False):
    """Every choice in `rows` shown as pill buttons; a click saves it for this account and the preview follows.
    Without `api` (only in tests) the choices are shown but not saved. `member` previews the Member Workspace."""
    holder = ft.Column(spacing=0)
    problem = ft.Text("", size=14, color=ft.Colors.RED_700)

    def chosen():
        return {key: preferences.get(page, key) for key in preferences.OPTIONS}

    def pick(key, value):
        problem.value, problem.color = "", ft.Colors.RED_700
        try:
            preferences.remember(page, api("PUT", "/auth/me/preferences", json={key: value}) if api else {**chosen(), key: value})
        except Exception as exc:
            problem.value = f"Couldn't save that: {exc}"
        if key == "appearance" and not problem.value:
            preferences.apply_appearance(page)
            if reload:
                reload()  # the whole workspace redraws in the new colours
                return
        fill()
        if ui.page:
            ui.page.update()

    def reset_tours(_):
        problem.value = ""
        try:
            if api:
                api("PUT", "/auth/me/preferences", json={"tours_seen": ""})
            page.sb_preferences["tours_seen"] = ""
            problem.value = "Done. Each screen's tour will play again the next time you open it."
        except Exception as exc:
            problem.value = f"Couldn't reset the tours: {exc}"
        problem.color = ui.muted_color() if problem.value.startswith("Done") else ft.Colors.RED_700
        if ui.page:
            ui.page.update()

    def restore_defaults(_):
        for key, *_ in rows:
            if preferences.get(page, key) != preferences.default(key):
                pick(key, preferences.default(key))

    def fill():
        now = chosen()
        def row(key, name, hint, icon):
            about = ft.Row([ft.Icon(icon, size=30, color=ui.accent()), ft.Column([
                ft.Text(name, size=17, weight=ft.FontWeight.W_600, color=ui.heading_color()),
                ft.Text(hint, size=14, color=ui.muted_color())], spacing=4, expand=True)],
                spacing=18, expand=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            pills = _pills(ui, key, now[key], pick)
            if key == "guided_tours":
                pills = ft.Column([pills, ft.TextButton("Reset tutorials", icon=ft.Icons.RESTART_ALT, data="reset-tours",
                                                        on_click=reset_tours)],
                                  spacing=6)
            # A phone puts the buttons under the name (a wrapping Row cannot hold the expanding text).
            content = ft.Column([about, pills], spacing=12) if ui.phone else ft.Row(
                [about, ft.Container(pills, width=400)], spacing=20, vertical_alignment=ft.CrossAxisAlignment.CENTER)
            return ft.Container(content, padding=ft.Padding(0, 18, 0, 18), border=ft.Border(bottom=ft.BorderSide(1, ui.line_color())))

        listing = ft.Column([*[row(*entry) for entry in rows], problem, ft.Row([ft.TextButton(content=ft.Row([ft.Icon(ft.Icons.SETTINGS_BACKUP_RESTORE, size=22),
                                                                                ft.Text("Restore defaults", size=15)], tight=True, spacing=8),
                                                                   on_click=restore_defaults)])], spacing=0)
        preview = _preferences_preview(ui, now, member)
        holder.controls = [listing, ft.Container(height=12), preview] if ui.phone else [
            ft.Row([ft.Container(listing, expand=True), ft.Container(preview, width=440)], spacing=32,
                   vertical_alignment=ft.CrossAxisAlignment.START)]

    fill()
    return _card(ui, "Preferences", "Only for you, on every computer you log in from.", ft.Icons.TUNE, [holder])


def _admin_link(ui, entry, open_page):
    icon, title, description, label = entry
    return ft.Container(
        content=ft.Row([
            ft.Container(
                content=ft.Icon(icon, size=22, color=ui.accent()),
                width=44, height=44, border_radius=12,
                alignment=ft.Alignment(0, 0),
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.BLUE_700),
            ),
            ft.Column([
                ft.Text(title, size=14, weight=ft.FontWeight.W_600, color=ui.link_color()),
                ui.hint(description),
            ], spacing=2, expand=True),
            # A phone keeps the width for the description; the arrow alone opens the page.
            ft.IconButton(ft.Icons.ARROW_FORWARD, icon_color=ui.accent(), on_click=lambda _: open_page(label), tooltip=f"Open {label}")
            if ui.phone else
            ft.OutlinedButton("Open", icon=ft.Icons.ARROW_FORWARD, on_click=lambda _: open_page(label), tooltip=f"Open {label}"),
        ], spacing=10 if ui.phone else 14, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding(10, 8, 10, 8),
        bgcolor=ui.tone("#F7FAFE", "#1B2430"),
        border=ft.border.all(1, ui.line_color()),
        border_radius=12,
    )


def _field(ui, label, control, width=None):
    """A configuration field with its name above it."""
    ui.style_field(control)
    control.width = width
    return ft.Column([ft.Text(label, size=13, weight=ft.FontWeight.W_600, color=ui.heading_color()), control], spacing=6, width=width)


def _toggle(ui, title, description, switch):
    return ft.Container(
        content=ft.Row([
            ft.Column([
                ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=ui.heading_color()),
                ui.hint(description),
            ], spacing=2, expand=True),
            switch,
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding(14, 10, 10, 10),
        bgcolor=ui.tone("#F7FAFE", "#1B2430"),
        border=ft.border.all(1, ui.line_color()),
        border_radius=12,
    )


def _system_configuration_card(page, ui, api, files=None):
    """`files` (a PickerFiles) lets the official logo be changed; without it the logo is only shown."""
    values = dict(DEFAULT_SYSTEM_SETTINGS)
    message = ft.Text("", size=12, visible=False)
    owner_switches = False  # once a System Owner exists, they set Maintenance Mode, Public portal, uploads and session timeout
    try:
        answer = api("GET", "/system-settings")
        stored = answer.get("settings") or {}
        owner_switches = bool(answer.get("switches_with_owner"))
        values.update({key: value for key, value in stored.items() if key in values})
    except Exception as exc:
        message.value = f"Unable to load system settings: {exc}"
        message.color = ft.Colors.RED_700
        message.visible = True

    org_name = ft.TextField(value=str(values["organization_name"]))
    system_name = ft.TextField(value=str(values["system_name"]))
    address = ft.TextField(value=str(values["organization_address"]))
    phone = ft.TextField(value=str(values["contact_phone"]), keyboard_type=ft.KeyboardType.PHONE, hint_text="e.g. 053 123 4567")
    email = ft.TextField(value=str(values["contact_email"]), keyboard_type=ft.KeyboardType.EMAIL, hint_text="e.g. sb@tolosa.gov.ph")
    support_email = ft.TextField(value=str(values["support_email"]), keyboard_type=ft.KeyboardType.EMAIL, hint_text="e.g. it@tolosa.gov.ph")
    support_phone = ft.TextField(value=str(values["support_phone"]), keyboard_type=ft.KeyboardType.PHONE, hint_text="e.g. 0917 123 4567")
    logo_box = ft.Container(width=72, height=72, alignment=ft.Alignment(0, 0), border_radius=12,
                            border=ft.border.all(1, ui.line_color()), data="logo-preview")
    logo_buttons = ft.Row(spacing=8, wrap=True)

    def show_logo(png):
        logo_box.content = (ft.Image(src_base64=png, width=64, height=64, fit=ft.ImageFit.CONTAIN) if png
                            else ft.Icon(ft.Icons.ACCOUNT_BALANCE, size=34, color=ui.muted_color()))
        logo_buttons.controls = [
            *([ft.OutlinedButton("Change logo" if png else "Upload logo", icon=ft.Icons.UPLOAD_OUTLINED, on_click=pick_logo)] if files else []),
            *([ft.TextButton("Use the seal again", on_click=remove_logo)] if png else []),
        ]

    def say(text, error=True):
        message.value, message.color, message.visible = text, ft.Colors.RED_700 if error else ft.Colors.GREEN_700, True
        page.update()

    def pick_logo(_):
        files.pick(False, logo_picked, extensions=["jpg", "jpeg", "png"])

    def logo_picked(chosen):
        if not chosen:
            return
        item = chosen[0]
        try:
            staged = (api("POST", "/documents/uploads/create_tmp_uploads",
                          json={"purpose": "avatar", "files": [{"filename": item["name"], "size": item["size"]}]}).get("files") or [{}])[0]
        except Exception as exc:
            return say(f"The logo could not be prepared for upload: {error_detail(exc)[0]}")
        if not staged.get("ok"):
            return say("Use a JPG or PNG picture.")
        say("Uploading…", error=False)
        done = []

        def on_progress(name, value, error):
            if done:
                return
            if error:
                done.append(True)
                say(f"The upload failed: {error}")
            elif upload_finished(value):
                done.append(True)
                try:
                    saved = api("POST", "/system-settings/logo", json={"tmp_name": staged["tmp_name"]})
                except Exception as exc:
                    return say(f"Unable to save the logo: {error_detail(exc)[0]}")
                show_logo((saved.get("settings") or {}).get("organization_logo") or "")
                say("Logo saved. It shows on the login page and the public homepage.", error=False)

        files.upload([(item["name"], staged["upload_url"])], on_progress)

    def remove_logo(_):
        try:
            api("DELETE", "/system-settings/logo")
        except Exception as exc:
            return say(f"Unable to remove the logo: {error_detail(exc)[0]}")
        show_logo("")
        say("The municipal seal is used again.", error=False)

    show_logo(values["organization_logo"])
    maintenance = ft.Switch(value=bool(values["maintenance_mode"]), active_color=ft.Colors.AMBER_800, tooltip="Maintenance Mode")
    public_portal = ft.Switch(value=bool(values["public_portal_enabled"]), active_color=ft.Colors.GREEN_700, tooltip="Public Portal Enabled")
    session_timeout = ft.TextField(value=str(values["session_timeout_minutes"]), suffix_text="minutes", keyboard_type=ft.KeyboardType.NUMBER)
    upload_size = ft.TextField(value=str(values["upload_max_size_mb"]), suffix_text="MB", keyboard_type=ft.KeyboardType.NUMBER)
    overdue_after = ft.TextField(value=str(values["transit_overdue_hours"]), suffix_text="hours", keyboard_type=ft.KeyboardType.NUMBER)
    allowed = set(values["allowed_file_types"] or [])
    type_boxes = [(ft.Checkbox(label=label, value=all(kind in allowed for kind in kinds), data=f"upload-{kinds[0]}"), kinds)
                  for label, kinds in UPLOAD_TYPE_CHOICES]

    def save(_):
        try:
            api("PUT", "/system-settings", json={"settings": {
                "organization_name": (org_name.value or "").strip() or DEFAULT_SYSTEM_SETTINGS["organization_name"],
                "system_name": (system_name.value or "").strip() or DEFAULT_SYSTEM_SETTINGS["system_name"],
                "organization_address": (address.value or "").strip(),
                "contact_phone": (phone.value or "").strip(),
                "contact_email": (email.value or "").strip(),
                "support_email": (support_email.value or "").strip(),
                "support_phone": (support_phone.value or "").strip(),
                **({} if owner_switches else {"maintenance_mode": bool(maintenance.value),
                                              "public_portal_enabled": bool(public_portal.value)}),
                **({} if owner_switches else {
                    "session_timeout_minutes": int(str(session_timeout.value or "60").strip() or "60"),
                    "upload_max_size_mb": int(str(upload_size.value or "25").strip() or "25"),
                    "allowed_file_types": ["pdf", *[kind for box, kinds in type_boxes if box.value for kind in kinds]]}),
                "transit_overdue_hours": int(str(overdue_after.value or "24").strip() or "24"),
            }})
            message.value, message.color = "System settings saved.", ft.Colors.GREEN_700
        except ValueError:
            message.value, message.color = "Session timeout, upload size and overdue hours must be whole numbers.", ft.Colors.RED_700
        except Exception as exc:
            message.value, message.color = f"Unable to save system settings: {str(exc)[:180]}", ft.Colors.RED_700
        message.visible = True
        page.update()

    def group(text):
        return ft.Text(text.upper(), size=11, weight=ft.FontWeight.BOLD, color=ui.muted_color(), style=ft.TextStyle(letter_spacing=1))

    return _card(ui, "System Configuration", "Application-wide settings.", ft.Icons.SETTINGS_APPLICATIONS_OUTLINED, [
        group("Organization Information"),
        ft.ResponsiveRow([
            ft.Container(_field(ui, "Organization Name", org_name), col={"xs": 12, "md": 5}),
            ft.Container(_field(ui, "System Name", system_name), col={"xs": 12, "md": 7}),
            ft.Container(_field(ui, "Address", address), col={"xs": 12, "md": 12}),
            ft.Container(_field(ui, "Contact Number", phone), col={"xs": 12, "md": 5}),
            ft.Container(_field(ui, "Email", email), col={"xs": 12, "md": 7}),
        ], spacing=12, run_spacing=12),
        ft.Row([logo_box, ft.Column([ft.Text("Official Logo", size=13, weight=ft.FontWeight.W_600, color=ui.heading_color()),
                                     ft.Text("Shown on the login page and the public homepage instead of the seal. JPG or PNG.",
                                             size=12, color=ui.muted_color()),
                                     logo_buttons], spacing=4, expand=True)],
               spacing=14, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        group("Technical Support"),
        ft.ResponsiveRow([
            ft.Container(_field(ui, "Support Email", support_email), col={"xs": 12, "md": 7}),
            ft.Container(_field(ui, "Support Phone", support_phone), col={"xs": 12, "md": 5}),
        ], spacing=12, run_spacing=12),
        _note(ui, "Who staff contact when the system has a problem. Everyone sees it in Settings → About."),
        group("Operational Controls"),
        *([_note(ui, f"Maintenance Mode is {'on' if values['maintenance_mode'] else 'off'} and the Public portal is "
                     f"{'open' if values['public_portal_enabled'] else 'closed'}. The System Owner sets both.")] if owner_switches else [
        _toggle(ui, "Maintenance Mode", "While it is on, only Administrators can log in. Everyone else is "
                                       "signed out at their next click, and the public homepage says so.", maintenance),
        _toggle(ui, "Public Portal Enabled", "Whether the public homepage and document tracking are open.", public_portal)]),
        group("Tracking Deadlines"),
        ft.Row([_field(ui, "Overdue after", overdue_after, width=200)], wrap=True),
        _note(ui, "A document sent to another office and not yet received counts as overdue after this long. "
                  "It is flagged in QR Tracking, the Office Dashboard and notifications."),
        *([] if owner_switches else [
        group("PDF Upload Settings"),
        ft.Row([_field(ui, "Max Upload Size", upload_size, width=200)], wrap=True),
        ft.Text("Besides PDF, staff may upload:", size=13, color=ui.body_color()),
        *[box for box, _ in type_boxes],
        _note(ui, "PDF is always allowed. Photos and scans are saved as PDFs. Turning a type off stops new uploads of it; "
                  "files already uploaded stay."),
        group("Session Settings"),
        ft.Row([_field(ui, "Session Timeout", session_timeout, width=200)], wrap=True)]),
        message,
        ft.Row([
            ft.FilledButton("Save system settings", icon=ft.Icons.SAVE_OUTLINED, on_click=save, height=44),
        ], alignment=ft.MainAxisAlignment.END),
    ])


def _retention_card(page, ui, api):
    """How long each document type is kept after it is archived, before it is due for deletion."""
    retention = dict(DEFAULT_RETENTION_MONTHS)
    message = ft.Text("", size=12, visible=False)
    try:
        answer = api("GET", "/system-settings")
        if answer.get("switches_with_owner"):  # the System Owner sets retention (#212)
            return _card(ui, "Document Retention", "How long archived documents are kept before they are due for deletion.",
                         ft.Icons.AUTO_DELETE_OUTLINED, [_note(ui, "The System Owner sets how long archived documents are kept.")])
        stored = (answer.get("settings") or {}).get("retention_months") or {}
        retention.update({key: value for key, value in stored.items() if key in retention})
    except Exception as exc:
        message.value, message.color, message.visible = f"Unable to load retention periods: {exc}", ft.Colors.RED_700, True

    controls = {}

    def type_row(document_type, months):
        unit_value = "Permanent" if months is None else "Years" if months % 12 == 0 else "Months"
        amount = ft.TextField(value="" if months is None else str(months // 12 if unit_value == "Years" else months),
                              keyboard_type=ft.KeyboardType.NUMBER, disabled=months is None)
        unit = ft.Dropdown(value=unit_value, options=[ft.dropdown.Option(key=name, text=name) for name in RETENTION_UNITS])

        def unit_changed(_):
            amount.disabled = unit.value == "Permanent"
            page.update()

        setattr(unit, DROPDOWN_EVENT, unit_changed)
        controls[document_type] = (amount, unit)
        name = ft.Text(document_type, size=13, weight=ft.FontWeight.W_600, color=ui.heading_color(), width=None if ui.phone else LABEL_WIDTH)
        fields = [_field(ui, "Keep for", amount, width=110), _field(ui, "Unit", unit, width=160)]
        if ui.phone:
            # The type's name above its two fields, so the fields stay side by side.
            return ft.Column([name, ft.Row(fields, spacing=12)], spacing=6)
        return ft.Row([name, *fields], spacing=12, wrap=True, vertical_alignment=ft.CrossAxisAlignment.END)

    def save(_):
        months = {}
        for document_type, (amount, unit) in controls.items():
            if unit.value == "Permanent":
                months[document_type] = None
                continue
            try:
                value = int(str(amount.value or "").strip())
            except ValueError:
                value = 0
            if value < 1:
                message.value, message.color, message.visible = f"Type how long a {document_type} is kept, or choose Permanent.", ft.Colors.RED_700, True
                page.update()
                return
            months[document_type] = value * 12 if unit.value == "Years" else value
        try:
            api("PUT", "/system-settings", json={"settings": {"retention_months": months}})
            message.value, message.color = "Retention periods saved.", ft.Colors.GREEN_700
        except Exception as exc:
            message.value, message.color = f"Unable to save retention periods: {str(exc)[:180]}", ft.Colors.RED_700
        message.visible = True
        page.update()

    return _card(ui, "Document Retention", "How long archived documents are kept before they are due for deletion.", ft.Icons.AUTO_DELETE_OUTLINED, [
        *[type_row(document_type, months) for document_type, months in retention.items()],
        _note(ui, "The time counts from the day a document is archived. When it ends, everyone who may delete documents "
                  "is asked to delete it or keep it longer. Nothing is deleted on its own."),
        message,
        ft.Row([
            ft.FilledButton("Save retention periods", icon=ft.Icons.SAVE_OUTLINED, on_click=save, height=44),
        ], alignment=ft.MainAxisAlignment.END),
    ])


def size_text(size):
    """Bytes as "12.3 MB"."""
    if size is None:
        return "Unknown"
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:,} bytes" if unit == "bytes" else f"{size:.1f} {unit}"
        size /= 1024


def _storage_card(page, ui, api):
    """Storage Management: how much the uploaded documents take, the free disk space, and files out of step."""
    holder = ft.Column(spacing=12)
    message = ft.Text("", size=12, visible=False)

    def fill():
        try:
            report = api("GET", "/storage/diagnostics") or {}
        except Exception as exc:
            holder.controls = [ui.empty_box(f"Couldn't measure storage: {exc}"), message]
            return
        info, counts = report.get("storage") or {}, report.get("summary") or {}
        missing, unlinked = counts.get("missing_files_count", 0), counts.get("orphan_files_count", 0)
        holder.controls = [
            _row(ui, "Uploaded documents", _value(ui, f"{info.get('stored_document_files', 0)} files · "
                                                      f"{size_text(info.get('document_storage_bytes'))}")),
            _row(ui, "Temporary uploads", _value(ui, f"{info.get('temporary_upload_files', 0)} files · "
                                                     f"{size_text(info.get('temporary_upload_storage_bytes'))}")),
            _row(ui, "Free disk space", _value(ui, size_text(info.get("available_disk_bytes")))),
            _row(ui, "Missing files", _value(ui, f"{missing} document file{'s' if missing != 1 else ''} not found on disk",
                                             ft.Colors.RED_700 if missing else None)),
            _row(ui, "Unlinked files", _value(ui, f"{unlinked} file{'s' if unlinked != 1 else ''} on disk that no document uses")),
            _note(ui, "Temporary uploads are files picked during registration that were never saved. "
                      "Clearing them removes only those older than a day."),
            message,
            ft.Row([ft.OutlinedButton("Refresh", icon=ft.Icons.REFRESH, on_click=refresh, height=44),
                    ft.FilledButton("Clear temporary uploads", icon=ft.Icons.CLEANING_SERVICES_OUTLINED, on_click=clear,
                                    height=44, data="clear-temp")],
                   alignment=ft.MainAxisAlignment.END, spacing=10, wrap=True),
        ]

    def refresh(_=None):
        message.visible = False
        fill()
        page.update()

    def clear(_):
        try:
            removed = (api("POST", "/storage/cleanup-temp", json={"confirm": True, "max_age_hours": 24}) or {}).get("removed_count", 0)
            message.value, message.color = f"Cleared {removed} temporary file{'s' if removed != 1 else ''}.", ft.Colors.GREEN_700
        except Exception as exc:
            message.value, message.color = f"Couldn't clear them: {str(exc)[:180]}", ft.Colors.RED_700
        fill()
        message.visible = True
        page.update()

    fill()
    return _card(ui, "Storage Management", "Uploaded documents and the space left on this computer.", ft.Icons.STORAGE_OUTLINED, [holder])


def _system_information_card(ui, api):
    try:
        health = api("GET", "/system-health")
    except Exception as exc:
        rows = [_row(ui, "Backend", _status(ui, "unavailable")), _note(ui, f"Unable to load system information: {exc}", ft.Icons.ERROR_OUTLINE)]
    else:
        components = health.get("components") or {}
        backup = components.get("backup") or {}
        backup_detail = backup.get("detail") if isinstance(backup.get("detail"), dict) else {}
        rows = [
            _row(ui, "Overall", _status(ui, health.get("status"))),
            _row(ui, "Backend", _status(ui, "operational")),
            _row(ui, "Database", _status(ui, (components.get("database") or {}).get("status"))),
            _row(ui, "Document storage", _status(ui, (components.get("storage") or {}).get("status"))),
            _row(ui, "Backups", _status(ui, backup.get("status"))),
            _row(ui, "Last backup", _value(ui, format_datetime(backup_detail.get("last_backup_at")) if backup_detail.get("last_backup_at") else "None recorded")),
            *[_note(ui, problem, ft.Icons.WARNING_AMBER) for problem in backup_detail.get("problems") or []],
            _row(ui, "Migration version", _value(ui, health.get("migration_version") or "Not recorded")),
            _row(ui, "Maintenance mode", _value(ui, "On" if health.get("maintenance_mode") else "Off")),
            _row(ui, "Checked", _value(ui, format_datetime(health.get("generated_at")))),
        ]
    return _card(ui, "System Information", "Backend, database and migration status.", ft.Icons.INFO_OUTLINE, rows)


def about_card(page, ui, api=None, audience="staff"):
    """What the system is, its version and changes, the user manual, privacy, terms, and whom to ask for help.
    `audience` picks the manual ("staff" or "member"); the release notes are the staff's, so only they see them."""
    site = {}
    if api:
        try:
            site = api("GET", "/public/site") or {}
        except Exception:
            pass  # the name and support contact fall back to the defaults
    support = [value for value in (site.get("support_email"), site.get("support_phone")) if value]
    manual = ft.Column([help_body(audience, ui.heading_color(), ui.body_color(), ui.muted_color(),
                                  lambda content: ft.Container(content, padding=14, border_radius=12,
                                                               border=ft.border.all(1, ui.line_color())))],
                       visible=False)

    def toggle_manual(button):
        manual.visible = not manual.visible
        button.text = "Hide user manual" if manual.visible else "Open user manual"
        page.update()

    manual_button = ft.OutlinedButton("Open user manual", icon=ft.Icons.MENU_BOOK_OUTLINED,
                                      on_click=lambda e: toggle_manual(e.control))
    return _card(ui, "About This System", site.get("organization_name") or DEFAULT_SYSTEM_SETTINGS["organization_name"],
                 ft.Icons.INFO_OUTLINE, [
        ft.Text(site.get("system_name") or DEFAULT_SYSTEM_SETTINGS["system_name"], size=16, weight=ft.FontWeight.W_600,
                color=ui.heading_color()),
        ft.Text(SYSTEM_DESCRIPTION, size=13, color=ui.body_color()),
        _row(ui, "Version", _value(ui, VERSION)),
        _row(ui, "Technical support", _value(ui, " · ".join(support) if support else "Not set yet. Ask an Administrator.")),
        *([] if audience != "staff" else [
            ft.Text("Release notes", size=13, weight=ft.FontWeight.W_600, color=ui.heading_color()),
            *[ft.Row([ft.Text(day, size=12, color=ui.muted_color(), width=60),
                      ft.Text(f"{title}: {text}", size=12, color=ui.body_color(), expand=True)],
                     vertical_alignment=ft.CrossAxisAlignment.START) for day, title, text in WHATS_NEW]]),
        ft.Row([
            manual_button,
            ft.OutlinedButton("Privacy notice", icon=ft.Icons.PRIVACY_TIP_OUTLINED, on_click=lambda _: page.launch_url(browser_url("/privacy"))),
            ft.OutlinedButton("Terms of use", icon=ft.Icons.GAVEL_OUTLINED, on_click=lambda _: page.launch_url(browser_url("/terms"))),
        ], spacing=8, wrap=True),
        manual,
    ])


def share_system_card(page, ui, api):
    """The system's link and QR code, to share with others: copy the link, or open the QR image to copy or save it."""
    try:
        link = api("GET", "/system-link")
        link["url"], link["qr_png_base64"], link["qr_image_url"]  # a reply without them is unusable
    except Exception as exc:
        return _card(ui, "Share the System", "Its link and QR code.", ft.Icons.QR_CODE_2, [
            _note(ui, f"Unable to load the system's link: {exc}", ft.Icons.ERROR_OUTLINE)])
    copied = ft.Text("", size=12, color=ft.Colors.GREEN_700)

    def copy(_):
        page.set_clipboard(link["url"])
        copied.value = "Link copied."
        page.update()

    return _card(ui, "Share the System", "Anyone with the link or QR code can open the system.", ft.Icons.QR_CODE_2, [
        ft.Row([
            ft.Container(ft.Image(src_base64=link["qr_png_base64"], width=160, height=160), bgcolor=ft.Colors.WHITE,
                         border_radius=12, padding=6),
            ft.Column([
                ft.Text(link["url"], size=13, weight=ft.FontWeight.W_600, color=ui.heading_color(), selectable=True),
                ft.Row([
                    ft.OutlinedButton("Copy link", icon=ft.Icons.COPY, on_click=copy),
                    ft.OutlinedButton("Open QR image", icon=ft.Icons.OPEN_IN_NEW,
                                      on_click=lambda _: page.launch_url(link["qr_image_url"])),
                ], spacing=8, wrap=True),
                copied,
            ], spacing=10, expand=True),
        ], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER),  # not wrap: an expanding column in a wrapping row draws as a gray box
        _note(ui, "Open the QR image to copy or save it, then paste it in a message or print it."),
    ])
