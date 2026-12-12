import pytest

from ytconv.ffmpeg_locator import FFmpegNotFoundError, exe_name, find_ffmpeg_dir


def make_tools(folder, tools=("ffmpeg", "ffprobe")):
    folder.mkdir(parents=True, exist_ok=True)
    for tool in tools:
        (folder / exe_name(tool)).write_text("fake")
    return folder


def no_path(_name):
    return None


def test_prefers_bundled_copy(tmp_path):
    bundled = make_tools(tmp_path / "app" / "ffmpeg")
    system = make_tools(tmp_path / "system")
    which = lambda _n: str(system / exe_name("ffmpeg"))
    assert find_ffmpeg_dir(base_dir=tmp_path / "app", which=which) == bundled


def test_falls_back_to_path(tmp_path):
    system = make_tools(tmp_path / "system")
    which = lambda _n: str(system / exe_name("ffmpeg"))
    assert find_ffmpeg_dir(base_dir=tmp_path / "app", which=which) == system


def test_bundled_without_ffprobe_is_skipped(tmp_path):
    make_tools(tmp_path / "app" / "ffmpeg", tools=("ffmpeg",))
    system = make_tools(tmp_path / "system")
    which = lambda _n: str(system / exe_name("ffmpeg"))
    assert find_ffmpeg_dir(base_dir=tmp_path / "app", which=which) == system


def test_path_without_ffprobe_raises(tmp_path):
    system = make_tools(tmp_path / "system", tools=("ffmpeg",))
    which = lambda _n: str(system / exe_name("ffmpeg"))
    with pytest.raises(FFmpegNotFoundError):
        find_ffmpeg_dir(base_dir=tmp_path / "app", which=which)


def test_nothing_found_raises_with_help(tmp_path):
    with pytest.raises(FFmpegNotFoundError, match="winget install Gyan.FFmpeg"):
        find_ffmpeg_dir(base_dir=tmp_path, which=no_path)