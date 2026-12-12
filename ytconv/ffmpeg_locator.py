"""Find the folder that holds ffmpeg and ffprobe (yt-dlp needs both)."""
import os
import shutil
from pathlib import Path
from typing import Callable, Optional

from .paths import resource_dir

BUNDLED_FOLDER = "ffmpeg"


class FFmpegNotFoundError(RuntimeError):
    """Raised when neither the bundled copy nor PATH has ffmpeg + ffprobe."""


def exe_name(tool: str) -> str:
    """'ffmpeg' -> 'ffmpeg.exe' on Windows, unchanged elsewhere."""
    return tool + ".exe" if os.name == "nt" else tool


def _has_both(folder: Path) -> bool:
    return (folder / exe_name("ffmpeg")).is_file() and (folder / exe_name("ffprobe")).is_file()


def find_ffmpeg_dir(
    base_dir: Optional[Path] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> Path:
    """Return the folder containing ffmpeg and ffprobe.

    Order: the app's own copy (<base>/ffmpeg/) first, then the system PATH.
    """
    base = Path(base_dir) if base_dir is not None else resource_dir()

    bundled = base / BUNDLED_FOLDER
    if _has_both(bundled):
        return bundled

    found = which("ffmpeg")
    if found:
        folder = Path(found).parent
        if _has_both(folder):
            return folder

    raise FFmpegNotFoundError(
        "FFmpeg was not found. Put ffmpeg.exe and ffprobe.exe in the app's "
        f"'{BUNDLED_FOLDER}' folder, or install it with: winget install Gyan.FFmpeg"
    )