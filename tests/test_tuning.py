import json

import numpy as np
import pytest
from PIL import Image

from fotowand.config import ConfigError, FilterConfig
from fotowand.filter import tuning
from test_service import NoFaces, Setup

CFG = FilterConfig()


def dim_photo(setup, name, level=24, square=24, taken="2026:05:01 20:00:00"):
    """Scharf, aber dunkel: mittlere Helligkeit etwa `level`."""
    y, x = np.indices((768, 1024))
    gray = (((x // square) + (y // square)) % 2 * (2 * level - 16) + 8).astype(np.uint8)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = taken
    exif[271] = "Kamera"
    path = setup.root / "eingang" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(gray).save(path, "JPEG", exif=exif.tobytes(), quality=95)
    return path


def rejected(tmp_path):
    setup = Setup(tmp_path)
    dim_photo(setup, "dunkel.jpg", level=24, square=8)
    dim_photo(setup, "finster.jpg", level=14, square=12, taken="2026:05:01 21:00:00")
    setup.run()
    assert len(setup.files("aussortiert")) == 2
    return setup


# --- Einstellungsdatei ---

def test_adjustable_values_are_only_those_the_judgement_reads():
    keys = {slider["key"] for slider in tuning.SLIDERS}
    assert keys == {
        "min_helligkeit", "max_anteil_dunkel", "max_anteil_hell", "min_schaerfe_gesicht",
        "min_schaerfe", "max_blinzeln", "max_anteil_augen_zu", "min_punktzahl",
    }
    for preset in tuning.presets(CFG).values():
        assert set(preset) == keys
        tuning.apply_values(CFG, preset)
    assert tuning.presets(CFG)["Tag"] == {key: getattr(CFG, key) for key in keys}


@pytest.mark.parametrize("values", [
    {"min_gesicht": 0.1}, {"quatsch": 1}, {"min_helligkeit": 999}, {"min_helligkeit": "viel"},
    {"min_helligkeit": float("nan")}, [1], None,
])
def test_invalid_values_are_refused_and_not_saved(tmp_path, values):
    with pytest.raises(ConfigError):
        tuning.save_values(tmp_path, values)
    assert not (tmp_path / tuning.FILE).exists()


def test_saved_values_override_config_until_reset(tmp_path):
    tuning.save_values(tmp_path, {"min_helligkeit": 15})
    cfg, active, error = tuning.effective(CFG, tmp_path)
    assert (cfg.min_helligkeit, active, error) == (15.0, True, "")
    assert cfg.min_schaerfe == CFG.min_schaerfe
    tuning.reset_values(tmp_path)
    tuning.reset_values(tmp_path)
    assert tuning.effective(CFG, tmp_path) == (CFG, False, "")


@pytest.mark.parametrize("content", ["Müll", "[1]", '{"min_gesicht": 0.1}', '{"min_helligkeit": 999}'])
def test_broken_file_is_ignored_with_a_message(tmp_path, content):
    (tmp_path / tuning.FILE).write_text(content, encoding="utf-8")
    cfg, active, error = tuning.effective(CFG, tmp_path)
    assert cfg == CFG and not active and tuning.FILE in error


def test_watcher_follows_both_files_and_keeps_config_untouched(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("[filter]\nmin_helligkeit = 30\n", encoding="utf-8")
    watcher = tuning.SettingsWatcher(config, tmp_path)
    cfg, message = watcher.poll()
    assert cfg.min_helligkeit == 30 and message == ""
    assert watcher.poll() == (None, "")
    before = config.read_bytes()
    tuning.save_values(tmp_path, {"min_helligkeit": 12})
    assert watcher.poll()[0].min_helligkeit == 12
    assert config.read_bytes() == before
    config.write_text("[filter]\nquatsch = 1\n", encoding="utf-8")
    cfg, message = watcher.poll()
    assert cfg is None and "quatsch" in message
    config.write_text("[filter]\nmin_helligkeit = 30\n", encoding="utf-8")
    tuning.reset_values(tmp_path)
    assert watcher.poll()[0].min_helligkeit == 30


# --- Aussortierte Fotos ---

def test_preview_counts_what_would_pass_now(tmp_path):
    rejected(tmp_path)
    now = tuning.preview(tmp_path, CFG)
    assert (now["gesamt"], now["kaemen_durch"], now["ohne_messwerte"]) == (2, 0, 0)
    evening = tuning.preview(tmp_path, tuning.apply_values(CFG, {"min_helligkeit": 18, "min_schaerfe": 0}))
    assert (evening["gesamt"], evening["kaemen_durch"]) == (2, 1)
    by_name = {photo["name"]: photo for photo in evening["bilder"]}
    assert by_name["dunkel.jpg"]["jetzt_ok"] is True and by_name["dunkel.jpg"]["gruende"] == []
    assert by_name["finster.jpg"]["gruende"] == ["Unterbelichtet"]


def test_series_losers_and_broken_files_never_flip(tmp_path):
    setup = Setup(tmp_path)
    for number in (0, 1):
        dim_photo(setup, f"{number}.jpg", level=120, square=24, taken=f"2026:05:01 20:00:0{number}")
    (tmp_path / "eingang/kaputt.jpg").write_text("x", encoding="utf-8")
    setup.run(seconds=60)
    lenient = tuning.apply_values(CFG, {"min_helligkeit": 0, "min_schaerfe": 0, "min_punktzahl": 0})
    result = tuning.preview(tmp_path, lenient)
    assert result["kaemen_durch"] == 0 and len(result["bilder"]) == 2
    assert all(photo["jetzt_ok"] is False for photo in result["bilder"])


def test_old_rejects_without_values_are_listed_but_not_counted(tmp_path):
    rejected(tmp_path)
    for record in (tmp_path / "messwerte").glob("*.json"):
        record.unlink()
    result = tuning.preview(tmp_path, CFG)
    assert (result["gesamt"], result["ohne_messwerte"], len(result["bilder"])) == (0, 2, 2)
    assert all(photo["jetzt_ok"] is None for photo in result["bilder"])


def test_damaged_record_and_deleted_photo(tmp_path):
    setup = rejected(tmp_path)
    records = sorted((tmp_path / "messwerte").glob("*.json"))
    records[0].write_text('{"datei": 5}', encoding="utf-8")
    assert tuning.preview(tmp_path, CFG)["gesamt"] == 1
    for path in setup.files("aussortiert"):
        path.unlink()
    assert tuning.preview(tmp_path, CFG)["bilder"] == []


def test_list_is_capped_but_everything_is_counted(tmp_path, monkeypatch):
    rejected(tmp_path)
    monkeypatch.setattr(tuning, "LIST_LIMIT", 1)
    result = tuning.preview(tmp_path, CFG)
    assert result["gesamt"] == 2 and len(result["bilder"]) == 1


@pytest.mark.parametrize("with_values", [True, False])
def test_publish_writes_clean_output_and_moves_the_original(tmp_path, with_values):
    setup = rejected(tmp_path)
    if not with_values:
        for record in (tmp_path / "messwerte").glob("*.json"):
            record.unlink()
    photo = tuning.preview(tmp_path, CFG)["bilder"][0]
    source = tuning.find(tmp_path, photo["id"])
    content = source.path.read_bytes()
    out = tuning.publish(tmp_path, photo["id"], CFG)
    with Image.open(out) as image:
        assert len(image.getexif()) == 0
    assert out.parent.name == "freigegeben"
    assert [p.read_bytes() for p in setup.files("original")] == [content]
    assert len(setup.files("aussortiert")) == 1
    assert tuning.find(tmp_path, photo["id"]) is None and tuning.publish(tmp_path, photo["id"], CFG) is None
    # Erneut kopiert gilt als verarbeitet
    (tmp_path / "eingang/nochmal.jpg").write_bytes(content)
    setup.service = setup.make()
    setup.run()
    assert len(setup.files("doppelt")) == 1


@pytest.mark.parametrize("bad", ["../config", "..%2F..", "", "x" * 200])
def test_unknown_ids_find_nothing(tmp_path, bad):
    rejected(tmp_path)
    assert tuning.find(tmp_path, bad) is None


def test_looking_up_one_photo_does_not_read_every_record(tmp_path, monkeypatch):
    rejected(tmp_path)
    ids = [photo["id"] for photo in tuning.preview(tmp_path, CFG)["bilder"]]
    reads = []
    real = tuning._read_record
    monkeypatch.setattr(tuning, "_read_record", lambda path: reads.append(path) or real(path))
    assert tuning.find(tmp_path, ids[0]).id == ids[0]
    assert len(reads) == 1
    for record in (tmp_path / "messwerte").glob("*.json"):
        record.rename(record.with_suffix(".weg"))
    old = tuning.preview(tmp_path, CFG)["bilder"][0]["id"]
    for record in (tmp_path / "messwerte").glob("*.weg"):
        record.rename(record.with_suffix(".json"))
    reads.clear()
    assert tuning.find(tmp_path, old) is not None
    assert reads == []


def test_photo_moved_into_a_subfolder_is_still_found(tmp_path):
    setup = rejected(tmp_path)
    id = tuning.preview(tmp_path, CFG)["bilder"][0]["id"]
    path = tuning.find(tmp_path, id).path
    (tmp_path / "aussortiert/spaeter").mkdir()
    path.rename(tmp_path / "aussortiert/spaeter" / path.name)
    assert tuning.find(tmp_path, id).path.parent.name == "spaeter"


@pytest.mark.parametrize("content", ['{"min_punktzahl": 1' + "0" * 400 + "}", "[" * 100_000])
def test_absurd_file_content_never_raises(tmp_path, content):
    (tmp_path / tuning.FILE).write_text(content, encoding="utf-8")
    cfg, active, error = tuning.effective(CFG, tmp_path)
    assert cfg == CFG and not active and error


def test_watcher_keeps_previous_values_when_the_file_breaks(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text("", encoding="utf-8")
    tuning.save_values(tmp_path, {"min_helligkeit": 15})
    watcher = tuning.SettingsWatcher(config, tmp_path)
    assert watcher.poll()[0].min_helligkeit == 15
    (tmp_path / tuning.FILE).write_text("", encoding="utf-8")
    cfg, message = watcher.poll()
    assert cfg is None and "bisherigen" in message
    fresh = tuning.SettingsWatcher(config, tmp_path).poll()
    assert fresh[0] == CFG and fresh[1]
