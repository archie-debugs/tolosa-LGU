import flet as ft

from frontend.admin import preferences
import threading
import time
import traceback

from frontend import navigation
from frontend.admin.screen import DESKTOP, PHONE, screen_size
from frontend.admin.tracking_ui import format_time

# Nav items in this section are pinned to the bottom of the sidebar.
FOOTER_SECTION = "Account"
# Nav items in this section are opened from the profile menu instead of the sidebar.
MENU_SECTION = "Menu"
SIDEBAR_WIDTH = 250
SLIM_SIDEBAR_WIDTH = 80  # Settings -> Preferences -> Sidebar Behavior: Collapsed, icons only
# The most characters of a nav label that fit beside its icon.
NAV_LABEL_FITS = 20
# Served from the shared assets folder; the sidebar shows plain colour when it is missing.
SIDEBAR_IMAGE = "sb_tolosa_homepage.jpg"
# The Sangguniang Bayan seal; an icon stands in when it is missing.
SEAL_IMAGE = "sb_tolosa_seal.png"
# How often the bell checks for new notifications while a screen stays open.
NOTIFICATION_POLL_SECONDS = 30
# How long the notification card takes to drop open or fold away.
PANEL_ANIMATION_MS = 220

# One background poll per browser page: {id(page): the latest shell's check}.
_notification_polls = {}


def _poll_notifications(page, check):
    """Run `check` every NOTIFICATION_POLL_SECONDS until the page disconnects.

    Every shell drawn on the page replaces the check, so a page never runs more than one poll."""
    key = id(page)
    started = key in _notification_polls
    _notification_polls[key] = preferences.bound(page, check)  # its times follow the user's formats
    if started:
        return

    def stop(_=None):
        _notification_polls.pop(key, None)

    if hasattr(page, "on_disconnect"):
        page.on_disconnect = stop

    def loop():
        while True:
            time.sleep(NOTIFICATION_POLL_SECONDS)
            current = _notification_polls.get(key)
            if current is None:
                return
            try:
                current()
            except Exception:
                traceback.print_exc()

    threading.Thread(target=loop, daemon=True).start()


def shell_colors(is_dark):
    """The sidebar and page colours for light or night mode."""
    if is_dark:
        return {
            "canvas": "#0f171d",
            "sidebar": ["#13263d", "#0b1622"],
            "selected": "#1f4b7d",
            "section": "#7fa6d6",
        }
    return {
        "canvas": "#F2F6FC",
        "sidebar": ["#1A56B5", "#0E3A86"],
        "selected": "#2F7BE6",
        "section": "#A9CBFF",
    }


def initials(name):
    # Words like "(OIC)" or "-" would give a bracket or dash for an initial.
    words = [word for word in (name or "").split() if word[0].isalpha()]
    if len(words) >= 2:
        return (words[0][0] + words[-1][0]).upper()
    return (words[0][:2] if words else "?").upper()


def render_shell(
    page,
    current_user,
    logout_user,
    nav_items,
    content_view,
    initial_selected_index: int = 0,
    account=None,
    notifications=None,
    panel_title="Admin Panel",
    system_help=None,
):
    """Draw the sidebar, the profile bar and `content_view`.

    `panel_title` is the line under "SB Tolosa" in the sidebar header.

    `account` describes the signed-in user for the profile menu:
    {"name", "role", "office", "avatar", "on_change_password", "notice", "on_night_mode"}; missing keys fall back to `current_user`.
    "on_night_mode(dark)" is told when the profile menu's Night mode is switched.
    "avatar" is the profile picture (base64 JPEG); "notice" a control shown above every page.
    `notifications` adds a bell: {"load": () -> {"unread", "items"}, "seen": () -> None, "open": item -> None}.
    `system_help` adds the help drawer (frontend/admin/system_help.py): {"send_feedback": payload -> (ok, body or message),
    "can": permission -> bool, "details_surface": dict the details dialog is read from, "save_tours_seen": text -> None,
    "audience": "staff" (the default) or "member" for the Member Workspace's help}.
    """
    account = account or {}
    shell_nav_items = list(nav_items)
    # A typed or reloaded /app/<screen> address does not open that screen: the workspace always starts
    # on its first screen, and screens are reached only through the menu (or Back within the session).
    selected_index = initial_selected_index
    # Phones and upright tablets get the sidebar as a drawer opened from the profile bar;
    # a phone's profile button shows only the initials.
    size = screen_size(page)
    compact = size != DESKTOP
    drawer_open = False
    # A desktop's sidebar can be icons only; it starts the way Preferences says, and its button toggles it.
    slim = {"on": preferences.get(page, "sidebar") == "Collapsed"}

    def narrow():
        return slim["on"] and not compact
    is_dark = page.theme_mode == ft.ThemeMode.DARK
    try:
        stored_night_mode = page.client_storage.get("sb_night_mode")
        if stored_night_mode is not None:
            is_dark = bool(stored_night_mode)
    except Exception:
        pass

    surface_color = ft.Colors.GREY_900 if is_dark else ft.Colors.WHITE
    text_color = ft.Colors.WHITE if is_dark else ft.Colors.BLUE_GREY_700
    heading_color = ft.Colors.WHITE if is_dark else ft.Colors.BLUE_900
    colors = shell_colors(is_dark)
    page.theme_mode = ft.ThemeMode.DARK if is_dark else ft.ThemeMode.LIGHT

    def apply_view_theme(control):
        if control is None:
            return
        if is_dark:
            if isinstance(control, ft.Text):
                if control.color in {
                    ft.Colors.BLUE_GREY_900,
                    ft.Colors.BLUE_GREY_800,
                    ft.Colors.BLUE_GREY_700,
                    ft.Colors.BLUE_GREY_600,
                    ft.Colors.BLUE_GREY_500,
                    ft.Colors.BLUE_900,
                }:
                    control.color = ft.Colors.BLUE_GREY_100
            elif isinstance(control, (ft.TextField, ft.Dropdown)):
                control.bgcolor = "#14212B"
                control.focused_bgcolor = "#1b2d3a"
                if isinstance(control, ft.Dropdown):
                    control.filled = True
                control.color = ft.Colors.BLUE_GREY_100
                control.text_style = ft.TextStyle(color=ft.Colors.BLUE_GREY_100)
                control.label_style = ft.TextStyle(color=ft.Colors.BLUE_GREY_300)
                control.hint_style = ft.TextStyle(color="#64748b")
                control.border_color = ft.Colors.WHITE
                control.focused_border_color = ft.Colors.WHITE
                if isinstance(control, ft.TextField):
                    control.cursor_color = "#3B82F6"
                    if isinstance(control.prefix_icon, ft.Icon):
                        control.prefix_icon.color = "#334653"
            elif hasattr(control, "bgcolor") and control.bgcolor in {
                ft.Colors.WHITE,
                ft.Colors.BLUE_GREY_50,
            }:
                control.bgcolor = ft.Colors.GREY_900 if control.bgcolor == ft.Colors.WHITE else "#26343a"
        for child in getattr(control, "controls", []) or []:
            apply_view_theme(child)
        content = getattr(control, "content", None)
        if content is not None:
            apply_view_theme(content)

    # Nav items are (icon, label, view, section, parent, text); only the first three are required.
    # An item with a parent is drawn indented under it, shown while that group is open, with
    # `text` (default: the label) as its name, so two groups can each have an "Ordinances".
    shell_nav_items = [(*item, None, None, None)[:6] for item in shell_nav_items]
    shell_nav_items = [(icon, label, view, section, parent, text or label)
                       for icon, label, view, section, parent, text in shell_nav_items]
    parents = {item[4] for item in shell_nav_items if item[4]}
    # The groups whose sub-items show; opening a page opens its own group.
    open_groups = set()

    def group_of(index):
        _, label, _, _, parent, _ = shell_nav_items[index]
        return parent or (label if label in parents else None)

    # =========================================================
    # SIDEBAR
    # =========================================================

    nav_container = ft.Column(
        spacing=2,
        expand=False,
    )
    footer_container = ft.Column(
        spacing=2,
        expand=False,
    )

    def natural_height_view(view):
        if hasattr(view, "expand"):
            view.expand = False
        return view

    # A message above every page, such as the reminder to verify your email.
    notice = [account["notice"]] if account.get("notice") is not None else []
    content_scroll = ft.Column(
        controls=[*notice, natural_height_view(content_view)] if content_view is not None else notice,
        expand=True,
        scroll=ft.ScrollMode.AUTO,
        on_scroll_interval=30,  # a pull past the top is followed closely; plain scrolling sends little
    )

    # =========================================================
    # CONTENT HOLDER
    # =========================================================

    content_holder = ft.Container(
        data="tour-screen",  # "Show me how" lights up the whole screen when a step has nothing more exact to point at
        padding=ft.Padding(left=16, top=4, right=16, bottom=16),
        bgcolor=colors["canvas"],
        border=None,
        border_radius=0,
        expand=True,
        content=content_scroll,
    )

    # =========================================================
    # SWITCH VIEW
    # =========================================================

    def show_address(index):
        """Give the open screen its address, so the phone's Back can return to it."""
        navigation.set_address(page, navigation.screen_route(shell_nav_items[index][1]))

    def switch_view(index: int, remember: bool = True):
        nonlocal selected_index

        selected_index = index
        if remember:
            show_address(index)
        open_groups.clear()
        if group_of(index):
            open_groups.add(group_of(index))
        build_nav()
        refresh_notifications()
        build_profile_bar()
        set_drawer(False)
        close_notifications_now()
        if help_layer:
            help_layer["screen_changed"]()

        try:
            next_view = shell_nav_items[index][2]()
            next_view = natural_height_view(next_view)
            apply_view_theme(next_view)

        except Exception as exc:
            tb = traceback.format_exc()

            print("Error building view:")
            print(tb)

            side = ft.BorderSide(1, ft.Colors.RED_100)

            next_view = ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "Error loading view",
                            size=18,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.RED_700,
                        ),
                        ft.Text(
                            str(exc),
                            size=12,
                            color=ft.Colors.RED_700,
                        ),
                        ft.Text(
                            "Traceback:",
                            size=12,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            tb,
                            size=10,
                        ),
                    ],
                    spacing=8,
                ),
                padding=16,
                bgcolor=surface_color,
                border=ft.Border(top=side, right=side, bottom=side, left=side),
                border_radius=8,
            )

        content_scroll.controls = [*notice, next_view]

        try:
            page.update()

        except Exception as exc2:
            tb2 = traceback.format_exc()

            print("Error assigning/updating view:")
            print(tb2)

            side2 = ft.BorderSide(1, ft.Colors.RED_100)

            content_scroll.controls = [ft.Container(
                content=ft.Column(
                    [
                        ft.Text(
                            "Error rendering view",
                            size=18,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.RED_700,
                        ),
                        ft.Text(
                            str(exc2),
                            size=12,
                            color=ft.Colors.RED_700,
                        ),
                        ft.Text(
                            "Traceback:",
                            size=12,
                            weight=ft.FontWeight.BOLD,
                        ),
                        ft.Text(
                            tb2,
                            size=10,
                        ),
                    ],
                    spacing=8,
                ),
                padding=16,
                bgcolor=surface_color,
                border=ft.Border(top=side2, right=side2, bottom=side2, left=side2),
                border_radius=8,
            )]

            try:
                page.update()
            except Exception:
                pass

    def toggle_night_mode(_):
        nonlocal is_dark, surface_color, text_color, heading_color, colors

        is_dark = not is_dark
        colors = shell_colors(is_dark)
        page.theme_mode = ft.ThemeMode.DARK if is_dark else ft.ThemeMode.LIGHT
        surface_color = ft.Colors.GREY_900 if is_dark else ft.Colors.WHITE
        text_color = ft.Colors.WHITE if is_dark else ft.Colors.BLUE_GREY_700
        heading_color = ft.Colors.WHITE if is_dark else ft.Colors.BLUE_900
        try:
            page.client_storage.set("sb_night_mode", is_dark)
        except Exception:
            pass
        if account.get("on_night_mode"):
            account["on_night_mode"](is_dark)
        page.bgcolor = colors["canvas"]
        content_holder.bgcolor = colors["canvas"]
        main_panel.bgcolor = colors["canvas"]
        style_sidebar()
        switch_view(selected_index)

    # =========================================================
    # BUILD NAVIGATION
    # =========================================================

    def nav_tile(icon, label, on_click, selected=False, sub_item=False, trailing=None):
        if narrow():
            return ft.Container(
                content=ft.Icon(icon, color=ft.Colors.WHITE, size=22), alignment=ft.Alignment(0, 0),
                padding=ft.Padding(0, 11, 0, 11), width=SLIM_SIDEBAR_WIDTH - 24, border_radius=12, tooltip=label,
                bgcolor=colors["selected"] if selected else None, on_click=on_click, ink=not selected,
            )
        row = [
            ft.Icon(icon, color=ft.Colors.WHITE, size=17 if sub_item else 21),
            ft.Container(width=10),
            ft.Text(
                label,
                size=12.5 if sub_item else 13,
                color=ft.Colors.WHITE,
                weight=ft.FontWeight.W_600 if selected else ft.FontWeight.W_400,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
                expand=True,
            ),
        ]
        if trailing is not None:
            row.append(trailing)
        return ft.Container(
            content=ft.Row(row, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding(left=40 if sub_item else 14, top=7 if sub_item else 10, right=12 if trailing is None else 4, bottom=7 if sub_item else 10),
            width=SIDEBAR_WIDTH - 24,
            bgcolor=colors["selected"] if selected else None,
            border_radius=12,
            # Long names are cut short, so hovering shows the whole name.
            tooltip=label if len(label) > NAV_LABEL_FITS else None,
            shadow=ft.BoxShadow(blur_radius=10, color=ft.Colors.with_opacity(0.25, ft.Colors.BLACK), offset=ft.Offset(0, 2)) if selected else None,
            on_click=on_click,
            ink=not selected,
        )

    def section_header(title):
        if narrow():
            return ft.Container(height=1, bgcolor=ft.Colors.with_opacity(0.35, colors["section"]), margin=ft.Padding(8, 12, 8, 8),
                                tooltip=title)
        return ft.Container(
            content=ft.Row(
                [
                    ft.Text(title.upper(), size=11, weight=ft.FontWeight.BOLD, color=colors["section"]),
                    ft.Container(height=1, expand=True, bgcolor=ft.Colors.with_opacity(0.35, colors["section"])),
                ],
                spacing=12,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding(left=14, top=16, right=12, bottom=6),
            width=SIDEBAR_WIDTH - 24,
        )

    def group_toggle(group):
        """The arrow beside a group's name: it opens or closes the group without leaving the page."""
        def toggle(e):
            open_groups.symmetric_difference_update({group})
            build_nav()
            page.update()

        is_open = group in open_groups
        return ft.Container(
            content=ft.Icon(ft.Icons.EXPAND_LESS if is_open else ft.Icons.EXPAND_MORE, color=ft.Colors.WHITE, size=20),
            data=f"toggle:{group}",
            tooltip="Hide the document types" if is_open else "Show the document types",
            padding=4,
            border_radius=8,
            on_click=toggle,
            ink=True,
        )

    def toggle_slim(_=None):
        slim["on"] = not slim["on"]
        sidebar_panel.width = SLIM_SIDEBAR_WIDTH if narrow() else SIDEBAR_WIDTH
        build_nav()
        page.update()

    def slim_button():
        return ft.IconButton(ft.Icons.MENU if narrow() else ft.Icons.MENU_OPEN, icon_color=ft.Colors.WHITE, icon_size=22,
                             tooltip="Show the menu names" if narrow() else "Show icons only", on_click=toggle_slim,
                             data="sidebar-toggle")

    def build_nav():
        nav_container.controls.clear()
        footer_container.controls.clear()
        if narrow():
            nav_container.controls.append(ft.Column([
                ft.Container(ft.Image(src=SEAL_IMAGE, fit=ft.ImageFit.CONTAIN,
                                      error_content=ft.Icon(ft.Icons.ACCOUNT_BALANCE, color=ft.Colors.WHITE, size=26)),
                             width=44, height=44, alignment=ft.Alignment(0, 0)),
                slim_button(),
            ], horizontal_alignment=ft.CrossAxisAlignment.CENTER, spacing=4, width=SLIM_SIDEBAR_WIDTH - 24))

        # -----------------------------------------------------
        # SIDEBAR HEADER
        # -----------------------------------------------------

        nav_container.controls.append(
            ft.Container(
                content=ft.Row(
                    [
                        ft.Container(
                            content=ft.Image(
                                src=SEAL_IMAGE,
                                fit=ft.ImageFit.CONTAIN,
                                error_content=ft.Icon(ft.Icons.ACCOUNT_BALANCE, color=ft.Colors.WHITE, size=30),
                            ),
                            width=58,
                            height=58,
                            alignment=ft.Alignment(0, 0),
                        ),
                        ft.Column(
                            [
                                ft.Text("SB Tolosa", size=18, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                                ft.Text(panel_title, size=13, color=ft.Colors.with_opacity(0.85, ft.Colors.WHITE)),
                            ],
                            spacing=0,
                            tight=True,
                        ),
                    ],
                    spacing=14,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding(left=14, top=12, right=0, bottom=18),
            )
        ) if not narrow() else None
        if not compact and not narrow():
            nav_container.controls[-1].content.controls.append(ft.Container(expand=True))
            nav_container.controls[-1].content.controls.append(slim_button())

        # -----------------------------------------------------
        # NAVIGATION ITEMS

        # A header is drawn whenever the section changes, so empty sections
        # never show one. Footer-section items go to the pinned footer.

        current_section = None

        for idx, (icon, label, _, section, parent, text) in enumerate(shell_nav_items):

            if parent and (parent not in open_groups or narrow()):
                continue  # icons only: a group's own icon opens its page, without the document types under it
            is_selected = idx == selected_index
            toggle = group_toggle(label) if label in parents and not narrow() else None
            tile = nav_tile(icon, text, lambda e, i=idx: switch_view(i), selected=is_selected, sub_item=bool(parent), trailing=toggle)

            if section == MENU_SECTION:
                continue

            if section == FOOTER_SECTION:
                footer_container.controls.append(tile)
                continue

            if section and section != current_section:
                nav_container.controls.append(section_header(section))
            current_section = section
            nav_container.controls.append(tile)

    # =========================================================
    # PROFILE BAR
    # =========================================================

    profile_bar = ft.Container(padding=ft.Padding(left=8, top=4, right=8, bottom=4))
    pull = navigation.PullToRefresh(page, lambda: switch_view(selected_index, remember=False))
    content_scroll.on_scroll = pull.on_scroll

    def open_menu_view(label):
        index = next((i for i, item in enumerate(shell_nav_items) if item[1] == label), None)
        if index is not None:
            switch_view(index)

    def menu_entry(icon, label, on_click, color=None, trailing=None):
        color = color or text_color
        row = [ft.Icon(icon, size=18, color=color), ft.Text(label, size=13, color=color)]
        if trailing is not None:
            row += [ft.Container(width=12), trailing]
        return ft.PopupMenuItem(
            content=ft.Row(row, spacing=10, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            on_click=on_click,
        )

    # =========================================================
    # NOTIFICATIONS
    # =========================================================

    notification_state = {"unread": 0, "items": [], "error": None}
    # The panel floats over the screen as a card dropping from the bell, instead of pushing the screen down.
    notifications_panel = ft.Container(
        data="notifications-panel", visible=False, padding=ft.Padding(left=12, top=6, right=8, bottom=10), border_radius=14,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        animate_opacity=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
        animate_offset=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC),
        animate_scale=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC),
    )
    # A click anywhere outside the card closes it; the card's holder lets clicks through to the screen.
    notifications_scrim = ft.Container(left=0, top=0, right=0, bottom=0, bgcolor=ft.Colors.TRANSPARENT,
                                       on_click=lambda e: hide_notifications())
    notifications_layer = ft.Stack(
        [notifications_scrim,
         ft.TransparentPointer(ft.Container(notifications_panel, alignment=ft.alignment.top_right, padding=ft.Padding(0, 50, 0, 0)),
                               left=0, top=0, right=0, bottom=0)],
        left=0, top=0, right=0, bottom=0, visible=False,
    )
    panel_moves = {"token": 0}

    help_layer = None
    if system_help:
        from frontend.admin import system_help as help_drawer

        help_layer = help_drawer.mount(
            page, screen=lambda: shell_nav_items[selected_index][1] if shell_nav_items else "",
            user=account.get("name") or current_user, role=account.get("role"), is_dark=is_dark,
            send_feedback=system_help["send_feedback"], scroller=content_scroll, can=system_help.get("can"),
            details_surface=system_help.get("details_surface"), save_tours_seen=system_help.get("save_tours_seen"),
            audience=system_help.get("audience", "staff"),
        )
        page.on_keyboard_event = help_layer["keys"]

    def place_panel(opened):
        """The open or closed end of the card's animation: it fades, slides and grows out of the bell's corner."""
        notifications_panel.opacity = 1 if opened else 0
        notifications_panel.offset = ft.Offset(0, 0 if opened else -0.04)
        notifications_panel.scale = ft.Scale(1 if opened else 0.94, alignment=ft.alignment.top_right)

    def close_notifications_now():
        """No animation: a screen change or Back just takes the card away."""
        panel_moves["token"] += 1
        notifications_layer.visible = notifications_panel.visible = False
    NOTIFICATION_STYLES = {
        "incoming": (ft.Icons.MOVE_TO_INBOX_OUTLINED, ft.Colors.BLUE_700),
        "feedback": (ft.Icons.FEEDBACK_OUTLINED, ft.Colors.PURPLE_700),
        "incoming_overdue": (ft.Icons.WARNING_AMBER_ROUNDED, ft.Colors.RED_700),
        "received": (ft.Icons.TASK_ALT, ft.Colors.GREEN_700),
        "outgoing_overdue": (ft.Icons.WARNING_AMBER_ROUNDED, ft.Colors.RED_700),
        "handoff_overdue": (ft.Icons.WARNING_AMBER_ROUNDED, ft.Colors.RED_700),
        "returned": (ft.Icons.UNDO, ft.Colors.DEEP_ORANGE_700),
        "cancelled": (ft.Icons.CANCEL_OUTLINED, ft.Colors.BLUE_GREY_600),
        "registered": (ft.Icons.NOTE_ADD_OUTLINED, ft.Colors.BLUE_GREY_600),
        "due": (ft.Icons.EVENT_OUTLINED, ft.Colors.AMBER_800),
        "overdue": (ft.Icons.EVENT_BUSY_OUTLINED, ft.Colors.RED_700),
        "retention_due": (ft.Icons.AUTO_DELETE_OUTLINED, ft.Colors.RED_700),
        "retention_soon": (ft.Icons.AUTO_DELETE_OUTLINED, ft.Colors.AMBER_800),
        "temporary_due": (ft.Icons.HOURGLASS_BOTTOM, ft.Colors.RED_700),
        "temporary_soon": (ft.Icons.HOURGLASS_BOTTOM, ft.Colors.AMBER_800),
    }

    def refresh_notifications():
        if not notifications:
            return
        try:
            body = notifications["load"]() or {}
            notification_state.update(unread=int(body.get("unread") or 0), items=list(body.get("items") or []), error=None)
        except Exception as exc:
            notification_state.update(unread=0, error=str(exc) or "Something went wrong.")

    def hide_notifications():
        panel_moves["token"] += 1
        token = panel_moves["token"]
        place_panel(opened=False)
        page.update()

        def gone():
            if panel_moves["token"] == token:  # not reopened meanwhile
                notifications_layer.visible = notifications_panel.visible = False
                page.update()

        threading.Timer(PANEL_ANIMATION_MS / 1000 + 0.05, gone).start()

    def open_notification(item):
        close_notifications_now()
        page.update()
        notifications["open"](item)

    def notification_row(item):
        muted = ft.Colors.BLUE_GREY_300 if is_dark else ft.Colors.BLUE_GREY_500
        icon, color = NOTIFICATION_STYLES.get(item.get("kind"), (ft.Icons.NOTIFICATIONS_OUTLINED, ft.Colors.BLUE_GREY_600))
        heading = [
            ft.Text(item.get("tracking_number") or "-", size=12, weight=ft.FontWeight.BOLD, color=(ft.Colors.BLUE_200 if is_dark else ft.Colors.BLUE_900)),
            ft.Text(item.get("title") or "", size=12, color=heading_color, expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
        ]
        if item.get("priority"):
            heading.append(ft.Container(ft.Text("URGENT", size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                                        bgcolor=ft.Colors.RED_700, border_radius=6, padding=ft.Padding(6, 1, 6, 1)))
        elif item.get("unread"):
            heading.append(ft.Container(width=8, height=8, border_radius=4, bgcolor=ft.Colors.BLUE_600))
        # A priority item (a document due for deletion) is framed in red until someone acts on it.
        edge = ft.BorderSide(1, ft.Colors.RED_700) if item.get("priority") else None
        return ft.Container(
            bgcolor=ft.Colors.with_opacity(0.08, ft.Colors.RED_700) if item.get("priority") else None,
            border=ft.Border(left=edge, top=edge, right=edge, bottom=edge) if edge else None,
            content=ft.Row(
                [
                    ft.Container(ft.Icon(icon, size=18, color=color), padding=6, border_radius=8, bgcolor=ft.Colors.with_opacity(0.12, color)),
                    ft.Column(
                        [
                            ft.Row(heading, spacing=8, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                            ft.Text(item.get("message") or "", size=12, color=text_color),
                            ft.Text(format_time(item.get("at")), size=11, color=muted),
                        ],
                        spacing=1,
                        tight=True,
                        expand=True,
                    ),
                ],
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
            padding=ft.Padding(left=6, top=6, right=6, bottom=6),
            border_radius=8,
            ink=True,
            on_click=lambda e, chosen=item: open_notification(chosen),
        )

    def show_notifications():
        refresh_notifications()
        muted = ft.Colors.BLUE_GREY_300 if is_dark else ft.Colors.BLUE_GREY_500
        items = notification_state["items"]
        if notification_state["error"]:
            rows = [ft.Text(f"Notifications could not be loaded: {notification_state['error']}", size=12, color=ft.Colors.RED_400 if is_dark else ft.Colors.RED_700)]
        elif not items:
            rows = [ft.Text("Nothing needs your attention right now.", size=12, color=muted)]
        else:
            rows = [notification_row(item) for item in items]
        notifications_panel.content = ft.Column(
            [
                ft.Row(
                    [
                        ft.Text("Notifications", size=13, weight=ft.FontWeight.BOLD, color=heading_color, expand=True),
                        ft.IconButton(ft.Icons.CLOSE, icon_size=18, tooltip="Close", on_click=lambda e: hide_notifications()),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Column(rows, spacing=2, scroll=ft.ScrollMode.AUTO, expand=True),
            ],
            spacing=2,
            expand=True,
        )
        # A phone's card spans the screen; elsewhere it is a 400 px card under the bell. Long lists scroll inside it.
        notifications_panel.width = None if size == PHONE else 400
        notifications_panel.height = min(460, 70 + 74 * max(1, len(rows)), max(260, (page.height or 800) - 100))
        notifications_panel.bgcolor = ft.Colors.BLUE_GREY_900 if is_dark else ft.Colors.WHITE
        notifications_panel.border = ft.Border(*(ft.BorderSide(1, ft.Colors.with_opacity(0.08, ft.Colors.BLACK)),) * 4)
        notifications_panel.shadow = ft.BoxShadow(blur_radius=28, spread_radius=1, offset=ft.Offset(0, 8),
                                                  color=ft.Colors.with_opacity(0.45 if is_dark else 0.18, ft.Colors.BLACK))
        panel_moves["token"] += 1  # also stops a closing animation from hiding the card after a quick reopen
        if not notifications_layer.visible:
            # Drawn at the closed end first, then moved to the open end: the second update plays the animation.
            place_panel(opened=False)
            notifications_layer.visible = notifications_panel.visible = True
            page.update()
            time.sleep(0.04)
        place_panel(opened=True)
        if notification_state["unread"] and not notification_state["error"]:
            try:
                notifications["seen"]()
                notification_state["unread"] = 0
            except Exception:
                pass
        build_profile_bar()
        page.update()

    def bell_button():
        unread = notification_state["unread"]
        button = ft.IconButton(
            ft.Icons.NOTIFICATIONS_ACTIVE if unread else ft.Icons.NOTIFICATIONS_OUTLINED,
            icon_color=heading_color,
            tooltip="Notifications",
            on_click=lambda e: show_notifications(),
        )
        if not unread:
            return button
        return ft.Stack(
            [
                button,
                ft.Container(
                    data="notification-badge",
                    content=ft.Text("9+" if unread > 9 else str(unread), size=10, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                    bgcolor=ft.Colors.RED_600,
                    border_radius=9,
                    padding=ft.Padding(5, 1, 5, 1),
                    right=2,
                    top=2,
                ),
            ],
            width=44,
            height=40,
        )

    def build_profile_bar():
        name = account.get("name") or current_user or "Signed in"
        muted = ft.Colors.BLUE_GREY_300 if is_dark else ft.Colors.BLUE_GREY_500

        avatar = ft.Container(
            content=ft.Image(src_base64=account["avatar"], width=32, height=32, fit=ft.ImageFit.COVER),
            width=32, height=32, border_radius=16, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        ) if account.get("avatar") else ft.CircleAvatar(
            content=ft.Text(initials(name), size=12, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
            bgcolor=ft.Colors.BLUE_700,
            radius=16,
        )
        button = [avatar]
        if size != PHONE:
            button += [
                ft.Text(name, size=13, weight=ft.FontWeight.W_600, color=heading_color, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ft.Icon(ft.Icons.ARROW_DROP_DOWN, size=20, color=muted),
            ]

        who = [ft.Text(name, size=14, weight=ft.FontWeight.BOLD, color=heading_color)]
        details = " · ".join(part for part in (account.get("role"), account.get("office")) if part)
        if details:
            who.append(ft.Text(details, size=12, color=muted))

        items = [
            ft.PopupMenuItem(content=ft.Column(who, spacing=2, tight=True)),
            ft.PopupMenuItem(),
        ]
        if any(item[1] == "My Account" for item in shell_nav_items):
            items.append(menu_entry(ft.Icons.PERSON_OUTLINE, "My account", lambda e: open_menu_view("My Account")))
        if account.get("on_change_password"):
            items.append(menu_entry(ft.Icons.LOCK_RESET, "Change password", lambda e: account["on_change_password"]()))
        items += [
            menu_entry(
                ft.Icons.DARK_MODE_OUTLINED,
                "Night mode",
                toggle_night_mode,
                trailing=ft.Icon(ft.Icons.TOGGLE_ON if is_dark else ft.Icons.TOGGLE_OFF, size=26, color=(ft.Colors.BLUE_300 if is_dark else muted)),
            ),
            ft.PopupMenuItem(),
            menu_entry(ft.Icons.LOGOUT, "Log out", lambda e: logout_user(), color=(ft.Colors.RED_300 if is_dark else ft.Colors.RED_700)),
        ]

        leading = []
        if compact:
            leading = [ft.IconButton(ft.Icons.MENU, icon_color=heading_color, tooltip="Menu", on_click=lambda e: set_drawer(not drawer_open))]
        profile_menu = ft.PopupMenuButton(
            content=ft.Container(
                content=ft.Row(button, spacing=8, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                padding=ft.Padding(left=4, top=4, right=8, bottom=4),
                border_radius=20,
            ),
            items=items,
            menu_position=ft.PopupMenuPosition.UNDER,
            tooltip="Account",
        )
        # The bell stays beside the profile button, at the right end of the bar.
        right = ft.Row([*([help_layer["button"]] if help_layer else []), *([ft.Container(bell_button(), data="tour-bell", border_radius=22)] if notifications else []), profile_menu],
                       spacing=4, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER, data="tour-account")
        profile_bar.content = ft.Row(
            leading + [right],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN if compact else ft.MainAxisAlignment.END,
            spacing=8,
        )
        profile_bar.bgcolor = colors["canvas"]

    # =========================================================
    # LAYOUT: sidebar beside the screen, or a drawer over it
    # =========================================================

    sidebar_divider = ft.Container(height=1, bgcolor=ft.Colors.with_opacity(0.2, ft.Colors.WHITE), margin=ft.Padding(left=12, top=0, right=12, bottom=0))
    sidebar_panel = ft.Container(
        data="tour-menu",
        width=SIDEBAR_WIDTH,
        content=ft.Stack(
            [
                # The town hall, faded into the bottom of the sidebar.
                ft.Container(
                    content=ft.Image(src=SIDEBAR_IMAGE, fit=ft.ImageFit.COVER, opacity=0.12, error_content=ft.Container()),
                    left=0, right=0, bottom=0, height=260,
                ),
                ft.Container(
                    content=ft.Column(
                        controls=[
                            ft.Column(controls=[nav_container], expand=True, scroll=ft.ScrollMode.AUTO),
                            sidebar_divider,
                            ft.Container(content=footer_container, padding=ft.Padding(left=0, top=8, right=0, bottom=12)),
                        ],
                        expand=True,
                        spacing=0,
                    ),
                    padding=ft.Padding(left=12, top=8, right=12, bottom=0),
                    left=0, right=0, top=0, bottom=0,
                ),
            ],
            expand=True,
        ),
        border=None,
        border_radius=0,
        alignment=ft.Alignment.TOP_CENTER,
    )
    main_panel = ft.Container(
        expand=True,
        padding=ft.Padding(top=12, left=16, right=16, bottom=0),
        bgcolor=colors["canvas"],
        border=None,
        border_radius=0,
        content=ft.Stack([
            ft.Container(ft.Column([pull.wrap(profile_bar),
                                    # Phones and tablets: pulling a screen too short to scroll refreshes it too.
                                    pull.wrap(ft.Stack([ft.Container(content_holder, left=0, top=0, right=0, bottom=0), pull.indicator],
                                                       expand=True), when=lambda: compact)],
                                   expand=True, spacing=4),
                         left=0, top=0, right=0, bottom=0),
            notifications_layer,
            *([help_layer["layer"]] if help_layer else []),
        ], expand=True),
    )
    scrim = ft.Container(
        left=0, top=0, right=0, bottom=0,
        bgcolor=ft.Colors.with_opacity(0.45, ft.Colors.BLACK),
        visible=False,
        on_click=lambda e: set_drawer(False),
    )

    def style_sidebar():
        sidebar_panel.gradient = ft.LinearGradient(begin=ft.Alignment(0, -1), end=ft.Alignment(0, 1), colors=colors["sidebar"])
        sidebar_panel.shadow = ft.BoxShadow(blur_radius=16, color=ft.Colors.with_opacity(0.3, ft.Colors.BLACK)) if compact else None

    def set_drawer(opened):
        nonlocal drawer_open
        drawer_open = bool(opened) and compact
        scrim.visible = drawer_open
        if compact:
            sidebar_panel.visible = drawer_open
        try:
            page.update()
        except Exception:
            pass

    def layout():
        style_sidebar()
        if compact:
            sidebar_panel.height = None
            sidebar_panel.left, sidebar_panel.top, sidebar_panel.bottom = 0, 0, 0
            sidebar_panel.visible = drawer_open
            scrim.visible = drawer_open
            main_panel.left, main_panel.top, main_panel.right, main_panel.bottom = 0, 0, 0, 0
            return ft.Stack([main_panel, scrim, sidebar_panel], expand=True)
        sidebar_panel.height = float("inf")
        sidebar_panel.width = SLIM_SIDEBAR_WIDTH if narrow() else SIDEBAR_WIDTH
        sidebar_panel.left = sidebar_panel.top = sidebar_panel.bottom = None
        sidebar_panel.visible = True
        main_panel.left = main_panel.top = main_panel.right = main_panel.bottom = None
        return ft.Row([sidebar_panel, main_panel], expand=True, spacing=0, vertical_alignment=ft.CrossAxisAlignment.START)

    def fit_gutters():
        """Phones and tablets keep one 16 px margin each side, so the content gets the screen; desktops keep their own."""
        # Only a phone or tablet changes the page's own margin; a desktop gets back whatever it had.
        if compact and not hasattr(page, "shell_desktop_padding"):
            page.shell_desktop_padding = getattr(page, "padding", None)
            page.padding = 0
        elif not compact and hasattr(page, "shell_desktop_padding"):
            page.padding = page.shell_desktop_padding
            del page.shell_desktop_padding
        main_panel.padding = ft.Padding(top=12, left=16, right=16, bottom=0)
        content_holder.padding = ft.Padding(left=0 if compact else 16, top=4, right=0 if compact else 16, bottom=16)

    shell_root = []

    def show_layout():
        fit_gutters()
        page.clean()
        shell_root[:] = [layout()]
        page.add(shell_root[0])

    def shell_showing():
        """False once something else replaced the workspace on the page (a scanned document, the login)."""
        return bool(shell_root) and shell_root[0] in (getattr(page, "controls", None) or [])

    def phone_back(route):
        """The phone's Back: close a dialog or the menu, else the screen before; never leave the workspace."""
        if not shell_showing():
            return False  # signed out: the public pages handle it
        target = next((i for i, item in enumerate(shell_nav_items) if navigation.slug(item[1]) == navigation.route_screen(route)), None)
        if navigation.close_open_dialog(page) or drawer_open or notifications_panel.visible:
            set_drawer(False)
            close_notifications_now()
            show_address(selected_index)
            page.update()
        elif target is not None:
            if target != selected_index:
                switch_view(target, remember=False)
        else:
            show_address(selected_index)  # the first screen: stay
        return True

    def page_resized(_=None):
        """Screens lay themselves out for the screen size, so a new size redraws the open one."""
        nonlocal size, compact, drawer_open
        now = screen_size(page)
        # A phone resizes when its address bar or keyboard moves: that must not redraw the workspace
        # over a scanned document's page.
        if now == size or not shell_showing():
            return
        size = now
        compact = size != DESKTOP
        drawer_open = False
        show_layout()
        switch_view(selected_index)

    # Flet 0.28 names the resize event on_resized; other releases use on_resize.
    if hasattr(type(page), "on_resized"):
        page.on_resized = page_resized
    else:
        page.on_resize = page_resized

    # =========================================================
    # INITIAL NAVIGATION
    # =========================================================

    build_nav()
    build_profile_bar()
    navigation.install(page, workspace=phone_back)
    if not getattr(page, "workspace_back_stop", False):
        # A first address before the screens' own, so Back on the first screen lands here and stays.
        navigation.set_address(page, navigation.APP_PREFIX)
        page.workspace_back_stop = True

    # The phone login page scrolls the whole page; the shell fills the screen and scrolls its
    # own content, and inside a scrolling page it has no height and draws nothing.
    page.scroll = None
    page.horizontal_alignment = ft.CrossAxisAlignment.START
    page.vertical_alignment = ft.MainAxisAlignment.START
    page.bgcolor = colors["canvas"]
    show_layout()

    # =========================================================
    # UPDATE PAGE
    # =========================================================

    page.update()

    # =========================================================
    # LOAD FIRST VIEW
    # =========================================================

    switch_view(initial_selected_index)

    # New handoffs and receipts reach the bell without the user changing screens.
    def check_notifications():
        before = (notification_state["unread"], notification_state["error"])
        refresh_notifications()
        if (notification_state["unread"], notification_state["error"]) != before:
            build_profile_bar()
            page.update()

    if notifications:
        _poll_notifications(page, check_notifications)

    return page