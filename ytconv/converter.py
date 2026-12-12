"""Download a video with yt-dlp and convert it with FFmpeg.

The window (part 1c) calls convert() from a background thread and passes an
on_progress callback to update its progress bar.
"""
import threading
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable, List, Optional, Set, Tuple, Union

from .config import load_config
from .ffmpeg_locator import FFmpegNotFoundError, find_ffmpeg_dir
from .js_runtime import find_deno
from .ytdlp_info import looks_outdated

LOSSLESS = "lossless"
BEST = "best"
AUTO = "auto"  # deno_path default: look for Deno automatically


class ConversionError(Exception):
    """A problem the user should see as a plain message (bad link, private video...).

    `outdated` is True when the error looks like yt-dlp needs updating."""

    def __init__(self, message: str = "", outdated: bool = False):
        super().__init__(message)
        self.outdated = outdated


class ConversionCancelled(Exception):
    """The user pressed Cancel. Partial files have already been deleted."""


@dataclass
class Progress:
    stage: str               # "downloading", "converting" or "done"
    percent: Optional[float]  # 0-100 while downloading, else None
    message: str
    index: Optional[int] = None   # playlists only: which video (1-based)...
    total: Optional[int] = None   # ...out of how many


ProgressCallback = Callable[[Progress], None]


# ---------- yt-dlp options ----------

COVER_ART_FORMATS = {"mp3", "m4a", "opus", "flac"}   # what yt-dlp can embed a picture into (not wav)


def _audio_options(fmt_id: str, quality: str, cover_art: bool = True, tags: bool = True) -> dict:
    extract = {"key": "FFmpegExtractAudio", "preferredcodec": fmt_id}
    if quality != LOSSLESS:
        # yt-dlp wants a plain number in kbps: "192k" -> "192"
        extract["preferredquality"] = quality.lower().rstrip("k")
    opts = {"format": "bestaudio/best", "postprocessors": [extract]}
    # Same order yt-dlp itself uses for --embed-metadata --embed-thumbnail.
    if tags:
        opts["postprocessors"].append({"key": "FFmpegMetadata", "add_metadata": True, "add_chapters": True})
    if cover_art and fmt_id in COVER_ART_FORMATS:
        opts["writethumbnail"] = True   # full 16:9 thumbnail; deleted again once it's embedded
        opts["postprocessors"].append({"key": "EmbedThumbnail", "already_have_thumbnail": False})
    return opts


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
                      deno_path: Optional[Path] = None, name_suffix: str = "") -> dict:
    """`name_suffix` goes after the title, e.g. " (2)" for a second song with the same name."""
    fmt = cfg["formats"][fmt_id]
    suffix = name_suffix.replace("%", "%%")   # a literal % must be doubled in yt-dlp templates
    opts = {
        "outtmpl": str(Path(output_dir) / f"%(title)s{suffix}.%(ext)s"),
        "noplaylist": True,          # watch?v=X&list=Y: just that video (playlists go one by one)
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
        opts.update(_audio_options(fmt_id, quality, cover_art=cfg.get("audio_cover_art", True),
                                   tags=cfg.get("audio_tags", True)))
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
    ("http error 404", "That video wasn't found (it may have been removed)."),
    ("http error 403", "The site refused the download (HTTP 403)."),
    ("not a bot", "YouTube blocked the download (\"confirm you're not a bot\")."),
    ("unable to download webpage", "Couldn't reach the site. Check your internet connection."),
    ("getaddrinfo failed", "Couldn't reach the site. Check your internet connection."),
    ("requested format is not available", "That quality isn't available for this video. Try a lower one or 'best'."),
    ("does not exist", "That playlist doesn't exist, or it isn't public."),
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
        p.with_suffix(".webp"),                # thumbnail for the cover art
        p.with_suffix(".jpg"),
        p.with_suffix(".png"),
    }


def cleanup_partial_files(downloaded: Set[str], produced: Set[str], fmt_id: str,
                          keep: Optional[Set[Path]] = None) -> None:
    """Delete what this run wrote. Files in `keep` (what was in the folder before the run
    started) are never touched, and nothing is touched if nothing was downloaded."""
    if not downloaded:
        return
    keep = keep or set()
    for path in downloaded | produced:
        for leftover in _leftovers(path, fmt_id):
            if leftover in keep:
                continue  # was there before this run (e.g. an earlier video with the same name)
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


def _check_choice(fmt_id: str, quality: str, cfg: dict) -> None:
    if fmt_id not in cfg["formats"]:
        raise ConversionError(f"Unknown format: {fmt_id}")
    if quality not in cfg["formats"][fmt_id]["qualities"]:
        raise ConversionError(f"Quality '{quality}' isn't available for {fmt_id}.")


def _make_folder(folder: Path) -> None:
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise ConversionError(f"Can't use that output folder: {e}")


def _resolve_ffmpeg(ffmpeg_dir: Optional[Path]) -> Path:
    if ffmpeg_dir is not None:
        return ffmpeg_dir
    try:
        return find_ffmpeg_dir()
    except FFmpegNotFoundError as e:
        raise ConversionError(str(e))


def _files_in(folder: Path) -> Set[Path]:
    try:
        return {p for p in folder.iterdir() if p.is_file()}
    except OSError:
        return set()


def _resolve_deno(deno_path):
    return find_deno() if deno_path == AUTO else deno_path  # None is fine: yt-dlp's default


def convert(url: str, fmt_id: str, quality: str, output_dir,
            on_progress: Optional[ProgressCallback] = None,
            cfg: Optional[dict] = None, ffmpeg_dir: Optional[Path] = None,
            ydl_class=None, deno_path=AUTO,
            cancel_event: Optional[threading.Event] = None,
            album: Optional[str] = None, name_suffix: str = "") -> Path:
    """Download `url` and convert it to `fmt_id` at `quality`. Returns the finished file's path.

    `album`: used as the album tag when the video doesn't have one of its own (playlists).
    `name_suffix`: added after the title in the file name, e.g. " (2)".

    Raises ConversionError with a user-friendly message on any expected failure,
    or ConversionCancelled if `cancel_event` is set while it works.
    """
    return _convert(url, fmt_id, quality, output_dir, on_progress, cfg, ffmpeg_dir, ydl_class,
                    deno_path, cancel_event, album=album, name_suffix=name_suffix)


def convert_link(url: str, fmt_id: str, quality: str, output_dir,
                 on_progress: Optional[ProgressCallback] = None,
                 cfg: Optional[dict] = None, ffmpeg_dir: Optional[Path] = None,
                 ydl_class=None, deno_path=AUTO,
                 cancel_event: Optional[threading.Event] = None,
                 whole_playlist: bool = False) -> Union[Path, "PlaylistInfo"]:
    """What the window calls for a pasted link. yt-dlp looks at the link once:
    a single video is downloaded straight from that look (no second lookup) and its
    file path is returned; a playlist comes back as PlaylistInfo for convert_playlist()."""
    return _convert(url, fmt_id, quality, output_dir, on_progress, cfg, ffmpeg_dir, ydl_class,
                    deno_path, cancel_event, look_first=True, whole_playlist=whole_playlist)


def _download_found(ydl, url: str, found: dict, extra: dict) -> dict:
    """Download a video from the info yt-dlp already looked up. If that info can't be
    reused for some unexpected reason, fall back to the normal way (look up again)."""
    from yt_dlp.utils import DownloadError
    try:
        return ydl.process_ie_result(found, download=True, **extra)
    except (ConversionCancelled, DownloadError):
        raise   # a real Cancel or a real error (private video...): no point trying again
    except Exception:
        return ydl.extract_info(url, download=True, **extra)


def _convert(url, fmt_id, quality, output_dir, on_progress, cfg, ffmpeg_dir, ydl_class, deno_path,
             cancel_event, album=None, name_suffix="", look_first=False, whole_playlist=False):
    url = (url or "").strip()
    if not url:
        raise ConversionError("Paste a video link first.")

    cfg = cfg or load_config()
    _check_choice(fmt_id, quality, cfg)
    output_dir = Path(output_dir)
    _make_folder(output_dir)
    ffmpeg_dir = _resolve_ffmpeg(ffmpeg_dir)
    deno_path = _resolve_deno(deno_path)

    if ydl_class is None:
        from yt_dlp import YoutubeDL as ydl_class
    from yt_dlp.utils import DownloadError

    already_there = _files_in(output_dir)   # cleanup after Cancel must never delete these
    downloaded: Set[str] = set()
    produced: Set[str] = set()
    emit, progress_hook, pp_hook = _make_hooks(on_progress, cancel_event, downloaded, produced)
    opts = build_ydl_options(fmt_id, quality, cfg, output_dir, ffmpeg_dir, progress_hook, pp_hook,
                             deno_path=deno_path, name_suffix=name_suffix)
    if look_first:
        opts["noplaylist"] = not whole_playlist   # watch?v=X&list=Y: one video unless asked for all
    # extra_info only fills in what's missing, so a real album from YouTube Music wins
    extra = {"extra_info": {"album": album}} if album else {}

    try:
        with ydl_class(opts) as ydl:
            if look_first:
                found = _follow_redirects(ydl, url, ydl.extract_info(url, download=False, process=False))
                if (found or {}).get("_type") in ("playlist", "multi_video"):
                    return _playlist_from(found)
                if cancel_event is not None and cancel_event.is_set():
                    raise ConversionCancelled()
                emit(Progress("downloading", 0.0, "Starting..."))
                info = _download_found(ydl, url, found, extra)
            else:
                emit(Progress("downloading", 0.0, "Starting..."))
                info = ydl.extract_info(url, download=True, **extra)
            final = _final_path(info, ydl, fmt_id)
    except ConversionCancelled:
        cleanup_partial_files(downloaded, produced, fmt_id, keep=already_there)
        raise
    except DownloadError as e:
        raise ConversionError(friendly_error(str(e)), outdated=looks_outdated(str(e)))

    emit(Progress("done", 100.0, f"Saved: {final.name}"))
    return final


# ---------- playlists ----------

@dataclass
class PlaylistItem:
    url: str
    title: str


@dataclass
class PlaylistInfo:
    title: str
    items: List[PlaylistItem]
    is_playlist: bool


@dataclass
class PlaylistResult:
    folder: Path
    total: int
    saved: List[Path] = field(default_factory=list)
    failed: List[Tuple[str, str]] = field(default_factory=list)   # (video title, reason)
    cancelled: bool = False
    maybe_outdated: bool = False   # a failure looked like yt-dlp needs updating


MAX_REDIRECTS = 3


def list_playlist(url: str, ydl_class=None, deno_path=AUTO, whole_playlist: bool = False) -> PlaylistInfo:
    """Find out whether `url` is a playlist and, if so, which videos it has.
    Nothing is downloaded. A single-video link gives is_playlist=False.

    whole_playlist=True: for a video inside a playlist (watch?v=X&list=Y), take the playlist."""
    url = (url or "").strip()
    if not url:
        raise ConversionError("Paste a video link first.")
    deno_path = _resolve_deno(deno_path)
    if ydl_class is None:
        from yt_dlp import YoutubeDL as ydl_class
    from yt_dlp.utils import DownloadError

    opts = {
        "noplaylist": not whole_playlist,   # watch?v=X&list=Y: one video unless asked for all
        "quiet": True,
        "no_warnings": True,
    }
    if deno_path:
        opts["js_runtimes"] = {"deno": {"path": str(deno_path)}}
    try:
        with ydl_class(opts) as ydl:
            # process=False: just read the list, don't look up every video in it
            info = _follow_redirects(ydl, url, ydl.extract_info(url, download=False, process=False))
    except DownloadError as e:
        raise ConversionError(friendly_error(str(e)), outdated=looks_outdated(str(e)))

    info = info or {}
    if info.get("_type") not in ("playlist", "multi_video"):
        return PlaylistInfo(info.get("title") or "", [PlaylistItem(url, info.get("title") or url)], False)
    return _playlist_from(info)


def _follow_redirects(ydl, url: str, info: Optional[dict]) -> Optional[dict]:
    """yt-dlp often answers "look at this other link instead" (e.g. watch?v=X&list=Y
    -> playlist?list=Y). Follow that, or a playlist would look like one video."""
    seen = {url}
    for _ in range(MAX_REDIRECTS):
        target = (info or {}).get("url")
        if (info or {}).get("_type") not in ("url", "url_transparent") or not target or target in seen:
            break
        seen.add(target)
        info = ydl.extract_info(target, download=False, process=False)
    return info


def _playlist_from(info: dict) -> PlaylistInfo:
    """The videos of a playlist answer from yt-dlp."""
    items = []
    seen = set()
    for entry in info.get("entries") or []:
        if not entry:
            continue
        link = entry.get("url") or entry.get("webpage_url")
        key = entry.get("id") or link
        if link and key not in seen:      # the same video twice in a playlist: convert it once
            seen.add(key)
            items.append(PlaylistItem(link, entry.get("title") or link))
    if not items:
        raise ConversionError("That playlist is empty (or none of its videos can be reached).")
    return PlaylistInfo(info.get("title") or "Playlist", items, True)


def playlist_folder_name(title: str) -> str:
    """A folder name that is safe on Windows."""
    from yt_dlp.utils import sanitize_filename
    name = sanitize_filename(title or "").strip().rstrip(". ")
    return name or "Playlist"


def convert_playlist(playlist: PlaylistInfo, fmt_id: str, quality: str, output_dir,
                     on_progress: Optional[ProgressCallback] = None,
                     cfg: Optional[dict] = None, ffmpeg_dir: Optional[Path] = None,
                     ydl_class=None, deno_path=AUTO,
                     cancel_event: Optional[threading.Event] = None) -> PlaylistResult:
    """Convert every video of `playlist` into a subfolder named after it.

    A video that fails is skipped and listed in result.failed. Cancel stops the batch:
    the video in progress is cleaned up, finished ones are kept (result.cancelled=True).
    """
    cfg = cfg or load_config()
    _check_choice(fmt_id, quality, cfg)
    ffmpeg_dir = _resolve_ffmpeg(ffmpeg_dir)
    deno_path = _resolve_deno(deno_path)

    folder = Path(output_dir) / playlist_folder_name(playlist.title)
    existed = folder.exists()
    _make_folder(folder)

    total = len(playlist.items)
    result = PlaylistResult(folder=folder, total=total)
    names_used = {}   # file name (as Windows compares it) -> how many times used in this playlist
    for index, item in enumerate(playlist.items, start=1):
        if cancel_event is not None and cancel_event.is_set():
            result.cancelled = True
            break

        def tagged(p: Progress, index=index):
            if on_progress:
                on_progress(replace(p, index=index, total=total))

        # Different videos with the same title: "Song", "Song (2)", "Song (3)"...
        name = playlist_folder_name(item.title).casefold()   # Windows ignores upper/lower case
        names_used[name] = names_used.get(name, 0) + 1
        suffix = f" ({names_used[name]})" if names_used[name] > 1 else ""

        try:
            path = convert(item.url, fmt_id, quality, folder, on_progress=tagged, cfg=cfg,
                           ffmpeg_dir=ffmpeg_dir, ydl_class=ydl_class, deno_path=deno_path,
                           cancel_event=cancel_event, album=playlist.title, name_suffix=suffix)
            result.saved.append(path)
        except ConversionCancelled:
            result.cancelled = True
            break
        except ConversionError as e:
            result.failed.append((item.title, str(e)))
            result.maybe_outdated = result.maybe_outdated or e.outdated
        except Exception as e:  # one broken video must not stop the rest
            result.failed.append((item.title, f"Something went wrong: {e}"))

    if not existed and not result.saved:
        try:
            folder.rmdir()   # don't leave an empty folder we made ourselves
        except OSError:
            pass
    return result