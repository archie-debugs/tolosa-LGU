"""Public Submissions: complaints and documents sent in from the public site.

Opening one marks it Viewed and Mark received marks it Received. The sender's tracking page shows both.
"""

from datetime import datetime

import flet as ft

from frontend.admin.documents import ALL, DROPDOWN_EVENT
from frontend.admin.tracking_ui import TrackingWidgets

KINDS = ("Complaint", "Document")
STATUSES = ("New", "Viewed", "Received")
SORTS = ("Newest first", "Oldest first")


def _when(value):
    if not value:
        return "-"
    try:
        return datetime.fromisoformat(value).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return value


def status_label(item):
    return "Received" if item.get("received_at") else "Viewed" if item.get("viewed_at") else "New"


def build_public_submissions_view(page, api, surface_card):
    """`api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises."""
    widgets = TrackingWidgets(page)
    state = {"items": [], "open": None}
    rows = ft.Column(spacing=10)
    notice = ft.Text("", size=12, color=ft.Colors.RED_700)
    result_text = widgets.hint("")

    # The same filter bar as Documents; filters apply to the list already loaded, no new request.
    field_style = {
        "dense": True, "text_size": 14, "border_radius": 10, "border_color": widgets.line_color(),
        "focused_border_color": widgets.accent(), "filled": True, "bgcolor": widgets.card_color(),
        "content_padding": ft.Padding(14, 12, 10, 12),
    }

    def dropdown(label, options, value=ALL):
        return ft.Dropdown(data=label, value=value, options=[ft.dropdown.Option(key=key, text=text) for key, text in options],
                           **field_style, **{DROPDOWN_EVENT: lambda _: render()})

    def filter_box(control):
        return ft.Column([ft.Text(control.data, size=13, weight=ft.FontWeight.W_600, color=widgets.heading_color()), control],
                         spacing=6, width=140 if widgets.phone else 190)

    search_field = ft.TextField(
        hint_text="Search by reference, title, sender, contact…", prefix_icon=ft.Icons.SEARCH, expand=True, height=50,
        on_change=lambda _: render(), on_submit=lambda _: render(),
        **{**field_style, "content_padding": ft.Padding(14, 14, 14, 14)},
    )
    type_filter = dropdown("Type", [(ALL, ALL), *[(kind, kind) for kind in KINDS]])
    status_filter = dropdown("Status", [(ALL, ALL), *[(name, name) for name in STATUSES]])
    from_year = dropdown("From year", [(ALL, "Any")])
    to_year = dropdown("To year", [(ALL, "Any")])
    sort_filter = dropdown("Sort", [(name, name) for name in SORTS], value="Newest first")
    filters = [type_filter, status_filter, from_year, to_year]

    def status_chip(item):
        label = status_label(item)
        color = {"New": ft.Colors.ORANGE_700, "Viewed": ft.Colors.BLUE_700, "Received": ft.Colors.GREEN_700}[label]
        return ft.Container(ft.Text(label, size=11, weight=ft.FontWeight.BOLD, color=color),
                            padding=ft.Padding(10, 3, 10, 3), border_radius=999, border=ft.border.all(1, color))

    def act(path, then=None):
        try:
            item = api("POST", path)
        except Exception as error:
            notice.value = str(error)
            page.update()
            return
        if then:
            then(item)
        load()

    def open_file(item):
        try:
            page.launch_url(api("POST", f"/public-submissions/{item['id']}/download-token")["download_url"])
        except Exception as error:
            notice.value = str(error)
            page.update()

    def toggle(item):
        if state["open"] == item["id"]:
            state["open"] = None
            return load()
        state["open"] = item["id"]
        if item.get("viewed_at"):
            return load()
        act(f"/public-submissions/{item['id']}/view")  # the sender now sees Viewed

    def details(item):
        lines = [
            ("From", item.get("name")),
            ("Contact", item.get("contact")),
            ("Sent", _when(item.get("submitted_at"))),
            ("Viewed", f"{_when(item.get('viewed_at'))} by {item.get('viewed_by')}" if item.get("viewed_at") else "-"),
            ("Received", f"{_when(item.get('received_at'))} by {item.get('received_by')}" if item.get("received_at") else "-"),
        ]
        actions = []
        if item.get("has_file"):
            actions.append(ft.OutlinedButton("Open file", icon=ft.Icons.PICTURE_AS_PDF_OUTLINED, on_click=lambda _: open_file(item)))
        if not item.get("received_at"):
            actions.append(ft.FilledButton("Mark received", icon=ft.Icons.TASK_ALT,
                                           on_click=lambda _: act(f"/public-submissions/{item['id']}/receive")))
        return ft.Column(
            [
                *([ft.Text(item["details"], size=14, color=widgets.body_color(), selectable=True)] if item.get("details") else []),
                *[ft.Row([ft.Container(widgets.hint(label), width=80), ft.Text(value or "-", size=13, color=widgets.body_color(), selectable=True, expand=True)])
                  for label, value in lines],
                ft.Row(actions, spacing=10, wrap=True),
            ],
            spacing=8,
        )

    def row(item):
        is_open = state["open"] == item["id"]
        header = ft.Row(
            [
                ft.Column(
                    [
                        ft.Text(item.get("subject") or item["kind"], size=15, weight=ft.FontWeight.W_600, color=widgets.link_color()),
                        widgets.hint(f"{item['reference']} · {item.get('name')} · {_when(item.get('submitted_at'))}"),
                    ],
                    spacing=2,
                    expand=True,
                ),
                status_chip(item),
                ft.Icon(ft.Icons.EXPAND_LESS if is_open else ft.Icons.EXPAND_MORE, color=widgets.body_color()),
            ],
            spacing=12,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        return ft.Container(
            content=ft.Column([header, *([ft.Divider(height=1), details(item)] if is_open else [])], spacing=10),
            padding=ft.Padding(14, 12, 14, 12),
            bgcolor=widgets.tone("#F7FAFE", "#1B2430"),
            border=ft.border.all(1, widgets.line_color()),
            border_radius=12,
            on_click=lambda _: toggle(item),
        )

    def year(item):
        return (item.get("submitted_at") or "")[:4]

    def matches(item):
        text = (search_field.value or "").strip().lower()
        fields = ("reference", "subject", "name", "contact", "details", "kind")
        return ((not text or any(text in str(item.get(field) or "").lower() for field in fields))
                and type_filter.value in (ALL, item.get("kind"))
                and status_filter.value in (ALL, status_label(item))
                and (from_year.value == ALL or year(item) >= from_year.value)
                and (to_year.value == ALL or year(item) <= to_year.value))

    def render(update=True):
        if from_year.value != ALL and to_year.value != ALL and from_year.value > to_year.value:
            from_year.value, to_year.value = to_year.value, from_year.value
        shown = sorted(filter(matches, state["items"]), key=lambda item: item.get("submitted_at") or "",
                       reverse=sort_filter.value == "Newest first")
        total = len(state["items"])
        result_text.value = f"Showing {len(shown)} of {total} submission{'s' if total != 1 else ''}" if total else ""
        empty = "No submissions match your search or filters." if total else "Nothing has been sent yet."
        rows.controls = [row(item) for item in shown] or [widgets.hint(empty)]
        if update:
            page.update()

    def clear_filters(_=None):
        search_field.value = ""
        for control in filters:
            control.value = ALL
        sort_filter.value = "Newest first"
        render()

    def load(_=None, update=True):
        notice.value = ""
        try:
            # shortcut: every submission is loaded and filtered here; add server-side paging if they reach thousands.
            state["items"] = api("GET", "/public-submissions").get("items", [])
        except Exception as error:
            state["items"], notice.value = [], str(error)
        years = sorted({year(item) for item in state["items"] if year(item)}, reverse=True)
        for control in (from_year, to_year):
            control.options = [ft.dropdown.Option(key=ALL, text="Any"), *[ft.dropdown.Option(key=y, text=y) for y in years]]
            if control.value not in years:
                control.value = ALL
        render(update)

    view = surface_card(
        ft.Column(
            [
                ft.Row(
                    [
                        ft.Column([widgets.title("Quasi-Judicial Documents"),
                                   widgets.hint("Sent from the public site. Opening one tells the sender it was viewed.")],
                                  spacing=2, expand=True),
                        ft.IconButton(ft.Icons.REFRESH, tooltip="Refresh", on_click=load),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    [
                        search_field,
                        ft.IconButton(ft.Icons.FILTER_ALT_OFF_OUTLINED, icon_color=widgets.accent(), tooltip="Clear filters", on_click=clear_filters)
                        if widgets.phone else
                        ft.TextButton("Clear filters", icon=ft.Icons.FILTER_ALT_OUTLINED, on_click=clear_filters,
                                      style=ft.ButtonStyle(color=widgets.accent())),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row([filter_box(control) for control in [*filters, sort_filter]], spacing=16, run_spacing=12, wrap=True),
                ft.Row([result_text, notice], spacing=12, wrap=True),
                rows,
            ],
            spacing=14,
        ),
    )
    load(update=False)
    return view
