"""The Member Workspace's help drawer (? or F1, with its own articles and tours) and its Settings page."""

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.SBmem_backend.main import app as sb_member_app
from frontend.admin import system_help
from tests.test_account_menu_ui import click, walk
from tests.test_session_revocation import sidebar_tile
from tests.test_system_help import Key, button, tappable, texts
from tests.test_todays_documents import DummyPage, add, headers_for, reset_db


def open_member_app(monkeypatch):
    """The member app as "member", with both backends answering; today has one document set."""
    import frontend.sb_member.app as sb_app

    ids = reset_db()
    main_client, sb_client = TestClient(main.app), TestClient(sb_member_app)
    assert add(main_client, headers_for("secretariat"), ids["Budget ordinance"], note="For first reading").status_code == 200

    def request(method, url, **kwargs):
        client, base = (main_client, sb_app.MAIN_BACKEND_URL) if url.startswith(sb_app.MAIN_BACKEND_URL) else (sb_client, sb_app.API_URL)
        return client.request(method, url.replace(base, ""), **{k: v for k, v in kwargs.items() if k in ("headers", "params", "json", "data")})

    monkeypatch.setattr(sb_app.requests, "request", request)
    # The tour scrolls the real screen to each step; there is no browser here to scroll.
    import flet as ft
    monkeypatch.setattr(ft.Column, "scroll_to", lambda self, **kwargs: None)
    page = DummyPage()
    token = headers_for("member")["Authorization"].split(" ", 1)[1]
    sb_app.main(page, session={"access_token": token, "username": "member", "permissions": ["view_documents"]})
    return page


def shell(page):
    return page.controls[0]


def tour(page):
    return next(item for item in page.overlay if getattr(item, "data", None) == "help-tour")


def walk_tour(page):
    """Starts "Show me how" on the open screen and walks it; returns [(title, the tag each step spotlit)]."""
    page.on_keyboard_event(Key("F1"))
    click(tappable(shell(page), "Show me how this screen works"))
    seen = []
    while True:
        lit = next((c for c in walk(shell(page)) if str(getattr(c, "key", None) or "").startswith("tour-step-")), None)
        shown = texts(tour(page))
        title = shown[next(i for i, v in enumerate(shown) if v.startswith("Step ")) + 1]
        seen.append((title, lit.content.data if lit is not None else None))
        if any(getattr(c, "text", None) == "Done" for c in walk(tour(page))):
            click(button(tour(page), "Done"))
            return seen
        click(button(tour(page), "Next"))


def test_the_help_drawer_gives_members_their_own_articles_and_report(monkeypatch):
    page = open_member_app(monkeypatch)
    assert any(getattr(c, "tooltip", None) == "Help (F1)" for c in walk(shell(page)))

    page.on_keyboard_event(Key("F1"))
    shown = texts(shell(page))
    assert "Help for Dashboard" in shown and "Your dashboard" in shown
    assert "Register a document" not in shown  # no staff articles

    click(button(shell(page), "What's new"))
    assert "Help drawer" in texts(shell(page)) and "Audit log export" not in texts(shell(page))
    click(button(shell(page), "Report"))
    assert "Screen: Dashboard" in texts(shell(page))


def test_each_member_screens_tour_spotlights_its_own_parts(monkeypatch):
    page = open_member_app(monkeypatch)
    assert walk_tour(page) == [("Your briefing", "tour-member-greeting"), ("Next session", "tour-member-next-session"),
                               ("Today's documents", "tour-member-today"), ("Coming up", "tour-member-upcoming")]

    click(sidebar_tile(page, "Today's Documents"))
    assert walk_tour(page) == [("Today's list", "tour-member-today-header"), ("Each document", "tour-member-today-list")]

    click(sidebar_tile(page, "Upcoming Documents"))
    assert walk_tour(page) == [("The coming days", "tour-member-upcoming-header"), ("Each day", "tour-member-upcoming-days")]

    click(sidebar_tile(page, "Settings"))
    assert walk_tour(page) == [("Your profile", "tour-settings-my-profile"), ("Security", "tour-settings-password-&-sign-in"),
                               ("Preferences", "tour-settings-preferences"), ("About", "tour-settings-about-this-system")]


def test_member_settings_have_only_what_a_member_can_use(monkeypatch):
    page = open_member_app(monkeypatch)
    click(sidebar_tile(page, "Settings"))
    tabs = [c for c in walk(shell(page)) if isinstance(getattr(c, "data", None), tuple) and c.data[:1] == ("tour-tab",)]
    assert [c.content.value for c in tabs] == ["Profile", "Security", "Preferences", "About"]
    for tab in tabs:  # every tab's cards, as the member opens them
        click(tab)
    everything = " ".join(texts(shell(page)))

    for wanted in ("Edit profile", "Position", "SB Member", "Change password", "Your Devices", "Login History",
                   "Font Size", "Appearance", "Sidebar Behavior", "Guided Tours", "Date Format", "Time Format",
                   "About This System"):
        assert wanted in everything, wanted
    assert any(getattr(c, "text", None) == "Open user manual" for c in walk(shell(page)))
    # Staff-only things: photo uploads (the documents service refuses members), two-step login, the bell's alerts,
    # staff pages in Preferences, release notes and the system's share link.
    for staff_only in ("Upload new photo", "Two-step login", "Sign-in alerts", "Default Landing Page", "Records per Page",
                       "Table Density", "Release notes", "Share the System", "Office"):
        assert staff_only not in everything, staff_only


def test_a_preference_a_member_picks_is_saved_to_their_account(monkeypatch):
    from Backends.backend import models
    from Backends.backend.database import SessionLocal

    page = open_member_app(monkeypatch)
    click(sidebar_tile(page, "Settings"))
    preferences_tab = next(c for c in walk(shell(page)) if isinstance(getattr(c, "data", None), tuple)
                           and c.data[:1] == ("tour-tab",) and c.content.value == "Preferences")
    click(preferences_tab)
    click(next(c for c in walk(shell(page)) if getattr(c, "tooltip", None) == "Use YYYY-MM-DD"))
    with SessionLocal() as db:
        saved = db.query(models.User).filter(models.User.username == "member").one().preferences
    assert '"date_format": "YYYY-MM-DD"' in saved


def test_every_member_tour_step_has_a_target_and_the_articles_stay_short():
    for screen, steps in system_help.MEMBER_TOURS.items():
        assert len(system_help.targets_for(screen, "member")) == len(steps), screen
    assert all(len(article["steps"]) <= 3 for article in system_help.MEMBER_ARTICLES)
    # Every member screen has articles of its own, not the first few as a fallback.
    for screen in ("Dashboard", "Today's Documents", "Upcoming Documents", "Sessions", "Settings", "Help"):
        assert any(screen in article["screens"] for article in system_help.MEMBER_ARTICLES), screen
    # The staff app's help is unchanged by the member audience.
    assert system_help.tour_for("Dashboard") != system_help.tour_for("Dashboard", audience="member")
