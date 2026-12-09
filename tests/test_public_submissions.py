import io
import os

import pytest
import qrcode
from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.database import SessionLocal, engine
from Backends.backend.routes import public_submissions
from tests.test_settings_pages import add_user, headers_for, reset_db

models.Base.metadata.create_all(bind=engine)

PDF = b"%PDF-1.4 a letter to the council"


@pytest.fixture(autouse=True)
def fresh():
    reset_db()
    public_submissions._hits.clear()
    yield


def send(client, **fields):
    body = {"kind": "Complaint", "name": "Juan Dela Cruz", "contact": "0917 123 4567", "subject": "Streetlight", "details": "The streetlight is out."}
    body.update(fields)
    return client.post("/public/submissions", json=body)


def upload(client, filename, content, purpose="public_submission"):
    slot = client.post("/public/submissions/upload-slot", json={"filename": filename, "purpose": purpose})
    assert slot.status_code == 200, slot.text
    url = slot.json()["upload_url"].split("8001", 1)[-1]  # the absolute address, sent to the test app
    put = client.put(url, content=content)
    assert put.status_code == 200, put.text
    return slot.json()["tmp_name"]


def test_a_complaint_gets_a_reference_and_a_private_tracking_link():
    client = TestClient(main.app)

    sent = send(client)

    assert sent.status_code == 200, sent.text
    body = sent.json()
    assert body["reference"].startswith("CMP-")
    assert body["tracking_url"].endswith(f"/track/{body['token']}")
    tracked = client.get(f"/public/submissions/track/{body['token']}").json()
    assert tracked["details"] == "The streetlight is out."
    assert tracked["viewed_at"] is None and tracked["received_at"] is None
    assert not {"name", "contact", "has_file", "original_filename"} & set(tracked)
    assert client.get("/public/submissions/track/not-a-real-token-at-all-xyz").status_code == 404


def test_the_reference_alone_shows_nothing_without_the_matching_contact():
    client = TestClient(main.app)
    reference = send(client).json()["reference"]

    assert client.post("/public/submissions/lookup", json={"reference": reference.lower(), "contact": "0917-123-4567"}).status_code == 200
    wrong = client.post("/public/submissions/lookup", json={"reference": reference, "contact": "0918 000 0000"})
    unknown = client.post("/public/submissions/lookup", json={"reference": "CMP-999999", "contact": "0917 123 4567"})
    assert wrong.status_code == unknown.status_code == 404
    assert wrong.json() == unknown.json()


def test_name_contact_and_details_are_required():
    client = TestClient(main.app)

    response = send(client, name=" ", contact="abc", details="")

    assert response.status_code == 400
    assert "full name" in response.json()["detail"] and "email address or a phone" in response.json()["detail"]
    assert "Describe your complaint" in response.json()["detail"]


def test_a_document_needs_a_file_and_staff_can_open_it():
    client = TestClient(main.app)
    assert send(client, kind="Document", subject="Request letter").status_code == 400

    sent = send(client, kind="Document", subject="Request letter", details="", tmp_name=upload(client, "letter.pdf", PDF))

    assert sent.status_code == 200, sent.text
    assert sent.json()["reference"].startswith("SUB-")
    add_user("clerk", "Employee", ["view_documents", "handle_public_submissions"])
    headers = headers_for(client, "clerk")
    item = client.get("/public-submissions?kind=Document", headers=headers).json()["items"][0]
    assert item["has_file"] and item["name"] == "Juan Dela Cruz"
    link = client.post(f"/public-submissions/{item['id']}/download-token", headers=headers).json()["download_url"]
    assert client.get(link.split("8001", 1)[-1]).content == PDF


def test_a_photo_is_stored_as_a_pdf_and_an_upload_is_used_once():
    client = TestClient(main.app)
    image = io.BytesIO()
    qrcode.make("a page").save(image, format="PNG")
    tmp_name = upload(client, "page.png", image.getvalue())

    first = send(client, kind="Document", subject="Photo of a letter", tmp_name=tmp_name)
    again = send(client, kind="Document", subject="Photo of a letter", tmp_name=tmp_name)

    assert first.status_code == 200, first.text
    assert again.status_code == 404
    with SessionLocal() as db:
        stored = db.query(models.PublicSubmission).one()
        assert stored.original_filename == "page.pdf"
        with open(stored.stored_path, "rb") as handle:
            assert handle.read(4) == b"%PDF"


def test_word_files_are_not_accepted():
    client = TestClient(main.app)
    response = client.post("/public/submissions/upload-slot", json={"filename": "letter.docx"})
    assert response.status_code == 400


def test_opening_marks_viewed_once_and_receiving_shows_on_the_tracking_page():
    client = TestClient(main.app)
    token = send(client).json()["token"]
    add_user("clerk", "Employee", ["view_documents", "handle_public_submissions"])
    add_user("other", "Employee", ["view_documents"])
    headers = headers_for(client, "clerk")
    submission_id = client.get("/public-submissions", headers=headers).json()["items"][0]["id"]

    assert client.get("/public-submissions", headers=headers_for(client, "other")).status_code == 403
    first = client.post(f"/public-submissions/{submission_id}/view", headers=headers).json()["viewed_at"]
    assert client.post(f"/public-submissions/{submission_id}/view", headers=headers).json()["viewed_at"] == first
    client.post(f"/public-submissions/{submission_id}/receive", headers=headers)

    tracked = client.get(f"/public/submissions/track/{token}").json()
    assert tracked["viewed_at"] == first and tracked["received_at"]


def test_a_saved_qr_picture_opens_its_submission():
    client = TestClient(main.app)
    sent = send(client).json()
    picture = io.BytesIO()
    qrcode.make(sent["tracking_url"]).save(picture, format="PNG")
    other = io.BytesIO()
    qrcode.make("https://example.com/somewhere-else").save(other, format="PNG")

    found = client.post("/public/submissions/read-qr", json={"tmp_name": upload(client, "qr.png", picture.getvalue(), "qr_image")})
    unrelated = client.post("/public/submissions/read-qr", json={"tmp_name": upload(client, "x.png", other.getvalue(), "qr_image")})

    assert found.status_code == 200, found.text
    assert found.json()["reference"] == sent["reference"]
    assert unrelated.status_code == 404


def test_sending_is_limited_per_visitor():
    client = TestClient(main.app)
    statuses = [send(client).status_code for _ in range(public_submissions.LIMITS["submit"] + 1)]
    assert statuses[-1] == 429 and set(statuses[:-1]) == {200}


def test_the_tracking_qr_picture_holds_the_tracking_link():
    import zxingcpp
    from PIL import Image

    client = TestClient(main.app)
    sent = send(client).json()

    picture = client.get(f"/public/submissions/track/{sent['token']}/qr.png?download=1")

    assert picture.status_code == 200
    assert picture.headers["content-disposition"].startswith("attachment")
    assert [r.text for r in zxingcpp.read_barcodes(Image.open(io.BytesIO(picture.content)))] == [sent["tracking_url"]]
