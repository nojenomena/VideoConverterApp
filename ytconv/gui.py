"""The app window (CustomTkinter)."""
import os
import queue
import threading
from pathlib import Path
from tkinter import TclError, filedialog, messagebox

import customtkinter as ctk

from .config import ConfigError, load_config
from .converter import (
    ConversionCancelled,
    ConversionError,
    PlaylistInfo,
    Progress,
    convert_link,
    convert_playlist,
)
from .paths import icon_path
from .ytdlp_info import max_age_days, version_line, ytdlp_version
from .gui_logic import (
    BatchTracker,
    ProgressTracker,
    error_message,
    format_id_from_label,
    format_labels,
    is_video_in_playlist,
    label_for,
    playlist_summary,
    quality_choices,
)

POLL_MS = 100                      # how often the window checks for progress messages
NORMAL = ("gray10", "gray90")      # (light mode, dark mode) text colour
ERROR = "#d9534f"
SUCCESS = "#2e9d5b"
CANCEL_COLORS = ("#c0392b", "#962d22")   # Cancel button: normal, hover
VERSION_COLOR = ("gray45", "gray60")     # small yt-dlp line at the bottom
OLD_COLOR = ("#b36b00", "#f0ad4e")       # ...when yt-dlp is getting old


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
        self.checked_link = ""         # the link the playlist checkbox was last set up for

        self.title(cfg.get("app_name", "Video Converter By Noje"))
        icon = icon_path()
        if icon:
            # CustomTkinter sets its own icon shortly after start, so set ours just after that.
            self.after(250, lambda: self.iconbitmap(str(icon)))
        self.geometry("580x430")
        self.minsize(480, 430)
        self.grid_columnconfigure(1, weight=1)

        pad = {"padx": 12, "pady": 6}

        # Row 0: link
        ctk.CTkLabel(self, text="Video link").grid(row=0, column=0, sticky="w", **pad)
        self.url_entry = ctk.CTkEntry(self, placeholder_text="https://www.youtube.com/watch?v=...")
        self.url_entry.grid(row=0, column=1, sticky="ew", **pad)
        self.url_entry.bind("<KeyRelease>", lambda _event: self.on_link_change())
        self.paste_btn = ctk.CTkButton(self, text="Paste", width=80, command=self.paste_link)
        self.paste_btn.grid(row=0, column=2, **pad)

        # Row 1: "Whole playlist" (only shown for a video inside a playlist)
        self.whole_playlist_var = ctk.BooleanVar(value=False)
        self.playlist_check = ctk.CTkCheckBox(self, text="Convert the whole playlist, not just this video",
                                              variable=self.whole_playlist_var)
        self.playlist_check.grid(row=1, column=1, columnspan=2, sticky="w", padx=12, pady=(0, 6))
        self.playlist_check.grid_remove()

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
        self.status = ctk.CTkLabel(self, text="Paste a link, pick a format, then press Convert.",
                                   text_color=NORMAL, wraplength=540, justify="left")
        self.status.grid(row=7, column=0, columnspan=3, sticky="w", **pad)

        # Row 8: open folder (only shown after a successful conversion)
        self.open_btn = ctk.CTkButton(self, text="Open folder", width=120, command=self.open_folder)
        self.open_btn.grid(row=8, column=0, columnspan=3, pady=(0, 12))
        self.open_btn.grid_remove()  # hidden; grid() brings it back in the same spot

        # Row 10: which yt-dlp is inside, and a warning when it's old (checked offline)
        version_text, is_old = version_line(ytdlp_version(), max_age_days(cfg))
        self.version_label = ctk.CTkLabel(self, text=version_text, font=ctk.CTkFont(size=11),
                                          text_color=OLD_COLOR if is_old else VERSION_COLOR,
                                          wraplength=540, justify="left")
        self.version_label.grid(row=10, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 8))
        self.grid_rowconfigure(9, weight=1)   # empty row 9 soaks up extra space, so this stays at the bottom

        self.on_format_change(self.format_var.get())
        self.after(POLL_MS, self.poll_events)

    # ---------- simple actions ----------

    def paste_link(self):
        try:
            text = self.clipboard_get().strip()
        except TclError:
            return  # clipboard empty or not text
        self.url_entry.delete(0, "end")
        self.url_entry.insert(0, text)
        self.on_link_change()

    def on_link_change(self):
        """Show the 'whole playlist' checkbox only for a video inside a playlist.
        A different link always starts unticked, so a big playlist is never grabbed by accident."""
        link = self.url_entry.get().strip()
        if link == self.checked_link:
            return
        self.checked_link = link
        self.whole_playlist_var.set(False)
        if is_video_in_playlist(link):
            self.playlist_check.grid()
        else:
            self.playlist_check.grid_remove()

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

    def set_status(self, text: str, color=NORMAL):
        self.status.configure(text=text, text_color=color)

    def set_busy(self, busy: bool):
        """Lock the inputs while working; the Convert button becomes Cancel."""
        self.running = busy
        state = "disabled" if busy else "normal"
        for widget in (self.url_entry, self.paste_btn, self.playlist_check, self.format_menu,
                       self.quality_menu, self.folder_entry, self.browse_btn):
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
        url = self.url_entry.get().strip()
        if not url:
            self.set_status("Paste a video link first.", ERROR)
            return
        fmt_id = format_id_from_label(self.cfg, self.format_var.get())
        quality = self.quality_var.get()
        folder = self.folder_var.get().strip() or self.cfg["default_output_dir"]
        self.on_link_change()   # in case the link changed without a key press
        whole_playlist = self.whole_playlist_var.get() and is_video_in_playlist(url)

        self.kind = self.cfg["formats"][fmt_id]["kind"]
        self.tracker = ProgressTracker(self.kind)
        self.cancel_event = threading.Event()
        self.converting_now = False
        self.open_btn.grid_remove()
        self.set_busy(True)
        self.bar.grid()                     # first Convert: the bar appears and then stays
        self.show_bar(0, moving=True)       # moving bar while we look at the link
        self.set_status("Checking link...")

        threading.Thread(target=self.worker,
                         args=(url, fmt_id, quality, folder, self.cancel_event, whole_playlist),
                         daemon=True).start()

    def worker(self, url, fmt_id, quality, folder, cancel_event, whole_playlist=False):
        """Background thread: never touch widgets here, only put messages on the queue."""
        try:
            # One look at the link: a single video downloads straight away, a playlist comes back.
            found = convert_link(url, fmt_id, quality, folder, on_progress=self.events.put, cfg=self.cfg,
                                 cancel_event=cancel_event, whole_playlist=whole_playlist)
            if not isinstance(found, PlaylistInfo):
                self.events.put(("ok", found))
            else:
                if cancel_event.is_set():
                    raise ConversionCancelled()
                playlist = found
                self.events.put(("batch_start", len(playlist.items)))
                result = convert_playlist(playlist, fmt_id, quality, folder, on_progress=self.events.put,
                                          cfg=self.cfg, cancel_event=cancel_event)
                self.events.put(("batch_done", result))
        except ConversionCancelled:
            self.events.put(("cancelled", None))
        except ConversionError as e:
            self.events.put(("error", error_message(e)))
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
        if kind == "batch_start":   # a playlist: one bar for all of its videos
            self.tracker = BatchTracker(self.kind, payload)
            if not self.cancel_event.is_set():
                self.set_status(f"Found {payload} videos. Starting...")
            return

        self.set_busy(False)
        if kind == "batch_done":
            text, all_good = playlist_summary(payload)
            nothing_saved = not payload.saved and not payload.cancelled
            self.show_bar(0 if payload.cancelled else 1.0, moving=False)
            self.set_status(text, SUCCESS if all_good else ERROR if nothing_saved else NORMAL)
            if payload.saved:
                self.last_folder = str(payload.folder)
                self.open_btn.grid()
        elif kind == "ok":
            self.show_bar(1.0, moving=False)
            self.last_folder = str(Path(payload).parent)
            self.set_status(f"Done! Saved: {Path(payload).name}", SUCCESS)
            self.open_btn.grid()
        elif kind == "cancelled":
            self.show_bar(0, moving=False)
            self.set_status("Cancelled. Partial files were deleted.")
        else:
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