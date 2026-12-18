import flet as ft

from frontend.admin import preferences

from frontend.admin.permission_picker import permission_key
from frontend.admin.tracking_ui import TrackingWidgets, local_time


EMPLOYEE_PERMISSION_GROUPS = {
    "Dashboard": [
        "View Dashboard",
    ],
    "Documents": [
        "Register Documents",
        "Edit Documents",
        "Delete Documents",
        "Archive Documents",
        "Restore Documents",
        "View Documents",
        "Search Documents",
        "Filter Documents",
        "View Document Details",
        "Import Documents",
        "Export Documents",
        "Download Documents",
        "Print Documents",
        "Update Document Status",
        "Change Measure Stage",
    ],
    "QR Code": [
        "Generate QR Codes",
        "Print QR Codes",
        "View QR Tracking",
    ],
    "Today's Documents": [
        "Set Documents For SB Members",
    ],
    "Users & Roles": [
        "View Users",
        "Create Users",
        "Edit Users",
        "Reset Passwords",
        "Activate Users",
        "Deactivate Users",
        "Delete Users",
        "Assign Roles",
        "Manage Permissions",
    ],
    "Members & Committees": [
        "Manage Members And Committees",
    ],
    "Sessions": [
        "Manage Sessions",
    ],
    "Audit Logs": [
        "View Audit Logs",
        "Export Audit Logs",
    ],
    "Analytics": [
        "View Analytics",
        "Export Analytics",
    ],
    "Public Submissions": [
        "Handle Public Submissions",
    ],
}

OFFICE_EMPLOYEE_PERMISSION_GROUP = {
    "Office Workflow": [
        "View Office Documents",
        "Search Office Documents",
        "View Office Document Details",
        "Scan QR",
        "Pass Office Documents",
        "Confirm Document Receipt",
        "View Office History",
    ],
}

SB_MEMBER_PERMISSIONS = [
    "View Documents",
    "Search Documents",
    "Filter Documents",
    "View Document Details",
    "Download Documents",
    "Print Documents",
]

# Every employee except an office user has these, and they cannot be turned off (the backend adds them).
EMPLOYEE_BASE_PERMISSIONS = list(SB_MEMBER_PERMISSIONS)
EMPLOYEE_BASE_KEYS = frozenset(permission_key(label) for label in EMPLOYEE_BASE_PERMISSIONS)
OFFICE_PERMISSION_KEYS = frozenset(permission_key(label) for labels in OFFICE_EMPLOYEE_PERMISSION_GROUP.values() for label in labels)
OFFICE_USER = "Office User"


def is_office_user(user):
    """An Employee with an office and only office permissions.
    Same rule as is_office_user in Backends/backend/core.py."""
    return (user.get("role") == "Employee" and user.get("office_id") not in (None, "")
            and {permission_key(item) for item in (user.get("permissions") or [])} <= OFFICE_PERMISSION_KEYS)


def display_role(user):
    """The role shown and filtered on: office users are told apart from other employees."""
    return OFFICE_USER if is_office_user(user) else user.get("role", "Employee")


# Both tables: a tinted heading row and light lines between the rows.
TABLE_STYLE = {
    "heading_row_color": ft.Colors.with_opacity(0.08, ft.Colors.BLUE_700),
    "heading_text_style": ft.TextStyle(color=ft.Colors.BLUE_800, weight=ft.FontWeight.BOLD, size=12),
    "divider_thickness": 0.5,
    "data_row_min_height": 56,
}


def _status_badge(status):
    text = (status or "Active").strip()
    active = text.lower() == "active"
    return ft.Container(
        content=ft.Text(text, size=11, weight=ft.FontWeight.W_600),
        padding=ft.Padding(left=10, top=5, right=10, bottom=5),
        bgcolor=ft.Colors.GREEN_50 if active else ft.Colors.RED_50,
        border_radius=12,
        border=ft.border.all(1, ft.Colors.GREEN_100 if active else ft.Colors.RED_100),
    )


def _role_badge(role):
    role_text = role or "Employee"
    color = ft.Colors.BLUE_50
    border = ft.Colors.BLUE_100
    text_color = ft.Colors.BLUE_800
    if role_text == "Super Administrator":
        color = ft.Colors.AMBER_50
        border = ft.Colors.AMBER_200
        text_color = ft.Colors.AMBER_900
    elif role_text == "SB Member":
        color = ft.Colors.PURPLE_50
        border = ft.Colors.PURPLE_100
        text_color = ft.Colors.PURPLE_800
    elif role_text == OFFICE_USER:
        color = ft.Colors.TEAL_50
        border = ft.Colors.TEAL_100
        text_color = ft.Colors.TEAL_800
    return ft.Container(
        content=ft.Text(role_text, size=11, weight=ft.FontWeight.W_600, color=text_color),
        padding=ft.Padding(left=10, top=5, right=10, bottom=5),
        bgcolor=color,
        border_radius=12,
        border=ft.border.all(1, border),
    )


def _permission_summary(user):
    role = user.get("role", "Employee")
    if role == "Super Administrator":
        return "Full Access"
    if role == "SB Member":
        return "Read Only"
    perms = user.get("permissions") or []
    return f"{len(perms)} permissions" if perms else "No permissions"


def _format_timestamp(value):
    if not value:
        return "—"
    local = local_time(value)
    return preferences.when_text(local) if local else str(value)


def _build_permission_checkboxes(selected_permissions=None):
    checked = set(selected_permissions or [])
    items = []
    for section_name, perms in EMPLOYEE_PERMISSION_GROUPS.items():
        group = []
        for perm in perms:
            checkbox = ft.Checkbox(label=perm, value=(perm in checked), scale=0.9)
            group.append(checkbox)
        items.append(
            ft.Column(
                [
                    ft.Text(section_name, size=12, weight=ft.FontWeight.BOLD, color=ft.Colors.BLUE_GREY_700),
                    ft.Wrap(group, spacing=8, run_spacing=6),
                ],
                spacing=6,
            )
        )
    return items


def _locked_badge():
    return ft.Container(
        content=ft.Row(
            [ft.Icon(ft.Icons.LOCK, size=12, color=ft.Colors.RED_800), ft.Text("Locked", size=11, weight=ft.FontWeight.W_600, color=ft.Colors.RED_800)],
            spacing=4,
            tight=True,
        ),
        padding=ft.Padding(left=10, top=5, right=10, bottom=5),
        bgcolor=ft.Colors.RED_50,
        border_radius=12,
        border=ft.border.all(1, ft.Colors.RED_200),
        tooltip="Too many failed logins. Unlocks automatically, or a Super Administrator can unlock it now.",
    )


def _account_status_cell(user, status):
    if not user.get("locked"):
        return _status_badge(status)
    return ft.Row([_status_badge(status), _locked_badge()], spacing=6, tight=True)


def _user_actions_menu(user, open_view_user_dialog, open_edit_user_dialog, open_reset_password_dialog, delete_user, unlock_user=None,
                       reset_two_step=None, login_history=None):
    # Grouped like the Documents row menu: looking and editing, then sign-in fixes, then Delete in red on its own.
    items = [
        menu_item("View", ft.Icons.VISIBILITY_OUTLINED, lambda _, item=user: open_view_user_dialog(item)),
        menu_item("Edit", ft.Icons.EDIT_OUTLINED, lambda _, item=user: open_edit_user_dialog(item)),
        ft.PopupMenuItem(),
        menu_item("Reset Password", ft.Icons.LOCK_RESET, lambda _, item=user: open_reset_password_dialog(item)),
    ]
    # Unlocking is a Super Administrator action, so callers pass unlock_user only for them.
    if unlock_user is not None and user.get("locked"):
        items.append(menu_item("Unlock Login", ft.Icons.LOCK_OPEN_OUTLINED, lambda _, item=user: unlock_user(item)))
    # For a lost phone: callers pass reset_two_step only to those who may reset passwords.
    if reset_two_step is not None and user.get("two_step_enabled"):
        items.append(menu_item("Reset Two-Step", ft.Icons.PHONELINK_LOCK, lambda _, item=user: reset_two_step(item)))
    # A Super Administrator's: callers pass login_history only for them.
    if login_history is not None:
        items.append(menu_item("Login History", ft.Icons.HISTORY, lambda _, item=user: login_history(item)))
    items += [ft.PopupMenuItem(), menu_item("Delete", ft.Icons.DELETE_OUTLINE, lambda _, item=user: delete_user(item), danger=True)]
    return ft.PopupMenuButton(icon=ft.Icons.MORE_VERT, tooltip="User actions", items=items)


def menu_item(text, icon, on_click, danger=False):
    """A ⋮ menu entry: its icon, then its name; `danger` draws it red."""
    color = ft.Colors.RED_600 if danger else None
    return ft.PopupMenuItem(
        content=ft.Row([ft.Icon(icon, size=18, color=color or ft.Colors.BLUE_GREY_400),
                        ft.Text(text, size=14, color=color, weight=ft.FontWeight.W_500 if danger else None)],
                       spacing=12, tight=True),
        on_click=on_click,
    )


def menu_labels(menu):
    """The names in a ⋮ menu, dividers left out."""
    return [c.value for item in menu.items if item.content is not None
            for c in [item.content, *getattr(item.content, "controls", [])] if isinstance(c, ft.Text)]


def _phone_chip(user):
    if not user.get("phone"):
        text, color, icon = "No number", ft.Colors.BLUE_GREY_500, ft.Icons.PHONE_DISABLED_OUTLINED
    elif user.get("phone_verified"):
        text, color, icon = "Verified", ft.Colors.GREEN_700, ft.Icons.VERIFIED_OUTLINED
    else:
        text, color, icon = "Not verified", ft.Colors.AMBER_800, ft.Icons.ERROR_OUTLINE
    return ft.Container(
        ft.Row([ft.Icon(icon, size=14, color=color), ft.Text(text, size=11, weight=ft.FontWeight.W_600, color=color)], spacing=4, tight=True),
        padding=ft.Padding(8, 4, 10, 4), border_radius=12, bgcolor=ft.Colors.with_opacity(0.1, color),
    )


def _phone_check_cell(user, phone_check=None):
    """The number's Verified / Not verified tag; a Super Administrator (given phone_check) also gets Verify or Undo."""
    action = None
    if phone_check is not None and user.get("phone"):
        if user.get("phone_verified"):
            action = ft.TextButton("Undo", tooltip="Mark this number not verified",
                                   on_click=lambda _, item=user: phone_check(item, "unverified"))
        else:
            action = ft.TextButton("Verify", icon=ft.Icons.PHONE_IN_TALK_OUTLINED, tooltip="Mark this number verified",
                                   on_click=lambda _, item=user: phone_check(item, "verified"))
    return ft.Row([_phone_chip(user), *([action] if action else [])], spacing=6, tight=True,
                  vertical_alignment=ft.CrossAxisAlignment.CENTER)


def login_history_dialog(page, user, load, close):
    """A user's whole login history, newest first. `load(offset)` returns a page: {"items": [...], "more": bool}."""
    from frontend.admin.registration import _dialog_width, _section, _style_dialog
    from frontend.admin.settings import login_row  # settings is the bigger module; only this needs it

    ui = TrackingWidgets(page)
    rows = ft.Column(spacing=10, scroll=ft.ScrollMode.AUTO, height=min(400, (getattr(page, "height", None) or 800) - 320))
    more = ft.TextButton("Show more", icon=ft.Icons.EXPAND_MORE, visible=False)
    loaded = {"count": 0}

    def load_page(_=None):
        try:
            answer = load(loaded["count"]) or {}
        except Exception as exc:
            rows.controls.append(ui.empty_box(f"Couldn't load the login history: {exc}"))
            more.visible = False
        else:
            items = answer.get("items") or []
            loaded["count"] += len(items)
            rows.controls.extend(login_row(ui, entry) for entry in items)
            more.visible = bool(answer.get("more"))
            if not loaded["count"]:
                rows.controls.append(ui.empty_box("No logins yet."))
        if more.page:
            more.page.update()

    more.on_click = load_page
    load_page()
    name = user.get("full_name") or user.get("username") or "User"
    dialog = ft.AlertDialog()
    _style_dialog(dialog, ui, "Login History", _section(ui, ft.Icons.HISTORY, "Sign-ins, newest first", [rows, ft.Row([more])]),
                  [ft.TextButton("Close", on_click=lambda _: close())], min(640, _dialog_width(page, False)),
                  subtitle=f"Every sign-in to {name}'s account: when, the result, and the device.",
                  icon=ft.Icons.HISTORY, on_close=close)
    return dialog


def _user_card(user, actions, phone_check=None):
    """A phone's row for a user: name, role and status, with the ⋮ menu."""
    status = user.get("status", "Active")
    office = user.get("department") or "-"
    return ft.Container(
        content=ft.Column(
            [
                ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(user.get("full_name", "Unknown User"), size=14, weight=ft.FontWeight.W_600),
                                ft.Text(user.get("username", "unknown"), size=11, color=ft.Colors.BLUE_GREY_600),
                            ],
                            spacing=1,
                            expand=True,
                        ),
                        actions,
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.START,
                ),
                ft.Row([_role_badge(display_role(user)), _account_status_cell(user, status)], spacing=6, run_spacing=6, wrap=True),
                ft.Text(f"Office: {office} · Last login: {_format_timestamp(user.get('last_login'))}", size=11, color=ft.Colors.BLUE_GREY_600),
                ft.Row([ft.Text(f"Phone: {user.get('phone') or '-'}", size=11, color=ft.Colors.BLUE_GREY_600),
                        _phone_check_cell(user, phone_check)], spacing=8, wrap=True),
            ],
            spacing=6,
        ),
        padding=ft.Padding(12, 8, 4, 10),
        border=ft.border.all(1, ft.Colors.with_opacity(0.2, ft.Colors.BLUE_GREY_400)),
        border_radius=10,
    )


def build_users_roles_table(
    users_data,
    open_view_user_dialog,
    open_edit_user_dialog,
    open_reset_password_dialog,
    delete_user,
    unlock_user=None,
    reset_two_step=None,
    phone=False,
    phone_check=None,
    login_history=None,
    compact=False,
):
    """The user accounts as a table, or on a `phone` as one card per user. `phone_check(user, "verified" | "unverified")`
    is given only to Super Administrators."""

    def actions_menu(user, first):
        menu = _user_actions_menu(user, open_view_user_dialog, open_edit_user_dialog, open_reset_password_dialog, delete_user, unlock_user,
                                  reset_two_step, login_history)
        if first:
            menu.data = "tour-users-actions"  # what "Show me how" points at for the user actions
        return menu

    if phone:
        return ft.Column(
            [_user_card(user, actions_menu(user, n == 0), phone_check) for n, user in enumerate(users_data)],
            spacing=8,
        )
    user_rows = []
    for n, user in enumerate(users_data):
        full_name = user.get("full_name", "Unknown User")
        username = user.get("username", "unknown")
        role = user.get("role", "Employee")
        status = user.get("status", "Active")
        action_buttons = actions_menu(user, n == 0)

        user_rows.append(
            ft.DataRow(
                cells=[
                    ft.DataCell(action_buttons),
                    ft.DataCell(
                        ft.Column(
                            [
                                ft.Text(full_name, size=13, weight=ft.FontWeight.W_600),
                                ft.Text(username, size=11, color=ft.Colors.BLUE_GREY_600),
                            ],
                            spacing=2,
                            tight=True,
                        )
                    ),
                    ft.DataCell(ft.Text(username, size=12)),
                    ft.DataCell(_role_badge(display_role(user))),
                    ft.DataCell(ft.Text(user.get("department") or "-", size=12)),
                    ft.DataCell(_account_status_cell(user, status)),
                    ft.DataCell(ft.Text(user.get("phone") or "-", size=12)),
                    ft.DataCell(_phone_check_cell(user, phone_check)),
                ]
            )
        )

    table = ft.DataTable(
        columns=[
            ft.DataColumn(ft.Text("Actions", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("User", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Username", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Role", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Office", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Account Status", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Phone", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Phone check", weight=ft.FontWeight.BOLD, size=12)),
        ],
        rows=user_rows,
        width=1400,
        expand=False,
        column_spacing=16,
        **{**TABLE_STYLE, **({"data_row_min_height": 38} if compact else {})},  # Table Density
    )

    return ft.Container(
        content=ft.Row([ft.Container(content=table, width=1400)], width="100%", scroll=ft.ScrollMode.AUTO, spacing=0, vertical_alignment=ft.CrossAxisAlignment.START),
        width="100%",
        border_radius=12,
        border=ft.border.all(1, ft.Colors.with_opacity(0.15, ft.Colors.BLUE_GREY_400)),
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
    )


def build_offices_table(offices_data, open_edit_office_dialog, view_office_users, phone=False, compact=False):
    """The offices as a table, or on a `phone` as one line per office."""
    if not offices_data:
        return ft.Container(
            content=ft.Row(
                [ft.Icon(ft.Icons.INFO, color=ft.Colors.BLUE_400, size=24), ft.Text("No offices yet. Add one so documents can be registered into it.", size=13, color=ft.Colors.BLUE_GREY_500)],
                spacing=14,
            ),
            padding=16,
            bgcolor=ft.Colors.with_opacity(0.06, ft.Colors.BLUE_700),
            border_radius=10,
        )
    rows = []
    for office in offices_data:
        actions = ft.PopupMenuButton(
            icon=ft.Icons.MORE_VERT,
            tooltip="Office actions",
            items=[
                menu_item("Edit", ft.Icons.EDIT_OUTLINED, lambda _, item=office: open_edit_office_dialog(item)),
                menu_item("View Users", ft.Icons.PEOPLE_OUTLINE, lambda _, item=office: view_office_users(item)),
            ],
        )
        if phone:
            rows.append(ft.Container(
                content=ft.Row(
                    [
                        ft.Column(
                            [
                                ft.Text(office.get("name") or "-", size=14, weight=ft.FontWeight.W_600),
                                ft.Text(f"Code {office.get('office_code') or '-'} · {office.get('user_count', 0)} users"
                                        + (" · Main office" if office.get("is_main") else ""), size=11, color=ft.Colors.BLUE_GREY_600),
                            ],
                            spacing=1,
                            expand=True,
                        ),
                        _status_badge("Active" if office.get("is_active") else "Inactive"),
                        actions,
                    ],
                    spacing=6,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding(12, 6, 4, 6),
                border=ft.border.all(1, ft.Colors.with_opacity(0.2, ft.Colors.BLUE_GREY_400)),
                border_radius=10,
            ))
            continue
        rows.append(
            ft.DataRow(
                cells=[
                    ft.DataCell(ft.Text((office.get("name") or "-") + (" (Main)" if office.get("is_main") else ""), size=13)),
                    ft.DataCell(ft.Text(office.get("office_code") or "-", size=13)),
                    ft.DataCell(_status_badge("Active" if office.get("is_active") else "Inactive")),
                    ft.DataCell(ft.Text(str(office.get("user_count", 0)), size=13)),
                    ft.DataCell(actions),
                ]
            )
        )
    if phone:
        return ft.Column(rows, spacing=8)
    return ft.DataTable(
        columns=[
            ft.DataColumn(ft.Text("Office Name", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Office Code", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Status", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Users", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Actions", weight=ft.FontWeight.BOLD, size=12)),
        ],
        rows=rows,
        column_spacing=28,
        **{**TABLE_STYLE, **({"data_row_min_height": 38} if compact else {})},
    )


def build_users_roles_view(
    users_data,
    search_field,
    role_filter,
    status_filter,
    office_filter,
    permission_filter,
    open_create_user_dialog,
    open_view_user_dialog,
    open_edit_user_dialog,
    open_reset_password_dialog,
    delete_user,
    page,
    surface_card,
    user_table_holder=None,
    no_users_notice=None,
    offices_data=None,
    create_office=None,
    edit_office=None,
    view_office_users=None,
    office_table_holder=None,
    unlock_user=None,
    reset_two_step=None,
    page_size_filter=None,
    count_text=None,
    pager=None,
):
    user_rows = []
    for user in users_data:
        full_name = user.get("full_name", "Unknown User")
        username = user.get("username", "unknown")
        role = user.get("role", "Employee")
        status = user.get("status", "Active")
        permissions = user.get("permissions") or []
        last_login = _format_timestamp(user.get("last_login"))
        created = _format_timestamp(user.get("created"))
        action_buttons = _user_actions_menu(
            user, open_view_user_dialog, open_edit_user_dialog, open_reset_password_dialog, delete_user, unlock_user, reset_two_step
        )

        user_rows.append(
            ft.DataRow(
                cells=[
                    ft.DataCell(action_buttons),
                    ft.DataCell(
                        ft.Column(
                            [
                                ft.Text(full_name, size=13, weight=ft.FontWeight.W_600),
                                ft.Text(username, size=11, color=ft.Colors.BLUE_GREY_600),
                            ],
                            spacing=2,
                            tight=True,
                        )
                    ),
                    ft.DataCell(ft.Text(username, size=12)),
                    ft.DataCell(_role_badge(role)),
                    ft.DataCell(ft.Text(user.get("department") or "-", size=12)),
                    ft.DataCell(_account_status_cell(user, status)),
                    ft.DataCell(ft.Text(_permission_summary(user), size=12, color=ft.Colors.BLUE_GREY_700)),
                    ft.DataCell(ft.Text(last_login, size=12)),
                    ft.DataCell(ft.Text(created, size=12)),
                ]
            )
        )

    table = ft.DataTable(
        columns=[
            ft.DataColumn(ft.Text("Actions", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("User", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Username", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Role", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Office", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Account Status", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Permissions", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Last Login", weight=ft.FontWeight.BOLD, size=12)),
            ft.DataColumn(ft.Text("Created", weight=ft.FontWeight.BOLD, size=12)),
        ],
        rows=user_rows,
        width=1600,
        expand=False,
        column_spacing=16,
        heading_row_color=ft.Colors.BLUE_GREY_50,
    )

    if user_table_holder is None:
        table_container = ft.Container(
            content=ft.Container(
                content=table,
                width=1600,
                padding=ft.Padding(left=6, top=8, right=6, bottom=8),
                bgcolor=ft.Colors.WHITE,
            ),
            width="100%",
            bgcolor=ft.Colors.WHITE,
            border_radius=12,
            border=ft.border.all(1, ft.Colors.BLUE_GREY_100),
        )
    else:
        table_container = user_table_holder

    if no_users_notice is None:
        no_users = ft.Container(
            content=ft.Column(
                [
                    ft.Text("No users found.", size=14, weight=ft.FontWeight.BOLD, color=ft.Colors.BLUE_GREY_700),
                    ft.Text("Try another search or change the filters.", size=12, color=ft.Colors.BLUE_GREY_500),
                ],
                spacing=6,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            padding=24,
            visible=len(user_rows) == 0,
            alignment=ft.Alignment.CENTER,
            width="100%",
            height=120,
            bgcolor=ft.Colors.BLUE_GREY_50,
            border_radius=12,
        )
    else:
        no_users = no_users_notice

    widgets = TrackingWidgets(page)
    if count_text is not None:
        count_text.size, count_text.color = 13, widgets.body_color()
    if no_users_notice is not None and no_users_notice.content is None:
        no_users_notice.content = widgets.empty_box("No users found. Try another search or change the filters.")
    widgets.style_field(search_field, hint="Search users by name, username, role or office...")
    search_field.prefix_icon = ft.Icons.SEARCH
    search_field.width = None
    search_field.expand = True
    # A phone gives each filter the card's full width: a dropdown is as wide as its longest
    # option, so a narrower box pushes the arrow outside it.
    phone_width = (page.width or 0) - 72 if widgets.phone else None
    filters = [(role_filter, 200), (status_filter, 200), (office_filter, 220), (permission_filter, 260)]
    if page_size_filter is not None:
        filters.append((page_size_filter, 110))
    for control, _ in filters:
        widgets.style_field(control)
        control.width = phone_width
    # Typing in the permission filter shows the typed text and narrows the list to matching permissions.
    permission_filter.editable = True
    permission_filter.enable_filter = True
    permission_filter.menu_height = 320
    pill = ft.StadiumBorder()

    filter_card = surface_card(
        ft.Column(
            [
                ft.Row([widgets.labelled(search_field)]),
                ft.Row(
                    [widgets.labelled(control, width=phone_width or width) for control, width in filters],
                    spacing=16,
                    run_spacing=12,
                    wrap=True,
                ),
            ],
            spacing=16,
        ),
        padding=20,
        expand=False,
    )
    users_card = surface_card(
        ft.Column(
            [
                widgets.card_title(
                    "User Accounts", ft.Icons.PEOPLE_ALT_OUTLINED,
                    subtitle="Use the ⋮ button on a user to view, edit, reset the password or delete.",
                    trailing=ft.Row([
                        count_text or ft.Text(f"{len(user_rows)} user{'s' if len(user_rows) != 1 else ''}", size=13),
                        ft.FilledButton(
                            "Create User", icon=ft.Icons.PERSON_ADD, on_click=open_create_user_dialog, height=40,
                            style=ft.ButtonStyle(shape=pill, bgcolor=ft.Colors.BLUE_700, color=ft.Colors.WHITE),
                            data="tour-users-create",
                        ),
                    ], spacing=14, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ),
                table_container,
                no_users,
                *([pager] if pager is not None else []),
            ],
            spacing=16,
        ),
        padding=20,
        expand=False,
    )
    # What "Show me how" scrolls to and lights up.
    filter_card.data, users_card.data = "tour-users-filters", "tour-users-accounts"
    sections = [
        widgets.banner("Users & Roles", "Manage system accounts, roles, permissions, and account status.", ft.Icons.MANAGE_ACCOUNTS),
        filter_card,
        users_card,
    ]
    if offices_data is not None:
        office_table = office_table_holder or build_offices_table(
            offices_data,
            edit_office or (lambda _office: None),
            view_office_users or (lambda _office: None),
        )
        office_actions = [ft.FilledButton(
            "Add Office", icon=ft.Icons.ADD, on_click=create_office, height=40,
            style=ft.ButtonStyle(shape=pill, bgcolor=ft.Colors.BLUE_700, color=ft.Colors.WHITE),
        )]
        offices_card = surface_card(
            ft.Column(
                [
                    widgets.card_title(
                        "Office Management", ft.Icons.ACCOUNT_BALANCE_OUTLINED,
                        subtitle="The offices documents are passed between, and the employees in each.",
                        trailing=ft.Row(office_actions, spacing=10, tight=True),
                    ),
                    office_table if widgets.phone else ft.Row([office_table], scroll=ft.ScrollMode.AUTO),
                ],
                spacing=16,
            ),
            padding=20,
            expand=False,
        )
        # The whole card, as User Accounts is: the screen's scroll then brings all of it into view.
        offices_card.data = "tour-users-offices"
        sections.append(offices_card)
    return ft.Column(
        sections,
        spacing=16,
    )
