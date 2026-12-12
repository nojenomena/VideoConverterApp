# VideoConverterApp
An application that can download a video from the web into your local computer
and convert it to audio (mp3, m4a, opus, wav, flac) or video (mp4, webm, mkv).
Playlist links convert every video into a subfolder named after the playlist.

All commands below are for **Command Prompt (cmd)**, run from the project folder.

## Setup
```bat
py -m venv venv
venv\Scripts\activate
python -m pip install -r requirements.txt
winget install Gyan.FFmpeg
```
After installing FFmpeg, close and reopen the terminal so it picks up the new PATH.
Use `python -m pip` (not plain `pip`) so packages go into the venv.

## Run the app
```bat
venv\Scripts\activate
python main.py
```

## Run the tests
```bat
python -m pytest
```

## Formats and quality presets
Edit `config.json`. No code changes needed to add or remove a preset.

## Site icons
The app shows a small badge for each site listed in `config.json` under `platforms`.
To use your own pictures instead, put PNG files in `assets\platforms\`, named after
the site's `id`: `youtube.png`, `tiktok.png`, `instagram.png`, `facebook.png`, `x.png`,
`vimeo.png`, `soundcloud.png`, `twitch.png`, `reddit.png`, `dailymotion.png`,
`bilibili.png`, `bandcamp.png`, plus `other.png` (any other site yt-dlp supports)
and `unknown.png`.
- Square, transparent background, 64x64 or bigger works best. Other shapes are fitted
  inside the square, not stretched.
- A missing or broken file just falls back to the drawn badge.
- Restart the app to see changes. `build.bat` puts the pictures into the .exe.
- Logos belong to their companies; check each brand's usage rules before you
  publish them (for example in a public repo).

## FFmpeg inside the .exe
The app looks for `ffmpeg\ffmpeg.exe` and `ffmpeg\ffprobe.exe` in its own folder first,
then on PATH. The `ffmpeg\` folder is git-ignored; each developer copies their own.

## Deno inside the .exe
yt-dlp uses Deno (a JavaScript runtime) to unlock YouTube's video streams.
The app looks for `deno\deno.exe` in its own folder first, then on PATH. It's optional:
without it the app still runs, but some YouTube videos or qualities may fail.

## Build the .exe
One-time setup:
1. Put the app icon at `assets\app.ico`.
2. Copy FFmpeg and Deno into the project (both folders are git-ignored):
```bat
winget install DenoLand.Deno
mkdir ffmpeg
mkdir deno
for /f "delims=" %p in ('where ffmpeg') do copy /Y "%p" ffmpeg\
for /f "delims=" %p in ('where ffprobe') do copy /Y "%p" ffmpeg\
for /f "delims=" %p in ('where deno') do copy /Y "%p" deno\
```
(winget installs these as links; `copy` copies the real file behind the link.)

Then build:
```bat
build.bat
```
`build.bat` does three things: updates yt-dlp to the newest version, runs the tests,
then builds. Output: `dist\VideoConverter\VideoConverter.exe`.
Share it by zipping the whole `dist\VideoConverter` folder.

## Keeping yt-dlp up to date
YouTube changes often, and an old yt-dlp is the most common reason downloads
suddenly start failing (for example "Sign in to confirm you're not a bot",
HTTP 403 errors, or qualities that used to work going missing).

The .exe has its own copy of yt-dlp frozen inside it, so it can't update itself.
To fix it:
1. Run `build.bat` (it updates yt-dlp automatically before building).
2. Zip the new `dist\VideoConverter` folder and replace the old copy.

`build.bat` prints which yt-dlp version went into the exe. If it says it couldn't
update (no internet), it builds with the version already installed.

To update yt-dlp for running from source only (`python main.py`):
```bat
venv\Scripts\activate
python -m pip install -U "yt-dlp[default]"
```