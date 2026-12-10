import json

from Backends.backend.core import bulk_registration_audit, describe_audit_details
from Backends.backend.routes.audit import _derive_status_value

DUPLICATE = {"index": 1, "tmp_name": "tmp_1_a.pdf", "filename": "RESOLUTION NO.01.pdf",
             "reason": "Duplicate PDF content detected; identical file already exists in document(s): RES-000013.",
             "duplicate": True, "checksum": "70853e"}


def test_a_bulk_registration_that_registered_nothing_reads_as_a_failed_sentence():
    action, text = bulk_registration_audit(1, 0, [DUPLICATE])
    assert action == "BULK_DOCUMENT_REGISTRATION_FAILED" and _derive_status_value(action) == "Failed"
    assert text == ("Registered 0 of 1 document(s). Not registered: RESOLUTION NO.01.pdf: "
                    "Duplicate PDF content detected; identical file already exists in document(s): RES-000013.")
    assert "checksum" not in text and "{" not in text


def test_a_partly_or_fully_successful_bulk_registration_stays_success():
    assert bulk_registration_audit(2, 1, [DUPLICATE])[0] == "BULK_DOCUMENT_REGISTRATION"
    assert bulk_registration_audit(3, 3, []) == ("BULK_DOCUMENT_REGISTRATION", "Registered 3 of 3 document(s).")


def test_older_json_entries_are_shown_as_the_same_sentence():
    stored = json.dumps({"submitted": 1, "created": 0, "failed": 1, "failures": [DUPLICATE]})
    assert describe_audit_details("BULK_DOCUMENT_REGISTRATION", stored) == bulk_registration_audit(1, 0, [DUPLICATE])
    # Anything else is left as it was.
    assert describe_audit_details("USER_LOGIN", "Successful login") == ("USER_LOGIN", "Successful login")
    assert describe_audit_details("BULK_DOCUMENT_REGISTRATION", "{broken") == ("BULK_DOCUMENT_REGISTRATION", "{broken")
