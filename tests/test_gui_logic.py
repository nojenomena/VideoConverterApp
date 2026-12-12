import pytest

from ytconv.config import load_config
from ytconv.converter import Progress
from ytconv.gui_logic import (
    ProgressTracker,
    format_id_from_label,
    format_labels,
    label_for,
    quality_choices,
)

CFG = load_config()


def test_labels_follow_config_order():
    assert format_labels(CFG)[0] == CFG["formats"]["mp3"]["label"]
    assert len(format_labels(CFG)) == len(CFG["formats"])


def test_label_round_trip():
    for fmt_id in CFG["formats"]:
        assert format_id_from_label(CFG, label_for(CFG, fmt_id)) == fmt_id


def test_unknown_label():
    with pytest.raises(KeyError):
        format_id_from_label(CFG, "AVI (video)")


def test_quality_choices_change_with_format():
    mp3, mp3_default = quality_choices(CFG, "mp3")
    wav, wav_default = quality_choices(CFG, "wav")
    mp4, mp4_default = quality_choices(CFG, "mp4")
    assert "320k" in mp3 and mp3_default in mp3
    assert wav == ["lossless"] and wav_default == "lossless"
    assert "720p" in mp4 and mp4_default in mp4


def dl(percent, message="Downloading..."):
    return Progress("downloading", percent, message)


def test_audio_progress():
    t = ProgressTracker("audio")
    assert t.update(dl(0.0, "Starting..."))[1] == "Starting..."
    value, text, moving = t.update(dl(50.0))
    assert value == pytest.approx(0.45) and "50%" in text and not moving
    t.update(dl(100.0, "Download finished"))
    value, text, moving = t.update(Progress("converting", None, "Converting..."))
    assert value == pytest.approx(0.9) and moving
    value, text, moving = t.update(Progress("done", 100.0, "Saved: a.mp3"))
    assert value == 1.0 and text == "Saved: a.mp3" and not moving


def test_video_two_streams_fill_one_bar():
    t = ProgressTracker("video")
    v1, text1, _ = t.update(dl(100.0))
    assert v1 == pytest.approx(0.45) and "part 1 of 2" in text1
    t.update(dl(100.0, "Download finished"))
    v2, text2, _ = t.update(dl(50.0))         # second stream starts
    assert v2 == pytest.approx(0.675) and "part 2 of 2" in text2
    t.update(dl(100.0, "Download finished"))
    v3, _, moving = t.update(Progress("converting", None, "Converting..."))
    assert v3 == pytest.approx(0.9) and moving


def test_bar_never_goes_backwards_and_unknown_percent_keeps_value():
    t = ProgressTracker("audio")
    t.update(dl(60.0))
    value, _, _ = t.update(dl(30.0))
    assert value == pytest.approx(0.54)
    value, text, _ = t.update(dl(None))
    assert value == pytest.approx(0.54) and text == "Downloading..."


def test_video_with_single_stream_still_reaches_converting():
    t = ProgressTracker("video")
    t.update(dl(100.0, "Download finished"))
    value, _, moving = t.update(Progress("converting", None, "Converting..."))
    assert value == pytest.approx(0.9) and moving


# ---------- Playlists ----------

from pathlib import Path

from ytconv.converter import PlaylistResult
from ytconv.gui_logic import BatchTracker, playlist_summary


def vid(index, total, percent, message="Downloading...", stage="downloading"):
    return Progress(stage, percent, message, index=index, total=total)


def test_batch_bar_spans_the_whole_playlist():
    t = BatchTracker("audio", 4)
    value, text, _ = t.update(vid(1, 4, 50.0))
    assert value == pytest.approx(0.45 / 4) and text.startswith("Video 1 of 4: ")
    t.update(vid(1, 4, None, "Saved: a.mp3", stage="done"))
    value, text, _ = t.update(vid(3, 4, 0.0, "Starting..."))     # video 2 failed, 3 starts
    assert value == pytest.approx(2 / 4) and text == "Video 3 of 4: Starting..."
    value, _, _ = t.update(vid(3, 4, 50.0))
    assert value == pytest.approx((2 + 0.45) / 4)


def test_batch_video_parts_and_converting_still_work():
    t = BatchTracker("video", 2)
    t.update(vid(2, 2, 100.0, "Download finished"))
    value, text, _ = t.update(vid(2, 2, 50.0))
    assert "Video 2 of 2" in text and "part 2 of 2" in text
    value, _, moving = t.update(vid(2, 2, None, "Converting...", stage="converting"))
    assert value == pytest.approx((1 + 0.9) / 2) and moving


def result(saved=0, failed=(), total=3, cancelled=False):
    return PlaylistResult(folder=Path("out/List"), total=total,
                          saved=[Path(f"{i}.mp3") for i in range(saved)],
                          failed=list(failed), cancelled=cancelled)


def test_summary_all_saved():
    assert playlist_summary(result(saved=3)) == ("Done! Saved 3 of 3.", True)


def test_summary_lists_failures():
    text, ok = playlist_summary(result(saved=2, failed=[("Song B", "That video is private.")]))
    assert text == "Done! Saved 2 of 3. 1 failed:\n\u2022 Song B: That video is private." and not ok


def test_summary_shortens_long_failure_lists():
    failed = [(f"S{i}", "That video is unavailable (removed or blocked).") for i in range(5)]
    text, _ = playlist_summary(result(saved=0, failed=failed, total=5))
    assert "5 failed:" in text and "S2:" in text and "S3:" not in text and text.endswith("...and 2 more")
    assert text.count("\n") == 4   # 3 titles + the "more" line


def test_summary_after_cancel():
    text, ok = playlist_summary(result(saved=1, cancelled=True))
    assert text.startswith("Cancelled. Kept 1 finished video;") and not ok
    assert "4 finished videos" in playlist_summary(result(saved=4, cancelled=True))[0]


# ---------- yt-dlp may be out of date ----------

from ytconv.converter import ConversionError
from ytconv.gui_logic import error_message
from ytconv.ytdlp_info import OUTDATED_HINT


def test_outdated_hint_shown_once_after_failures():
    r = result(saved=1, failed=[("A", "The site refused the download (HTTP 403)."),
                                ("B", "The site refused the download (HTTP 403).")])
    r.maybe_outdated = True
    text, _ = playlist_summary(r)
    assert text.count(OUTDATED_HINT) == 1 and text.endswith(OUTDATED_HINT)


def test_no_hint_for_normal_failures():
    text, _ = playlist_summary(result(saved=2, failed=[("B", "That video is private.")]))
    assert OUTDATED_HINT not in text


def test_error_message_adds_hint_only_when_outdated():
    assert error_message(ConversionError("That video is private.")) == "That video is private."
    assert error_message(ConversionError("Blocked.", outdated=True)) == f"Blocked.\n{OUTDATED_HINT}"


# ---------- Whole playlist checkbox ----------

from ytconv.gui_logic import is_video_in_playlist


@pytest.mark.parametrize("url, expected", [
    ("https://www.youtube.com/watch?v=abc&list=PL123", True),
    ("https://www.youtube.com/watch?list=PL123&v=abc&index=3", True),
    ("https://youtu.be/abc?list=PL123", True),
    ("https://music.youtube.com/watch?v=abc&list=RDAMVMabc", True),   # a Mix counts too
    ("youtube.com/watch?v=abc&list=PL123", True),                     # pasted without https://
    ("  https://www.youtube.com/watch?v=abc&list=PL123  ", True),
    ("https://www.youtube.com/watch?v=abc", False),                   # just a video
    ("https://www.youtube.com/playlist?list=PL123", False),           # always the whole playlist
    ("https://www.youtube.com/watch?v=abc&list=", False),
    ("https://youtu.be/?list=PL123", False),
    ("", False),
    ("not a link", False),
])
def test_is_video_in_playlist(url, expected):
    assert is_video_in_playlist(url) is expected


# ---------- The queue ----------

import threading

from ytconv.converter import ConversionCancelled, PlaylistInfo, PlaylistItem
from ytconv.gui_logic import (
    LinkQueue,
    QueueItem,
    QueueResult,
    LinkOutcome,
    QueueTracker,
    output_folder,
    queue_summary,
    run_queue,
    short_link,
)


def test_queue_add_ignores_empty_and_duplicates():
    q = LinkQueue()
    assert q.add("  https://youtu.be/a  ") == (True, "")
    assert q.add("https://youtu.be/a") == (False, "That link is already in the queue.")
    assert q.add("   ") == (False, "Paste a video link first.")
    assert [i.url for i in q.items] == ["https://youtu.be/a"]


def test_paste_several_lines_adds_each_link():
    q = LinkQueue()
    q.add("https://youtu.be/a")
    added, note = q.add_lines("https://youtu.be/a\n\nhttps://youtu.be/b\r\nhttps://youtu.be/c\n")
    assert added == 2 and note == "1 link was already in the queue."
    assert [i.url for i in q.items] == ["https://youtu.be/a", "https://youtu.be/b", "https://youtu.be/c"]
    assert q.add_lines("  \n ") == (0, "The clipboard has no link in it.")


def test_queue_remove():
    q = LinkQueue()
    for u in ("a", "b", "c"):
        q.add(u)
    q.remove(1)
    q.remove(9)          # out of range: nothing happens
    assert [i.url for i in q.items] == ["a", "c"]


def test_whole_playlist_only_offered_for_a_video_inside_a_playlist():
    assert QueueItem("https://www.youtube.com/watch?v=a&list=PL1").can_be_whole
    assert not QueueItem("https://www.youtube.com/watch?v=a").can_be_whole
    assert not QueueItem("https://www.youtube.com/playlist?list=PL1").can_be_whole


def test_short_link():
    assert short_link("https://www.youtube.com/watch?v=abc") == "youtube.com/watch?v=abc"
    long = "https://www.youtube.com/watch?v=abc&list=" + "P" * 80
    s = short_link(long, 40)
    assert len(s) == 40 and "..." in s and s.startswith("youtube.com/watch")


def test_queue_bar_spans_all_links():
    t = QueueTracker("audio", 4)
    t.start_link(1)
    value, text, _ = t.update(dl(50.0))
    assert value == pytest.approx(0.45 / 4) and text.startswith("Link 1 of 4 \u00b7 Downloading")
    t.start_link(3)                                   # link 2 failed straight away
    assert t.value == pytest.approx(2 / 4)
    t.start_playlist(2)
    value, text, _ = t.update(vid(2, 2, 50.0))        # 2nd of 2 videos, half way
    assert value == pytest.approx((2 + (1 + 0.45) / 2) / 4)
    assert text.startswith("Link 3 of 4 \u00b7 Video 2 of 2: ")


def test_single_link_has_no_link_prefix():
    t = QueueTracker("audio", 1)
    t.start_link(1)
    assert t.update(dl(50.0))[1] == "Downloading... 50%"


# --- run_queue with fake converters ---

class FakeRun:
    """Fake convert_link / convert_playlist: 'bad' links fail, 'list' links are playlists."""
    def __init__(self, cancel_on=None):
        self.calls = []
        self.cancel_on = cancel_on

    def link(self, url, fmt_id, quality, folder, on_progress=None, cfg=None, cancel_event=None,
             whole_playlist=False):
        self.calls.append((url, whole_playlist))
        if self.cancel_on == url:
            cancel_event.set()
            raise ConversionCancelled()
        if "bad" in url:
            raise ConversionError("That video is private.")
        if "list" in url:
            return PlaylistInfo("Road Trip", [PlaylistItem("v1", "A"), PlaylistItem("v2", "B")], True)
        on_progress(Progress("done", 100.0, "Saved"))
        return Path(folder) / f"{url}.mp3"

    def playlist(self, playlist, fmt_id, quality, folder, on_progress=None, cfg=None, cancel_event=None):
        return PlaylistResult(folder=Path(folder) / playlist.title, total=2,
                              saved=[Path(folder) / playlist.title / "A.mp3"],
                              failed=[("B", "That video is private.")])


def queue_of(*urls):
    return [QueueItem(u) for u in urls]


def run_fake(items, fake, event=None):
    sent = []
    result = run_queue(items, "mp3", "192k", "out", {}, sent.append, event or threading.Event(),
                       convert_link_fn=fake.link, convert_playlist_fn=fake.playlist)
    return result, sent


def test_queue_runs_in_order_skipping_failures():
    fake = FakeRun()
    result, sent = run_fake(queue_of("one", "bad", "list", "two"), fake)
    assert [c[0] for c in fake.calls] == ["one", "bad", "list", "two"]
    assert [o.ok for o in result.outcomes] == [True, False, True, True]
    assert ("link_start", 3) in sent and ("playlist_start", 2) in sent
    text, how = queue_summary(result)
    assert text.startswith("Done! 3 of 4 links converted.") and how == "normal"
    assert "bad: That video is private." in text and "Road Trip: 1 video failed" in text


def test_whole_playlist_only_passed_when_ticked_and_it_applies():
    fake = FakeRun()
    items = [QueueItem("https://www.youtube.com/watch?v=a&list=PL1", whole_playlist=True),
             QueueItem("https://www.youtube.com/watch?v=b", whole_playlist=True),
             QueueItem("https://www.youtube.com/watch?v=c&list=PL2")]
    run_fake(items, fake)
    assert [c[1] for c in fake.calls] == [True, False, False]


def test_cancel_stops_the_queue_and_keeps_finished_links():
    fake = FakeRun(cancel_on="two")
    result, _ = run_fake(queue_of("one", "two", "three"), fake)
    assert result.cancelled and [c[0] for c in fake.calls] == ["one", "two"]
    assert queue_summary(result) == (
        "Cancelled. Finished files from 1 link were kept; any unfinished file was deleted.", "normal")


def test_cancelled_playlist_with_finished_videos_counts_as_kept():
    stopped = PlaylistResult(folder=Path("out/L"), total=3, saved=[Path("1.mp3")], cancelled=True)
    r = QueueResult(total=3, cancelled=True, outcomes=[LinkOutcome("a", path=Path("out/a.mp3")),
                                                      LinkOutcome("l", playlist=stopped)])
    assert queue_summary(r)[0].startswith("Cancelled. Finished files from 2 links were kept;")


def test_all_good_is_success_and_nothing_good_is_error():
    assert queue_summary(run_fake(queue_of("one", "two"), FakeRun())[0]) == \
        ("Done! 2 of 2 links converted.", "success")
    text, how = queue_summary(run_fake(queue_of("bad1", "bad2"), FakeRun())[0])
    assert text.startswith("Done! 0 of 2 links converted.") and how == "error"


def test_one_link_keeps_the_old_messages():
    assert queue_summary(run_fake(queue_of("one"), FakeRun())[0]) == ("Done! Saved: one.mp3", "success")
    assert queue_summary(run_fake(queue_of("bad"), FakeRun())[0]) == ("That video is private.", "error")
    assert queue_summary(run_fake(queue_of("one"), FakeRun(cancel_on="one"))[0]) == \
        ("Cancelled. Partial files were deleted.", "normal")
    text, _ = queue_summary(run_fake(queue_of("list"), FakeRun())[0])
    assert text.startswith("Done! Saved 1 of 2.")


def test_outdated_hint_once_for_the_queue():
    r = QueueResult(total=2, outcomes=[LinkOutcome("a", error="Blocked.", outdated=True),
                                       LinkOutcome("b", error="Blocked.", outdated=True)])
    assert queue_summary(r)[0].count(OUTDATED_HINT) == 1


def test_marks_after_a_run():
    assert LinkOutcome("a", path=Path("a.mp3")).mark == "done"
    assert LinkOutcome("a", error="x").mark == "failed"
    cancelled = PlaylistResult(folder=Path("L"), total=3, saved=[Path("1.mp3")], cancelled=True)
    assert LinkOutcome("a", playlist=cancelled).mark == ""


def test_open_folder_goes_where_everything_landed():
    one_place = QueueResult(total=2, outcomes=[LinkOutcome("a", path=Path("out/a.mp3")),
                                               LinkOutcome("b", path=Path("out/b.mp3"))])
    assert output_folder(one_place, "default") == str(Path("out"))
    two_places = QueueResult(total=2, outcomes=[
        LinkOutcome("a", path=Path("out/a.mp3")),
        LinkOutcome("l", playlist=PlaylistResult(folder=Path("out/List"), total=1, saved=[Path("x.mp3")]))])
    assert output_folder(two_places, "default") == "default"
    assert output_folder(QueueResult(total=1, outcomes=[LinkOutcome("a", error="x")]), "default") is None


# ---------- previews in the queue (1o) ----------

from ytconv.gui_logic import LOADING, previews_enabled, row_text, shorten
from ytconv.preview import UNAVAILABLE, Preview, PreviewResult


def test_new_links_are_looked_up_once():
    q = LinkQueue()
    q.add("https://youtu.be/a")
    q.add("https://youtu.be/b")
    first = q.take_new_for_preview()
    assert [it.url for it in first] == ["https://youtu.be/a", "https://youtu.be/b"]
    assert all(it.preview_state == "loading" for it in first)
    q.add("https://youtu.be/c")
    assert [it.url for it in q.take_new_for_preview()] == ["https://youtu.be/c"]
    assert q.take_new_for_preview() == []


def test_preview_lands_on_its_own_row_even_after_a_removal():
    q = LinkQueue()
    for u in ("https://youtu.be/a", "https://youtu.be/b"):
        q.add(u)
    a, b = q.take_new_for_preview()
    q.remove(0)                                       # b is now at index 0
    result = PreviewResult(b, Preview("Song B", "Chan \u00b7 3:45", None), image="PIC")
    assert q.apply_preview(result, make_image=lambda img: "ctk:" + img) is b
    assert (b.preview_state, b.title, b.detail, b.image) == ("ready", "Song B", "Chan \u00b7 3:45", "ctk:PIC")
    # the removed row's result is ignored
    assert q.apply_preview(PreviewResult(a, Preview("Song A", "", None))) is None
    assert a.preview_state == "loading"


def test_preview_without_picture_keeps_the_title():
    q = LinkQueue()
    q.add("https://youtu.be/a")
    (a,) = q.take_new_for_preview()
    called = []
    q.apply_preview(PreviewResult(a, Preview("Song", "Chan", "http://x/t.jpg"), image=None),
                    make_image=lambda img: called.append(img))
    assert a.preview_state == "ready" and a.title == "Song" and a.image is None
    assert called == []                               # no picture -> nothing to convert


def test_failed_preview():
    q = LinkQueue()
    q.add("https://youtu.be/a")
    (a,) = q.take_new_for_preview()
    q.apply_preview(PreviewResult(a, None, None, UNAVAILABLE))
    assert a.preview_state == "failed"
    assert row_text(a) == ("youtu.be/a", UNAVAILABLE)


def test_same_link_twice_is_still_ignored_with_previews():
    q = LinkQueue()
    q.add("https://youtu.be/a")
    q.take_new_for_preview()
    q.items[0].title = "Song"
    assert q.add("https://youtu.be/a")[0] is False


def test_row_text_for_each_state():
    item = QueueItem("https://www.youtube.com/watch?v=abc")
    assert row_text(item) == ("youtube.com/watch?v=abc", "")              # previews off
    item.preview_state = "loading"
    assert row_text(item) == ("youtube.com/watch?v=abc", LOADING)
    item.preview_state, item.title, item.detail = "ready", "My Song", "Chan \u00b7 3:45"
    assert row_text(item) == ("My Song", "Chan \u00b7 3:45")
    item.title = ""                                                       # no title -> the link
    assert row_text(item)[0] == "youtube.com/watch?v=abc"


def test_long_titles_are_cut():
    assert shorten("Short", 10) == "Short"
    assert shorten("A title that is far too long", 12) == "A title t..."
    assert len(shorten("x" * 100, 48)) == 48
    assert shorten("Two\nlines   here", 40) == "Two lines here"


def test_previews_switch():
    assert previews_enabled({}) is True
    assert previews_enabled({"queue_previews": False}) is False
    assert previews_enabled(CFG) is True