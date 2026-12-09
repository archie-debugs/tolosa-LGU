"""Public Submissions: complaints and documents sent in from the public site.

Opening one marks it Viewed and Mark received marks it Received. The sender's tracking page shows both.
"""

from datetime import datetime

import flet as ft

from frontend.admin.tracking_ui import TrackingWidgets

KINDS = ("Complaint", "Document")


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
    state = {"kind": "Complaint", "open": None}
    rows = ft.Column(spacing=10)
    notice = ft.Text("", size=12, color=ft.Colors.RED_700)
    tabs = ft.Row(spacing=8, wrap=True)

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

    def choose(kind):
        state["kind"], state["open"] = kind, None
        load()

    def load(_=None, update=True):
        notice.value = ""
        tabs.controls = [
            (ft.FilledButton if kind == state["kind"] else ft.OutlinedButton)(
                "Complaints" if kind == "Complaint" else "Documents", on_click=lambda _, kind=kind: choose(kind))
            for kind in KINDS
        ]
        try:
            items = api("GET", "/public-submissions", params={"kind": state["kind"]}).get("items", [])
        except Exception as error:
            items, notice.value = [], str(error)
        rows.controls = [row(item) for item in items] or [widgets.hint("Nothing has been sent yet.")]
        if update:
            page.update()

    view = surface_card(
        ft.Column(
            [
                ft.Row(
                    [
                        ft.Column([widgets.title("Public Submissions"),
                                   widgets.hint("Sent from the public site. Opening one tells the sender it was viewed.")],
                                  spacing=2, expand=True),
                        ft.IconButton(ft.Icons.REFRESH, tooltip="Refresh", on_click=load),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                tabs,
                notice,
                rows,
            ],
            spacing=14,
        ),
    )
    load(update=False)
    return view
