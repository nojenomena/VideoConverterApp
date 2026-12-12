"""Load and check config.json (formats, quality presets, defaults)."""
import json
from pathlib import Path
from typing import Optional

from .paths import resource_dir

VALID_KINDS = {"audio", "video"}


class ConfigError(ValueError):
    """Raised when config.json is missing or has a mistake in it."""


def load_config(path: Optional[Path] = None) -> dict:
    """Read config.json, check it, and expand the default output folder."""
    path = Path(path) if path is not None else resource_dir() / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Config file not found: {path}")
    except json.JSONDecodeError as e:
        raise ConfigError(f"config.json is not valid JSON: {e}")

    formats = data.get("formats")
    if not isinstance(formats, dict) or not formats:
        raise ConfigError("config.json needs a non-empty 'formats' section.")

    for fmt_id, fmt in formats.items():
        kind = fmt.get("kind")
        if kind not in VALID_KINDS:
            raise ConfigError(f"Format '{fmt_id}': kind must be 'audio' or 'video', got {kind!r}.")
        qualities = fmt.get("qualities")
        if not isinstance(qualities, list) or not qualities:
            raise ConfigError(f"Format '{fmt_id}': 'qualities' must be a non-empty list.")
        if fmt.get("default_quality") not in qualities:
            raise ConfigError(f"Format '{fmt_id}': 'default_quality' must be one of {qualities}.")
        fmt.setdefault("label", fmt_id.upper())

    if data.get("default_format") not in formats:
        raise ConfigError("'default_format' must be one of the formats listed.")

    out = data.get("default_output_dir") or "~/Downloads"
    data["default_output_dir"] = str(Path(out).expanduser())
    return data