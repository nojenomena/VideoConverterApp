"""Converter tests. A fake yt-dlp is used, so no internet or FFmpeg is needed."""
from pathlib import Path

import pytest
from yt_dlp.utils import DownloadError

from ytconv.config import load_config
from ytconv.converter import (
    ConversionError,
    build_ydl_options,
    convert,
    friendly_error,
)

CFG = load_config()
FFMPEG = Path("C:/fake/ffmpeg")


def opts_for(fmt_id, quality, tmp_path):
    return build_ydl_options(fmt_id, quality, CFG, tmp_path, FFMPEG)


# ---------- options ----------

def test_mp3_bitrate_is_plain_number(tmp_path):
    o = opts_for("mp3", "320k", tmp_path)
    pp = o["postprocessors"][0]
    assert o["format"] == "bestaudio/best"
    assert pp == {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "320"}


def test_lossless_has_no_bitrate(tmp_path):
    pp = opts_for("flac", "lossless", tmp_path)["postprocessors"][0]
    assert pp["preferredcodec"] == "flac"
    assert "preferredquality" not in pp


def test_mp4_720p(tmp_path):
    o = opts_for("mp4", "720p", tmp_path)
    assert o["format"].startswith("bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/")
    assert o["format"].endswith("best[height<=720]/best")
    assert o["merge_output_format"] == "mp4"
    assert o["postprocessors"][0]["preferedformat"] == "mp4"


def test_mkv_best_has_no_height_limit(tmp_path):
    o = opts_for("mkv", "best", tmp_path)
    assert o["format"] == "bestvideo+bestaudio/best"
    assert o["merge_output_format"] == "mkv"


def test_common_options(tmp_path):
    o = opts_for("mp3", "192k", tmp_path)
    assert o["noplaylist"] is True
    assert o["windowsfilenames"] is True
    assert o["ffmpeg_location"] == str(FFMPEG)
    assert o["outtmpl"] == str(tmp_path / "%(title)s.%(ext)s")


@pytest.mark.parametrize("fmt_id", list(CFG["formats"]))
def test_every_configured_format_and_quality_builds(tmp_path, fmt_id):
    for q in CFG["formats"][fmt_id]["qualities"]:
        assert opts_for(fmt_id, q, tmp_path)["format"]


# ---------- fake yt-dlp ----------

class FakeYDL:
    """Stands in for yt_dlp.YoutubeDL: fires the hooks, then 'saves' a file."""
    last_opts = None
    error = None

    def __init__(self, opts):
        FakeYDL.last_opts = opts
        self.opts = opts

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        if FakeYDL.error:
            raise DownloadError(FakeYDL.error)
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": 50, "total_bytes": 200})
            hook({"status": "downloading", "downloaded_bytes": 10})  # unknown total
            hook({"status": "finished"})
        for hook in self.opts["postprocessor_hooks"]:
            hook({"status": "started"})
            hook({"status": "finished"})
        out = Path(self.opts["outtmpl"]).parent / "My Song.mp3"
        return {"title": "My Song", "requested_downloads": [{"filepath": str(out)}]}

    def prepare_filename(self, info):
        return str(Path(self.opts["outtmpl"]).parent / "My Song.webm")


@pytest.fixture(autouse=True)
def reset_fake():
    FakeYDL.error = None
    FakeYDL.last_opts = None


def run(tmp_path, **kw):
    args = dict(url="https://youtu.be/abc", fmt_id="mp3", quality="192k",
                output_dir=tmp_path / "out", cfg=CFG, ffmpeg_dir=FFMPEG, ydl_class=FakeYDL,
                deno_path=None)
    args.update(kw)
    return convert(**args)


# ---------- convert() ----------

def test_returns_final_file_and_creates_folder(tmp_path):
    result = run(tmp_path)
    assert result == tmp_path / "out" / "My Song.mp3"
    assert (tmp_path / "out").is_dir()


def test_progress_sequence(tmp_path):
    events = []
    run(tmp_path, on_progress=events.append)
    stages = [e.stage for e in events]
    assert stages[0] == "downloading" and events[0].percent == 0.0
    assert 25.0 in [e.percent for e in events]
    assert None in [e.percent for e in events if e.stage == "downloading"]
    assert "converting" in stages
    assert stages[-1] == "done" and "My Song.mp3" in events[-1].message


def test_falls_back_to_prepare_filename(tmp_path):
    class NoPathYDL(FakeYDL):
        def extract_info(self, url, download=True):
            return {"title": "My Song"}
    result = run(tmp_path, ydl_class=NoPathYDL, fmt_id="mp4", quality="720p")
    assert result == tmp_path / "out" / "My Song.mp4"


def test_download_error_becomes_friendly(tmp_path):
    FakeYDL.error = "ERROR: [youtube] abc: Private video. Sign in if you've been granted access"
    with pytest.raises(ConversionError, match="private"):
        run(tmp_path)


@pytest.mark.parametrize("kw, message", [
    ({"url": "   "}, "Paste a video link"),
    ({"fmt_id": "avi"}, "Unknown format"),
    ({"fmt_id": "wav", "quality": "320k"}, "isn't available"),
])
def test_bad_input_is_rejected_before_downloading(tmp_path, kw, message):
    with pytest.raises(ConversionError, match=message):
        run(tmp_path, **kw)
    assert FakeYDL.last_opts is None


def test_missing_ffmpeg_becomes_conversion_error(tmp_path, monkeypatch):
    from ytconv import converter
    from ytconv.ffmpeg_locator import FFmpegNotFoundError

    def boom():
        raise FFmpegNotFoundError("FFmpeg was not found.")
    monkeypatch.setattr(converter, "find_ffmpeg_dir", boom)
    with pytest.raises(ConversionError, match="FFmpeg was not found"):
        run(tmp_path, ffmpeg_dir=None)


# ---------- friendly_error ----------

@pytest.mark.parametrize("raw, expected", [
    ("ERROR: Unsupported URL: https://example.com", "isn't supported"),
    ("ERROR: [youtube] x: Video unavailable", "unavailable"),
    ("ERROR: Unable to download webpage: <urlopen error [Errno 11001] getaddrinfo failed>", "internet"),
    ("ERROR: [youtube] x: Requested format is not available", "lower one"),
    ("ERROR: something new", "Something went wrong: something new"),
])
def test_friendly_error(raw, expected):
    assert expected in friendly_error(raw)


# ---------- Deno ----------

def test_deno_path_is_passed_to_ytdlp(tmp_path):
    deno = Path("C:/app/deno/deno.exe")
    o = build_ydl_options("mp3", "192k", CFG, tmp_path, FFMPEG, deno_path=deno)
    assert o["js_runtimes"] == {"deno": {"path": str(deno)}}


def test_no_deno_leaves_ytdlp_default(tmp_path):
    assert "js_runtimes" not in opts_for("mp3", "192k", tmp_path)
    run(tmp_path, deno_path=None)
    assert "js_runtimes" not in FakeYDL.last_opts


def test_convert_finds_deno_automatically(tmp_path, monkeypatch):
    from ytconv import converter
    deno = tmp_path / "deno.exe"
    monkeypatch.setattr(converter, "find_deno", lambda: deno)
    run(tmp_path, deno_path="auto")
    assert FakeYDL.last_opts["js_runtimes"]["deno"]["path"] == str(deno)


# ---------- Cancel ----------

import threading

from ytconv.converter import ConversionCancelled, cleanup_partial_files


class PartialYDL(FakeYDL):
    """Writes a half-finished download, reports it, then reports progress (where cancel is checked)."""
    def extract_info(self, url, download=True):
        out = Path(self.opts["outtmpl"]).parent
        final, part = out / "My Song.webm", out / "My Song.webm.part"
        part.write_text("half")
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "filename": str(final), "tmpfilename": str(part),
                  "downloaded_bytes": 50, "total_bytes": 100})
        final.write_text("whole")
        for hook in self.opts["postprocessor_hooks"]:
            hook({"status": "started", "info_dict": {"filepath": str(final)}})
        (out / "My Song.mp3").write_text("converted")
        for hook in self.opts["postprocessor_hooks"]:
            hook({"status": "finished", "info_dict": {"filepath": str(final)}})
        return {"requested_downloads": [{"filepath": str(out / "My Song.mp3")}]}


def test_cancel_during_download_stops_and_cleans_up(tmp_path):
    event = threading.Event()
    event.set()
    with pytest.raises(ConversionCancelled):
        run(tmp_path, ydl_class=PartialYDL, cancel_event=event)
    assert list((tmp_path / "out").iterdir()) == []


def test_cancel_during_converting_cleans_up_converted_file(tmp_path):
    event = threading.Event()

    def press_cancel_when_converting(p):
        if p.stage == "converting":
            event.set()

    with pytest.raises(ConversionCancelled):
        run(tmp_path, ydl_class=PartialYDL, cancel_event=event, on_progress=press_cancel_when_converting)
    assert list((tmp_path / "out").iterdir()) == []


def test_no_cancel_keeps_result(tmp_path):
    result = run(tmp_path, ydl_class=PartialYDL, cancel_event=threading.Event())
    assert result.name == "My Song.mp3" and result.is_file()


def test_cleanup_never_touches_files_when_nothing_was_downloaded(tmp_path):
    existing = tmp_path / "Old Song.mp3"
    existing.write_text("keep me")
    cleanup_partial_files(set(), {str(existing)}, "mp3")
    assert existing.is_file()


def test_cleanup_removes_part_ytdl_and_converted_output(tmp_path):
    base = tmp_path / "Clip.f137.mp4"
    for name in ("Clip.f137.mp4.part", "Clip.f137.mp4.ytdl", "Clip.f137.mkv"):
        (tmp_path / name).write_text("x")
    (tmp_path / "Unrelated.mp3").write_text("keep")
    cleanup_partial_files({str(base)}, set(), "mkv")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["Unrelated.mp3"]