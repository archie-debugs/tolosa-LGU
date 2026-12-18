import frontend.admin.app  # noqa: F401  (Flet shims)
import flet as ft

from frontend.admin import login_view


class Storage(dict):
    def set(self, key, value):
        self[key] = value

    def remove(self, key):
        self.pop(key, None)


class Page:
    def __init__(self):
        self.client_storage = Storage()
        self.width = self.height = None


def test_remember_me_keeps_the_username_only_while_ticked():
    page = Page()
    assert login_view.remembered_username(page) == ""
    login_view.remember_username(page, True, "msantos")
    assert login_view.remembered_username(page) == "msantos"
    assert list(page.client_storage.values()) == ["msantos"]  # never the password
    login_view.remember_username(page, False, "msantos")
    assert login_view.remembered_username(page) == ""


def test_the_login_card_shows_the_checkbox_under_the_password():
    page = Page()
    page.width = 1280
    box = login_view.remember_me_box(True)
    field = lambda: login_view.login_field("x", ft.Icons.PERSON_OUTLINE)  # noqa: E731
    view = login_view.build_login_view(page, username_field=field(), password_field=field(), code_box=ft.Container(),
                                       error_text=ft.Text(""), on_login=None, on_back=None, remember_box=box)
    from frontend.admin.system_help import walk
    assert box in list(walk(view)) and box.label == "Remember me" and box.value is True


def test_the_login_card_scrolls_and_tightens_on_a_short_window_so_go_back_is_reachable():
    from frontend.admin.system_help import walk
    field = lambda: login_view.login_field("x", ft.Icons.PERSON_OUTLINE)  # noqa: E731
    for height, fields in ((1000, 62), (700, 54)):
        page = Page()
        page.width, page.height = 1280, height
        view = login_view.build_login_view(page, username_field=field(), password_field=field(), code_box=ft.Container(),
                                           error_text=ft.Text(""), on_login=None, on_back=None)
        controls = list(walk(view))
        go_back = next(c for c in controls if isinstance(c, ft.TextButton))
        scroller = next(c for c in controls if isinstance(c, ft.Column) and c.scroll == ft.ScrollMode.AUTO)
        assert go_back in list(walk(scroller))
        assert login_view.field_height(page) == fields
