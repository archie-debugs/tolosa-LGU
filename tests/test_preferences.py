import frontend.admin.app  # noqa: F401  (Flet shims)
import flet as ft

from frontend.admin import preferences, system_help
from frontend.admin.settings import build_employee_settings_view
from frontend.admin.system_help import click_handlers, walk
from tests.test_account_menu_ui import DummyPage
from tests.test_system_help import Key, texts

PROFILE = {"username": "ana", "full_name": "Ana Bautista", "email": "ana@example.com", "role": "Employee", "status": "Active"}


def test_preferences_default_and_ignore_unknown_choices():
    page = DummyPage()
    assert preferences.get(page, "records_per_page") == "10"
    preferences.remember(page, {"appearance": "Dark", "records_per_page": "7"})
    assert (preferences.get(page, "appearance"), preferences.get(page, "records_per_page")) == ("Dark", "10")
    assert preferences.apply_appearance(page) is True and page.theme_mode == ft.ThemeMode.DARK
    assert page.client_storage.get("sb_night_mode") is True
    page.platform_brightness = ft.Brightness.LIGHT
    preferences.remember(page, {"appearance": "System Default"})
    assert preferences.wants_dark(page) is False


def pill(view, label):
    return next(c for c in walk(view) if isinstance(c, ft.Container) and isinstance(c.content, ft.Text) and c.content.value == label
                and click_handlers(c))


def click(control):
    for handler in click_handlers(control):
        handler(None)


def test_a_pill_saves_the_choice_and_the_preview_follows():
    page, calls, reloads = DummyPage(), [], []

    def api(method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        return {**{k: preferences.get(page, k) for k in preferences.OPTIONS}, **(kwargs.get("json") or {})} if path == "/auth/me/preferences" else {}

    view = build_employee_settings_view(page, profile=PROFILE, change_password=lambda: None, api=api, reload=lambda: reloads.append(1))
    assert "Showing 1-10 of 240" in texts(view)
    click(pill(view, "50"))
    assert calls[-1] == ("PUT", "/auth/me/preferences", {"records_per_page": "50"})
    assert preferences.get(page, "records_per_page") == "50" and "Showing 1-50 of 240" in texts(view)
    assert not reloads
    click(pill(view, "Dark"))  # a new appearance redraws the whole workspace
    assert reloads == [1] and page.theme_mode == ft.ThemeMode.DARK


def test_turning_guided_tours_off_hides_show_me_how():
    page = DummyPage()
    preferences.remember(page, {"guided_tours": "Disable"})
    help_layer = system_help.mount(page, screen=lambda: "Documents", user="clerk", role="Employee", is_dark=False,
                                   send_feedback=lambda payload: (True, {}))
    help_layer["keys"](Key("F1"))
    shown = texts(help_layer["layer"])
    assert "Help for Documents" in shown and "Show me how this screen works" not in shown


def test_compact_table_density_shortens_list_rows_and_tables():
    from frontend.admin.tracking_ui import TrackingWidgets
    from frontend.admin.users_roles import build_users_roles_table
    page = DummyPage()
    row = lambda: TrackingWidgets(page).list_row([ft.Text("x")]).padding.top  # noqa: E731
    assert row() == 10
    preferences.remember(page, {"table_density": "Compact"})
    assert row() == 4
    noop = lambda _u: None  # noqa: E731
    table = lambda **kw: next(c for c in walk(build_users_roles_table([{"id": 1}], noop, noop, noop, noop, **kw))  # noqa: E731
                              if isinstance(c, ft.DataTable))
    assert table().data_row_min_height == 56 and table(compact=True).data_row_min_height == 38


def test_dates_and_times_follow_the_bound_users_formats():
    from datetime import datetime
    moment = datetime(2026, 12, 17, 14, 30)
    mine, theirs = DummyPage(), DummyPage()
    preferences.remember(mine, {"date_format": "DD/MM/YYYY", "time_format": "24-hour"})
    preferences.remember(theirs, {})
    show = preferences.bound(mine, lambda: preferences.when_text(moment))
    other = preferences.bound(theirs, lambda: preferences.when_text(moment))
    assert show() == "17/12/2026 14:30" and other() == "Dec 17, 2026 02:30 PM"
    assert preferences.bound(mine, lambda: preferences.date_text(moment, year=False))() == "17/12"


def test_the_preview_writes_the_chosen_date_and_time():
    page = DummyPage()
    preferences.remember(page, {"date_format": "YYYY-MM-DD", "time_format": "24-hour"})
    view = build_employee_settings_view(page, profile=PROFILE, change_password=lambda: None)
    assert "2026-12-17 14:30" in texts(view)


def test_font_size_scales_text_once_and_back():
    page = DummyPage()
    label, unsized, box = ft.Text("Title", size=20), ft.Text("Body"), ft.TextField(text_size=12)
    root = ft.Column([ft.Container(label), ft.Row([unsized, box])])
    preferences.remember(page, {"font_size": "Large"})
    preferences.scale_text(page, [root])
    preferences.scale_text(page, [root])  # a second pass changes nothing
    assert (label.size, unsized.size, box.text_size) == (24, 16.8, 14.4)
    preferences.remember(page, {"font_size": "Medium"})
    preferences.scale_text(page, [root])
    assert (label.size, box.text_size) == (20, 12) and unsized.size in (None, "")  # Flet reads a cleared size as ""


def test_a_bound_page_sizes_what_it_adds_and_updates():
    class Page(DummyPage):
        def __init__(self):
            super().__init__()
            self.sent = []
        def add(self, *controls):
            self.controls.extend(controls)
        def update(self, *controls):
            self.sent.append(controls)
    page = Page()
    preferences.remember(page, {"font_size": "Small"})
    preferences.bind(page)
    text = ft.Text("Hello", size=10)
    page.add(ft.Column([text]))
    assert text.size == 9
    later = ft.Text("Later", size=20)
    page.overlay.append(ft.AlertDialog(content=later))
    page.update()
    assert later.size == 18


def test_a_collapsed_sidebar_shows_icons_only_and_its_button_brings_the_names_back():
    from frontend.admin.admin_shell import render_shell, SIDEBAR_WIDTH, SLIM_SIDEBAR_WIDTH
    page = DummyPage(width=1400)
    preferences.remember(page, {"sidebar": "Collapsed"})
    nav = [(ft.Icons.DASHBOARD_OUTLINED, "Dashboard", lambda: ft.Text("home"), None),
           (ft.Icons.DESCRIPTION_OUTLINED, "Documents", lambda: ft.Text("docs"), "Documents")]
    render_shell(page, "ana", lambda *_: None, nav, ft.Text("home"))
    panel = next(c for c in walk(page.controls[0]) if getattr(c, "data", None) == "tour-menu")
    names = lambda: [c.value for c in walk(panel) if isinstance(c, ft.Text)]  # noqa: E731
    assert panel.width == SLIM_SIDEBAR_WIDTH and "Dashboard" not in names()
    toggle = next(c for c in walk(panel) if getattr(c, "data", None) == "sidebar-toggle")
    toggle.on_click(None)
    assert panel.width == SIDEBAR_WIDTH and "Dashboard" in names()


def test_tours_play_by_themselves_only_after_reset_and_once_per_screen():
    page = DummyPage()
    preferences.remember(page, {})
    saved = []
    help_layer = system_help.mount(page, screen=lambda: "Documents", user="clerk", role="Employee", is_dark=False,
                                   send_feedback=lambda payload: (True, {}), save_tours_seen=saved.append)
    help_layer["first_visit_tour"]()
    assert saved == []  # nobody gets a tour they did not ask for
    preferences.remember(page, {"tours_seen": ""})  # after Reset tutorials
    help_layer["first_visit_tour"]()
    assert saved == ["Documents"] and preferences.tours_seen(page) == {"Documents"}
    help_layer["first_visit_tour"]()  # already seen: no second tour
    assert saved == ["Documents"]

    sent = []
    view = build_employee_settings_view(page, profile=PROFILE, change_password=lambda: None,
                                        api=lambda method, path, **kw: sent.append(kw.get("json")) or {})
    reset = next(c for c in walk(view) if getattr(c, "data", None) == "reset-tours")
    reset.on_click(None)
    assert {"tours_seen": ""} in sent and preferences.tours_seen(page) == set()


def test_tours_do_not_play_by_themselves_when_turned_off():
    page = DummyPage()
    preferences.remember(page, {"guided_tours": "Disable", "tours_seen": ""})
    saved = []
    help_layer = system_help.mount(page, screen=lambda: "Documents", user="clerk", role="Employee", is_dark=False,
                                   send_feedback=lambda payload: (True, {}), save_tours_seen=saved.append)
    help_layer["first_visit_tour"]()
    assert saved == []
