import flet as ft

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
from frontend.admin import system_help
from frontend.admin.admin_shell import render_shell
from tests.test_account_menu_ui import DummyPage, click, walk


class Key:
    def __init__(self, key, ctrl=False):
        self.key, self.ctrl, self.alt, self.shift = key, ctrl, False, False


def texts(control):
    return [str(getattr(c, "value", "")) for c in walk(control) if isinstance(c, ft.Text)]


def tappable(root, text):
    return next(c for c in walk(root) if isinstance(c, ft.Container) and c.ink and text in texts(c))


def button(root, label):
    return next(c for c in walk(root) if getattr(c, "text", None) == label)


def mount(screen="Documents", sent=None):
    page = DummyPage()
    help_layer = system_help.mount(page, screen=lambda: screen, user="clerk", role="Employee", is_dark=False,
                                   send_feedback=lambda payload: (sent.append(payload) if sent is not None else None) or (True, {}))
    return page, help_layer


def test_f1_opens_help_for_the_open_screen_and_esc_closes_it():
    page, help_layer = mount("Quasi-Judicial Documents")
    drawer = help_layer["layer"].controls[0]
    assert not drawer.visible

    help_layer["keys"](Key("F1"))
    assert drawer.visible and drawer.opacity == 1 and drawer.scale.scale == 1  # at the open end of its animation
    shown = texts(help_layer["layer"])
    assert "Help for Quasi-Judicial Documents" in shown and "Quasi-Judicial Documents" in shown
    assert "Show me how this screen works" in shown

    help_layer["keys"](Key("Escape"))
    assert drawer.opacity == 0 and drawer.scale.scale < 1  # fading out; hidden once the animation ends
    help_layer["keys"](Key("/", ctrl=True))
    assert drawer.visible and drawer.opacity == 1


def test_show_me_how_walks_the_screen_one_step_at_a_time():
    page, help_layer = mount("Documents")
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))

    # The tour covers the whole window (the page's overlay), not only the screen beside the sidebar.
    tour = lambda: next((item for item in page.overlay if getattr(item, "data", None) == "help-tour"), ft.Stack([]))
    steps = len(system_help.tour_for("Documents"))
    assert f"Step 1 of {steps}" in texts(tour())
    click(button(tour(), "Next"))
    assert f"Step 2 of {steps}" in texts(tour())
    click(button(tour(), "Back"))
    for _ in range(steps):
        click(button(tour(), "Done" if f"Step {steps} of {steps}" in texts(tour()) else "Next"))
    assert not any(getattr(item, "data", None) == "help-tour" for item in page.overlay)


def test_search_reads_an_article_inside_the_drawer():
    page, help_layer = mount()
    help_layer["keys"](Key("F1"))
    click(button(help_layer["layer"], "Search"))
    box = next(c for c in walk(help_layer["layer"]) if isinstance(c, ft.TextField))
    box.value = "archive"
    box.on_change(None)
    click(tappable(help_layer["layer"], "Archive, restore and delete"))
    assert "Archive takes a document out of the active list; it moves to Archived Documents." in texts(help_layer["layer"])


def test_whats_new_clears_its_dot_and_report_carries_where_you_are():
    sent = []
    page, help_layer = mount("Office Dashboard", sent)
    dot = help_layer["button"].controls[1]
    assert dot.visible
    help_layer["keys"](Key("F1"))
    click(button(help_layer["layer"], "What's new"))
    assert not dot.visible

    click(button(help_layer["layer"], "Report"))
    assert "Screen: Office Dashboard" in texts(help_layer["layer"])
    form = help_layer["layer"]
    next(c for c in walk(form) if isinstance(c, ft.TextField)).value = "Receive does nothing"
    click(next(c for c in walk(form) if isinstance(c, ft.FilledButton) and c.text == "Send feedback"))
    assert sent[0]["message"] == "Receive does nothing"
    assert sent[0]["screen"].startswith("Staff app · Office Dashboard · ")


def test_the_staff_shell_has_the_help_button_and_follows_the_screen():
    page = DummyPage()
    nav = [(ft.Icons.DESCRIPTION, "Documents", lambda: ft.Text("docs"), "Documents"),
           (ft.Icons.ARCHIVE, "Archived Documents", lambda: ft.Text("archive"), "Documents")]
    render_shell(page, "clerk", lambda: None, nav, ft.Text("docs"), account={"name": "clerk", "role": "Employee"},
                 system_help={"send_feedback": lambda payload: (True, {})})
    root = page.controls[0]
    assert any(isinstance(c, ft.IconButton) and c.tooltip == "Help (F1)" for c in walk(root))
    page.on_keyboard_event(Key("F1"))
    assert "Help for Documents" in texts(root)

    # No help drawer where the shell is drawn without it (the SB Member app).
    other = DummyPage()
    render_shell(other, "member", lambda: None, nav, ft.Text("docs"), account={"name": "member", "role": "SB Member"})
    assert not any(isinstance(c, ft.IconButton) and c.tooltip == "Help (F1)" for c in walk(other.controls[0]))


def test_each_screen_has_its_own_tour_naming_its_features():
    for screen in ("Dashboard", "Office Dashboard", "QR Tracking", "Archived Documents", "Quasi-Judicial Documents",
                   "Documents for SB Members", "Members & Committees", "Sessions", "Users & Roles", "Audit Logs",
                   "Analytics", "Settings", "Feedback"):
        assert system_help.tour_for(screen) != system_help.TOURS["default"], screen
    # Letter Requests have no legislative stages, so their tour doesn't offer a Stage filter.
    filters = lambda screen: next(text for _, title, text in system_help.tour_for(screen) if title == "Filters")
    assert "Stage" in filters("Ordinances")
    assert "Stage" not in filters("Letter Requests")


def test_the_documents_tour_has_a_step_for_each_control():
    titles = [title for _, title, _ in system_help.tour_for("Documents")]
    for control in ("Register document", "Multiple registration", "Print list", "Count tiles", "Search", "Filters",
                    "Clear filters", "Several at once", "Open one", "More pages"):
        assert control in titles


def test_tour_scrolls_to_and_spotlights_the_section_it_talks_about():
    page = DummyPage()
    docs = ft.Container(ft.Text("docs"), data="tour-documents")
    users = ft.Container(ft.Text("users"), data="tour-users")
    sidebar = ft.Text("sidebar")
    scroller = ft.Column([ft.Text("banner"), docs, users])
    page.controls = [ft.Row([sidebar, scroller])]
    scrolled = []
    scroller.scroll_to = lambda **kw: scrolled.append(kw["key"])
    help_layer = system_help.mount(page, screen=lambda: "Dashboard", user="u", role="r", is_dark=False,
                                   send_feedback=None, scroller=scroller)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")

    # The section sits in a glowing box with a new key for this step; the tour scrolls to that box.
    box = scroller.controls[1]
    assert box.content is docs and box.border is not None and scrolled == [box.key] and box.key.startswith("tour-step-")
    assert sidebar.opacity == 0.15 and users.opacity == 0.15
    click(button(tour(), "Next"))
    assert scroller.controls[1] is docs and docs.opacity == 0.15  # back in place, faded
    box = scroller.controls[2]
    assert box.content is users and box.border is not None and scrolled[-1] == box.key

    help_layer["keys"](Key("Escape"))  # ends the tour: the screen is back as it was
    assert scroller.controls == [scroller.controls[0], docs, users] and docs.key is None and users.key is None
    assert sidebar.opacity in (None, 1) and users.opacity in (None, 1)


def test_every_tour_step_points_at_a_section():
    screens = [*system_help.TOURS, *system_help.DOCUMENT_LISTS, *system_help.ARCHIVED_LISTS]
    for screen in screens:
        assert len(system_help.targets_for(screen)) == len(system_help.tour_for(screen)), screen


def test_the_office_dashboard_tour_follows_whether_an_office_is_open():
    page = DummyPage()
    offices = ft.Column([ft.Container(ft.Text("o1"), data="tour-offices-first")], data="tour-offices-list")
    page.controls = [ft.Column([offices])]
    help_layer = system_help.mount(page, screen=lambda: "Office Dashboard", user="u", role="r", is_dark=False, send_feedback=None)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    assert "Every office" in texts(tour()) and "Step 1 of 3" in texts(tour())
    help_layer["keys"](Key("Escape"))

    page.controls = [ft.Column([ft.ResponsiveRow([], data="tour-office-kpis")])]  # an office is open
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    assert "Today's numbers" in texts(tour()) and "Step 1 of 4" in texts(tour())


def test_the_details_step_shows_only_what_the_users_permissions_allow():
    text = lambda screen, *allowed: next(t for _, title, t in system_help.tour_for(screen, lambda p: p in allowed) if title == "In its details")
    viewer = text("Documents")
    assert "Where it is now" in viewer
    assert not any(word in viewer for word in ("Preview", "Edit", "Archive", "Make public", "Change stage"))
    editor = text("Documents", "edit_documents", "download_documents", "archive_documents")
    assert all(word in editor for word in ("Preview or Download its PDF", "Edit", "Replace file", "Archive"))
    assert "Make public" not in editor and "Print" not in editor
    archived = text("Archived Documents", "restore_documents", "delete_documents")
    assert "Restore" in archived and "Delete permanently" in archived and "Edit" not in archived
    assert "Restore" not in text("Archived Documents")
    assert [title for _, title, _ in system_help.tour_for("Documents")][-2:] == ["In its details", "More pages"]


def test_the_details_step_opens_the_highlighted_documents_details_under_the_card():
    page, surface, opened = DummyPage(), {"dialog": None}, []

    def open_row(_):  # what the app does on a row click: fill the details dialog it is given
        dialog = surface["dialog"] or ft.AlertDialog()
        opened.append(dialog)
        dialog.content, dialog.open = ft.Text("ORD-000014 details"), True

    row = ft.Container(ft.Row([ft.Checkbox(), ft.Container(ft.Text("ORD-000014"), on_click=open_row)]), data="tour-doc-first")
    page.controls = [ft.Column([ft.Column([row], data="tour-doc-rows")])]
    help_layer = system_help.mount(page, screen=lambda: "Documents", user="u", role="r", is_dark=False,
                                   send_feedback=None, details_surface=surface)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    titles = [title for _, title, _ in system_help.tour_for("Documents")]
    for _ in range(titles.index(system_help.DETAILS_STEP)):
        click(button(tour(), "Next"))

    stage = opened[-1]
    assert isinstance(stage, system_help.DetailsStage) and stage.visible and surface["dialog"] is None
    assert tour().controls.index(stage) == 0 and "ORD-000014 details" in texts(tour())  # under the card and click guard
    click(button(tour(), "Next"))
    assert not stage.visible


def test_document_details_can_fill_the_tours_stand_in():
    from frontend.admin.document_details import open_document_details
    stage = system_help.DetailsStage(visible=False)
    payload = {"document": {"id": 7, "tracking_number": "RES-000002", "title": "A resolution", "attachments": []},
               "location": {}, "events": [], "can": {}}
    open_document_details(DummyPage(), stage, lambda *a, **k: payload, 7, normalize=dict)
    assert stage.visible and "A resolution" in texts(stage)


def run_details_tour(**permissions):
    """Tours the Documents screen up to its details, opened with these permissions; returns (page, tour, titles seen)."""
    from frontend.admin.document_details import open_document_details
    page, surface = DummyPage(), {"dialog": None}
    payload = {"document": {"id": 7, "tracking_number": "ORD-000014", "title": "An ordinance", "is_public": False,
                            "attachments": [{"id": 1, "original_filename": "a.pdf", "mime_type": "application/pdf"}]},
               "location": {"state": "held", "office": "O1"}, "events": [], "can": {}}
    handlers = dict(preview=print, download=print, print_document=print, open_edit=print, replace_file=print, archive=print)
    open_row = lambda _: open_document_details(page, surface["dialog"] or ft.AlertDialog(), lambda *a, **k: payload, 7,
                                               normalize=dict, **permissions, **handlers)
    row = ft.Container(ft.Row([ft.Checkbox(), ft.Container(ft.Text("ORD-000014"), on_click=open_row)]), data="tour-doc-first")
    page.controls = [ft.Column([ft.Column([row], data="tour-doc-rows")])]
    help_layer = system_help.mount(page, screen=lambda: "Documents", user="u", role="r", is_dark=False,
                                   send_feedback=None, details_surface=surface)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    seen = []
    while any(getattr(c, "text", None) == "Next" for c in walk(tour())):
        shown = texts(tour())
        seen.append(shown[next(i for i, v in enumerate(shown) if v.startswith("Step ")) + 1])  # the title follows "Step n of m"
        click(button(tour(), "Next"))
    return page, tour, seen


def test_the_details_step_grows_into_a_few_grouped_steps_naming_only_this_users_buttons():
    page, tour, everything = run_details_tour(can_edit=True, can_download=True, can_print=True, can_change_visibility=True)
    after = everything[everything.index(system_help.DETAILS_STEP) + 1:]
    assert after == ["Where it is", "What you can do", "About it", "Trail"]

    _, _, viewer = run_details_tour()  # no permissions: only Archive, which the list passes in, and the reading parts
    assert viewer[viewer.index(system_help.DETAILS_STEP) + 1:] == ["Where it is", "What you can do", "About it", "Trail"]


def test_what_you_can_do_lists_only_the_buttons_in_the_details():
    tags = {"tour-det-where", "tour-det-actions", "tour-det:Preview", "tour-det:Download", "tour-det:Archive", "tour-det-about"}
    text = dict((title, text) for title, text, _ in system_help.details_parts(tags))["What you can do"]
    assert text == "Preview opens its PDF; Download saves its file.\nArchive takes it out of the active list."
    titles = [title for title, _, _ in system_help.details_parts({"tour-det-where", "tour-det-about"})]
    assert titles == ["Where it is", "About it"]  # no buttons, no stage, no trail: no steps for them


def test_a_part_of_the_details_is_spotlit_inside_them_and_they_close_after():
    page, tour, _ = run_details_tour(can_download=True)
    stage = tour().controls[0]
    assert not stage.visible  # the last step (More pages) is past the details


def audit_view(page, export=print):
    from frontend.admin.audit_logs import build_audit_logs_view
    table = ft.DataTable(columns=[ft.DataColumn(ft.Text("Date & Time"))], rows=[])
    fields = [ft.TextField(label="Search"), *[ft.Dropdown(label=name) for name in ("Date Range", "User", "Module", "Action", "Status")]]
    return build_audit_logs_view(page, table, lambda: None, summary_cards=ft.ResponsiveRow([]), filter_fields=fields,
                                 apply_filters=lambda: None, clear_filters=lambda: None, export=export,
                                 pagination_bar=ft.Row([ft.Text("Showing 1–10 of 42 audit logs")]))


def tour_audit_logs(can=None, export=print):
    """Walks the Audit Logs tour over the real screen; returns [(title, the tag the step spotlit)]."""
    page = DummyPage()
    view = audit_view(page, export)
    return view, walk_tour(page, view, "Audit Logs", can)


def walk_tour(page, view, screen, can=None):
    """Walks `screen`'s tour over `view`; returns [(title, the tag the step spotlit)]. A step whose section
    is missing lights up the whole screen, "tour-screen"."""
    page.controls = [ft.Row([ft.Text("sidebar"), ft.Column([view], data="tour-screen")])]
    help_layer = system_help.mount(page, screen=lambda: screen, user="u", role="r", is_dark=False, send_feedback=None, can=can)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    seen = []
    while True:
        lit = next(c for c in walk(page.controls[0]) if str(getattr(c, "key", None) or "").startswith("tour-step-"))
        shown = texts(tour())
        seen.append((shown[next(i for i, v in enumerate(shown) if v.startswith("Step ")) + 1], lit.content.data))
        if any(getattr(c, "text", None) == "Done" for c in walk(tour())):
            return seen
        click(button(tour(), "Next"))


def test_the_audit_logs_tour_spotlights_each_group_of_controls_in_turn():
    _, seen = tour_audit_logs()
    assert seen == [("The counts", "tour-audit-counts"), ("Find an entry", "tour-audit-filters"),
                    ("Read an entry", "tour-audit-results"), ("More pages", "tour-audit-pages"),
                    ("Export and Refresh", "tour-audit-top")]
    # Between them the steps name every control on the screen.
    words = " ".join(text for _, _, text in system_help.tour_for("Audit Logs"))
    for control in ("Total Activities", "Today", "This Week", "This Month", "Failed Actions", "Search", "Date Range", "User",
                    "Module", "Action", "Status", "Apply", "Clear", "Click a row", "Showing", "Export", "Refresh"):
        assert control in words, control


def test_without_the_export_permission_there_is_no_export_button_or_step():
    view, seen = tour_audit_logs(can=lambda permission: permission != "export_audit_logs", export=None)
    assert not any(getattr(c, "text", None) == "Export" for c in walk(view))
    assert seen[-1] == ("Refresh", "tour-audit-top")
    assert "Export" not in " ".join(text for _, _, text in system_help.tour_for("Audit Logs", lambda p: p != "export_audit_logs"))


def test_audit_logs_help_is_its_own_few_short_articles():
    titles = [article["title"] for article in system_help.articles_for("Audit Logs")]
    assert titles == ["Read the audit log", "Find an entry in the audit log", "Export the audit log"]
    assert all(len(article["steps"]) <= 3 for article in system_help.articles_for("Audit Logs"))


def test_the_super_administrators_settings_tour_spotlights_each_group_of_cards():
    from frontend.admin.settings import build_super_admin_settings_view
    from tests.test_settings_pages import PROFILE, FakeApi
    page = DummyPage()
    view = build_super_admin_settings_view(page, api=FakeApi(), profile={**PROFILE, "role": "Super Administrator"},
                                           change_password=print, edit_profile=print, two_step=ft.Text("Two-step login"),
                                           open_page=print, pages={"Users & Roles", "Audit Logs"})
    assert walk_tour(page, view, "Settings") == [
        ("Your profile", "tour-settings-my-profile"), ("Security", "tour-settings-password-&-sign-in"),
        ("Preferences", "tour-settings-preferences"), ("Administration", "tour-settings-administration"),
        ("System Configuration", "tour-settings-system-configuration"), ("Document Retention", "tour-settings-document-retention"),
        ("About", "tour-settings-about-this-system")]
    words = " ".join(text for _, _, text in system_help.tour_for("Settings"))
    for control in ("Upload new photo", "Remove", "Edit profile", "Verify with Google", "Check again", "Change password",
                    "Two-step login", "Sign out of all other devices", "Login History", "Appearance", "Default Landing Page",
                    "Records per Page", "Guided Tours", "Restore defaults", "Night mode", "Copy link", "Open QR image",
                    "Users & Roles", "Active Sessions", "Audit Logs", "Announcements", "Open", "Organization Name", "System Name",
                    "Maintenance Mode", "Public Portal Enabled", "Session Timeout", "Max Upload Size", "Save system settings",
                    "Keep for", "Unit", "Permanent", "Save retention periods", "System Information",
                    "Open user manual", "Privacy notice", "Terms of use"):
        assert control in words, control


def test_an_employees_settings_get_their_own_short_tour():
    from frontend.admin.settings import build_employee_settings_view
    from tests.test_settings_pages import PROFILE, FakeApi
    page = DummyPage()
    view = build_employee_settings_view(page, api=FakeApi(), profile=dict(PROFILE), change_password=print, edit_profile=print)
    assert walk_tour(page, view, "Settings") == [
        ("Your profile", "tour-settings-my-profile"), ("Security", "tour-settings-password-&-sign-in"),
        ("Preferences", "tour-settings-preferences"), ("About", "tour-settings-about-this-system")]
    words = " ".join(text for _, _, text in system_help.tour_for(system_help.EMPLOYEE_SETTINGS))
    assert "System Configuration" not in words and "Login History" in words and "Night mode" in words


def test_settings_help_is_a_few_short_articles():
    titles = [article["title"] for article in system_help.articles_for("Settings")]
    assert titles[:3] == ["Change your profile, picture and password", "Share the system's link",
                          "Configure the system (Super Administrators)"]
    assert all(len(article["steps"]) <= 3 for article in system_help.articles_for("Settings"))


def users_roles_screen():
    """The Users & Roles screen as the app builds it: one user, one office."""
    from frontend.admin.users_roles import build_offices_table, build_users_roles_table, build_users_roles_view
    page = DummyPage()
    pick = lambda: ft.Dropdown(options=[ft.dropdown.Option("All")], value="All")
    users = [{"full_name": "Ana Cruz", "username": "ana", "role": "Employee", "status": "Active"}]
    table = ft.Container(content=build_users_roles_table(users, print, print, print, print))
    offices = ft.Container(content=build_offices_table([{"name": "SB Office", "office_code": "SB", "is_active": True}], print, print))
    view = build_users_roles_view(users, ft.TextField(), pick(), pick(), pick(), pick(), print, print, print, print, print, page,
                                  lambda content, **_: ft.Container(content=content), table, ft.Container(),
                                  offices_data=[], office_table_holder=offices)
    scroller = ft.Column([view], scroll=ft.ScrollMode.AUTO)
    page.controls = [ft.Row([ft.Text("sidebar"), scroller])]
    return page, scroller


def test_the_users_and_roles_tour_starts_with_create_user_and_spotlights_each_part():
    assert [title for _, title, _ in system_help.tour_for("Users & Roles")] == ["Create User", "User Accounts", "User actions", "Offices"]
    page, scroller = users_roles_screen()
    scrolled = []
    scroller.scroll_to = lambda **kw: scrolled.append(kw["key"])
    help_layer = system_help.mount(page, screen=lambda: "Users & Roles", user="u", role="r", is_dark=False,
                                   send_feedback=None, scroller=scroller)
    help_layer["keys"](Key("F1"))
    click(tappable(help_layer["layer"], "Show me how this screen works"))
    tour = lambda: next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")
    # The tour's own walk, which also looks inside table cells.
    lit = lambda: next(c for c in system_help.walk(page.controls[0]) if str(getattr(c, "key", "")).startswith("tour-step-"))

    assert lit().content.text == "Create User"
    click(button(tour(), "Next"))
    assert lit().content.data == "tour-users-accounts"
    click(button(tour(), "Next"))
    # The first user's ⋮, inside the table, not the whole card.
    assert isinstance(lit().content, ft.PopupMenuButton) and lit().content.tooltip == "User actions"
    assert scrolled[-1] == lit().key
    click(button(tour(), "Next"))
    # The whole Office Management card, which the screen scrolls down to.
    assert lit().content.data == "tour-users-offices" and "Office Management" in texts(lit())
    assert scrolled[-1] == lit().key
    help_layer["keys"](Key("Escape"))


def test_the_create_user_form_has_its_own_help_for_each_section():
    from frontend.admin.app import CREATE_USER_HELP
    from frontend.admin.registration import _section
    from frontend.admin.tracking_ui import TrackingWidgets
    widgets = TrackingWidgets(DummyPage())
    sections = {_section(widgets, ft.Icons.PERSON, title, []).data for title in ("Account details", "Password", "Role and access")}
    # Every section of the form has a step named like it, so its Show me how lights each one up.
    assert sections <= {f"section:{title}" for title, _ in CREATE_USER_HELP}


def test_a_step_about_the_bottom_of_the_screen_puts_its_card_at_the_top():
    # The screen scrolls such a section to its bottom edge; a bottom-right card would cover it (Announcements' Save).
    A = ft.alignment
    assert system_help.card_corner(A.bottom_center) == A.top_right
    assert system_help.card_corner(A.center) == A.bottom_right and system_help.card_corner(A.top_center) == A.bottom_right
    where = {title: where for where, title, _ in system_help.tour_for("Announcements")}
    assert system_help.card_corner(where["Edit the list"]) == system_help.card_corner(where["Save"]) == A.top_right
