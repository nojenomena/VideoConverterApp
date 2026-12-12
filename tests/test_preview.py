"""Preview tests. Fake yt-dlp and fake downloads, so no internet is needed."""
import threading
import time
from io import BytesIO

import pytest
from PIL import Image
from yt_dlp.utils import DownloadError

from ytconv.converter import ConversionError
from ytconv.preview import (
    THUMB_SIZE,
    UNAVAILABLE,
    Preview,
    PreviewLoader,
    fetch_thumbnail,
    format_duration,
    lookup,
    pick_thumbnail,
)


@pytest.mark.parametrize("seconds, text", [
    (225, "3:45"), (59.6, "1:00"), (3723, "1:02:03"), (5, "0:05"),
    (None, ""), (0, ""), ("abc", ""),
])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


def test_pick_thumbnail_prefers_smallest_sharp_one():
    info = {"thumbnails": [{"url": "tiny", "width": 120}, {"url": "hq", "width": 480},
                           {"url": "mq", "width": 320}, {"url": "max", "width": 1280}]}
    assert pick_thumbnail(info) == "mq"


def test_pick_thumbnail_without_sizes():
    assert pick_thumbnail({"thumbnails": [{"url": "worst"}, {"url": "best"}]}) == "best"
    assert pick_thumbnail({"thumbnail": "only"}) == "only"
    assert pick_thumbnail({}) is None


class LookupYDL:
    answers = {}
    error = None
    last_opts = None

    def __init__(self, opts):
        LookupYDL.last_opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True, process=True):
        assert download is False and process is False
        if LookupYDL.error:
            raise DownloadError(LookupYDL.error)
        return LookupYDL.answers[url]


@pytest.fixture(autouse=True)
def reset():
    LookupYDL.answers, LookupYDL.error = {}, None


def test_lookup_single_video():
    LookupYDL.answers = {"https://youtu.be/a": {
        "title": "Sunset Drive", "uploader": "Night Band", "duration": 225,
        "thumbnails": [{"url": "https://i.ytimg.com/vi/a/mqdefault.jpg", "width": 320}]}}
    p = lookup("https://youtu.be/a", ydl_class=LookupYDL, deno_path=None)
    assert p == Preview("Sunset Drive", "Night Band \u00b7 3:45", "https://i.ytimg.com/vi/a/mqdefault.jpg")
    assert LookupYDL.last_opts["noplaylist"] is True


def test_lookup_without_channel_or_length():
    LookupYDL.answers = {"x": {"title": "Clip"}}
    assert lookup("x", ydl_class=LookupYDL, deno_path=None) == Preview("Clip", "", None)


def test_lookup_playlist_counts_videos_and_uses_first_thumbnail():
    LookupYDL.answers = {"https://youtube.com/playlist?list=PL1": {
        "_type": "playlist", "title": "Road Trip", "entries": iter([
            {"url": "v1", "thumbnails": [{"url": "first-thumb"}]}, None, {"url": "v2"}])}}
    p = lookup("https://youtube.com/playlist?list=PL1", ydl_class=LookupYDL, deno_path=None)
    assert p == Preview("Road Trip", "Playlist \u00b7 2 videos", "first-thumb", True)


def test_lookup_follows_redirects():
    LookupYDL.answers = {
        "https://youtube.com/watch?list=PL1": {"_type": "url", "url": "https://youtube.com/playlist?list=PL1"},
        "https://youtube.com/playlist?list=PL1": {"_type": "playlist", "title": "PL", "playlist_count": 40,
                                                  "entries": []}}
    p = lookup("https://youtube.com/watch?list=PL1", ydl_class=LookupYDL, deno_path=None)
    assert p.is_playlist and p.detail == "Playlist \u00b7 40 videos"


def test_lookup_errors_are_friendly():
    LookupYDL.error = "ERROR: [youtube] a: Private video. Sign in"
    with pytest.raises(ConversionError, match="private"):
        lookup("https://youtu.be/a", ydl_class=LookupYDL, deno_path=None)


def jpeg_bytes(width, height, color="red"):
    out = BytesIO()
    Image.new("RGB", (width, height), color).save(out, "JPEG")
    return out.getvalue()


def test_fetch_thumbnail_crops_to_16_9():
    img = fetch_thumbnail("u", download=lambda url: jpeg_bytes(480, 360))   # 4:3 with "bars"
    assert img.size == THUMB_SIZE == (96, 54)


def test_fetch_thumbnail_reads_webp():
    out = BytesIO()
    Image.new("RGB", (320, 180), "blue").save(out, "WEBP")
    assert fetch_thumbnail("u", download=lambda url: out.getvalue()).size == THUMB_SIZE


def test_fetch_thumbnail_rejects_non_images():
    with pytest.raises(Exception):
        fetch_thumbnail("u", download=lambda url: b"<html>not an image</html>")


# ---------- PreviewLoader ----------

def run_loader(urls, lookup_fn, fetch_fn=lambda url: "IMG", workers=2):
    results, done = [], threading.Event()

    def deliver(r):
        results.append(r)
        if len(results) == len(urls):
            done.set()

    loader = PreviewLoader(deliver, workers=workers, lookup_fn=lookup_fn, fetch_fn=fetch_fn)
    for i, url in enumerate(urls):
        loader.request(i, url)
    assert done.wait(5)
    loader.shutdown()
    return sorted(results, key=lambda r: r.key)


def test_loader_gives_every_link_its_own_preview():
    results = run_loader(["a", "b", "c"], lambda url: Preview(url.upper(), "", f"thumb-{url}"),
                         fetch_fn=lambda thumb: f"IMG:{thumb}")
    assert [(r.key, r.preview.title, r.image) for r in results] == [
        (0, "A", "IMG:thumb-a"), (1, "B", "IMG:thumb-b"), (2, "C", "IMG:thumb-c")]


def test_loader_never_runs_more_than_two_at_once():
    running, peak, lock = [0], [0], threading.Lock()

    def slow_lookup(url):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return Preview(url, "", None)

    run_loader(list("abcdef"), slow_lookup)
    assert peak[0] == 2


def test_loader_failed_lookup_is_unavailable():
    def boom(url):
        raise ConversionError("That video is private.")
    [r] = run_loader(["a"], boom)
    assert r.preview is None and r.error == UNAVAILABLE


def test_loader_keeps_title_when_thumbnail_fails():
    def broken(url):
        raise OSError("timeout")
    [r] = run_loader(["a"], lambda url: Preview("Song", "", "thumb"), fetch_fn=broken)
    assert r.preview.title == "Song" and r.image is None and r.error == ""