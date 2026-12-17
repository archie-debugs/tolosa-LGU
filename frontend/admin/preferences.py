"""The signed-in user's Settings -> Preferences, kept on the page so any screen can read them.

The backend stores them per account (GET /auth/me "preferences", PUT /auth/me/preferences) and checks the
choices against the same list. The first choice of each is the default.
"""

import flet as ft

OPTIONS = {
    "appearance": ("Light", "Dark", "System Default"),
    "landing_page": ("Dashboard", "Documents", "QR Tracking"),
    "records_per_page": ("10", "25", "50", "100"),
    "guided_tours": ("Enable", "Disable"),
    "table_density": ("Comfortable", "Compact"),
}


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
