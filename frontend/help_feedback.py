"""System Help and Send Feedback, shared by the staff app, the SB Member app and the public site.

Help is written here, per audience ("staff", "member", "public"): short guides, then questions people
ask. Each app wraps `help_body` and `feedback_form` in its own page look.
"""

import flet as ft

from frontend.admin.registration import IMAGE_EXTENSIONS
from frontend.admin.tracking_ui import TrackingWidgets
from frontend.frontend_public.submissions import picker_for, upload

KINDS = ("Bug", "Suggestion", "Question")
KIND_HINTS = {
    "Bug": "Something doesn't work. Say what you did, what you expected, and what happened instead.",
    "Suggestion": "An idea to make the system better.",
    "Question": "Something you'd like to know. The office will answer it.",
}

HELP = {
    "staff": {
        "guides": [
            ("Register a document", [
                "Open Documents (or Ordinances, Resolutions or Letter Requests) and press Register document.",
                "Fill in the title, year, type, Referred to, Action required and Author. The description is optional.",
                "Choose its file: a PDF, Word file, or photos of its pages (saved together as one PDF). You can register without a file and attach it later.",
                "Okay for public starts on. Turn it off if the document must never appear in Public Documents. Leaving it on does not publish it.",
                "Press Register. The tracking number and its QR label appear when it is saved.",
            ]),
            ("Register several documents at once", [
                "Press Multiple registration and choose the files. Each file becomes one document of the same type.",
                "Check each title and year (Set year for all helps), fill in the shared details, then press Register.",
                "A file whose number is already used is held back: tick Register anyway if it really is a separate document.",
            ]),
            ("Find a document", [
                "Search by tracking number, title, number, author or office.",
                "Use the filters (Type, Status, Stage, Office, Public option, years) and the count tiles above the list.",
                "Click a row to open its details: where it is, its history, its file and what you can do with it.",
            ]),
            ("Pass a document to another office, and receive it", [
                "Open the document and press Pass on, then choose the office. It shows as In transit until received.",
                "The receiving office scans its QR label with a phone, or opens it from the Office Dashboard, and confirms receipt.",
                "A document needs its file attached before it can be passed on.",
            ]),
            ("Make a document public", [
                "Open it and press Make public (needs the Manage public visibility permission). Make private takes it back down.",
                "A document set as Not for public has no Make public button. Change it with Edit if it was a mistake.",
            ]),
            ("Archive, restore and delete", [
                "Archive takes a document out of the active list; it moves to Archived Documents.",
                "From Archived Documents you can restore it, or delete it once its retention period ends.",
                "The bell tells you when archived documents are due for deletion.",
            ]),
            ("Documents for SB Members", [
                "Choose the documents SB Members see for a day. They open them in the Member Workspace.",
            ]),
            ("Quasi-Judicial Documents", [
                "Complaints and documents sent from the public site arrive here.",
                "Opening one tells the sender it was viewed; Mark received tells them the office officially received it.",
            ]),
            ("Read the audit log", [
                "Audit Logs records who did what and when: sign-ins, registrations, handoffs, edits and deletions, each one Success or Failed.",
                "The counts at the top cover the whole log: Total Activities, Today, This Week, This Month, and Failed Actions (blocked or rejected, like a wrong password).",
                "The list shows ten entries a page, newest first. Click one to see all of it.",
            ]),
            ("Find an entry in the audit log", [
                "Type a user, an action or words from the details in Search.",
                "Narrow it by Date Range, User, Module (the part of the system), Action and Status, then press Apply, or Enter in Search.",
                "Clear goes back to the last 30 days, with every user, module, action and status.",
            ]),
            ("Export the audit log", [
                "Set the search and filters and press Apply: Export takes every entry they match, on every page.",
                "Press Export. Your browser downloads audit_logs.csv, which opens in Excel or Google Sheets.",
                "No Export button? Your account needs the Download the audit log permission. Ask the Administrator.",
            ]),
            ("Change your profile, picture and password", [
                "In Settings, on the Profile tab, Upload new photo adds a JPG or PNG picture; Remove takes it off. Edit profile opens My Account to change your name and email.",
                "Email Not verified? Press Verify with Google, sign in to Google with that email, then press Check again.",
                "On the Security tab, Change password signs you out on every other device. Your role and office are set by an Administrator in Users & Roles.",
            ]),
            ("Share the system's link", [
                "In Settings (the About tab for Administrators, Share for everyone else), Share the System shows the system's link and QR code. Anyone with either can open the system.",
                "Copy link to paste it in a message, or Open QR image to save or print the code.",
            ]),
            ("Configure the system (Administrators)", [
                "On the System tab, System Configuration: set the names, contact details, logo and Overdue after, then press Save system settings.",
                "Once there is a System Owner, they set Maintenance Mode, Public Portal Enabled, Session Timeout, Max Upload Size, the allowed file types and Document Retention in the owner app. Until then those are here too.",
                "Document Retention: how long each type is kept after it is archived, or Permanent. Nothing is deleted on its own.",
            ]),
            ("Your account", [
                "Open the menu under your name for My Account, Night mode and Log out.",
                "After your password, staff sign in with Continue with Google using the email on their account.",
                "Forgot your password? Use Forgot password on the login page, or ask the Administrator to reset it.",
            ]),
        ],
        "faq": [
            ("I can't see a screen or a button.", "Your account doesn't have that permission. Ask the Administrator."),
            ("The QR scan says I can't open the document.", "Only the office it was sent to can receive it. Check it was passed to your office."),
            ("A file says No PDF on file.", "The files are kept on the main office computer. Open the app through the main link, not a copy on another laptop."),
        ],
        "contact": "For anything else, send feedback below or contact the Administrator at the Sangguniang Bayan office.",
    },
    "member": {
        # One article a feature, each a few steps; frontend/admin/system_help.py says which screens each belongs to.
        "guides": [
            ("Your dashboard", [
                "The Dashboard opens first: today's date, your name, and your position and term.",
                "Next session shows the next session not yet held, how many days away it is, and how many items its order of business has.",
                "Below it are today's documents and those coming up. Click one to open its PDF, or a See all link for the full list.",
            ]),
            ("Today's and upcoming documents", [
                "Today's Documents lists what the SB Secretariat set for you today, with any note they added. It checks for new ones every 30 seconds.",
                "Upcoming Documents lists the documents set for later days, so you can read them ahead of time.",
                "A document you expected isn't there? It hasn't been set for you yet. Ask the SB Secretariat.",
            ]),
            ("Opening and downloading files", [
                "View PDF opens a document's file in your browser.",
                "Download saves a copy to your device, if your account may download documents.",
                "No file means the file isn't attached yet. You see a document's file only, not its other details.",
            ]),
            ("Sessions and attendance", [
                "Sessions lists the council's sessions in the term you pick, Regular and Special, Scheduled or Held.",
                "Click a session to see its attendance and order of business, with outcomes and votes once it is held.",
                "The SB Secretariat records them. See a mistake? Tell them through Send Feedback.",
            ]),
            ("Your account and settings", [
                "Open Settings (under Account in the menu, or My account under your name). Edit profile changes your name, email and phone.",
                "On Security, Change password signs you out on every other device; Your Devices and Login History show where you signed in.",
                "Preferences change the text size, light or dark screens, the sidebar, the guided tours, and how dates and times are written.",
            ]),
            ("Getting help", [
                "Press the ? at the top, or F1, on any screen: help about that screen, and Show me how for a short guided tour.",
                "Send Feedback, or Report in the help, sends a problem or question to the SB Secretariat, with a screenshot if you like.",
            ]),
        ],
        "faq": [
            ("A document I expected isn't listed.", "The office hasn't set it for you yet. Ask the SB Secretariat."),
            ("The PDF doesn't open.", "Allow pop-ups for this site in your browser, then press View PDF again."),
            ("I forgot my password.", "Use Forgot password on the login page, or ask the SB Secretariat to reset it."),
        ],
        "contact": "For anything else, send feedback below or contact the Sangguniang Bayan office.",
    },
    "public": {
        "guides": [
            ("Find a public record", [
                "Open Public Records and search by title, number or year, or filter by type and year.",
                "Press View to read the document.",
            ]),
            ("File a complaint or send a document", [
                "Open File a Complaint, choose Complaint or Document, and fill in your name and an email or phone number.",
                "Describe your complaint, or give the document's title and attach it (PDF, JPG or PNG).",
                "After sending, save your reference number and QR code: they are how you follow it.",
            ]),
            ("Track what you sent", [
                "Open Track Submission and use your tracking link, upload your saved QR, or enter your reference number with the email or phone you gave.",
                "You will see when it was sent, when a staff member viewed it, and when the office received it.",
            ]),
        ],
        "faq": [
            ("I lost my reference number.", "Use the tracking link or QR you saved. Without them, visit the Sangguniang Bayan office."),
            ("A document isn't in Public Records.", "Not every document is made public. Ask at the Sangguniang Bayan office."),
        ],
        "contact": "Questions or problems with this site? Send feedback below, or visit the Sangguniang Bayan office.",
    },
}


def help_body(audience, heading_color, body_color, muted_color, card, on_feedback=None):
    """The guides, questions and contact for `audience`, each in `card(content)`."""
    content = HELP[audience]

    def guide(title, steps):
        return card(ft.Column([
            ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=heading_color),
            *[ft.Row([ft.Text(f"{number}.", size=13, color=muted_color, width=22), ft.Text(step, size=13, color=body_color, expand=True)],
                     vertical_alignment=ft.CrossAxisAlignment.START)
              for number, step in enumerate(steps, start=1)],
        ], spacing=8))

    questions = card(ft.Column([
        ft.Text("Common questions", size=16, weight=ft.FontWeight.BOLD, color=heading_color),
        *[ft.Column([ft.Text(question, size=13, weight=ft.FontWeight.W_600, color=body_color), ft.Text(answer, size=13, color=muted_color)], spacing=2)
          for question, answer in content["faq"]],
    ], spacing=10))
    contact = card(ft.Column([
        ft.Text("Still need help?", size=16, weight=ft.FontWeight.BOLD, color=heading_color),
        ft.Text(content["contact"], size=13, color=body_color),
        *([ft.FilledButton("Send feedback", icon=ft.Icons.FEEDBACK_OUTLINED, on_click=lambda _: on_feedback())] if on_feedback else []),
    ], spacing=10))
    return ft.Column([*[guide(title, steps) for title, steps in content["guides"]], questions, contact], spacing=14)


def feedback_form(page, send, *, screen="", ask_contact=False, body_color=None, muted_color=None, field_style=None):
    """Kind, message and an optional screenshot. `send(payload)` returns (True, body) or (False, message).

    The screenshot goes up through the public upload slot first. `ask_contact` adds an optional name and
    email or phone, for a visitor without an account.
    """
    files = picker_for(page)
    style = field_style or {}
    state = {"file": None, "tmp": None, "busy": False}
    # data tags: what the SB Member app's "Show me how" lights up.
    kind = ft.Dropdown(value="Bug", options=[ft.dropdown.Option(k) for k in KINDS], width=220, data="tour-feedback-kind", **style)
    hint = ft.Text(KIND_HINTS["Bug"], size=12, color=muted_color)
    message = ft.TextField(hint_text="Write your feedback here", multiline=True, min_lines=5, max_length=5000,
                           data="tour-feedback-message", **style)
    name = ft.TextField(hint_text="Your name (optional)", **style)
    contact = ft.TextField(hint_text="Email or phone, if you'd like a reply (optional)", **style)
    file_text = ft.Text("No screenshot (optional, JPG or PNG)", size=12, color=muted_color)
    notice = ft.Text("", size=13, color=ft.Colors.RED_700)
    send_button = ft.FilledButton("Send feedback", icon=ft.Icons.SEND)

    def changed_kind(_):
        hint.value = KIND_HINTS.get(kind.value, "")
        page.update()

    kind.on_change = changed_kind

    def picked(chosen):
        if chosen:
            state["file"], state["tmp"] = chosen[0]["name"], None
            file_text.value = chosen[0]["name"]
            page.update()

    def fail(text):
        state["busy"] = False
        send_button.disabled = False
        notice.value, notice.color = text, ft.Colors.RED_700
        page.update()

    def finish(tmp_name=None):
        state["tmp"] = tmp_name
        ok, body = send({
            "kind": kind.value, "message": message.value or "", "screen": screen, "tmp_name": tmp_name,
            **({"name": name.value or "", "contact": contact.value or ""} if ask_contact else {}),
        })
        if not ok:
            if "Upload it again" in str(body):
                state["tmp"] = None
            return fail(body)
        state.update(busy=False, file=None, tmp=None)
        send_button.disabled = False
        message.value, name.value, contact.value = "", "", ""
        file_text.value = "No screenshot (optional, JPG or PNG)"
        notice.value, notice.color = "Thank you! Your feedback was sent to the Sangguniang Bayan office.", ft.Colors.GREEN_700
        page.update()

    def submit(_=None):
        if state["busy"]:
            return
        if not (message.value or "").strip():
            return fail("Write your feedback first.")
        state["busy"] = True
        send_button.disabled = True
        notice.value, notice.color = "Sending…", muted_color
        page.update()
        if state["file"] and not state["tmp"]:
            upload(page, files, state["file"], "feedback", finish, fail)
        else:
            finish(state["tmp"])

    send_button.on_click = submit
    return ft.Column([
        ft.Text("What kind of feedback?", size=13, weight=ft.FontWeight.W_600, color=body_color),
        kind, hint,
        message,
        *([name, contact] if ask_contact else []),
        ft.Row([ft.OutlinedButton("Add a screenshot", icon=ft.Icons.IMAGE_OUTLINED, on_click=lambda _: files.pick(False, picked, extensions=IMAGE_EXTENSIONS)),
                ft.Container(file_text, expand=True)], spacing=12, vertical_alignment=ft.CrossAxisAlignment.CENTER,
               data="tour-feedback-screenshot"),
        notice,
        ft.Row([send_button], data="tour-feedback-send"),
    ], spacing=10)


def build_help_page(page, audience, card, on_feedback=None):
    """Help inside the staff or SB Member workspace: the banner, then the guides."""
    widgets = TrackingWidgets(page)
    return ft.Column([
        widgets.banner("Help", "How to use the system, common questions, and who to ask.", ft.Icons.HELP_OUTLINE),
        help_body(audience, widgets.heading_color(), widgets.body_color(), widgets.muted_color(), card, on_feedback),
    ], spacing=16, expand=False, tight=True)


def build_feedback_page(page, api, card, screen):
    """Send Feedback inside a workspace; `api` raises with the backend's message on an error."""
    widgets = TrackingWidgets(page)

    def send(payload):
        try:
            return True, api("POST", "/feedback", json=payload)
        except Exception as error:
            return False, str(error)

    return ft.Column([
        widgets.banner("Send Feedback", "Report a problem, suggest an improvement, or ask a question.", ft.Icons.FEEDBACK_OUTLINED),
        card(feedback_form(page, send, screen=screen, body_color=widgets.body_color(), muted_color=widgets.muted_color())),
    ], spacing=16, expand=False, tight=True)
