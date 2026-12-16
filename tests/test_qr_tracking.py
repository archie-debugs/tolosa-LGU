from datetime import datetime, timedelta, timezone
from urllib.parse import quote

from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine

models.Base.metadata.create_all(bind=engine)

OFFICE_PERMISSIONS = ["pass_office_documents", "view_office_documents", "scan_qr", "confirm_document_receipt",
                      "view_office_document_details", "view_office_history", "record_document_actions"]


def setup_offices():
    """Office A sends two documents to Office B: one is received and acted on, one is still on its way."""
    with SessionLocal() as db:
        for table in reversed(models.Base.metadata.sorted_tables):
            db.execute(table.delete())
        office_a = models.Office(name="Office A", office_code="OFFA")
        office_b = models.Office(name="Office B", office_code="OFFB")
        db.add_all([office_a, office_b])
        db.commit()
        users = [
            ("sender", "Employee", OFFICE_PERMISSIONS, office_a.id),
            ("receiver", "Employee", OFFICE_PERMISSIONS, office_b.id),
            ("monitor", "Employee", ["view_qr_tracking"], None),
            ("clerk", "Employee", ["view_documents"], None),
        ]
        db.add_all([
            models.User(username=name, hashed_password=get_password_hash("pw123"), role=role, permissions=str(perms),
                        office_id=office, status="Active", is_active=True)
            for name, role, perms, office in users
        ])
        docs = [
            models.Document(tracking_number=f"DOC-00000{index}", title=title, status="Approved", priority="Medium",
                            qr_token=f"qr-tracking-{index}", current_office="Office A", current_office_id=office_a.id, created_by="sender")
            for index, title in [(1, "Budget ordinance"), (2, "Road resolution")]
        ]
        db.add_all(docs)
        db.flush()
        db.add_all([models.Attachment(document_id=doc.id, original_filename="file.pdf", stored_path="missing.pdf", mime_type="application/pdf") for doc in docs])  # only documents with a file can be passed on
        db.commit()
        return {"A": office_a.id, "B": office_b.id, "received": docs[0].id, "pending": docs[1].id}


def headers_for(client, username):
    response = client.post("/auth/login", data={"username": username, "password": "pw123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def route_documents(client, ids):
    sender, receiver = headers_for(client, "sender"), headers_for(client, "receiver")
    for document_id in (ids["received"], ids["pending"]):
        response = client.post(f"/documents/{document_id}/handoffs", json={"receiving_office_id": ids["B"]}, headers=sender)
        assert response.status_code == 200, response.text
    assert client.post("/documents/qr/qr-tracking-1/receipt", json={}, headers=receiver).status_code == 200
    action = client.post("/documents/qr/qr-tracking-1/actions", json={"action_type": "Signed", "notes": "by the Vice Mayor"}, headers=receiver)
    assert action.status_code == 200, action.text
    # The second handoff was sent yesterday and nobody has received it.
    with SessionLocal() as db:
        db.query(models.DocumentHandoff).filter(models.DocumentHandoff.document_id == ids["pending"]).update(
            {"sent_at": datetime.now(timezone.utc) - timedelta(hours=30)}
        )
        db.commit()


def test_monitor_shows_todays_movement_and_documents_in_transit():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)

    response = client.get("/documents/qr/monitor", headers=headers_for(client, "monitor"))
    assert response.status_code == 200, response.text
    payload = response.json()

    assert payload["summary"] == {
        "active_documents": 2,
        "in_transit": 1,
        "overdue": 1,
        "sent_today": 1,
        "received_today": 1,
        "actions_today": 1,
        "scans_today": 0,
        "unrecognized_today": 0,
    }
    [waiting] = payload["in_transit"]
    assert (waiting["tracking_number"], waiting["from_office"], waiting["to_office"], waiting["overdue"]) == ("DOC-000002", "Office A", "Office B", True)
    assert waiting["hours_waiting"] >= 30

    activity = payload["recent_activity"]
    assert [event["type"] for event in activity[:3]] == ["action", "received", "sent"]
    assert activity[0]["detail"] == "Signed: by the Vice Mayor"
    assert activity[-1] == {**activity[-1], "type": "sent", "tracking_number": "DOC-000002"}
    assert [event["at"] for event in activity] == sorted((event["at"] for event in activity), reverse=True)


def test_trail_shows_where_a_document_is_and_its_route_and_counts_as_a_scan():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)
    monitor = headers_for(client, "monitor")

    received = client.get("/documents/qr/DOC-000001/trail", headers=monitor)
    assert received.status_code == 200, received.text
    trail = received.json()
    assert trail["document"]["title"] == "Budget ordinance"
    assert trail["location"]["state"] == "held"
    assert trail["location"]["office"] == "Office B"
    assert [event["type"] for event in trail["events"]] == ["action", "received", "sent", "registered"]

    pending = client.get("/documents/qr/qr-tracking-2/trail", headers=monitor).json()
    assert pending["location"] == {**pending["location"], "state": "in_transit", "office": "Office A", "to_office": "Office B"}

    assert client.get("/documents/qr/NOT-A-CODE/trail", headers=monitor).status_code == 404
    unknown_link = quote("https://sb.example/qr/NOT-A-CODE", safe="")
    assert client.get(f"/documents/qr/{unknown_link}/trail", headers=monitor).status_code == 404

    # Only QR codes count: the typed DOC-000001 and the typed NOT-A-CODE are lookups, not scans.
    summary = client.get("/documents/qr/monitor", headers=monitor).json()["summary"]
    assert (summary["scans_today"], summary["unrecognized_today"]) == (1, 1)
    feed = client.get("/documents/qr/monitor", headers=monitor).json()["recent_activity"]
    assert feed[0]["type"] == "unrecognized"
    assert feed[1] == {**feed[1], "type": "scan", "tracking_number": "DOC-000002"}


def test_qr_tracking_needs_its_permission():
    setup_offices()
    client = TestClient(main.app)
    clerk = headers_for(client, "clerk")
    assert client.get("/documents/qr/monitor", headers=clerk).status_code == 403
    assert client.get("/documents/qr/DOC-000001/trail", headers=clerk).status_code == 403


def test_the_office_holding_a_document_opens_it_by_scanning_but_an_office_it_left_does_not():
    ids = setup_offices()
    client = TestClient(main.app)
    sender = headers_for(client, "sender")
    # Office A registered both and holds them: scanning opens them so A can pass them on.
    held = client.get("/documents/qr/qr-tracking-2/office", headers=sender)
    assert held.status_code == 200, held.text
    assert held.json()["handoff_status"] is None
    route_documents(client, ids)
    # Sent to Office B and not received yet: A no longer holds it.
    gone = client.get("/documents/qr/qr-tracking-2/office", headers=sender)
    assert gone.status_code == 403 and "not pending receipt at your office" in gone.json()["detail"]


def test_scans_today_counts_staff_scanning_labels_but_not_picking_from_a_list():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)
    receiver, monitor = headers_for(client, "receiver"), headers_for(client, "monitor")
    client.get("/documents/qr/qr-tracking-2/office", headers=receiver)       # a label scanned with a phone
    client.get("/documents/qr/no-such-code/office", headers=receiver)        # a label that isn't ours
    client.get("/documents/qr/DOC-000002/trail?scan=false", headers=monitor)  # picked from the in-transit list

    payload = client.get("/documents/qr/monitor", headers=monitor).json()
    assert (payload["summary"]["scans_today"], payload["summary"]["unrecognized_today"]) == (1, 1)
    scans = [event for event in payload["recent_activity"] if event["type"] in ("scan", "unrecognized")]
    assert [(event["type"], event["tracking_number"]) for event in scans] == [("unrecognized", None), ("scan", "DOC-000002")]


def test_registered_names_the_office_that_registered_it_after_it_moves():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)  # registered with no originating office, then received by Office B
    trail = client.get("/documents/qr/DOC-000001/trail", headers=headers_for(client, "monitor")).json()
    assert trail["events"][-1] == {**trail["events"][-1], "type": "registered", "office": "Office A"}


def test_qr_labels_carry_the_current_link_not_an_old_stored_one(monkeypatch):
    import Backends.backend.routes.documents as documents

    setup_offices()
    with SessionLocal() as db:
        doc = db.query(models.Document).filter(models.Document.qr_token == "qr-tracking-1").one()
        doc.qr_code_value = "http://192.168.1.5:8001/qr/qr-tracking-1"  # stored before the server moved
        db.commit()
        encoded = []
        monkeypatch.setattr(documents.qrcode, "make", lambda value: encoded.append(value) or documents.qrcode.QRCode().make_image())
        monkeypatch.setenv("PUBLIC_BASE_URL", "https://new.example")
        documents._render_qr_label_pdf([doc])
    assert encoded == ["https://new.example/qr/qr-tracking-1"]


def test_tracking_the_same_code_again_within_minutes_is_one_scan():
    setup_offices()
    client = TestClient(main.app)
    monitor = headers_for(client, "monitor")
    for _ in range(3):
        assert client.get("/documents/qr/qr-tracking-1/trail", headers=monitor).status_code == 200
    payload = client.get("/documents/qr/monitor", headers=monitor).json()
    assert payload["summary"]["scans_today"] == 1
    assert [event["type"] for event in payload["recent_activity"]].count("scan") == 1

    # Ten minutes later it is a new scan.
    with SessionLocal() as db:
        db.query(models.AuditLog).filter(models.AuditLog.action == "QR_SCAN_SUCCESS").update(
            {"created_at": datetime.now(timezone.utc) - timedelta(minutes=10)})
        db.commit()
    client.get("/documents/qr/qr-tracking-1/trail", headers=monitor)
    assert client.get("/documents/qr/monitor", headers=monitor).json()["summary"]["scans_today"] == 2


def test_recent_activity_shows_10_20_or_30():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)
    monitor = headers_for(client, "monitor")
    with SessionLocal() as db:  # 25 scans by 25 people: none is a repeat
        db.add_all([models.AuditLog(actor=f"clerk{n}", action="QR_SCAN_SUCCESS", target_type="document",
                                    target_id=str(ids["received"]), details="scan") for n in range(25)])
        db.commit()
    feed = lambda query="": client.get(f"/documents/qr/monitor{query}", headers=monitor).json()["recent_activity"]
    total = len(feed("?limit=30"))
    assert total > 20, total  # enough activity for every choice to cut it
    assert len(feed()) == min(10, total) and len(feed("?limit=20")) == min(20, total)
    assert len(feed("?limit=500")) == min(10, total)  # only 10, 20 or 30


def test_the_screen_asks_for_the_chosen_number_of_recent_activities():
    import frontend.admin.app  # noqa: F401  (flet compatibility shims)
    import flet as ft
    from frontend.admin.qr_tracking import build_qr_tracking_view
    from tests.test_document_details_pass import DummyPage, walk

    asked = []
    view = build_qr_tracking_view(DummyPage(), lambda method, path, **_: asked.append(path) or {}, lambda content, **_: content)
    choice = next(c for c in walk(view) if isinstance(c, ft.Dropdown))
    assert [o.key for o in choice.options] == ["10", "20", "30"] and asked == ["/documents/qr/monitor?limit=10"]
    choice.value = "30"
    choice.on_change(None)
    assert asked[-1] == "/documents/qr/monitor?limit=30"


def test_each_today_card_lists_its_own_latest_items():
    ids = setup_offices()
    client = TestClient(main.app)
    route_documents(client, ids)
    client.get("/documents/qr/no-such-code/office", headers=headers_for(client, "receiver"))

    lists = client.get("/documents/qr/monitor", headers=headers_for(client, "monitor")).json()["card_lists"]

    # The other handoff was sent yesterday, so only today's shows under Sent today.
    assert [(e["type"], e["tracking_number"]) for e in lists["sent_today"]] == [("sent", "DOC-000001")]
    assert [(e["type"], e["tracking_number"]) for e in lists["received_today"]] == [("received", "DOC-000001")]
    assert [(e["type"], e["detail"]) for e in lists["actions_today"]] == [("action", "Signed: by the Vice Mayor")]
    assert [e["type"] for e in lists["scans_today"]] == ["unrecognized"]


def test_clicking_a_card_shows_only_its_list_and_clicking_it_again_goes_back_to_in_transit():
    import frontend.admin.app  # noqa: F401  (flet compatibility shims)
    import flet as ft
    from frontend.admin.qr_tracking import build_qr_tracking_view
    from tests.test_account_menu_ui import click
    from tests.test_document_details_pass import DummyPage, walk

    waiting = {"tracking_number": "DOC-1", "title": "Late one", "from_office": "A", "to_office": "B", "overdue": True}
    fresh = {"tracking_number": "DOC-2", "title": "Fresh one", "from_office": "A", "to_office": "B", "overdue": False}
    sent = {"type": "sent", "at": "2026-11-11T01:00:00+00:00", "tracking_number": "DOC-3", "title": "Sent one", "office": "A", "to_office": "B"}
    payload = {"summary": {"in_transit": 2, "overdue": 1, "sent_today": 1}, "in_transit": [waiting, fresh],
               "card_lists": {"sent_today": [sent], "received_today": []}, "recent_activity": []}
    view = build_qr_tracking_view(DummyPage(), lambda method, path, **_: payload, lambda content, **_: content)

    def texts():
        return [c.value for c in walk(view) if isinstance(c, ft.Text) and isinstance(c.value, str)]

    def card(title):
        return next(c for c in walk(view) if isinstance(c, ft.Container) and c.on_click and any(
            isinstance(t, ft.Text) and t.value == title for t in walk(c)))

    assert "In transit (2)" in texts() and "Late one" in texts() and "Fresh one" in texts()
    click(card("Overdue"))
    assert "Overdue (1)" in texts() and "Late one" in texts() and "Fresh one" not in texts()
    assert "Showing these" in texts()
    click(card("Sent today"))
    assert "Sent today (1)" in texts() and "DOC-3 · Sent one" in texts() and "Late one" not in texts()
    click(card("Received today"))
    assert "Received today (0)" in texts() and "Nothing has been received today." in texts()
    click(card("Received today"))  # clicked again: back to In transit
    assert "In transit (2)" in texts() and "Fresh one" in texts()


def test_the_cards_rise_while_hovered():
    import frontend.admin.app  # noqa: F401  (flet compatibility shims)
    import flet as ft
    from frontend.admin.qr_tracking import build_qr_tracking_view
    from tests.test_document_details_pass import DummyPage, walk

    view = build_qr_tracking_view(DummyPage(), lambda method, path, **_: {"summary": {}}, lambda content, **_: content)
    card = next(c for c in walk(view) if isinstance(c, ft.Container) and c.on_hover)
    card.update = lambda: None  # not on a real page
    handler = card.on_hover
    hover = handler if callable(handler) else lambda e: [fn(e) for fn in list(handler._EventHandler__handlers)]

    resting = card.shadow
    hover(type("E", (), {"data": "true"})())
    assert card.offset.y < 0 and card.shadow is not resting
    hover(type("E", (), {"data": "false"})())
    assert card.offset.y == 0 and card.shadow is resting


def test_every_qr_tracking_tour_step_points_at_something_on_the_screen():
    import frontend.admin.app  # noqa: F401  (flet compatibility shims)
    from frontend.admin import system_help
    from tests.test_document_details_pass import DummyPage
    from frontend.admin.qr_tracking import build_qr_tracking_view

    view = build_qr_tracking_view(DummyPage(), lambda method, path, **_: {"summary": {}}, lambda content, **_: content)
    tags = {getattr(c, "data", None) for c in system_help.walk(view)}
    steps = system_help.tour_for("QR Tracking")
    targets = system_help.TOUR_TARGETS["QR Tracking"]
    assert len(steps) == len(targets) and "In transit" in [title for _, title, _ in steps]
    assert set(targets) <= tags
