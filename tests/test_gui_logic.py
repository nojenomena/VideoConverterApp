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