import threading

import pytest

from ytconv.config import load_config
from ytconv.platforms import (
    OTHER,
    UNKNOWN,
    SiteChecker,
    badge_image,
    detect,
    host_of,
    load_platforms,
    match_featured,
    platform_texts,
    ytdlp_supports,
)

CFG = load_config()
PLATFORMS = load_platforms(CFG)

# One real-looking link per featured site, plus its short-link form where there is one.
SAMPLES = {
    "youtube": ["https://www.youtube.com/watch?v=dQw4w9WgXcQ", "youtu.be/dQw4w9WgXcQ",
                "https://music.youtube.com/watch?v=dQw4w9WgXcQ", "https://m.youtube.com/watch?v=dQw4w9WgXcQ"],
    "tiktok": ["https://www.tiktok.com/@user/video/7100000000000000000"],
    "instagram": ["https://www.instagram.com/reel/Cabc123/"],
    "facebook": ["https://www.facebook.com/watch/?v=1234567890"],
    "x": ["https://x.com/user/status/1234567890123456789", "https://twitter.com/user/status/1234567890123456789"],
    "vimeo": ["https://vimeo.com/76979871"],
    "soundcloud": ["https://soundcloud.com/artist/track"],
    "twitch": ["https://www.twitch.tv/videos/1234567890"],
    "reddit": ["https://www.reddit.com/r/videos/comments/abc123/title/"],
    "dailymotion": ["https://www.dailymotion.com/video/x7tgad0"],
    "bilibili": ["https://www.bilibili.com/video/BV1xx411c7mD"],
    "bandcamp": ["https://artist.bandcamp.com/track/song"],
}


def test_config_has_the_featured_sites():
    assert [p.id for p in PLATFORMS] == list(SAMPLES)
    assert len({p.id for p in PLATFORMS}) == len(PLATFORMS)
    assert all(p.hosts and p.letter and p.color.startswith("#") for p in PLATFORMS)


@pytest.mark.parametrize("pid,url", [(pid, u) for pid, urls in SAMPLES.items() for u in urls])
def test_featured_links_are_recognised_and_yt_dlp_really_supports_them(pid, url):
    assert match_featured(url, PLATFORMS).id == pid
    assert ytdlp_supports(url) is not None          # the featured list isn't wishful thinking


def test_lookalike_hosts_are_not_matched():
    assert match_featured("https://notyoutube.com/watch?v=a", PLATFORMS) is None
    assert match_featured("https://youtube.com.evil.example/watch?v=a", PLATFORMS) is None
    assert match_featured("HTTPS://WWW.YOUTUBE.COM/watch?v=a", PLATFORMS).id == "youtube"


def test_host_of():
    assert host_of("youtu.be/abc") == "youtu.be"
    assert host_of("  https://Vimeo.com/1 ") == "vimeo.com"
    assert host_of("") == "" and host_of("hello") == "" and host_of("http://[bad") == ""


def test_detect_other_unknown_and_not_a_link():
    asked = []
    def supports(url):
        asked.append(url)
        return "TedTalk" if "ted.com" in url else None
    assert detect("https://www.ted.com/talks/x", PLATFORMS, supports) is OTHER
    assert detect("https://example.com/video", PLATFORMS, supports) is UNKNOWN
    assert detect("hello there", PLATFORMS, supports) is None
    assert detect("https://youtu.be/a", PLATFORMS, supports).id == "youtube"
    assert len(asked) == 2                          # featured and non-links never ask yt-dlp


def test_detect_survives_a_broken_check():
    def boom(_url):
        raise RuntimeError("x")
    assert detect("https://example.com/v", PLATFORMS, boom) is UNKNOWN


def test_real_yt_dlp_check_ignores_the_generic_extractor():
    assert ytdlp_supports("https://www.ted.com/talks/some_talk") is not None
    assert ytdlp_supports("https://example.com/some/page") is None


def test_broken_config_entries_are_skipped_and_wording_has_defaults():
    cfg = {"platforms": {"featured": [
        {"id": "ok", "name": "Ok", "hosts": ["ok.com"], "color": "#123456"},
        {"id": "nohost", "name": "No", "hosts": [], "color": "#123456"},
        {"id": "badcolor", "name": "Bad", "hosts": ["b.com"], "color": "red"},
        "not a dict"]}}
    loaded = load_platforms(cfg)
    assert [p.id for p in loaded] == ["ok"] and loaded[0].letter == "O"
    assert load_platforms({}) == []
    assert platform_texts({})["more_text"] == "and 1,000+ more sites"
    assert platform_texts(CFG)["strip_label"] == "Works with:"


def test_site_checker_delivers_from_the_background():
    got, done = [], threading.Event()
    def deliver(url, platform):
        got.append((url, platform))
        done.set()
    checker = SiteChecker(deliver, PLATFORMS, supports=lambda u: None)
    checker.warm_up()
    checker.request("https://example.com/v")
    assert done.wait(5)
    checker.shutdown()
    assert got == [("https://example.com/v", UNKNOWN)]


@pytest.mark.parametrize("platform", [PLATFORMS[0], OTHER, UNKNOWN])
def test_badges_are_round_and_coloured(platform):
    img = badge_image(platform, 16)
    assert img.size == (16, 16) and img.mode == "RGBA"
    assert img.getpixel((0, 0))[3] == 0              # corner is see-through
    r, g, b, a = img.getpixel((2, 8))                # left edge, inside the circle
    assert a > 200
    assert (r, g, b) == pytest.approx(tuple(int(platform.color[i:i + 2], 16) for i in (1, 3, 5)), abs=40)