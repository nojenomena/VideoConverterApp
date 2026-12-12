from datetime import date

import pytest

from ytconv.ytdlp_info import (
    DEFAULT_MAX_AGE_DAYS,
    looks_outdated,
    max_age_days,
    version_date,
    version_line,
    ytdlp_version,
)


@pytest.mark.parametrize("version, expected", [
    ("2026.12.06", date(2026, 12, 6)),
    ("2026.12.06.233510", date(2026, 12, 6)),   # nightly builds add a build number
    ("2026.13.40", None),                       # not a real date
    ("unknown", None),
    ("1.2", None),
])
def test_version_date(version, expected):
    assert version_date(version) == expected


def test_installed_version_is_a_date():
    assert version_date(ytdlp_version()) is not None


def test_fresh_version_just_shows_the_version():
    text, old = version_line("2026.12.06", 60, today=date(2026, 12, 12))
    assert text == "yt-dlp 2026.12.06" and not old


def test_exactly_at_the_limit_is_not_old_yet():
    _, old = version_line("2026.10.13", 60, today=date(2026, 12, 12))   # 60 days
    assert not old


def test_old_version_warns_with_its_age():
    text, old = version_line("2026.10.12", 60, today=date(2026, 12, 12))  # 61 days
    assert old and "61 days old" in text and "build.bat" in text


def test_unknown_version_never_warns():
    assert version_line("unknown", 60) == ("yt-dlp unknown", False)


@pytest.mark.parametrize("value, expected", [
    (30, 30),
    (None, DEFAULT_MAX_AGE_DAYS),
    (0, DEFAULT_MAX_AGE_DAYS),
    (-5, DEFAULT_MAX_AGE_DAYS),
    ("90", DEFAULT_MAX_AGE_DAYS),
    (True, DEFAULT_MAX_AGE_DAYS),
])
def test_max_age_from_config(value, expected):
    cfg = {} if value is None else {"ytdlp_max_age_days": value}
    assert max_age_days(cfg) == expected


@pytest.mark.parametrize("raw, outdated", [
    ("ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot. Use --cookies", True),
    ("ERROR: [youtube] x: n challenge solving failed: Some formats may be missing", True),
    ('ERROR: Error solving n challenge request using "deno" provider: boom', True),
    ("ERROR: [youtube] x: Requested format is not available. Use --list-formats", True),
    ("ERROR: unable to download video data: HTTP Error 403: Forbidden", True),
    ("ERROR: [youtube] x: Unable to extract initial player response", True),
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", False),
    ("ERROR: Unsupported URL: https://example.com", False),
])
def test_looks_outdated(raw, outdated):
    assert looks_outdated(raw) is outdated