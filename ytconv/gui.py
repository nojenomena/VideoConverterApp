"""The app window (CustomTkinter)."""
import os
import queue
import threading
from tkinter import TclError, filedialog, messagebox

import customtkinter as ctk

from .config import ConfigError, load_config
from .converter import Progress
from .paths import icon_path
from .platforms import (
    UNKNOWN,
    SiteChecker,
    badge_image,
    host_of,
    load_platforms,
    match_featured,
    platform_texts,
)
from .preview import THUMB_SIZE, PreviewLoader
from .ytdlp_info import max_age_days, version_line, ytdlp_version
from .gui_logic import (
    LinkQueue,
    QueueTracker,
    format_id_from_label,
    format_labels,
    label_for,
    output_folder,
    previews_enabled,
    quality_choices,
    queue_summary,
    row_text,
    run_queue,
)

POLL_MS = 100                      # how often the window checks for progress messages
NORMAL = ("gray10", "gray90")      # (light mode, dark mode) text colour
ERROR = "#d9534f"
SUCCESS = "#2e9d5b"
CANCEL_COLORS = ("#c0392b", "#962d22")   # Cancel button: normal, hover
VERSION_COLOR = ("gray45", "gray60")     # small yt-dlp line at the bottom
OLD_COLOR = ("#b36b00", "#f0ad4e")       # ...when yt-dlp is getting old
HINT_COLOR = ("gray45", "gray60")        # "queue is empty" text
DETAIL_COLOR = ("gray45", "gray60")      # grey line under a queue title
THUMB_PLACEHOLDER = ("gray72", "gray30") # grey box while a thumbnail loads (or has none)
STRIP_COLOR = ("gray35", "gray65")       # "Works with:" line at the top
ENTRY_ICON = 20                          # site badge beside the link box (px)
SMALL_ICON = 14                          # site badges in the top line and the queue rows
SITE_CHECK_MS = 250                      # wait this long after typing stops before checking the site
WINDOW_WIDTH = 620
MARKS = {"done": ("\u2713", SUCCESS), "failed": ("\u2717", ERROR), "": ("", NORMAL)}
STATUS_COLORS = {"success": SUCCESS, "error": ERROR, "normal": NORMAL}


class App(ctk.CTk):
    def __init__(self, cfg: dict):
        super().__init__()
        self.cfg = cfg
        self.events: "queue.Queue" = queue.Queue()   # worker thread -> window
        self.tracker = None
        self.last_folder = None
        self.running = False
        self.cancel_event = None       # set by the Cancel button, checked by the converter
        self.converting_now = False
        self.kind = None               # "audio" or "video" for the current run
        self.queue = LinkQueue()
        self.queue_controls = []       # checkboxes and remove buttons, locked while running
        self.row_widgets = {}          # id(QueueItem) -> (thumbnail label, title label, detail label)
        self.previews = previews_enabled(cfg)
        self.loader = PreviewLoader(lambda result: self.events.put(("preview", result))) \
            if self.previews else None
        self.platforms = load_platforms(cfg)
        self.texts = platform_texts(cfg)
        self.sites = {}                # link -> Platform, for links yt-dlp had to check
        self.sites_pending = set()     # links being checked right now
        self.badges = {}               # (platform id, size) -> CTkImage, made once
        self.entry_check_job = None
        self.site_checker = SiteChecker(lambda url, site: self.events.put(("site", (url, site))),
                                        self.platforms)
        self.site_checker.warm_up()    # load yt-dlp's site list now, not on the first link
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.title(cfg.get("app_name", "Video Converter By Noje"))
        icon = icon_path()
        if icon:
            # CustomTkinter sets its own icon shortly after start, so set ours just after that.
            self.after(250, lambda: self.iconbitmap(str(icon)))
        self.geometry(f"{WINDOW_WIDTH}x700")
        self.minsize(WINDOW_WIDTH, 680)    # the "Works with" line is laid out for this width
        self.grid_columnconfigure(1, weight=1)

        pad = {"padx": 12, "pady": 6}

        # Row 0: the supported sites, small (wraps onto a second line)
        self.build_site_strip()

        # Row 1: [site icon] link box + Paste / Add (Enter also adds)
        ctk.CTkLabel(self, text="Video link").grid(row=1, column=0, sticky="w", **pad)
        link_box = ctk.CTkFrame(self, fg_color="transparent")
        link_box.grid(row=1, column=1, sticky="ew", **pad)
        self.entry_icon = ctk.CTkLabel(link_box, text="", width=ENTRY_ICON, height=ENTRY_ICON,
                                       image=self.blank_icon(ENTRY_ICON))
        self.entry_icon.pack(side="left", padx=(0, 6))
        self.url_entry = ctk.CTkEntry(link_box, placeholder_text="https://www.youtube.com/watch?v=...")
        self.url_entry.pack(side="left", fill="x", expand=True)
        self.url_entry.bind("<Return>", lambda _event: self.add_from_entry())
        self.url_entry.bind("<KeyRelease>", lambda _event: self.schedule_entry_check())
        self.url_entry.bind("<<Paste>>", lambda _event: self.after(10, self.schedule_entry_check))
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=1, column=2, padx=(0, 12), pady=6)
        self.paste_btn = ctk.CTkButton(buttons, text="Paste", width=64, command=self.paste_link)
        self.paste_btn.pack(side="left", padx=(0, 6))
        self.add_btn = ctk.CTkButton(buttons, text="Add", width=64, command=self.add_from_entry)
        self.add_btn.pack(side="left")

        # Row 2: the queue (one row per link: mark, thumbnail, title, "whole playlist" when it applies, remove)
        self.queue_frame = ctk.CTkScrollableFrame(self, height=210, label_text="Queue")
        # CustomTkinter quirk: the scrollbar is 200 px tall by default and the box can't be
        # shorter than it, so `height` above would be ignored. Let the scrollbar shrink.
        scrollbar = getattr(self.queue_frame, "_scrollbar", None)
        if scrollbar is not None:
            scrollbar.configure(height=0)
        self.queue_frame.grid(row=2, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 6))
        self.queue_frame.grid_columnconfigure(2, weight=1)

        # Row 3: format
        ctk.CTkLabel(self, text="Format").grid(row=3, column=0, sticky="w", **pad)
        self.format_var = ctk.StringVar(value=label_for(cfg, cfg["default_format"]))
        self.format_menu = ctk.CTkOptionMenu(
            self, values=format_labels(cfg), variable=self.format_var, command=self.on_format_change
        )
        self.format_menu.grid(row=3, column=1, sticky="w", **pad)

        # Row 4: quality (its choices depend on the format)
        ctk.CTkLabel(self, text="Quality").grid(row=4, column=0, sticky="w", **pad)
        self.quality_var = ctk.StringVar()
        self.quality_menu = ctk.CTkOptionMenu(self, values=["-"], variable=self.quality_var)
        self.quality_menu.grid(row=4, column=1, sticky="w", **pad)

        # Row 5: output folder
        ctk.CTkLabel(self, text="Save to").grid(row=5, column=0, sticky="w", **pad)
        self.folder_var = ctk.StringVar(value=cfg["default_output_dir"])
        self.folder_entry = ctk.CTkEntry(self, textvariable=self.folder_var)
        self.folder_entry.grid(row=5, column=1, sticky="ew", **pad)
        self.browse_btn = ctk.CTkButton(self, text="Browse", width=80, command=self.pick_folder)
        self.browse_btn.grid(row=5, column=2, **pad)

        # Row 6: convert
        self.convert_btn = ctk.CTkButton(self, text="Convert", height=36, command=self.on_convert_click)
        self.convert_btn.grid(row=6, column=0, columnspan=3, sticky="ew", padx=12, pady=(12, 6))
        self.convert_colors = (self.convert_btn.cget("fg_color"), self.convert_btn.cget("hover_color"))

        # Row 7-8: progress bar (hidden until the first Convert) and status
        self.bar = ctk.CTkProgressBar(self, mode="determinate")
        self.bar.set(0)
        self.bar.grid(row=7, column=0, columnspan=3, sticky="ew", **pad)
        self.bar.grid_remove()
        self.status = ctk.CTkLabel(self, text="Add links to the queue, pick a format, then press Convert.",
                                   text_color=NORMAL, wraplength=560, justify="left")
        self.status.grid(row=8, column=0, columnspan=3, sticky="w", **pad)

        # Row 9: open folder (only shown after something was saved)
        self.open_btn = ctk.CTkButton(self, text="Open folder", width=120, command=self.open_folder)
        self.open_btn.grid(row=9, column=0, columnspan=3, pady=(0, 12))
        self.open_btn.grid_remove()  # hidden; grid() brings it back in the same spot

        # Row 11: which yt-dlp is inside, and a warning when it's old (checked offline)
        version_text, is_old = version_line(ytdlp_version(), max_age_days(cfg))
        self.version_label = ctk.CTkLabel(self, text=version_text, font=ctk.CTkFont(size=11),
                                          text_color=OLD_COLOR if is_old else VERSION_COLOR,
                                          wraplength=560, justify="left")
        self.version_label.grid(row=11, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 8))
        self.grid_rowconfigure(10, weight=1)  # empty row 10 soaks up extra space, so this stays at the bottom

        self.on_format_change(self.format_var.get())
        self.render_queue()
        self.after(POLL_MS, self.poll_events)

    # ---------- sites (which platform a link is from) ----------

    def badge(self, site, size: int):
        """The site's badge as a CTkImage (made once, then reused). The picture is made at
        2x so it stays sharp when Windows display scaling is 125% or 150%."""
        key = (site.id, size)
        if key not in self.badges:
            picture = badge_image(site, size * 2)
            self.badges[key] = ctk.CTkImage(light_image=picture, dark_image=picture, size=(size, size))
        return self.badges[key]

    def blank_icon(self, size: int):
        """A see-through picture, so an empty icon spot keeps its size."""
        key = ("", size)
        if key not in self.badges:
            from PIL import Image
            picture = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            self.badges[key] = ctk.CTkImage(light_image=picture, dark_image=picture, size=(size, size))
        return self.badges[key]

    def build_site_strip(self):
        """'Works with: (Y) YouTube (T) TikTok ... and 1,000+ more sites', wrapped to the window width."""
        strip = ctk.CTkFrame(self, fg_color="transparent")
        strip.grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(8, 0))
        font = ctk.CTkFont(size=11)
        ctk.CTkLabel(strip, text=self.texts["strip_label"], font=font, text_color=STRIP_COLOR,
                     height=18).grid(row=0, column=0, sticky="nw", padx=(0, 6))
        lines = ctk.CTkFrame(strip, fg_color="transparent")
        lines.grid(row=0, column=1, sticky="w")
        room = WINDOW_WIDTH - 24 - font.measure(self.texts["strip_label"]) - 16
        cells = [(site, site.name) for site in self.platforms] + [(None, self.texts["more_text"])]
        line, used = None, room + 1
        for site, text in cells:
            width = font.measure(text) + (SMALL_ICON + 4 if site else 0) + 10
            if used + width > room:                       # start a new line
                line = ctk.CTkFrame(lines, fg_color="transparent")
                line.pack(anchor="w")
                used = 0
            label = ctk.CTkLabel(line, text=f" {text}" if site else text, font=font, text_color=STRIP_COLOR,
                                 image=self.badge(site, SMALL_ICON) if site else None, compound="left",
                                 height=18)
            label.pack(side="left", padx=(0, 10))
            used += width

    def site_for(self, url: str):
        """The link's site if it's known now: featured sites instantly, others once yt-dlp
        has checked them (the check is started here and the answer comes back as an event).
        None = not a link, or still checking."""
        if not host_of(url):
            return None
        featured = match_featured(url, self.platforms)
        if featured is not None:
            return featured
        if url in self.sites:
            return self.sites[url]
        if url not in self.sites_pending:
            self.sites_pending.add(url)
            self.site_checker.request(url)
        return None

    def schedule_entry_check(self):
        """Check the link box's site shortly after typing stops (not on every key)."""
        if self.entry_check_job is not None:
            self.after_cancel(self.entry_check_job)
        self.entry_check_job = self.after(SITE_CHECK_MS, self.update_entry_icon)

    def update_entry_icon(self):
        self.entry_check_job = None
        site = self.site_for(self.url_entry.get().strip())
        self.entry_icon.configure(image=self.badge(site, ENTRY_ICON) if site else self.blank_icon(ENTRY_ICON))

    def show_site(self, url: str, site):
        """Main thread: yt-dlp finished checking a link's site."""
        self.sites[url] = site
        self.sites_pending.discard(url)
        if self.url_entry.get().strip() == url:
            self.update_entry_icon()
        for item in self.queue.items:
            if item.url == url:
                self.update_row(item)

    # ---------- the queue ----------

    def paste_link(self):
        """Paste and add in one click. Several links (one per line) are all added."""
        try:
            text = self.clipboard_get()
        except TclError:
            text = ""  # clipboard empty or not text
        added, note = self.queue.add_lines(text)
        self.render_queue()
        self.start_previews()
        if note:
            self.set_status(note, ERROR if added == 0 else NORMAL)
        else:
            self.set_status("Added 1 link to the queue." if added == 1 else f"Added {added} links to the queue.")

    def add_from_entry(self):
        if self.running:
            return
        added, note = self.queue.add(self.url_entry.get())
        if added:
            self.url_entry.delete(0, "end")
            self.update_entry_icon()
            self.render_queue()
            self.start_previews()
            self.set_status("Added to the queue.")
        else:
            self.set_status(note, ERROR)

    def remove_link(self, index: int):
        if not self.running:
            self.queue.remove(index)
            self.render_queue()

    def set_whole_playlist(self, index: int, var):
        self.queue.items[index].whole_playlist = bool(var.get())

    def start_previews(self):
        """Look up every link that hasn't been looked up yet (in the background)."""
        if self.loader is None:
            return
        for item in self.queue.take_new_for_preview():
            self.loader.request(item, item.url)
            self.update_row(item)          # shows "Loading preview..."

    def show_preview(self, result):
        """Main thread: a lookup finished. Update just that row (it may have been removed)."""
        item = self.queue.apply_preview(
            result, make_image=lambda img: ctk.CTkImage(light_image=img, dark_image=img, size=THUMB_SIZE))
        if item is not None:
            self.update_row(item)

    def update_row(self, item):
        widgets = self.row_widgets.get(id(item))
        if widgets is None:
            return
        thumb, title_label, detail_label = widgets
        title, detail = row_text(item)
        site = self.site_for(item.url)
        if site is UNKNOWN and item.preview_state in ("", "failed"):
            detail = self.texts["unsupported_text"]
        elif site is not None and not detail:
            detail = site.name                 # previews off: the grey line names the site
        title_label.configure(text=title)
        if site is not None:
            detail_label.configure(text=f" {detail}", image=self.badge(site, SMALL_ICON), compound="left")
        else:
            detail_label.configure(text=detail, image=self.blank_icon(SMALL_ICON), compound="left")
        if detail:
            detail_label.pack(anchor="w")
        else:
            detail_label.pack_forget()
        if thumb is not None and item.image is not None:
            thumb.configure(image=item.image, fg_color="transparent")

    def render_queue(self):
        """Redraw the queue list from self.queue.
        Each row: mark | thumbnail | title + grey line | Whole playlist | remove."""
        for child in self.queue_frame.winfo_children():
            child.destroy()
        self.queue_controls = []
        self.row_widgets = {}
        if not self.queue.items:
            ctk.CTkLabel(self.queue_frame, text="Empty. Paste a link, or type one and press Add.",
                         text_color=HINT_COLOR).grid(row=0, column=0, columnspan=5, sticky="w", padx=6)
            return
        small = ctk.CTkFont(size=11)
        for i, item in enumerate(self.queue.items):
            symbol, color = MARKS[item.mark]
            ctk.CTkLabel(self.queue_frame, text=symbol, width=16, text_color=color).grid(
                row=i, column=0, padx=(4, 2))
            thumb = None
            if self.previews:
                # grey box of the final size, so rows don't jump when the picture arrives
                thumb = ctk.CTkLabel(self.queue_frame, text="", width=THUMB_SIZE[0], height=THUMB_SIZE[1],
                                     fg_color=THUMB_PLACEHOLDER, corner_radius=0)
                thumb.grid(row=i, column=1, padx=2, pady=3)
            text_box = ctk.CTkFrame(self.queue_frame, fg_color="transparent")
            text_box.grid(row=i, column=2, sticky="ew", padx=(6, 2))
            title_label = ctk.CTkLabel(text_box, text="", anchor="w", justify="left", height=20)
            title_label.pack(anchor="w")
            detail_label = ctk.CTkLabel(text_box, text="", anchor="w", justify="left", height=16,
                                        font=small, text_color=DETAIL_COLOR)
            self.row_widgets[id(item)] = (thumb, title_label, detail_label)
            self.update_row(item)
            if item.can_be_whole:
                var = ctk.BooleanVar(value=item.whole_playlist)
                check = ctk.CTkCheckBox(self.queue_frame, text="Whole playlist", variable=var, width=20,
                                        command=lambda i=i, var=var: self.set_whole_playlist(i, var))
                check.grid(row=i, column=3, padx=4)
                self.queue_controls.append(check)
            remove = ctk.CTkButton(self.queue_frame, text="\u2715", width=28, height=24,
                                   fg_color="transparent", text_color=NORMAL, hover_color=("gray80", "gray30"),
                                   command=lambda i=i: self.remove_link(i))
            remove.grid(row=i, column=4, padx=(2, 4), pady=1)
            self.queue_controls.append(remove)
        if self.running:
            for widget in self.queue_controls:
                widget.configure(state="disabled")

    # ---------- simple actions ----------

    def on_format_change(self, label: str):
        fmt_id = format_id_from_label(self.cfg, label)
        qualities, default = quality_choices(self.cfg, fmt_id)
        self.quality_menu.configure(values=qualities)
        self.quality_var.set(default)

    def pick_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.folder_var.get() or None)
        if chosen:
            self.folder_var.set(chosen)

    def open_folder(self):
        if self.last_folder and hasattr(os, "startfile"):  # os.startfile is Windows-only
            os.startfile(self.last_folder)

    def on_close(self):
        """Stop looking links up (lookups already running just finish in the background)."""
        if self.loader is not None:
            self.loader.shutdown()
        self.site_checker.shutdown()
        self.destroy()

    def set_status(self, text: str, color=NORMAL):
        self.status.configure(text=text, text_color=color)

    def set_busy(self, busy: bool):
        """Lock the inputs and the queue while working; the Convert button becomes Cancel."""
        self.running = busy
        state = "disabled" if busy else "normal"
        for widget in (self.url_entry, self.paste_btn, self.add_btn, self.format_menu,
                       self.quality_menu, self.folder_entry, self.browse_btn, *self.queue_controls):
            widget.configure(state=state)
        if busy:
            self.convert_btn.configure(text="Cancel", state="normal",
                                       fg_color=CANCEL_COLORS[0], hover_color=CANCEL_COLORS[1])
        else:
            self.convert_btn.configure(text="Convert", state="normal",
                                       fg_color=self.convert_colors[0], hover_color=self.convert_colors[1])

    def show_bar(self, value: float, moving: bool):
        if moving:
            if self.bar.cget("mode") != "indeterminate":
                self.bar.configure(mode="indeterminate")
                self.bar.start()
        else:
            if self.bar.cget("mode") != "determinate":
                self.bar.stop()
                self.bar.configure(mode="determinate")
            self.bar.set(value)

    # ---------- conversion (runs on a background thread) ----------

    def on_convert_click(self):
        """One button: Convert when idle, Cancel while working."""
        if self.running:
            self.request_cancel()
        else:
            self.start_convert()

    def request_cancel(self):
        if self.cancel_event is None or self.cancel_event.is_set():
            return
        self.cancel_event.set()
        self.convert_btn.configure(text="Cancelling...", state="disabled")
        # The converter only notices the cancel between steps; FFmpeg can't be interrupted.
        self.set_status("Cancelling after this step..." if self.converting_now else "Cancelling...")

    def start_convert(self):
        if not self.queue.items:
            if self.url_entry.get().strip():
                self.set_status("Add it to the queue first (press Add or Enter).", ERROR)
            else:
                self.set_status("Add a video link to the queue first.", ERROR)
            return
        fmt_id = format_id_from_label(self.cfg, self.format_var.get())
        quality = self.quality_var.get()
        folder = self.folder_var.get().strip() or self.cfg["default_output_dir"]

        for item in self.queue.items:
            item.mark = ""
        self.kind = self.cfg["formats"][fmt_id]["kind"]
        self.tracker = QueueTracker(self.kind, len(self.queue.items))
        self.cancel_event = threading.Event()
        self.converting_now = False
        self.open_btn.grid_remove()
        self.set_busy(True)
        self.render_queue()                 # clears the old marks, keeps rows locked
        self.bar.grid()                     # first Convert: the bar appears and then stays
        self.show_bar(0, moving=True)       # moving bar while we look at the first link
        self.set_status("Checking link...")

        items = list(self.queue.items)      # the queue is locked while running
        threading.Thread(target=self.worker,
                         args=(items, fmt_id, quality, folder, self.cancel_event),
                         daemon=True).start()

    def worker(self, items, fmt_id, quality, folder, cancel_event):
        """Background thread: never touch widgets here, only put messages on the queue."""
        try:
            result = run_queue(items, fmt_id, quality, folder, self.cfg, self.events.put, cancel_event)
            self.events.put(("queue_done", (result, folder)))
        except Exception as e:  # anything unexpected still reaches the user
            self.events.put(("error", f"Unexpected error: {e}"))

    def poll_events(self):
        """Main thread: apply every message the worker has sent, then check again soon."""
        try:
            while True:
                self.handle_event(self.events.get_nowait())
        except queue.Empty:
            pass
        self.after(POLL_MS, self.poll_events)

    def handle_event(self, event):
        if isinstance(event, Progress):
            value, text, moving = self.tracker.update(event)
            self.converting_now = moving
            self.show_bar(value, moving)
            if not self.cancel_event.is_set():  # keep "Cancelling..." on screen once pressed
                self.set_status(text)
            return

        kind, payload = event
        if kind == "preview":                # not part of a run: never touches the bar or status
            self.show_preview(payload)
            return
        if kind == "site":
            self.show_site(*payload)
            return
        if kind == "link_start":
            self.tracker.start_link(payload)
            self.show_bar(self.tracker.value, moving=True)   # moving while we look at this link
            if not self.cancel_event.is_set():
                self.set_status(self.tracker.prefix() + "Checking link...")
            return
        if kind == "playlist_start":
            self.tracker.start_playlist(payload)
            if not self.cancel_event.is_set():
                self.set_status(self.tracker.prefix() + f"Found {payload} videos. Starting...")
            return

        self.set_busy(False)
        if kind == "queue_done":
            result, folder = payload
            for item, outcome in zip(self.queue.items, result.outcomes):
                item.mark = outcome.mark
            self.render_queue()
            text, how = queue_summary(result)
            self.show_bar(0 if result.cancelled else 1.0, moving=False)
            self.set_status(text, STATUS_COLORS[how])
            self.last_folder = output_folder(result, folder)
            if self.last_folder:
                self.open_btn.grid()
        else:
            self.render_queue()
            self.show_bar(0, moving=False)
            self.set_status(payload, ERROR)


def run():
    ctk.set_appearance_mode("system")      # follow Windows light/dark setting
    ctk.set_default_color_theme("blue")
    try:
        cfg = load_config()
    except ConfigError as e:
        messagebox.showerror("Video Converter", str(e))
        return
    App(cfg).mainloop()