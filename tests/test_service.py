import csv
import os
import shutil

import numpy as np
import pytest
from PIL import Image

from fotowand.config import FilterConfig
from fotowand.filter.service import FilterService
from test_photo import noisy_jpeg


class NoFaces:
    def find(self, image):
        return []


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Setup:
    def __init__(self, root, analyzer=None, **cfg):
        self.root = root
        self.clock = Clock()
        self.cfg = FilterConfig(**cfg)
        self.analyzer = analyzer or NoFaces()
        self.service = self.make()

    def make(self):
        return FilterService(self.root, self.cfg, self.analyzer, clock=self.clock)

    def run(self, seconds=20.0, tick=0.5):
        end = self.clock.now + seconds
        while self.clock.now < end:
            while self.service.step():
                pass
            self.clock.now += tick

    def files(self, folder):
        return sorted(p for p in (self.root / folder).rglob("*") if p.is_file())

    def log(self):
        with (self.root / "logs/filter.csv").open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle, delimiter=";"))


def photo(setup, name, square=24, taken="2026:05:01 12:00:00", size=1024, orientation=None):
    y, x = np.indices((size * 3 // 4, size))
    gray = (((x // square) + (y // square)) % 2 * 200 + 20).astype(np.uint8)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = taken
    exif[271] = "Kamera"
    if orientation:
        exif[274] = orientation
    path = setup.root / "eingang" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(gray).save(path, "JPEG", exif=exif.tobytes())
    return path


def test_waits_until_the_file_is_quiet(tmp_path):
    setup = Setup(tmp_path, serien_warten_s=0)
    path = photo(setup, "a.jpg")
    setup.run(seconds=1.5)
    assert path.exists() and setup.files("freigegeben") == []
    with path.open("ab") as handle:
        handle.write(b"x")
    setup.run(seconds=1.5)
    assert path.exists()
    setup.run(seconds=3)
    assert not path.exists() and len(setup.files("freigegeben")) == 1


def test_output_is_resized_upright_clean_and_original_is_kept(tmp_path):
    setup = Setup(tmp_path)
    path = photo(setup, "DCIM/a.jpg", square=96, size=4000, orientation=6)
    original = path.read_bytes()
    setup.run()
    [out] = setup.files("freigegeben")
    with Image.open(out) as image:
        assert image.size == (1920, 2560)
        assert len(image.getexif()) == 0
    assert out.name.startswith("20260501-120000_") and out.suffix == ".jpg"
    with Image.open(setup.files("original")[0]) as image:
        assert image.size == (4000, 3000)
    assert setup.files("original")[0].read_bytes() == original
    assert out.stat().st_mtime == pytest.approx(1777629600, abs=100_000)
    assert setup.files("eingang") == []


def test_broken_file_is_given_time_and_then_set_aside(tmp_path):
    setup = Setup(tmp_path, defekt_nach_s=30)
    good = photo(setup, "gut.jpg")
    data = good.read_bytes()
    (tmp_path / "eingang/halb.jpg").write_bytes(data[: len(data) // 2])
    setup.run(seconds=20)
    assert (tmp_path / "eingang/halb.jpg").exists()
    assert len(setup.files("freigegeben")) == 1
    setup.run(seconds=20)
    assert [p.name.split("_", 1)[1] for p in setup.files("aussortiert")] == ["halb.jpg"]
    assert {row["Gründe"] for row in setup.log()} >= {"defekt"}


def test_file_completed_after_a_stall_is_accepted(tmp_path):
    setup = Setup(tmp_path)
    good = photo(setup, "a.jpg")
    data = good.read_bytes()
    good.write_bytes(data[: len(data) // 2])
    setup.run(seconds=10)
    good.write_bytes(data)
    setup.run(seconds=15)
    assert len(setup.files("freigegeben")) == 1 and setup.files("aussortiert") == []


def test_same_card_twice_gives_nothing_new_even_after_restart(tmp_path):
    setup = Setup(tmp_path)
    first = photo(setup, "a.jpg")
    keep = tmp_path / "karte.jpg"
    shutil.copy(first, keep)
    setup.run()
    for restart in (False, True):
        if restart:
            setup.service = setup.make()
        shutil.copy(keep, tmp_path / "eingang/a.jpg")
        setup.run()
    assert len(setup.files("freigegeben")) == 1
    assert len(setup.files("doppelt")) == 2 and len(setup.files("original")) == 1


def test_two_copies_at_the_same_time_give_one_output(tmp_path):
    setup = Setup(tmp_path)
    first = photo(setup, "a.jpg")
    shutil.copy(first, tmp_path / "eingang/b.jpg")
    setup.run()
    assert len(setup.files("freigegeben")) == 1 and len(setup.files("doppelt")) == 1


def test_series_waits_and_publishes_only_one(tmp_path):
    setup = Setup(tmp_path, serien_warten_s=4)
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    setup.run(seconds=4)
    assert setup.files("freigegeben") == []
    photo(setup, "b.jpg", taken="2026:05:01 12:00:02", size=1028)
    setup.run(seconds=15)
    assert len(setup.files("freigegeben")) == 1
    assert len(setup.files("original")) == 1 and len(setup.files("aussortiert")) == 1
    assert any(row["Gründe"].startswith("Serie: besser ist") for row in setup.log())


def test_late_straggler_of_a_published_series(tmp_path):
    setup = Setup(tmp_path)
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    setup.run()
    photo(setup, "b.jpg", taken="2026:05:01 12:00:03", size=1028)
    setup.run()
    assert len(setup.files("freigegeben")) == 1
    assert any("Nachzügler" in row["Gründe"] for row in setup.log())


def test_first_series_of_a_card_appears_before_the_card_is_done(tmp_path):
    setup = Setup(tmp_path, serien_warten_s=60)
    for number in range(4):
        photo(setup, f"{number}.jpg", square=24 + 20 * number, taken=f"2026:05:01 12:0{number}:00")
    for _ in range(5):
        setup.service.step()
        setup.clock.now += 3
        if setup.files("freigegeben"):
            break
    assert len(setup.files("freigegeben")) >= 1 and setup.files("eingang")


def test_restart_with_a_waiting_series_gives_one_output(tmp_path):
    setup = Setup(tmp_path, serien_warten_s=60)
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    photo(setup, "b.jpg", taken="2026:05:01 12:00:01", size=1028)
    setup.run(seconds=6)
    assert setup.files("freigegeben") == [] and len(setup.files("eingang")) == 2
    setup.service = setup.make()
    setup.run(seconds=80)
    assert len(setup.files("freigegeben")) == 1 and setup.files("eingang") == []


def test_same_names_from_two_cameras_are_both_kept(tmp_path):
    setup = Setup(tmp_path)
    photo(setup, "kamera1/IMG_0001.jpg", square=24, taken="2026:05:01 12:00:00")
    photo(setup, "kamera2/IMG_0001.jpg", square=96, taken="2026:05:01 13:00:00")
    setup.run()
    assert len(setup.files("original")) == 2 and len(setup.files("freigegeben")) == 2


def test_blurry_photo_is_rejected_unless_preselection_is_off(tmp_path):
    setup = Setup(tmp_path / "an")
    photo(setup, "grau.jpg", square=100_000)
    setup.run()
    assert setup.files("freigegeben") == [] and len(setup.files("aussortiert")) == 1
    assert "Unscharf" in setup.log()[0]["Gründe"]
    off = Setup(tmp_path / "aus", vorauswahl=False)
    photo(off, "grau.jpg", square=100_000)
    off.run()
    assert len(off.files("freigegeben")) == 1 and len(off.files("original")) == 1


def test_analysis_error_sets_only_that_photo_aside(tmp_path):
    class FailsOnce:
        calls = 0

        def find(self, image):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Modell streikt")
            return []

    setup = Setup(tmp_path, analyzer=FailsOnce())
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    photo(setup, "b.jpg", square=96, taken="2026:05:01 13:00:00")
    setup.run()
    assert len(setup.files("aussortiert")) == 1 and len(setup.files("freigegeben")) == 1
    assert any("Modell streikt" in row["Gründe"] for row in setup.log())


@pytest.mark.parametrize("preselection", [True, False])
def test_locked_file_is_retried_without_a_second_output(tmp_path, monkeypatch, preselection):
    setup = Setup(tmp_path, vorauswahl=preselection)
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    photo(setup, "b.jpg", square=96, taken="2026:05:01 13:00:00")
    real_rename = os.rename
    locked = [True]

    def move(source, target):
        if locked[0] and str(source).endswith("a.jpg"):
            raise PermissionError("gesperrt")
        return real_rename(source, target)

    monkeypatch.setattr(os, "rename", move)
    setup.run(seconds=30)
    assert [p.name for p in setup.files("eingang")] == ["a.jpg"]
    assert len(setup.files("freigegeben")) == 2
    first = {p.name: p.stat().st_ino for p in setup.files("freigegeben")}
    locked[0] = False
    setup.run(seconds=30)
    assert setup.files("eingang") == [] and len(setup.files("original")) == 2
    assert {p.name: p.stat().st_ino for p in setup.files("freigegeben")} == first


def test_output_that_cannot_be_written_is_retried(tmp_path):
    setup = Setup(tmp_path)
    photo(setup, "a.jpg")
    shutil.rmtree(tmp_path / "freigegeben")
    (tmp_path / "freigegeben").write_text("im Weg", encoding="utf-8")
    setup.run()
    assert len(setup.files("eingang")) == 1 and setup.files("original") == []
    (tmp_path / "freigegeben").unlink()
    (tmp_path / "freigegeben").mkdir()
    setup.run(seconds=40)
    assert len(setup.files("freigegeben")) == 1 and setup.files("eingang") == []


def test_preallocated_copy_is_published_only_once_when_complete(tmp_path):
    setup = Setup(tmp_path, vorauswahl=False)
    path = tmp_path / "eingang/a.jpg"
    data = noisy_jpeg()
    path.write_bytes(data[: len(data) // 2] + bytes(len(data) - len(data) // 2))
    setup.run(seconds=10)
    assert setup.files("freigegeben") == [] and path.exists()
    path.write_bytes(data)
    setup.run(seconds=15)
    assert len(setup.files("freigegeben")) == 1 and len(setup.files("original")) == 1


@pytest.mark.parametrize("folder", ["original", "doppelt"])
def test_file_held_open_elsewhere_creates_no_copies(tmp_path, monkeypatch, folder):
    # Windows: Umbenennen und Löschen scheitern, Kopieren ginge trotzdem
    setup = Setup(tmp_path, vorauswahl=False)
    path = photo(setup, "a.jpg")
    if folder == "doppelt":
        keep = path.read_bytes()
        setup.run()
        path.write_bytes(keep)
    real_rename, real_unlink = os.rename, os.unlink

    def guard(real):
        def call(source, *args, **kwargs):
            if str(source) == str(path):
                raise PermissionError("gesperrt")
            return real(source, *args, **kwargs)

        return call

    monkeypatch.setattr(os, "rename", guard(real_rename))
    monkeypatch.setattr(os, "unlink", guard(real_unlink))
    before = len(setup.files(folder))
    setup.run(seconds=60)
    assert path.exists() and len(setup.files(folder)) == before
    monkeypatch.undo()
    setup.run(seconds=30)
    assert not path.exists() and len(setup.files(folder)) == before + 1


def test_filter_leaves_a_sign_of_life_only_after_successful_runs(tmp_path, monkeypatch):
    setup = Setup(tmp_path)
    sign = tmp_path / "logs/filter.lebt"
    setup.service.step()
    assert sign.exists()
    sign.unlink()

    def broken(now):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(setup.service, "_look", broken)
    with pytest.raises(RuntimeError):
        setup.service.step()
    assert not sign.exists()


def test_straggler_is_recognised_after_a_restart(tmp_path):
    setup = Setup(tmp_path)
    photo(setup, "a.jpg", taken="2026:05:01 12:00:00")
    setup.run()
    setup.service = setup.make()
    photo(setup, "b.jpg", taken="2026:05:01 12:00:03", size=1028)
    setup.run()
    assert len(setup.files("freigegeben")) == 1
    assert any("Nachzügler zu a.jpg" in row["Gründe"] for row in setup.log())


def test_damaged_series_memory_is_skipped_and_only_recent_ones_are_held(tmp_path):
    (tmp_path / "serien.jsonl").write_text(
        'Müll\n{"phash": 1}\n[1]\n' + '{"phash": 5, "time": 1.0, "name": "x"}\n' * 3000, encoding="utf-8"
    )
    setup = Setup(tmp_path)
    assert len(setup.service._published) == 500
    assert len((tmp_path / "serien.jsonl").read_text(encoding="utf-8").splitlines()) == 3003
    photo(setup, "a.jpg")
    setup.run()
    assert len(setup.files("freigegeben")) == 1


@pytest.mark.parametrize("line", [
    '{"time": 1, "phash": Infinity, "name": "x"}',
    '{"time": Infinity, "phash": 1, "name": "x"}',
    '{"time": NaN, "phash": 1, "name": "x"}',
    "[" * 100_000,
    "\x00\x00\x00",
])
def test_no_series_memory_content_stops_the_filter_from_starting(tmp_path, line):
    (tmp_path / "serien.jsonl").write_text(line + '\n{"phash": 5, "time": 1.0, "name": "gut"}\n', encoding="utf-8")
    setup = Setup(tmp_path)
    assert [name for _, name in setup.service._published] == ["gut"]
    photo(setup, "a.jpg")
    setup.run()
    assert len(setup.files("freigegeben")) == 1
