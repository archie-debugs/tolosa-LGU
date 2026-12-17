from fastapi.testclient import TestClient

import Backends.backend.main as main
from Backends.backend import models
from Backends.backend.core import get_password_hash
from Backends.backend.database import SessionLocal, engine

import frontend.admin.app  # noqa: F401  (applies the flet compatibility shims)
import flet as ft

from frontend.admin.settings import build_employee_settings_view, build_super_admin_settings_view
from frontend.admin.users_roles import EMPLOYEE_PERMISSION_GROUPS
from tests.test_account_menu_ui import DummyPage, walk

models.Base.metadata.create_all(bind=engine)

SYSTEM_ENDPOINTS = [
    ("GET", "/system-settings", None),
    ("PUT", "/system-settings", {"settings": {"maintenance_mode": False}}),
    ("GET", "/system-health", None),
    ("GET", "/storage/diagnostics", None),
    ("POST", "/storage/cleanup-temp", {"confirm": True}),
]


def reset_db():
    with SessionLocal() as db:
        for table in reversed(models.Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()


def add_user(username, role, permissions):
    with SessionLocal() as db:
        db.add(models.User(
            username=username,
            hashed_password=get_password_hash("pw123"),
            role=role,
            permissions=str(permissions),
            status="Active",
            is_active=True,
        ))
        db.commit()


def headers_for(client, username):
    response = client.post("/auth/login", data={"username": username, "password": "pw123"})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_system_endpoints_refuse_an_employee_even_with_the_system_settings_permission():
    reset_db()
    add_user("admin", "Super Administrator", ["*"])
    add_user("clerk", "Employee", ["view_documents", "modify_system_settings"])
    add_user("member", "SB Member", ["view_documents", "modify_system_settings"])
    client = TestClient(main.app)

    for username in ("clerk", "member"):
        headers = headers_for(client, username)
        for method, path, body in SYSTEM_ENDPOINTS:
            response = client.request(method, path, headers=headers, json=body)
            assert response.status_code == 403, (username, path, response.text)

    for method, path, body in SYSTEM_ENDPOINTS:
        assert client.request(method, path, json=body).status_code == 403, path

    admin = headers_for(client, "admin")
    for method, path, body in SYSTEM_ENDPOINTS:
        response = client.request(method, path, headers=admin, json=body)
        assert response.status_code == 200, (path, response.text)


def test_system_health_reports_the_migration_version_key():
    reset_db()
    add_user("admin", "Super Administrator", ["*"])
    client = TestClient(main.app)

    payload = client.get("/system-health", headers=headers_for(client, "admin")).json()

    assert "migration_version" in payload


def test_employees_can_no_longer_be_granted_system_settings():
    labels = {label for group in EMPLOYEE_PERMISSION_GROUPS.values() for label in group}
    assert "Modify System Settings" not in labels


def words(control):
    """Every Text value and button label under `control`."""
    found = []
    for c in walk(control):
        if isinstance(c, ft.Text) and c.value:
            found.append(c.value)
        label = getattr(c, "text", None)
        if isinstance(label, str) and label:
            found.append(label)
        if isinstance(getattr(c, "content", None), str):
            found.append(c.content)
    return found


def read_only_values(view):
    """What the profile shows in its read-only boxes (role, office, username…)."""
    return {c.value for c in walk(view) if isinstance(c, ft.TextField) and c.read_only}


def buttons(control, label):
    return [c for c in walk(control) if isinstance(c, (ft.ElevatedButton, ft.OutlinedButton)) and label in words(c) + [getattr(c, "tooltip", None)]]


def surface_card(content, width=None, padding=24, expand=False):
    """A plain card, for the page tests that import it from here."""
    return ft.Container(content=content, padding=padding)


PROFILE = {
    "username": "ana", "full_name": "Ana Bautista", "email": "ana@example.com", "role": "Employee",
    "office": "Treasury Office", "status": "Active", "last_login": "2026-10-20T01:00:00+00:00",
}

ADMIN_SECTIONS = ["Administration", "System Configuration", "System Information",
                  "User & Permission Management", "Office Management", "Audit Logs", "Active Sessions"]


class FakeApi:
    def __init__(self, fail=()):
        self.calls = []
        self.fail = set(fail)

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path))
        if path in self.fail:
            raise Exception("Super Administrator access required")
        if path == "/system-link":
            return {"url": "https://sb-tolosa.example", "qr_png_base64": "iVBORw0KGgo=", "qr_image_url": "https://api.example/system-link/qr"}
        if path == "/system-settings":
            return {"settings": {"organization_name": "LGU Tolosa", "maintenance_mode": False}}
        if path == "/system-health":
            return {"status": "operational", "migration_version": "a1b2c3", "maintenance_mode": False,
                    "components": {"database": {"status": "operational"}, "storage": {"status": "operational"}}}
        return {}


def employee_view(**overrides):
    actions = []
    view = build_employee_settings_view(
        DummyPage(),
        profile={**PROFILE, **overrides},
        change_password=lambda: actions.append("password"),
        edit_profile=lambda: actions.append("my account"),
    )
    return view, actions


def admin_view(api=None, pages=("Users & Roles", "Active Sessions", "Audit Logs", "Settings")):
    opened = []
    view = build_super_admin_settings_view(
        DummyPage(),
        api=api or FakeApi(),
        profile={**PROFILE, "role": "Super Administrator", "office": None},
        change_password=lambda: None,
        two_step=ft.Text("Two-step login"),
        open_page=opened.append,
        pages=set(pages),
    )
    return view, opened


def test_employee_settings_show_profile_password_security_and_preferences_only():
    view, actions = employee_view()
    shown = words(view)

    for section in ["My Profile", "Password & Sign-in", "Preferences"]:
        assert section in shown
    assert {"Treasury Office", "Employee"} <= read_only_values(view)
    for admin_only in ADMIN_SECTIONS + ["Two-step login", "Migration version"]:
        assert admin_only not in shown

    buttons(view, "Change password")[0].on_click(None)
    next(c for c in walk(view) if isinstance(c, ft.FilledButton) and c.text == "Edit profile").on_click(None)
    assert actions == ["password", "my account"]  # Edit profile opens My Account


def test_employee_settings_have_no_fields_to_edit():
    view, _ = employee_view()

    assert not [c for c in walk(view) if isinstance(c, (ft.TextField, ft.Dropdown, ft.Switch, ft.Checkbox))
                and not getattr(c, "read_only", False)]
    assert {"Ana Bautista", "ana@example.com", "Treasury Office", "Employee"} <= read_only_values(view)


def test_settings_show_one_tab_at_a_time_and_the_tour_can_open_the_one_it_needs():
    from tests.test_document_details_pass import walk as walk_all
    view, _ = admin_view()
    tabs = [c for c in walk_all(view) if isinstance(getattr(c, "data", None), tuple) and c.data[0] == "tour-tab"]
    assert [t.content.value for t in tabs] == ["Profile", "Security", "Preferences", "Administration", "System", "About"]
    system = next(t for t in tabs if "tour-settings-system-configuration" in t.data)
    panel = lambda key: next(c for c in walk_all(view) if isinstance(c, ft.Column)
                             and any(getattr(k, "data", None) == key for k in c.controls))
    assert not panel("tour-settings-system-configuration").visible and panel("tour-settings-my-profile").visible
    from frontend.admin.system_help import click_handlers
    for handler in click_handlers(system):
        handler(None)
    assert panel("tour-settings-system-configuration").visible and not panel("tour-settings-my-profile").visible


def test_employee_without_an_office_sees_not_assigned():
    view, _ = employee_view(office=None)

    assert "Not assigned" in read_only_values(view)


def test_super_admin_settings_show_every_section_and_system_information():
    api = FakeApi()
    view, _ = admin_view(api)
    shown = words(view)

    for section in ["My Profile"] + ADMIN_SECTIONS + ["Preferences", "Two-step login"]:
        assert section in shown
    assert "a1b2c3" in shown
    assert ("GET", "/system-settings") in api.calls and ("GET", "/system-health") in api.calls


def test_super_admin_links_open_the_existing_pages_instead_of_duplicating_them():
    view, opened = admin_view()

    for label in ["Users & Roles", "Active Sessions", "Audit Logs"]:
        buttons(view, f"Open {label}")[0].on_click(None)

    assert opened == ["Users & Roles", "Active Sessions", "Audit Logs"]


def test_super_admin_links_skip_pages_missing_from_the_sidebar():
    view, _ = admin_view(pages=("Settings",))

    assert "Audit Logs" not in words(view)
    assert not buttons(view, "Open Users & Roles")


def test_refused_system_calls_show_an_error_instead_of_values():
    view, _ = admin_view(FakeApi(fail={"/system-settings", "/system-health"}))
    shown = " ".join(words(view))

    assert "Unable to load system settings" in shown
    assert "Unable to load system information" in shown
    assert "a1b2c3" not in shown


def test_announcements_have_their_own_page_linked_from_settings():
    view, opened = admin_view(pages=("Announcements", "Settings"))
    assert not [c for c in walk(view) if isinstance(c, ft.TextField) and c.label == "Title"]
    buttons(view, "Open Announcements")[0].on_click(None)
    assert opened == ["Announcements"]


def test_settings_share_the_system_link_and_its_qr_code():
    page = DummyPage()
    page.clipboard, page.launched = [], []
    page.set_clipboard = page.clipboard.append
    page.launch_url = page.launched.append
    for view in (
        build_super_admin_settings_view(page, api=FakeApi(), profile={**PROFILE, "role": "Super Administrator"}, change_password=lambda: None,
                                        two_step=ft.Text(""), open_page=lambda _: None, pages=set()),
        build_employee_settings_view(page, api=FakeApi(), profile=PROFILE, change_password=lambda: None),
    ):
        shown = words(view)
        assert "Share the System" in shown and "https://sb-tolosa.example" in shown
        assert any(isinstance(c, ft.Image) and c.src_base64 == "iVBORw0KGgo=" for c in walk(view))
        buttons(view, "Copy link")[0].on_click(None)
        assert "Link copied." in words(view)
        buttons(view, "Open QR image")[0].on_click(None)
    assert page.clipboard == ["https://sb-tolosa.example"] * 2
    assert page.launched == ["https://api.example/system-link/qr"] * 2


def test_the_backend_gives_the_system_link_and_its_qr_image(monkeypatch):
    import base64

    monkeypatch.setenv("FRONTEND_PUBLIC_URL", "https://sb-tolosa.example/")
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://api.example")
    reset_db()
    add_user("clerk", "Employee", ["view_documents"])
    client = TestClient(main.app)

    link = client.get("/system-link", headers=headers_for(client, "clerk")).json()
    assert link["url"] == "https://sb-tolosa.example"
    assert base64.b64decode(link["qr_png_base64"])[1:4] == b"PNG"
    assert link["qr_image_url"] == "https://api.example/system-link/qr"
    shown = client.get("/system-link/qr")
    # The app's strict default policy would leave the page unstyled; it allows only its own nonce'd style and script.
    policy = shown.headers["content-security-policy"]
    nonce = policy.split("'nonce-")[1].split("'")[0]
    assert f'<style nonce="{nonce}">' in shown.text and f'<script nonce="{nonce}">' in shown.text
    assert "img-src 'self' data:" in policy and 'onclick="' not in shown.text
    assert shown.status_code == 200 and 'src="qr.png"' in shown.text and "data:image/png;base64" in shown.text and "https://sb-tolosa.example" in shown.text
    image = client.get("/system-link/qr.png")
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"
    assert client.get("/system-link").status_code == 401

    monkeypatch.setenv("FRONTEND_PUBLIC_URL", "")
    assert client.get("/system-link", headers=headers_for(client, "clerk")).status_code == 503


def test_the_profile_shows_the_phone_number_or_says_there_is_none_yet():
    view, _ = employee_view()
    phone = next(c for c in walk(view) if isinstance(c, ft.TextField) and c.hint_text == "No phone number yet")
    assert phone.value == "" and phone.read_only and "Add one with Edit profile." in words(view)

    view, _ = employee_view(phone="0917 123 4567")
    assert "0917 123 4567" in read_only_values(view) and "Add one with Edit profile." not in words(view)
    assert "Not verified yet. A Super Administrator will call or text it to confirm." in words(view)
    view, _ = employee_view(phone="0917 123 4567", phone_verified=True)
    assert "Verified by a Super Administrator." in words(view)


class SecurityApi(FakeApi):
    def __init__(self, sessions):
        super().__init__()
        self.sessions = sessions

    def __call__(self, method, path, **kwargs):
        self.calls.append((method, path))
        if path == "/auth/me/sessions":
            return self.sessions
        if path == "/auth/me/logins":
            assert kwargs == {"params": {"limit": 5}}  # Settings shows only the latest few
            return {"items": [{"at": "2026-12-17T01:00:00+00:00", "result": "Signed in", "device": "Chrome on Windows", "ip": "100.1.2.3"},
                              {"at": "2026-12-16T01:00:00+00:00", "result": "Wrong password", "device": None, "ip": None}],
                    "more": True}
        if path == "/auth/me/sessions/sign-out-others":
            self.sessions = [s for s in self.sessions if s["current"]]
            return {"signed_out": 1}
        return {}


def security_view(api, **profile):
    return build_employee_settings_view(DummyPage(), profile={**PROFILE, **profile}, change_password=lambda: None, api=api)


def test_the_security_tab_lists_password_age_two_step_policy_email_recovery_and_alerts():
    shown = words(security_view(None, two_step_required=True, password_changed_at=None))
    for text in ["Password & Sign-in", "Not changed since the account was made", "Account recovery", "Sign-in alerts",
                 "Required for your role. With the authenticator off, you confirm with Google at each login."]:
        assert text in shown
    shown = words(security_view(None, password_changed_at="2026-12-01T02:00:00+00:00"))
    assert any(w.startswith("Last changed Dec 01, 2026") for w in shown)


def test_your_devices_shows_this_device_and_signs_out_the_others():
    api = SecurityApi([{"device": "Chrome on Windows", "ip": "100.1.2.3", "last_active": "2026-12-17T01:00:00+00:00", "current": True},
                       {"device": "Safari on iPhone", "ip": "100.9.9.9", "last_active": "2026-12-16T01:00:00+00:00", "current": False}])
    view = security_view(api)
    shown = words(view)
    assert {"Your Devices", "Chrome on Windows", "Safari on iPhone", "This device", "Login History", "Wrong password"} <= set(shown)
    button = buttons(view, "Sign out of all other devices")[0]
    assert not button.disabled
    button.on_click(None)
    assert ("POST", "/auth/me/sessions/sign-out-others") in api.calls
    assert "Safari on iPhone" not in words(view) and buttons(view, "Sign out of all other devices")[0].disabled


class StorageApi(FakeApi):
    def __call__(self, method, path, **kwargs):
        if path == "/storage/diagnostics":
            self.calls.append((method, path))
            return {"storage": {"stored_document_files": 12, "document_storage_bytes": 5 * 1024 * 1024,
                                "temporary_upload_files": 3, "temporary_upload_storage_bytes": 2048,
                                "available_disk_bytes": 40 * 1024 ** 3},
                    "summary": {"missing_files_count": 1, "orphan_files_count": 0}}
        if path == "/storage/cleanup-temp":
            self.calls.append((method, path, kwargs.get("json")))
            return {"removed_count": 3}
        return super().__call__(method, path, **kwargs)


def test_storage_management_shows_the_space_used_and_clears_old_temporary_uploads():
    from frontend.admin.settings import size_text
    assert (size_text(512), size_text(2048), size_text(5 * 1024 * 1024)) == ("512 bytes", "2.0 KB", "5.0 MB")
    api = StorageApi()
    view, _ = admin_view(api)
    shown = words(view)
    for text in ["Storage Management", "12 files · 5.0 MB", "3 files · 2.0 KB", "40.0 GB", "1 document file not found on disk"]:
        assert text in shown
    next(c for c in walk(view) if getattr(c, "data", None) == "clear-temp").on_click(None)
    assert ("POST", "/storage/cleanup-temp", {"confirm": True, "max_age_hours": 24}) in api.calls
    assert "Cleared 3 temporary files." in words(view)


def test_turning_off_word_files_saves_only_pdf_and_photos():
    sent = []

    class SavingApi(FakeApi):
        def __call__(self, method, path, **kwargs):
            if method == "PUT":
                sent.append(kwargs["json"]["settings"])
            return super().__call__(method, path, **kwargs)

    view, _ = admin_view(SavingApi())
    word = next(c for c in walk(view) if getattr(c, "data", None) == "upload-doc")
    assert word.value is True
    word.value = False
    next(c for c in walk(view) if isinstance(c, ft.FilledButton) and c.text == "Save system settings").on_click(None)
    assert sent[-1]["allowed_file_types"] == ["pdf", "jpg", "jpeg", "png"]


def test_organization_information_saves_the_address_and_contacts():
    sent = []

    class SavingApi(FakeApi):
        def __call__(self, method, path, **kwargs):
            if method == "PUT":
                sent.append(kwargs["json"]["settings"])
            return super().__call__(method, path, **kwargs)

    view, _ = admin_view(SavingApi())
    assert {"Address", "Contact Number", "Email", "Official Logo"} <= set(words(view))
    fields = {c.value: c for c in walk(view) if isinstance(c, ft.TextField)}
    fields["Municipal Hall, Tolosa, Leyte"].value = "Poblacion, Tolosa"
    next(c for c in walk(view) if isinstance(c, ft.FilledButton) and c.text == "Save system settings").on_click(None)
    assert sent[-1]["organization_address"] == "Poblacion, Tolosa" and sent[-1]["contact_phone"] == ""


def test_about_shows_name_version_support_notes_manual_privacy_and_terms_to_everyone():
    from frontend.admin.system_help import VERSION, WHATS_NEW

    class SiteApi(FakeApi):
        def __call__(self, method, path, **kwargs):
            if path == "/public/site":
                return {"system_name": "SB Tracker", "support_email": "it@tolosa.gov.ph", "support_phone": ""}
            return super().__call__(method, path, **kwargs)

    page = DummyPage()
    page.launched = []
    page.launch_url = page.launched.append
    for view in (
        build_super_admin_settings_view(page, api=SiteApi(), profile={**PROFILE, "role": "Super Administrator"}, change_password=lambda: None,
                                        two_step=ft.Text(""), open_page=lambda _: None, pages=set()),
        build_employee_settings_view(page, api=SiteApi(), profile=PROFILE, change_password=lambda: None),
    ):
        shown = words(view)
        assert {"About This System", "SB Tracker", VERSION, "it@tolosa.gov.ph", WHATS_NEW[0][0]} <= set(shown)
        manual = buttons(view, "Open user manual")[0]
        manual.on_click(type("E", (), {"control": manual})())
        assert "Hide user manual" in words(view) and "Register a document" in words(view)
        buttons(view, "Privacy notice")[0].on_click(None)
        buttons(view, "Terms of use")[0].on_click(None)
    assert [url.rsplit("/", 1)[1] for url in page.launched] == ["privacy", "terms"] * 2
    assert "Not set yet. Ask a Super Administrator." in words(build_employee_settings_view(DummyPage(), profile=PROFILE, change_password=lambda: None))


def test_technical_support_contact_is_saved_from_the_system_tab():
    sent = []

    class SavingApi(FakeApi):
        def __call__(self, method, path, **kwargs):
            if method == "PUT":
                sent.append(kwargs["json"]["settings"])
            return super().__call__(method, path, **kwargs)

    view, _ = admin_view(SavingApi())
    email = next(c for c in walk(view) if isinstance(c, ft.TextField) and c.hint_text == "e.g. it@tolosa.gov.ph")
    email.value = " it@tolosa.gov.ph "
    next(c for c in walk(view) if isinstance(c, ft.FilledButton) and c.text == "Save system settings").on_click(None)
    assert sent[-1]["support_email"] == "it@tolosa.gov.ph" and sent[-1]["support_phone"] == ""
