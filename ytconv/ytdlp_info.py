"""Which yt-dlp is inside the app, and is it getting old?

Everything here works offline: yt-dlp's version is its release date
(e.g. "2026.12.06"), so its age is today's date minus that.
"""
from datetime import date
from typing import Optional, Tuple

DEFAULT_MAX_AGE_DAYS = 60

OUTDATED_HINT = "yt-dlp may be out of date: rebuild the app with build.bat to update it."

# Error text that usually means YouTube changed and yt-dlp needs updating.
_OUTDATED_SIGNS = (
    "not a bot",                          # "Sign in to confirm you're not a bot"
    "challenge solving failed",           # "n challenge solving failed: Some formats may be missing"
    "error solving",                      # "Error solving ... challenge request using ... provider"
    "http error 403",
    "unable to extract",
    "requested format is not available",  # our quality choices all fall back to 'best', so this
)                                         # usually means the streams were blocked


def ytdlp_version() -> str:
    try:
        from yt_dlp.version import __version__
        return str(__version__)
    except Exception:
        return "unknown"


def version_date(version: str) -> Optional[date]:
    """'2026.12.06' (or a nightly like '2026.12.06.233510') -> date(2026, 12, 6)."""
    parts = str(version).split(".")
    if len(parts) < 3:
        return None
    try:
        return date(int(parts[0]), int(parts[1]), int(parts[2]))
    except ValueError:
        return None


def max_age_days(cfg: dict) -> int:
    """The limit from config.json ('ytdlp_max_age_days'), or 60 if it's missing or not a positive number."""
    value = cfg.get("ytdlp_max_age_days", DEFAULT_MAX_AGE_DAYS)
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return DEFAULT_MAX_AGE_DAYS
    return value


def version_line(version: str, max_age: int, today: Optional[date] = None) -> Tuple[str, bool]:
    """(text for the bottom of the window, is_old)."""
    released = version_date(version)
    if released is None:
        return f"yt-dlp {version}", False
    age = ((today or date.today()) - released).days
    if age > max_age:
        return (f"yt-dlp {version} is {age} days old. If downloads fail, "
                f"rebuild the app (build.bat) to update it."), True
    return f"yt-dlp {version}", False


def looks_outdated(raw_error: str) -> bool:
    low = str(raw_error).lower()
    return any(sign in low for sign in _OUTDATED_SIGNS)