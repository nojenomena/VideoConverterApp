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
    ("ERROR: [generic] x: Unable to download webpage: HTTP Error 404: File not found", "wasn't found"),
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


# ---------- Playlists ----------

from ytconv.converter import (
    PlaylistInfo,
    PlaylistItem,
    convert_playlist,
    list_playlist,
    playlist_folder_name,
)


class ListYDL(FakeYDL):
    """Answers the 'what is in this link?' question without downloading."""
    info = None

    def extract_info(self, url, download=True, process=True):
        assert download is False and process is False
        if FakeYDL.error:
            raise DownloadError(FakeYDL.error)
        return ListYDL.info


def test_list_playlist_reads_entries_and_skips_unreachable_ones():
    ListYDL.info = {"_type": "playlist", "title": "Road Trip", "entries": iter([
        {"_type": "url", "url": "https://youtu.be/a", "title": "A"},
        None,                                   # yt-dlp can give None for a broken entry
        {"_type": "url", "id": "x"},            # no link at all
        {"_type": "url", "webpage_url": "https://youtu.be/b"},
    ])}
    info = list_playlist("https://youtube.com/playlist?list=PL1", ydl_class=ListYDL, deno_path=None)
    assert info.is_playlist and info.title == "Road Trip"
    assert info.items == [PlaylistItem("https://youtu.be/a", "A"),
                          PlaylistItem("https://youtu.be/b", "https://youtu.be/b")]
    assert FakeYDL.last_opts["noplaylist"] is True


def test_list_single_video_is_not_a_playlist():
    ListYDL.info = {"title": "Just One", "id": "abc"}
    info = list_playlist(" https://youtu.be/abc ", ydl_class=ListYDL, deno_path=None)
    assert not info.is_playlist
    assert info.items == [PlaylistItem("https://youtu.be/abc", "Just One")]


def test_list_empty_playlist_is_an_error():
    ListYDL.info = {"_type": "playlist", "title": "Empty", "entries": []}
    with pytest.raises(ConversionError, match="empty"):
        list_playlist("https://youtube.com/playlist?list=PL0", ydl_class=ListYDL, deno_path=None)


def test_list_errors_are_friendly():
    FakeYDL.error = "ERROR: [youtube:tab] PL9: The playlist does not exist."
    with pytest.raises(ConversionError, match="doesn't exist"):
        list_playlist("https://youtube.com/playlist?list=PL9", ydl_class=ListYDL, deno_path=None)


def test_list_passes_deno():
    ListYDL.info = {"title": "x"}
    deno = Path("C:/app/deno/deno.exe")
    list_playlist("https://youtu.be/x", ydl_class=ListYDL, deno_path=deno)
    assert FakeYDL.last_opts["js_runtimes"] == {"deno": {"path": str(deno)}}


def test_folder_name_is_windows_safe():
    assert playlist_folder_name("Road Trip 2024") == "Road Trip 2024"
    for bad in '\\/:*?"<>|':
        assert bad not in playlist_folder_name(f"a{bad}b")
    assert playlist_folder_name("  ...  ") == "Playlist"
    assert playlist_folder_name("Chill. ") == "Chill"


class VideoYDL(FakeYDL):
    """Downloads one fake video per link; links containing 'bad' fail like a private video."""
    def extract_info(self, url, download=True, extra_info=None):
        VideoYDL.last_extra_info = extra_info
        if "bad" in url:
            raise DownloadError("ERROR: [youtube] bad: Private video. Sign in")
        name = url.rsplit("/", 1)[-1]
        out = Path(self.opts["outtmpl"]).parent / f"{name}.mp3"
        for done in (1, 2):   # two progress ticks; Cancel is noticed on the tick after it's pressed
            for hook in self.opts["progress_hooks"]:
                hook({"status": "downloading", "filename": str(out), "downloaded_bytes": done,
                      "total_bytes": 2})
        out.write_text("music")
        return {"requested_downloads": [{"filepath": str(out)}]}


def make_playlist(*names, title="Road Trip"):
    return PlaylistInfo(title, [PlaylistItem(f"https://youtu.be/{n}", n.upper()) for n in names], True)


def run_playlist(tmp_path, playlist, **kw):
    args = dict(fmt_id="mp3", quality="192k", output_dir=tmp_path / "out", cfg=CFG,
                ffmpeg_dir=FFMPEG, ydl_class=VideoYDL, deno_path=None)
    args.update(kw)
    return convert_playlist(playlist, **args)


def test_playlist_saves_every_video_into_a_subfolder(tmp_path):
    events = []
    result = run_playlist(tmp_path, make_playlist("a", "b", "c"), on_progress=events.append)
    folder = tmp_path / "out" / "Road Trip"
    assert result.folder == folder and result.total == 3
    assert result.saved == [folder / "a.mp3", folder / "b.mp3", folder / "c.mp3"]
    assert result.failed == [] and not result.cancelled
    assert {(e.index, e.total) for e in events} == {(1, 3), (2, 3), (3, 3)}
    assert [e.index for e in events if e.stage == "done"] == [1, 2, 3]


def test_failed_video_is_skipped_and_reported(tmp_path):
    result = run_playlist(tmp_path, make_playlist("a", "bad", "c"))
    assert [p.name for p in result.saved] == ["a.mp3", "c.mp3"]
    assert result.failed == [("BAD", "That video is private.")]


def test_cancel_stops_batch_but_keeps_finished_videos(tmp_path):
    event = threading.Event()

    def cancel_during_second(p):
        if p.index == 2 and p.stage == "downloading" and p.percent == 50.0:
            event.set()

    result = run_playlist(tmp_path, make_playlist("a", "b", "c"), cancel_event=event,
                          on_progress=cancel_during_second)
    assert result.cancelled
    assert [p.name for p in result.saved] == ["a.mp3"]
    assert sorted(p.name for p in result.folder.iterdir()) == ["a.mp3"]   # b cleaned up, c never started


def test_cancel_before_anything_finished_removes_new_empty_folder(tmp_path):
    event = threading.Event()
    event.set()
    result = run_playlist(tmp_path, make_playlist("a", "b"), cancel_event=event)
    assert result.cancelled and result.saved == []
    assert not result.folder.exists()


def test_existing_folder_is_never_removed(tmp_path):
    folder = tmp_path / "out" / "Road Trip"
    folder.mkdir(parents=True)
    result = run_playlist(tmp_path, make_playlist("bad"))
    assert result.saved == [] and len(result.failed) == 1
    assert folder.is_dir()


def test_playlist_checks_choice_before_starting(tmp_path):
    with pytest.raises(ConversionError, match="isn't available"):
        run_playlist(tmp_path, make_playlist("a"), fmt_id="wav", quality="320k")
    assert not (tmp_path / "out").exists()


# ---------- Cancel never deletes files that were already there ----------

def test_cleanup_skips_kept_files(tmp_path):
    base = tmp_path / "Song.webm"
    old, part = tmp_path / "Song.mp3", tmp_path / "Song.webm.part"
    old.write_text("earlier download")
    part.write_text("half")
    cleanup_partial_files({str(base)}, set(), "mp3", keep={old})
    assert old.is_file() and not part.exists()


def test_cancel_keeps_same_named_file_from_before(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    (out / "My Song.mp3").write_text("from yesterday")
    event = threading.Event()
    event.set()
    with pytest.raises(ConversionCancelled):
        run(tmp_path, ydl_class=PartialYDL, cancel_event=event)
    assert sorted(p.name for p in out.iterdir()) == ["My Song.mp3"]
    assert (out / "My Song.mp3").read_text() == "from yesterday"


def test_playlist_cancel_keeps_earlier_video_with_same_name(tmp_path):
    playlist = PlaylistInfo("Dupes", [PlaylistItem("https://youtu.be/x/song", "Song"),
                                      PlaylistItem("https://youtu.be/y/song", "Song (live)")], True)
    event = threading.Event()

    def cancel_during_second(p):
        if p.index == 2 and p.stage == "downloading" and p.percent == 50.0:
            event.set()

    result = run_playlist(tmp_path, playlist, cancel_event=event, on_progress=cancel_during_second)
    assert result.cancelled and [p.name for p in result.saved] == ["song.mp3"]
    assert (result.folder / "song.mp3").read_text() == "music"


# ---------- yt-dlp may be out of date ----------

def test_bot_check_error_is_friendly_and_flagged_outdated(tmp_path):
    FakeYDL.error = "ERROR: [youtube] abc: Sign in to confirm you\u2019re not a bot. Use --cookies"
    with pytest.raises(ConversionError, match="not a bot") as info:
        run(tmp_path)
    assert info.value.outdated is True


def test_403_is_friendly_and_flagged_outdated(tmp_path):
    FakeYDL.error = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
    with pytest.raises(ConversionError, match="HTTP 403") as info:
        run(tmp_path)
    assert info.value.outdated is True


def test_normal_errors_are_not_flagged(tmp_path):
    FakeYDL.error = "ERROR: [youtube] abc: Private video. Sign in if you've been granted access"
    with pytest.raises(ConversionError) as info:
        run(tmp_path)
    assert info.value.outdated is False


def test_list_playlist_flags_outdated_errors():
    FakeYDL.error = "ERROR: [youtube:tab] PL1: Unable to extract yt initial data"
    with pytest.raises(ConversionError) as info:
        list_playlist("https://youtube.com/playlist?list=PL1", ydl_class=ListYDL, deno_path=None)
    assert info.value.outdated is True


def test_playlist_remembers_outdated_failures(tmp_path):
    class BotYDL(VideoYDL):
        def extract_info(self, url, download=True, extra_info=None):
            if "bot" in url:
                raise DownloadError("ERROR: [youtube] x: Sign in to confirm you're not a bot")
            return super().extract_info(url, download, extra_info)

    assert not run_playlist(tmp_path / "a", make_playlist("a", "bad"), ydl_class=BotYDL).maybe_outdated
    assert run_playlist(tmp_path / "b", make_playlist("a", "bot"), ydl_class=BotYDL).maybe_outdated


# ---------- Whole playlist + following yt-dlp's redirects ----------

class RedirectYDL(FakeYDL):
    """Like yt-dlp's YouTube tab extractor: answers some links with 'go look at this link instead'."""
    seen = []

    def extract_info(self, url, download=True, process=True):
        assert download is False and process is False
        RedirectYDL.seen.append(url)
        whole = not self.opts["noplaylist"]
        if url == "https://youtube.com/watch?v=A&list=PL1":
            target = "https://youtube.com/playlist?list=PL1" if whole else "https://youtube.com/watch?v=A"
            return {"_type": "url", "url": target}
        if url == "https://youtube.com/watch?list=PL1":            # no video id
            return {"_type": "url", "url": "https://youtube.com/playlist?list=PL1"}
        if url == "https://youtube.com/playlist?list=PL1":
            return {"_type": "playlist", "title": "Road Trip", "entries": [
                {"_type": "url", "url": "https://youtube.com/watch?v=A", "title": "A"},
                {"_type": "url", "url": "https://youtube.com/watch?v=B", "title": "B"}]}
        if url == "https://youtube.com/loop1":                      # a broken redirect loop
            return {"_type": "url", "url": "https://youtube.com/loop2"}
        if url == "https://youtube.com/loop2":
            return {"_type": "url", "url": "https://youtube.com/loop1"}
        return {"title": "Song A", "id": "A"}                       # a single video


def list_with_redirects(url, whole=False):
    RedirectYDL.seen = []
    return list_playlist(url, ydl_class=RedirectYDL, deno_path=None, whole_playlist=whole)


def test_video_in_playlist_is_one_video_by_default():
    info = list_with_redirects("https://youtube.com/watch?v=A&list=PL1")
    assert not info.is_playlist
    assert info.items == [PlaylistItem("https://youtube.com/watch?v=A&list=PL1", "Song A")]
    assert FakeYDL.last_opts["noplaylist"] is True


def test_whole_playlist_ticked_follows_to_the_playlist():
    info = list_with_redirects("https://youtube.com/watch?v=A&list=PL1", whole=True)
    assert info.is_playlist and info.title == "Road Trip"
    assert [i.title for i in info.items] == ["A", "B"]
    assert FakeYDL.last_opts["noplaylist"] is False


def test_link_with_only_a_playlist_id_becomes_the_playlist():
    info = list_with_redirects("https://youtube.com/watch?list=PL1")
    assert info.is_playlist and len(info.items) == 2


def test_redirect_loop_stops():
    info = list_with_redirects("https://youtube.com/loop1")
    assert not info.is_playlist
    assert len(RedirectYDL.seen) <= 3


# ---------- Cover art and tags (audio) ----------

def pp_keys(opts):
    return [pp["key"] for pp in opts["postprocessors"]]


def test_mp3_gets_tags_then_cover_art(tmp_path):
    o = opts_for("mp3", "192k", tmp_path)
    assert pp_keys(o) == ["FFmpegExtractAudio", "FFmpegMetadata", "EmbedThumbnail"]
    assert o["writethumbnail"] is True
    assert o["postprocessors"][2]["already_have_thumbnail"] is False   # thumbnail file is deleted after


@pytest.mark.parametrize("fmt_id, quality", [("m4a", "192k"), ("opus", "128k"), ("flac", "lossless")])
def test_other_audio_formats_get_cover_art(tmp_path, fmt_id, quality):
    assert "EmbedThumbnail" in pp_keys(opts_for(fmt_id, quality, tmp_path))


def test_wav_gets_tags_but_no_cover_art(tmp_path):
    o = opts_for("wav", "lossless", tmp_path)
    assert pp_keys(o) == ["FFmpegExtractAudio", "FFmpegMetadata"]
    assert "writethumbnail" not in o


def test_video_is_unchanged(tmp_path):
    o = opts_for("mp4", "720p", tmp_path)
    assert pp_keys(o) == ["FFmpegVideoRemuxer"] and "writethumbnail" not in o


def test_config_can_turn_cover_art_and_tags_off(tmp_path):
    cfg = dict(CFG, audio_cover_art=False, audio_tags=False)
    o = build_ydl_options("mp3", "192k", cfg, tmp_path, FFMPEG)
    assert pp_keys(o) == ["FFmpegExtractAudio"] and "writethumbnail" not in o


def test_single_video_gets_no_album(tmp_path):
    class RecordingYDL(FakeYDL):
        def extract_info(self, url, download=True, **kw):
            RecordingYDL.kw = kw
            return super().extract_info(url, download)
    run(tmp_path, ydl_class=RecordingYDL)
    assert RecordingYDL.kw == {}


def test_playlist_name_becomes_the_album(tmp_path):
    run_playlist(tmp_path, make_playlist("a", title="Road Trip"))
    assert VideoYDL.last_extra_info == {"album": "Road Trip"}


def test_cancel_also_deletes_the_thumbnail(tmp_path):
    base = tmp_path / "Song.webm"
    for name in ("Song.webm.part", "Song.webp", "Song.jpg"):
        (tmp_path / name).write_text("x")
    cleanup_partial_files({str(base)}, set(), "mp3")
    assert list(tmp_path.iterdir()) == []


# ---------- Same titles in a playlist ----------

class TitleYDL(FakeYDL):
    """Names the file from the template like real yt-dlp; skips files that already exist."""
    titles = {}

    def extract_info(self, url, download=True, extra_info=None):
        name = self.opts["outtmpl"].replace("%(title)s", TitleYDL.titles[url]).replace("%(ext)s", "mp3")
        out = Path(name.replace("%%", "%"))
        if not out.exists():              # real yt-dlp: "has already been downloaded"
            out.write_text(url)
        return {"requested_downloads": [{"filepath": str(out)}]}


def titled_playlist(*pairs):
    TitleYDL.titles = {f"https://youtu.be/{vid}": title for vid, title in pairs}
    return PlaylistInfo("Mix", [PlaylistItem(f"https://youtu.be/{vid}", title) for vid, title in pairs], True)


def test_same_title_gets_a_number(tmp_path):
    pl = titled_playlist(("a", "Song"), ("b", "Intro"), ("c", "Song"), ("d", "song"))
    result = run_playlist(tmp_path, pl, ydl_class=TitleYDL)
    assert [p.name for p in result.saved] == ["Song.mp3", "Intro.mp3", "Song (2).mp3", "song (3).mp3"]
    assert (result.folder / "Song (2).mp3").read_text() == "https://youtu.be/c"   # really video c


def test_running_the_same_playlist_again_reuses_the_same_names(tmp_path):
    pl = titled_playlist(("a", "Song"), ("c", "Song"))
    run_playlist(tmp_path, pl, ydl_class=TitleYDL)
    again = run_playlist(tmp_path, pl, ydl_class=TitleYDL)
    assert [p.name for p in again.saved] == ["Song.mp3", "Song (2).mp3"]
    assert len(list(again.folder.iterdir())) == 2


def test_percent_in_suffix_is_safe(tmp_path):
    o = build_ydl_options("mp3", "192k", CFG, tmp_path, FFMPEG, name_suffix=" (100%)")
    assert o["outtmpl"].endswith("%(title)s (100%%).%(ext)s")


def test_same_video_twice_in_a_playlist_is_listed_once():
    ListYDL.info = {"_type": "playlist", "title": "Dupes", "entries": [
        {"_type": "url", "id": "A", "url": "https://youtu.be/A", "title": "Song"},
        {"_type": "url", "id": "B", "url": "https://youtu.be/B", "title": "Song"},   # same title, other video
        {"_type": "url", "id": "A", "url": "https://youtu.be/A", "title": "Song"},   # exact repeat
    ]}
    info = list_playlist("https://youtube.com/playlist?list=PL1", ydl_class=ListYDL, deno_path=None)
    assert [i.url for i in info.items] == ["https://youtu.be/A", "https://youtu.be/B"]



# ---------- One look at the link (convert_link) ----------

from ytconv.converter import convert_link


class LookYDL(FakeYDL):
    """Records how yt-dlp is used: the look-up (process=False), then the download."""
    calls = []
    answer = None            # what the look-up returns
    process_error = None     # make reusing the look-up fail

    def extract_info(self, url, download=True, process=True, extra_info=None):
        LookYDL.calls.append(("lookup" if not process else "download", url))
        if not process:
            if FakeYDL.error:
                raise DownloadError(FakeYDL.error)
            return LookYDL.answer
        return self._download()

    def process_ie_result(self, info, download=True, extra_info=None):
        LookYDL.calls.append(("reuse", info.get("id")))
        if LookYDL.process_error:
            raise LookYDL.process_error
        return self._download()

    def _download(self):
        out = Path(self.opts["outtmpl"]).parent / "My Song.mp3"
        for hook in self.opts["progress_hooks"]:
            hook({"status": "downloading", "filename": str(out), "downloaded_bytes": 1, "total_bytes": 2})
            hook({"status": "downloading", "filename": str(out), "downloaded_bytes": 2, "total_bytes": 2})
        out.write_text("music")
        return {"requested_downloads": [{"filepath": str(out)}]}


@pytest.fixture
def look():
    LookYDL.calls, LookYDL.process_error = [], None
    LookYDL.answer = {"id": "abc", "title": "My Song"}
    return LookYDL


def link(tmp_path, url="https://youtu.be/abc", **kw):
    args = dict(fmt_id="mp3", quality="192k", output_dir=tmp_path / "out", cfg=CFG,
                ffmpeg_dir=FFMPEG, ydl_class=LookYDL, deno_path=None)
    args.update(kw)
    return convert_link(url, **args)


def test_single_video_is_looked_up_only_once(tmp_path, look):
    events = []
    result = link(tmp_path, on_progress=events.append)
    assert result == tmp_path / "out" / "My Song.mp3"
    assert [c[0] for c in look.calls] == ["lookup", "reuse"]       # no second look-up
    assert events[0].message == "Starting..." and events[-1].stage == "done"


def test_playlist_comes_back_without_downloading(tmp_path, look):
    look.answer = {"_type": "playlist", "title": "Road Trip", "entries": [
        {"_type": "url", "url": "https://youtu.be/a", "title": "A"}]}
    events = []
    result = link(tmp_path, on_progress=events.append)
    assert isinstance(result, PlaylistInfo) and result.title == "Road Trip"
    assert [c[0] for c in look.calls] == ["lookup"] and events == []


def test_whole_playlist_switch_reaches_ytdlp(tmp_path, look):
    link(tmp_path)
    assert FakeYDL.last_opts["noplaylist"] is True
    link(tmp_path, whole_playlist=True)
    assert FakeYDL.last_opts["noplaylist"] is False


def test_redirect_to_a_playlist_is_followed(tmp_path, look):
    answers = {"https://youtu.be/abc?list=PL1": {"_type": "url", "url": "https://youtube.com/playlist?list=PL1"},
               "https://youtube.com/playlist?list=PL1": {"_type": "playlist", "title": "PL", "entries": [
                   {"_type": "url", "url": "https://youtu.be/a"}]}}

    class Redirecting(LookYDL):
        def extract_info(self, url, download=True, process=True, extra_info=None):
            LookYDL.calls.append(("lookup", url))
            return answers[url]

    result = link(tmp_path, url="https://youtu.be/abc?list=PL1", ydl_class=Redirecting, whole_playlist=True)
    assert isinstance(result, PlaylistInfo) and result.title == "PL"


def test_falls_back_to_a_normal_download_if_reuse_breaks(tmp_path, look):
    look.process_error = KeyError("formats")
    result = link(tmp_path)
    assert result.name == "My Song.mp3"
    assert [c[0] for c in look.calls] == ["lookup", "reuse", "download"]


def test_real_errors_are_not_retried(tmp_path, look):
    look.process_error = DownloadError("ERROR: [youtube] abc: Private video. Sign in")
    with pytest.raises(ConversionError, match="private"):
        link(tmp_path)
    assert [c[0] for c in look.calls] == ["lookup", "reuse"]


def test_lookup_errors_are_friendly(tmp_path, look):
    FakeYDL.error = "ERROR: Unsupported URL: https://example.com"
    with pytest.raises(ConversionError, match="isn't supported"):
        link(tmp_path)


def test_cancel_while_reusing_cleans_up(tmp_path, look):
    event = threading.Event()

    def cancel_at_half(p):
        if p.percent == 50.0:
            event.set()

    with pytest.raises(ConversionCancelled):
        link(tmp_path, cancel_event=event, on_progress=cancel_at_half)
    assert list((tmp_path / "out").iterdir()) == []