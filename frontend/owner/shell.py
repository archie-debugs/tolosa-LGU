"""The owner's screens (#206): a red side menu with Status (#210) and Administrators (#211). Look: prototype A
(branch prototype/system-owner). Backups, Settings and the Owner log join the menu in #212-#214.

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


def chip(status, text=None):
    return ft.Container(ft.Text(text or str(status).upper(), size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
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
    state = {"screen": "Status", "report": None, "error": "", "admins": None, "notice": ""}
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
            if state["screen"] == "Administrators":
                state["admins"] = api("GET", "/owner/administrators")
            state["report"], state["error"] = api("GET", "/owner/status"), ""
        except Exception as ex:
            state["error"] = f"Couldn't load: {ex}"
        draw()

    def open_screen(name):
        state["screen"], state["notice"], state["error"] = name, "", ""
        for item in menu.controls:
            item.bgcolor = DARK_RED if item.data == name else None
        load()

    def admin_action(user, action, done):
        try:
            api("POST", f"/owner/administrators/{user['id']}/{action}")
            state["notice"], state["error"] = done, ""
        except Exception as ex:
            state["error"] = f"Not done: {ex}"
        load()

    def ask_disable(user):
        typed = ft.TextField(label="Type DISABLE to confirm", width=420, autofocus=True)
        go = ft.FilledButton("Disable", style=ft.ButtonStyle(bgcolor=RED))  # not disabled=True: Flet 0.21 then drops the red
        dlg = ft.AlertDialog(modal=True, title=ft.Text(f"Disable {user['full_name']}?"), content=ft.Column([
            ft.Text("They are signed out everywhere and can't sign in until you enable them again.", width=420), typed],
            tight=True, spacing=12), actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), go])

        def yes(_):
            if (typed.value or "").strip() != "DISABLE":
                typed.error_text = "Type DISABLE in capitals"
                page.update()
                return
            close(dlg)
            admin_action(user, "disable", f"{user['full_name']} is disabled and signed out.")
        go.on_click = yes
        page.dialog = dlg
        dlg.open = True
        page.update()

    def ask_add():
        fields = {key: ft.TextField(label=label, width=420, password=key == "password", can_reveal_password=key == "password")
                  for key, label in (("full_name", "Full name"), ("username", "Username"), ("email", "Gmail"),
                                     ("password", "Temporary password (8+ characters)"))}
        problem = ft.Text("", color=RED, size=12)
        go = ft.FilledButton("Add Administrator", style=ft.ButtonStyle(bgcolor=NAVY))
        dlg = ft.AlertDialog(modal=True, title=ft.Text("Add an Administrator"), content=ft.Column([
            *fields.values(), ft.Text("Give them the password in person. At first sign-in they verify the Gmail with Google.",
                                      size=12, color=ft.Colors.GREY_700, width=420), problem], tight=True, spacing=10),
            actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), go])

        def add(_):
            try:
                added = api("POST", "/owner/administrators", json={key: field.value or "" for key, field in fields.items()})
            except Exception as ex:
                problem.value = str(ex)
                page.update()
                return
            close(dlg)
            state["notice"] = f"{added['full_name']} is added."
            load()
        go.on_click = add
        page.dialog = dlg
        dlg.open = True
        page.update()

    def admin_row(user, active_count):
        active = user["status"] == "Active"
        buttons = []
        if user["locked"]:
            buttons.append(ft.OutlinedButton("Unlock", icon=ft.Icons.LOCK_OPEN_OUTLINED,
                                             on_click=lambda _: admin_action(user, "unlock", f"{user['full_name']} can sign in again.")))
        if active:
            last = active_count <= 1
            buttons.append(ft.OutlinedButton("Disable", icon=ft.Icons.BLOCK, disabled=last,
                                             tooltip="The last active Administrator. Add another one first." if last else None,
                                             on_click=lambda _: ask_disable(user)))
        else:
            buttons.append(ft.OutlinedButton("Enable", icon=ft.Icons.CHECK_CIRCLE_OUTLINE,
                                             on_click=lambda _: admin_action(user, "enable", f"{user['full_name']} is enabled.")))
        last_in = (user.get("last_login") or "")[:16].replace("T", " ") or "Never"
        gmail = (user["email"] + ("" if user.get("email_verified") else " (not verified yet)")) if user.get("email") else "No Gmail"
        return ft.Container(ft.Row([
            ft.Column([ft.Text(user["full_name"], weight=ft.FontWeight.W_600),
                       ft.Text(f"{user['username']} · {gmail}", size=12, color=ft.Colors.GREY_700),
                       ft.Text(f"Last sign-in: {last_in}", size=11, color=ft.Colors.GREY_600)], spacing=2, expand=True),
            chip("operational" if active else "unavailable", "ACTIVE" if active else "DISABLED"),
            *([chip("warning", "LOCKED")] if user["locked"] else []),
            *buttons,
        ], spacing=10), padding=14, bgcolor=ft.Colors.WHITE, border_radius=12, border=ft.border.all(1, "#e3e7ee"))

    def administrators_screen():
        admins = state["admins"] or []
        active_count = sum(user["status"] == "Active" for user in admins)
        return [
            ft.Row([ft.Text("Administrators", size=26, weight=ft.FontWeight.BOLD, expand=True),
                    ft.FilledButton("Add Administrator", icon=ft.Icons.PERSON_ADD_ALT, style=ft.ButtonStyle(bgcolor=NAVY),
                                    on_click=lambda _: ask_add())]),
            ft.Text(f"{active_count} active of {len(admins)}. Employees and SB Members are managed by the Administrators.",
                    color=ft.Colors.GREY_700),
            *[admin_row(user, active_count) for user in admins],
        ]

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
        notice = [ft.Text(state["notice"], color=GREEN)] if state["notice"] else []
        screen = administrators_screen() if state["screen"] == "Administrators" else (status_screen(report) if report else [])
        body.controls = [*banner, *error, *notice, *screen]
        problems = report.get("status") not in (None, "operational")
        side_status.value = "Needs a look" if problems else ("All working" if report else "")
        side_status.color = ft.Colors.AMBER_200 if problems else "#bfe8c9"
        page.update()

    def nav(name, icon):
        chosen = name == state["screen"]
        return ft.Container(ft.Row([ft.Icon(icon, color=ft.Colors.WHITE, size=20),
                                    ft.Text(name, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600)], spacing=12),
                            padding=ft.Padding(14, 10, 14, 10), border_radius=10, bgcolor=DARK_RED if chosen else None,
                            data=name, on_click=lambda _: open_screen(name))

    menu = ft.Column([nav("Status", ft.Icons.MONITOR_HEART_OUTLINED), nav("Administrators", ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED)],
                     spacing=4)

    side = ft.Container(ft.Column([
        ft.Row([ft.Icon(ft.Icons.SHIELD_OUTLINED, color=ft.Colors.WHITE),
                ft.Text("System Owner", size=18, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE)]),
        ft.Text(me.get("full_name") or me.get("username") or "", size=12, color="#f3c6c3"),
        ft.Container(height=12),
        menu,
        ft.Container(expand=True),
        side_status,
        ft.TextButton("Log out", icon=ft.Icons.LOGOUT, style=ft.ButtonStyle(color=ft.Colors.WHITE), on_click=on_log_out),
    ], spacing=4, expand=True), width=230, bgcolor=RED, padding=18)

    view = ft.Row([side, ft.Container(body, expand=True, padding=ft.Padding(28, 24, 28, 24))],
                  expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH)
    view.data = load  # the app calls it once the view is on the page
    return view
