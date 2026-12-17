"""The signed-in user's Settings -> Preferences, kept on the page so any screen can read them.

The backend stores them per account (GET /auth/me "preferences", PUT /auth/me/preferences) and checks the
choices against the same list. The first choice of each is the default.
"""

import threading

import flet as ft

OPTIONS = {
    "appearance": ("Light", "Dark", "System Default"),
    "landing_page": ("Dashboard", "Documents", "QR Tracking"),
    "records_per_page": ("10", "25", "50", "100"),
    "guided_tours": ("Enable", "Disable"),
    "table_density": ("Comfortable", "Compact"),
    "date_format": ("Mon DD, YYYY", "MM/DD/YYYY", "DD/MM/YYYY", "YYYY-MM-DD"),
    "time_format": ("12-hour", "24-hour"),
}
# Date Format: (with the year, without it). "Mon DD, YYYY" is how the app wrote dates before.
DATE_PATTERNS = {"Mon DD, YYYY": ("%b %d, %Y", "%b %d"), "MM/DD/YYYY": ("%m/%d/%Y", "%m/%d"),
                 "DD/MM/YYYY": ("%d/%m/%Y", "%d/%m"), "YYYY-MM-DD": ("%Y-%m-%d", "%m-%d")}
TIME_PATTERNS = {"12-hour": "%I:%M %p", "24-hour": "%H:%M"}

# The page whose user the running code works for. One frontend serves everyone, so the date formatters,
# which are not handed a page, read it from here; bind() sets it for every event handler of a session.
_running = threading.local()


def bind(page):
    """Run this session's event handlers, and the code calling this, as `page`'s user."""
    _running.page = page
    run_thread = getattr(page, "run_thread", None)  # test pages call handlers directly
    if run_thread is not None:
        page.run_thread = lambda handler, *args: run_thread(bound(page, handler), *args)


def bound(page, handler):
    """`handler` run as `page`'s user, for a thread or timer the code starts itself."""
    def run(*args, **kwargs):
        before = getattr(_running, "page", None)
        _running.page = page
        try:
            return handler(*args, **kwargs)
        finally:
            _running.page = before
    return run


def current(key):
    page = getattr(_running, "page", None)
    return get(page, key) if page is not None else OPTIONS[key][0]


def date_text(moment, year=True):
    """A date (or datetime) in the user's Date Format."""
    return moment.strftime(DATE_PATTERNS[current("date_format")][0 if year else 1])


def time_text(moment):
    return moment.strftime(TIME_PATTERNS[current("time_format")])


def when_text(moment, year=True):
    return f"{date_text(moment, year)} {time_text(moment)}"


def remember(page, saved):
    """Keep the account's preferences (from /auth/me) on the page."""
    page.sb_preferences = {key: (saved or {}).get(key) if (saved or {}).get(key) in choices else choices[0]
                           for key, choices in OPTIONS.items()}


def get(page, key):
    return (getattr(page, "sb_preferences", None) or {}).get(key) or OPTIONS[key][0]


def compact(page):
    """Table Density: Compact rows."""
    return get(page, "table_density") == "Compact"


def wants_dark(page):
    """Dark, or System Default on a device set to dark."""
    appearance = get(page, "appearance")
    if appearance == "System Default":
        return getattr(page, "platform_brightness", None) == ft.Brightness.DARK
    return appearance == "Dark"


def apply_appearance(page):
    """Set night mode the way the shell reads it when it next draws."""
    dark = wants_dark(page)
    page.theme_mode = ft.ThemeMode.DARK if dark else ft.ThemeMode.LIGHT
    try:
        page.client_storage.set("sb_night_mode", dark)
    except Exception:
        pass
    return dark
