import io

import pytest
from PIL import Image

from fotowand.config import ConfigError, load_config
from fotowand.server.display_settings import FILE, DisplaySettings


@pytest.fixture
def env(tmp_path):
    (tmp_path / "config.toml").write_text(
        '[anzeige]\ntitel = "Aus Datei"\nlogo = "haus.png"\n[orte.foyer]\nlayout = "einzel"\n', encoding="utf-8"
    )
    (tmp_path / "haus.png").write_bytes(b"x")
    data = tmp_path / "data"
    return DisplaySettings(data), load_config(tmp_path / "config.toml"), tmp_path, data


def image(fmt="PNG", size=(3000, 600), mode="RGBA"):
    buffer = io.BytesIO()
    picture = Image.new(mode, size, "red")
    exif = Image.Exif()
    exif[271] = "Kamera"
    picture.save(buffer, fmt, exif=exif.tobytes())
    return buffer.getvalue()


def test_overlay_per_place_and_reset(env):
    settings, config, _, data = env
    settings.set_place("haupt", {"titel": "Aus Regie", "layout": "polaroid", "standzeit": 9})
    assert settings.effective(config, "haupt").titel == "Aus Regie"
    assert settings.effective(config, "haupt").standzeit == 9.0
    assert settings.effective(config, "foyer").titel == "Aus Datei"
    assert settings.active_places() == ["haupt"]
    assert DisplaySettings(data).effective(config, "haupt").layout == "polaroid"
    settings.reset_place("haupt")
    assert settings.effective(config, "haupt") == config.ort("haupt") and settings.active_places() == []


@pytest.mark.parametrize("place,values", [
    ("haupt", {"layout": "quatsch"}), ("haupt", {"akzent": "rot"}), ("haupt", {"logo": "../config.toml"}),
    ("haupt", {"quatsch": 1}), ("haupt", {"standzeit": 1}), ("haupt", [1]), ("haupt", {"titel": "x" * 500}),
    ("../x", {"titel": "a"}), ("", {"titel": "a"}), ("x" * 80, {"titel": "a"}),
])
def test_invalid_input_changes_nothing(env, place, values):
    settings, _, _, data = env
    with pytest.raises(ConfigError):
        settings.set_place(place, values)
    assert not (data / FILE).exists()


@pytest.mark.parametrize("content", [
    "Müll", "[1]", '{"orte": 3}', '{"orte": {"haupt": {"layout": "x"}}}', '{"orte": {"haupt": {"logo": "../config.toml"}}}',
])
def test_broken_file_falls_back_to_config(env, content):
    settings, config, root, data = env
    data.mkdir()
    (data / FILE).write_text(content, encoding="utf-8")
    assert settings.effective(config, "haupt").titel == "Aus Datei"
    assert settings.error
    assert settings.logo(config, root, "haupt") == root / "haus.png"


def test_saving_over_a_broken_file_keeps_a_copy(env):
    settings, config, _, data = env
    data.mkdir()
    (data / FILE).write_text("Müll", encoding="utf-8")
    settings.set_place("haupt", {"titel": "neu"})
    assert settings.effective(config, "haupt").titel == "neu" and settings.error == ""
    assert (data / (FILE + ".defekt")).read_text(encoding="utf-8") == "Müll"


def test_presets_store_one_place_and_load_onto_another(env):
    settings, config, _, _ = env
    settings.set_place("haupt", {"titel": "Party", "layout": "reihen"})
    settings.save_preset("Party", settings.effective(config, "haupt"))
    settings.load_preset("Party", "foyer")
    assert settings.effective(config, "foyer").layout == "reihen"
    assert settings.preset_names() == ["Party"]
    settings.delete_preset("Party")
    assert settings.preset_names() == []
    with pytest.raises(ConfigError):
        settings.load_preset("Party", "foyer")
    for bad in ("", "  ", "a/b", "x" * 41):
        with pytest.raises(ConfigError):
            settings.save_preset(bad, config.anzeige)
    for number in range(20):
        settings.save_preset(f"V {number}", config.anzeige)
    settings.save_preset("V 1", config.anzeige)
    with pytest.raises(ConfigError, match="20"):
        settings.save_preset("eins zu viel", config.anzeige)


@pytest.mark.parametrize("fmt,mode", [("PNG", "RGBA"), ("JPEG", "CMYK"), ("WEBP", "RGB")])
def test_logo_is_stored_small_and_clean(env, fmt, mode):
    settings, config, root, data = env
    settings.set_logo("haupt", image(fmt, mode=mode))
    path = settings.logo(config, root, "haupt")
    assert path.parent == data / "logos"
    with Image.open(path) as stored:
        assert stored.width <= 1400 and stored.height <= 400 and len(stored.getexif()) == 0
    settings.set_place("haupt", {"titel": "bleibt"})
    assert settings.logo(config, root, "haupt") == path
    settings.remove_logo("haupt")
    assert settings.logo(config, root, "haupt") is None
    settings.reset_place("haupt")
    assert settings.logo(config, root, "haupt") == root / "haus.png"


@pytest.mark.parametrize("content", [b"", b"<svg></svg>", b"GIF89a" + bytes(50), bytes(6 * 1024 * 1024)])
def test_unusable_logo_is_refused(env, content):
    settings, config, root, _ = env
    with pytest.raises(ConfigError):
        settings.set_logo("haupt", content)
    assert settings.logo(config, root, "haupt") == root / "haus.png"


def test_logo_with_huge_dimensions_is_refused(env):
    settings = env[0]
    with pytest.raises(ConfigError):
        settings.set_logo("haupt", image(size=(9000, 6000), mode="1"))
