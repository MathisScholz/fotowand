import io

import numpy as np
import pytest
from PIL import Image

from fotowand.filter.photo import BrokenPhoto, find_photos, load_photo


def save(path, size=(40, 20), mode="RGB", **exif_tags):
    image = Image.new(mode, size)
    exif = Image.Exif()
    if "orientation" in exif_tags:
        exif[274] = exif_tags["orientation"]
    if "taken" in exif_tags:
        sub = exif.get_ifd(0x8769)
        sub[36867] = exif_tags["taken"]
        if "subsec" in exif_tags:
            sub[37521] = exif_tags["subsec"]
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", exif=exif.tobytes())
    return path


def test_find_photos_filters(tmp_path):
    names = ["a.jpg", "DCIM/100/b.JPEG", "c.cr3", "d.png", "._a.jpg", ".versteckt/e.jpg", "f.jpg.tmp"]
    for name in names:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    (tmp_path / "ordner.jpg").mkdir()
    assert find_photos(tmp_path) == [tmp_path / "DCIM/100/b.JPEG", tmp_path / "a.jpg"]


def test_hidden_parent_of_source_folder_does_not_hide_photos(tmp_path):
    folder = tmp_path / ".cache" / "fotos"
    path = save(folder / "a.jpg")
    assert find_photos(folder) == [path]


def test_exif_orientation_and_resize(tmp_path):
    path = save(tmp_path / "a.jpg", size=(400, 200), orientation=6)
    photo = load_photo(path, max_edge=100)
    assert photo.image.shape == (100, 50, 3)
    assert photo.image.dtype == np.uint8


def test_small_image_not_upscaled(tmp_path):
    photo = load_photo(save(tmp_path / "a.jpg", size=(40, 20)), max_edge=100)
    assert photo.image.shape == (20, 40, 3)


def test_exif_time_with_subsec(tmp_path):
    first = load_photo(save(tmp_path / "a.jpg", taken="2026:05:01 12:00:00", subsec="10"), 100)
    second = load_photo(save(tmp_path / "b.jpg", taken="2026:05:01 12:00:00", subsec="60"), 100)
    assert second.time - first.time == pytest.approx(0.5)
    assert first.time_from_exif is True


@pytest.mark.parametrize("tags", [{}, {"taken": "0000:00:00 00:00:00"}, {"taken": "kaputt"}])
def test_missing_or_zero_exif_time_uses_mtime(tmp_path, tags):
    path = save(tmp_path / "a.jpg", **tags)
    photo = load_photo(path, 100)
    assert photo.time == path.stat().st_mtime
    assert photo.time_from_exif is False


@pytest.mark.parametrize("mode", ["L", "CMYK"])
def test_grayscale_and_cmyk_become_rgb(tmp_path, mode):
    photo = load_photo(save(tmp_path / "a.jpg", mode=mode), 100)
    assert photo.image.shape[2] == 3


def test_truncated_and_garbage_raise(tmp_path):
    buffer = io.BytesIO()
    noise = np.random.default_rng(1).integers(0, 255, (200, 300, 3), np.uint8)
    Image.fromarray(noise).save(buffer, "JPEG")
    half = tmp_path / "halb.jpg"
    half.write_bytes(buffer.getvalue()[: len(buffer.getvalue()) // 2])
    garbage = tmp_path / "x.jpg"
    garbage.write_text("kein Bild", encoding="utf-8")
    for path in (half, garbage, tmp_path / "gibtsnicht.jpg"):
        with pytest.raises(BrokenPhoto):
            load_photo(path, 100)


def noisy_jpeg():
    noise = np.random.default_rng(2).integers(0, 255, (600, 800, 3), np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(noise).save(buffer, "JPEG")
    return buffer.getvalue()


@pytest.mark.parametrize("zeros_after", [0.5, 0.9])
def test_preallocated_half_copied_file_raises(tmp_path, zeros_after):
    # Windows legt das Ziel in voller Größe an: der Rest sind Nullen
    data = noisy_jpeg()
    cut = int(len(data) * zeros_after)
    path = tmp_path / "halb.jpg"
    path.write_bytes(data[:cut] + bytes(len(data) - cut + 200_000))
    with pytest.raises(BrokenPhoto, match="unvollständig"):
        load_photo(path, 100)


@pytest.mark.parametrize("tail", [b"", bytes(100_000), b"Anhang der Kamera", b"Anhang\xff\xd9\x00\x00"])
def test_complete_file_with_padding_or_trailer_loads(tmp_path, tail):
    path = tmp_path / "a.jpg"
    path.write_bytes(noisy_jpeg() + tail)
    assert load_photo(path, 100).image.shape == (75, 100, 3)
