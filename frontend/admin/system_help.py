"""System help for the staff app: a help drawer that slides over the right of any screen.

Opened from the ? in the top bar, or F1 / Ctrl+/ (Esc closes). The screen beside it stays usable. Tabs:
  This screen     help articles for the open screen, and "Show me how this screen works": a short guided
                  tour that dims the screen and explains its parts one step at a time
  Search          every article, read inside the drawer
  What's new      recent changes; a red dot on the ? until they are read
  Status & about  whether the system is reachable, the version, keyboard shortcuts, and diagnostics to copy for IT
  Report          a problem report or suggestion that carries the user, role, screen and version along

The articles are the staff guides in frontend/help_feedback.py; SCREENS_FOR says which screens each belongs to.
"""

import json
import os
import platform
import subprocess
import threading
import time
from datetime import datetime

import flet as ft
import requests

from frontend.admin.admin_shell import PANEL_ANIMATION_MS
from frontend.help_feedback import HELP, feedback_form

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8001").rstrip("/")
DOCUMENT_LISTS = {"Documents", "Ordinances", "Resolutions", "Letter Requests"}
ARCHIVED_LISTS = {"Archived Documents", "Archived Ordinances", "Archived Resolutions", "Archived Letter Requests"}
SCREENS_FOR = {
    "Register a document": DOCUMENT_LISTS | {"Dashboard"},
    "Register several documents at once": DOCUMENT_LISTS,
    "Find a document": DOCUMENT_LISTS | ARCHIVED_LISTS | {"Dashboard"},
    "Pass a document to another office, and receive it": {"Office Dashboard", "QR Tracking", "Documents"},
    "Make a document public": DOCUMENT_LISTS,
    "Archive, restore and delete": ARCHIVED_LISTS | {"Documents"},
    "Documents for SB Members": {"Documents for SB Members", "Archived Temporary Docs"},
    "Quasi-Judicial Documents": {"Quasi-Judicial Documents"},
    "Your account": {"My Account", "Settings", "Dashboard"},
}
ARTICLES = [{"title": title, "steps": steps, "screens": SCREENS_FOR.get(title, set())} for title, steps in HELP["staff"]["guides"]]
# Newest first; add a line here when a change reaches the staff.
WHATS_NEW = [
    ("Dec 11", "Help drawer", "Press ? or F1 on any screen for help about it, a guided tour, and a way to report a problem."),
    ("Dec 11", "Okay for public", "Every new document can be marked Not for public; a Public option filter shows them on every Documents tab."),
    ("Dec 11", "Quasi-Judicial Documents", "Public submissions moved under Documents, with the same look and filters as Letter Requests."),
    ("Dec 10", "Readable audit log", "Bulk registrations show as a plain sentence instead of raw data."),
]
SHORTCUTS = [("F1  or  Ctrl + /", "Open or close help"), ("Esc", "Close help or the tour"), ("Enter in a search box", "Search")]
# "Show me how": (where the card sits, title, text) for each step.
TOURS = {
    "default": [
        (ft.alignment.center_left, "The menu", "Every screen you can use is on the left. Groups like Documents open to show their parts."),
        (ft.alignment.top_right, "Bell and account", "The bell lists what needs you. Your name opens My account, Night mode and Log out."),
        (ft.alignment.center, "This screen", "Everything for this task is here. Press ? or F1 any time for help about it."),
    ],
    "documents": [
        (ft.alignment.top_right, "Register", "Register one document, or several files at once with Multiple registration."),
        (ft.alignment.top_center, "Count tiles", "Click a tile (In transit, Public, No file attached) to show only those documents."),
        (ft.alignment.center, "Search and filters", "Search by tracking number, title or author. Filters narrow by type, status, stage, office and Public option."),
        (ft.alignment.bottom_center, "The list", "Click a row to open the document: where it is, its history, its file and what you can do with it."),
    ],
    "Office Dashboard": [
        (ft.alignment.top_center, "Your office's numbers", "What is waiting to be received, what you hold, and what you sent."),
        (ft.alignment.center, "Queues", "Incoming documents wait for you to receive them; scan the QR label or open one and confirm receipt."),
        (ft.alignment.bottom_center, "Pass it on", "Open a document you hold and press Pass on to send it to the next office."),
    ],
}


def _version():
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True, timeout=3,
                              cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


VERSION = _version()


def system_status():
    """(reachable, words) for the backend."""
    try:
        response = requests.get(f"{BACKEND_URL}/health", timeout=3)
        return response.ok, "Connected" if response.ok else f"The server answered {response.status_code}"
    except requests.RequestException:
        return False, "Can't reach the server"


def articles_for(screen):
    return [a for a in ARTICLES if screen in a["screens"]] or ARTICLES[:3]


def search_articles(text):
    text = (text or "").strip().lower()
    if not text:
        return []
    return [a for a in ARTICLES if text in a["title"].lower() or any(text in step.lower() for step in a["steps"])]


def tour_for(screen):
    return TOURS.get("documents" if screen in DOCUMENT_LISTS else screen, TOURS["default"])


def mount(page, *, screen, user, role, is_dark, send_feedback):
    """The help layer for one drawn workspace.

    `screen()` names the open screen; `send_feedback(payload)` returns (True, body) or (False, message).
    Returns {"button": the top bar's ?, "layer": a full-size Stack layer over the screen, "screen_changed": fn, "keys": fn}.
    """
    ink = ft.Colors.BLUE_GREY_50 if is_dark else "#10233f"
    body = ft.Colors.BLUE_GREY_100 if is_dark else ft.Colors.BLUE_GREY_800
    muted = ft.Colors.BLUE_GREY_300 if is_dark else ft.Colors.BLUE_GREY_500
    surface = ft.Colors.GREY_900 if is_dark else ft.Colors.WHITE
    line = ft.Colors.BLUE_GREY_700 if is_dark else ft.Colors.BLUE_GREY_100
    accent = ft.Colors.BLUE_300 if is_dark else ft.Colors.BLUE_700
    tint = ft.Colors.with_opacity(0.08, ft.Colors.BLUE_700)
    # What's new stays read for the rest of the session, across screens.
    state = {"open": False, "tab": "screen", "article": None, "tour": None}

    layer = ft.Stack([], left=0, top=0, right=0, bottom=0)
    # The tour dims the whole window, sidebar included, so it sits on the page's overlay, not in the screen.
    tour_box = ft.Stack([], left=0, top=0, right=0, bottom=0, data="help-tour")
    new_dot = ft.Container(width=9, height=9, border_radius=5, bgcolor=ft.Colors.RED_500, right=8, top=8,
                           visible=not getattr(page, "help_seen_new", False))
    button = ft.Stack([ft.IconButton(ft.Icons.HELP_OUTLINE, tooltip="Help (F1)", icon_color=accent, on_click=lambda _: toggle()), new_dot])
    # It opens and closes like the notification card: it fades, slides and grows out of the top-right corner.
    drawer = ft.Container(width=420, bgcolor=surface, border=ft.Border(left=ft.BorderSide(1, line)), padding=16,
                          shadow=ft.BoxShadow(blur_radius=24, color=ft.Colors.with_opacity(0.2, ft.Colors.BLACK)),
                          visible=False, opacity=0, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                          animate_opacity=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
                          animate_offset=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC),
                          animate_scale=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC))
    # No scrim: the screen beside the drawer stays usable. Built once, so the drawer's animation plays.
    layer.controls = [ft.TransparentPointer(ft.Container(drawer, alignment=ft.alignment.top_right), left=0, top=0, right=0, bottom=0)]
    moves = {"token": 0}
    # The search box lives across redraws, so typing never loses focus; only its results are rebuilt.
    search_box = ft.TextField(hint_text="Search help", prefix_icon=ft.Icons.SEARCH, dense=True)
    search_results = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def chip(text):
        return ft.Container(ft.Text(text, size=11, weight=ft.FontWeight.W_600, color=accent), bgcolor=ft.Colors.with_opacity(0.12, accent),
                            border_radius=10, padding=ft.Padding(8, 3, 8, 3))

    def article_card(article):
        return ft.Container(
            ft.Row([ft.Icon(ft.Icons.ARTICLE_OUTLINED, color=accent, size=20),
                    ft.Column([ft.Text(article["title"], size=13, weight=ft.FontWeight.W_600, color=ink),
                               ft.Text(article["steps"][0], size=11, color=muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)], spacing=2, expand=True),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, color=muted, size=18)], spacing=10),
            padding=10, border_radius=10, border=ft.border.all(1, line), ink=True, on_click=lambda _: open_article(article),
        )

    def reader(article):
        return ft.Column([
            ft.TextButton("Back", icon=ft.Icons.ARROW_BACK, on_click=lambda _: open_article(None)),
            ft.Text(article["title"], size=17, weight=ft.FontWeight.BOLD, color=ink),
            *[ft.Row([ft.Container(ft.Text(str(n), size=11, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE), width=22, height=22,
                                   border_radius=11, bgcolor=accent, alignment=ft.alignment.center),
                      ft.Text(step, size=13, color=body, expand=True)], vertical_alignment=ft.CrossAxisAlignment.START, spacing=10)
              for n, step in enumerate(article["steps"], start=1)],
        ], spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    def this_screen():
        name = screen()
        return ft.Column([
            ft.Container(
                ft.Row([ft.Icon(ft.Icons.TOUR_OUTLINED, color=ft.Colors.WHITE),
                        ft.Column([ft.Text("Show me how this screen works", size=14, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                                   ft.Text(f"A short tour of {name}", size=12, color=ft.Colors.with_opacity(0.85, ft.Colors.WHITE))],
                                  spacing=2, expand=True),
                        ft.Icon(ft.Icons.PLAY_ARROW, color=ft.Colors.WHITE)], spacing=12),
                padding=14, border_radius=12, bgcolor=ft.Colors.BLUE_700, ink=True, on_click=lambda _: start_tour()),
            ft.Text(f"Help for {name}", size=13, color=muted),
            *[article_card(a) for a in articles_for(name)],
        ], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def fill_results():
        found = search_articles(search_box.value)
        search_results.controls = [article_card(a) for a in found] or [
            ft.Text("Type a word like pass, public or archive." if not (search_box.value or "").strip() else "Nothing matches.", size=12, color=muted)]

    def typed(_):
        fill_results()
        page.update()

    search_box.on_change = search_box.on_submit = typed

    def whats_new():
        page.help_seen_new = True
        new_dot.visible = False
        return ft.Column([ft.Container(ft.Column([ft.Row([chip(day), ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=ink)], spacing=8),
                                                  ft.Text(text, size=12, color=body)], spacing=4),
                                       padding=10, border_radius=10, border=ft.border.all(1, line))
                          for day, title, text in WHATS_NEW], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def status_about():
        ok, words = system_status()
        copied = ft.Text("", size=11, color=ft.Colors.GREEN_700)

        def copy(_):
            page.set_clipboard(json.dumps({
                "at": datetime.now().isoformat(timespec="seconds"), "version": VERSION, "user": user, "role": role,
                "screen": screen(), "server": BACKEND_URL, "server_ok": ok, "server_status": words,
                "os": platform.platform(), "python": platform.python_version(), "flet": getattr(ft, "__version__", "?"),
                "window": [getattr(page, "width", None), getattr(page, "height", None)],
            }, indent=2))
            copied.value = "Copied. Paste it in your message to IT."
            page.update()

        return ft.Column([
            ft.Row([ft.Icon(ft.Icons.CIRCLE, size=12, color=ft.Colors.GREEN_600 if ok else ft.Colors.RED_600),
                    ft.Text(f"System: {words}", size=13, weight=ft.FontWeight.W_600, color=ink)], spacing=8),
            ft.Divider(height=1),
            ft.Text("About", size=14, weight=ft.FontWeight.BOLD, color=ink),
            ft.Text(f"SB Tolosa Document Tracking\nVersion {VERSION}", size=12, color=body),
            ft.Divider(height=1),
            ft.Text("Keyboard shortcuts", size=14, weight=ft.FontWeight.BOLD, color=ink),
            *[ft.Row([ft.Container(ft.Text(keys, size=11, color=ink, weight=ft.FontWeight.W_600), bgcolor=tint, border_radius=6,
                                   padding=ft.Padding(6, 2, 6, 2), width=170), ft.Text(what, size=12, color=body)]) for keys, what in SHORTCUTS],
            ft.Divider(height=1),
            ft.OutlinedButton("Copy diagnostics for IT", icon=ft.Icons.BUG_REPORT_OUTLINED, on_click=copy),
            copied,
        ], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def report():
        where = screen()
        return ft.Column([
            ft.Text("Sent along with your report, so you don't have to explain where you are:", size=12, color=muted),
            ft.Row([chip(f"User: {user}"), chip(f"Role: {role or '-'}"), chip(f"Screen: {where}"), chip(f"Version: {VERSION}")],
                   wrap=True, spacing=6, run_spacing=6),
            feedback_form(page, send_feedback, screen=f"Staff app · {where} · {VERSION}", body_color=body, muted_color=muted),
        ], spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    tabs = [("screen", "This screen", this_screen), ("search", "Search", None), ("new", "What's new", whats_new),
            ("status", "Status & about", status_about), ("report", "Report", report)]

    def fill_drawer():
        tab_row = ft.Row([(ft.FilledTonalButton if state["tab"] == key else ft.TextButton)(label, on_click=lambda _, k=key: set_tab(k))
                          for key, label, _ in tabs], wrap=True, spacing=2, run_spacing=2)
        if state["article"]:
            inner = reader(state["article"])
        elif state["tab"] == "search":
            fill_results()
            inner = ft.Column([search_box, search_results], spacing=8, expand=True)
        else:
            inner = next(build for key, _, build in tabs if key == state["tab"])()
        drawer.content = ft.Column([
            ft.Row([ft.Icon(ft.Icons.HELP_OUTLINE, color=accent), ft.Text("Help", size=18, weight=ft.FontWeight.BOLD, color=ink, expand=True),
                    ft.IconButton(ft.Icons.CLOSE, tooltip="Close (Esc)", on_click=lambda _: close())]),
            tab_row, ft.Divider(height=1), inner,
        ], spacing=8, expand=True)

    def tour_controls():
        steps = tour_for(screen())
        index = state["tour"]
        where, title, text = steps[index]
        last = index == len(steps) - 1
        card = ft.Container(ft.Column([
            ft.Text(f"Step {index + 1} of {len(steps)}", size=11, color=ft.Colors.AMBER_200),
            ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
            ft.Text(text, size=13, color=ft.Colors.WHITE),
            ft.Row([ft.TextButton("Skip tour", on_click=lambda _: end_tour(), style=ft.ButtonStyle(color=ft.Colors.BLUE_GREY_200)),
                    ft.Container(expand=True),
                    *([ft.OutlinedButton("Back", on_click=lambda _: move_tour(-1), style=ft.ButtonStyle(color=ft.Colors.WHITE))] if index else []),
                    ft.FilledButton("Done" if last else "Next", on_click=lambda _: move_tour(1))]),
        ], spacing=8, tight=True), width=340, bgcolor="#0b3a78", border_radius=14, padding=16, border=ft.border.all(2, ft.Colors.AMBER_300))
        return [ft.Container(bgcolor=ft.Colors.with_opacity(0.45, ft.Colors.BLACK), left=0, top=0, right=0, bottom=0),
                ft.Container(card, alignment=where, padding=60, left=0, top=0, right=0, bottom=0)]

    def place(opened):
        """The open or closed end of the drawer's animation."""
        drawer.opacity = 1 if opened else 0
        drawer.offset = ft.Offset(0 if opened else 0.04, 0)
        drawer.scale = ft.Scale(1 if opened else 0.96, alignment=ft.alignment.top_right)

    def show():
        moves["token"] += 1  # also stops a closing animation from hiding it after a quick reopen
        if not drawer.visible:
            # Drawn at the closed end first, then moved to the open end: the second update plays the animation.
            place(False)
            drawer.visible = True
            page.update()
            time.sleep(0.04)
        place(True)
        page.update()

    def hide():
        moves["token"] += 1
        token = moves["token"]
        place(False)
        page.update()

        def gone():
            if moves["token"] == token:  # not reopened meanwhile
                drawer.visible = False
                page.update()

        threading.Timer(PANEL_ANIMATION_MS / 1000 + 0.05, gone).start()

    def draw():
        if state["open"]:
            fill_drawer()
        page.overlay[:] = [item for item in page.overlay if getattr(item, "data", None) != "help-tour"]
        if state["tour"] is not None:
            tour_box.controls = tour_controls()
            page.overlay.append(tour_box)

    def redraw():
        draw()
        page.update()

    def toggle():
        state["open"], state["article"] = not state["open"], None
        draw()
        show() if state["open"] else hide()

    def close():
        if state["tour"] is not None:
            end_tour()
        elif state["open"]:
            toggle()

    def set_tab(key):
        state["tab"], state["article"] = key, None
        redraw()

    def open_article(article):
        state["article"] = article
        redraw()

    def start_tour():
        state["open"], state["tour"] = False, 0
        draw()
        hide()

    def move_tour(step):
        state["tour"] += step
        if state["tour"] >= len(tour_for(screen())):
            return end_tour()
        redraw()

    def end_tour():
        state["tour"] = None
        redraw()

    def keys(e):
        if e.key == "F1" or (e.key == "/" and e.ctrl):
            if state["tour"] is None:
                toggle()
        elif e.key == "Escape":
            close()

    def screen_changed():
        # The drawer follows you to the next screen, showing that screen's help.
        state["article"], state["tour"] = None, None
        draw()

    draw()
    return {"button": button, "layer": layer, "screen_changed": screen_changed, "keys": keys}
