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