"""Registration: add new documents into an office, one at a time or several files at once."""

import inspect
import os
import re
from datetime import date

import flet as ft

from frontend.admin.definition_fields import DocumentTypeField
from frontend.admin.screen import dialog_width
from frontend.admin.tracking_ui import TrackingWidgets

DOCUMENT_EXTENSIONS = ("pdf", "doc", "docx")
# Photos or scans of a document's pages; the backend stores them as a PDF.
IMAGE_EXTENSIONS = ("jpg", "jpeg", "png")
ALLOWED_EXTENSIONS = DOCUMENT_EXTENSIONS + IMAGE_EXTENSIONS
UNSUPPORTED = "Only PDF, DOC, DOCX, JPG and PNG files can be registered."
PRIORITIES = ("Low", "Medium", "High")
# The choices the SB's tracking sheet uses.
ACTIONS_REQUIRED = ("None", "For Agenda", "Approval", "Posting")
STATUSES = ("For information", "Approved", "Completed", "Posted")
OLDEST_YEAR = 1900
FILED = "Filed"

# Flet 0.28 labels a button with `text`; newer releases use `content`.
_BUTTON_CLASS = ft.Button if inspect.isclass(ft.Button) else (getattr(ft, "FilledButton", None) or ft.ElevatedButton)
BUTTON_TAKES_TEXT = "text" in inspect.signature(_BUTTON_CLASS.__init__).parameters


def set_label(button, text):
    if isinstance(button, ft.Container) and button.content is not None:
        button = button.content  # app.py's ft.Button stand-in wraps coloured buttons in a Container
    if BUTTON_TAKES_TEXT:
        button.text = text
    else:
        button.content = text


def on_dropdown_change(dropdown, handler):
    """Flet 0.28 calls a Dropdown's on_change; newer releases call on_select."""
    if hasattr(dropdown, "on_change"):
        dropdown.on_change = handler
    else:
        dropdown.on_select = handler


class PickerFiles:
    """Picks document files and uploads them, over a Flet FilePicker.

    `pick(multiple, on_picked)` calls `on_picked([{"name", "size"}, ...])`.
    `upload([(name, upload_url), ...], on_progress)` calls `on_progress(name, progress, error)`;
    a file is done when progress is None or reaches 1.0.
    """

    def __init__(self, page, picker):
        self.page = page
        self.picker = picker
        self.on_picked = None
        self.on_progress = None
        # Flet 0.28 reports picked files through on_result; newer releases return them from pick_files.
        if hasattr(picker, "on_result"):
            picker.on_result = lambda e: self._picked(getattr(e, "files", None))
        picker.on_upload = self._uploaded

    def _picked(self, files):
        if files and self.on_picked:
            self.on_picked([{"name": getattr(f, "name", "") or "", "size": getattr(f, "size", 0) or 0} for f in files])

    def _uploaded(self, e):
        if self.on_progress:
            self.on_progress(getattr(e, "file_name", None), getattr(e, "progress", None), getattr(e, "error", None))

    def _run(self, result, then=None):
        if inspect.isawaitable(result):
            async def wait():
                value = await result
                if then:
                    then(value)
            self.page.run_task(wait)
        elif then:
            then(result)

    def pick(self, multiple, on_picked, extensions=ALLOWED_EXTENSIONS):
        self.on_picked = on_picked
        result = self.picker.pick_files(
            allow_multiple=multiple, file_type=ft.FilePickerFileType.CUSTOM, allowed_extensions=list(extensions),
        )
        self._run(result, self._picked if result is not None else None)

    def upload(self, uploads, on_progress):
        self.on_progress = on_progress
        self._run(self.picker.upload([ft.FilePickerUploadFile(name, upload_url=url, method="PUT") for name, url in uploads]))


def upload_finished(progress):
    return progress is None or progress >= 1.0


def error_detail(exc):
    """(message, detail) from an api error; detail is the structured body when the backend sent one."""
    detail = exc.args[0] if exc.args else None
    if isinstance(detail, dict):
        return detail.get("message") or str(detail), detail
    return str(exc) or "Something went wrong.", None


def measure_kind(document_type):
    """"ordinance" or "resolution" for a measure's type, else None (as Backends/backend/stages.measure_kind)."""
    name = (document_type or "").strip().lower()
    return "ordinance" if "ordinance" in name else "resolution" if "resolution" in name else None


# The words that say a document's type in a file name or title, and each type's plural
# (as Backends/backend/tracking_numbers.TYPE_WORDS and TYPE_PLURALS).
TYPE_WORDS = {
    "Ordinance": {"ordinance", "ordinances"},
    "Resolution": {"resolution", "resolutions"},
    "Letter Request": {"letter", "letters", "request", "requests"},
}
TYPE_PLURALS = {"Ordinance": "Ordinances", "Resolution": "Resolutions", "Letter Request": "Letter Requests"}


def types_named_in(text):
    """The document types whose words appear in `text`, as whole words in any case."""
    words = set(re.findall(r"[a-z]+", (text or "").lower()))
    return [document_type for document_type, type_words in TYPE_WORDS.items() if words & type_words]


def file_name_type_problem(document_type, file_name, title):
    """Why a file cannot join a multiple registration of `document_type`, or None
    (as Backends/backend/tracking_numbers.file_name_type_problem)."""
    named = types_named_in(os.path.splitext(file_name or "")[0])
    if len(named) > 1:
        return f"Its name says both {' and '.join(named)}. Rename the file so it says one type."
    if named and named[0] != document_type:
        return f"Its name says {named[0]}, but this batch is {TYPE_PLURALS[document_type]}."
    if not named and document_type not in types_named_in(title):
        return f"Its name doesn't say what it is. Type a title that says {document_type}."
    return None


SHORTENED_NAME_NOTE = ("Windows shortened this file's name because its folder path is too long, so its title "
                       "can't be read. Type the title, or move the file to a short folder (like C:\\SB) and choose it again.")


def is_shortened_name(name):
    """A Windows short name (MUNICI~3.PDF): what a browser is given for a file whose whole path is
    longer than Windows' 260 characters. The real name can't be had from it."""
    return bool(re.fullmatch(r"[^\s.~]{1,6}~\d{1,6}(\.[^\s.]{1,3})?", os.path.basename(name or "")))


def needs_whole_name(file_name, title):
    """True while a file Windows shortened has no real title: none, or the short name typed back."""
    if not is_shortened_name(file_name):
        return False
    title = (title or "").strip()
    return not title or is_shortened_name(title) or title.lower() == os.path.splitext(os.path.basename(file_name))[0].lower()


def is_image(name):
    return os.path.splitext(name or "")[1].lower().lstrip(".") in IMAGE_EXTENSIONS


def title_from_filename(name):
    """The file's whole name, as it is, without its extension (.pdf, .docx): no length limit.
    Empty for a shortened name, so MUNICI~3 is never saved as a title."""
    if is_shortened_name(name):
        return ""
    return os.path.splitext(os.path.basename(name or ""))[0].strip()


def _accent(widgets):
    return widgets.tone(ft.Colors.BLUE_700, ft.Colors.BLUE_300)


def _field_style(widgets):
    """Inputs show a placeholder inside and their name above (see _labelled)."""
    return {
        "dense": True,
        "text_size": 13,
        "border_radius": 8,
        "border_color": widgets.line_color(),
        "focused_border_color": _accent(widgets),
        "filled": True,
        "bgcolor": widgets.card_color(),
        "content_padding": ft.Padding(12, 12, 12, 12),
    }


# Short answers shown from the ? beside a registration field.
FIELD_HELP = {
    "Referred to": "Who the document is for, e.g. SB Secretary, Vice Mayor or a committee. Shown on the list and the details.",
    "Action required": "What the SB must do: For Agenda, Approval or Posting. Choose None when it is only for information.",
    "Author": "The councilor or office that wrote or sent the document.",
    "Document type": "Ordinance and Resolution follow legislative stages; a Letter Request does not.",
    "Office": "The office that holds the document first. Employees always register into their own office.",
}


def _labelled(widgets, control, text, icon, required=False, col=None):
    """`control` under its name; `col` places it in a ResponsiveRow."""
    caption = ft.Row(
        [
            ft.Icon(icon, size=15, color=_accent(widgets)),
            ft.Text(text + (" *" if required else ""), size=12, weight=ft.FontWeight.W_600, color=widgets.heading_color()),
            # A ? beside fields people ask about; hovering it explains the field.
            *([ft.Icon(ft.Icons.HELP_OUTLINE, size=15, color=widgets.muted_color(), tooltip=FIELD_HELP[text])] if text in FIELD_HELP else []),
        ],
        spacing=6,
    )
    return ft.Column([caption, control], spacing=6, col=col, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)


def _section(widgets, icon, title, controls):
    """A card with a tinted header strip, as each part of the registration form is drawn."""
    header = ft.Container(
        content=ft.Row(
            [
                ft.Icon(icon, size=18, color=_accent(widgets)),
                ft.Text(title.upper(), size=12, weight=ft.FontWeight.BOLD, color=_accent(widgets)),
            ],
            spacing=10,
        ),
        padding=ft.Padding(14, 10, 14, 10),
        bgcolor=widgets.tone("#E8F1FD", "#1E2B38"),
    )
    return ft.Container(
        content=ft.Column(
            [header, ft.Container(ft.Column(controls, spacing=12, horizontal_alignment=ft.CrossAxisAlignment.STRETCH), padding=ft.Padding(14, 12, 14, 14))],
            spacing=0,
        ),
        bgcolor=widgets.tone("#F7FAFE", "#1B2430"),
        border=ft.border.all(1, widgets.line_color()),
        border_radius=12,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        data=f"section:{title}",  # what the form's own tour points at
    )


def _pill_button(widgets, text, icon, on_click):
    return ft.OutlinedButton(
        text,
        icon=icon,
        on_click=on_click,
        style=ft.ButtonStyle(
            shape=ft.StadiumBorder(),
            bgcolor=widgets.tone("#E8F1FD", "#1E2B38"),
            color=_accent(widgets),
            side=ft.BorderSide(1, widgets.tone(ft.Colors.BLUE_200, ft.Colors.BLUE_GREY_600)),
            padding=ft.Padding(18, 12, 18, 12),
        ),
    )


# Flet 0.21 calls button states MaterialState; newer releases call them ControlState.
_STATE = getattr(ft, "ControlState", None) or ft.MaterialState


def _primary_button(text, icon, on_click, color=ft.Colors.BLUE_700):
    """The blue Register button: one rounded shape, greyed out while it is disabled.

    The colour lives in the button's own style: a bgcolor set on the button itself is painted as a box behind
    the theme's shape, which showed as a red rectangle around a blue pill."""
    return ft.FilledButton(
        text,
        icon=icon,
        on_click=on_click,
        height=44,
        style=ft.ButtonStyle(
            shape=ft.RoundedRectangleBorder(radius=10),
            bgcolor={_STATE.DISABLED: ft.Colors.BLUE_GREY_200, _STATE.DEFAULT: color},
            color={_STATE.DISABLED: ft.Colors.WHITE, _STATE.DEFAULT: ft.Colors.WHITE},
            padding=ft.Padding(22, 0, 22, 0),
        ),
    )


def _danger_button(text, icon, on_click):
    """_primary_button in red, for what can't be undone (Delete)."""
    return _primary_button(text, icon, on_click, color=ft.Colors.RED_600)


def _upload_box(widgets, heading, hint, *buttons):
    # A phone puts the buttons under the file's name, so the name gets the full width.
    if widgets.phone:
        content = ft.Column(
            [
                ft.Row([ft.Icon(ft.Icons.CLOUD_UPLOAD_OUTLINED, size=28, color=_accent(widgets)), ft.Column([heading, hint], spacing=2, expand=True)],
                       spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row(list(buttons), spacing=8, run_spacing=8, wrap=True),
            ],
            spacing=10,
        )
    else:
        content = ft.Row(
            [
                ft.Icon(ft.Icons.CLOUD_UPLOAD_OUTLINED, size=40, color=_accent(widgets)),
                ft.Column([heading, hint], spacing=2, expand=True),
                *buttons,
            ],
            spacing=16,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    return ft.Container(
        content=content,
        padding=ft.Padding(12, 12, 12, 12) if widgets.phone else ft.Padding(18, 16, 18, 16),
        bgcolor=widgets.card_color(),
        border=ft.border.all(1.5, widgets.tone(ft.Colors.BLUE_100, ft.Colors.BLUE_GREY_700)),
        border_radius=12,
    )


class _Notice:
    """A red message box, shown only while it has something to say. Set `value` like a Text's."""

    def __init__(self):
        self.form = None  # the scrolling Column the box sits at the top of
        self.text = ft.Text("", size=12, color=ft.Colors.RED_700, expand=True)
        self.box = ft.Container(
            content=ft.Row([ft.Icon(ft.Icons.ERROR, color=ft.Colors.RED_600, size=20), self.text], spacing=10, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(12, 10, 12, 10),
            bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.RED_600),
            border=ft.border.all(1, ft.Colors.with_opacity(0.3, ft.Colors.RED_400)),
            border_radius=8,
            visible=False,
        )

    @property
    def value(self):
        return self.text.value

    @value.setter
    def value(self, text):
        self.text.value = text
        self.box.visible = bool(text)
        # The box sits at the top of its form; scroll up so a long form shows it.
        if text and self.form is not None:
            try:
                self.form.scroll_to(offset=0, duration=300)
            except Exception:
                pass  # not drawn on a page yet (tests, or before the dialog opens)


def load_options(api):
    options = api("GET", "/documents/registration/options")
    return {
        "offices": options.get("offices") or [],
        "default_office_id": options.get("default_office_id"),
        "office_locked": bool(options.get("office_locked")),
        "document_types": options.get("document_types") or [],
    }


class _Form:
    """The fields both dialogs share: what the documents are and where they start."""

    def __init__(self, page, options, widgets, document_type=None):
        self.page = page
        self.options = options
        self.widgets = widgets
        style = _field_style(widgets)
        offices = options["offices"]
        default_office = options["default_office_id"] or (offices[0]["id"] if len(offices) == 1 else None)
        # `data` names each field, since its name is drawn above it rather than as its label.
        first_type = options["document_types"][0] if options.get("document_types") else None
        self.document_type = DocumentTypeField(style, value=document_type or first_type)
        self.office = ft.Dropdown(
            data="Office", hint_text="Office", options=[ft.dropdown.Option(str(office["id"]), office["name"]) for office in offices],
            value=str(default_office) if default_office is not None else None,
            disabled=options["office_locked"], **style,
        )
        self.assigned_to = ft.TextField(data="Referred to", hint_text="e.g. SB Secretary, Vice Mayor…", helper_text="A person, position or committee", **style)
        self.action_required = ft.Dropdown(data="Action required", options=[ft.dropdown.Option(name) for name in ACTIONS_REQUIRED], value="None", **style)
        self.author = ft.TextField(data="Author", hint_text="Enter author name...", **style)
        self.description = ft.TextField(data="Description", hint_text="What the document is about (optional)", multiline=True, min_lines=2, max_lines=3, **style)
        # Switched off, the document can never be made public; left on, it is still not published.
        self.public_allowed = ft.Switch(label="Okay for public", value=True)

    def public_option(self):
        return ft.Column([
            self.public_allowed,
            self.widgets.hint("Turn off to keep it out of Public Documents for good. Leaving it on does not publish it."),
        ], spacing=2)

    def details_problem(self):
        """Everything but the description must be filled in."""
        blank = [name for name, value in (
            ("Referred to", self.assigned_to.value), ("Action required", self.action_required.value), ("Author", self.author.value),
        ) if not (value or "").strip()]
        return f"Fill in the required fields: {', '.join(blank)}." if blank else None

    def problem(self):
        return self.office_problem() or self.document_type.problem() or self.details_problem()

    def office_name(self):
        return next((office["name"] for office in self.options["offices"] if str(office["id"]) == str(self.office.value)), None)

    def office_problem(self):
        if not self.options["offices"]:
            if self.options["office_locked"]:
                return "Your account is not assigned to an office. Ask the Administrator to assign one before registering documents."
            return "There is no active office to register into. Add one in Offices first."
        if not self.office.value:
            return "Choose the office the document starts in."
        return None

    def shared_fields(self):
        return {
            "document_type": self.document_type.value,
            "office_id": int(self.office.value) if self.office.value else None,
            "assigned_to": (self.assigned_to.value or "").strip() or None,
            "action_required": self.action_required.value or None,
            "author": (self.author.value or "").strip() or None,
            "description": (self.description.value or "").strip() or None,
            "public_allowed": bool(self.public_allowed.value),
        }

    def lock(self, locked):
        for control in (self.assigned_to, self.action_required, self.author, self.description, self.public_allowed):
            control.disabled = locked
        self.document_type.lock(locked)
        self.office.disabled = locked or self.options["office_locked"]


# A form dialog's padding on each side on a phone (see _style_dialog).
PHONE_DIALOG_PADDING = 16


def register_help(can_print_qr):
    """The Register document form's own help: what each part of it is for."""
    done = "You get its tracking number, and can View details" + (", download its QR label" if can_print_qr else "") + " or Register another."
    return [
        ("The document", "Type its full title, its year and its type. Ordinances and resolutions follow legislative stages; a letter request does not."),
        ("Where it starts", "The office that holds it first. Employees always register into their own office."),
        ("File", "Attach its PDF, DOC or DOCX, or photos (JPG, PNG) of its pages, saved as one PDF. Choosing a file fills in "
                 "the title from its name: check it. You can register without a file and attach one later."),
        ("More details", "Referred to, Action required and Author are required; Description is optional. Okay for public "
                         "stays on unless you switch it off, and leaving it on does not publish it."),
        ("Same number", "If a document with the same number is already registered, you are told: Go back, or Register anyway "
                        "when it really is a separate document."),
        ("Once registered", done),
    ]


def multiple_register_help(can_print_qr):
    """The Register several documents form's own help."""
    return [
        ("Document details", "The type, office, Referred to, Action required, Author and Okay for public are shared by every "
                             "file. One batch holds one document type."),
        ("Files", "Choose PDF, DOC or DOCX files, or JPG or PNG photos, each saved as a PDF. Each file becomes its own "
                  "document; its title comes from the file name, so check each one."),
        ("Year", "Each file has its own year; Set year for all gives them all the same one."),
        ("Register", "Registers every file still waiting. A file named for another type is left out until it is renamed. "
                     "If some fail, fix them and Register the others."),
        *([("QR labels", "Once registered, download the new documents' QR labels to print and stick on them.")] if can_print_qr else []),
    ]


TOUR_GLOW, TOUR_NAVY = ft.Colors.AMBER_400, "#0b3a78"  # the help tour's colours (frontend/admin/system_help.py)


def _help_panel(widgets, entries, on_tour):
    """A form's own help, hidden until its ? is pressed. `on_tour()` starts its Show me how."""
    rows = [ft.Text(spans=[ft.TextSpan(f"{title}: ", ft.TextStyle(weight=ft.FontWeight.BOLD)), ft.TextSpan(text)],
                    size=13, color=widgets.body_color()) for title, text in entries]
    start = ft.OutlinedButton("Show me how this form works", icon=ft.Icons.PLAY_CIRCLE_OUTLINE, on_click=lambda _: on_tour())
    return ft.Container(ft.Column([ft.Text("How this form works", size=14, weight=ft.FontWeight.BOLD, color=widgets.heading_color()),
                                   *rows, ft.Row([start])], spacing=6),
                        padding=12, border_radius=10, bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.BLUE_700), visible=False,
                        data="form-help")


def _dialog_width(page, wide):
    return dialog_width(page, 760 if wide else 680, padding=PHONE_DIALOG_PADDING)


def _style_dialog(dialog, widgets, title, content, actions, width, *, subtitle=None, icon=None, on_close=None, help=None,
                  icon_color=ft.Colors.BLUE_700):
    """`icon`, `subtitle` and `on_close` draw the form header: icon tile (in `icon_color`), title, subtitle and a close button.
    `help`, [(title, text)], adds a ? beside it that shows or hides that help at the top of the form."""
    help_button = None
    if help and icon:
        # The form's tour: one step per help entry; an entry named like a section lights that section up.
        # A dialog is drawn above the screen's own tour, so this one lives in the form: its card takes the
        # place of the form's buttons until it ends.
        tour = {"index": None, "undo": [], "actions": None, "boxes": 0}

        def undo_step():
            for undo in reversed(tour["undo"]):
                undo()
            tour["undo"].clear()

        def tour_card(index):
            title_text, text = help[index]
            last = index == len(help) - 1
            light = ft.ButtonStyle(color=ft.Colors.WHITE)
            return ft.Container(ft.Column([
                ft.Text(f"Step {index + 1} of {len(help)}", size=11, color=ft.Colors.AMBER_200),
                ft.Text(title_text, size=15, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                ft.Text(text, size=13, color=ft.Colors.WHITE),
                ft.Row([ft.TextButton("Skip tour", on_click=lambda _: end_tour(), style=ft.ButtonStyle(color=ft.Colors.BLUE_GREY_200)),
                        ft.Container(expand=True),
                        *([ft.OutlinedButton("Back", on_click=lambda _: show_step(index - 1), style=light)] if index else []),
                        ft.FilledButton("Done" if last else "Next", on_click=lambda _: end_tour() if last else show_step(index + 1))]),
            ], spacing=6, tight=True), width=width, bgcolor=TOUR_NAVY, border_radius=14, padding=14,
                border=ft.border.all(2, ft.Colors.AMBER_300), data="form-tour")

        def show_step(index):
            undo_step()
            tour["index"] = index
            controls = content.controls
            section = next((c for c in controls if getattr(c, "data", None) == f"section:{help[index][0]}"), None)
            if section is not None:
                # A new box with a new key each step: Flet 0.21 scrolls only to a key its browser side just built.
                tour["boxes"] += 1
                at = controls.index(section)
                box = ft.Container(section, key=f"form-tour-{tour['boxes']}", border=ft.border.all(3, TOUR_GLOW), border_radius=14,
                                   shadow=ft.BoxShadow(spread_radius=2, blur_radius=18, color=ft.Colors.with_opacity(0.5, TOUR_GLOW)))
                controls[at] = box
                tour["undo"].append(lambda at=at, section=section: controls.__setitem__(at, section))
                for other in controls:
                    if other is not box and other.visible is not False:
                        tour["undo"].append(lambda other=other, was=other.opacity: setattr(other, "opacity", was))
                        other.opacity = 0.3
            dialog.actions = [tour_card(index)]
            if dialog.page:
                dialog.page.update()
                if section is not None and content.scroll:
                    content.scroll_to(key=box.key, duration=500)

        def start_tour():
            panel.visible = False
            tour["actions"] = dialog.actions
            show_step(0)

        def end_tour():
            undo_step()
            tour["index"] = None
            dialog.actions = tour["actions"]
            if dialog.page:
                dialog.page.update()

        panel = _help_panel(widgets, help, start_tour)
        if isinstance(content, ft.Column):
            # Inside the form's own scroll, under its message box: a problem stays the first thing in the form.
            content.controls.insert(min(1, len(content.controls)), panel)
        else:
            content = ft.Column([panel, content], tight=True)

        def toggle_help(_):
            panel.visible = not panel.visible
            help_button.tooltip = "Hide help" if panel.visible else "How this form works"
            if panel.visible and isinstance(content, ft.Column) and content.scroll and content.page:
                content.scroll_to(offset=0, duration=300)
            if dialog.page:
                dialog.page.update()

        help_button = ft.IconButton(ft.Icons.HELP_OUTLINE, icon_color=widgets.muted_color(), tooltip="How this form works", on_click=toggle_help)
    dialog.modal = True
    dialog.bgcolor = widgets.card_color()
    dialog.shape = ft.RoundedRectangleBorder(radius=18)
    # A phone gets a smaller header without the subtitle, leaving the screen to the form.
    phone = widgets.phone
    heading = ft.Text(title, size=18 if phone else 20, weight=ft.FontWeight.BOLD, color=widgets.heading_color())
    if icon:
        tile = 40 if phone else 56
        heading = ft.Row(
            [
                ft.Container(
                    content=ft.Icon(icon, color=ft.Colors.WHITE, size=22 if phone else 28),
                    width=tile, height=tile, border_radius=12 if phone else 14,
                    alignment=ft.Alignment(0, 0),
                    bgcolor=icon_color,
                    border=ft.border.all(4, ft.Colors.with_opacity(0.15, icon_color)),
                ),
                ft.Column(
                    [
                        ft.Text(title, size=18 if phone else 22, weight=ft.FontWeight.BOLD, color=widgets.link_color()),
                        *([ft.Text(subtitle, size=13, color=widgets.muted_color())] if subtitle and not phone else []),
                    ],
                    spacing=2,
                    expand=True,
                ),
                *([help_button] if help_button else []),
                *([ft.IconButton(ft.Icons.CLOSE, icon_color=widgets.muted_color(), tooltip="Close", on_click=lambda _: on_close())] if on_close else []),
            ],
            spacing=10 if phone else 14,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    dialog.title = heading
    side = PHONE_DIALOG_PADDING if phone else 24
    dialog.title_padding = ft.Padding(side, 16 if phone else 20, side - 8, 8)
    dialog.content_padding = ft.Padding(side, 8, side, 8)
    dialog.actions_padding = ft.Padding(side, 8, side, 16 if phone else 20)
    dialog.content = ft.Container(content=content, width=width)
    dialog.actions = actions
    dialog.actions_alignment = ft.MainAxisAlignment.END


def _download_labels(page, api, ids):
    url = api("POST", "/documents/qr/labels/download-token", json={"ids": ids}).get("download_url")
    if not url:
        raise Exception("The download link was not returned.")
    page.launch_url(url)


def _year_dropdown(this_year, width=130, value=None, widgets=None):
    """With `widgets`, styled for the form, where the name is drawn above it."""
    options = [ft.dropdown.Option(str(year)) for year in range(this_year, OLDEST_YEAR - 1, -1)]
    if widgets:
        return ft.Dropdown(data="Year", options=options, value=str(value or this_year), width=width, **_field_style(widgets))
    return ft.Dropdown(label="Year", options=options, value=str(value or this_year), width=width)


def open_register_dialog(page, dialog, api, files, *, on_registered=None, open_details=None, can_print_qr=False, today=None, document_type=None):
    """Register one document, with or without its file.

    `api(method, path, **kwargs)` calls the main backend and returns parsed JSON or raises with the
    backend's detail. `files` is a PickerFiles. `open_details(document)` opens the new document.
    `document_type` is the type the form starts with, which can still be changed.
    """
    widgets = TrackingWidgets(page)
    this_year = (today or date.today()).year
    try:
        options = load_options(api)
    except Exception as exc:
        _show_problem(page, dialog, widgets, "Register document", f"The registration form could not be loaded: {error_detail(exc)[0]}")
        return
    form = _Form(page, options, widgets, document_type)
    # "pages": more photos of the same document after "file"; "tmp_names": all of them once uploaded.
    state = {"file": None, "pages": [], "tmp_names": None, "busy": False, "allow_duplicate": False, "duplicate": None}

    style = _field_style(widgets)
    title = ft.TextField(data="Title", hint_text="Enter document title...", autofocus=True, **style)
    year = _year_dropdown(this_year, width=None, widgets=widgets)
    file_name = ft.Text("", size=14, weight=ft.FontWeight.BOLD, color=widgets.heading_color(), max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
    file_hint = widgets.hint("")
    remove_file = ft.IconButton(ft.Icons.CLOSE, tooltip="Remove file", on_click=lambda _: set_file(None))
    choose_file = _pill_button(widgets, "Choose file", ft.Icons.ATTACH_FILE, lambda _: files.pick(True, picked))
    message = _Notice()
    progress = ft.ProgressBar(value=None, visible=False)
    duplicate_box = ft.Column(spacing=6, visible=False)
    register_button = _primary_button("Register", ft.Icons.SAVE, lambda _: submit())
    cancel_button = ft.TextButton("Cancel", on_click=lambda _: close())

    def close():
        dialog.open = False
        files.on_progress = None
        page.update()

    def set_file(picked_file, pages=()):
        state["file"] = picked_file
        state["pages"] = list(pages)
        state["tmp_names"] = None
        render_file()
        page.update()

    def picked(picked_files):
        if not picked_files:
            return
        names = [item["name"] for item in picked_files]
        if len(picked_files) > 1 and not all(is_image(name) for name in names):
            message.value = ("Choose one file, or several photos or scans (JPG, PNG) of one document's pages. "
                             "To register several documents at once, use Register multiple.")
            page.update()
            return
        if len(set(names)) != len(names):
            message.value = "Two of the photos have the same name. Rename one, then choose them again."
            page.update()
            return
        message.value = ""
        set_file(picked_files[0], picked_files[1:])
        if is_shortened_name(picked_files[0]["name"]):
            file_hint.value = SHORTENED_NAME_NOTE
            page.update()
        if not (title.value or "").strip():
            title.value = title_from_filename(picked_files[0]["name"])
            page.update()

    def render_file():
        chosen = state["file"]
        count = 1 + len(state["pages"])
        file_name.value = (f"{count} pages, joined into one PDF" if count > 1 else chosen["name"]) if chosen else "No file chosen"
        file_hint.value = (
            "In this order: " + ", ".join(item["name"] for item in [chosen, *state["pages"]]) if chosen and count > 1
            else "Saved as a PDF." if chosen and is_image(chosen["name"])
            else "" if chosen
            else "Without a file, only the record is registered. Photos or scans (JPG, PNG) are saved as one PDF."
        )
        remove_file.visible = bool(chosen) and not state["busy"]
        choose_file.visible = not state["busy"]

    def set_busy(busy, label=None):
        state["busy"] = busy
        progress.visible = busy
        register_button.disabled = busy
        set_label(register_button, label or "Register")
        for control in (title, year):
            control.disabled = busy
        form.lock(busy)
        render_file()
        page.update()

    def fail(text):
        message.value = text
        set_busy(False)

    def show_duplicate(documents):
        state["duplicate"] = documents
        duplicate_box.controls = [
            ft.Container(
                content=ft.Column([
                    ft.Row([
                        ft.Icon(ft.Icons.WARNING_AMBER_ROUNDED, color=ft.Colors.AMBER_800, size=18),
                        ft.Text("A document with the same number is already registered", size=13, weight=ft.FontWeight.BOLD, color=widgets.heading_color()),
                    ], spacing=6),
                    ft.Text(", ".join(documents), size=12, color=widgets.body_color()),
                    ft.Text("Its number was read from the title or file name. If this really is a separate document, register it anyway.", size=12, color=widgets.body_color()),
                    ft.Row([
                        ft.TextButton("Go back", on_click=lambda _: dismiss_duplicate()),
                        ft.OutlinedButton("Register anyway", on_click=lambda _: register_anyway()),
                    ], spacing=8, wrap=True),
                ], spacing=4),
                padding=12,
                border_radius=8,
                bgcolor=ft.Colors.with_opacity(0.10, ft.Colors.AMBER_700),
            )
        ]
        duplicate_box.visible = True
        message.value = ""
        set_busy(False)

    def dismiss_duplicate():
        duplicate_box.visible = False
        state["duplicate"] = None
        page.update()

    def register_anyway():
        state["allow_duplicate"] = True
        duplicate_box.visible = False
        submit()

    def fields():
        values = {"title": (title.value or "").strip(), "series_year": int(year.value), **form.shared_fields()}
        # A new ordinance or resolution starts at Filed; it gets its number when approved or adopted.
        if measure_kind(form.document_type.value):
            values["stage"] = FILED
        return values

    def submit():
        if state["busy"]:
            return
        message.value = ""
        chosen = state["file"]
        if chosen and needs_whole_name(chosen["name"], title.value):
            message.value = f"Windows shortened the name of {chosen['name']}. Paste or type its whole file name as the title."
            page.update()
            return
        if not (title.value or "").strip():
            message.value = "Enter the document's title."
            page.update()
            return
        problem = form.problem()
        if problem:
            message.value = problem
            page.update()
            return
        values = fields()
        if state["file"]:
            upload_then_register(values)
        else:
            register_without_file(values)

    def register_without_file(values):
        set_busy(True, "Registering…")
        data = {key: (str(value).lower() if isinstance(value, bool) else str(value)) for key, value in values.items() if value is not None}
        if state["allow_duplicate"]:
            data["allow_duplicate_number"] = "true"
        try:
            document = api("POST", "/documents/register", data=data)
        except Exception as exc:
            text, detail = error_detail(exc)
            if detail and detail.get("duplicate_number"):
                show_duplicate(detail.get("documents") or [])
            else:
                fail(text)
            return
        registered(document)

    def upload_then_register(values):
        if state["tmp_names"]:
            confirm(values)
            return
        set_busy(True, "Uploading…")
        chosen = [state["file"], *state["pages"]]
        try:
            created = api("POST", "/documents/uploads/create_tmp_uploads",
                          json={"files": [{"filename": item["name"], "size": item["size"]} for item in chosen]})
        except Exception as exc:
            fail(f"The file could not be prepared for upload: {error_detail(exc)[0]}")
            return
        items = created.get("files") or []
        refused = next((item for item in items if not item.get("ok")), None)
        if refused or len(items) != len(chosen):
            reason = (refused or {}).get("reason") or "The file was refused."
            fail(UNSUPPORTED if reason == "Unsupported extension" else reason)
            return
        done = {}  # name -> progress, 1.0 once uploaded

        def on_progress(name, value, error):
            if name not in done or not state["busy"]:
                return
            if error:
                fail(f"The upload failed: {error}")
                return
            done[name] = 1.0 if upload_finished(value) else value
            if all(value == 1.0 for value in done.values()):
                state["tmp_names"] = [item["tmp_name"] for item in items]
                confirm(values)
            else:
                overall = sum(done.values()) / len(done)
                progress.value = overall
                set_label(register_button, f"Uploading {int(overall * 100)}%")
                page.update()

        done.update({item["name"]: 0.0 for item in chosen})
        progress.value = 0
        files.upload([(item["name"], staged["upload_url"]) for item, staged in zip(chosen, items)], on_progress)

    def confirm(values):
        set_busy(True, "Registering…")
        progress.value = None
        tmp_names = state["tmp_names"]
        spec = {"tmp_name": tmp_names[0], "series_year": values["series_year"], "title": values["title"]}
        shared = {key: value for key, value in values.items() if key not in spec and key != "title"}
        # Several photos are one document's pages: the backend joins them into one PDF.
        pages = {"combine_images": True} if len(tmp_names) > 1 else {}
        try:
            result = api("POST", "/documents/bulk-register/confirm_tmp", json={
                "tmp_names": tmp_names, "documents": [spec], **shared, **pages, "allow_duplicate_number": state["allow_duplicate"],
            })
        except Exception as exc:
            fail(error_detail(exc)[0])
            return
        if result.get("documents"):
            registered(result["documents"][0])
            return
        error = next(iter(result.get("errors") or []), {})
        if error.get("duplicate_number"):
            show_duplicate(error.get("documents") or [])
        elif error.get("reason") == "Temporary file not found":
            state["tmp_names"] = None
            fail("The uploaded file expired. Press Register to upload it again.")
        else:
            fail(error.get("reason") or "The document was not registered.")

    def registered(document):
        set_busy(False)
        if on_registered:
            on_registered()
        tracking = document.get("tracking_number") or "-"
        actions = []
        if open_details and document.get("id"):
            actions.append(ft.OutlinedButton("View details", icon=ft.Icons.OPEN_IN_NEW, on_click=lambda _: (close(), open_details({"id": document["id"]}))))
        if can_print_qr and document.get("id"):
            actions.append(ft.OutlinedButton("QR label", icon=ft.Icons.QR_CODE_2, on_click=lambda _: labels([document["id"]])))
        done_message = ft.Text("", size=12, color=ft.Colors.RED_700)

        def labels(ids):
            try:
                _download_labels(page, api, ids)
            except Exception as exc:
                done_message.value = f"The QR label could not be downloaded: {error_detail(exc)[0]}"
                page.update()

        where = form.office_name()
        no_file = "" if state["file"] else " No file was attached."
        _style_dialog(dialog, widgets, "Document registered", ft.Column([
            ft.Row([
                ft.Icon(ft.Icons.CHECK_CIRCLE, color=ft.Colors.GREEN_700, size=28),
                ft.Text(tracking, size=22, weight=ft.FontWeight.BOLD, color=widgets.heading_color(), selectable=True),
            ], spacing=10),
            ft.Text(document.get("title") or values_title(), size=14, color=widgets.body_color()),
            widgets.hint((f"Held by {where}." if where else "") + no_file),
            ft.Row(actions, spacing=8, wrap=True),
            done_message,
        ], spacing=10, tight=True), [
            ft.TextButton("Register another", on_click=lambda _: open_register_dialog(
                page, dialog, api, files, on_registered=on_registered, open_details=open_details, can_print_qr=can_print_qr, today=today)),
            ft.Button("Done", on_click=lambda _: close()),
        ], _dialog_width(page, False))
        page.update()

    def values_title():
        return (title.value or "").strip()

    render_file()
    narrow = (page.width or 1024) <= 600
    third = {"xs": 12, "sm": 4}
    half = {"xs": 12, "sm": 6}
    content = ft.Column([
        message.box,
        _section(widgets, ft.Icons.DESCRIPTION, "The document", [
            _labelled(widgets, title, "Title", ft.Icons.TITLE, required=True),
            ft.ResponsiveRow([
                _labelled(widgets, year, "Year", ft.Icons.CALENDAR_TODAY_OUTLINED, required=True, col=half),
                _labelled(widgets, form.document_type.control(), "Document type", ft.Icons.DESCRIPTION_OUTLINED, required=True, col=half),
            ], spacing=14, run_spacing=12),
        ]),
        _section(widgets, ft.Icons.ACCOUNT_BALANCE, "Where it starts", [
            _labelled(widgets, form.office, "Office", ft.Icons.APARTMENT, required=True),
            widgets.hint("Employees register into their own office." if options["office_locked"] else "The office that holds the document first."),
        ]),
        _section(widgets, ft.Icons.ATTACH_FILE, "File", [_upload_box(widgets, file_name, file_hint, remove_file, choose_file)]),
        _section(widgets, ft.Icons.ADD_CIRCLE, "More details", [
            ft.ResponsiveRow([
                _labelled(widgets, form.assigned_to, "Referred to", ft.Icons.PERSON, required=True, col=third),
                _labelled(widgets, form.action_required, "Action required", ft.Icons.TASK_ALT, required=True, col=third),
                _labelled(widgets, form.author, "Author", ft.Icons.PERSON_OUTLINE, required=True, col=third),
            ], spacing=14, run_spacing=12),
            _labelled(widgets, form.description, "Description", ft.Icons.NOTES),
            form.public_option(),
        ]),
        duplicate_box,
        progress,
    ], spacing=14, scroll=ft.ScrollMode.AUTO, height=min(560, (page.height or 760) - 200) if narrow else 560)
    message.form = content
    problem = form.office_problem() if not options["offices"] else None
    if problem:
        message.value = problem
        register_button.disabled = True
    _style_dialog(
        dialog, widgets, "Register Document", content, [cancel_button, register_button], _dialog_width(page, False),
        subtitle="Fill in the required details to register a new document.", icon=ft.Icons.NOTE_ADD, on_close=close,
        help=register_help(can_print_qr),
    )
    dialog.open = True
    page.update()


def _show_problem(page, dialog, widgets, title, text):
    def close(_):
        dialog.open = False
        page.update()

    _style_dialog(dialog, widgets, title, ft.Text(text, color=widgets.body_color()), [ft.TextButton("Close", on_click=close)], _dialog_width(page, False))
    dialog.open = True
    page.update()


ROW_STATES = {
    # state: (label, colour)
    "uploading": ("Uploading", ft.Colors.BLUE_700),
    "ready": ("Ready", ft.Colors.BLUE_GREY_600),
    "registering": ("Registering…", ft.Colors.BLUE_700),
    "registered": ("Registered", ft.Colors.GREEN_700),
    "duplicate": ("Number already used", ft.Colors.AMBER_800),
    "failed": ("Not registered", ft.Colors.RED_700),
    "refused": ("Refused", ft.Colors.RED_700),
}


def open_multiple_register_dialog(page, dialog, api, files, *, on_registered=None, open_details=None, can_print_qr=False, today=None, document_type=None):
    """Register several files at once: each file gets its own title and year, the rest is shared.

    A batch holds one document type. With `document_type` (opened from that type's page) the type
    cannot be changed; otherwise it is chosen, and fixed once the first file registers. A file named
    for another type is left out, and one whose name names no type needs a title that does.
    """
    widgets = TrackingWidgets(page)
    this_year = (today or date.today()).year
    try:
        options = load_options(api)
    except Exception as exc:
        _show_problem(page, dialog, widgets, "Register several documents", f"The registration form could not be loaded: {error_detail(exc)[0]}")
        return
    form = _Form(page, options, widgets, document_type)
    if document_type:
        form.document_type.fix()
    rows = []  # each: {name, size, tmp_name, state, progress, reason, documents, allow, document, title, year}
    status = {"busy": False}

    rows_column = ft.Column(spacing=0)
    summary = ft.Text("", size=12, color=widgets.body_color())
    message = _Notice()
    year_for_all = _year_dropdown(this_year, width=220, widgets=widgets)
    year_for_all.prefix_icon = ft.Icons.CALENDAR_MONTH_OUTLINED
    register_button = _primary_button("Register", ft.Icons.SAVE, lambda _: submit())
    labels_button = ft.OutlinedButton("QR labels", icon=ft.Icons.QR_CODE_2, visible=False, on_click=lambda _: labels())
    close_button = ft.OutlinedButton("Cancel", on_click=lambda _: close())

    def close():
        dialog.open = False
        files.on_progress = None
        page.update()

    def pending():
        return [row for row in rows if row["state"] in ("ready", "duplicate", "failed")]

    def registered_rows():
        return [row for row in rows if row["state"] == "registered"]

    def render():
        rows_column.controls = [row["_view"] for row in rows] or [widgets.empty("No files yet. Choose the files to register.")]
        for row in rows:
            update_row(row)
        uploading = sum(1 for row in rows if row["state"] == "uploading")
        waiting = pending()
        done = registered_rows()
        parts = [f"{len(rows)} file{'s' if len(rows) != 1 else ''}"]
        if uploading:
            parts.append(f"{uploading} uploading")
        if done:
            parts.append(f"{len(done)} registered")
        summary.value = " · ".join(parts) if rows else ""
        register_button.disabled = status["busy"] or uploading > 0 or not waiting or bool(status.get("problem"))
        if uploading:
            set_label(register_button, "Waiting for uploads…")
        elif done and waiting:
            set_label(register_button, f"Register the other {len(waiting)}")
        else:
            set_label(register_button, f"Register {len(waiting)} document{'s' if len(waiting) != 1 else ''}" if waiting else "Register")
        register_button.visible = bool(waiting) or not done
        labels_button.visible = can_print_qr and bool(done)
        set_label(close_button, "Close" if done else "Cancel")
        form.lock(status["busy"] or bool(done))
        page.update()

    def build_row(row):
        """A file's controls, built once so typing is not interrupted while other files upload."""
        def keep(attribute):
            def changed(e):
                row[attribute] = e.control.value
            return changed

        # Several lines, so a long title shows whole instead of scrolling out of the box.
        row["_title"] = ft.TextField(label="Title", value=row["title"], on_change=keep("title"), expand=True,
                                     multiline=True, min_lines=1, max_lines=4)
        row["_year"] = _year_dropdown(this_year, width=120, value=row["year"])
        on_dropdown_change(row["_year"], keep("year"))
        row["_status"] = ft.Row([], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        row["_details"] = ft.Column([], spacing=6)
        row["_shown"] = None
        row["_view"] = ft.Container(
            content=ft.Column([
                ft.Row([
                    ft.Icon(ft.Icons.DESCRIPTION_OUTLINED, size=18, color=widgets.muted_color()),
                    ft.Text(row["name"], size=12, weight=ft.FontWeight.W_600, color=widgets.body_color(), expand=True),
                    row["_status"],
                ], spacing=6, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Row([row["_title"]], spacing=8),
                ft.Row([row["_year"]], spacing=8, wrap=True, run_spacing=8),
                row["_details"],
            ], spacing=8),
            padding=ft.Padding(0, 10, 0, 12),
            border=ft.Border(bottom=ft.BorderSide(1, widgets.line_color())),
        )

    def update_row(row):
        locked = row["state"] in ("registered", "registering", "refused") or status["busy"]
        for control in (row["_title"], row["_year"]):
            control.disabled = locked
        row["_year"].value = row["year"]
        shown = (row["state"], round(row["progress"] or 0, 2), locked)
        if shown == row["_shown"]:
            return
        row["_shown"] = shown
        label, color = ROW_STATES[row["state"]]
        if row["state"] == "uploading" and row["progress"]:
            label = f"Uploading {int(row['progress'] * 100)}%"
        if row["state"] == "registered":
            label = f"Registered {row['document']['tracking_number']}"
        row["_status"].controls = [widgets.chip(label, color)]
        if row["state"] == "registered" and open_details:
            row["_status"].controls.append(ft.TextButton("View details", on_click=lambda _, r=row: (close(), open_details({"id": r["document"]["id"]}))))
        if row["state"] not in ("registered", "registering") and not status["busy"]:
            row["_status"].controls.append(ft.IconButton(ft.Icons.CLOSE, tooltip="Remove file", on_click=lambda _, r=row: remove(r)))
        details = []
        if row["state"] == "duplicate":
            allow = ft.Checkbox(label="Register anyway: it is a separate document", value=row["allow"], disabled=locked)

            def toggle(e, r=row):
                r["allow"] = bool(e.control.value)
            allow.on_change = toggle
            details += [widgets.hint(f"Same type, number and year as {', '.join(row['documents'])}."), allow]
        elif row["reason"] and row["state"] in ("failed", "refused"):
            details.append(ft.Text(row["reason"], size=12, color=ft.Colors.RED_700))
        if row["state"] == "uploading":
            details.append(ft.ProgressBar(value=row["progress"] or None))
        if is_shortened_name(row["name"]) and row["state"] not in ("registered", "refused"):
            details.append(widgets.hint(SHORTENED_NAME_NOTE))
        row["_details"].controls = details

    def remove(row):
        rows.remove(row)
        render()

    def apply_year(_):
        for row in rows:
            if row["state"] not in ("registered", "refused"):
                row["year"] = year_for_all.value
        render()

    def picked(picked_files):
        message.value = ""
        known = {row["name"] for row in rows}
        fresh = [f for f in picked_files if f["name"] not in known]
        if len(fresh) < len(picked_files):
            message.value = "Files with the same name as one already listed were skipped."
        if not fresh:
            render()
            return
        try:
            created = api("POST", "/documents/uploads/create_tmp_uploads", json={"files": [{"filename": f["name"], "size": f["size"]} for f in fresh]})
        except Exception as exc:
            message.value = f"The files could not be prepared for upload: {error_detail(exc)[0]}"
            render()
            return
        uploads = []
        for f, item in zip(fresh, created.get("files") or []):
            row = {
                "name": f["name"], "size": f["size"], "tmp_name": item.get("tmp_name"), "progress": 0.0, "reason": None,
                "documents": [], "allow": False, "document": None,
                "title": title_from_filename(f["name"]), "year": year_for_all.value or str(this_year),
                "state": "uploading" if item.get("ok") else "refused",
            }
            if not item.get("ok"):
                row["reason"] = UNSUPPORTED if item.get("reason") == "Unsupported extension" else item.get("reason")
            else:
                uploads.append((f["name"], item["upload_url"]))
            build_row(row)
            rows.append(row)
        render()
        if uploads:
            files.upload(uploads, on_progress)

    def on_progress(name, value, error):
        row = next((r for r in rows if r["name"] == name and r["state"] == "uploading"), None)
        if row is None:
            return
        if error:
            row["state"], row["reason"] = "refused", f"The upload failed: {error}"
        elif upload_finished(value):
            row["state"], row["progress"] = "ready", 1.0
        else:
            row["progress"] = value
        render()

    def submit():
        if status["busy"]:
            return
        message.value = ""
        problem = form.problem()
        if problem:
            message.value = problem
            page.update()
            return
        waiting = pending()
        shortened = [row["name"] for row in waiting if needs_whole_name(row["name"], row["title"])]
        if shortened:
            message.value = "Windows shortened these file names. Paste or type each one's whole file name as its title: " + ", ".join(shortened)
            page.update()
            return
        untitled = [row["name"] for row in waiting if not (row["title"] or "").strip()]
        if untitled:
            message.value = "Give every file a title: " + ", ".join(untitled)
            page.update()
            return
        type_name = form.document_type.value
        problems = {id(row): file_name_type_problem(type_name, row["name"], row["title"]) for row in waiting}
        # A file named for another type is left out; renaming it is the only fix.
        misnamed = [row for row in waiting if problems[id(row)] and types_named_in(os.path.splitext(row["name"])[0])]
        for row in misnamed:
            row["state"], row["reason"] = "failed", problems[id(row)]
        untyped = [row["name"] for row in waiting if problems[id(row)] and row not in misnamed]
        if untyped:
            message.value = f"Type a title that says {type_name} for: " + ", ".join(untyped)
            render()
            return
        waiting = [row for row in waiting if row not in misnamed]
        if not waiting:
            message.value = f"Every file's name says another type than {TYPE_PLURALS[type_name]}. Remove them, or choose their type."
            render()
            return
        skipped = [row for row in waiting if row["state"] == "duplicate" and not row["allow"]]
        normal = [row for row in waiting if row["state"] != "duplicate"]
        overriding = [row for row in waiting if row["state"] == "duplicate" and row["allow"]]
        if not normal and not overriding:
            message.value = "Tick “Register anyway” on the files whose number is already used, or remove them."
            page.update()
            return
        status["busy"] = True
        for row in normal + overriding:
            row["state"] = "registering"
        render()
        for batch, allow in ((normal, False), (overriding, True)):
            if batch:
                confirm(batch, allow)
        status["busy"] = False
        if skipped:
            message.value = f"{len(skipped)} file{'s' if len(skipped) != 1 else ''} with a number already used {'were' if len(skipped) != 1 else 'was'} left out."
        if registered_rows() and on_registered:
            on_registered()
        render()

    def confirm(batch, allow):
        shared = form.shared_fields()
        try:
            result = api("POST", "/documents/bulk-register/confirm_tmp", json={
                "tmp_names": [row["tmp_name"] for row in batch],
                "documents": [{
                    "tmp_name": row["tmp_name"], "series_year": int(row["year"]),
                    "title": " ".join(row["title"].splitlines()).strip(),  # Enter in the box adds no line break to the title
                } for row in batch],
                **shared,
                "allow_duplicate_number": allow,
                "multiple": True,
            })
        except Exception as exc:
            text = error_detail(exc)[0]
            for row in batch:
                row["state"], row["reason"] = "failed", text
            return
        by_tmp = {row["tmp_name"]: row for row in batch}
        for item in result.get("documents") or []:
            row = by_tmp.get(item.get("tmp_name"))
            if row:
                row["state"], row["document"], row["reason"] = "registered", item, None
        for error in result.get("errors") or []:
            row = by_tmp.get(error.get("tmp_name"))
            if not row:
                continue
            if error.get("duplicate_number"):
                row["state"], row["documents"], row["allow"] = "duplicate", error.get("documents") or [], False
            elif error.get("reason") == "Temporary file not found":
                row["state"], row["reason"] = "refused", "The uploaded file expired. Remove it and choose it again."
            elif error.get("duplicate"):
                row["state"], row["reason"] = "refused", error.get("reason")
            else:
                row["state"], row["reason"] = "failed", error.get("reason") or "Not registered."
        for row in batch:
            if row["state"] == "registering":
                row["state"], row["reason"] = "failed", "Not registered."

    def labels():
        try:
            _download_labels(page, api, [row["document"]["id"] for row in registered_rows()])
        except Exception as exc:
            message.value = f"The QR labels could not be downloaded: {error_detail(exc)[0]}"
            page.update()

    third = {"xs": 12, "sm": 4}
    half = {"xs": 12, "sm": 6}
    content = ft.Column([
        message.box,
        _section(widgets, ft.Icons.DESCRIPTION, "Document details", [
            ft.ResponsiveRow([
                _labelled(widgets, form.document_type.control(), "Document type", ft.Icons.DESCRIPTION_OUTLINED, required=True, col=half),
                _labelled(widgets, form.office, "Office", ft.Icons.APARTMENT, required=True, col=half),
            ], spacing=14, run_spacing=12),
            ft.ResponsiveRow([
                _labelled(widgets, form.assigned_to, "Referred to", ft.Icons.PERSON_OUTLINE, required=True, col=third),
                _labelled(widgets, form.action_required, "Action required", ft.Icons.TASK_ALT, required=True, col=third),
                _labelled(widgets, form.author, "Author", ft.Icons.EDIT_OUTLINED, required=True, col=third),
            ], spacing=14, run_spacing=12),
            widgets.hint("Employees register into their own office." if options["office_locked"] else "The office that holds the documents first."),
            form.public_option(),
        ]),
        _section(widgets, ft.Icons.ATTACH_FILE, "Files", [
            _upload_box(
                widgets,
                ft.Text("Choose files", size=14, weight=ft.FontWeight.BOLD, color=widgets.heading_color()),
                widgets.hint("PDF, DOC, DOCX, or a JPG or PNG photo (saved as a PDF). Each file becomes one document; give each its own title and year."),
                _pill_button(widgets, "Choose files", ft.Icons.ATTACH_FILE, lambda _: files.pick(True, picked)),
            ),
            summary,
            rows_column,
        ]),
        _section(widgets, ft.Icons.CALENDAR_MONTH, "Year", [
            ft.Row(
                [year_for_all, ft.TextButton("Set year for all", on_click=apply_year, style=ft.ButtonStyle(color=_accent(widgets)))],
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ]),
    ], spacing=14, scroll=ft.ScrollMode.AUTO, height=560)
    message.form = content
    status["problem"] = form.office_problem() if not options["offices"] else None
    message.value = status["problem"] or ""
    _style_dialog(
        dialog, widgets, "Register Several Documents", content, [close_button, labels_button, register_button], _dialog_width(page, True),
        subtitle="Fill in the details below to register your documents.", icon=ft.Icons.DESCRIPTION, on_close=close,
        help=multiple_register_help(can_print_qr),
    )
    dialog.open = True
    render()
