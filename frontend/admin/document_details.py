"""Document details: what a document is, where it is now, its full trail, and what your office can do with it."""

import base64
import inspect
import time
from urllib.parse import quote

import flet as ft

from frontend.admin import preferences

from frontend.admin.screen import dialog_width
from frontend.admin.stage_panel import build_stage_section
from frontend.admin.tracking_ui import TrackingWidgets, document_reference, format_elapsed, format_time, parse_time, remark_list, stage_color

# What an office can record having done to a document it holds. Receiving is its own step.
ACTION_TYPES = ("Signed", "Reviewed", "Approved", "Noted", "Other")

# Where the document is now: (icon, colour).
LOCATION_STYLES = {
    "held": (ft.Icons.APARTMENT, ft.Colors.GREEN_700),
    "in_transit": (ft.Icons.LOCAL_SHIPPING_OUTLINED, ft.Colors.AMBER_800),
    "archived": (ft.Icons.ARCHIVE_OUTLINED, ft.Colors.BLUE_GREY_600),
    "unrouted": (ft.Icons.HOURGLASS_EMPTY, ft.Colors.BLUE_GREY_600),
}


# Flet 0.28 takes base64 text in `src_base64`; newer releases take the bytes in `src`.
IMAGE_TAKES_BASE64 = "src_base64" in inspect.signature(ft.Image.__init__).parameters

POP_MS = 250  # how long the Document details pop-up takes to pop in


def outline(color):
    side = ft.BorderSide(1, color)
    return ft.Border(left=side, top=side, right=side, bottom=side)


def format_date(value):
    """'Oct 20, 2026 09:30 AM', or 'Oct 20, 2026' for a date without a time."""
    if not value or value == "-":
        return "-"
    text = str(value)
    parsed = parse_time(text)
    if not parsed:
        return text
    if len(text) <= 10:
        return preferences.date_text(parsed)
    return preferences.when_text(parsed.astimezone())


def describe_location(location, events):
    """(headline, detail) for the location banner."""
    state = location.get("state")
    since, actor = location.get("since"), location.get("actor")
    if state == "in_transit":
        detail = f"Sent from {location.get('office') or '-'}" + (f" by {actor}" if actor else "")
        return f"In transit → {location.get('to_office') or '-'}", f"{detail} · {format_time(since)} · waiting {format_elapsed(since)}"
    if state == "archived":
        headline = f"Archived on {format_date(since)}" + (f" by {actor}" if actor else "")
        return headline, f"Last held by {location['office']}" if location.get("office") else ""
    if state == "held":
        last_move = next((event for event in events if event.get("type") in ("received", "registered")), {})
        how = "Received" if last_move.get("type") == "received" else "Registered"
        detail = f"{how}" + (f" by {actor}" if actor else "") + (f" · held {format_elapsed(since)}" if since else "")
        return f"Held by {location.get('office') or '-'}" + (f" since {format_time(since)}" if since else ""), detail
    return "Not routed yet", "No office has this document on record."


PASS_FROM_DASHBOARD = "To pass this on, open it from the Office Dashboard."


def open_document_details(
    page,
    dialog,
    api,
    document_id,
    *,
    normalize,
    qr_token=None,
    load_qr_image=None,
    can_edit=False,
    can_download=False,
    can_print=False,
    can_change_stage=False,
    can_change_visibility=False,
    open_pass=None,
    open_edit=None,
    preview=None,
    download=None,
    print_document=None,
    replace_file=None,
    archive=None,
    restore=None,
    keep_or_delete=None,
    delete_permanently=None,
    on_change=None,
    on_done=None,
):
    """Load a document into `dialog` and open it; raises when it cannot be loaded.

    With `on_done`, the details fill the page instead (after a QR scan), with big
    Receive / Pass on buttons and a Done button that calls `on_done()`. A scan is only for
    receiving and passing on: the file cannot be previewed or downloaded, the stage is shown but
    not changed, and the details stay folded until asked for.

    `api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises.
    The backend decides what the user's office can do now (receive, pass on, record an
    action); the `can_*` flags only cover what the user's permissions allow.
    `can_change_visibility` adds Make public / Make private (not on a scan or an archived document).
    `print_document`, `replace_file` and `archive` (active documents) and `restore`, `keep_or_delete`
    and `delete_permanently` (archived ones) each take the document; pass only those the user may do.
    Each one but Print closes the details first, as it opens its own dialog.
    `qr_token` is set when the document was opened by scanning its QR code; receiving needs it.
    `open_pass` is given only where passing is done (the Office Dashboard and a QR scan); elsewhere an
    office that may pass the document is pointed to the Office Dashboard instead.
    A document the office does not hold comes back `tracking_only`: where it is and its trail.
    `load_qr_image(document_id)` returns the QR code as base64 PNG, or None when the
    user may not see it. `on_change()` runs after a receipt, action or stage change is recorded.
    A measure's stage section comes from frontend/admin/stage_panel.py.
    """
    widgets = TrackingWidgets(page)
    scan = on_done is not None
    # "extras" are the QR image and stage section, loaded once the office may open the document.
    # "full" unfolds the details on the scan page.
    state = {"payload": None, "confirming": False, "action": None, "notice": ("", False), "extras": None, "full": False}

    def fetch():
        state["payload"] = api("GET", f"/documents/{document_id}/overview")
        if state["extras"] is None and not (state["payload"].get("document") or {}).get("tracking_only"):
            state["extras"] = (
                load_qr_image(document_id) if load_qr_image and not scan else None,
                build_stage_section(page, api, document_id, can_change=can_change_stage and not scan, on_saved=stage_saved),
            )

    def notify(message, error=False):
        state["notice"] = (message, error)

    def changed():
        if on_change:
            try:
                on_change()
            except Exception:
                pass

    def summary():
        return normalize(state["payload"].get("document") or {})

    def close_then(callback):
        dialog.open = False
        page.update()
        callback(summary())

    def pass_on(_):
        if on_done is None:
            close_then(open_pass)
        else:
            # The full-page details stay underneath the pass dialog and show the new location after.
            open_pass(summary(), on_passed=lambda: reload())

    def reload(update=True):
        try:
            fetch()
        except Exception as exc:
            notify(f"Unable to refresh the document: {exc}", error=True)
        render()
        if update:
            page.update()

    def receive(_):
        tracking_number = (state["payload"].get("document") or {}).get("tracking_number") or ""
        state["confirming"] = False
        try:
            api("POST", f"/documents/qr/{quote(qr_token, safe='')}/receipt", json={})
            notify(f"Received {tracking_number}. Your office holds it now.")
            changed()
        except Exception as exc:
            notify(f"Unable to receive {tracking_number}: {exc}", error=True)
        reload()

    def save_action(notes_field):
        tracking_number = (state["payload"].get("document") or {}).get("tracking_number") or ""
        action_type = state["action"]
        try:
            api(
                "POST",
                f"/documents/qr/{quote(tracking_number, safe='')}/actions",
                json={"action_type": action_type, "notes": (notes_field.value or "").strip() or None},
            )
            state["action"] = None
            notify(f"Recorded: {action_type}.")
            changed()
        except Exception as exc:
            notify(f"Unable to record {action_type}: {exc}", error=True)
        reload()

    def set_public(public):
        tracking_number = (state["payload"].get("document") or {}).get("tracking_number") or ""
        try:
            api("PUT", f"/documents/{document_id}", json={"is_public": public})
            notify(f"{tracking_number} is now {'public' if public else 'private'}.")
            changed()
        except Exception as exc:
            notify(f"Unable to make {tracking_number} {'public' if public else 'private'}: {exc}", error=True)
        reload()

    def set_state(update=True, **changes):
        state.update(changes)
        notify("")
        render()
        if update:
            page.update()

    def tags(document):
        chips = []
        if document.get("stage"):
            chips.append(widgets.chip(document["stage"], stage_color(document["stage"])))
        if "is_public" in document:
            chips.append(widgets.chip("Public", ft.Colors.TEAL_700) if document.get("is_public") else widgets.chip("Private", ft.Colors.BLUE_GREY_600))
        if document.get("public_allowed") is False:
            chips.append(widgets.chip("Not for public", ft.Colors.BLUE_GREY_600))
        if document.get("status"):
            chips.append(widgets.chip(document["status"], ft.Colors.INDIGO_600))
        due = widgets.due_chip(document)
        if due is not None:
            chips.append(due)
        if document.get("archived"):
            chips.append(widgets.chip("Archived", ft.Colors.BLUE_GREY_600))
        return chips

    def header(document):
        reference = document_reference(document)
        return ft.Column(
            [
                ft.Text(
                    (document.get("tracking_number") or "-") + (f" · {reference}" if reference else ""),
                    size=12,
                    weight=ft.FontWeight.BOLD,
                    color=widgets.link_color(),
                ),
                ft.Text(document.get("title") or "Untitled", size=18, weight=ft.FontWeight.BOLD, color=widgets.heading_color()),
                ft.Row(tags(document), spacing=6, wrap=True),
            ],
            spacing=4,
        )

    def location_banner(location, events):
        icon, color = LOCATION_STYLES.get(location.get("state"), LOCATION_STYLES["unrouted"])
        headline, detail = describe_location(location, events)
        return ft.Container(
            content=ft.Row(
                [
                    ft.Icon(icon, color=color, size=26),
                    ft.Column(
                        [
                            ft.Text(headline, size=14, weight=ft.FontWeight.BOLD, color=widgets.heading_color()),
                            *([ft.Text(detail, size=12, color=widgets.muted_color())] if detail else []),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                ],
                spacing=12,
            ),
            padding=12,
            bgcolor=ft.Colors.with_opacity(0.08, color),
            border=ft.Border(left=ft.BorderSide(4, color)),
            border_radius=10,
            data="tour-det-where",
        )

    def action_buttons(document, can):
        attachments = [item for item in document.get("attachments") or [] if isinstance(item, dict) and item.get("id")]
        has_pdf = any(
            (item.get("mime_type") or "").lower() == "application/pdf" or str(item.get("original_filename") or "").lower().endswith(".pdf")
            for item in attachments
        )
        buttons = []
        if can.get("receive") and qr_token:
            if state["confirming"]:
                buttons += [
                    ft.FilledButton("Confirm receipt", icon=ft.Icons.CHECK, on_click=receive),
                    ft.TextButton("Cancel", on_click=lambda _: set_state(confirming=False)),
                ]
            else:
                buttons.append(ft.FilledButton("Receive", icon=ft.Icons.MOVE_TO_INBOX_OUTLINED, on_click=lambda _: set_state(confirming=True)))
        if can.get("pass") and open_pass:
            # The backend refuses to pass on a document without its file.
            buttons.append(ft.FilledButton("Pass on", icon=ft.Icons.SEND_OUTLINED, on_click=pass_on, disabled=not attachments,
                                           tooltip=None if attachments else "Attach the document's file before passing it on."))
        if can.get("record_action") and state["action"] is None:
            buttons.append(ft.OutlinedButton("Record action", icon=ft.Icons.TASK_ALT, on_click=lambda _: set_state(action="")))
        if has_pdf and (can_download or can_print) and preview and not scan:
            buttons.append(ft.OutlinedButton("Preview", icon=ft.Icons.VISIBILITY_OUTLINED, on_click=lambda _: preview(summary())))
        if attachments and can_download and download and not scan:
            buttons.append(ft.OutlinedButton("Download", icon=ft.Icons.DOWNLOAD_OUTLINED, on_click=lambda _: download(summary())))
        public = bool(document.get("is_public"))
        # A document set as not for public has no Make public.
        if (can_change_visibility and "is_public" in document and not document.get("archived") and not scan
                and (public or document.get("public_allowed") is not False)):
            buttons.append(ft.OutlinedButton("Make private" if public else "Make public", icon=ft.Icons.PUBLIC_OFF if public else ft.Icons.PUBLIC,
                                             on_click=lambda _: set_public(not public)))
        if has_pdf and can_print and print_document and not scan:
            buttons.append(ft.OutlinedButton("Print", icon=ft.Icons.PRINT_OUTLINED, on_click=lambda _: print_document(summary())))
        archived = bool(document.get("archived"))
        if can_edit and open_edit and not archived and not scan:
            buttons.append(ft.OutlinedButton("Edit", icon=ft.Icons.EDIT_OUTLINED, on_click=lambda _: close_then(open_edit)))
        if not scan:
            danger = ft.ButtonStyle(color=ft.Colors.RED_700)
            for label, icon, handler, shown, style in (
                # The same dialog attaches a file to a document registered without one.
                ("Replace file" if attachments else "Attach file", ft.Icons.UPLOAD_FILE, replace_file, can_edit and not archived, None),
                ("Archive", ft.Icons.ARCHIVE_OUTLINED, archive, not archived, None),
                ("Restore", ft.Icons.UNARCHIVE_OUTLINED, restore, archived, None),
                ("Keep longer or delete", ft.Icons.MORE_TIME, keep_or_delete, archived and document.get("retain_until"), None),
                ("Delete permanently", ft.Icons.DELETE_FOREVER_OUTLINED, delete_permanently, archived, danger),
            ):
                if handler and shown:
                    buttons.append(ft.OutlinedButton(label, icon=icon, style=style, on_click=lambda _, h=handler: close_then(h)))
        if not buttons:
            return None
        for button in buttons:
            button.data = f"tour-det:{button.text}"  # the help tour explains the buttons that are here
        if scan:
            # Full width and tall enough to tap on a phone.
            for button in buttons:
                button.height = 48
            return ft.Column(buttons, spacing=8, horizontal_alignment=ft.CrossAxisAlignment.STRETCH, data="tour-det-actions")
        return ft.Row(buttons, spacing=8, run_spacing=8, wrap=True, data="tour-det-actions")

    def action_panel():
        """Choose what was done, add a note, save."""
        notes = ft.TextField(label="Notes (optional)", multiline=True, min_lines=2, max_lines=4)
        choices = [
            (ft.FilledButton if state["action"] == action_type else ft.OutlinedButton)(
                action_type, on_click=lambda _, value=action_type: set_state(action=value)
            )
            for action_type in ACTION_TYPES
        ]
        return ft.Container(
            content=ft.Column(
                [
                    widgets.title("What did your office do with this document?"),
                    ft.Row(choices, spacing=8, run_spacing=8, wrap=True),
                    notes,
                    ft.Row(
                        [
                            ft.FilledButton("Save action", icon=ft.Icons.SAVE_OUTLINED, disabled=not state["action"], on_click=lambda _: save_action(notes)),
                            ft.TextButton("Cancel", on_click=lambda _: set_state(action=None)),
                        ],
                        spacing=8,
                    ),
                ],
                spacing=10,
            ),
            padding=12,
            border=outline(widgets.line_color()),
            border_radius=10,
        )

    def field(label, value):
        return ft.Column(
            [widgets.hint(label), ft.Text(str(value) if value not in (None, "") else "-", size=13, color=widgets.body_color(), selectable=True)],
            spacing=2,
            col={"xs": 12, "sm": 6},
        )

    def details_grid(document):
        """Only fields this user's view of the document carries; office staff get fewer."""
        attachments = [item for item in document.get("attachments") or [] if isinstance(item, dict)]
        file_names = ", ".join(str(item.get("original_filename")) for item in attachments if item.get("original_filename"))
        candidates = [
            ("Document type", "document_type", None),
            ("Category", "category", None),
            ("Legislative number", "document_number", None),
            ("Series year", "series_year", None),
            ("Originating office", "originating_office", None),
            ("Status", "status", None),
            ("Referred to", "assigned_to", None),
            ("Action required", "action_required", None),
            ("Author", "author", None),
            ("Registered", "created_at", format_date),
            ("Registered by", "created_by", None),
            ("Last updated", "updated_at", format_date),
        ]
        # date_registered is the registration day; it only stands in for older records without created_at.
        document = {**document, "created_at": document.get("created_at") or document.get("date_registered")}
        fields = [field(label, (formatter or (lambda v: v))(document.get(key))) for label, key, formatter in candidates if key in document]
        fields.append(field("File", file_names or document.get("attachment_name") or "No file attached"))
        return ft.ResponsiveRow(fields, spacing=16, run_spacing=12, data="tour-det-fields")

    def text_block(label, text):
        return ft.Column([widgets.hint(label), ft.Text(text, size=13, color=widgets.body_color(), selectable=True)], spacing=2)

    def qr_block(qr_base64):
        image = ft.Image(src_base64=qr_base64, width=180, height=180) if IMAGE_TAKES_BASE64 else ft.Image(src=base64.b64decode(qr_base64), width=180, height=180)
        return ft.Column(
            [
                widgets.hint("QR code"),
                ft.Container(content=image, padding=8, bgcolor=ft.Colors.WHITE, border_radius=10, width=196, height=196),
                widgets.hint("Scan to track this document."),
            ],
            spacing=6,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            data="tour-det-qr",
        )

    def render():
        payload = state["payload"] or {}
        document = payload.get("document") or {}
        events = payload.get("events") or []
        can = payload.get("can") or {}
        message, error = state["notice"]
        buttons = action_buttons(document, can)
        trail = [
            ft.Divider(height=1, color=widgets.line_color()),
            ft.Column([
                widgets.title(f"Trail ({len(events)})"),
                ft.Column([widgets.event_row(event, show_document=False) for event in events] or [widgets.empty("No movement recorded yet.")], spacing=0),
            ], spacing=14, data="tour-det-trail"),
        ]
        if document.get("tracking_only"):
            if can.get("receive"):
                note = (
                    "Scanned. Confirm receipt to open this document; your office holds it from then on."
                    if qr_token
                    else "Sent to your office. Scan the QR code on the document with your phone to receive it."
                )
            else:
                note = "Your office does not hold this document. You can track where it goes, but not open it."
            render_sections([
                header(document),
                location_banner(payload.get("location") or {}, events),
                ft.Container(widgets.hint(note), data="tour-det-tracking"),
                *([ft.Text(message, size=12, color=ft.Colors.RED_700 if error else ft.Colors.GREEN_700)] if message else []),
                *([buttons] if buttons else []),
                *trail,
                *([next_scan_hint()] if scan else []),
            ])
            return
        qr_base64, stage_section = state["extras"] or (None, None)
        remarks = document.get("remark_history") or ([{"text": document["remarks"]}] if document.get("remarks") else [])
        grid = details_grid(document)
        body = (
            ft.ResponsiveRow(
                [
                    ft.Container(grid, col={"xs": 12, "md": 8}),
                    ft.Container(qr_block(qr_base64), col={"xs": 12, "md": 4}),
                ],
                spacing=16,
                run_spacing=16,
            )
            if qr_base64
            else grid
        )
        body.data = "tour-det-about"
        actions = [
            header(document),
            location_banner(payload.get("location") or {}, events),
            *([ft.Text(message, size=12, color=ft.Colors.RED_700 if error else ft.Colors.GREEN_700)] if message else []),
            *([buttons] if buttons else []),
            *([ft.Container(widgets.hint(PASS_FROM_DASHBOARD), data="tour-det-pass")] if can.get("pass") and not open_pass else []),
            *([action_panel()] if can.get("record_action") and state["action"] is not None else []),
        ]
        if scan and not state["full"]:
            if not buttons:
                actions.append(widgets.hint("There is nothing for your office to do with this document right now."))
            render_sections([*actions, details_toggle(), next_scan_hint()])
            return
        sections = [
            *actions,
            *([details_toggle()] if scan else []),
            ft.Divider(height=1, color=widgets.line_color()),
            body,
            *([ft.Container(text_block("Description", document["description"]), data="tour-det-description")] if document.get("description") else []),
            *([ft.Column([widgets.hint("Remarks"), remark_list(widgets, remarks)], spacing=6, data="tour-det-remarks")] if remarks else []),
            *([ft.Divider(height=1, color=widgets.line_color()), ft.Container(stage_section, data="tour-det-stage")] if stage_section else []),
            *trail,
            *([next_scan_hint()] if scan else []),
        ]
        render_sections(sections)

    def details_toggle():
        full = state["full"]
        return ft.TextButton(
            "Hide details" if full else "View full details",
            icon=ft.Icons.EXPAND_LESS if full else ft.Icons.EXPAND_MORE,
            on_click=lambda _: set_state(full=not full),
        )

    def next_scan_hint():
        return ft.Container(
            content=widgets.hint("To open the next document, scan its QR label."),
            padding=ft.Padding(0, 4, 0, 16),
        )

    def render_sections(sections):
        if scan:
            render_full_page(sections)
            return
        fill_card(ft.Container(
            content=ft.Column(sections, spacing=14, scroll=ft.ScrollMode.AUTO),
            width=dialog_width(page, 680),
            padding=ft.Padding(4, 0, 4, 0),
        ))

    def close(_):
        dialog.open = False
        page.update()

    def fill_card(body):
        # Swapping what is inside the card never replays the pop-in, so a reload after an action stays still.
        card.content = ft.Column(
            [
                ft.Text("Document details", size=22, color=widgets.heading_color()),
                ft.Container(body, expand=1, expand_loose=True),  # the details scroll; title and Close stay put
                ft.Row([ft.TextButton("Close", on_click=close)], alignment=ft.MainAxisAlignment.END),
            ],
            spacing=14,
            tight=True,
        )

    def render_full_page(sections):
        top_bar = ft.Row(
            [
                ft.Text("Scanned document", size=16, weight=ft.FontWeight.BOLD, color=widgets.heading_color(), expand=True),
                ft.FilledButton("Done", icon=ft.Icons.CHECK, on_click=lambda _: on_done()),
            ],
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        column = ft.Column(
            [
                top_bar,
                ft.Divider(height=1, color=widgets.line_color()),
                ft.Column(sections, spacing=14, scroll=ft.ScrollMode.AUTO, expand=True),
            ],
            spacing=10,
            expand=True,
        )
        # A phone uses the whole screen; a wider screen keeps it to a readable column in the middle.
        wide = (getattr(page, "width", None) or 0) > 760
        content = ft.Row([ft.Container(column, width=720)], alignment=ft.MainAxisAlignment.CENTER,
                         vertical_alignment=ft.CrossAxisAlignment.STRETCH, expand=True) if wide else column
        page.scroll = None  # the details column scrolls itself; see frontend/admin/admin_shell.py
        page.clean()
        page.add(
            ft.Container(
                content=content,
                padding=ft.Padding(16, 12, 16, 0),
                bgcolor=widgets.card_color(),
                expand=True,
            )
        )

    def stage_saved():
        changed()
        reload()

    if scan:
        fetch()
        render()
        page.update()
        return True

    # The pop-up opens on the click with a spinner and pops in: it grows from 92% while fading in.
    # The dialog itself is see-through so the whole card animates, not just its contents.
    pop = ft.animation.Animation(POP_MS, ft.AnimationCurve.EASE_OUT)
    card = ft.Container(
        scale=0.92,
        opacity=0,
        animate_scale=pop,
        animate_opacity=pop,
        bgcolor=widgets.card_color(),
        border_radius=28,
        padding=ft.Padding(24, 24, 24, 12),
        width=dialog_width(page, 680) + 48,  # its contents and padding: the tour's stand-in for the dialog would stretch it
        shadow=ft.BoxShadow(blur_radius=24, color=ft.Colors.with_opacity(0.25, ft.Colors.BLACK)),
    )
    fill_card(ft.Container(ft.ProgressRing(), width=dialog_width(page, 680), height=160, alignment=ft.alignment.center))
    dialog.title, dialog.actions, dialog.content = None, [], card
    dialog.bgcolor, dialog.elevation, dialog.content_padding = ft.Colors.TRANSPARENT, 0, 0
    dialog.open = True
    page.update()
    card.scale, card.opacity = 1, 1
    page.update()
    popping = time.monotonic()
    try:
        fetch()
    except Exception:
        dialog.open = False
        page.update()
        raise
    # Drawing the details freezes the browser for about 150ms, so let the pop-in finish first or it
    # stutters. The extra 100ms covers the browser drawing the pop-up before the pop-in starts.
    if card.page:  # only a card on a real page animates
        time.sleep(max(0, (POP_MS + 100) / 1000 - (time.monotonic() - popping)))
    render()
    page.update()
    return True
