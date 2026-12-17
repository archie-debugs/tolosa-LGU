"""My Account: your profile header, then Overview, Personal info, Security and Access & permissions tabs."""

import flet as ft

from frontend.admin.settings import format_datetime, profile_picture
from frontend.admin.tracking_ui import TrackingWidgets, local_time

BAND = "#1D4ED8"
# What an employee's permissions are grouped under on the Access & permissions tab.
PERMISSION_GROUPS = [
    ("Dashboard", ["view_dashboard", "view_analytics"]),
    ("Documents", ["view_documents", "search_documents", "filter_documents", "view_document_details", "register_documents",
                   "edit_documents", "archive_documents", "restore_documents", "download_documents", "print_documents"]),
    ("QR Code", ["generate_qr_codes", "print_qr_codes", "view_qr_tracking"]),
    ("Today's Documents", ["set_documents_for_sb_members"]),
    ("Audit Logs", ["view_audit_logs", "export_audit_logs"]),
    ("Analytics", ["view_analytics", "export_analytics"]),
]


def _date(value):
    moment = local_time(value) if value else None
    return moment.strftime("%B %d, %Y") if moment else "Not provided"


def build_my_account_view(page, *, profile, pages, edit_profile, change_password, open_settings=None, two_step=None):
    """`profile` is GET /auth/me. `pages` are the sidebar pages this account can open.
    `edit_profile()` and `change_password()` open their dialogs; `open_settings()` goes to Settings (the breadcrumb).
    `two_step` is the two-step login row, for the accounts that have it (Super Administrators)."""
    ui = TrackingWidgets(page)
    heading, body, muted, line = ui.heading_color(), ui.body_color(), ui.muted_color(), ui.line_color()
    role = profile.get("role") or "Employee"
    status = (profile.get("status") or "Active").title()
    full_access = role == "Super Administrator"

    def card(title, controls, action=None, subtitle=None):
        head = ft.Column([ft.Text(title, size=15, weight=ft.FontWeight.BOLD, color=heading),
                          *([ft.Text(subtitle, size=12, color=muted)] if subtitle else [])], spacing=2, expand=True)
        return ft.Container(
            ft.Column([ft.Row([head, *([action] if action else [])], vertical_alignment=ft.CrossAxisAlignment.START), *controls],
                      spacing=14),
            padding=20, bgcolor=ui.card_color(), border=ft.border.all(1, line), border_radius=14,
        )

    def pill_button(text, on_click):
        return ft.OutlinedButton(text, on_click=on_click, style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=20)))

    def field(label, value, col=None):
        return ft.Column([ft.Text(label, size=11, color=muted),
                          value if isinstance(value, ft.Control) else ft.Text(value, size=13, weight=ft.FontWeight.W_500, color=body)],
                         spacing=3, col=col or {"xs": 12, "sm": 6})

    def line_row(label, value):
        return ft.Container(ft.Row([ft.Text(label, size=13, color=muted, expand=True),
                                    value if isinstance(value, ft.Control) else ft.Text(value, size=13, weight=ft.FontWeight.W_600, color=body)],
                                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            padding=ft.Padding(0, 10, 0, 10), border=ft.Border(top=ft.BorderSide(1, line)))

    def email_value():
        verified = ui.chip("Verified", ft.Colors.GREEN_700) if profile.get("email_verified") else ui.chip("Not verified", ft.Colors.AMBER_800)
        return ft.Row([ft.Text(profile.get("email") or "Not provided", size=13, weight=ft.FontWeight.W_500, color=body), verified],
                      spacing=8, wrap=True)

    two_step_on = bool(profile.get("two_step_enabled"))
    two_step_text = ft.Text("On" if two_step_on else "Off", size=13, weight=ft.FontWeight.W_600,
                            color=ft.Colors.GREEN_700 if two_step_on else ft.Colors.RED_700)

    # ----- the header -----
    band = ft.Container(
        ft.Row([
            ft.OutlinedButton("Change password", on_click=lambda _: change_password(), style=ft.ButtonStyle(
                color=ft.Colors.WHITE, bgcolor=ft.Colors.with_opacity(0.15, ft.Colors.WHITE),
                side=ft.BorderSide(1, ft.Colors.with_opacity(0.5, ft.Colors.WHITE)), shape=ft.RoundedRectangleBorder(radius=20))),
            ft.FilledButton("Edit profile", on_click=lambda _: edit_profile(), style=ft.ButtonStyle(
                color=BAND, bgcolor=ft.Colors.WHITE, shape=ft.RoundedRectangleBorder(radius=20))),
        ], spacing=10, alignment=ft.MainAxisAlignment.END, wrap=True),
        height=96, padding=ft.Padding(20, 16, 20, 16), bgcolor=BAND, alignment=ft.alignment.top_right,
    )
    picture = ft.Container(profile_picture(profile, size=96), border=ft.border.all(4, ui.card_color()), border_radius=52)
    identity = ft.Row([
        ft.Container(width=124),  # room for the picture that overlaps the band
        ft.Column([
            ft.Text(profile.get("full_name") or profile.get("username") or "Not provided", size=22, weight=ft.FontWeight.BOLD, color=heading),
            ft.Text(f"@{profile.get('username') or '-'}" + (f"   {profile['email']}" if profile.get("email") else ""), size=13, color=muted),
        ], spacing=2, expand=True),
        ft.Row([ui.chip(role, ft.Colors.BLUE_700), ui.chip(f"● {status}", ft.Colors.GREEN_700 if status == "Active" else ft.Colors.RED_700)],
               spacing=6),
    ], vertical_alignment=ft.CrossAxisAlignment.CENTER)
    facts = ft.ResponsiveRow([
        ft.Container(field(label, value, col={}), col={"xs": 6, "md": 3}, padding=ft.Padding(16, 12, 16, 12),
                     border=ft.Border(left=ft.BorderSide(1, line)) if i else None)
        for i, (label, value) in enumerate([
            ("Account ID", f"#{profile.get('id') or '-'}"), ("Role", role),
            ("Member since", _date(profile.get("created_at"))), ("Last login", format_datetime(profile.get("last_login"))),
        ])
    ], spacing=0, run_spacing=0)
    header = ft.Container(
        ft.Column([
            ft.Stack([
                ft.Column([band, ft.Container(identity, padding=ft.Padding(24, 14, 24, 16))], spacing=0),
                ft.Container(picture, left=24, top=48),
            ]),
            ft.Container(facts, border=ft.Border(top=ft.BorderSide(1, line))),
        ], spacing=0),
        bgcolor=ui.card_color(), border=ft.border.all(1, line), border_radius=14, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        data="tour-account-header",  # what "Show me how" lights up
    )

    # ----- the tabs' cards -----
    def personal_card(full):
        rows = [field("Full name", profile.get("full_name") or "Not provided"), field("Username", profile.get("username") or "-"),
                field("Email", email_value() if full else profile.get("email") or "Not provided"),
                field("Phone number", (profile.get("phone") + (" · Verified" if profile.get("phone_verified") else " · Not verified yet"))
                      if profile.get("phone") else "No phone number yet")]
        if full:
            rows += [field("Office", profile.get("office") or "Not assigned"), field("Role", role)]
        return card("Personal information", [ft.ResponsiveRow(rows, spacing=16, run_spacing=14)],
                    action=pill_button("Edit", lambda _: edit_profile()),
                    subtitle="Your username, role and office are managed by a Super Administrator." if full else None)

    def security_card(full):
        rows = [line_row("Password", "••••••••" if not full else ft.Row([
                    ft.Text("••••••••", size=13, color=body), pill_button("Change password", lambda _: change_password())], spacing=12))]
        if full and two_step is not None:
            rows.append(ft.Container(two_step, padding=ft.Padding(0, 10, 0, 10), border=ft.Border(top=ft.BorderSide(1, line))))
        else:
            rows.append(line_row("Two-step verification", two_step_text))
        rows.append(line_row("Last login", format_datetime(profile.get("last_login"))))
        if full:
            rows.append(ft.Text("Changing your password signs you out on every other device.", size=12, color=muted))
        return card("Security", rows, action=None if full else pill_button("Manage", lambda _: choose(2)))

    def access_card(full):
        chips = [ft.Container(ft.Text(name, size=12, color=body), padding=ft.Padding(12, 6, 12, 6), border_radius=16,
                              bgcolor=ui.tone("#F1F5F9", "#1B2430"), border=ft.border.all(1, line)) for name in pages]
        subtitle = (f"{role} has full access to every module." if full_access
                    else f"The pages your {role} account can open.")
        controls = [ft.Row(chips or [ft.Text("No pages yet.", size=12, color=muted)], spacing=8, run_spacing=8, wrap=True)]
        if full:
            controls.append(line_row("Account status", status))
            if not full_access:
                held = set(profile.get("permissions") or [])
                for group, names in PERMISSION_GROUPS:
                    mine = [name.replace("_", " ").capitalize() for name in names if name in held]
                    controls.append(ft.Column([
                        ft.Text(group, size=12, weight=ft.FontWeight.BOLD, color=body),
                        ft.Row([ui.chip(name, ft.Colors.GREEN_700) for name in mine] or [ft.Text("None", size=12, color=muted)],
                               spacing=6, run_spacing=6, wrap=True),
                    ], spacing=6))
        return card("Access & permissions", controls, subtitle=subtitle,
                    action=None if full else pill_button("View details", lambda _: choose(3)))

    tabs = [
        ("Overview", [ft.ResponsiveRow([ft.Container(personal_card(False), col={"xs": 12, "lg": 6}),
                                        ft.Container(security_card(False), col={"xs": 12, "lg": 6})], spacing=16, run_spacing=16),
                      access_card(False)]),
        ("Personal info", [personal_card(True)]),
        ("Security", [security_card(True)]),
        ("Access & permissions", [access_card(True)]),
    ]
    panels = [ft.Column(cards, spacing=16, visible=i == 0, data=f"account-tab:{label}") for i, (label, cards) in enumerate(tabs)]
    labels = []

    def choose(index):
        for i, (panel, label) in enumerate(zip(panels, labels)):
            panel.visible = i == index
            paint(label, i == index)
        if page:
            page.update()

    def paint(label, active):
        label.content.color = ui.link_color() if active else muted
        label.content.weight = ft.FontWeight.W_600 if active else ft.FontWeight.W_500
        label.border = ft.Border(bottom=ft.BorderSide(2, ui.link_color() if active else ft.Colors.TRANSPARENT))

    for i, (label, _) in enumerate(tabs):
        tab = ft.Container(ft.Text(label, size=13), padding=ft.Padding(12, 10, 12, 10), on_click=lambda _, i=i: choose(i), ink=True)
        paint(tab, i == 0)
        labels.append(tab)

    crumb = ft.Row([
        ft.TextButton("Settings", on_click=lambda _: open_settings(), style=ft.ButtonStyle(padding=0, color=muted)) if open_settings
        else ft.Text("Settings", size=12, color=muted),
        ft.Text("›", size=12, color=muted),
        ft.Text("My Account", size=12, weight=ft.FontWeight.W_600, color=heading),
    ], spacing=6)
    return ft.Column([
        crumb,
        header,
        ft.Container(ft.Row(labels, spacing=4, scroll=ft.ScrollMode.AUTO), border=ft.Border(bottom=ft.BorderSide(1, line)),
                     data="tour-account-tabs"),
        *panels,
    ], spacing=16)
