"""QR Tracking screen: scan a document to see where it is, and watch documents move between offices."""

from urllib.parse import quote

import flet as ft

from frontend.admin.tracking_ui import TrackingWidgets, document_reference, format_elapsed, format_time

# Where a scanned document is now: (headline, icon, colour).
LOCATION_STYLES = {
    "in_transit": ("In transit", ft.Icons.LOCAL_SHIPPING_OUTLINED, ft.Colors.AMBER_800),
    "held": ("At office", ft.Icons.APARTMENT, ft.Colors.GREEN_700),
    "archived": ("Archived", ft.Icons.ARCHIVE_OUTLINED, ft.Colors.BLUE_GREY_600),
    "unrouted": ("Not routed yet", ft.Icons.HOURGLASS_EMPTY, ft.Colors.BLUE_GREY_600),
}

IN_TRANSIT = "in_transit"
CARD_LIST_SIZE = 10  # a clicked card lists its 10 latest; the backend sends no more
# Each count card, and what the list beside Recent activity shows while it is clicked:
# key, title, list subtitle, message when the list is empty.
CARDS = {
    IN_TRANSIT: ("In transit", "Oldest first. Select a document to see its route.",
                 "Nothing in transit. Every handed-off document has been received."),
    "overdue": ("Overdue", "Waiting longest first. Select a document to see its route.",
                "Nothing overdue. Every document in transit is within its time."),
    "sent_today": ("Sent today", "Latest first. Select a document to see its route.", "Nothing has been sent today."),
    "received_today": ("Received today", "Latest first. Select a document to see its route.", "Nothing has been received today."),
    "actions_today": ("Actions today", "Latest first. Select a document to see its route.", "No actions have been recorded today."),
    "scans_today": ("Scans today", "Latest first, unrecognized codes included.", "Nothing has been scanned today."),
}


def build_qr_tracking_view(page, api, surface_card, open_details=None):
    """`api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises.
    `open_details(document)` opens a tracked document's details, when the user may see them."""

    widgets = TrackingWidgets(page)
    heading_color, body_color, muted_color, link_color = widgets.heading_color, widgets.body_color, widgets.muted_color, widgets.link_color
    list_row, empty = widgets.list_row, widgets.empty

    updated_text = ft.Text("", size=11, color=muted_color())
    error_text = ft.Text("", size=12, color=ft.Colors.RED_700, visible=False)
    kpi_row = ft.ResponsiveRow(spacing=12, run_spacing=12, data="tour-qr-tiles")
    transit_title = ft.Text("In transit", size=17, weight=ft.FontWeight.BOLD, color=link_color())
    transit_header = ft.Container()
    transit_list = ft.Column(spacing=0)
    # Which count card is filtering the list; In transit when none is.
    state = {"card": IN_TRANSIT, "payload": {}}
    activity_list = ft.Column(spacing=0)
    # How many recent activities to show; the backend takes 10, 20 or 30.
    activity_size = ft.Dropdown(
        value="10",
        options=[ft.dropdown.Option(str(size), f"{size} recent") for size in (10, 20, 30)],
        width=140,
        text_size=13,
        content_padding=ft.Padding(12, 8, 4, 8),
        border_radius=10,
        tooltip="How many recent activities to show",
    )

    # The box around it draws the border, so the field itself has none.
    scan_field = ft.TextField(
        hint_text="Scan a QR code or type a tracking number, then press Enter",
        autofocus=True,
        expand=True,
        border=ft.InputBorder.NONE,
        text_size=14,
        content_padding=ft.Padding(4, 14, 12, 14),
    )
    trail_panel = ft.Column(spacing=10, visible=False)

    def event_row(event, show_document):
        return widgets.event_row(event, show_document, on_open=lambda value: track(value, scan=False))

    def choose_card(key):
        """Show only the clicked card's list; clicking it again goes back to In transit."""
        state["card"] = IN_TRANSIT if state["card"] == key else key
        render_monitor(state["payload"])
        page.update()

    def transit_row(item):
        return list_row(
            [
                widgets.document_cell(item),
                ft.Column(
                    [
                        ft.Text(f"{item.get('from_office') or '-'} → {item.get('to_office') or '-'}", size=12, color=body_color()),
                        ft.Text(f"Sent {format_time(item.get('sent_at'))}" + (f" by {item['sent_by']}" if item.get("sent_by") else ""), size=11, color=muted_color()),
                    ],
                    spacing=1,
                    expand=True,
                ),
                widgets.waiting_chip(item),
            ],
            on_click=lambda _, value=item.get("tracking_number"): track(value, scan=False),
        )

    def render_monitor(payload):
        state["payload"] = payload
        summary = payload.get("summary") or {}
        overdue_hours = payload.get("overdue_hours") or 24
        counts = [
            (IN_TRANSIT, summary.get("in_transit", 0), "Sent, awaiting receipt", ft.Icons.LOCAL_SHIPPING_OUTLINED, ft.Colors.AMBER_700),
            ("overdue", summary.get("overdue", 0), f"Waiting {overdue_hours}h or more", ft.Icons.WARNING_AMBER_ROUNDED, ft.Colors.RED_400),
            ("sent_today", summary.get("sent_today", 0), "Handoffs started", ft.Icons.SEND_OUTLINED, ft.Colors.BLUE_700),
            ("received_today", summary.get("received_today", 0), "Receipts confirmed", ft.Icons.MOVE_TO_INBOX_OUTLINED, ft.Colors.GREEN_600),
            ("actions_today", summary.get("actions_today", 0), "Signed, reviewed, noted…", ft.Icons.TASK_ALT, ft.Colors.DEEP_PURPLE_300),
            ("scans_today", summary.get("scans_today", 0), f"{summary.get('unrecognized_today', 0)} unrecognized", ft.Icons.QR_CODE_SCANNER, ft.Colors.TEAL_600),
        ]
        cards = []
        for key, value, detail, icon, color in counts:
            showing = state["card"] == key and key != IN_TRANSIT
            card = widgets.stat_card(CARDS[key][0], value, "Showing these" if showing else detail, icon, color,
                                     col={"xs": 6, "md": 4, "xl": 2}, active=state["card"] == key)
            card.on_click = lambda _, k=key: choose_card(k)
            card.ink = True
            widgets.levitate_on_hover(card)
            card.tooltip = "Show what is in transit" if key == IN_TRANSIT or showing else f"Show only: {CARDS[key][0].lower()}"
            cards.append(card)
        kpi_row.controls = cards

        key = state["card"]
        title, subtitle, nothing = CARDS[key]
        in_transit = payload.get("in_transit") or []
        if key == IN_TRANSIT:
            rows = [transit_row(item) for item in in_transit]
        elif key == "overdue":
            rows = [transit_row(item) for item in in_transit if item.get("overdue")][:CARD_LIST_SIZE]
        else:
            rows = [event_row(event, show_document=True) for event in ((payload.get("card_lists") or {}).get(key) or [])[:CARD_LIST_SIZE]]
        transit_title.value = f"{title} ({len(rows)})"
        transit_header.content = widgets.card_title(transit_title, ft.Icons.DESCRIPTION_OUTLINED, subtitle=subtitle)
        transit_list.controls = rows or [widgets.empty_box(nothing)]

        events = payload.get("recent_activity") or []
        activity_list.controls = [event_row(event, show_document=True) for event in events] or [
            widgets.empty_box("No tracking activity yet.", icon=ft.Icons.DESCRIPTION_OUTLINED, centered=True)
        ]
        updated_text.value = f"Updated {format_time(payload.get('generated_at'))}"

    def refresh(_=None, update=True):
        error_text.visible = False
        try:
            render_monitor(api("GET", f"/documents/qr/monitor?limit={activity_size.value or 10}"))
        except Exception as exc:
            error_text.value = f"Unable to load QR tracking: {exc}"
            error_text.visible = True
        if update:
            page.update()

    def render_trail(payload):
        document = payload.get("document") or {}
        location = payload.get("location") or {}
        headline, icon, color = LOCATION_STYLES.get(location.get("state"), LOCATION_STYLES["unrouted"])
        if location.get("state") == "in_transit":
            where = f"{location.get('office') or '-'} → {location.get('to_office') or '-'}"
        else:
            where = location.get("office") or "No office recorded"
        since = f"for {format_elapsed(location.get('since'))} (since {format_time(location.get('since'))})" if location.get("since") else ""
        reference = document_reference(document)

        events = payload.get("events") or []
        trail_panel.controls = [
            ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text(document.get("tracking_number") or "-", size=13, weight=ft.FontWeight.BOLD, color=link_color()),
                            ft.Text(document.get("title") or "Untitled", size=16, weight=ft.FontWeight.BOLD, color=heading_color()),
                            *([ft.Text(reference, size=12, color=muted_color())] if reference else []),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                    *([ft.OutlinedButton("Details", icon=ft.Icons.DESCRIPTION_OUTLINED, on_click=lambda _, d=document: open_details(d))] if open_details and document.get("id") else []),
                    ft.IconButton(ft.Icons.CLOSE, tooltip="Clear", on_click=clear_trail),
                ],
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
            ft.Container(
                content=ft.Row(
                    [
                        ft.Icon(icon, color=color, size=28),
                        ft.Column(
                            [
                                ft.Text(headline.upper(), size=11, weight=ft.FontWeight.BOLD, color=color),
                                ft.Text(where, size=16, weight=ft.FontWeight.BOLD, color=heading_color()),
                                *([ft.Text(since, size=12, color=muted_color())] if since else []),
                            ],
                            spacing=2,
                            expand=True,
                        ),
                    ],
                    spacing=14,
                ),
                padding=14,
                bgcolor=ft.Colors.with_opacity(0.08, color),
                border=ft.Border(left=ft.BorderSide(4, color)),
                border_radius=10,
            ),
            ft.Text(f"Route history ({len(events)})", size=13, weight=ft.FontWeight.BOLD, color=body_color()),
            ft.Column([event_row(event, show_document=False) for event in events] or [empty("No movement recorded yet.")], spacing=0),
        ]
        trail_panel.visible = True

    def track(value=None, scan=True):
        """Show a document's route. `scan` is off for a document picked from a list: that isn't a scan."""
        value = (value if isinstance(value, str) else scan_field.value or "").strip()
        if not value:
            return
        scan_field.value = value
        try:
            render_trail(api("GET", f"/documents/qr/{quote(value, safe='')}/trail" + ("" if scan else "?scan=false")))
        except Exception as exc:
            message = "No document matches that QR code or tracking number." if "not recognized" in str(exc).lower() else f"Lookup failed: {exc}"
            trail_panel.controls = [ft.Row([ft.Icon(ft.Icons.ERROR_OUTLINE, color=ft.Colors.RED_700), ft.Text(message, size=13, color=ft.Colors.RED_700)], spacing=8)]
            trail_panel.visible = True
        # Refresh the counts too: the lookup itself is recorded as a scan.
        refresh(update=False)
        page.update()

    def clear_trail(_=None):
        scan_field.value = ""
        trail_panel.visible = False
        trail_panel.controls = []
        page.update()

    scan_field.on_submit = lambda _: track()
    activity_size.on_change = refresh

    scan_box = ft.Container(
        content=ft.Row(
            [
                ft.Container(
                    content=ft.Icon(ft.Icons.QR_CODE_SCANNER, color=widgets.accent(), size=24),
                    width=46, height=46, border_radius=10,
                    alignment=ft.Alignment(0, 0),
                    bgcolor=widgets.tint(),
                ),
                scan_field,
            ],
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding(4, 2, 4, 2),
        bgcolor=widgets.card_color(),
        border=ft.border.all(1, widgets.line_color()),
        border_radius=12,
        expand=True,
    )
    track_button = ft.FilledButton(
        "Track", icon=ft.Icons.SEARCH, on_click=lambda _: track(), height=52,
        style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=12), bgcolor=ft.Colors.BLUE_800, color=ft.Colors.WHITE, padding=ft.Padding(14 if widgets.phone else 26, 0, 14 if widgets.phone else 26, 0)),
    )

    refresh(update=False)
    return ft.Column(
        [
            widgets.banner(
                "QR Tracking", "Scan a document to see where it is, and watch documents move between offices.", ft.Icons.QR_CODE_2,
                corner=ft.IconButton(ft.Icons.REFRESH, icon_color=ft.Colors.WHITE, tooltip="Refresh", on_click=refresh),
            ),
            error_text,
            surface_card(
                ft.Column(
                    [
                        ft.Row([scan_box, track_button], spacing=16, vertical_alignment=ft.CrossAxisAlignment.CENTER, data="tour-qr-scan"),
                        trail_panel,
                    ],
                    spacing=14,
                ),
                padding=20,
            ),
            kpi_row,
            ft.ResponsiveRow(
                [
                    ft.Container(
                        surface_card(
                            ft.Column(
                                [transit_header, transit_list],
                                spacing=16,
                            ),
                            padding=20,
                        ),
                        col={"xs": 12, "xl": 7},
                        data="tour-qr-transit",
                    ),
                    ft.Container(
                        surface_card(
                            ft.Column(
                                [
                                    widgets.card_title("Recent activity", ft.Icons.SCHEDULE, trailing=activity_size),
                                    updated_text,
                                    activity_list,
                                ],
                                spacing=12,
                            ),
                            padding=20,
                        ),
                        col={"xs": 12, "xl": 5},
                        data="tour-qr-activity",
                    ),
                ],
                spacing=16,
                run_spacing=16,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        ],
        spacing=16,
    )
