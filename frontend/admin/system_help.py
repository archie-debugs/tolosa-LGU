"""System help for the staff app: a help drawer that slides over the right of any screen.

Opened from the ? in the top bar, or F1 / Ctrl+/ (Esc closes). The screen beside it stays usable. Tabs:
  This screen     help articles for the open screen, and "Show me how this screen works": a short guided
                  tour that dims the screen and explains its parts one step at a time
  Search          every article, read inside the drawer
  What's new      recent changes; a red dot on the ? until they are read
  Status & about  whether the system is reachable, the version, keyboard shortcuts, and diagnostics to copy for IT
  Report          a problem report or suggestion that carries the user, role, screen and version along

The articles are the staff guides in frontend/help_feedback.py; SCREENS_FOR says which screens each belongs to.
"""

import json
import os
import platform
import subprocess
import threading
import time
from datetime import datetime

import flet as ft
import requests

from frontend.admin import preferences
from frontend.admin.admin_shell import PANEL_ANIMATION_MS
from frontend.help_feedback import HELP, feedback_form

BACKEND_URL = os.getenv("BACKEND_URL", "http://127.0.0.1:8001").rstrip("/")
DOCUMENT_LISTS = {"Documents", "Ordinances", "Resolutions", "Letter Requests"}
ARCHIVED_LISTS = {"Archived Documents", "Archived Ordinances", "Archived Resolutions", "Archived Letter Requests"}
SCREENS_FOR = {
    "Register a document": DOCUMENT_LISTS | {"Dashboard"},
    "Register several documents at once": DOCUMENT_LISTS,
    "Find a document": DOCUMENT_LISTS | ARCHIVED_LISTS | {"Dashboard"},
    "Pass a document to another office, and receive it": {"Office Dashboard", "QR Tracking", "Documents"},
    "Make a document public": DOCUMENT_LISTS,
    "Archive, restore and delete": ARCHIVED_LISTS | {"Documents"},
    "Documents for SB Members": {"Documents for SB Members", "Archived Temporary Docs"},
    "Quasi-Judicial Documents": {"Quasi-Judicial Documents"},
    "Your account": {"My Account", "Settings", "Dashboard"},
    "Read the audit log": {"Audit Logs"},
    "Find an entry in the audit log": {"Audit Logs"},
    "Export the audit log": {"Audit Logs"},
    "Change your profile, picture and password": {"Settings", "My Account"},
    "Share the system's link": {"Settings"},
    "Configure the system (Administrators)": {"Settings"},
}
ARTICLES = [{"title": title, "steps": steps, "screens": SCREENS_FOR.get(title, set())} for title, steps in HELP["staff"]["guides"]]
# Newest first; add a line here when a change reaches the staff.
WHATS_NEW = [
    ("Dec 17", "Settings help", "Show me how on Settings walks through every tab, with its own short tour for Employees."),
    ("Dec 16", "Audit log export", "Export downloads the entries your search and filters match as a spreadsheet. "
                                   "Help and Show me how on Audit Logs cover every part of the screen."),
    ("Dec 11", "Help drawer", "Press ? or F1 on any screen for help about it, a guided tour, and a way to report a problem."),
    ("Dec 11", "Okay for public", "Every new document can be marked Not for public; a Public option filter shows them on every Documents tab."),
    ("Dec 11", "Quasi-Judicial Documents", "Public submissions moved under Documents, with the same look and filters as Letter Requests."),
    ("Dec 10", "Readable audit log", "Bulk registrations show as a plain sentence instead of raw data."),
]
SHORTCUTS = [("F1  or  Ctrl + /", "Open or close help"), ("Esc", "Close help or the tour"), ("Enter in a search box", "Search")]
# "Show me how": (where the card sits, title, text) for each step, naming the screen's real buttons, tiles and filters.
A = ft.alignment
ALL_OFFICES = "Office Dashboard · All offices"
ONE_SESSION = "Sessions · One session"
EMPLOYEE_SETTINGS = "Settings · Employee"
PROFILE_STEP = (A.center, "Your profile", "The Profile tab, the first of the tabs along the top. Your name, username, email, "
                                          "phone, role and office. Upload new photo adds a picture and Remove takes it off; Edit "
                                          "profile opens My Account to change your name and email. Email Not verified? Verify with "
                                          "Google, then Check again.")
SECURITY_STEP = (A.center, "Security", "Change password signs you out on every other device. Two-step login: each login is confirmed "
                                       "with Continue with Google, using your verified Gmail. Your Devices: Sign out of all other devices. Login "
                                       "History: your latest sign-ins. One you don't recognise? Change your password.")
PREFERENCES_STEP = (A.center, "Preferences", "Only for you: Appearance (Night mode in the menu under your name changes it too), "
                                             "Default Landing Page, Records per Page and Guided Tours. Restore defaults undoes them.")
SHARE_STEP = (A.center, "Share the System", "The system's link and QR code: anyone with either can open it. Copy link to paste "
                                            "it in a message, or Open QR image to save or print the code.")
ABOUT_TEXT = ("About This System: its name, version, technical support contact and release notes. Open user manual shows "
              "the staff guides; Privacy notice and Terms of use open in the browser.")
TOURS = {
    "default": [
        (A.center_left, "The menu", "Every screen you can use is on the left. Groups like Documents open to show their parts."),
        (A.top_right, "Bell and account", "The bell lists what needs you. Your name opens My account, Night mode and Log out."),
        (A.center, "This screen", "Everything for this task is here. Press ? or F1 any time for help about it."),
    ],
    "Dashboard": [
        (A.top_center, "Documents", "Total Documents counts active and archived ones. Active Documents are still moving, Pending awaits action, "
                                    "Completed finished their workflow, Archived are stored records."),
        (A.center, "Users", "Total, Active, Employees and SB Members accounts. Inactive Users can't sign in until they are "
                            "activated again in Users & Roles."),
        (A.top_right, "The bell", "It counts what needs you: documents sent to your office, overdue handoffs and new feedback. "
                                  "Click an item to go straight to it."),
    ],
    "Office Dashboard": [
        (A.top_center, "Today's numbers", "To receive, Hold, Pending, Sent today and Received today, for this office only."),
        (A.center, "To receive", "Documents another office passed to you. Receive once the paper is in your hands; Return sends "
                                 "it back without receiving it."),
        (A.center, "Hold", "What your office has right now. Search by tracking number or title, then Pass on to send one to "
                           "the next office."),
        (A.bottom_center, "Passed on", "Sent and not yet received? Cancel handoff calls it back. Track shows where it went. "
                                       "Administrators pick any office from All offices to watch it, read-only."),
    ],
    # The Office Dashboard before an office is picked: the Administrator's list of every office.
    ALL_OFFICES: [
        (A.center, "Every office", "Each active office with its counts: To receive (passed to it, not yet received), Hold "
                                   "(it has now) and Pending (it sent, not yet received). A red chip marks ones overdue to receive."),
        (A.center, "Open an office", "Click an office to see its queue: what it has to receive, holds and passed on. "
                                     "All offices brings you back to this list."),
        (A.top_right, "Refresh", "Loads the latest counts for every office."),
    ],
    "QR Tracking": [
        (A.top_center, "Scan or type", "Point the scanner at a document's QR label, or type its tracking number, and press "
                                       "Enter: you see which office holds it and every move it made. Details there opens the document."),
        (A.top_center, "Today's tiles", "In transit, Overdue, Sent today, Received today, Actions today and Scans today. "
                                        "Click a tile to list just those below; click it again to go back to In transit."),
        (A.top_center, "In transit", "Documents sent to an office but not yet received, oldest first, with how long each has "
                                     "waited. Click one to see its route."),
        (A.bottom_center, "Recent activity", "Every scan, handoff and receipt, newest first. Choose how many to show; click "
                                             "one to see that document's route."),
    ],
    "Archived": [
        (A.top_center, "What is here", "Documents taken out of the active list. Each shows when it will be deleted, or Kept "
                                       "permanently; Due for deletion marks the ones whose retention period has ended."),
        (A.center, "Search", "Type a tracking number, title or author: the list narrows as you type."),
        (A.center, "Filters", "Filter by Type and year, and Sort by Recently archived or Oldest archived."),
        (A.center, "Clear filters", "Puts the search and every filter back to the start."),
        (A.bottom_center, "Bring back or remove", "Tick rows and Restore selected, or click a row to open its details."),
        (A.bottom_center, "More pages", "A long list is split into pages: move between them here."),
    ],
    "Quasi-Judicial Documents": [
        (A.top_center, "From the public site", "Complaints and documents people sent through the public portal, each with a "
                                               "Reference they can track."),
        (A.center, "Status", "Sent means nobody opened it yet, Viewed means it was opened, Received means your office "
                             "accepted it. Opening one marks it Viewed; Mark received finishes it."),
        (A.bottom_center, "Filters", "Type (Complaint or Document), Status, From and To year, and Sort newest or oldest. "
                                     "Open file shows what they attached; Contact shows how to reach them."),
    ],
    "Documents for SB Members": [
        (A.top_center, "Pick the day", "Previous day, Today and Next day, or Pick a date. SB Members see that day's list on that day."),
        (A.center, "The day's documents", "Ordinances set for the day and MOAs uploaded for it. Regular documents reach SB "
                                          "Members through a session's order of business instead."),
        (A.bottom_center, "After the day", "An MOA moves to Archived Temporary Docs for 30 days; an ordinance does not."),
    ],
    "Archived Temporary Docs": [
        (A.top_center, "Past days' MOAs", "MOAs from earlier days, kept 30 days after their day."),
        (A.center, "Keep or delete", "Keep it 30 more days, or delete it for good. Nothing else here is deleted by hand."),
    ],
    "Members & Committees": [
        (A.top_center, "Term and members", "Add term sets the SB term. Add member gives a name and Position: Vice Mayor, Regular "
                                           "Member, SK Federation President, Liga President or IPMR."),
        (A.center, "Nobody is deleted", "When a member leaves, Edit member and set Left on. Their past votes and attendance stay."),
        (A.bottom_center, "Committees", "Add committee and choose its Chair. A committee that stops meeting is Deactivated, not removed."),
    ],
    "Sessions": [
        (A.top_center, "Sessions in the term", "Pick the SB term to see its sessions. Add session creates one as Regular or "
                                               "Special; each kind is numbered separately within the term."),
        (A.center, "The list", "Each session shows its date, how many attended, and its status: Draft (only staff see it), "
                               "Scheduled, then Held. An amber line warns when too few are present for a quorum."),
        (A.center, "Open one", "Click a session to take its attendance and order of business."),
    ],
    # One session, opened from the list.
    ONE_SESSION: [
        (A.top_center, "Its status", "Schedule it when the date is final, then Mark as held. Edit details until it is held; "
                                     "a Draft can be deleted."),
        (A.center, "Attendance", "Mark each member Present, Absent, Excused or On leave, or Mark the rest present, then Save "
                                 "attendance. A quorum warning shows when too few are present."),
        (A.center, "Order of business", "Add items, set their outcome and votes. Mark as held enters each measure's stage from its outcome."),
        (A.bottom_center, "After it is held", "Attendance and votes are corrected with a reason, and the earlier mark stays in the record."),
        (A.top_left, "All sessions", "Goes back to the list of sessions in the term."),
    ],
    "Users & Roles": [
        (A.top_right, "Create User", "Adds an Employee or SB Member account: their name and username, a temporary password, "
                                     "and their role, office and permissions. In the form, the ? beside its title explains each "
                                     "part and has its own Show me how."),
        (A.top_center, "User Accounts", "Every account with its Role (Administrator, Employee or SB Member), Office and "
                                        "Status. Search and filter to find one."),
        (A.center, "User actions", "The ⋮ on each user: View, Edit, Reset Password and Delete, plus Unlock Login "
                                   "and Login History when they apply. Edit changes their role, office, permissions and status: "
                                   "set someone who left to Inactive."),
        (A.bottom_center, "Offices", "Add Office with its Office Name and Office Code. Documents move between these offices."),
    ],
    "Active Sessions": [
        (A.top_center, "Signed-in sessions", "Who is signed in right now, and since when."),
        (A.center, "Revoke", "Signs that session out at once, e.g. a lost phone or a shared computer. Refresh reloads the list."),
    ],
    # A few grouped steps, top to bottom, that between them name every control on the screen.
    "Audit Logs": [
        (A.top_center, "The counts", "Total Activities, Today, This Week, This Month and Failed Actions (blocked or rejected, "
                                     "like a wrong password). They count the whole log, whatever the filters say."),
        (A.center, "Find an entry", "Search a user, an action or words in the details, and narrow it by Date Range, User, "
                                    "Module, Action and Status. Press Apply, or Enter in Search. Clear goes back to the last 30 days."),
        (A.center, "Read an entry", "One action a row, newest first: when, who, what, in which part of the system (Module), "
                                    "its details, and Success or Failed. Click a row to see all of it."),
        (A.bottom_center, "More pages", "Ten entries a page. Showing says which of how many match; the arrows and page numbers move between them."),
        (A.top_right, "Export and Refresh", "Export downloads audit_logs.csv: every entry your search and filters match, not just this "
                                            "page, e.g. for an inspection. Refresh loads the newest entries."),
    ],
    "Analytics": [
        (A.top_center, "The totals", "Total Documents, Active, Pending, Completed, Archived and Added This Month. Click "
                                     "Total Documents or Archived to open that list."),
        (A.center, "Document Status", "Every document by its current status, with how many have each one."),
        (A.center, "Monthly Activity", "How many documents were registered each month; the latest month is highlighted."),
        (A.center, "Processing", "Average processing time from registration to completion, how many are Awaiting action, "
                                 "the Longest pending one, and what was Completed and Archived this month."),
        (A.center, "The breakdowns", "By Document Type, By Category, and By Current Office: which office is holding the most right now."),
        (A.center, "Recently Registered", "The five latest documents added, with each one's status, type, office and date."),
        (A.top_right, "Refresh", "Loads the latest numbers."),
    ],
    "Announcements": [
        (A.top_center, "Homepage announcements", "What the public homepage shows under Announcements."),
        (A.bottom_center, "Edit the list", "Add announcement with a Title, Category and Date. Move up and Move down set the order; Remove drops one."),
        (A.bottom_center, "Save", "Nothing reaches the homepage until you press Save announcements."),
    ],
    "Feedback": [
        (A.top_center, "Tiles", "All, New, Read and Resolved. Click one to show only those."),
        (A.center, "Read a report", "Click a row to open it; a New one becomes Read. It shows who sent it, from which screen, "
                                    "and Open screenshot when they attached one."),
        (A.bottom_center, "Close it", "Mark resolved when it is handled, or Reopen it. Type and Status filters narrow the list."),
    ],
    # An Administrator's Settings, in a few grouped steps that between them name every control on it.
    # An Employee's Settings has fewer cards and its own tour (EMPLOYEE_SETTINGS).
    "Settings": [
        PROFILE_STEP,
        SECURITY_STEP,
        PREFERENCES_STEP,
        (A.center, "Administration", "Shortcuts to the pages that run the system: Users & Roles (accounts, permissions and "
                                     "offices), Active Sessions, Audit Logs and Homepage Announcements. Open goes there."),
        (A.center, "System Configuration", "The System tab. Organization Name and System Name, shown on the login page and public "
                                           "site, the contact details, the logo and Overdue after. Nothing changes until Save system "
                                           "settings. Once there is a System Owner, they set Maintenance Mode, Public Portal Enabled, "
                                           "Session Timeout, Max Upload Size and the file types, and this card only shows them."),
        (A.center, "Document Retention", "Also on System: how long each type is kept after it is archived (Keep for and Unit, or "
                                         "Permanent), then Save retention periods. Once there is a System Owner, they set it "
                                         "instead. Nothing is deleted on its own."),
        (A.center, "About", ABOUT_TEXT + " Share the System: the system's link and QR code; Copy link or Open QR image. System Information "
                            "shows whether the backend, database, document storage and backups work, and the last backup."),
    ],
    EMPLOYEE_SETTINGS: [
        (A.center, PROFILE_STEP[1], PROFILE_STEP[2] + " Your role, office and permissions are set by an Administrator."),
        SECURITY_STEP,
        PREFERENCES_STEP,
        (A.center, "About", ABOUT_TEXT + " " + SHARE_STEP[1] + ": " + SHARE_STEP[2]),
    ],
}
TOURS["My Account"] = [
    (A.top_center, "Your account", "Edit profile changes your name, email and phone number; Change password is beside it. "
                                   "Your role and office are set by an Administrator in Users & Roles."),
    (A.center, "The tabs", "Overview sums it all up. Personal info, Security (how your login is confirmed with Google) "
                           "and Access & permissions show each part in full."),
]


# The real section each "Show me how" step points at: the `data` tag set where the screen builds it.
# A step with no tag here, or whose section isn't on screen right now, lights up the whole screen ("tour-screen").
_DOCUMENT_TARGETS = ["tour-doc-register", "tour-doc-bulk", "tour-doc-print", "tour-doc-tiles", "tour-doc-search",
                     "tour-doc-filters", "tour-doc-clear", "tour-doc-rows", "tour-doc-first", "tour-doc-first",
                     "tour-doc-pages"]
TOUR_TARGETS = {
    "default": ["tour-menu", "tour-account", "tour-screen"],
    "Dashboard": ["tour-documents", "tour-users", "tour-bell"],
    "Office Dashboard": ["tour-office-kpis", "tour-office-incoming", "tour-office-hold", "tour-office-passed"],
    ALL_OFFICES: ["tour-offices-list", "tour-offices-first", "tour-offices-refresh"],
    "QR Tracking": ["tour-qr-scan", "tour-qr-tiles", "tour-qr-transit", "tour-qr-activity"],
    "Archived": ["tour-doc-rows", "tour-doc-search", "tour-doc-filters", "tour-doc-clear", "tour-doc-first", "tour-doc-first",
                 "tour-doc-pages"],
    "Quasi-Judicial Documents": ["tour-qj-rows", "tour-qj-tiles", "tour-qj-filters"],
    "Documents for SB Members": ["tour-day-pick", "tour-day-list", "tour-day-archive"],
    "Archived Temporary Docs": ["tour-temp-archive", "tour-temp-rows"],
    "Members & Committees": ["tour-council-term", "tour-council-members", "tour-council-committees"],
    "Sessions": ["tour-sessions-term", "tour-sessions-rows", "tour-sessions-first"],
    ONE_SESSION: ["tour-session-status", "tour-session-attendance", "tour-session-business", "tour-session-attendance",
                  "tour-session-back"],
    "Users & Roles": ["tour-users-create", "tour-users-accounts", "tour-users-actions", "tour-users-offices"],
    "Active Sessions": ["tour-active-sessions", "tour-active-sessions"],
    "Audit Logs": ["tour-audit-counts", "tour-audit-filters", "tour-audit-results", "tour-audit-pages", "tour-audit-top"],
    "Analytics": ["tour-analytics-totals", "tour-analytics-status", "tour-analytics-monthly", "tour-analytics-processing",
                  "tour-analytics-breakdowns", "tour-analytics-recent", "tour-analytics-refresh"],
    "Announcements": ["tour-ann-list", "tour-ann-add", "tour-ann-save"],
    "Feedback": ["tour-fb-tiles", "tour-fb-rows", "tour-fb-filters"],
    "Settings": ["tour-settings-my-profile", "tour-settings-password-&-sign-in", "tour-settings-preferences",
                 "tour-settings-administration", "tour-settings-system-configuration", "tour-settings-document-retention",
                 "tour-settings-about-this-system"],
    EMPLOYEE_SETTINGS: ["tour-settings-my-profile", "tour-settings-password-&-sign-in", "tour-settings-preferences",
                        "tour-settings-about-this-system"],
    "My Account": ["tour-account-header", "tour-account-tabs"],
}

# ---------- The Member Workspace (SB Members): its own articles, tours and What's new ----------
MEMBER_SCREENS_FOR = {
    "Your dashboard": {"Dashboard"},
    "Today's and upcoming documents": {"Today's Documents", "Upcoming Documents", "Dashboard"},
    "Opening and downloading files": {"Today's Documents", "Upcoming Documents"},
    "Sessions and attendance": {"Sessions", "Dashboard"},
    "Your account and settings": {"Settings", "My Account"},
    "Getting help": {"Help", "Send Feedback"},
}
MEMBER_ARTICLES = [{"title": title, "steps": steps, "screens": MEMBER_SCREENS_FOR.get(title, set())}
                   for title, steps in HELP["member"]["guides"]]
MEMBER_WHATS_NEW = [
    ("Dec 18", "Settings", "Settings, under Account in the menu: your profile, password, devices, login history and preferences."),
    ("Dec 18", "Help drawer", "Press ? or F1 on any screen for help about it, a guided tour, and a way to report a problem."),
]
MEMBER_ONE_SESSION = "Sessions · One session · Member"
MEMBER_SETTINGS_STEPS = [
    (A.center, "Your profile", "The Profile tab, first along the top: your name, email, phone, username, role and position. "
                               "Edit profile changes your name, email and phone. Email Not verified? Verify with Google, then Check again."),
    (A.center, "Security", "Change password signs you out on every other device. Your Devices: where you are signed in, and "
                           "Sign out of all other devices. Login History: your latest sign-ins. One you don't recognise? "
                           "Change your password."),
    (A.center, "Preferences", "Only for you, on every device: Font Size, Appearance (Night mode in the menu under your name "
                              "changes it too), Sidebar, Guided Tours, and Date and Time Format. Restore defaults undoes them."),
    (A.center, "About", "About This System: its name, version and technical support contact. Open user manual shows the "
                        "members' guides; Privacy notice and Terms of use open in the browser."),
]
MEMBER_TOURS = {
    "default": [
        (A.center_left, "The menu", "Your screens are on the left: Dashboard, Today's Documents, Upcoming Documents and "
                                    "Sessions, then Help, Send Feedback and Settings."),
        (A.top_right, "Help and account", "The ? opens help for the screen you are on. Your name opens My account, Night mode and Log out."),
        (A.center, "This screen", "Everything for this task is here. Press ? or F1 any time for help about it."),
    ],
    "Dashboard": [
        (A.top_center, "Your briefing", "Today's date, your name, and your position and term in the council."),
        (A.center, "Next session", "The next session not yet held: its date, how many days away, whether it is Scheduled, and how "
                                   "many items are in its order of business. See the sessions opens Sessions."),
        (A.center, "Today's documents", "The first few documents set for you today. Click one to open its PDF; See all opens "
                                        "Today's Documents."),
        (A.center, "Coming up", "Documents set for the next days, with View PDF and Download. See all upcoming documents opens the full list."),
    ],
    "Today's Documents": [
        (A.top_center, "Today's list", "The documents the SB Secretariat set for you today, under today's date. The list checks "
                                       "for new ones by itself every 30 seconds; Refresh checks now."),
        (A.center, "Each document", "Its type, number and tracking number, and any note from the Secretariat. View PDF opens "
                                    "the file in your browser; Download saves it. No file means it isn't attached yet."),
    ],
    "Upcoming Documents": [
        (A.top_center, "The coming days", "Documents set for later days, so you can read them ahead of time."),
        (A.center, "Each day", "Its date, how many days away, and its documents in order. View PDF opens a file; Download saves it."),
    ],
    "Sessions": [
        (A.top_center, "Sessions in the term", "Pick the SB term to see its sessions, Regular and Special."),
        (A.center, "The list", "Each session with its date, how many attended, and whether it is Scheduled or Held."),
        (A.center, "Open one", "Click a session to see its attendance and order of business. You can read them; the "
                               "SB Secretariat records them."),
    ],
    MEMBER_ONE_SESSION: [
        (A.top_center, "The session", "Its date, its status (Scheduled or Held) and whether enough members are present for a quorum."),
        (A.center, "Attendance", "Who was Present, Absent, Excused or On leave, as the SB Secretariat recorded it."),
        (A.center, "Order of business", "The items taken up, with their outcome and votes once the session is held."),
        (A.top_left, "All sessions", "Goes back to the list of sessions in the term."),
    ],
    "Send Feedback": [
        (A.center, "What kind", "Bug, Suggestion or Question. The line under it says what to write for that kind."),
        (A.center, "Your message", "Write it here, up to 5000 characters. For a bug: what you did, what you expected and what happened instead."),
        (A.center, "A screenshot", "Optional: Add a screenshot attaches a JPG or PNG of what you saw."),
        (A.center, "Send it", "Send feedback sends it to the Sangguniang Bayan office. A thank-you line shows once it is sent."),
    ],
    "Settings": MEMBER_SETTINGS_STEPS,
    "My Account": MEMBER_SETTINGS_STEPS,
}
_MEMBER_SETTINGS_TARGETS = ["tour-settings-my-profile", "tour-settings-password-&-sign-in", "tour-settings-preferences",
                            "tour-settings-about-this-system"]
MEMBER_TOUR_TARGETS = {
    "default": ["tour-menu", "tour-account", "tour-screen"],
    "Dashboard": ["tour-member-greeting", "tour-member-next-session", "tour-member-today", "tour-member-upcoming"],
    "Today's Documents": ["tour-member-today-header", "tour-member-today-list"],
    "Upcoming Documents": ["tour-member-upcoming-header", "tour-member-upcoming-days"],
    "Sessions": ["tour-sessions-term", "tour-sessions-rows", "tour-sessions-first"],
    MEMBER_ONE_SESSION: ["tour-session-status", "tour-session-attendance", "tour-session-business", "tour-session-back"],
    "Send Feedback": ["tour-feedback-kind", "tour-feedback-message", "tour-feedback-screenshot", "tour-feedback-send"],
    "Settings": _MEMBER_SETTINGS_TARGETS,
    "My Account": _MEMBER_SETTINGS_TARGETS,
}


# The System Owner app (frontend/owner, #206): its articles, tours and What's new. No Report tab: owners run the system.
OWNER_ARTICLES = [{"title": title, "steps": steps, "screens": screens} for title, screens, steps in [
    ("Checking the system", {"Status"}, [
        "Status shows a tile for the database, document storage, backups, the audit log, Google sign-in and the public portal.",
        "Green is working. Amber needs a look: the tile says why. Red is not working. Check again reloads them.",
    ]),
    ("Maintenance Mode and the public portal", {"Status"}, [
        "Maintenance Mode on: only System Owners can sign in. Everyone else, Administrators too, is signed out at their next click.",
        "Public portal off: the public homepage and QR tracking close. Staff can still sign in.",
        "Each switch asks you to confirm first, and every change is in the Owner log.",
    ]),
    ("Administrator accounts", {"Administrators"}, [
        "Add Administrator: their name, username, own Gmail and a temporary password. Give them the password in person.",
        "At first sign-in they verify the Gmail with Google, then choose their own password.",
        "Unlock lets a locked-out Administrator try again. Disable (type DISABLE) signs them out everywhere; Enable lets them back.",
        "The last active Administrator can't be disabled: add another one first. Employees and SB Members are managed by the Administrators.",
    ]),
    ("Backups and restoring", {"Backups"}, [
        "Every backup is listed with its date, whether it was nightly or manual, and whether it was copied to the mirror.",
        "Back up now makes a manual backup. Manual backups are kept until someone deletes them; nightly ones for 14 days.",
        "Restore puts everything back as it was at that backup: documents, accounts (yours too) and settings. Type RESTORE to confirm.",
        "Before a restore, Maintenance Mode turns on and a backup of right now is made: restoring that one undoes it. "
        "Close the app on the other laptops first. Afterwards everyone signs in again and Maintenance Mode stays on until you turn it off.",
    ]),
    ("Technical settings", {"Settings"}, [
        "Session timeout: staff are signed out after this long without a click.",
        "Largest upload, and which file types besides PDF staff may upload. Turning a type off stops new uploads only.",
        "Keeping archived documents: how long each type is kept after it is archived, or Permanent. Nothing is deleted on its own.",
        "Press Save settings. Branding, offices and document types stay with the Administrators.",
    ]),
    ("The Owner log", {"Owner log"}, [
        "Everything a System Owner did, newest first: sign-ins, switches, accounts, backups, restores and settings.",
        "Choose the period and the kind to narrow it. Administrators read the same list in Audit Logs; nobody can change or delete it.",
    ]),
]]
OWNER_WHATS_NEW = [
    ("Dec 26", "Help", "Press ? or F1 on any owner screen for help about it and a guided tour."),
    ("Dec 26", "Backups and restore", "Back up now, the list of backups, and Restore, which backs up first so it can be undone."),
    ("Dec 26", "Owner log", "Every owner action, readable by Administrators in Audit Logs."),
]
OWNER_TOURS = {
    "default": [
        (A.center_left, "The menu", "Your screens: Status, Administrators, Backups, Settings and the Owner log. Log out is at the bottom."),
        (A.top_right, "Help", "The ? opens help for the screen you are on."),
    ],
    "Status": [
        (A.center, "Health tiles", "One tile each for the database, storage, backups, the audit log, Google sign-in and the "
                                   "public portal. Amber or red says what needs a look."),
        (A.center, "The two switches", "Maintenance Mode lets only System Owners in. Public portal opens or closes the homepage and "
                                       "QR tracking. Each asks you to confirm first."),
        (A.top_right, "Check again", "Reloads the tiles."),
    ],
    "Administrators": [
        (A.top_right, "Add Administrator", "Name, username, their own Gmail and a temporary password. At first sign-in they verify "
                                           "the Gmail, then choose their own password."),
        (A.center, "The list", "Each Administrator with their status and last sign-in. Unlock, Disable (type DISABLE) and Enable. "
                               "The last active one can't be disabled."),
    ],
    "Backups": [
        (A.top_right, "Back up now", "Makes a manual backup and copies it to the mirror. It can take a few minutes."),
        (A.center, "The backups", "Newest first: when, nightly or manual, whether it was mirrored. Restore puts everything back as it "
                                  "was then, after a backup of right now so you can undo it. Type RESTORE to confirm."),
    ],
    "Settings": [
        (A.center, "Sign-in", "Session timeout: staff are signed out after this long without a click."),
        (A.center, "Uploads", "The largest file staff may upload, and which types besides PDF."),
        (A.center, "Keeping archived documents", "How long each type is kept after it is archived. Then press Save settings."),
    ],
    "Owner log": [
        (A.center, "Narrow it", "Choose the period and the kind of action."),
        (A.center, "The entries", "Who, when and what, newest first. Administrators can read this list; nobody can change it."),
    ],
}
OWNER_TOUR_TARGETS = {
    "default": ["tour-owner-menu", "tour-owner-help"],
    "Status": ["tour-owner-tiles", "tour-owner-switches", "tour-owner-check"],
    "Administrators": ["tour-owner-add", "tour-owner-admins"],
    "Backups": ["tour-owner-backup-now", "tour-owner-backups"],
    "Settings": ["tour-owner-sign-in", "tour-owner-uploads", "tour-owner-retention"],
    "Owner log": ["tour-owner-log-filters", "tour-owner-log-rows"],
}


def children(root):
    """A control's children: its .controls and .content, and a table's cells (a DataCell holds its own .content)."""
    kids = list(getattr(root, "controls", None) or [])
    if isinstance(getattr(root, "content", None), ft.Control):
        kids.append(root.content)
    if isinstance(root, ft.DataTable):
        kids += [cell for row in root.rows or [] for cell in row.cells or []]
    return kids


def card_corner(where):
    """Where a step's card sits while its section is lit up: bottom right, out of the way, except for a step about
    the bottom of the screen (its `where` is a bottom one). The screen scrolls such a section down to the bottom
    edge, where a bottom-right card would cover it (Announcements' Add and Save buttons), so its card goes top right."""
    return ft.alignment.top_right if getattr(where, "y", 0) >= 1 else ft.alignment.bottom_right


def walk(root):
    """Every control under `root`, itself first, through .controls, .content and table cells."""
    yield root
    for kid in children(root):
        yield from walk(kid)


def click_handlers(control):
    """The functions a click on `control` runs. Flet 0.21 keeps a Container's in an EventHandler, which has no
    public way to call them without a browser event."""
    handler = getattr(control, "on_click", None)
    if callable(handler):
        return [handler]
    return list(getattr(handler, "_EventHandler__handlers", None) or [])


def find_path(root, key):
    """[root, ..., control tagged with this name], or None. Walks .controls, .content and table cells, skipping
    hidden controls.

    Screens tag a tour's sections with `data="tour-..."`, not a Flet key: Flet 0.21 gives a keyed control a new
    key on every redraw, so its browser side is rebuilt from scratch each time (a keyed screen loses its scroll)."""
    if getattr(root, "visible", True) is False:
        return None
    if getattr(root, "data", None) == key:
        return [root]
    for kid in children(root):
        path = find_path(kid, key)
        if path:
            return [root, *path]
    return None


def _documents_tour(screen):
    kind = {"Ordinances": "ordinances", "Resolutions": "resolutions", "Letter Requests": "letter requests"}.get(screen, "documents")
    filters = "Type, Status, Office, Public option and From/To year"
    if screen in ("Documents", "Ordinances", "Resolutions"):
        filters = filters.replace("Status,", "Status, Stage,")
    if screen in ("Ordinances", "Resolutions", "Letter Requests"):
        filters = filters.replace("Type, ", "")  # a type's own page lists only that type
    return [
        (A.top_right, "Register document", f"Adds one of the {kind}: fill in the form and attach its scanned file. "
                                           "Every new one is Okay for public unless you switch that off."),
        (A.top_right, "Multiple registration", f"Adds several {kind} at once: pick the files, fill in one form for all of them."),
        (A.top_right, "Print list", "Prints the list as you see it now, with your search and filters."),
        (A.top_center, "Count tiles", "Active documents, In transit (sent, not yet received), Public, and No file attached "
                                      "(missing the scanned copy). Click a tile to show only those; Show all clears it."),
        (A.center, "Search", "Type a tracking number, title, number, author or office: the list narrows as you type."),
        (A.center, "Filters", f"Narrow the list by {filters}. Sort puts the newest or oldest number first, or the "
                              "recently updated."),
        (A.center, "Clear filters", "Puts the search and every filter back to the start."),
        (A.center, "Several at once", "Tick rows, or the box at the top to Select this page, then Download QR labels or Archive selected."),
        (A.bottom_center, "Open one", "Click a row to open its details."),
        (A.bottom_center, "More pages", "A long list is split into pages: move between them here."),
    ]


def _version():
    try:
        return subprocess.run(["git", "describe", "--always", "--dirty"], capture_output=True, text=True, timeout=3,
                              cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip() or "unknown"
    except Exception:
        return "unknown"


VERSION = _version()


def system_status():
    """(reachable, words) for the backend."""
    try:
        response = requests.get(f"{BACKEND_URL}/health", timeout=3)
        return response.ok, "Connected" if response.ok else f"The server answered {response.status_code}"
    except requests.RequestException:
        return False, "Can't reach the server"


def _articles(audience):
    return {"member": MEMBER_ARTICLES, "owner": OWNER_ARTICLES}.get(audience, ARTICLES)


def articles_for(screen, audience="staff"):
    """The articles for `screen`; "member" is the Member Workspace's, "staff" the staff app's."""
    articles = _articles(audience)
    return [a for a in articles if screen in a["screens"]] or articles[:3]


def search_articles(text, audience="staff"):
    text = (text or "").strip().lower()
    if not text:
        return []
    return [a for a in _articles(audience) if text in a["title"].lower() or any(text in step.lower() for step in a["steps"])]


def targets_for(screen, audience="staff"):
    if audience == "owner":
        return OWNER_TOUR_TARGETS.get(screen, OWNER_TOUR_TARGETS["default"])
    if audience == "member":
        return MEMBER_TOUR_TARGETS.get(screen, MEMBER_TOUR_TARGETS["default"])
    if screen in DOCUMENT_LISTS:
        return _DOCUMENT_TARGETS
    return TOUR_TARGETS.get("Archived" if screen in ARCHIVED_LISTS else screen, TOUR_TARGETS["default"])


DETAILS_STEP = "In its details"


class DetailsStage(ft.Container):
    """Stands in for the Document details dialog during the tour: a Flet dialog is drawn above the page's
    overlay, so the real one would cover the tour card. open_document_details fills it like the dialog."""

    @property
    def open(self):
        return self.visible

    @open.setter
    def open(self, value):
        self.visible = bool(value)


# The buttons a document's details can have, in groups, each with what it does. The tour's "What you can do"
# step names only the buttons the opened details have, so only what this user may do with that document.
DETAILS_BUTTONS = [
    {"Receive": "Receive confirms your office has the paper copy", "Pass on": "Pass on sends it to another office",
     "Record action": "Record action notes what your office did with it"},
    {"Preview": "Preview opens its PDF", "Download": "Download saves its file", "Print": "Print prints its PDF",
     "Attach file": "Attach file uploads its scanned copy", "Replace file": "Replace file puts in a new scanned copy"},
    {"Edit": "Edit changes its details", "Make public": "Make public shows it on the public website",
     "Make private": "Make private takes it off the public website"},
    {"Archive": "Archive takes it out of the active list", "Restore": "Restore puts it back in the active list",
     "Keep longer or delete": "Keep longer or delete decides on an expired one",
     "Delete permanently": "Delete permanently removes it for good"},
]


def details_parts(tags, can=None):
    """The tour's steps for opened details, as (title, text, target), from the tags of the parts they have."""
    can = can or (lambda _: True)
    has = lambda tag: tag in tags
    where = "The office that holds it now, or the office it is on its way to, and for how long."
    if has("tour-det-tracking"):
        where += " Your office does not hold it: you can follow where it goes, but not open it."
    if has("tour-det-pass"):
        where += " Pass it on from the Office Dashboard."
    parts = [("Where it is", where, "tour-det-where")] if has("tour-det-where") else []
    lines = ["; ".join(text for label, text in group.items() if has(f"tour-det:{label}")) for group in DETAILS_BUTTONS]
    if any(lines):
        parts.append(("What you can do", "\n".join(f"{line}." for line in lines if line), "tour-det-actions"))
    if has("tour-det-about"):
        about = ["Its type, number, office, who it is referred to, author, dates and file"]
        about += [extra for tag, extra in (("tour-det-qr", "its QR code, printed on its label for scanning"),
                                           ("tour-det-description", "what it is about"),
                                           ("tour-det-remarks", "remarks added over time")) if has(tag)]
        parts.append(("About it", ", ".join(about[:-1]) + (" and " if len(about) > 1 else "") + about[-1] + ".", "tour-det-about"))
    if has("tour-det-stage"):
        parts.append(("Stage", "Where the ordinance or resolution stands in the council, and its history."
                      + (" Change stage moves it on; Correct a mistake sets any stage, with a reason." if can("change_measure_stage") else ""),
                      "tour-det-stage"))
    if has("tour-det-trail"):
        parts.append(("Trail", "Every move and action recorded for it, newest first.", "tour-det-trail"))
    return parts


def details_step(can, archived):
    """The document lists' step about a document's details: only the buttons this user's permissions give them."""
    can = can or (lambda _: True)
    view = [name for name, shown in (("Preview", can("download_documents") or can("print_documents")),
                                     ("Download", can("download_documents")), ("Print", can("print_documents"))) if shown]
    parts = ["Where it is now, what it is, its QR code, and a trail of every move."]
    if view:
        parts.append(f"{', '.join(view[:-1])} or {view[-1]} its PDF." if len(view) > 1 else f"{view[0]} its PDF.")
    if archived:
        if can("restore_documents"):
            parts.append("Restore puts it back in the active list.")
        if can("delete_documents"):
            parts.append("Keep longer or delete decides on an expired one; Delete permanently cannot be undone.")
    else:
        if can("manage_public_visibility"):
            parts.append("Make public or Make private puts it on, or takes it off, the public website.")
        if can("edit_documents"):
            parts.append("Edit changes its details; Attach file or Replace file uploads its scanned copy.")
        if can("change_measure_stage"):
            parts.append("Change stage moves an ordinance or resolution on; Correct a mistake fixes a wrong stage, with a reason.")
        if can("archive_documents"):
            parts.append("Archive takes it out of the active list.")
        parts.append("When your office holds it, Record action notes what was done; pass it on from the Office Dashboard.")
    return (A.bottom_center, DETAILS_STEP, "\n".join(parts))


def tour_for(screen, can=None, audience="staff"):
    """`can(permission)` says whether the user has a permission; without it every step shows everything."""
    if audience == "owner":
        return OWNER_TOURS.get(screen, OWNER_TOURS["default"])
    if audience == "member":
        return MEMBER_TOURS.get(screen, MEMBER_TOURS["default"])
    archived = screen in ARCHIVED_LISTS or screen == "Archived"
    if screen in DOCUMENT_LISTS:
        steps = _documents_tour(screen)
    else:
        steps = TOURS.get("Archived" if archived else screen, TOURS["default"])
    if screen in DOCUMENT_LISTS or archived:
        steps = [*steps[:-1], details_step(can, archived), steps[-1]]  # just before More pages
    if screen == "Audit Logs" and can and not can("export_audit_logs"):  # no Export button for them
        steps = [*steps[:-1], (A.top_right, "Refresh", "Loads the newest entries. Downloading the log needs the "
                                                       "Download the audit log permission: ask the Administrator.")]
    return steps


def mount(page, *, screen, user, role, is_dark, send_feedback, scroller=None, can=None, details_surface=None,
          save_tours_seen=None, audience="staff"):
    """`save_tours_seen(text)` keeps the screens whose tour already played; without it tours never start by themselves.
    `audience` "member" gives the Member Workspace's articles, tours and What's new."""
    """The help layer for one drawn workspace.

    `screen()` names the open screen; `send_feedback(payload)` returns (True, body) or (False, message).
    `can(permission)` limits what the tour explains to what the user may do.
    `details_surface` is a dict the app reads a document's details dialog from ("dialog"); the details step puts
    its stand-in there, opens the highlighted row as a click would, and so shows that document's real details.
    Returns {"button": the top bar's ?, "layer": a full-size Stack layer over the screen, "screen_changed": fn, "keys": fn}.
    """
    ink = ft.Colors.BLUE_GREY_50 if is_dark else "#10233f"
    body = ft.Colors.BLUE_GREY_100 if is_dark else ft.Colors.BLUE_GREY_800
    muted = ft.Colors.BLUE_GREY_300 if is_dark else ft.Colors.BLUE_GREY_500
    surface = ft.Colors.GREY_900 if is_dark else ft.Colors.WHITE
    line = ft.Colors.BLUE_GREY_700 if is_dark else ft.Colors.BLUE_GREY_100
    accent = ft.Colors.BLUE_300 if is_dark else ft.Colors.BLUE_700
    tint = ft.Colors.with_opacity(0.08, ft.Colors.BLUE_700)
    # What's new stays read for the rest of the session, across screens.
    # "steps" are the running tour's (where, title, text, target); the details step grows into one per part.
    state = {"open": False, "tab": "screen", "article": None, "tour": None, "steps": []}
    fx = {"undo": [], "card": None, "steps": 0}  # the tour's changes to the real screen, undone after each step

    layer = ft.Stack([], left=0, top=0, right=0, bottom=0)
    # The tour dims the whole window, sidebar included, so it sits on the page's overlay, not in the screen.
    tour_box = ft.Stack([], left=0, top=0, right=0, bottom=0, data="help-tour")
    stage = DetailsStage(visible=False, alignment=ft.alignment.center, padding=40, left=0, top=0, right=0, bottom=0)
    new_dot = ft.Container(width=9, height=9, border_radius=5, bgcolor=ft.Colors.RED_500, right=8, top=8,
                           visible=not getattr(page, "help_seen_new", False))
    button = ft.Stack([ft.IconButton(ft.Icons.HELP_OUTLINE, tooltip="Help (F1)", icon_color=accent, on_click=lambda _: toggle()), new_dot])
    # It opens and closes like the notification card: it fades, slides and grows out of the top-right corner.
    drawer = ft.Container(width=420, top=0, right=0, bottom=0, bgcolor=surface, border=ft.Border(left=ft.BorderSide(1, line)), padding=16,
                          shadow=ft.BoxShadow(blur_radius=24, color=ft.Colors.with_opacity(0.2, ft.Colors.BLACK)),
                          visible=False, opacity=0, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                          animate_opacity=ft.Animation(200, ft.AnimationCurve.EASE_OUT),
                          animate_offset=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC),
                          animate_scale=ft.Animation(PANEL_ANIMATION_MS, ft.AnimationCurve.EASE_OUT_CUBIC))
    # No scrim: the screen beside the drawer stays usable, but the drawer itself must swallow clicks
    # (a TransparentPointer let them reach the top-bar buttons behind it). Built once, so the animation plays.
    layer.controls = [drawer]
    moves = {"token": 0}
    # The search box lives across redraws, so typing never loses focus; only its results are rebuilt.
    search_box = ft.TextField(hint_text="Search help", prefix_icon=ft.Icons.SEARCH, dense=True)
    search_results = ft.Column(spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def chip(text):
        return ft.Container(ft.Text(text, size=11, weight=ft.FontWeight.W_600, color=accent), bgcolor=ft.Colors.with_opacity(0.12, accent),
                            border_radius=10, padding=ft.Padding(8, 3, 8, 3))

    def article_card(article):
        return ft.Container(
            ft.Row([ft.Icon(ft.Icons.ARTICLE_OUTLINED, color=accent, size=20),
                    ft.Column([ft.Text(article["title"], size=13, weight=ft.FontWeight.W_600, color=ink),
                               ft.Text(article["steps"][0], size=11, color=muted, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)], spacing=2, expand=True),
                    ft.Icon(ft.Icons.CHEVRON_RIGHT, color=muted, size=18)], spacing=10),
            padding=10, border_radius=10, border=ft.border.all(1, line), ink=True, on_click=lambda _: open_article(article),
        )

    def reader(article):
        return ft.Column([
            ft.TextButton("Back", icon=ft.Icons.ARROW_BACK, on_click=lambda _: open_article(None)),
            ft.Text(article["title"], size=17, weight=ft.FontWeight.BOLD, color=ink),
            *[ft.Row([ft.Container(ft.Text(str(n), size=11, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE), width=22, height=22,
                                   border_radius=11, bgcolor=accent, alignment=ft.alignment.center),
                      ft.Text(step, size=13, color=body, expand=True)], vertical_alignment=ft.CrossAxisAlignment.START, spacing=10)
              for n, step in enumerate(article["steps"], start=1)],
        ], spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    def this_screen():
        name = screen()
        tours_on = preferences.get(page, "guided_tours") == "Enable"  # Settings -> Preferences
        return ft.Column([
            *([] if not tours_on else [ft.Container(
                ft.Row([ft.Icon(ft.Icons.TOUR_OUTLINED, color=ft.Colors.WHITE),
                        ft.Column([ft.Text("Show me how this screen works", size=14, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
                                   ft.Text(f"A short tour of {name}", size=12, color=ft.Colors.with_opacity(0.85, ft.Colors.WHITE))],
                                  spacing=2, expand=True),
                        ft.Icon(ft.Icons.PLAY_ARROW, color=ft.Colors.WHITE)], spacing=12),
                padding=14, border_radius=12, bgcolor=ft.Colors.BLUE_700, ink=True, on_click=lambda _: start_tour())]),
            ft.Text(f"Help for {name}", size=13, color=muted),
            *[article_card(a) for a in articles_for(name, audience)],
        ], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def fill_results():
        found = search_articles(search_box.value, audience)
        search_results.controls = [article_card(a) for a in found] or [
            ft.Text("Type a word like pass, public or archive." if not (search_box.value or "").strip() else "Nothing matches.", size=12, color=muted)]

    def typed(_):
        fill_results()
        page.update()

    search_box.on_change = search_box.on_submit = typed

    def whats_new():
        page.help_seen_new = True
        new_dot.visible = False
        return ft.Column([ft.Container(ft.Column([ft.Row([chip(day), ft.Text(title, size=13, weight=ft.FontWeight.W_600, color=ink)], spacing=8),
                                                  ft.Text(text, size=12, color=body)], spacing=4),
                                       padding=10, border_radius=10, border=ft.border.all(1, line))
                          for day, title, text in {"member": MEMBER_WHATS_NEW, "owner": OWNER_WHATS_NEW}.get(audience, WHATS_NEW)], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def status_about():
        ok, words = system_status()
        copied = ft.Text("", size=11, color=ft.Colors.GREEN_700)

        def copy(_):
            page.set_clipboard(json.dumps({
                "at": datetime.now().isoformat(timespec="seconds"), "version": VERSION, "user": user, "role": role,
                "screen": screen(), "server": BACKEND_URL, "server_ok": ok, "server_status": words,
                "os": platform.platform(), "python": platform.python_version(), "flet": getattr(ft, "__version__", "?"),
                "window": [getattr(page, "width", None), getattr(page, "height", None)],
            }, indent=2))
            copied.value = "Copied. Paste it in your message to IT."
            page.update()

        return ft.Column([
            ft.Row([ft.Icon(ft.Icons.CIRCLE, size=12, color=ft.Colors.GREEN_600 if ok else ft.Colors.RED_600),
                    ft.Text(f"System: {words}", size=13, weight=ft.FontWeight.W_600, color=ink)], spacing=8),
            ft.Divider(height=1),
            ft.Text("About", size=14, weight=ft.FontWeight.BOLD, color=ink),
            ft.Text(f"SB Tolosa Document Tracking\nVersion {VERSION}", size=12, color=body),
            ft.Divider(height=1),
            ft.Text("Keyboard shortcuts", size=14, weight=ft.FontWeight.BOLD, color=ink),
            *[ft.Row([ft.Container(ft.Text(keys, size=11, color=ink, weight=ft.FontWeight.W_600), bgcolor=tint, border_radius=6,
                                   padding=ft.Padding(6, 2, 6, 2), width=170), ft.Text(what, size=12, color=body)]) for keys, what in SHORTCUTS],
            ft.Divider(height=1),
            ft.OutlinedButton("Copy diagnostics for IT", icon=ft.Icons.BUG_REPORT_OUTLINED, on_click=copy),
            copied,
        ], spacing=8, scroll=ft.ScrollMode.AUTO, expand=True)

    def report():
        where = screen()
        return ft.Column([
            ft.Text("Sent along with your report, so you don't have to explain where you are:", size=12, color=muted),
            ft.Row([chip(f"User: {user}"), chip(f"Role: {role or '-'}"), chip(f"Screen: {where}"), chip(f"Version: {VERSION}")],
                   wrap=True, spacing=6, run_spacing=6),
            feedback_form(page, send_feedback, screen=f"{'SB Member app' if audience == 'member' else 'Staff app'} · {where} · {VERSION}", body_color=body, muted_color=muted),
        ], spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    tabs = [("screen", "This screen", this_screen), ("search", "Search", None), ("new", "What's new", whats_new),
            ("status", "Status & about", status_about), *([] if audience == "owner" else [("report", "Report", report)])]

    def fill_drawer():
        tab_row = ft.Row([(ft.FilledTonalButton if state["tab"] == key else ft.TextButton)(label, on_click=lambda _, k=key: set_tab(k))
                          for key, label, _ in tabs], wrap=True, spacing=2, run_spacing=2)
        if state["article"]:
            inner = reader(state["article"])
        elif state["tab"] == "search":
            fill_results()
            inner = ft.Column([search_box, search_results], spacing=8, expand=True)
        else:
            inner = next(build for key, _, build in tabs if key == state["tab"])()
        drawer.content = ft.Column([
            ft.Row([ft.Icon(ft.Icons.HELP_OUTLINE, color=accent), ft.Text("Help", size=18, weight=ft.FontWeight.BOLD, color=ink, expand=True),
                    ft.IconButton(ft.Icons.CLOSE, tooltip="Close (Esc)", on_click=lambda _: close())]),
            tab_row, ft.Divider(height=1), inner,
        ], spacing=8, expand=True)

    # ---------- The tour: each step scrolls to the real section it talks about, lights it up and fades the rest ----------
    GLOW = ft.Colors.AMBER_400
    NAVY = "#0b3a78"

    def keep(ctrl, *names):
        """Remember these properties so the step's changes to the real screen can be undone."""
        saved = {n: getattr(ctrl, n, None) for n in names}
        fx["undo"].append(lambda: [setattr(ctrl, n, v) for n, v in saved.items()])

    def clear_fx():
        for undo in reversed(fx["undo"]):
            undo()
        fx["undo"].clear()

    def tour_screen():
        """The open screen, telling the Office Dashboard's list of every office apart from one office's queue,
        the list of sessions apart from one open session, and an Employee's Settings apart from an Administrator's."""
        name = screen()
        if audience == "owner":
            return name
        if audience == "member":
            opened = name == "Sessions" and not any(find_path(root, "tour-sessions-list") for root in getattr(page, "controls", []))
            return MEMBER_ONE_SESSION if opened else name
        if name == "Office Dashboard" and any(find_path(root, "tour-offices-list") for root in getattr(page, "controls", [])):
            return ALL_OFFICES
        if name == "Sessions" and not any(find_path(root, "tour-sessions-list") for root in getattr(page, "controls", [])):
            return ONE_SESSION
        # Only an Administrator's Settings has System Configuration: on screen, or named by the tab it is on.
        if name == "Settings" and not any(
                find_path(root, "tour-settings-system-configuration")
                or any(isinstance(getattr(c, "data", None), tuple) and c.data[:1] == ("tour-tab",)
                       and "tour-settings-system-configuration" in c.data for c in walk(root))
                for root in getattr(page, "controls", [])):
            return EMPLOYEE_SETTINGS
        return name

    def step_info():
        steps, index = state["steps"], state["tour"]
        return (steps, index, *steps[index])

    def dots(index, count):
        return ft.Row([ft.Container(width=22 if n == index else 8, height=8, border_radius=4,
                                    bgcolor=GLOW if n <= index else ft.Colors.with_opacity(0.3, ft.Colors.WHITE),
                                    animate=ft.Animation(300, ft.AnimationCurve.EASE_OUT)) for n in range(count)], spacing=5)

    def tour_controls(found):
        steps, index, where, title, text, _ = step_info()
        last = index == len(steps) - 1
        card = ft.Container(ft.Column([
            dots(index, len(steps)),
            ft.Text(f"Step {index + 1} of {len(steps)}", size=11, color=ft.Colors.AMBER_200),
            ft.Text(title, size=16, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE),
            ft.Text(text, size=13, color=ft.Colors.WHITE),
            ft.Row([ft.TextButton("Skip tour", on_click=lambda _: end_tour(), style=ft.ButtonStyle(color=ft.Colors.BLUE_GREY_200)),
                    ft.Container(expand=True),
                    *([ft.OutlinedButton("Back", on_click=lambda _: move_tour(-1), style=ft.ButtonStyle(color=ft.Colors.WHITE))] if index else []),
                    ft.FilledButton("Done" if last else "Next", on_click=lambda _: move_tour(1))]),
        ], spacing=8, tight=True), width=340, bgcolor=NAVY, border_radius=14, padding=16, border=ft.border.all(2, ft.Colors.AMBER_300),
            shadow=ft.BoxShadow(blur_radius=30, color=ft.Colors.with_opacity(0.45, ft.Colors.BLACK)),
            # It starts low and see-through; light_up() slides it in.
            opacity=0, offset=ft.Offset(0, 0.15), animate_opacity=ft.Animation(250, ft.AnimationCurve.EASE_OUT),
            animate_offset=ft.Animation(420, ft.AnimationCurve.EASE_OUT_BACK))
        fx["card"] = card
        # With a target the screen around it fades instead, so the target stays bright; without one, the plain shade.
        # The bottom layer also catches clicks, so the screen can't be used mid-tour.
        # The details stage sits under that layer: it is shown, not used.
        return [stage, ft.Container(bgcolor=ft.Colors.with_opacity(0 if found else 0.45, ft.Colors.BLACK), left=0, top=0, right=0, bottom=0,
                             on_click=lambda _: None),
                ft.Container(card, alignment=card_corner(where) if found else where, padding=40, left=0, top=0, right=0, bottom=0)]

    def light_up(path):
        """Phase 1 turns the animations on, phase 2 makes the changes, so every change animates."""
        target = path[-1] if path else None
        faded = []
        if target is not None and len(path) > 1:
            # The target sits in a new glowing box for this step only. The box's key is new too: Flet 0.21 can
            # scroll only to a key its browser side built just now, so a screen's own long-lived key won't do.
            fx["steps"] += 1
            parent = path[-2]
            box = ft.Container(target, key=f"tour-step-{fx['steps']}", border_radius=getattr(target, "border_radius", None) or 12,
                               col=getattr(target, "col", None), expand=getattr(target, "expand", None))
            if target in (getattr(parent, "controls", None) or []):
                at = parent.controls.index(target)
                parent.controls[at] = box
                fx["undo"].append(lambda parent=parent, at=at, target=target: parent.controls.__setitem__(at, target))
            elif getattr(parent, "content", None) is target:
                parent.content = box
                fx["undo"].append(lambda parent=parent, target=target: setattr(parent, "content", target))
            path, target = [*path[:-1], box], box
        if target is not None:
            keep(target, "border", "shadow", "animate")
            target.animate = ft.Animation(350, ft.AnimationCurve.EASE_IN_OUT)
            # Everything not on the way to the target fades: sidebar, top bar, the other sections.
            outer = [c for c in getattr(page, "controls", []) if c is not path[0]]
            inner = [c for parent, child in zip(path, path[1:]) for c in (getattr(parent, "controls", None) or []) if c is not child]
            for c in outer + inner:
                keep(c, "opacity", "animate_opacity")
                c.animate_opacity = ft.Animation(350, ft.AnimationCurve.EASE_OUT)
                faded.append(c)
        page.update()
        time.sleep(0.05)
        if target is not None:
            target.border = ft.border.all(3, GLOW)
            # OUTER: the glow stays outside the box, so a see-through section (a table, a row of buttons) isn't tinted.
            target.shadow = ft.BoxShadow(spread_radius=4, blur_radius=28, color=ft.Colors.with_opacity(0.55, GLOW),
                                         blur_style=ft.ShadowBlurStyle.OUTER)
            for c in faded:
                c.opacity = 0.15
        fx["card"].opacity, fx["card"].offset = 1, ft.Offset(0, 0)
        page.update()
        return path

    def show_step():
        clear_fx()
        _, _, _, title, _, key = step_info()
        in_details = key.startswith("tour-det")
        if not in_details and title != DETAILS_STEP:
            stage.open = False
        path = None
        roots = getattr(page, "controls", [])
        if not in_details and not any(find_path(root, key) for root in roots):
            # A section on a tab that isn't open (Settings): open its tab, as clicking it would.
            tab = next((c for root in roots for c in walk(root)
                        if isinstance(getattr(c, "data", None), tuple) and c.data[:1] == ("tour-tab",) and key in c.data), None)
            for handler in click_handlers(tab) if tab else []:
                handler(None)
        # A part of the details is looked for in them; anything else on the screen, or else the whole screen
        # (e.g. a session isn't open).
        for wanted in (key,) if in_details else (key, "tour-screen"):
            path = next((p for p in (find_path(root, wanted) for root in ([stage] if in_details else getattr(page, "controls", []))) if p), None)
            if path:
                key = wanted
                break
        if path and title == DETAILS_STEP and key != "tour-screen" and not stage.open:
            open_details(path[-1])
        tour_box.controls = tour_controls(path)
        draw()
        path = light_up(path)
        if path:
            # The screen scrolls to it, or the details do when it is one of their parts.
            scrolls = scroller if scroller in path else next((c for c in reversed(path[:-1]) if getattr(c, "scroll", None) and c.page), None)
            if scrolls is not None:
                scrolls.scroll_to(key=path[-1].key, duration=700, curve=ft.AnimationCurve.EASE_IN_OUT_CUBIC)

    def open_details(row):
        """Opens the highlighted row's details in the stage, as clicking the row would."""
        opener = next((c for c in walk(row) if isinstance(c, ft.Container) and click_handlers(c)), None)
        if details_surface is None or opener is None:
            return
        details_surface["dialog"] = stage
        try:
            for handler in click_handlers(opener):
                handler(None)
        finally:
            details_surface["dialog"] = None
        if state["expanded"] or not stage.open:
            return
        # A few steps for the parts these details have, naming only the buttons this user has here.
        tags = {c.data for c in walk(stage) if str(getattr(c, "data", None) or "").startswith("tour-det")}
        parts = [(A.center, *part) for part in details_parts(tags, can)]
        if parts:
            index = state["tour"]
            where, title, _, target = state["steps"][index]
            state["steps"][index:index + 1] = [(where, title, "Clicking a row opens its details. Next, each part of them.", target), *parts]
            state["expanded"] = True

    def place(opened):
        """The open or closed end of the drawer's animation."""
        drawer.opacity = 1 if opened else 0
        drawer.offset = ft.Offset(0 if opened else 0.04, 0)
        drawer.scale = ft.Scale(1 if opened else 0.96, alignment=ft.alignment.top_right)

    def show():
        moves["token"] += 1  # also stops a closing animation from hiding it after a quick reopen
        if not drawer.visible:
            # Drawn at the closed end first, then moved to the open end: the second update plays the animation.
            place(False)
            drawer.visible = True
            page.update()
            time.sleep(0.04)
        place(True)
        page.update()

    def hide():
        moves["token"] += 1
        token = moves["token"]
        place(False)
        page.update()

        def gone():
            if moves["token"] == token:  # not reopened meanwhile
                drawer.visible = False
                page.update()

        threading.Timer(PANEL_ANIMATION_MS / 1000 + 0.05, gone).start()

    def draw():
        if state["open"]:
            fill_drawer()
        page.overlay[:] = [item for item in page.overlay if getattr(item, "data", None) != "help-tour"]
        if state["tour"] is not None:  # show_step() fills it
            page.overlay.append(tour_box)

    def redraw():
        draw()
        page.update()

    def toggle():
        state["open"], state["article"] = not state["open"], None
        draw()
        show() if state["open"] else hide()

    def close():
        if state["tour"] is not None:
            end_tour()
        elif state["open"]:
            toggle()

    def set_tab(key):
        state["tab"], state["article"] = key, None
        redraw()

    def open_article(article):
        state["article"] = article
        redraw()

    def start_tour():
        screen_now = tour_screen()
        targets = targets_for(screen_now, audience)
        state["steps"] = [(*step, targets[i] if i < len(targets) else "tour-screen")
                          for i, step in enumerate(tour_for(screen_now, can, audience))]
        state["open"], state["tour"], state["expanded"] = False, 0, False
        hide()
        show_step()

    def move_tour(step):
        state["tour"] += step
        if state["tour"] >= len(state["steps"]):
            return end_tour()
        show_step()

    def end_tour():
        clear_fx()
        stage.open = False
        state["tour"] = None
        redraw()

    def keys(e):
        if e.key == "F1" or (e.key == "/" and e.ctrl):
            if state["tour"] is None:
                toggle()
        elif e.key == "Escape":
            close()

    def first_visit_tour():
        """After Reset tutorials (with Guided Tours on), a screen's tour plays by itself the next time this user opens it."""
        name = screen()
        seen = preferences.tours_seen(page)
        if not save_tours_seen or not name or "*" in seen or name in seen or preferences.get(page, "guided_tours") != "Enable":
            return
        if state["tour"] is not None or state["open"]:
            return
        text = "|".join(sorted(seen | {name}))
        try:
            save_tours_seen(text)
        except Exception:
            return  # not remembered, so no tour now either: it would play again on every visit
        page.sb_preferences["tours_seen"] = text
        start_tour()

    def screen_changed():
        # The drawer follows you to the next screen, showing that screen's help.
        clear_fx()
        state["article"], state["tour"] = None, None
        draw()
        # The new screen is drawn after this returns, so its tour waits for it.
        threading.Timer(1.0, preferences.bound(page, first_visit_tour)).start()

    draw()
    if save_tours_seen:  # the screen shown right after logging in
        threading.Timer(1.5, preferences.bound(page, first_visit_tour)).start()
    return {"button": button, "layer": layer, "screen_changed": screen_changed, "keys": keys,
            "first_visit_tour": first_visit_tour}
