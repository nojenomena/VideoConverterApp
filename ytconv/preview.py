"""Title + thumbnail previews for the queue.

yt-dlp does a quick look at the link (nothing is downloaded but the small thumbnail),
in the background, a few links at a time. Conversion still does its own lookup later.
"""
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from io import BytesIO
from typing import Callable, Optional

from .converter import AUTO, ConversionError, _follow_redirects, _resolve_deno, friendly_error

THUMB_SIZE = (96, 54)          # 16:9, "medium"
PREVIEW_WORKERS = 2            # how many links are looked up at the same time
UNAVAILABLE = "Preview unavailable"


@dataclass
class Preview:
    title: str
    detail: str                  # "Channel \u00b7 3:45" or "Playlist \u00b7 12 videos"
    thumbnail_url: Optional[str]
    is_playlist: bool = False


def format_duration(seconds) -> str:
    """225 -> '3:45', 3723 -> '1:02:03'. Unknown -> ''."""
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if total <= 0:
        return ""
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def pick_thumbnail(info: dict) -> Optional[str]:
    """A thumbnail address, preferring a small-ish one (we only show 96x54)."""
    thumbs = [t for t in (info.get("thumbnails") or []) if t.get("url")]
    sized = [t for t in thumbs if t.get("width")]
    big_enough = [t for t in sized if t["width"] >= THUMB_SIZE[0] * 2]
    if big_enough:
        return min(big_enough, key=lambda t: t["width"])["url"]   # smallest that still looks sharp
    if sized:
        return max(sized, key=lambda t: t["width"])["url"]
    if info.get("thumbnail"):
        return info["thumbnail"]
    return thumbs[-1]["url"] if thumbs else None                  # yt-dlp lists worst -> best


def lookup(url: str, ydl_class=None, deno_path=AUTO) -> Preview:
    """Ask yt-dlp what the link is. Raises ConversionError when it can't be looked up."""
    url = (url or "").strip()
    if not url:
        raise ConversionError("Paste a video link first.")
    deno_path = _resolve_deno(deno_path)
    if ydl_class is None:
        from yt_dlp import YoutubeDL as ydl_class
    from yt_dlp.utils import DownloadError

    opts = {"noplaylist": True, "quiet": True, "no_warnings": True}
    if deno_path:
        opts["js_runtimes"] = {"deno": {"path": str(deno_path)}}
    try:
        with ydl_class(opts) as ydl:
            info = _follow_redirects(ydl, url, ydl.extract_info(url, download=False, process=False)) or {}
            if info.get("_type") in ("playlist", "multi_video"):
                entries = [e for e in (info.get("entries") or []) if e]   # reads the list (may page)
                count = info.get("playlist_count") or len(entries)
                thumb = pick_thumbnail(info) or (pick_thumbnail(entries[0]) if entries else None)
                videos = "1 video" if count == 1 else f"{count} videos"
                return Preview(info.get("title") or "Playlist", f"Playlist \u00b7 {videos}", thumb, True)
    except DownloadError as e:
        raise ConversionError(friendly_error(str(e)))

    channel = info.get("uploader") or info.get("channel") or ""
    detail = " \u00b7 ".join(part for part in (channel, format_duration(info.get("duration"))) if part)
    return Preview(info.get("title") or url, detail, pick_thumbnail(info))


def _download(url: str, timeout: float = 10.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read(5_000_000)   # thumbnails are small; never read more than 5 MB


def fetch_thumbnail(url: str, size=THUMB_SIZE, download: Callable[[str], bytes] = _download):
    """Download a thumbnail and crop it to a 16:9 picture of `size` (a Pillow image).
    The crop also removes the black bars YouTube puts on some thumbnails."""
    from PIL import Image, ImageOps   # imported here so the app still starts without Pillow
    with Image.open(BytesIO(download(url))) as img:
        return ImageOps.fit(img.convert("RGB"), size, method=Image.LANCZOS)


@dataclass
class PreviewResult:
    key: object                   # whatever the caller uses to find the row again
    preview: Optional[Preview]
    image: object = None          # a Pillow image, or None
    error: str = ""


class PreviewLoader:
    """Looks links up in the background, PREVIEW_WORKERS at a time.
    `deliver` is called from a worker thread with a PreviewResult; the window must hand it
    to the main thread (it does that with its message queue)."""

    def __init__(self, deliver: Callable[[PreviewResult], None], workers: int = PREVIEW_WORKERS,
                 lookup_fn=lookup, fetch_fn=fetch_thumbnail):
        self.deliver = deliver
        self.lookup_fn = lookup_fn
        self.fetch_fn = fetch_fn
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="preview")

    def request(self, key, url: str):
        return self.pool.submit(self._work, key, url)

    def _work(self, key, url: str) -> None:
        try:
            preview = self.lookup_fn(url)
        except Exception:
            self.deliver(PreviewResult(key, None, None, UNAVAILABLE))
            return
        image = None
        if preview.thumbnail_url:
            try:
                image = self.fetch_fn(preview.thumbnail_url)
            except Exception:
                image = None   # title without a picture is still useful
        self.deliver(PreviewResult(key, preview, image))

    def shutdown(self):
        self.pool.shutdown(wait=False, cancel_futures=True)