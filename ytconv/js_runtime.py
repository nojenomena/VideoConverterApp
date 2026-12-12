"""Find Deno, the JavaScript runtime yt-dlp uses to unlock YouTube's video streams.

Deno is optional: if it isn't found, yt-dlp still runs, but some YouTube videos
or qualities may fail.
"""
import shutil
from pathlib import Path
from typing import Callable, Optional

from .ffmpeg_locator import exe_name
from .paths import resource_dir

BUNDLED_FOLDER = "deno"


def find_deno(
    base_dir: Optional[Path] = None,
    which: Callable[[str], Optional[str]] = shutil.which,
) -> Optional[Path]:
    """Path to deno(.exe): the app's own copy (<base>/deno/) first, then PATH. None if not found."""
    base = Path(base_dir) if base_dir is not None else resource_dir()

    bundled = base / BUNDLED_FOLDER / exe_name("deno")
    if bundled.is_file():
        return bundled

    found = which("deno")
    return Path(found) if found else None