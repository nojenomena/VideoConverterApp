"""The window's logic, kept free of widgets so it can be unit-tested."""
from typing import List, Tuple
from urllib.parse import parse_qs, urlparse

from .converter import ConversionError, PlaylistResult, Progress
from .ytdlp_info import OUTDATED_HINT


def format_labels(cfg: dict) -> List[str]:
    """Dropdown text for every format, in config order: ['MP3 (audio)', ...]."""
    return [fmt["label"] for fmt in cfg["formats"].values()]


def format_id_from_label(cfg: dict, label: str) -> str:
    for fmt_id, fmt in cfg["formats"].items():
        if fmt["label"] == label:
            return fmt_id
    raise KeyError(label)


def label_for(cfg: dict, fmt_id: str) -> str:
    return cfg["formats"][fmt_id]["label"]


def quality_choices(cfg: dict, fmt_id: str) -> Tuple[List[str], str]:
    """(list of qualities, the default one) for the chosen format."""
    fmt = cfg["formats"][fmt_id]
    return list(fmt["qualities"]), fmt["default_quality"]


class ProgressTracker:
    """Turns converter Progress events into one smooth progress bar.

    The bar is split like this:
      audio: download 0-90%, converting 90-100%
      video: first stream 0-45%, second stream 45-90%, converting/merging 90-100%
    (Video downloads the picture and the sound as two separate files.)
    """
    DOWNLOAD_SHARE = 0.9

    def __init__(self, kind: str):
        self.passes = 2 if kind == "video" else 1
        self.current_pass = 0
        self.value = 0.0
        self._pass_finished = False

    def update(self, p: Progress) -> Tuple[float, str, bool]:
        """Returns (bar value 0-1, status text, busy) where busy means 'show the moving bar'."""
        if p.stage == "done":
            self.value = 1.0
            return self.value, p.message, False

        if p.stage == "converting":
            self.value = max(self.value, self.DOWNLOAD_SHARE)
            return self.value, "Converting... (this can take a moment)", True

        # downloading
        if p.message == "Starting...":
            return self.value, "Starting...", False
        if self._pass_finished and p.percent is not None and p.percent < 100:
            # a new stream started after the previous one finished
            self.current_pass = min(self.current_pass + 1, self.passes - 1)
            self._pass_finished = False
        if p.percent is not None and p.percent >= 100 and p.message == "Download finished":
            self._pass_finished = True

        if p.percent is None:
            return self.value, "Downloading...", False

        share = self.DOWNLOAD_SHARE / self.passes
        new_value = share * self.current_pass + share * (p.percent / 100.0)
        self.value = max(self.value, new_value)  # never move backwards
        part = f" (part {self.current_pass + 1} of {self.passes})" if self.passes > 1 else ""
        return self.value, f"Downloading{part}... {p.percent:.0f}%", False
    

class BatchTracker:
    """One progress bar across a whole playlist.

    Each video gets an equal slice of the bar. Inside its slice, the normal
    ProgressTracker does the work (so video's two streams still fill smoothly).
    Example: video 3 of 12 at 50% -> (2 + 0.5) / 12.
    """

    def __init__(self, kind: str, total: int):
        self.kind = kind
        self.total = max(1, total)
        self.index = 1
        self.inner = ProgressTracker(kind)
        self.value = 0.0

    def update(self, p: Progress) -> Tuple[float, str, bool]:
        index = p.index or self.index
        if index != self.index:          # the next video started: fresh tracker for it
            self.index = index
            self.inner = ProgressTracker(self.kind)
        inner_value, text, moving = self.inner.update(p)
        new_value = (self.index - 1 + inner_value) / self.total
        self.value = max(self.value, new_value)   # never move backwards
        return self.value, f"Video {self.index} of {self.total}: {text}", moving


MAX_FAILED_SHOWN = 3


def playlist_summary(result: PlaylistResult) -> Tuple[str, bool]:
    """(status text, all_good) for the end of a playlist."""
    saved = len(result.saved)
    if result.cancelled:
        kept = "1 finished video" if saved == 1 else f"{saved} finished videos"
        text = f"Cancelled. Kept {kept}; any unfinished file was deleted."
    else:
        text = f"Done! Saved {saved} of {result.total}."
    if result.failed:
        lines = [f"\u2022 {title}: {reason}" for title, reason in result.failed[:MAX_FAILED_SHOWN]]
        more = len(result.failed) - len(lines)
        if more > 0:
            lines.append(f"\u2022 ...and {more} more")
        text += f" {len(result.failed)} failed:\n" + "\n".join(lines)
    if result.maybe_outdated:
        text += "\n" + OUTDATED_HINT    # once, not on every failed line
    return text, not result.failed and not result.cancelled


def error_message(e: ConversionError) -> str:
    """The error text for the window, plus the update hint when it looks like an old yt-dlp."""
    return f"{e}\n{OUTDATED_HINT}" if getattr(e, "outdated", False) else str(e)


def is_video_in_playlist(url: str) -> bool:
    """True for a link to one video that also names a playlist, e.g.
    youtube.com/watch?v=abc&list=PL123 or youtu.be/abc?list=PL123.
    (A plain playlist?list= link is always a whole playlist, so it's False here.)"""
    text = (url or "").strip()
    if not text:
        return False
    if "://" not in text:
        text = "https://" + text          # people often paste without https://
    try:
        parts = urlparse(text)
    except ValueError:
        return False
    query = parse_qs(parts.query)
    if not query.get("list", [""])[0].strip():
        return False
    if query.get("v", [""])[0].strip():
        return True
    host = (parts.hostname or "").lower()
    return host in ("youtu.be", "www.youtu.be") and bool(parts.path.strip("/"))