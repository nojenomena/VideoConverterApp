from ytconv.ffmpeg_locator import exe_name
from ytconv.js_runtime import find_deno


def make_deno(folder):
    folder.mkdir(parents=True, exist_ok=True)
    deno = folder / exe_name("deno")
    deno.write_text("fake")
    return deno


def test_prefers_bundled_copy(tmp_path):
    bundled = make_deno(tmp_path / "app" / "deno")
    system = make_deno(tmp_path / "system")
    assert find_deno(base_dir=tmp_path / "app", which=lambda _n: str(system)) == bundled


def test_falls_back_to_path(tmp_path):
    system = make_deno(tmp_path / "system")
    assert find_deno(base_dir=tmp_path / "app", which=lambda _n: str(system)) == system


def test_missing_is_none_not_an_error(tmp_path):
    assert find_deno(base_dir=tmp_path, which=lambda _n: None) is None