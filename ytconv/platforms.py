"""Which site a link is from, and a small round badge picture for it.

Featured sites (with their own badge) come from config.json and are matched by the
link's address, instantly. Any other link is checked against yt-dlp's own list of
supported sites (about 1,700), in one background thread.

A PNG in assets/platforms/ named after a site's id (youtube.png, other.png, ...)
replaces that site's drawn badge.
"""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional, Tuple
from urllib.parse import urlparse

from .paths import resource_dir

ICON_FOLDER = Path("assets") / "platforms"


@dataclass(frozen=True)
class Platform:
    id: str
    name: str
    color: str                  # badge colour, "#rrggbb"
    letter: str = ""            # shown in the badge ("" = draw a globe)
    hosts: Tuple[str, ...] = ()


OTHER = Platform("other", "Other supported site", "#5b6b7a")            # globe badge
UNKNOWN = Platform("unknown", "Unknown site", "#9aa0a6", "?")

DEFAULT_TEXTS = {
    "strip_label": "Works with:",
    "more_text": "and 1,000+ more sites",
    "unsupported_text": "This site may not be supported",
}


def _is_color(value) -> bool:
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        return False
    try:
        int(value[1:], 16)
        return True
    except ValueError:
        return False


def load_platforms(cfg: dict) -> List[Platform]:
    """The featured sites from config.json, in order. A broken entry is skipped, not fatal."""
    section = cfg.get("platforms") or {}
    result = []
    for entry in section.get("featured") or []:
        if not isinstance(entry, dict):
            continue
        hosts = tuple(h.strip().lower() for h in entry.get("hosts") or [] if isinstance(h, str) and h.strip())
        pid, name, color = entry.get("id"), entry.get("name"), entry.get("color")
        if not (isinstance(pid, str) and pid and isinstance(name, str) and name and hosts and _is_color(color)):
            continue
        letter = str(entry.get("letter") or name[0])[:1]
        result.append(Platform(pid, name, color, letter, hosts))
    return result


def platform_texts(cfg: dict) -> dict:
    """Wording for the strip and the "not supported" note (config.json, with defaults)."""
    section = cfg.get("platforms") or {}
    return {key: section.get(key) or default for key, default in DEFAULT_TEXTS.items()}


def normalize(url: str) -> str:
    """'youtu.be/abc' -> 'https://youtu.be/abc' (people often paste without https://)."""
    text = (url or "").strip()
    return text if "://" in text else "https://" + text


def host_of(url: str) -> str:
    """The link's site name in lower case ('' if it doesn't look like a link)."""
    if not (url or "").strip():
        return ""
    try:
        host = (urlparse(normalize(url)).hostname or "").lower()
    except ValueError:
        return ""
    return host if "." in host else ""


def match_featured(url: str, platforms: List[Platform]) -> Optional[Platform]:
    """The featured site whose host is the link's host or a part of it (m.youtube.com -> youtube.com)."""
    host = host_of(url)
    if not host:
        return None
    for p in platforms:
        if any(host == h or host.endswith("." + h) for h in p.hosts):
            return p
    return None


_extractors = None
_extractors_lock = threading.Lock()


def ytdlp_supports(url: str) -> Optional[str]:
    """Name of the yt-dlp extractor that handles this link, or None.
    yt-dlp's catch-all "generic" extractor doesn't count. The first call loads the
    list of sites (a fraction of a second); later calls take a few milliseconds."""
    global _extractors
    with _extractors_lock:
        if _extractors is None:
            from yt_dlp.extractor import gen_extractor_classes
            _extractors = [ie for ie in gen_extractor_classes() if ie.IE_NAME != "generic"]
    text = normalize(url)
    for ie in _extractors:
        try:
            if ie.suitable(text):
                return ie.IE_NAME
        except Exception:
            continue
    return None


def detect(url: str, platforms: List[Platform], supports: Callable[[str], Optional[str]] = ytdlp_supports
           ) -> Optional[Platform]:
    """Featured site, OTHER (yt-dlp knows it), UNKNOWN, or None when it isn't a link at all."""
    if not host_of(url):
        return None
    featured = match_featured(url, platforms)
    if featured is not None:
        return featured
    try:
        return OTHER if supports(url) else UNKNOWN
    except Exception:
        return UNKNOWN


class SiteChecker:
    """Runs detect() for non-featured links in one background thread.
    `deliver(url, platform)` is called from that thread; the window passes it on
    through its message queue."""

    def __init__(self, deliver: Callable[[str, Platform], None], platforms: List[Platform],
                 supports: Callable[[str], Optional[str]] = ytdlp_supports):
        self.deliver = deliver
        self.platforms = platforms
        self.supports = supports
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="sites")

    def warm_up(self):
        """Load yt-dlp's site list now, so the first real check is quick."""
        return self.pool.submit(self._quiet, "https://example.invalid/")

    def _quiet(self, url):
        try:
            self.supports(url)
        except Exception:
            pass

    def request(self, url: str):
        return self.pool.submit(self._work, url)

    def _work(self, url: str) -> None:
        self.deliver(url, detect(url, self.platforms, self.supports) or UNKNOWN)

    def shutdown(self):
        self.pool.shutdown(wait=False, cancel_futures=True)


# ---------- badge pictures ----------

def _font(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "seguisb.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)      # Pillow 10.1+
    except TypeError:
        return ImageFont.load_default()


def _is_dark(color: str) -> bool:
    r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
    return 0.299 * r + 0.587 * g + 0.114 * b < 50


def icon_file(platform_id: str, folder=None) -> Optional[Path]:
    """The user's own picture for this site (assets/platforms/<id>.png), if there is one."""
    folder = Path(folder) if folder is not None else resource_dir() / ICON_FOLDER
    path = folder / f"{platform_id}.png"
    return path if path.is_file() else None


def _picture_from_file(path: Path, size: int):
    """The PNG fitted inside a size x size square (not stretched), centred, see-through around it."""
    from PIL import Image, ImageOps
    with Image.open(path) as img:
        fitted = ImageOps.contain(img.convert("RGBA"), (size, size), method=Image.LANCZOS)
    square = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    square.paste(fitted, ((size - fitted.width) // 2, (size - fitted.height) // 2), fitted)
    return square


def badge_image(platform: Platform, size: int, folder=None):
    """The site's picture as a size x size Pillow image: the user's own PNG if there is one
    (see icon_file), otherwise a round badge in the platform's colour with its letter (or a globe).
    The badge is drawn 4x bigger and scaled down so the edges are smooth."""
    path = icon_file(platform.id, folder)
    if path is not None:
        try:
            return _picture_from_file(path, size)
        except Exception:
            pass                                      # broken file: fall back to the drawn badge
    return _drawn_badge(platform, size)


def _drawn_badge(platform: Platform, size: int):
    from PIL import Image, ImageDraw
    big = size * 4
    img = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((0, 0, big - 1, big - 1), fill=platform.color)
    white = (255, 255, 255, 255)
    if _is_dark(platform.color):          # faint ring so black badges show on a dark window
        draw.ellipse((0, 0, big - 1, big - 1), outline=(160, 160, 160, 255), width=max(2, big // 12))
    if platform.letter:
        font = _font(int(big * 0.62))
        try:
            draw.text((big / 2, big / 2), platform.letter, fill=white, font=font, anchor="mm")
        except ValueError:                            # very old Pillow bitmap font: no anchors
            draw.text((big * 0.35, big * 0.3), platform.letter, fill=white, font=font)
    else:                                             # simple globe: outline, meridian, equator
        line = max(2, big // 14)
        pad = big * 0.2
        draw.ellipse((pad, pad, big - pad, big - pad), outline=white, width=line)
        draw.ellipse((big * 0.38, pad, big * 0.62, big - pad), outline=white, width=line)
        draw.line((pad, big / 2, big - pad, big / 2), fill=white, width=line)
    return img.resize((size, size), Image.LANCZOS)