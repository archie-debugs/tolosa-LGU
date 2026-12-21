"""PROTOTYPE, throw away. Not part of the app; nothing here calls the backend.

Question: if today's "Super Administrator" becomes "Administrator" (runs the office work), what would a real
super admin (the System Owner: whoever keeps the system running) log in to and land on?

Three variants of a separate System Owner login + landing page, switchable via ?variant=A|B|C and the bar at
the bottom (or the left/right arrow keys). "Login / Landing" on the bar flips between the two screens;
&screen=login opens the login directly. All data is made up and lives in memory.

Run:  .venv\\Scripts\\python.exe frontend\\admin\\prototype_system_owner.py   then open http://127.0.0.1:8599/?variant=A
"""
from urllib.parse import parse_qs, urlparse

import flet as ft

if not hasattr(ft, "Colors"):
    ft.Colors = ft.colors
if not hasattr(ft, "Icons"):
    ft.Icons = ft.icons

NAVY, RED, AMBER, GREEN = "#0b3a78", "#b3261e", "#b26a00", "#1b7a3a"

# ---------- Fake data: shaped like what /system-health and the auth routes already return ----------
HEALTH = [  # component, status, detail
    ("Database", "operational", "PostgreSQL legi_sys · migration 0047_gmail_verify"),
    ("Storage", "operational", "12.4 GB free · 1,284 PDFs · 2.1 GB used"),
    ("Backups", "warning", "Last nightly 2026-12-21 12:00 · mirror copy missing"),
    ("Audit log", "operational", "0 failed writes in 24 h"),
    ("Google sign-in", "operational", "OAuth client sb-tolosa · production"),
    ("Public portal", "operational", "Open · sb-tolosa.tailb3e3b8.ts.net"),
]
ADMINS = [  # name, username, status, last sign-in
    ("Ma. Lourdes Cruz", "TolosaAdmin", "Active", "Today 08:12 · this PC"),
    ("Gwyn Maiso", "GwyAdmin", "Locked", "Dec 18 15:57 · gwy laptop"),
    ("Records Clerk", "clerk", "Active", "Dec 20 16:40 · pot laptop"),
]
ATTENTION = [  # severity, title, detail, action
    ("warning", "Backup mirror is missing", "Tonight's copy was not mirrored to the second drive.", "Run backup now"),
    ("danger", "GwyAdmin is locked out", "5 failed sign-ins on Dec 18 from the gwy laptop.", "Unlock"),
    ("warning", "Database wiped twice this month", "Oct 22 and Dec 18. Test code reached the real DB.", "See restore points"),
    ("info", "2 new bug reports", "From the SB Member app: Send Feedback.", "Open feedback"),
]
RESTORE_POINTS = ["2026-12-21 12:00 nightly", "2026-12-20 12:00 nightly", "2026-12-18 12:00 nightly (before wipe)"]
OWNER_LOG = [  # when, who, what
    ("Today 08:12", "TolosaAdmin", "Signed in"),
    ("Dec 20 21:03", "owner", "Turned Maintenance Mode off"),
    ("Dec 20 20:40", "owner", "Restored from 2026-12-18 12:00 nightly"),
    ("Dec 18 15:39", "system", "Database emptied: 2 accounts left"),
]
STATE = {"maintenance": False, "portal": True, "screen": "landing"}


def chip(status):
    color = {"operational": GREEN, "warning": AMBER, "danger": RED, "info": NAVY, "Active": GREEN, "Locked": RED}.get(status, NAVY)
    return ft.Container(ft.Text(status.upper(), size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                        bgcolor=color, border_radius=10, padding=ft.Padding(8, 3, 8, 3))


def say(page, text):
    page.snack_bar = ft.SnackBar(ft.Text(f"(prototype) {text}"), open=True)
    page.update()


# =====================================================================
# Variant A: Control room (chosen 2026-12-21, expanded): owner menu, five screens, confirm steps.
# =====================================================================
def login_a(page, enter):
    return ft.Container(ft.Container(ft.Column([
        ft.Icon(ft.Icons.SHIELD_OUTLINED, size=44, color=RED),
        ft.Text("System Owner", size=24, weight=ft.FontWeight.BOLD),
        ft.Text("Not for office staff. Staff sign in at the normal login page.", size=12, color=ft.Colors.GREY_700),
        ft.TextField(label="Owner username"), ft.TextField(label="Password", password=True),
        ft.FilledButton("Sign in, then Continue with Google", icon=ft.Icons.LOGIN, on_click=lambda _: enter(),
                        style=ft.ButtonStyle(bgcolor=RED)),
        ft.Text("Every owner sign-in is emailed to all Administrators.", size=11, color=ft.Colors.GREY_600),
    ], spacing=12, horizontal_alignment=ft.CrossAxisAlignment.CENTER, tight=True),
        width=380, padding=28, bgcolor=ft.Colors.WHITE, border_radius=14, border=ft.border.only(top=ft.BorderSide(6, RED))),
        alignment=ft.alignment.center, expand=True, bgcolor="#f3eded")


def landing_a(page):
    """The whole owner side for A: a short menu, five screens, and confirm steps for anything that can hurt."""
    tab = STATE.setdefault("a_tab", "Status")
    tab = tab if tab in ("Status", "Administrators", "Backups", "Settings", "Owner log") else "Status"

    def log(what):
        OWNER_LOG.insert(0, ("Just now", "owner", what))
        print(f"[prototype] owner log += {what}")

    def done(what):
        log(what)
        say(page, what)
        STATE["refresh"]()

    def close(dlg):
        dlg.open = False
        page.update()

    def confirm(title, text, button, on_yes, typed=None, danger=True):
        """A confirm dialog; `typed` makes them type that word first (restore, disable)."""
        box = ft.TextField(label=f"Type {typed} to confirm") if typed else None
        go = ft.FilledButton(button, disabled=bool(typed), style=ft.ButtonStyle(bgcolor=RED if danger else NAVY))
        if box:
            def typed_in(_):
                go.disabled = (box.value or "").strip() != typed
                page.update()
            box.on_change = typed_in

        def yes(_):
            close(dlg)
            on_yes()
        go.on_click = yes
        dlg = ft.AlertDialog(modal=True, title=ft.Text(title), content=ft.Column([ft.Text(text), *([box] if box else [])], tight=True, width=420),
                             actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), go])
        page.dialog = dlg
        dlg.open = True
        page.update()

    # ---------- Status ----------
    def tile(name, status, detail):
        return ft.Container(ft.Column([ft.Row([ft.Text(name, size=15, weight=ft.FontWeight.BOLD, expand=True), chip(status)]),
                                       ft.Text(detail, size=12, color=ft.Colors.GREY_700)], spacing=6),
                            col={"xs": 12, "md": 6, "lg": 4}, padding=16, bgcolor=ft.Colors.WHITE, border_radius=12,
                            border=ft.border.all(2, AMBER if status == "warning" else "#e3e7ee"))

    def set_switch(key, label, value):
        STATE[key] = value
        done(f"Turned {label} {'on' if value else 'off'}")

    def switch(label, key, note, warn_on, warn_off):
        def flip(e):
            want = e.control.value
            e.control.value = STATE[key]  # stays put until they confirm
            page.update()
            confirm(f"Turn {label} {'on' if want else 'off'}?", warn_on if want else warn_off, "Turn on" if want else "Turn off",
                    lambda: set_switch(key, label, want), danger=want == (key == "maintenance"))
        return ft.Row([ft.Switch(value=STATE[key], on_change=flip),
                       ft.Column([ft.Text(label, weight=ft.FontWeight.W_600), ft.Text(note, size=11, color=ft.Colors.GREY_600)], spacing=0)])

    def status_screen():
        warnings = sum(s != "operational" for _, s, _ in HEALTH)
        return [
            ft.Text("System status", size=26, weight=ft.FontWeight.BOLD),
            ft.Text(f"{warnings} warning{'s' if warnings != 1 else ''} · checked just now" if warnings else "All working · checked just now",
                    color=AMBER if warnings else GREEN),
            ft.ResponsiveRow([tile(*h) for h in HEALTH], spacing=12, run_spacing=12),
            ft.Container(ft.Column([
                switch("Maintenance Mode", "maintenance", "Only owners can sign in",
                       "Everyone else, Administrators too, is signed out at their next click, and the public homepage says the "
                       "system is under maintenance.", "Staff and SB Members can sign in again."),
                switch("Public portal", "portal", "Homepage and QR tracking",
                       "The public homepage and QR tracking open again.",
                       "The public homepage and QR tracking close. Staff can still sign in."),
                ft.Row([ft.FilledButton("Back up now", icon=ft.Icons.BACKUP, on_click=lambda _: back_up()),
                        ft.OutlinedButton("Restore…", icon=ft.Icons.RESTORE, on_click=lambda _: go("Backups"))], spacing=12),
            ], spacing=12), padding=16, bgcolor=ft.Colors.WHITE, border_radius=12),
        ]

    # ---------- Administrators ----------
    def set_admin(username, status, what):
        ADMINS[:] = [(n, u, status if u == username else s, w) for n, u, s, w in ADMINS]
        done(what)

    def admin_action(n, u, s):
        if s == "Locked":
            return ft.TextButton("Unlock", on_click=lambda _: confirm(
                f"Unlock {n}?", "They can sign in again right away. Their failed sign-ins are cleared.", "Unlock",
                lambda: set_admin(u, "Active", f"Unlocked {u}"), danger=False))
        if s == "Disabled":
            return ft.TextButton("Enable", on_click=lambda _: confirm(
                f"Enable {n}?", "They can sign in again with their old password.", "Enable",
                lambda: set_admin(u, "Active", f"Enabled {u}"), danger=False))
        return ft.TextButton("Disable", on_click=lambda _: confirm(
            f"Disable {n}?", "They are signed out on every device and can't sign in until an owner enables them. "
                             "Their documents and history stay.", "Disable",
            lambda: set_admin(u, "Disabled", f"Disabled {u}"), typed="DISABLE"))

    def add_admin():
        name, user, gmail, temp = (ft.TextField(label=t) for t in ("Full name", "Username", "Gmail", "Temporary password"))
        note = ft.Text("", color=RED, size=12)

        def save(_):
            if not all((f.value or "").strip() for f in (name, user, gmail, temp)):
                note.value = "Fill in every field."
                return page.update()
            if not gmail.value.strip().lower().endswith("@gmail.com"):
                note.value = "Use a Gmail address: they confirm it with Continue with Google."
                return page.update()
            close(dlg)
            ADMINS.append((name.value.strip(), user.value.strip(), "Active", "Never signed in"))
            done(f"Added Administrator {user.value.strip()}")

        dlg = ft.AlertDialog(modal=True, title=ft.Text("Add an Administrator"), content=ft.Column([
            ft.Text("Administrators run the office work: documents, users, offices, sessions. They can't reach this page.",
                    size=12, color=ft.Colors.GREY_700),
            name, user, gmail, temp, ft.Text("They must change the password and verify the Gmail at first sign-in.", size=11,
                                             color=ft.Colors.GREY_600), note], tight=True, width=420),
            actions=[ft.TextButton("Cancel", on_click=lambda _: close(dlg)), ft.FilledButton("Add", on_click=save)])
        page.dialog = dlg
        dlg.open = True
        page.update()

    def admins_screen():
        return [
            ft.Row([ft.Text("Administrators", size=26, weight=ft.FontWeight.BOLD, expand=True),
                    ft.FilledButton("Add an Administrator", icon=ft.Icons.PERSON_ADD_ALT, on_click=lambda _: add_admin())]),
            ft.Text("Only Administrator accounts are managed here. Employees and SB Members stay in the staff app's Users & Roles.",
                    size=12, color=ft.Colors.GREY_700),
            *[ft.Container(ft.Row([ft.Column([ft.Text(n, weight=ft.FontWeight.W_600), ft.Text(f"{u} · last sign-in {w}", size=11, color=ft.Colors.GREY_600)],
                                             spacing=0, expand=True), chip(s), admin_action(n, u, s)]),
                           padding=12, bgcolor=ft.Colors.WHITE, border_radius=10) for n, u, s, w in ADMINS],
        ]

    # ---------- Backups ----------
    def back_up():
        RESTORE_POINTS.insert(0, "2026-12-21 now (manual)")
        HEALTH[:] = [(n, "operational", "Last backup just now · mirrored") if n == "Backups" else (n, s, d) for n, s, d in HEALTH]
        done("Ran a backup (mirrored)")

    def restore(point):
        def run():
            STATE["maintenance"] = True
            RESTORE_POINTS.insert(0, "2026-12-21 now (made before the restore)")
            done(f"Restored from {point} (Maintenance Mode turned on first)")
        confirm(f"Restore {point}?",
                "Everything entered after this point is lost: documents, handoffs, accounts. Maintenance Mode turns on first, "
                "so nobody is working while it runs, and a backup of right now is made in case you need it back.",
                "Restore", run, typed="RESTORE")

    def backups_screen():
        return [
            ft.Row([ft.Text("Backups", size=26, weight=ft.FontWeight.BOLD, expand=True),
                    ft.FilledButton("Back up now", icon=ft.Icons.BACKUP, on_click=lambda _: back_up())]),
            ft.Text("Nightly at 12:00, mirrored to a second drive, 14 kept.", size=12, color=ft.Colors.GREY_700),
            *[ft.Container(ft.Row([ft.Icon(ft.Icons.HISTORY, color=NAVY), ft.Text(p, expand=True),
                                   ft.OutlinedButton("Restore…", on_click=lambda _, p=p: restore(p))]),
                           padding=12, bgcolor=ft.Colors.WHITE, border_radius=10) for p in RESTORE_POINTS],
        ]

    # ---------- Settings ----------
    def settings_screen():
        fields = [(ft.TextField(label=label, value=str(STATE.setdefault(key, default)), suffix_text=unit, width=260), key)
                  for label, key, default, unit in (("Session timeout", "timeout", 60, "minutes"), ("Largest upload", "upload", 25, "MB"),
                                                    ("Keep archived documents", "retention", 5, "years"))]

        def save(_):
            try:
                changed = [f"{k} {STATE[k]}→{int(f.value)}" for f, k in fields if int(f.value) != STATE[k]]
            except ValueError:
                return say(page, "Whole numbers only.")
            for f, k in fields:
                STATE[k] = int(f.value)
            done(f"Changed settings: {', '.join(changed)}" if changed else "Saved settings (no changes)")

        return [
            ft.Text("Technical settings", size=26, weight=ft.FontWeight.BOLD),
            ft.Text("The system's limits. Office names, branding and document types stay with Administrators.", size=12, color=ft.Colors.GREY_700),
            ft.Container(ft.Column([f for f, _ in fields] + [
                ft.Text("Allowed uploads: PDF always; JPG and PNG", size=12),
                ft.Row([ft.FilledButton("Save", on_click=save)])], spacing=12), padding=16, bgcolor=ft.Colors.WHITE, border_radius=12),
        ]

    # ---------- Owner log ----------
    def log_screen():
        return [
            ft.Text("Owner log", size=26, weight=ft.FontWeight.BOLD),
            ft.Text("Everything owners did. Administrators can read it in the staff app; nobody can edit it.", size=12, color=ft.Colors.GREY_700),
            ft.Container(ft.DataTable(columns=[ft.DataColumn(ft.Text(h)) for h in ("When", "Who", "What")],
                                      rows=[ft.DataRow(cells=[ft.DataCell(ft.Text(c, size=12)) for c in r]) for r in OWNER_LOG]),
                         bgcolor=ft.Colors.WHITE, border_radius=12, padding=8),
        ]

    screens = {"Status": (ft.Icons.MONITOR_HEART_OUTLINED, status_screen), "Administrators": (ft.Icons.ADMIN_PANEL_SETTINGS_OUTLINED, admins_screen),
               "Backups": (ft.Icons.BACKUP_OUTLINED, backups_screen), "Settings": (ft.Icons.TUNE, settings_screen),
               "Owner log": (ft.Icons.RECEIPT_LONG_OUTLINED, log_screen)}

    def go(name):
        STATE["a_tab"] = name
        STATE["refresh"]()

    def nav(name, icon):
        chosen = name == tab
        return ft.Container(ft.Row([ft.Icon(icon, color=ft.Colors.WHITE if chosen else "#f3c6c3", size=20),
                                    ft.Text(name, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600 if chosen else None)], spacing=12),
                            padding=ft.Padding(14, 10, 14, 10), border_radius=10, bgcolor="#8c1d18" if chosen else None,
                            on_click=lambda _: go(name))

    warn = sum(s != "operational" for _, s, _ in HEALTH)
    side = ft.Container(ft.Column([
        ft.Row([ft.Icon(ft.Icons.SHIELD_OUTLINED, color=ft.Colors.WHITE), ft.Text("System Owner", size=18, weight=ft.FontWeight.BOLD,
                                                                                 color=ft.Colors.WHITE)]),
        ft.Text("SB Tolosa", size=12, color="#f3c6c3"),
        ft.Container(height=12),
        *[nav(n, i) for n, (i, _) in screens.items()],
        ft.Container(expand=True),
        ft.Text(f"{warn} warning{'s' if warn != 1 else ''}" if warn else "All working", color=ft.Colors.AMBER_200 if warn else "#bfe8c9", size=12),
        ft.TextButton("Log out", icon=ft.Icons.LOGOUT, style=ft.ButtonStyle(color=ft.Colors.WHITE),
                      on_click=lambda _: STATE["logout"]()),
    ], spacing=4, expand=True), width=230, bgcolor=RED, padding=18)

    banner = [ft.Container(ft.Text("Maintenance Mode is on: only owners can sign in.", color=ft.Colors.WHITE, weight=ft.FontWeight.W_600),
                           bgcolor=AMBER, padding=10, border_radius=8)] if STATE["maintenance"] else []
    return ft.Row([side, ft.Container(ft.Column([*banner, *screens[tab][1]()], spacing=14, scroll=ft.ScrollMode.AUTO),
                                      expand=True, padding=ft.Padding(28, 24, 28, 90))],
                  expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.STRETCH)


# =====================================================================
# Variant B: Inbox. No sidebar, no tiles: one column of "things that need you", a search box for the rest.
# =====================================================================
def login_b(page, enter):
    return ft.Container(ft.Column([
        ft.Text("SB Tolosa · System", size=13, color=ft.Colors.GREY_600),
        ft.Text("Owner sign-in", size=30, weight=ft.FontWeight.BOLD),
        ft.Text("Google only: owners have no password to steal.", color=ft.Colors.GREY_700),
        ft.FilledButton("Continue with Google", icon=ft.Icons.ACCOUNT_CIRCLE, on_click=lambda _: enter(), width=320, height=48),
        ft.TextButton("Lost access? Use the recovery key kept in the office safe", on_click=lambda _: say(page, "recovery key form")),
    ], spacing=14, tight=True), padding=ft.Padding(80, 120, 80, 80), expand=True)


def landing_b(page):
    color = {"warning": AMBER, "danger": RED, "info": NAVY}

    def item(sev, title, detail, action):
        return ft.Container(ft.Row([
            ft.Container(width=6, height=56, bgcolor=color[sev], border_radius=3),
            ft.Column([ft.Text(title, size=16, weight=ft.FontWeight.W_600), ft.Text(detail, size=12, color=ft.Colors.GREY_700)],
                      spacing=2, expand=True),
            ft.FilledButton(action, on_click=lambda _: say(page, action)),
            ft.TextButton("Dismiss", on_click=lambda _: say(page, "dismissed")),
        ], spacing=14), padding=ft.Padding(0, 10, 0, 10), border=ft.border.only(bottom=ft.BorderSide(1, "#e3e7ee")))

    return ft.Container(ft.Column([
        ft.Row([ft.Text("Good evening, owner.", size=26, weight=ft.FontWeight.BOLD, expand=True),
                ft.TextField(hint_text="Find an admin, a setting, a restore point…", prefix_icon=ft.Icons.SEARCH, width=380)]),
        ft.Text(f"{len(ATTENTION)} things need you. Everything else is fine.", color=ft.Colors.GREY_700),
        ft.Column([item(*a) for a in ATTENTION], spacing=0),
        ft.Text("Quiet, all working", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREY_600),
        ft.Row([ft.Row([ft.Icon(ft.Icons.CHECK_CIRCLE, color=GREEN, size=16), ft.Text(n, size=12)], spacing=4)
                for n, s, _ in HEALTH if s == "operational"], wrap=True, spacing=18),
        ft.Text("What owners did lately", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.GREY_600),
        *[ft.Text(f"{w}  ·  {who}  ·  {what}", size=12, color=ft.Colors.GREY_800) for w, who, what in OWNER_LOG],
    ], spacing=12, scroll=ft.ScrollMode.AUTO), padding=ft.Padding(80, 40, 80, 40), width=1000, expand=True)


# =====================================================================
# Variant C: Console. Dark, dense, tabbed. Nothing like the staff app, so nobody confuses the two.
# =====================================================================
DARK, PANEL, INK, DIM = "#11151c", "#1a2030", "#e6edf3", "#8b98a9"


def login_c(page, enter):
    return ft.Container(ft.Container(ft.Column([
        ft.Text("sb-tolosa // system console", size=13, color=DIM, font_family="Consolas"),
        ft.TextField(label="owner", color=INK, border_color=DIM),
        ft.TextField(label="password", password=True, color=INK, border_color=DIM),
        ft.TextField(label="6-digit code sent to the owner's Gmail", color=INK, border_color=DIM),
        ft.FilledButton("Enter console", on_click=lambda _: enter()),
        ft.Text("Opens only from this PC or the Tailscale network. Not on the public Funnel link.", size=11, color=AMBER),
    ], spacing=12, tight=True), width=420, padding=26, bgcolor=PANEL, border_radius=8),
        alignment=ft.alignment.center, expand=True, bgcolor=DARK)


def landing_c(page):
    def table(headers, rows):
        return ft.DataTable(columns=[ft.DataColumn(ft.Text(h, color=DIM, size=12)) for h in headers],
                            rows=[ft.DataRow(cells=[ft.DataCell(c if isinstance(c, ft.Control) else ft.Text(c, color=INK, size=12))
                                                    for c in r]) for r in rows],
                            heading_row_height=34, data_row_min_height=34, data_row_max_height=40, column_spacing=28)

    tabs = {
        "Health": table(["Component", "Status", "Detail"], [(n, chip(s), d) for n, s, d in HEALTH]),
        "Administrators": table(["Name", "Username", "Status", "Last sign-in", ""],
                                [(n, u, chip(s), w, ft.TextButton("Unlock" if s == "Locked" else "Disable",
                                                                  on_click=lambda _, n=n: say(page, f"act on {n}")))
                                 for n, u, s, w in ADMINS]),
        "Backups": ft.Column([ft.Row([ft.FilledButton("Back up now", on_click=lambda _: say(page, "backup")),
                                     ft.Text("Nightly at 12:00 · keeps 14", color=DIM)])] +
                             [ft.Row([ft.Text(p, color=INK, width=320, font_family="Consolas"),
                                      ft.OutlinedButton("Restore", on_click=lambda _, p=p: say(page, f"restore {p}: asks to type RESTORE"))])
                              for p in RESTORE_POINTS], spacing=10),
        "Config": ft.Column([ft.Text(t, color=INK, font_family="Consolas") for t in (
            f"maintenance_mode      = {str(STATE['maintenance']).lower()}", f"public_portal_enabled = {str(STATE['portal']).lower()}",
            "session_timeout_min   = 60", "upload_max_size_mb    = 25", "allowed_file_types    = pdf, jpg, png",
            "transit_overdue_hours = 24", "retention_years       = 5")] +
            [ft.Text("Branding, office names and document types stay with Administrators.", size=11, color=DIM)], spacing=6),
        "Owner log": table(["When", "Who", "What"], OWNER_LOG),
    }
    body = ft.Container(tabs["Health"], padding=20, bgcolor=PANEL, border_radius=8, expand=True)

    def pick(e):
        body.content = tabs[e.control.data]
        for b in bar.controls:
            b.style = ft.ButtonStyle(color=INK if b.data == e.control.data else DIM)
        page.update()

    bar = ft.Row([ft.TextButton(k, data=k, on_click=pick, style=ft.ButtonStyle(color=INK if k == "Health" else DIM)) for k in tabs])
    return ft.Container(ft.Column([
        ft.Row([ft.Text("system console", size=18, color=INK, font_family="Consolas", expand=True),
                ft.Text("1 warning", color=AMBER), ft.Text("  owner@this-pc", color=DIM)]),
        bar, body,
    ], spacing=10, expand=True), bgcolor=DARK, padding=20, expand=True)


VARIANTS = {"A": ("Control room", login_a, landing_a), "B": ("Inbox", login_b, landing_b), "C": ("Console", login_c, landing_c)}


def main(page: ft.Page):
    page.title = "PROTOTYPE · System Owner"
    page.padding = 0
    page.bgcolor = "#f6f7fb"
    state = {"variant": "A"}

    def render():
        name, login, landing = VARIANTS[state["variant"]]
        view = login(page, lambda: go_screen("landing")) if STATE["screen"] == "login" else landing(page)
        label.value = f"{state['variant']} ({name}) · {STATE['screen'].title()}"
        page.controls[:] = [ft.Stack([ft.Container(view, left=0, top=0, right=0, bottom=0),
                                      ft.Container(switcher, alignment=ft.alignment.bottom_center, bottom=16, left=0, right=0)],
                                     expand=True)]
        print(f"[prototype] variant={state['variant']} screen={STATE['screen']} maintenance={STATE['maintenance']} portal={STATE['portal']}")
        page.update()

    STATE["refresh"] = lambda: render()
    STATE["logout"] = lambda: go_screen("login")

    def go_screen(which):
        STATE["screen"] = which
        render()

    def cycle(step):
        keys = list(VARIANTS)
        page.go(f"/?variant={keys[(keys.index(state['variant']) + step) % len(keys)]}")

    def routed(_):
        query = parse_qs(urlparse(page.route).query)
        wanted = query.get("variant", ["A"])[0].upper()
        state["variant"] = wanted if wanted in VARIANTS else "A"
        if "screen" in query:
            STATE["screen"] = "login" if query["screen"][0] == "login" else "landing"
        if "tab" in query:  # A's screens: ?variant=A&tab=Backups
            STATE["a_tab"] = query["tab"][0]
        render()

    def keys(e):
        if e.key in ("Arrow Left", "Arrow Right"):  # Flet sends no keys while a text field has focus
            cycle(-1 if e.key == "Arrow Left" else 1)

    label = ft.Text("", color=ft.Colors.WHITE, weight=ft.FontWeight.BOLD)
    switcher = ft.Container(ft.Row([
        ft.IconButton(ft.Icons.CHEVRON_LEFT, icon_color=ft.Colors.WHITE, on_click=lambda _: cycle(-1)), label,
        ft.IconButton(ft.Icons.CHEVRON_RIGHT, icon_color=ft.Colors.WHITE, on_click=lambda _: cycle(1)),
        ft.TextButton("Login / Landing", style=ft.ButtonStyle(color=ft.Colors.AMBER_200),
                      on_click=lambda _: go_screen("landing" if STATE["screen"] == "login" else "login")),
    ], tight=True, spacing=4), bgcolor="#e6000000", border_radius=24, padding=ft.Padding(8, 2, 14, 2),
        shadow=ft.BoxShadow(blur_radius=18, color="#66000000"))

    page.on_route_change = routed
    page.on_keyboard_event = keys
    page.controls.append(ft.Container())
    routed(None)


if __name__ == "__main__":
    ft.app(target=main, view=ft.AppView.WEB_BROWSER, port=8599)
