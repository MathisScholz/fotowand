from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from fotowand import cli
from fotowand.filter.faces import Face, FaceAnalyzer, expand_box
from fotowand.filter.report import thumbnail

ROOT = Path(__file__).parent.parent
MODELS = ROOT / "models"
BLACK = np.zeros((480, 640, 3), np.uint8)


@pytest.fixture(scope="module", params=["ganz", "ausschnitt"])
def analyzer(request):
    result = FaceAnalyzer(request.param, MODELS)
    yield result
    result.close()


@pytest.fixture(scope="module")
def portrait():
    with Image.open(ROOT / "tests/fixtures/astronaut.png") as image:
        return image.convert("RGB")


def test_expand_box_clips_and_grows():
    assert expand_box((10, 10, 100, 100), 0.4, 120, 120) == (0, 0, 120, 120)
    assert expand_box((100, 100, 100, 100), 0.4, 1000, 1000) == (60, 60, 180, 180)


def test_black_image_has_no_faces(analyzer):
    assert analyzer.find(BLACK) == []


def test_portrait_gives_one_face_with_blink_and_smile(analyzer, portrait):
    faces = analyzer.find(np.asarray(portrait))
    assert len(faces) == 1
    x, y, w, h = faces[0].box
    assert x < 220 < x + w and y < 130 < y + h
    assert faces[0].blink is not None and faces[0].blink < 0.5
    assert faces[0].smile is not None and faces[0].smile > 0.3


def test_very_large_face_is_found(analyzer, portrait):
    head = portrait.crop((140, 50, 310, 240)).resize((2290, 2560))
    faces = analyzer.find(np.asarray(head))
    assert len(faces) == 1
    assert faces[0].box[3] > 1000
    assert faces[0].blink is not None


def test_crop_variant_finds_two_smaller_faces_left_to_right(portrait):
    # "ganz" findet hier kein Gesicht (Detektor nur für Nahaufnahmen) – das zeigt der Vergleichsbericht.
    pair = np.concatenate([np.asarray(portrait)] * 2, axis=1)
    analyzer = FaceAnalyzer("ausschnitt", MODELS)
    faces = analyzer.find(pair)
    analyzer.close()
    assert len(faces) == 2
    assert all(face.blink is not None for face in faces)
    assert faces[0].box[0] < 512 < faces[1].box[0]


def test_crop_variant_keeps_faces_without_landmarks_sorted(monkeypatch):
    analyzer = FaceAnalyzer("ausschnitt", MODELS)
    monkeypatch.setattr(analyzer, "_detect_boxes", lambda image: [(400, 100, 80, 80), (50, 100, 80, 80)])
    faces = analyzer.find(BLACK)
    analyzer.close()
    assert [face.box[0] for face in faces] == [50, 400]
    assert all(face.blink is None and face.smile is None for face in faces)


def test_unknown_variant_is_rejected():
    with pytest.raises(ValueError):
        FaceAnalyzer("x", MODELS)


def test_thumbnail_is_data_uri_with_and_without_faces():
    face = Face((10, 10, 50, 50), 0.1, 0.2)
    for faces in ((), [face]):
        assert thumbnail(BLACK, faces).startswith("data:image/jpeg;base64,")


def photo_folder(tmp_path, names=("a.jpg", "b.jpg")):
    folder = tmp_path / "fotos"
    folder.mkdir()
    for name in names:
        Image.new("RGB", (320, 240)).save(folder / name)
    return folder


def test_compare_command_writes_report(tmp_path, capsys):
    out = tmp_path / "vergleich.html"
    assert cli.main(["gesichter", str(photo_folder(tmp_path)), "--bericht", str(out)]) == 0
    html = out.read_text(encoding="utf-8")
    assert "a.jpg" in html and "b.jpg" in html and "ganz" in html and "ausschnitt" in html
    assert "Warnung" not in capsys.readouterr().out


def test_compare_command_warns_when_blink_values_are_missing(tmp_path, capsys, monkeypatch):
    class Blind:
        def __init__(self, *args, **kwargs): pass
        def find(self, image): return [Face((10, 10, 50, 50), None, None)]
        def close(self): pass

    monkeypatch.setattr(cli, "FaceAnalyzer", Blind)
    out = tmp_path / "v.html"
    cli.main(["gesichter", str(photo_folder(tmp_path)), "--bericht", str(out)])
    assert "Warnung" in capsys.readouterr().out
    assert "Warnung" in out.read_text(encoding="utf-8")


def test_compare_command_limits_number_and_survives_broken_file(tmp_path):
    folder = photo_folder(tmp_path, names=[f"{n}.jpg" for n in range(6)])
    (folder / "kaputt.jpg").write_text("x", encoding="utf-8")
    out = tmp_path / "v.html"
    assert cli.main(["gesichter", str(folder), "--anzahl", "7", "--bericht", str(out)]) == 0
    assert "defekt" in out.read_text(encoding="utf-8")
    assert cli.main(["gesichter", str(folder), "--anzahl", "2", "--bericht", str(out)]) == 0
    assert out.read_text(encoding="utf-8").count("<section>") == 2


@pytest.mark.parametrize("make", [lambda p: p / "fehlt", lambda p: p])
def test_compare_command_reports_missing_or_empty_folder(tmp_path, capsys, make):
    assert cli.main(["gesichter", str(make(tmp_path))]) == 2
    assert "Ordner" in capsys.readouterr().err
