import flet as ft

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
from frontend.admin.documents import DROPDOWN_EVENT
from frontend.admin.public_submissions import build_public_submissions_view
from frontend.frontend_public import submissions
from frontend.frontend_public.public_portal import build_public_portal
from tests.test_account_menu_ui import DummyPage, click, clickable, walk

ITEM = {
    "reference": "CMP-000007", "kind": "Complaint", "subject": "Streetlight", "details": "The streetlight is out.",
    "submitted_at": "2026-12-09T06:00:00+00:00", "viewed_at": "2026-12-09T07:00:00+00:00", "received_at": None,
    "tracking_url": "https://sb.example/track/abc", "token": "abc",
}


def texts(control):
    return [str(getattr(c, "value", "")) for c in walk(control) if isinstance(c, ft.Text)]


def test_the_form_asks_for_name_contact_and_a_file_and_the_document_kind_needs_a_title():
    page = DummyPage()

    complaint = texts(build_public_portal(page, view="submit"))
    document = texts(build_public_portal(page, view="submit", kind="Document"))

    assert {"Full name *", "Email or phone number *", "Complaint details *", "Attachment (PDF, JPG or PNG)"} <= set(complaint)
    assert {"Document title *", "Attachment (PDF, JPG or PNG) *"} <= set(document)
    assert len([item for item in page.overlay if getattr(item, "data", None) == "public-picker"]) == 1


def test_the_tracking_page_shows_the_steps_and_never_asks_the_backend_for_more(monkeypatch):
    calls = []
    monkeypatch.setattr(submissions, "call", lambda page, method, path, **kw: calls.append(path) or (True, ITEM))
    page = DummyPage()
    page.data = {"just_sent": "abc"}

    shown = texts(build_public_portal(page, view="track", token="abc"))

    assert calls == ["/public/submissions/track/abc"]
    assert "Sent! Your reference number is CMP-000007." in shown
    assert "The streetlight is out." in shown and "Not yet" in shown  # viewed, not yet received
    assert any(text.startswith("A staff member has opened it.") for text in shown)
    assert "https://sb.example/track/abc" in shown


def test_without_a_link_the_tracking_page_offers_a_qr_picture_or_the_reference_number():
    shown = texts(build_public_portal(DummyPage(), view="track"))
    assert {"Upload your saved QR", "Use your reference number"} <= set(shown)


def test_staff_see_new_submissions_and_opening_one_marks_it_viewed():
    calls = []

    def api(method, path, **kwargs):
        calls.append((method, path))
        if method == "GET":
            return {"items": [{**ITEM, "id": 3, "name": "Juan", "contact": "0917", "viewed_at": None, "has_file": False}]}
        return {}

    view = build_public_submissions_view(DummyPage(), api, lambda content, **_: ft.Container(content))
    assert "New" in texts(view)
    row = next(c for c in walk(view) if isinstance(c, ft.Container) and clickable(c) and "Streetlight" in texts(c)
               and not any(isinstance(x, ft.Container) and x is not c and clickable(x) for x in walk(c)))  # the submission's row
    click(row)

    assert ("POST", "/public-submissions/3/view") in calls
    assert "Mark received" in [getattr(c, "text", None) for c in walk(view)]  # its details open under it


def test_staff_filter_submissions_by_type_status_year_and_search():
    items = [
        {**ITEM, "id": 1, "name": "Juan", "contact": "0917", "has_file": False},
        {**ITEM, "id": 2, "reference": "DOC-000002", "kind": "Document", "subject": "Barangay letter", "name": "Ana",
         "contact": "0918", "submitted_at": "2025-03-01T00:00:00+00:00", "viewed_at": None, "has_file": True},
    ]
    view = build_public_submissions_view(DummyPage(), lambda method, path, **_: {"items": items}, lambda content, **_: ft.Container(content))
    dropdowns = {c.data: c for c in walk(view) if isinstance(c, ft.Dropdown)}
    search = next(c for c in walk(view) if isinstance(c, ft.TextField))

    def pick(name, value):
        dropdowns[name].value = value
        getattr(dropdowns[name], DROPDOWN_EVENT)(None)

    def shown():
        return [t for t in texts(view) if t in ("Streetlight", "Barangay letter")]

    assert shown() == ["Streetlight", "Barangay letter"]  # newest first
    pick("Type", "Document")
    assert shown() == ["Barangay letter"]
    pick("Type", "All")
    pick("Status", "Viewed")
    assert shown() == ["Streetlight"]
    pick("Status", "All")
    pick("From year", "2026")
    assert shown() == ["Streetlight"]
    pick("From year", "All")
    search.value = "ana"
    search.on_change(None)
    assert shown() == ["Barangay letter"]
    search.value = ""
    tile = next(c for c in walk(view) if isinstance(c, ft.Container) and c.tooltip == "Show only: new")
    click(tile)  # a count tile filters by its status, like on Documents
    assert dropdowns["Status"].value == "New" and shown() == ["Barangay letter"]


def test_tracking_is_reached_from_the_complaint_page_not_the_top_bar():
    portal = build_public_portal(DummyPage(), view="submit")
    buttons = [getattr(c, "text", None) for c in walk(portal) if isinstance(c, ft.TextButton)]
    assert "Track your submission" in buttons
    top_bar = portal.controls[0]
    top_links = [getattr(c, "text", None) for c in walk(top_bar) if isinstance(c, ft.TextButton)]
    assert "File a Complaint" in top_links and "Help" in top_links and "Track Submission" not in top_links


def test_the_footers_link_only_to_help_and_feedback():
    from frontend.Frontend_Homepage.page import build_homepage_view

    for page_view in (build_homepage_view(DummyPage()), build_public_portal(DummyPage(), view="records")):
        footer = next(c for c in walk(page_view) if isinstance(c, ft.Container) and any(
            isinstance(x, ft.Text) and str(x.value).startswith("©") for x in walk(c)) and isinstance(c.content, ft.ResponsiveRow))
        assert [getattr(c, "text", None) for c in walk(footer) if isinstance(c, ft.TextButton)] == ["Help", "Send Feedback"]


def test_the_tracking_page_breadcrumb_sits_under_file_a_complaint():
    portal = build_public_portal(DummyPage(), view="track")
    crumbs = next(c for c in walk(portal) if isinstance(c, ft.Row) and any(isinstance(x, ft.Icon) and x.name == ft.Icons.CHEVRON_RIGHT for x in c.controls))
    labels = [getattr(x, "text", None) or getattr(x, "value", None) for x in crumbs.controls if not isinstance(x, ft.Icon)]
    assert labels == ["Home", "File a Complaint", "Track Complaint"]


def test_after_sending_the_tracking_page_is_drawn_once_by_its_address():
    page, drawn = DummyPage(), []
    page.route, page.go = "/", lambda route: setattr(page, "route", route)

    submissions.show_tracking(page, "abc", lambda *args, **kwargs: drawn.append(kwargs))
    assert page.route == "/track/abc" and drawn == []  # frontend/app.py draws it for the new address

    submissions.show_tracking(page, "abc", lambda *args, **kwargs: drawn.append(kwargs))
    assert drawn == [{"token": "abc"}]  # already there: nothing else would redraw it
