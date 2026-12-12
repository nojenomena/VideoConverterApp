"""The app window (CustomTkinter)."""
import os
import queue
import threading
from tkinter import TclError, filedialog, messagebox

import customtkinter as ctk

from .config import ConfigError, load_config
from .converter import Progress
from .paths import icon_path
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
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.title(cfg.get("app_name", "Video Converter By Noje"))
        icon = icon_path()
        if icon:
            # CustomTkinter sets its own icon shortly after start, so set ours just after that.
            self.after(250, lambda: self.iconbitmap(str(icon)))
        self.geometry("620x700")
        self.minsize(540, 680)
        self.grid_columnconfigure(1, weight=1)

        pad = {"padx": 12, "pady": 6}

        # Row 0: link box + Paste / Add (Enter also adds)
        ctk.CTkLabel(self, text="Video link").grid(row=0, column=0, sticky="w", **pad)
        self.url_entry = ctk.CTkEntry(self, placeholder_text="https://www.youtube.com/watch?v=...")
        self.url_entry.grid(row=0, column=1, sticky="ew", **pad)
        self.url_entry.bind("<Return>", lambda _event: self.add_from_entry())
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=0, column=2, padx=(0, 12), pady=6)
        self.paste_btn = ctk.CTkButton(buttons, text="Paste", width=64, command=self.paste_link)
        self.paste_btn.pack(side="left", padx=(0, 6))
        self.add_btn = ctk.CTkButton(buttons, text="Add", width=64, command=self.add_from_entry)
        self.add_btn.pack(side="left")

        # Row 1: the queue (one row per link: mark, thumbnail, title, "whole playlist" when it applies, remove)
        self.queue_frame = ctk.CTkScrollableFrame(self, height=250, label_text="Queue")
        # CustomTkinter quirk: the scrollbar is 200 px tall by default and the box can't be
        # shorter than it, so `height` above would be ignored. Let the scrollbar shrink.
        scrollbar = getattr(self.queue_frame, "_scrollbar", None)
        if scrollbar is not None:
            scrollbar.configure(height=0)
        self.queue_frame.grid(row=1, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 6))
        self.queue_frame.grid_columnconfigure(2, weight=1)

        # Row 2: format
        ctk.CTkLabel(self, text="Format").grid(row=2, column=0, sticky="w", **pad)
        self.format_var = ctk.StringVar(value=label_for(cfg, cfg["default_format"]))
        self.format_menu = ctk.CTkOptionMenu(
            self, values=format_labels(cfg), variable=self.format_var, command=self.on_format_change
        )
        self.format_menu.grid(row=2, column=1, sticky="w", **pad)

        # Row 3: quality (its choices depend on the format)
        ctk.CTkLabel(self, text="Quality").grid(row=3, column=0, sticky="w", **pad)
        self.quality_var = ctk.StringVar()
        self.quality_menu = ctk.CTkOptionMenu(self, values=["-"], variable=self.quality_var)
        self.quality_menu.grid(row=3, column=1, sticky="w", **pad)

        # Row 4: output folder
        ctk.CTkLabel(self, text="Save to").grid(row=4, column=0, sticky="w", **pad)
        self.folder_var = ctk.StringVar(value=cfg["default_output_dir"])
        self.folder_entry = ctk.CTkEntry(self, textvariable=self.folder_var)
        self.folder_entry.grid(row=4, column=1, sticky="ew", **pad)
        self.browse_btn = ctk.CTkButton(self, text="Browse", width=80, command=self.pick_folder)
        self.browse_btn.grid(row=4, column=2, **pad)

        # Row 5: convert
        self.convert_btn = ctk.CTkButton(self, text="Convert", height=36, command=self.on_convert_click)
        self.convert_btn.grid(row=5, column=0, columnspan=3, sticky="ew", padx=12, pady=(12, 6))
        self.convert_colors = (self.convert_btn.cget("fg_color"), self.convert_btn.cget("hover_color"))

        # Row 6-7: progress bar (hidden until the first Convert) and status
        self.bar = ctk.CTkProgressBar(self, mode="determinate")
        self.bar.set(0)
        self.bar.grid(row=6, column=0, columnspan=3, sticky="ew", **pad)
        self.bar.grid_remove()
        self.status = ctk.CTkLabel(self, text="Add links to the queue, pick a format, then press Convert.",
                                   text_color=NORMAL, wraplength=560, justify="left")
        self.status.grid(row=7, column=0, columnspan=3, sticky="w", **pad)

        # Row 8: open folder (only shown after something was saved)
        self.open_btn = ctk.CTkButton(self, text="Open folder", width=120, command=self.open_folder)
        self.open_btn.grid(row=8, column=0, columnspan=3, pady=(0, 12))
        self.open_btn.grid_remove()  # hidden; grid() brings it back in the same spot

        # Row 10: which yt-dlp is inside, and a warning when it's old (checked offline)
        version_text, is_old = version_line(ytdlp_version(), max_age_days(cfg))
        self.version_label = ctk.CTkLabel(self, text=version_text, font=ctk.CTkFont(size=11),
                                          text_color=OLD_COLOR if is_old else VERSION_COLOR,
                                          wraplength=560, justify="left")
        self.version_label.grid(row=10, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 8))
        self.grid_rowconfigure(9, weight=1)   # empty row 9 soaks up extra space, so this stays at the bottom

        self.on_format_change(self.format_var.get())
        self.render_queue()
        self.after(POLL_MS, self.poll_events)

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
        title_label.configure(text=title)
        detail_label.configure(text=detail)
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