import io
import os
import shutil

import numpy as np
import pytest
from PIL import Image

from fotowand.server.library import Library
from test_photo import noisy_jpeg


def jpeg_bytes(seed=0, size=(2400, 1600)):
    noise = np.random.default_rng(seed).integers(0, 255, (size[1] // 20, size[0] // 20, 3), np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(noise).resize(size).save(buffer, "JPEG")
    return buffer.getvalue()


def put(data, name, seed=0, **kwargs):
    path = data / "freigegeben" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg_bytes(seed, **kwargs))
    return path


def make(data, mode="automatisch"):
    return Library(data, mode)


def scan_twice(library):
    library.scan()
    return library.scan()


def test_file_is_taken_only_after_it_stopped_changing(tmp_path):
    library = make(tmp_path)
    path = put(tmp_path, "a.jpg")
    assert library.scan() is False and library.entries("frei") == []
    with path.open("ab") as handle:
        handle.write(b"x")
    assert library.scan() is False
    assert library.scan() is True
    assert [e.name for e in library.entries("frei")] == ["a.jpg"]
    assert library.scan() is False


def test_half_copied_file_appears_only_when_complete(tmp_path):
    library = make(tmp_path)
    data = jpeg_bytes()
    path = tmp_path / "freigegeben/a.jpg"
    path.write_bytes(data[: len(data) // 2])
    scan_twice(library)
    library.scan()
    assert library.entries("frei") == []
    path.write_bytes(data)
    scan_twice(library)
    assert len(library.entries("frei")) == 1


def test_derivatives_have_the_right_sizes_and_source_is_untouched(tmp_path):
    library = make(tmp_path)
    path = put(tmp_path, "DCIM/a.jpg", size=(4000, 3000))
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    scan_twice(library)
    [entry] = library.entries("frei")
    assert (entry.w, entry.h) == (1440, 1080)
    sizes = {kind: Image.open(library.file(entry.id, kind)).size for kind in ("gross", "klein", "grund")}
    assert sizes == {"gross": (1440, 1080), "klein": (640, 480), "grund": (480, 270)}
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


def test_semi_automatic_waits_for_release(tmp_path):
    library = make(tmp_path, "halbautomatisch")
    for number in range(3):
        put(tmp_path, f"{number}.jpg", seed=number)
    scan_twice(library)
    assert len(library.entries("wartet")) == 3 and library.entries("frei") == []
    first = library.entries("wartet")[0]
    assert library.release(first.id) is True
    assert library.release(first.id) is False
    library.set_mode("automatisch")
    assert len(library.entries("wartet")) == 2
    assert library.release_all() == 2
    assert len(library.entries("frei")) == 3


def test_removed_photo_never_returns(tmp_path):
    library = make(tmp_path)
    path = put(tmp_path, "a.jpg")
    scan_twice(library)
    [entry] = library.entries("frei")
    assert library.remove(entry.id) is True
    assert library.release(entry.id) is False
    shutil.copy(path, tmp_path / "freigegeben/kopie.jpg")
    restarted = make(tmp_path)
    scan_twice(restarted)
    scan_twice(restarted)
    assert restarted.entries("frei") == [] and restarted.entries("wartet") == []
    assert restarted.get(entry.id).status == "entfernt"


def test_controls_survive_restart(tmp_path):
    library = make(tmp_path)
    library.set_mode("halbautomatisch")
    library.set_paused(True)
    library.set_logo_only(True)
    restarted = make(tmp_path)
    assert (restarted.mode, restarted.paused, restarted.logo_only) == ("halbautomatisch", True, True)
    with pytest.raises(ValueError):
        restarted.set_mode("quatsch")


def removed_library(tmp_path):
    library = make(tmp_path)
    put(tmp_path, "a.jpg")
    scan_twice(library)
    library.remove(library.entries("frei")[0].id)
    return tmp_path / "state.json", tmp_path / "state.json.bak"


def test_broken_state_uses_backup_with_the_latest_removal(tmp_path):
    state, _ = removed_library(tmp_path)
    state.write_text("Müll", encoding="utf-8")
    library = make(tmp_path)
    scan_twice(library)
    assert library.entries("frei") == [] and library.warning == ""


@pytest.mark.parametrize("backup", ["Müll", '{"fotos": 3}', None])
def test_unreadable_state_releases_nothing_by_itself(tmp_path, backup):
    state, bak = removed_library(tmp_path)
    state.write_text("Müll", encoding="utf-8")
    if backup is None:
        bak.unlink()
    else:
        bak.write_text(backup, encoding="utf-8")
    library = make(tmp_path)
    scan_twice(library)
    assert library.mode == "halbautomatisch" and library.warning
    assert library.entries("frei") == [] and library.entries("wartet") == []
    assert list(tmp_path.glob("*.defekt"))
    again = make(tmp_path)
    assert again.mode == "halbautomatisch"


def test_missing_derivative_is_rebuilt(tmp_path):
    library = make(tmp_path)
    put(tmp_path, "a.jpg")
    scan_twice(library)
    [entry] = library.entries("frei")
    library.file(entry.id, "klein").unlink()
    library.recheck_s = 0  # sonst erst nach einer Minute
    library.scan()
    assert library.file(entry.id, "klein").exists()
    assert len(library.entries("frei")) == 1


def test_many_photos_arrive_in_portions_oldest_first(tmp_path):
    library = make(tmp_path)
    for number in range(20):
        put(tmp_path, f"{number:02}.jpg", seed=number, size=(200, 100))
    library.scan()
    assert library.scan() is True
    assert 0 < len(library.entries("frei")) < 20
    assert library.entries("frei")[0].name == "00.jpg"
    for _ in range(5):
        library.scan()
    assert len(library.entries("frei")) == 20


def test_files_that_keep_failing_do_not_block_the_others(tmp_path, monkeypatch):
    library = make(tmp_path)
    for number in range(10):
        put(tmp_path, f"{number:02}.jpg", seed=number, size=(200, 100))
    original = library._derive
    calls = []

    def fails_for_the_first_nine(id, image):
        calls.append(id)
        if len(calls) <= 9:
            raise OSError("gesperrt")
        return original(id, image)

    monkeypatch.setattr(library, "_derive", fails_for_the_first_nine)
    scan_twice(library)
    assert len(library.entries("frei")) == 1 and "gesperrt" in library.warning


def test_preallocated_hand_copy_appears_only_when_complete(tmp_path):
    library = make(tmp_path)
    data = noisy_jpeg()
    path = tmp_path / "freigegeben/a.jpg"
    path.write_bytes(data[: len(data) // 2] + bytes(len(data) - len(data) // 2))
    scan_twice(library)
    library.scan()
    assert library.entries("frei") == []
    path.write_bytes(data)
    scan_twice(library)
    assert len(library.entries("frei")) == 1


def removed_one_of_two(tmp_path):
    library = make(tmp_path)
    put(tmp_path, "weg.jpg", seed=1)
    put(tmp_path, "bleibt.jpg", seed=2)
    scan_twice(library)
    library.remove(next(e.id for e in library.entries("frei") if e.name == "weg.jpg"))


@pytest.mark.parametrize("damage", ["fehlt", "defekt"])
def test_removed_photo_stays_removed_without_state_files(tmp_path, damage):
    removed_one_of_two(tmp_path)
    for name in ("state.json", "state.json.bak"):
        if damage == "fehlt":
            (tmp_path / name).unlink()
        else:
            (tmp_path / name).write_text("Müll", encoding="utf-8")
    library = make(tmp_path)
    scan_twice(library)
    scan_twice(library)
    assert library.mode == "halbautomatisch" and library.warning
    assert library.entries("frei") == []
    assert [e.name for e in library.entries("wartet")] == ["bleibt.jpg"]


def test_removals_from_older_states_are_remembered(tmp_path):
    removed_one_of_two(tmp_path)
    (tmp_path / "entfernt.txt").unlink()
    make(tmp_path)
    assert len((tmp_path / "entfernt.txt").read_text(encoding="utf-8").split()) == 1


def test_first_start_with_hand_copied_photos_is_normal(tmp_path):
    put(tmp_path, "a.jpg")
    library = make(tmp_path)
    scan_twice(library)
    assert library.mode == "automatisch" and library.warnings == [] and len(library.entries("frei")) == 1


def test_state_warning_goes_away_when_the_operator_chooses_a_mode(tmp_path):
    removed_one_of_two(tmp_path)
    (tmp_path / "state.json").unlink()
    (tmp_path / "state.json.bak").unlink()
    library = make(tmp_path)
    assert library.warnings
    library.set_mode("automatisch")
    assert library.warnings == []


def test_file_warning_disappears_after_success_and_does_not_hide_others(tmp_path, monkeypatch):
    library = make(tmp_path)
    put(tmp_path, "a.jpg", seed=1)
    put(tmp_path, "b.jpg", seed=2)
    original = library._derive
    monkeypatch.setattr(library, "_derive", lambda *args: (_ for _ in ()).throw(OSError("voll")))
    scan_twice(library)
    assert len(library.warnings) == 2
    monkeypatch.setattr(library, "_derive", original)
    library.scan()
    assert library.warnings == []


def test_file_warning_disappears_when_the_file_is_gone(tmp_path, monkeypatch):
    library = make(tmp_path)
    path = put(tmp_path, "a.jpg")
    monkeypatch.setattr(library, "_derive", lambda *args: (_ for _ in ()).throw(OSError("voll")))
    scan_twice(library)
    path.unlink()
    library.scan()
    assert library.warnings == []


def test_failed_save_is_retried_and_the_warning_cleared(tmp_path, monkeypatch):
    library = make(tmp_path)
    put(tmp_path, "a.jpg")
    scan_twice(library)
    real_replace = os.replace

    def full(*args):
        raise OSError("voll")

    monkeypatch.setattr(os, "replace", full)
    library.set_paused(True)
    assert "gespeichert" in library.warning
    monkeypatch.setattr(os, "replace", real_replace)
    library.scan()
    assert library.warnings == [] and make(tmp_path).paused is True


def test_show_now_releases_even_in_semi_automatic_mode(tmp_path):
    library = make(tmp_path, "halbautomatisch")
    path = put(tmp_path, "a.jpg")
    assert library.show_now(path) is True
    assert len(library.entries("frei")) == 1 and library.entries("wartet") == []
    assert library.show_now(path) is True
    scan_twice(library)
    assert len(library.entries("frei")) == 1 and library.entries("wartet") == []


def test_show_now_never_brings_back_a_removed_photo(tmp_path):
    library = make(tmp_path)
    path = put(tmp_path, "a.jpg")
    scan_twice(library)
    library.remove(library.entries("frei")[0].id)
    assert library.show_now(path) is False and library.entries("frei") == []


def test_show_now_of_a_missing_file(tmp_path):
    assert make(tmp_path).show_now(tmp_path / "freigegeben/fehlt.jpg") is False
