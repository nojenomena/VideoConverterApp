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