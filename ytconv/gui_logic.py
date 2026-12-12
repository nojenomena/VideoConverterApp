"""The window's logic, kept free of widgets so it can be unit-tested."""
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from .converter import (
    ConversionCancelled,
    ConversionError,
    PlaylistInfo,
    PlaylistResult,
    Progress,
    convert_link,
    convert_playlist,
)
from .preview import UNAVAILABLE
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


# ---------- the queue of links ----------

@dataclass
class QueueItem:
    url: str
    whole_playlist: bool = False   # only used when the link is a video inside a playlist
    mark: str = ""                 # "" before a run, then "done" or "failed"
    # Preview (display only; Convert looks the link up again):
    # "" = not asked for, then "loading" -> "ready" or "failed"
    preview_state: str = field(default="", compare=False)
    title: str = field(default="", compare=False)
    detail: str = field(default="", compare=False)
    image: object = field(default=None, compare=False, repr=False)   # the window's picture

    @property
    def can_be_whole(self) -> bool:
        return is_video_in_playlist(self.url)


class LinkQueue:
    """The links waiting to be converted, in order. Same link twice is ignored."""

    def __init__(self):
        self.items: List[QueueItem] = []

    def __len__(self):
        return len(self.items)

    def add(self, url: str) -> Tuple[bool, str]:
        """(added?, note for the status line)."""
        url = (url or "").strip()
        if not url:
            return False, "Paste a video link first."
        if any(item.url == url for item in self.items):
            return False, "That link is already in the queue."
        self.items.append(QueueItem(url))
        return True, ""

    def add_lines(self, text: str) -> Tuple[int, str]:
        """Add every non-empty line (pasting several links at once). (how many added, note)."""
        added, skipped = 0, 0
        for line in (text or "").splitlines():
            if not line.strip():
                continue
            ok, _ = self.add(line)
            added += ok
            skipped += not ok
        if added == 0 and skipped == 0:
            return 0, "The clipboard has no link in it."
        if skipped:
            same = "1 link was" if skipped == 1 else f"{skipped} links were"
            return added, f"{same} already in the queue."
        return added, ""

    def remove(self, index: int) -> None:
        if 0 <= index < len(self.items):
            del self.items[index]

    def take_new_for_preview(self) -> List[QueueItem]:
        """Links that haven't been looked up yet; they're marked "loading" so each is asked once."""
        new = [item for item in self.items if not item.preview_state]
        for item in new:
            item.preview_state = "loading"
        return new

    def apply_preview(self, result, make_image: Callable = lambda image: image) -> Optional[QueueItem]:
        """Store a finished lookup on its row. result.key is the QueueItem itself (rows can be
        removed while it loads, so an index would point at the wrong row).
        Returns the item, or None if it was removed meanwhile.
        make_image turns the Pillow picture into what the window shows (only called if there is one)."""
        item = next((it for it in self.items if it is result.key), None)
        if item is None:
            return None
        if result.preview is None:
            item.preview_state = "failed"
            item.title, item.detail, item.image = "", "", None
            return item
        item.preview_state = "ready"
        item.title = result.preview.title
        item.detail = result.preview.detail
        item.image = make_image(result.image) if result.image is not None else None
        return item


LOADING = "Loading preview..."


def previews_enabled(cfg: dict) -> bool:
    return bool(cfg.get("queue_previews", True))


def shorten(text: str, max_len: int) -> str:
    """Cut a long title at the end: 'A very long ti...'."""
    text = " ".join((text or "").split())     # titles can contain newlines or double spaces
    return text if len(text) <= max_len else text[: max_len - 3].rstrip() + "..."


def row_text(item: QueueItem, max_len: int = 48) -> Tuple[str, str]:
    """(main line, grey line under it) for a queue row."""
    if item.preview_state == "ready":
        return shorten(item.title, max_len) or short_link(item.url, max_len), item.detail
    under = {"loading": LOADING, "failed": UNAVAILABLE}.get(item.preview_state, "")
    return short_link(item.url, max_len), under


def short_link(url: str, max_len: int = 60) -> str:
    """A link shortened for the queue list: drops https://www. and cuts the middle if long."""
    text = (url or "").strip()
    for prefix in ("https://", "http://"):
        if text.lower().startswith(prefix):
            text = text[len(prefix):]
            break
    if text.lower().startswith("www."):
        text = text[4:]
    if len(text) <= max_len:
        return text
    keep = max_len - 3
    return text[: keep - keep // 3] + "..." + text[-(keep // 3):]


class QueueTracker:
    """One progress bar across the whole queue: each link gets an equal slice, and inside
    it the normal single-video or playlist tracker does the work."""

    def __init__(self, kind: str, total_links: int):
        self.kind = kind
        self.total = max(1, total_links)
        self.link = 1
        self.inner = ProgressTracker(kind)
        self.value = 0.0

    def start_link(self, link: int) -> None:
        self.link = link
        self.inner = ProgressTracker(self.kind)
        self.value = max(self.value, (link - 1) / self.total)

    def start_playlist(self, videos: int) -> None:
        self.inner = BatchTracker(self.kind, videos)

    def prefix(self) -> str:
        return f"Link {self.link} of {self.total} \u00b7 " if self.total > 1 else ""

    def update(self, p: Progress) -> Tuple[float, str, bool]:
        inner_value, text, moving = self.inner.update(p)
        self.value = max(self.value, (self.link - 1 + inner_value) / self.total)
        return self.value, self.prefix() + text, moving


@dataclass
class LinkOutcome:
    url: str
    path: Optional[Path] = None              # a single video's file
    playlist: Optional[PlaylistResult] = None
    error: str = ""
    outdated: bool = False

    @property
    def mark(self) -> str:
        """The queue-list mark: "done", "failed", or "" for a playlist that was cancelled part-way."""
        if self.playlist is not None and self.playlist.cancelled:
            return ""
        return "done" if self.ok else "failed"

    @property
    def ok(self) -> bool:
        if self.playlist is not None:
            return bool(self.playlist.saved) and not self.playlist.cancelled
        return self.path is not None


@dataclass
class QueueResult:
    outcomes: List[LinkOutcome] = field(default_factory=list)
    total: int = 0
    cancelled: bool = False


def run_queue(items: List[QueueItem], fmt_id: str, quality: str, folder, cfg: dict,
              emit: Callable, cancel_event,
              convert_link_fn=convert_link, convert_playlist_fn=convert_playlist) -> QueueResult:
    """Convert every link in order (runs on the worker thread). Sends ("link_start", n) and
    ("playlist_start", videos) messages plus Progress events through `emit`.
    A failed link is skipped; Cancel stops the queue and keeps what's finished."""
    result = QueueResult(total=len(items))
    for number, item in enumerate(items, start=1):
        if cancel_event.is_set():
            result.cancelled = True
            break
        emit(("link_start", number))
        outcome = LinkOutcome(item.url)
        try:
            found = convert_link_fn(item.url, fmt_id, quality, folder, on_progress=emit, cfg=cfg,
                                    cancel_event=cancel_event,
                                    whole_playlist=item.whole_playlist and item.can_be_whole)
            if isinstance(found, PlaylistInfo):
                if cancel_event.is_set():
                    raise ConversionCancelled()
                emit(("playlist_start", len(found.items)))
                outcome.playlist = convert_playlist_fn(found, fmt_id, quality, folder, on_progress=emit,
                                                       cfg=cfg, cancel_event=cancel_event)
                outcome.outdated = outcome.playlist.maybe_outdated
                if outcome.playlist.cancelled:
                    result.outcomes.append(outcome)
                    result.cancelled = True
                    break
            else:
                outcome.path = found
        except ConversionCancelled:
            result.cancelled = True
            break
        except ConversionError as e:
            outcome.error, outcome.outdated = str(e), e.outdated
        except Exception as e:  # one broken link must not stop the rest
            outcome.error = f"Unexpected error: {e}"
        result.outcomes.append(outcome)
    return result


def queue_summary(result: QueueResult) -> Tuple[str, str]:
    """(status text, "success" | "error" | "normal") for the end of a queue run."""
    outcomes = result.outcomes
    # One link: the same messages as before the queue existed.
    if result.total == 1 and result.cancelled:
        if outcomes and outcomes[0].playlist is not None:
            return playlist_summary(outcomes[0].playlist)[0], "normal"
        return "Cancelled. Partial files were deleted.", "normal"
    if result.total == 1 and len(outcomes) == 1:
        only = outcomes[0]
        if only.playlist is not None:
            text, all_good = playlist_summary(only.playlist)
            return text, "success" if all_good else ("error" if not only.playlist.saved else "normal")
        if only.path is not None:
            return f"Done! Saved: {only.path.name}", "success"
        return only.error + (f"\n{OUTDATED_HINT}" if only.outdated else ""), "error"

    done = sum(o.ok for o in outcomes)
    if result.cancelled:
        # a playlist stopped part-way still left its finished videos behind
        kept = sum(o.ok or bool(o.playlist and o.playlist.saved) for o in outcomes)
        links = "1 link" if kept == 1 else f"{kept} links"
        text = f"Cancelled. Finished files from {links} were kept; any unfinished file was deleted."
    else:
        text = f"Done! {done} of {result.total} links converted."
    lines = []
    for o in outcomes:
        if o.error:
            lines.append(f"\u2022 {short_link(o.url, 40)}: {o.error}")
        elif o.playlist is not None and o.playlist.failed:
            n = len(o.playlist.failed)
            lines.append(f"\u2022 {o.playlist.folder.name}: {n} video{'s' if n > 1 else ''} failed")
    if lines:
        shown = lines[:MAX_FAILED_SHOWN]
        if len(lines) > len(shown):
            shown.append(f"\u2022 ...and {len(lines) - len(shown)} more")
        text += "\n" + "\n".join(shown)
    if any(o.outdated for o in outcomes):
        text += "\n" + OUTDATED_HINT
    if result.cancelled:
        return text, "normal"
    return text, "success" if done == result.total and not lines else ("error" if done == 0 else "normal")


def output_folder(result: QueueResult, default_folder: str) -> Optional[str]:
    """Where "Open folder" should go: the one place everything landed, else the Save-to folder.
    None if nothing was saved."""
    places = set()
    for o in result.outcomes:
        if o.path is not None:
            places.add(str(o.path.parent))
        elif o.playlist is not None and o.playlist.saved:
            places.add(str(o.playlist.folder))
    if not places:
        return None
    return places.pop() if len(places) == 1 else default_folder