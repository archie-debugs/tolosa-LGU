"""The owner's screens (#206): a red side menu and, for now, Status (#210). Look: prototype A
(branch prototype/system-owner). Administrators, Backups, Settings and the Owner log join the menu in #211-#214.

`api(method, path, **kwargs)` returns the backend's JSON or raises with its message.
"""
import flet as ft

RED, DARK_RED, AMBER, GREEN, NAVY = "#b3261e", "#8c1d18", "#b26a00", "#1b7a3a", "#0b3a78"
COLORS = {"operational": GREEN, "warning": AMBER, "unavailable": RED}

# The health report's components, in the order and words the owner sees.
TILES = [("database", "Database"), ("storage", "Storage"), ("backup", "Backups"), ("audit", "Audit log"),
         ("google_sign_in", "Google sign-in"), ("public_portal", "Public portal")]
SWITCHES = [
    ("maintenance_mode", "Maintenance Mode", "Only System Owners can sign in",
     "Everyone else, Administrators too, is signed out at their next click, and the public homepage says the system "
     "is under maintenance.", "Staff and SB Members can sign in again."),
    ("public_portal_enabled", "Public portal", "The public homepage and QR tracking",
     "The public homepage and QR tracking open again.", "The public homepage and QR tracking close. Staff can still sign in."),
]


def chip(status):
    return ft.Container(ft.Text(str(status).upper(), size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                        bgcolor=COLORS.get(status, NAVY), border_radius=10, padding=ft.Padding(8, 3, 8, 3))


def describe(key, detail):
    """A component's detail as a short line."""
    if isinstance(detail, str):
        return detail
    detail = detail or {}
    if key == "storage":
        free, files = detail.get("available_disk_bytes"), detail.get("stored_document_files")
        return " · ".join(part for part in (f"{free / 1e9:.1f} GB free" if free is not None else "",
                                            f"{files:,} files" if files is not None else "") if part) or "Document storage"
    if key == "audit":
        return f"{detail.get('failed_events', 0)} failed or refused actions recorded"
    if key == "backup":
        if detail.get("problems"):
            return " ".join(detail["problems"])
        return f"Last backup {detail['last_backup_at'][:16].replace('T', ' ')}" if detail.get("last_backup_at") else "Nightly backups"
    return detail.get("message") or ""


def build_shell(page, api, me, on_log_out):
    state = {"screen": "Status", "report": None, "error": ""}
    body = ft.Column(spacing=14, scroll=ft.ScrollMode.AUTO, expand=True)
    side_status = ft.Text("", size=12)

    def close(dlg):
        dlg.open = False
        page.update()

    def confirm(title, text, button, on_yes, danger):
        go = ft.FilledButton(button, style=ft.ButtonStyle(bgcolor=RED if danger else NAVY))
        dlg = ft.AlertDialog(modal=True, title=ft.Text(title), content=ft.Text(text, width=420),
                             actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), go])

        def yes(_):
            close(dlg)
            on_yes()
        go.on_click = yes
        page.dialog = dlg
        dlg.open = True
        page.update()

    def load():
        try:
            state["report"], state["error"] = api("GET", "/owner/status"), ""
        except Exception as ex:
            state["error"] = f"Couldn't load the status: {ex}"
        draw()

    def set_switch(key, value):
        try:
            state["report"], state["error"] = api("PUT", "/owner/switches", json={key: value}), ""
        except Exception as ex:
            state["error"] = f"Not changed: {ex}"
        draw()

    def switch_row(key, label, note, warn_on, warn_off, current):
        def flip(e):
            want = e.control.value
            e.control.value = current  # stays put until they confirm
            page.update()
            confirm(f"Turn {label} {'on' if want else 'off'}?", warn_on if want else warn_off, "Turn on" if want else "Turn off",
                    lambda: set_switch(key, want), danger=want == (key == "maintenance_mode"))
        return ft.Row([ft.Switch(value=current, on_change=flip, data=f"owner-switch-{key}"),
                       ft.Column([ft.Text(label, weight=ft.FontWeight.W_600),
                                  ft.Text(note, size=11, color=ft.Colors.GREY_600)], spacing=0)])

    def tile(key, name, component):
        status = (component or {}).get("status", "unavailable")
        return ft.Container(ft.Column([
            ft.Row([ft.Text(name, size=15, weight=ft.FontWeight.BOLD, expand=True), chip(status)]),
            ft.Text(describe(key, (component or {}).get("detail")), size=12, color=ft.Colors.GREY_700),
        ], spacing=6), col={"xs": 12, "md": 6, "lg": 4}, padding=16, bgcolor=ft.Colors.WHITE, border_radius=12,
            border=ft.border.all(2, AMBER if status == "warning" else (RED if status == "unavailable" else "#e3e7ee")))

    def status_screen(report):
        components = report.get("components", {})
        problems = sum(components.get(key, {}).get("status") != "operational" for key, _ in TILES)
        values = {"maintenance_mode": bool(report.get("maintenance_mode")),
                  "public_portal_enabled": bool(report.get("public_portal_enabled"))}
        return [
            ft.Row([ft.Text("System status", size=26, weight=ft.FontWeight.BOLD, expand=True),
                    ft.OutlinedButton("Check again", icon=ft.Icons.REFRESH, on_click=lambda _: load())]),
            ft.Text(f"{problems} need{'s' if problems == 1 else ''} a look" if problems else "Everything is working",
                    color=AMBER if problems else GREEN),
            ft.ResponsiveRow([tile(key, name, components.get(key)) for key, name in TILES], spacing=12, run_spacing=12),
            ft.Container(ft.Column([switch_row(key, label, note, on, off, values[key])
                                    for key, label, note, on, off in SWITCHES], spacing=12),
                         padding=16, bgcolor=ft.Colors.WHITE, border_radius=12),
        ]

    def draw():
        report = state["report"] or {}
        banner = [ft.Container(ft.Text("Maintenance Mode is on: only System Owners can sign in.", color=ft.Colors.WHITE,
                                       weight=ft.FontWeight.W_600), bgcolor=AMBER, padding=10, border_radius=8)] \
            if report.get("maintenance_mode") else []
        error = [ft.Text(state["error"], color=RED)] if state["error"] else []
        body.controls = [*banner, *error, *(status_screen(report) if report else [])]
        problems = report.get("status") not in (None, "operational")
        side_status.value = "Needs a look" if problems else ("All working" if report else "")
        side_status.color = ft.Colors.AMBER_200 if problems else "#bfe8c9"
        page.update()

    def nav(name, icon):
        chosen = name == state["screen"]
        return ft.Container(ft.Row([ft.Icon(icon, color=ft.Colors.WHITE if chosen else "#f3c6c3", size=20),
                                    ft.Text(name, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600 if chosen else None)], spacing=12),
                            padding=ft.Padding(14, 10, 14, 10), border_radius=10, bgcolor=DARK_RED if chosen else None)

    side = ft.Container(ft.Column([
        ft.Row([ft.Icon(ft.Icons.SHIELD_OUTLINED, color=ft.Colors.WHITE),
                ft.Text("System Owner", size=18, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE)]),
        ft.Text(me.get("full_name") or me.get("username") or "", size=12, color="#f3c6c3"),
        ft.Container(height=12),
        nav("Status", ft.Icons.MONITOR_HEART_OUTLINED),
        ft.Container(expand=True),
        side_status,
        ft.TextButton("Log out", icon=ft.Icons.LOGOUT, style=ft.ButtonStyle(color=ft.Colors.WHITE), on_click=on_log_out),
    ], spacing=4, expand=True), width=230, bgcolor=RED, padding=18)

    view = ft.Row([side, ft.Container(body, expand=True, padding=ft.Padding(28, 24, 28, 24))],
                  expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH)
    view.data = load  # the app calls it once the view is on the page
    return view
