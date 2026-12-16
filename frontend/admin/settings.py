"""Settings: one page for Super Administrators and one for Employees.

The backend decides what each role may do; these pages only show the controls the role can use.
Nobody changes their own role, office or permissions here: a Super Administrator sets those in Users & Roles.
"""

import inspect

import flet as ft

from frontend.admin.edit_profile import profile_changes
from frontend.admin.registration import _field_style, _primary_button, error_detail, upload_finished

from frontend.admin.tracking_ui import TrackingWidgets, local_time

LABEL_WIDTH = 150
# Newer Flet versions renamed the dropdown's change event to on_select.
DROPDOWN_EVENT = "on_select" if "on_select" in inspect.signature(ft.Dropdown.__init__).parameters else "on_change"
# What each document type is kept for after it is archived, until a Super Administrator changes it; None is permanent.
DEFAULT_RETENTION_MONTHS = {"Ordinance": None, "Resolution": 120, "Letter Request": 10}
RETENTION_UNITS = ("Years", "Months", "Permanent")

DEFAULT_SYSTEM_SETTINGS = {
    "organization_name": "LGU Tolosa",
    "system_name": "LGU Tolosa Legislative Document Tracking System",
    "public_portal_enabled": True,
    "maintenance_mode": False,
    "session_timeout_minutes": 60,
    "upload_max_size_mb": 25,
}

# Pages a Super Administrator reaches from Settings: (icon, heading, what it is for, sidebar label).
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
    return local.strftime("%b %d, %Y %I:%M %p") if local else "Not recorded"


def initials(profile):
    name = profile.get("full_name") or profile.get("username") or "?"
    return "".join(part[0] for part in name.split()[:2]).upper() or "?"


def build_employee_settings_view(page, *, profile, change_password, api=None, files=None, reload=None, profile_saved=None):
    """`profile` is GET /auth/me. `change_password()` opens the existing dialog.
    With `api` the profile's name and email can be saved (then `profile_saved(account)`) and the system's link and
    QR code shared; with `files` (a PickerFiles) and `reload()` (rebuilds Settings) also the picture and email verification."""
    ui = TrackingWidgets(page)
    return _settings_page(ui, "Manage your profile, password and preferences.", [
        ("Profile", [_profile_card(page, ui, profile, api, profile_saved or (reload and (lambda _: reload())),
                                   note="Your role, office and permissions are managed by a Super Administrator.",
                                   account=_Account(page, api, files, reload) if api and files and reload else None)]),
        ("Security", [_card(ui, "Change Password", "Keep your account secure.", ft.Icons.LOCK_RESET, [
            _row(ui, "Password", ft.OutlinedButton("Change password", icon=ft.Icons.LOCK_RESET, on_click=lambda _: change_password())),
            _note(ui, "Changing your password signs you out on every other device."),
        ]),
        _card(ui, "Personal Security", "Your recent sign-in activity.", ft.Icons.SHIELD_OUTLINED, [
            _row(ui, "Last login", _value(ui, format_datetime(profile.get("last_login")))),
            _row(ui, "Account status", _status(ui, profile.get("status") or "Active")),
            _note(ui, "If you see a sign-in you don't recognise, change your password and tell a Super Administrator.", ft.Icons.WARNING_AMBER),
        ])]),
        ("Preferences", [_preferences_card(ui)]),
        *([("Share", [share_system_card(page, ui, api)])] if api else []),
    ])


def build_super_admin_settings_view(page, *, api, profile, change_password, two_step, open_page, pages,
                                    files=None, reload=None, profile_saved=None):
    """`api(method, path, **kwargs)` returns parsed JSON or raises with the backend's detail.
    `two_step` is the two-step login row. `open_page(label)` opens a sidebar page; `pages` are the labels this user has.
    `files` (a PickerFiles) and `reload()` (rebuilds Settings) add the profile picture and email verification.
    Saving the profile calls `profile_saved(account)`, or else `reload()`."""
    ui = TrackingWidgets(page)
    links = [entry for entry in ADMIN_PAGES if entry[3] in pages]
    return _settings_page(ui, "Manage your account, administration and system configuration.", [
        ("Profile", [_profile_card(page, ui, profile, api, profile_saved or (reload and (lambda _: reload())),
                                   account=_Account(page, api, files, reload) if files and reload else None)]),
        ("Security", [_card(ui, "Security & Sessions", "Your password, two-step login and sign-ins.", ft.Icons.SHIELD_OUTLINED, [
            _row(ui, "Password", ft.OutlinedButton("Change password", icon=ft.Icons.LOCK_RESET, on_click=lambda _: change_password())),
            two_step,
            _row(ui, "Last login", _value(ui, format_datetime(profile.get("last_login")))),
            _note(ui, "Changing your password signs you out on every other device. See everyone's sessions in Active Sessions."),
        ])]),
        ("Preferences", [_preferences_card(ui)]),
        ("Administration", [_card(ui, "Administration", "User, office, session and audit management have their own pages.",
                                  ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED, [_admin_link(ui, entry, open_page) for entry in links] or [
                                      ui.empty_box("Your account has none of the administration pages.")])]),
        ("System", [_system_configuration_card(page, ui, api), _retention_card(page, ui, api)]),
        ("About", [share_system_card(page, ui, api), _system_information_card(ui, api)]),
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
        text = ("Your account was made with a temporary email. Change it above to your own Gmail or Google "
                "email and Save profile, then verify it here with Google.")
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


def _profile_card(page, ui, profile, api, saved, note=None, account=None):
    """Your picture, name and email to change in place, and what a Super Administrator manages, read-only.
    `saved(account)` runs once the backend has saved them."""
    style = _field_style(ui)
    temporary = bool(profile.get("email_temporary"))
    # A temporary email starts the box empty, so the user types their own.
    start = {"name": profile.get("full_name") or "", "email": "" if temporary else profile.get("email") or ""}
    name = ft.TextField(hint_text="e.g. Juan Dela Cruz", value=start["name"], **style)
    email = ft.TextField(hint_text="yourname@gmail.com", value=start["email"], **style)
    message = ft.Text("", size=12, color=ft.Colors.RED_700, visible=False)

    def read_only(value):
        return ft.TextField(value=value, read_only=True, **{**style,
                                                            "bgcolor": ui.tone("#F4F6F9", "#1B2430")})

    def say(text):
        message.value, message.visible = text, bool(text)
        page.update()

    def cancel(_):
        name.value, email.value = start["name"], start["email"]
        say("")

    def save(_):
        changes, problem = profile_changes(profile, name.value, email.value)
        if problem:
            return say(problem)
        if not api:
            return say("Saving is not available here.")
        try:
            account_now = api("PUT", "/auth/me", json=changes)
        except Exception as exc:
            return say(error_detail(exc)[0])
        if saved:
            saved(account_now)

    photo = [profile_picture(profile)]
    if account:
        photo += [
            ft.OutlinedButton("Upload new photo", on_click=account.pick_picture,
                              style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10))),
            *([ft.TextButton("Remove", on_click=account.remove_picture)] if profile.get("avatar") else []),
            ft.Text("JPG or PNG.", size=12, color=ui.muted_color()),
        ]
    hint = "You can change your name and email."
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
                _labelled_field(ui, "Full name", name),
                _labelled_field(ui, "Email", email, ft.Row([_email_status(ui, profile)])),
                _labelled_field(ui, "Username", read_only(profile.get("username") or "Not provided")),
                _labelled_field(ui, "Account created", read_only(format_datetime(profile.get("created_at")))),
                _labelled_field(ui, "Role", read_only(profile.get("role") or "Not provided")),
                _labelled_field(ui, "Office", read_only(profile.get("office") or "Not assigned")),
            ], spacing=16, run_spacing=16),
            *([_verify_email_box(ui, profile, account)] if account and not profile.get("email_verified") else []),
            *([account.message] if account else []),
            message,
            _note(ui, hint),
            ft.Divider(height=1, color=ui.line_color()),
            ft.Row([
                ft.OutlinedButton("Cancel", on_click=cancel, height=44, style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=10))),
                _primary_button("Save profile", None, save),
            ], spacing=10, alignment=ft.MainAxisAlignment.END),
        ], spacing=20),
        padding=24,
        bgcolor=ui.card_color(),
        border=ft.border.all(1, ui.line_color()),
        border_radius=18,
    )


def _preferences_card(ui):
    return _card(ui, "Preferences", "How the workspace looks on this device.", ft.Icons.PALETTE_OUTLINED, [
        _row(ui, "Night mode", _value(ui, "Switch it on or off from your profile menu at the top right.")),
    ])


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


def _system_configuration_card(page, ui, api):
    values = dict(DEFAULT_SYSTEM_SETTINGS)
    message = ft.Text("", size=12, visible=False)
    try:
        stored = api("GET", "/system-settings").get("settings") or {}
        values.update({key: value for key, value in stored.items() if key in values})
    except Exception as exc:
        message.value = f"Unable to load system settings: {exc}"
        message.color = ft.Colors.RED_700
        message.visible = True

    org_name = ft.TextField(value=str(values["organization_name"]))
    system_name = ft.TextField(value=str(values["system_name"]))
    maintenance = ft.Switch(value=bool(values["maintenance_mode"]), active_color=ft.Colors.AMBER_800, tooltip="Maintenance Mode")
    public_portal = ft.Switch(value=bool(values["public_portal_enabled"]), active_color=ft.Colors.GREEN_700, tooltip="Public Portal Enabled")
    session_timeout = ft.TextField(value=str(values["session_timeout_minutes"]), suffix_text="minutes", keyboard_type=ft.KeyboardType.NUMBER)
    upload_size = ft.TextField(value=str(values["upload_max_size_mb"]), suffix_text="MB", keyboard_type=ft.KeyboardType.NUMBER)

    def save(_):
        try:
            api("PUT", "/system-settings", json={"settings": {
                "organization_name": (org_name.value or "").strip() or DEFAULT_SYSTEM_SETTINGS["organization_name"],
                "system_name": (system_name.value or "").strip() or DEFAULT_SYSTEM_SETTINGS["system_name"],
                "maintenance_mode": bool(maintenance.value),
                "public_portal_enabled": bool(public_portal.value),
                "session_timeout_minutes": int(str(session_timeout.value or "60").strip() or "60"),
                "upload_max_size_mb": int(str(upload_size.value or "25").strip() or "25"),
            }})
            message.value, message.color = "System settings saved.", ft.Colors.GREEN_700
        except ValueError:
            message.value, message.color = "Session timeout and upload size must be whole numbers.", ft.Colors.RED_700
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
        ], spacing=12, run_spacing=12),
        group("Operational Controls"),
        _toggle(ui, "Maintenance Mode", "Reported as under maintenance in System Information while it is on.", maintenance),
        _toggle(ui, "Public Portal Enabled", "Whether the public homepage and document tracking are open.", public_portal),
        group("Storage and Session Settings"),
        ft.Row([
            _field(ui, "Session Timeout", session_timeout, width=200),
            _field(ui, "Max Upload Size", upload_size, width=200),
        ], wrap=True, spacing=16, run_spacing=12),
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
        stored = (api("GET", "/system-settings").get("settings") or {}).get("retention_months") or {}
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
