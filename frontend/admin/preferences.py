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
    "font_size": ("Small", "Medium", "Large"),
    "sidebar": ("Expanded", "Collapsed"),
}
# Where the default is not the first choice.
DEFAULTS = {"font_size": "Medium"}
FONT_SCALE = {"Small": 0.9, "Medium": 1.0, "Large": 1.2}
DEFAULT_TEXT_SIZE = 14  # what Flet draws a Text with no size at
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
    # Font Size: every control reaches the browser through add() or update() (a control's own
    # update() calls the page's), so the text is sized there.
    update, add = page.update, page.add

    def sized_update(*controls):
        scale_text(page, controls or [*page.controls, *page.overlay, getattr(page, "dialog", None), getattr(page, "snack_bar", None)])
        return update(*controls)

    def sized_add(*controls):
        scale_text(page, controls)
        return add(*controls)

    page.update, page.add = sized_update, sized_add


# A control's parts that hold more controls, beyond .content and .controls.
_PARTS = ("content", "controls", "title", "actions", "leading", "trailing", "subtitle", "label", "tabs", "rows", "cells",
          "columns", "items", "prefix", "suffix", "error_content")


def scale_text(page, roots):
    """Size every Text, TextField and Dropdown under `roots` for the user's Font Size. Each remembers the size it
    was made with, so changing the setting rescales from that and a second pass changes nothing."""
    factor = FONT_SCALE[get(page, "font_size")]
    seen = set()
    stack = [root for root in roots if root is not None]
    while stack:
        control = stack.pop()
        if id(control) in seen:
            continue
        seen.add(id(control))
        attribute = "size" if isinstance(control, ft.Text) else "text_size" if isinstance(control, (ft.TextField, ft.Dropdown)) else None
        if attribute:
            if not hasattr(control, "_sb_base_size"):
                control._sb_base_size = getattr(control, attribute)
            base = control._sb_base_size
            wanted = None if factor == 1 and base is None else round((base or DEFAULT_TEXT_SIZE) * factor, 1)
            if getattr(control, attribute) != wanted:
                setattr(control, attribute, wanted)
        for name in _PARTS:
            part = getattr(control, name, None)
            if isinstance(part, (list, tuple)):
                stack.extend(item for item in part if item is not None and not isinstance(item, (str, int, float)))
            elif part is not None and not isinstance(part, (str, int, float, bool)):
                stack.append(part)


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
    return get(page, key) if page is not None else default(key)


def date_text(moment, year=True):
    """A date (or datetime) in the user's Date Format."""
    return moment.strftime(DATE_PATTERNS[current("date_format")][0 if year else 1])


def time_text(moment):
    return moment.strftime(TIME_PATTERNS[current("time_format")])


def when_text(moment, year=True):
    return f"{date_text(moment, year)} {time_text(moment)}"


def default(key):
    return DEFAULTS.get(key, OPTIONS[key][0])


def remember(page, saved):
    """Keep the account's preferences (from /auth/me) on the page."""
    page.sb_preferences = {key: (saved or {}).get(key) if (saved or {}).get(key) in choices else default(key)
                           for key, choices in OPTIONS.items()}
    seen = (saved or {}).get("tours_seen")
    # "*": every tour counts as seen (everyone's start); only Reset tutorials ("") makes them play by themselves.
    page.sb_preferences["tours_seen"] = seen if isinstance(seen, str) else "*"


def tours_seen(page):
    """The screens whose guided tour already played for this user."""
    text = (getattr(page, "sb_preferences", None) or {}).get("tours_seen", "*")
    return {name for name in text.split("|") if name}


def get(page, key):
    return (getattr(page, "sb_preferences", None) or {}).get(key) or default(key)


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
