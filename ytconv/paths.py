"""Where the app's own files live, both when run from source and from the built .exe."""
import sys
from pathlib import Path


def resource_dir() -> Path:
    """Folder holding config.json and the bundled ffmpeg folder.

    - Built .exe (PyInstaller one-folder): the _internal folder next to the exe.
    - Running from source: the project root (the folder above ytconv/).
    """
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        return Path(bundled)
    return Path(__file__).resolve().parent.parent