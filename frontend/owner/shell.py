"""The owner's screens (#206): a red side menu with Status (#210), Administrators (#211), Backups and Settings (#212)
and the Owner log (#214). Look: prototype A (branch prototype/system-owner).

`api(method, path, **kwargs)` returns the backend's JSON or raises with its message.
Help (? or F1) and "Show me how" are the shared help layer (frontend/admin/system_help.py, audience "owner");
the `tour-owner-*` data tags are what its tour lights up.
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


# Besides PDF, which is always allowed (the backend's UPLOAD_TYPES).
UPLOAD_CHOICES = (("Word files (.doc, .docx)", ("doc", "docx")), ("Photos and scans (.jpg, .png)", ("jpg", "jpeg", "png")))
UNITS = ("Years", "Months", "Permanent")
RANGES = (("today", "Today"), ("last_7_days", "Last 7 days"), ("last_30_days", "Last 30 days"), ("all_time", "All time"))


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
    state = {"screen": "Status", "report": None, "error": "", "admins": None, "notice": "", "backups": None, "settings": None,
             "log": None, "log_range": "last_30_days", "log_action": ""}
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
            elif state["screen"] == "Backups":
                state["backups"] = api("GET", "/owner/backups")
            elif state["screen"] == "Settings":
                state["settings"] = api("GET", "/owner/settings")
            elif state["screen"] == "Owner log":
                state["log"] = api("GET", "/owner/log", params={"date_range": state["log_range"],
                                                                 **({"action": state["log_action"]} if state["log_action"] else {})})
            state["report"], state["error"] = api("GET", "/owner/status"), ""
        except Exception as ex:
            state["error"] = f"Couldn't load: {ex}"
        draw()

    def open_screen(name):
        state["screen"], state["notice"], state["error"] = name, "", ""
        for item in menu.controls:
            item.bgcolor = DARK_RED if item.data == name else None
        load()
        help_layer["screen_changed"]()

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
            *fields.values(), ft.Text("Give them the password in person. At first sign-in they verify the Gmail with Google, "
                                      "then choose their own password.",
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
                                    on_click=lambda _: ask_add(), data="tour-owner-add")]),
            ft.Text(f"{active_count} active of {len(admins)}. Employees and SB Members are managed by the Administrators.",
                    color=ft.Colors.GREY_700),
            ft.Column([admin_row(user, active_count) for user in admins], spacing=14, data="tour-owner-admins"),
        ]

    def back_up_now(_):
        state["backups"] = {**(state["backups"] or {}), "running": True}  # redrawn below with the button off
        state["notice"], state["error"] = "Backing up. This can take a few minutes; keep this page open.", ""
        draw()
        try:
            made = api("POST", "/owner/backups", timeout=1800)
            state["notice"] = f"Backup {made['name']} is finished" + (
                f", but copying it to the mirror failed: {made['mirror_problem']}" if made.get("mirror_problem")
                else (" and copied to the mirror." if made.get("mirrored") else ". No mirror is set up."))
        except Exception as ex:
            state["notice"], state["error"] = "", f"Not backed up: {ex}"
        load()

    def ask_restore(row):
        when = (row.get("created_at") or "")[:16].replace("T", " ") or row["name"]
        typed = ft.TextField(label="Type RESTORE to confirm", width=460, autofocus=True)
        go = ft.FilledButton("Restore", style=ft.ButtonStyle(bgcolor=RED))
        dlg = ft.AlertDialog(modal=True, title=ft.Text(f"Restore the backup from {when}?"), content=ft.Column([
            ft.Text("Everything goes back to how it was then: documents, accounts (yours too) and settings. "
                    "Anything added or changed since is lost from the system.", width=460),
            ft.Text("First, Maintenance Mode turns on and a backup of right now is made, so you can undo this by "
                    "restoring that one. Close the app on the other laptops before you start.", width=460),
            ft.Text("Afterwards everyone, you too, signs in again. Maintenance Mode stays on until you turn it off.",
                    width=460, weight=ft.FontWeight.W_600), typed], tight=True, spacing=10),
            actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), go])

        def yes(_):
            if (typed.value or "").strip() != "RESTORE":
                typed.error_text = "Type RESTORE in capitals"
                page.update()
                return
            close(dlg)
            state["backups"] = {**(state["backups"] or {}), "running": True}
            state["notice"], state["error"] = "Restoring. This can take several minutes; keep this page open.", ""
            draw()
            try:
                done = api("POST", f"/owner/backups/{row['name']}/restore", json={"confirm": "RESTORE"}, timeout=3600)
            except Exception as ex:
                state["notice"], state["error"] = "", f"Not restored: {ex}"
                return load()
            on_log_out(notice=f"Restored {done['restored']}. The state just before is saved as {done['safety_backup']}. "
                              "Sign in again; Maintenance Mode is on until you turn it off.")
        go.on_click = yes
        page.dialog = dlg
        dlg.open = True
        page.update()

    def backup_row(row, running):
        when = (row.get("created_at") or "")[:16].replace("T", " ") or row["name"]
        size = f"{row['size_bytes'] / 1e6:,.1f} MB · {row['storage_files'] or 0:,} files" if row.get("complete") else "No manifest"
        return ft.Container(ft.Row([
            ft.Column([ft.Text(when, weight=ft.FontWeight.W_600),
                       ft.Text(f"{row['name']} · {size}", size=12, color=ft.Colors.GREY_700)], spacing=2, expand=True),
            chip("operational" if row["kind"] == "nightly" else "info", row["kind"].replace("_", " ").upper()),
            chip("operational" if row["mirrored"] else "warning", "MIRRORED" if row["mirrored"] else "NOT MIRRORED"),
            ft.OutlinedButton("Restore", icon=ft.Icons.RESTORE, disabled=not row.get("complete") or running,
                              on_click=lambda _: ask_restore(row)),
        ], spacing=10), padding=14, bgcolor=ft.Colors.WHITE, border_radius=12, border=ft.border.all(1, "#e3e7ee"))

    def backups_screen():
        info = state["backups"] or {}
        rows = info.get("backups") or []
        running = bool(info.get("running"))
        return [
            ft.Row([ft.Text("Backups", size=26, weight=ft.FontWeight.BOLD, expand=True),
                    ft.FilledButton("Backing up…" if running else "Back up now", icon=ft.Icons.BACKUP_OUTLINED,
                                    disabled=running, style=ft.ButtonStyle(bgcolor=NAVY), on_click=back_up_now,
                                    data="tour-owner-backup-now")]),
            ft.Text(f"Saved in {info.get('backup_dir', '')}. "
                    + (f"Each is copied to {info['mirror_dir']}." if info.get("mirror_dir") else "No mirror is set up (BACKUP_MIRROR_DIR).")
                    + " Nightly backups are kept 14 days; Back up now backups are kept until someone deletes them.",
                    color=ft.Colors.GREY_700),
            ft.Column([backup_row(row, running) for row in rows] or [ft.Text("No backups yet.", color=ft.Colors.GREY_700)],
                      spacing=14, data="tour-owner-backups"),
        ]

    def settings_screen():
        values = state["settings"] or {}
        timeout = ft.TextField(label="Session timeout", value=str(values.get("session_timeout_minutes", "")),
                               suffix_text="minutes", width=220, keyboard_type=ft.KeyboardType.NUMBER)
        upload = ft.TextField(label="Largest upload", value=str(values.get("upload_max_size_mb", "")),
                              suffix_text="MB", width=220, keyboard_type=ft.KeyboardType.NUMBER)
        allowed = set(values.get("allowed_file_types") or [])
        boxes = [(ft.Checkbox(label=label, value=all(kind in allowed for kind in kinds)), kinds) for label, kinds in UPLOAD_CHOICES]
        retention = {}
        rows = []
        for doc_type, months in (values.get("retention_months") or {}).items():
            unit_value = "Permanent" if months is None else "Years" if months % 12 == 0 else "Months"
            amount = ft.TextField(label="Keep for", width=110, disabled=months is None, keyboard_type=ft.KeyboardType.NUMBER,
                                  value="" if months is None else str(months // 12 if unit_value == "Years" else months))
            unit = ft.Dropdown(value=unit_value, width=160, options=[ft.dropdown.Option(name) for name in UNITS])

            def unit_changed(_, amount=amount, unit=unit):
                amount.disabled = unit.value == "Permanent"
                page.update()
            unit.on_change = unit_changed
            retention[doc_type] = (amount, unit)
            rows.append(ft.Row([ft.Text(doc_type, width=150, weight=ft.FontWeight.W_600), amount, unit],
                               vertical_alignment=ft.CrossAxisAlignment.CENTER))

        def save(_):
            try:
                months = {}
                for doc_type, (amount, unit) in retention.items():
                    if unit.value == "Permanent":
                        months[doc_type] = None
                        continue
                    value = int(str(amount.value or "").strip())
                    months[doc_type] = value * 12 if unit.value == "Years" else value
                payload = {"session_timeout_minutes": int(str(timeout.value).strip()),
                           "upload_max_size_mb": int(str(upload.value).strip()),
                           "allowed_file_types": ["pdf", *[kind for box, kinds in boxes if box.value for kind in kinds]],
                           "retention_months": months}
            except ValueError:
                state["notice"], state["error"] = "", "Use whole numbers for the timeout, the upload size and how long to keep."
                return draw()
            try:
                state["settings"] = api("PUT", "/owner/settings", json=payload)
                state["notice"], state["error"] = "Settings saved.", ""
            except Exception as ex:
                state["notice"], state["error"] = "", f"Not saved: {ex}"
            draw()

        def card(title, controls, tag):
            return ft.Container(ft.Column([ft.Text(title, size=15, weight=ft.FontWeight.BOLD), *controls], spacing=10),
                                padding=16, bgcolor=ft.Colors.WHITE, border_radius=12, data=tag)
        return [
            ft.Text("Settings", size=26, weight=ft.FontWeight.BOLD),
            ft.Text("Branding, offices and document types stay with the Administrators.", color=ft.Colors.GREY_700),
            card("Sign-in", [timeout, ft.Text("Staff are signed out after this long without a click.", size=12, color=ft.Colors.GREY_700)],
                 "tour-owner-sign-in"),
            card("Uploads", [upload, ft.Text("Besides PDF, staff may upload:", size=13), *[box for box, _ in boxes],
                             ft.Text("Turning a type off stops new uploads of it; files already uploaded stay.", size=12,
                                     color=ft.Colors.GREY_700)], "tour-owner-uploads"),
            card("Keeping archived documents", [*rows, ft.Text(
                "Counted from the day a document is archived. When it ends, staff are asked to delete it or keep it longer. "
                "Nothing is deleted on its own.", size=12, color=ft.Colors.GREY_700)], "tour-owner-retention"),
            ft.Row([ft.FilledButton("Save settings", icon=ft.Icons.SAVE_OUTLINED, style=ft.ButtonStyle(bgcolor=NAVY), on_click=save)],
                   alignment=ft.MainAxisAlignment.END),
        ]

    def log_screen():
        log = state["log"] or {}

        def pick(key):
            def changed(e):
                state[key] = e.control.value if e.control.value != "all" else ""
                load()
            return changed
        when = ft.Dropdown(label="When", width=180, value=state["log_range"], on_change=pick("log_range"),
                           options=[ft.dropdown.Option(key, text) for key, text in RANGES])
        kind = ft.Dropdown(label="Kind", width=260, value=state["log_action"] or "all", on_change=pick("log_action"),
                           options=[ft.dropdown.Option("all", "All kinds"), *[ft.dropdown.Option(a) for a in log.get("actions") or []]])
        rows = [ft.Container(ft.Row([
            ft.Text((item.get("created_at") or "")[:16].replace("T", " "), width=130, size=12, color=ft.Colors.GREY_700),
            ft.Text(item.get("actor") or "", width=110, size=12, weight=ft.FontWeight.W_600),
            ft.Text(item.get("action") or "", width=200, size=12),
            ft.Text(item.get("details") or "", size=12, expand=True),
        ], spacing=10), padding=10, bgcolor=ft.Colors.WHITE, border_radius=8) for item in log.get("items") or []]
        return [
            ft.Text("Owner log", size=26, weight=ft.FontWeight.BOLD),
            ft.Text("Everything a System Owner did, newest first. Administrators can read it in Audit Logs; nobody can "
                    "change or delete it.", color=ft.Colors.GREY_700),
            ft.Row([when, kind], spacing=12, data="tour-owner-log-filters"),
            ft.Column(rows or [ft.Text("Nothing in this period.", color=ft.Colors.GREY_700)], spacing=14, data="tour-owner-log-rows"),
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
                    ft.OutlinedButton("Check again", icon=ft.Icons.REFRESH, on_click=lambda _: load(), data="tour-owner-check")]),
            ft.Text(f"{problems} need{'s' if problems == 1 else ''} a look" if problems else "Everything is working",
                    color=AMBER if problems else GREEN),
            ft.ResponsiveRow([tile(key, name, components.get(key)) for key, name in TILES], spacing=12, run_spacing=12,
                             data="tour-owner-tiles"),
            ft.Container(ft.Column([switch_row(key, label, note, on, off, values[key])
                                    for key, label, note, on, off in SWITCHES], spacing=12),
                         padding=16, bgcolor=ft.Colors.WHITE, border_radius=12, data="tour-owner-switches"),
        ]

    def draw():
        report = state["report"] or {}
        banner = [ft.Container(ft.Text("Maintenance Mode is on: only System Owners can sign in.", color=ft.Colors.WHITE,
                                       weight=ft.FontWeight.W_600), bgcolor=AMBER, padding=10, border_radius=8)] \
            if report.get("maintenance_mode") else []
        error = [ft.Text(state["error"], color=RED)] if state["error"] else []
        notice = [ft.Text(state["notice"], color=GREEN)] if state["notice"] else []
        screens = {"Administrators": administrators_screen, "Backups": backups_screen, "Settings": settings_screen,
                   "Owner log": log_screen}
        screen = screens[state["screen"]]() if state["screen"] in screens else (status_screen(report) if report else [])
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

    menu = ft.Column([nav("Status", ft.Icons.MONITOR_HEART_OUTLINED), nav("Administrators", ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED),
                      nav("Backups", ft.Icons.BACKUP_OUTLINED), nav("Settings", ft.Icons.TUNE),
                      nav("Owner log", ft.Icons.HISTORY)], spacing=4, data="tour-owner-menu")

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

    from frontend.admin import system_help

    help_layer = system_help.mount(page, screen=lambda: state["screen"], user=me.get("username") or "", role="System Owner",
                                   is_dark=False, send_feedback=None, scroller=body, audience="owner")
    page.on_keyboard_event = help_layer["keys"]
    main = ft.Column([ft.Row([ft.Container(expand=True), ft.Container(help_layer["button"], data="tour-owner-help")]),
                      ft.Container(body, expand=True, data="tour-screen")], spacing=0, expand=True)
    view = ft.Stack([
        ft.Row([side, ft.Container(main, expand=True, padding=ft.Padding(28, 12, 28, 24))],
               expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH, left=0, top=0, right=0, bottom=0),
        help_layer["layer"],
    ], expand=True)
    view.data = load  # the app calls it once the view is on the page
    return view
