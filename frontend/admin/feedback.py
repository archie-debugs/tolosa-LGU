"""Feedback (Administrator): bug reports, suggestions and questions from every app.

Laid out like Quasi-Judicial Documents: banner, count tiles, filters, then rows that open under
themselves. Opening a New one marks it Read; Mark resolved closes it.
"""

from datetime import datetime

import flet as ft

from frontend.admin import preferences

from frontend.admin.documents import ALL, DROPDOWN_EVENT
from frontend.admin.tracking_ui import TrackingWidgets
from frontend.help_feedback import KINDS

STATUSES = ("New", "Read", "Resolved")
STATUS_COLORS = {"New": ft.Colors.ORANGE_700, "Read": ft.Colors.BLUE_700, "Resolved": ft.Colors.GREEN_700}
KIND_ICONS = {"Bug": ft.Icons.BUG_REPORT_OUTLINED, "Suggestion": ft.Icons.LIGHTBULB_OUTLINE, "Question": ft.Icons.HELP_OUTLINE}


def _when(value):
    try:
        return preferences.when_text(datetime.fromisoformat(value).astimezone()) if value else "-"
    except ValueError:
        return value


def sender(item):
    if item.get("username"):
        return f"{item['username']} ({item.get('role') or 'staff'})"
    return f"{item.get('name') or 'Visitor'} (public site)"


def build_feedback_view(page, api, surface_card):
    """`api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises."""
    widgets = TrackingWidgets(page)
    accent = widgets.accent()
    state = {"items": [], "open": None}
    kpi_row = ft.ResponsiveRow(spacing=12, run_spacing=12, data="tour-fb-tiles")
    rows = ft.Column(spacing=8, data="tour-fb-rows")
    notice = ft.Text("", size=12, color=ft.Colors.RED_700)
    style = {"dense": True, "text_size": 14, "border_radius": 10, "border_color": widgets.line_color(),
             "focused_border_color": accent, "filled": True, "bgcolor": widgets.card_color()}

    def dropdown(label, options):
        return ft.Dropdown(label=label, value=ALL, options=[ft.dropdown.Option(key=k, text=k) for k in (ALL, *options)],
                           width=190, **style, **{DROPDOWN_EVENT: lambda _: render()})

    kind_filter, status_filter = dropdown("Type", KINDS), dropdown("Status", STATUSES)

    def act(path, **kwargs):
        try:
            return api("POST", path, **kwargs)
        except Exception as error:
            notice.value = str(error)
            page.update()

    def set_status(item, status):
        if act(f"/feedback/{item['id']}/status", json={"status": status}) is not None:
            load()

    def toggle(item):
        state["open"] = None if state["open"] == item["id"] else item["id"]
        if state["open"] and item["status"] == "New":
            if status_filter.value == "New":
                status_filter.value = ALL  # it is Read now: keep it on screen while it is open
            return set_status(item, "Read")
        render()

    def open_screenshot(item):
        link = act(f"/feedback/{item['id']}/screenshot-token")
        if link:
            page.launch_url(link["download_url"])

    def details(item):
        actions = []
        if item.get("has_screenshot"):
            actions.append(ft.OutlinedButton("Open screenshot", icon=ft.Icons.IMAGE_OUTLINED, on_click=lambda _: open_screenshot(item)))
        if item["status"] != "Resolved":
            actions.append(ft.FilledButton("Mark resolved", icon=ft.Icons.TASK_ALT, on_click=lambda _: set_status(item, "Resolved")))
        else:
            actions.append(ft.OutlinedButton("Reopen", icon=ft.Icons.REPLAY, on_click=lambda _: set_status(item, "Read")))
        lines = [("From", sender(item)), ("Contact", item.get("contact")), ("Sent from", item.get("screen")),
                 ("Sent", _when(item.get("submitted_at"))),
                 ("Handled", f"{_when(item.get('handled_at'))} by {item.get('handled_by')}" if item.get("handled_by") else None)]
        return ft.Column([
            ft.Text(item["message"], size=14, color=widgets.body_color(), selectable=True),
            *[ft.Row([ft.Container(widgets.hint(label), width=80), ft.Text(value, size=13, color=widgets.body_color(), selectable=True, expand=True)])
              for label, value in lines if value],
            ft.Row(actions, spacing=10, wrap=True),
        ], spacing=8)

    def row(item):
        is_open = state["open"] == item["id"]
        header = ft.Row([
            ft.Icon(KIND_ICONS.get(item["kind"], ft.Icons.FEEDBACK_OUTLINED), color=accent),
            ft.Column([
                ft.Text(item["message"], size=14, weight=ft.FontWeight.W_600, color=widgets.heading_color(), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                widgets.hint(f"{item['kind']} · {sender(item)} · {_when(item.get('submitted_at'))}"),
            ], spacing=2, expand=True),
            widgets.chip(item["status"], STATUS_COLORS[item["status"]]),
            ft.Icon(ft.Icons.EXPAND_LESS if is_open else ft.Icons.EXPAND_MORE, color=widgets.body_color()),
        ], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        return ft.Container(
            ft.Column([header, *([ft.Divider(height=1), details(item)] if is_open else [])], spacing=10),
            padding=ft.Padding(14, 12, 14, 12), border=ft.border.all(1, widgets.line_color()), border_radius=10,
            on_click=lambda _: toggle(item),
        )

    def show_status(status):
        status_filter.value = ALL if status is None or status_filter.value == status else status
        render()

    def render(update=True):
        items = state["items"]
        tiles = [(None, "All feedback", len(items), ft.Icons.FEEDBACK_OUTLINED, ft.Colors.BLUE_700)] + [
            (status, status, sum(item["status"] == status for item in items), icon, STATUS_COLORS[status])
            for status, icon in (("New", ft.Icons.MARK_EMAIL_UNREAD_OUTLINED), ("Read", ft.Icons.DRAFTS_OUTLINED), ("Resolved", ft.Icons.TASK_ALT))]
        kpi_row.controls = []
        for status, title, value, icon, color in tiles:
            active = status is not None and status_filter.value == status
            tile = widgets.stat_card(title, value, "Showing these" if active else "Click to filter", icon, color,
                                     col={"xs": 12, "sm": 6, "xl": 3}, tile=True, active=active)
            tile.on_click, tile.ink = (lambda _, s=status: show_status(s)), True
            tile.tooltip = "Show all" if status is None else f"Show only: {title.lower()}"
            kpi_row.controls.append(tile)
        shown = [item for item in items if kind_filter.value in (ALL, item["kind"]) and status_filter.value in (ALL, item["status"])]
        rows.controls = [row(item) for item in shown] or [widgets.empty_box(
            "No feedback matches these filters." if items else "No feedback yet. What people send from Send Feedback appears here.")]
        if update:
            page.update()

    def load(_=None, update=True):
        notice.value = ""
        try:
            state["items"] = api("GET", "/feedback").get("items", [])
        except Exception as error:
            state["items"], notice.value = [], str(error)
        render(update)

    banner = widgets.banner("Feedback", "Bug reports, suggestions and questions from staff, SB Members and the public site.",
                            ft.Icons.FEEDBACK_OUTLINED,
                            corner=ft.IconButton(ft.Icons.REFRESH, icon_color=ft.Colors.WHITE, tooltip="Refresh", on_click=load))
    load(update=False)
    return ft.Column([
        banner,
        surface_card(kpi_row, padding=18, expand=False),
        surface_card(ft.Column([ft.Row([kind_filter, status_filter], spacing=16, wrap=True, data="tour-fb-filters"), notice, rows], spacing=16), padding=22, expand=False),
    ], spacing=16, expand=False, tight=True)
