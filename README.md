# VideoConverterApp
An application that can download a video from the web into your local computer
and convert it to audio (mp3, m4a, opus, wav, flac) or video (mp4, webm, mkv).

## Setup (Windows, PowerShell in VS Code)
```powershell
py -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
winget install Gyan.FFmpeg
```
If `Activate.ps1` is blocked, run once: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.
After installing FFmpeg, close and reopen the VS Code terminal so it picks up the new PATH.

## Run the tests
```powershell
python -m pytest
```

## Formats and quality presets
Edit `config.json`. No code changes needed to add or remove a preset.

## FFmpeg inside the .exe
The app looks for `ffmpeg/ffmpeg.exe` and `ffmpeg/ffprobe.exe` in its own folder first,
then on PATH. The `ffmpeg/` folder is git-ignored; each developer copies their own.

## Build the .exe
One-time setup:
1. Put the app icon at `assets\app.ico`.
2. Copy FFmpeg into the project (the `ffmpeg\` folder is git-ignored):
```powershell
New-Item -ItemType Directory -Force ffmpeg | Out-Null
foreach ($t in "ffmpeg", "ffprobe") {
    $p = (Get-Command $t).Source; $i = Get-Item $p
    if ($i.LinkType) { $p = $i.Target }
    Copy-Item $p ffmpeg\ -Force
}
```
Then build (runs the tests first):
```powershell
.\build.bat
```
Output: `dist\VideoConverter\VideoConverter.exe`. Share it by zipping the whole `dist\VideoConverter` folder.

## Deno inside the .exe
yt-dlp uses Deno (a JavaScript runtime) to unlock YouTube's video streams.
The app looks for `deno/deno.exe` in its own folder first, then on PATH. It's optional:
without it the app still runs, but some YouTube videos or qualities may fail.
One-time setup (Command Prompt, from the project folder):
```bat
winget install DenoLand.Deno
mkdir deno
for /f "delims=" %p in ('where deno') do copy /Y "%p" deno\
```