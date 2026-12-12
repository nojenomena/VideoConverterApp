import json
from pathlib import Path

import pytest

from ytconv.config import ConfigError, load_config


def write(tmp_path, data):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def good():
    return {
        "default_output_dir": "~/Downloads",
        "default_format": "mp3",
        "formats": {
            "mp3": {"kind": "audio", "qualities": ["192k"], "default_quality": "192k"},
        },
    }


def test_real_config_loads():
    cfg = load_config()  # the project's own config.json
    assert "mp3" in cfg["formats"] and "mp4" in cfg["formats"]
    assert cfg["default_format"] in cfg["formats"]


def test_output_dir_is_expanded(tmp_path):
    cfg = load_config(write(tmp_path, good()))
    assert "~" not in cfg["default_output_dir"]
    assert Path(cfg["default_output_dir"]) == Path("~/Downloads").expanduser()


def test_label_defaults_to_id(tmp_path):
    cfg = load_config(write(tmp_path, good()))
    assert cfg["formats"]["mp3"]["label"] == "MP3"


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.json")


def test_bad_json(tmp_path):
    p = tmp_path / "config.json"
    p.write_text("{ not json", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(p)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda d: d.update(formats={}), "formats"),
        (lambda d: d["formats"]["mp3"].update(kind="podcast"), "kind"),
        (lambda d: d["formats"]["mp3"].update(qualities=[]), "qualities"),
        (lambda d: d["formats"]["mp3"].update(default_quality="999k"), "default_quality"),
        (lambda d: d.update(default_format="avi"), "default_format"),
    ],
)
def test_mistakes_are_caught(tmp_path, change, message):
    data = good()
    change(data)
    with pytest.raises(ConfigError, match=message):
        load_config(write(tmp_path, data))