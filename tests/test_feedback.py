import io

import flet as ft
import pytest
from fastapi.testclient import TestClient
from PIL import Image

import Backends.backend.main as main
import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
from Backends.backend import models
from Backends.backend.database import engine
from Backends.backend.routes import public_submissions
from frontend.help_feedback import HELP, build_help_page, feedback_form
from tests.test_account_menu_ui import DummyPage, click, walk
from tests.test_public_submissions import upload
from tests.test_settings_pages import add_user, headers_for, reset_db

models.Base.metadata.create_all(bind=engine)


@pytest.fixture(autouse=True)
def fresh():
    reset_db()
    public_submissions._hits.clear()
    yield


def png():
    out = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(out, format="PNG")
    return out.getvalue()


def test_staff_members_and_visitors_send_feedback_and_only_the_super_admin_reads_it():
    add_user("admin", "Super Administrator", ["*"])
    add_user("clerk", "Employee", ["view_documents"])
    add_user("member", "SB Member", ["view_documents"])
    client = TestClient(main.app)
    admin = headers_for(client, "admin")

    assert client.post("/feedback", json={"kind": "Bug", "message": "Print is blank", "screen": "Staff app"},
                       headers=headers_for(client, "clerk")).status_code == 200
    assert client.post("/feedback", json={"kind": "Question", "message": "Where are sessions?"},
                       headers=headers_for(client, "member")).status_code == 200
    shot = upload(client, "screen.png", png(), purpose="feedback")
    public = client.post("/public/feedback", json={"kind": "Suggestion", "message": "Add Tagalog", "name": "Ana",
                                                   "contact": "0917", "tmp_name": shot})
    assert public.status_code == 200, public.text
    assert client.post("/feedback", json={"kind": "Bug", "message": "  "}, headers=admin).status_code == 400

    for user in ("clerk", "member"):
        assert client.get("/feedback", headers=headers_for(client, user)).status_code == 403
    items = client.get("/feedback", headers=admin).json()["items"]
    assert [(i["kind"], i["username"], i["role"], i["name"]) for i in items] == [
        ("Suggestion", None, None, "Ana"), ("Question", "member", "SB Member", None), ("Bug", "clerk", "Employee", None)]
    assert items[0]["has_screenshot"] and items[0]["status"] == "New"

    # New feedback is in the Super Admin's bell, and nobody else's.
    bell = client.get("/notifications", headers=admin).json()["items"]
    assert sum(item["kind"] == "feedback" for item in bell) == 3
    assert not any(item["kind"] == "feedback" for item in client.get("/notifications", headers=headers_for(client, "clerk")).json()["items"])

    link = client.post(f"/feedback/{items[0]['id']}/screenshot-token", headers=admin).json()["download_url"]
    assert client.get(link.split("8001", 1)[-1]).content == png()
    resolved = client.post(f"/feedback/{items[0]['id']}/status", json={"status": "Resolved"}, headers=admin).json()
    assert resolved["status"] == "Resolved" and resolved["handled_by"] == "admin"
    assert sum(item["kind"] == "feedback" for item in client.get("/notifications", headers=admin).json()["items"]) == 2


def test_a_screenshot_must_be_a_picture_and_visitors_are_rate_limited():
    client = TestClient(main.app)
    assert client.post("/public/submissions/upload-slot", json={"filename": "a.pdf", "purpose": "feedback"}).status_code == 400
    codes = [client.post("/public/feedback", json={"kind": "Bug", "message": "x"}).status_code
             for _ in range(public_submissions.LIMITS["feedback"] + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}


def texts(control):
    return [str(getattr(c, "value", "")) for c in walk(control) if isinstance(c, ft.Text)]


def test_each_audience_gets_its_own_help():
    for audience in ("staff", "member", "public"):
        shown = texts(build_help_page(DummyPage(), audience, lambda content, **_: ft.Container(content)))
        assert all(title in shown for title, _ in HELP[audience]["guides"])
        assert "Common questions" in shown and "Still need help?" in shown


def test_the_feedback_form_sends_kind_message_and_contact():
    sent = []
    form = feedback_form(DummyPage(), lambda payload: sent.append(payload) or (True, {}), screen="Public site", ask_contact=True)
    fields = [c for c in walk(form) if isinstance(c, ft.TextField)]
    next(c for c in walk(form) if isinstance(c, ft.Dropdown)).value = "Suggestion"
    fields[0].value, fields[1].value = "Add a dark mode", "Ana"
    click(next(c for c in walk(form) if isinstance(c, ft.FilledButton)))

    assert sent == [{"kind": "Suggestion", "message": "Add a dark mode", "screen": "Public site", "tmp_name": None, "name": "Ana", "contact": ""}]
    assert any(t.startswith("Thank you!") for t in texts(form))
