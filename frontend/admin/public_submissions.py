"""Quasi-Judicial Documents: complaints and documents sent in from the public site.

Laid out like the document pages (banner, count tiles, filters, a sheet of rows). Opening one marks it
Viewed and Mark received marks it Received. The sender's tracking page shows both.
"""

from datetime import datetime

import flet as ft

from frontend.admin import preferences

from frontend.admin.documents import ALL, DROPDOWN_EVENT
from frontend.admin.tracking_ui import TrackingWidgets

KINDS = ("Complaint", "Document")
STATUSES = ("New", "Viewed", "Received")
STATUS_COLORS = {"New": ft.Colors.ORANGE_700, "Viewed": ft.Colors.BLUE_700, "Received": ft.Colors.GREEN_700}
SORTS = ("Newest first", "Oldest first")
WIDTHS = {"reference": 130, "type": 100, "from": 170, "contact": 170, "status": 100, "sent": 130}


def _when(value):
    if not value:
        return "-"
    try:
        return preferences.when_text(datetime.fromisoformat(value).astimezone())
    except ValueError:
        return value


def status_label(item):
    return "Received" if item.get("received_at") else "Viewed" if item.get("viewed_at") else "New"


def build_public_submissions_view(page, api, surface_card):
    """`api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises."""
    widgets = TrackingWidgets(page)
    phone = widgets.phone
    accent = widgets.accent()
    state = {"items": [], "open": None}
    kpi_row = ft.ResponsiveRow(spacing=12, run_spacing=12)
    rows = ft.Column(spacing=0, data="tour-qj-rows")
    notice = ft.Text("", size=12, color=ft.Colors.RED_700)
    result_text = widgets.hint("")

    # The same filter bar as Documents; filters apply to the list already loaded, no new request.
    field_style = {
        "dense": True, "text_size": 14, "border_radius": 10, "border_color": widgets.line_color(),
        "focused_border_color": accent, "filled": True, "bgcolor": widgets.card_color(),
        "content_padding": ft.Padding(14, 12, 10, 12),
    }

    def dropdown(label, options, value=ALL):
        return ft.Dropdown(data=label, value=value, options=[ft.dropdown.Option(key=key, text=text) for key, text in options],
                           **field_style, **{DROPDOWN_EVENT: lambda _: render()})

    def filter_box(control):
        return ft.Column([ft.Text(control.data, size=12 if phone else 13, weight=ft.FontWeight.W_600, color=widgets.heading_color()), control],
                         spacing=4 if phone else 6, width=140 if phone else 190)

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

    def act(path):
        try:
            api("POST", path)
        except Exception as error:
            notice.value = str(error)
            page.update()
            return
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
            return render()
        state["open"] = item["id"]
        if item.get("viewed_at"):
            return render()
        act(f"/public-submissions/{item['id']}/view")  # the sender now sees Viewed

    def status_chip(item):
        label = status_label(item)
        return widgets.chip(label, STATUS_COLORS[label])

    def details(item):
        lines = [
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
        return ft.Container(
            ft.Column(
                [
                    *([ft.Text(item["details"], size=14, color=widgets.body_color(), selectable=True)] if item.get("details") else []),
                    *[ft.Row([ft.Container(widgets.hint(label), width=80), ft.Text(value or "-", size=13, color=widgets.body_color(), selectable=True, expand=True)])
                      for label, value in lines],
                    ft.Row(actions, spacing=10, wrap=True),
                ],
                spacing=8,
            ),
            padding=ft.Padding(16, 12, 16, 14),
            bgcolor=widgets.tint(),
            border=ft.Border(bottom=ft.BorderSide(1, widgets.line_color())),
        )

    def cell(value, width):
        text = str(value or "").strip()
        content = ft.Text(text or "—", size=12, color=widgets.body_color() if text else widgets.muted_color(),
                          max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, tooltip=text or None)
        return ft.Container(content, expand=True) if width is None else ft.Container(content, width=width)

    def header_row():
        columns = (("Reference", WIDTHS["reference"]), ("Title", None), ("Type", WIDTHS["type"]), ("From", WIDTHS["from"]),
                   ("Contact", WIDTHS["contact"]), ("Status", WIDTHS["status"]), ("Sent", WIDTHS["sent"]))
        return ft.Container(
            ft.Row([ft.Container(widgets.hint(text.upper()), expand=True) if width is None else ft.Container(widgets.hint(text.upper()), width=width)
                    for text, width in columns], spacing=12),
            padding=ft.Padding(4, 4, 4, 6), border=ft.Border(bottom=ft.BorderSide(1, widgets.line_color())),
        )

    def sheet_row(item):
        return widgets.list_row(
            [
                ft.Text(item["reference"], size=12, weight=ft.FontWeight.BOLD, color=widgets.link_color(), width=WIDTHS["reference"]),
                ft.Container(ft.Text(item.get("subject") or item["kind"], size=13, color=widgets.heading_color(), max_lines=1,
                                     overflow=ft.TextOverflow.ELLIPSIS, tooltip=item.get("subject")), expand=True),
                cell(item.get("kind"), WIDTHS["type"]),
                cell(item.get("name"), WIDTHS["from"]),
                cell(item.get("contact"), WIDTHS["contact"]),
                ft.Container(ft.Row([status_chip(item)], spacing=0), width=WIDTHS["status"]),
                cell(_when(item.get("submitted_at")), WIDTHS["sent"]),
            ],
            on_click=lambda _: toggle(item),
        )

    def phone_card(item):
        return ft.Container(
            ft.Column(
                [
                    ft.Row([ft.Text(item["reference"], size=13, weight=ft.FontWeight.BOLD, color=widgets.link_color(), expand=True), status_chip(item)],
                           spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                    ft.Text(item.get("subject") or item["kind"], size=13, color=widgets.heading_color(), max_lines=2, overflow=ft.TextOverflow.ELLIPSIS),
                    widgets.hint(f"{item['kind']} · {item.get('name')} · {_when(item.get('submitted_at'))}"),
                ],
                spacing=4,
            ),
            padding=ft.Padding(12, 10, 12, 10),
            border=ft.border.all(1, widgets.line_color()),
            border_radius=10,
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

    def show_status(status):
        status_filter.value = ALL if status is None or status_filter.value == status else status
        render()

    def render_kpis():
        counts = {name: sum(status_label(item) == name for item in state["items"]) for name in STATUSES}
        cards = [
            (None, "All submissions", len(state["items"]), "Sent from the public site", ft.Icons.INBOX_OUTLINED, ft.Colors.BLUE_700),
            ("New", "New", counts["New"], "Not yet opened", ft.Icons.MARK_EMAIL_UNREAD_OUTLINED, STATUS_COLORS["New"]),
            ("Viewed", "Viewed", counts["Viewed"], "Opened, not yet received", ft.Icons.VISIBILITY_OUTLINED, STATUS_COLORS["Viewed"]),
            ("Received", "Received", counts["Received"], "Marked received", ft.Icons.TASK_ALT, STATUS_COLORS["Received"]),
        ]
        kpi_row.controls = []
        for status, title, value, detail, icon, color in cards:
            active = status is not None and status_filter.value == status
            card = widgets.stat_card(title, value, "Showing these" if active else detail, icon, color,
                                     col={"xs": 12, "sm": 6, "xl": 3}, tile=True, active=active)
            card.on_click, card.ink = (lambda _, s=status: show_status(s)), True
            card.tooltip = "Show all" if status is None else f"Show only: {title.lower()}"
            kpi_row.controls.append(card)

    def render(update=True):
        if from_year.value != ALL and to_year.value != ALL and from_year.value > to_year.value:
            from_year.value, to_year.value = to_year.value, from_year.value
        shown = sorted(filter(matches, state["items"]), key=lambda item: item.get("submitted_at") or "",
                       reverse=sort_filter.value == "Newest first")
        total = len(state["items"])
        result_text.value = f"Showing {len(shown)} of {total} submission{'s' if total != 1 else ''}" if total else ""
        render_kpis()
        if shown:
            lines = []
            for item in shown:
                lines.append(phone_card(item) if phone else sheet_row(item))
                if state["open"] == item["id"]:
                    lines.append(details(item))
            rows.spacing = 8 if phone else 0
            rows.controls = lines if phone else [header_row(), *lines]
        else:
            rows.controls = [widgets.empty_box("No submissions match your search or filters." if total else
                                               "Nothing has been sent yet. Complaints and documents from the public site appear here.")]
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

    refresh_button = ft.IconButton(ft.Icons.REFRESH, icon_color=ft.Colors.WHITE, tooltip="Refresh", on_click=load)
    banner = widgets.banner("Quasi-Judicial Documents", "Complaints and documents sent from the public site. Opening one tells the sender it was viewed.",
                            ft.Icons.GAVEL, corner=refresh_button)
    kpi_card = surface_card(kpi_row, padding=10 if phone else 18, expand=False)
    kpi_card.data = "tour-qj-tiles"
    list_card = surface_card(
        ft.Column(
            [
                ft.Row(
                    [
                        search_field,
                        ft.IconButton(ft.Icons.FILTER_ALT_OFF_OUTLINED, icon_color=accent, tooltip="Clear filters", on_click=clear_filters)
                        if phone else
                        ft.TextButton("Clear filters", icon=ft.Icons.FILTER_ALT_OUTLINED, on_click=clear_filters, style=ft.ButtonStyle(color=accent)),
                    ],
                    spacing=12,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row([filter_box(control) for control in [*filters, sort_filter]], spacing=16, run_spacing=12, wrap=True, data="tour-qj-filters"),
                ft.Row([result_text, notice], spacing=12, wrap=True),
                rows,
            ],
            spacing=16,
        ),
        padding=12 if phone else 22,
        expand=False,
    )
    load(update=False)
    return ft.Column([banner, kpi_card, list_card], spacing=16, expand=False, tight=True)
