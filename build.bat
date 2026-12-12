@echo off
REM Build the Video Converter app into dist\VideoConverter\VideoConverter.exe
REM Run from the project folder: build.bat
REM Every build first updates yt-dlp, so the exe ships with the newest one.
setlocal
cd /d "%~dp0"

if not exist "venv\Scripts\python.exe" (
    echo [!] venv not found. Create it first: py -m venv venv
    exit /b 1
)
set PY=venv\Scripts\python.exe

if not exist "ffmpeg\ffmpeg.exe" (
    echo [!] ffmpeg\ffmpeg.exe is missing. Copy ffmpeg.exe and ffprobe.exe into the ffmpeg folder.
    exit /b 1
)
if not exist "ffmpeg\ffprobe.exe" (
    echo [!] ffmpeg\ffprobe.exe is missing. Copy ffmpeg.exe and ffprobe.exe into the ffmpeg folder.
    exit /b 1
)

set ICON_ARGS=
if exist "assets\app.ico" (
    set ICON_ARGS=--icon "assets\app.ico" --add-data "assets\app.ico;assets"
) else (
    echo [i] assets\app.ico not found - building with the default icon.
)

set DENO_ARGS=
if exist "deno\deno.exe" (
    set DENO_ARGS=--add-binary "deno\deno.exe;deno"
) else (
    echo [!] WARNING: deno\deno.exe not found - building without Deno. Some YouTube videos may fail.
)

echo [1/3] Updating yt-dlp...
"%PY%" -m pip install -U -q --disable-pip-version-check "yt-dlp[default]"
if errorlevel 1 (
    echo [!] WARNING: deno\deno.exe not found - building without Deno. Some YouTube videos may fail.
)

set SITE_ICON_ARGS=
if exist "assets\platforms\*.png" (
    set SITE_ICON_ARGS=--add-data "assets\platforms;assets\platforms"
    echo [i] Using your own site icons from assets\platforms
)
set YTDLP_VER=unknown
for /f "delims=" %%v in ('%PY% -c "import yt_dlp; print(yt_dlp.version.__version__)"') do set YTDLP_VER=%%v
echo [i] yt-dlp version going into the exe: %YTDLP_VER%

echo [2/3] Running tests...
"%PY%" -m pytest -q
if errorlevel 1 (
    echo [!] Tests failed - not building.
    exit /b 1
)

echo [3/3] Building...
"%PY%" -m PyInstaller main.py ^
    --name VideoConverter ^
    --onedir --windowed --noconfirm --clean ^
    --add-data "config.json;." ^
    --add-binary "ffmpeg\ffmpeg.exe;ffmpeg" ^
    --add-binary "ffmpeg\ffprobe.exe;ffmpeg" ^
    --collect-data customtkinter ^
    %ICON_ARGS% %DENO_ARGS% %SITE_ICON_ARGS%
if errorlevel 1 (
    echo [!] PyInstaller failed - see the messages above.
    exit /b 1
)

echo.
echo Done: dist\VideoConverter\VideoConverter.exe  (yt-dlp %YTDLP_VER%)
echo To share it, zip the whole dist\VideoConverter folder.
endlocal