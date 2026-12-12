"""Download a video with yt-dlp and convert it with FFmpeg.

The window (part 1c) calls convert() from a background thread and passes an
on_progress callback to update its progress bar.
"""
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Set

from .config import load_config
from .ffmpeg_locator import FFmpegNotFoundError, find_ffmpeg_dir
from .js_runtime import find_deno

LOSSLESS = "lossless"
BEST = "best"
AUTO = "auto"  # deno_path default: look for Deno automatically


class ConversionError(Exception):
    """A problem the user should see as a plain message (bad link, private video...)."""


class ConversionCancelled(Exception):
    """The user pressed Cancel. Partial files have already been deleted."""


@dataclass
class Progress:
    stage: str               # "downloading", "converting" or "done"
    percent: Optional[float]  # 0-100 while downloading, else None
    message: str


ProgressCallback = Callable[[Progress], None]


# ---------- yt-dlp options ----------

def _audio_options(fmt_id: str, quality: str) -> dict:
    extract = {"key": "FFmpegExtractAudio", "preferredcodec": fmt_id}
    if quality != LOSSLESS:
        # yt-dlp wants a plain number in kbps: "192k" -> "192"
        extract["preferredquality"] = quality.lower().rstrip("k")
    return {"format": "bestaudio/best", "postprocessors": [extract]}


def _video_format_selector(fmt_id: str, quality: str) -> str:
    limit = "" if quality == BEST else f"[height<={int(quality.rstrip('p'))}]"
    # Prefer streams that already match the container, so less re-work is needed.
    if fmt_id == "mp4":
        preferred = f"bestvideo{limit}[ext=mp4]+bestaudio[ext=m4a]"
    elif fmt_id == "webm":
        preferred = f"bestvideo{limit}[ext=webm]+bestaudio[ext=webm]"
    else:
        preferred = None
    fallback = f"bestvideo{limit}+bestaudio/best{limit}"
    if limit:
        # Last resort for sites that don't report video height: take what's there.
        fallback += "/best"
    return f"{preferred}/{fallback}" if preferred else fallback


def _video_options(fmt_id: str, quality: str) -> dict:
    return {
        "format": _video_format_selector(fmt_id, quality),
        "merge_output_format": fmt_id,
        # If a single pre-merged file was picked, still end up in the chosen container.
        "postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": fmt_id}],
    }


def build_ydl_options(fmt_id: str, quality: str, cfg: dict, output_dir: Path,
                      ffmpeg_dir: Path, progress_hook=None, postprocessor_hook=None,
                      deno_path: Optional[Path] = None) -> dict:
    fmt = cfg["formats"][fmt_id]
    opts = {
        "outtmpl": str(Path(output_dir) / "%(title)s.%(ext)s"),
        "noplaylist": True,          # playlist links: just the one video (parked)
        "windowsfilenames": True,    # strip characters Windows doesn't allow
        "ffmpeg_location": str(ffmpeg_dir),
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "progress_hooks": [progress_hook] if progress_hook else [],
        "postprocessor_hooks": [postprocessor_hook] if postprocessor_hook else [],
    }
    if deno_path:
        # Tell yt-dlp exactly which Deno to use (the bundled one inside the .exe).
        opts["js_runtimes"] = {"deno": {"path": str(deno_path)}}
    if fmt["kind"] == "audio":
        opts.update(_audio_options(fmt_id, quality))
    else:
        opts.update(_video_options(fmt_id, quality))
    return opts


# ---------- progress ----------

def _make_hooks(on_progress: Optional[ProgressCallback],
                cancel_event: Optional[threading.Event] = None,
                downloaded: Optional[Set[str]] = None,
                produced: Optional[Set[str]] = None):
    """yt-dlp calls these hooks while it works. They report progress, remember which
    files were written (for cleanup), and stop the work when Cancel was pressed."""
    downloaded = downloaded if downloaded is not None else set()
    produced = produced if produced is not None else set()

    def emit(p: Progress):
        if on_progress:
            on_progress(p)

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise ConversionCancelled()

    def progress_hook(d: dict):
        status = d.get("status")
        for key in ("filename", "tmpfilename"):
            if status == "downloading" and d.get(key):
                downloaded.add(d[key])
        check_cancel()
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            percent = min(100.0, done * 100.0 / total) if total else None
            emit(Progress("downloading", percent, "Downloading..."))
        elif status == "finished":
            emit(Progress("downloading", 100.0, "Download finished"))

    def postprocessor_hook(d: dict):
        path = (d.get("info_dict") or {}).get("filepath")
        if path:
            produced.add(path)
        check_cancel()  # before FFmpeg starts, or right after it finishes
        if d.get("status") == "started":
            emit(Progress("converting", None, "Converting..."))

    return emit, progress_hook, postprocessor_hook


# ---------- errors ----------

_FRIENDLY = [
    ("unsupported url", "That link isn't supported. Paste a full video link."),
    ("is not a valid url", "That doesn't look like a valid link."),
    ("private video", "That video is private."),
    ("sign in to confirm your age", "That video is age-restricted and can't be downloaded."),
    ("video unavailable", "That video is unavailable (removed or blocked)."),
    ("unable to download webpage", "Couldn't reach the site. Check your internet connection."),
    ("getaddrinfo failed", "Couldn't reach the site. Check your internet connection."),
    ("requested format is not available", "That quality isn't available for this video. Try a lower one or 'best'."),
]


def friendly_error(raw: str) -> str:
    text = str(raw).strip()
    if text.upper().startswith("ERROR:"):
        text = text[6:].strip()
    low = text.lower()
    for needle, nice in _FRIENDLY:
        if needle in low:
            return nice
    return f"Something went wrong: {text}"


# ---------- cleanup after cancel ----------

def _leftovers(path: str, fmt_id: str) -> Set[Path]:
    """Every file a cancelled run may have left for this path."""
    p = Path(path)
    return {
        p,
        p.with_name(p.name + ".part"),        # unfinished download
        p.with_name(p.name + ".ytdl"),        # yt-dlp resume info
        p.with_suffix("." + fmt_id),           # converted / merged output
        p.with_name(p.stem + ".temp" + p.suffix),  # FFmpeg temp file
    }


def cleanup_partial_files(downloaded: Set[str], produced: Set[str], fmt_id: str) -> None:
    """Delete what this run wrote. Does nothing if nothing was downloaded in this run,
    so a file that was already in the folder is never touched."""
    if not downloaded:
        return
    for path in downloaded | produced:
        for leftover in _leftovers(path, fmt_id):
            try:
                if leftover.is_file():
                    leftover.unlink()
            except OSError:
                pass  # in use or already gone: nothing more we can do


# ---------- main entry ----------

def _final_path(info: dict, ydl, fmt_id: str) -> Path:
    downloads = info.get("requested_downloads") or []
    if downloads and downloads[-1].get("filepath"):
        return Path(downloads[-1]["filepath"])
    return Path(ydl.prepare_filename(info)).with_suffix("." + fmt_id)


def convert(url: str, fmt_id: str, quality: str, output_dir,
            on_progress: Optional[ProgressCallback] = None,
            cfg: Optional[dict] = None, ffmpeg_dir: Optional[Path] = None,
            ydl_class=None, deno_path=AUTO,
            cancel_event: Optional[threading.Event] = None) -> Path:
    """Download `url` and convert it to `fmt_id` at `quality`. Returns the finished file's path.

    Raises ConversionError with a user-friendly message on any expected failure,
    or ConversionCancelled if `cancel_event` is set while it works.
    """
    url = (url or "").strip()
    if not url:
        raise ConversionError("Paste a video link first.")

    cfg = cfg or load_config()
    if fmt_id not in cfg["formats"]:
        raise ConversionError(f"Unknown format: {fmt_id}")
    if quality not in cfg["formats"][fmt_id]["qualities"]:
        raise ConversionError(f"Quality '{quality}' isn't available for {fmt_id}.")

    output_dir = Path(output_dir)
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ConversionError(f"Can't use that output folder: {e}")

    if ffmpeg_dir is None:
        try:
            ffmpeg_dir = find_ffmpeg_dir()
        except FFmpegNotFoundError as e:
            raise ConversionError(str(e))

    if deno_path == AUTO:
        deno_path = find_deno()  # None is fine: yt-dlp falls back to its default

    if ydl_class is None:
        from yt_dlp import YoutubeDL as ydl_class
    from yt_dlp.utils import DownloadError

    downloaded: Set[str] = set()
    produced: Set[str] = set()
    emit, progress_hook, pp_hook = _make_hooks(on_progress, cancel_event, downloaded, produced)
    opts = build_ydl_options(fmt_id, quality, cfg, output_dir, ffmpeg_dir, progress_hook, pp_hook,
                             deno_path=deno_path)

    emit(Progress("downloading", 0.0, "Starting..."))
    try:
        with ydl_class(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            final = _final_path(info, ydl, fmt_id)
    except ConversionCancelled:
        cleanup_partial_files(downloaded, produced, fmt_id)
        raise
    except DownloadError as e:
        raise ConversionError(friendly_error(str(e)))

    emit(Progress("done", 100.0, f"Saved: {final.name}"))
    return final