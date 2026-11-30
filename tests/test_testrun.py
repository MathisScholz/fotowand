import csv
import os
import subprocess
import sys

import numpy as np
from PIL import Image

from fotowand import cli
from fotowand.config import FilterConfig
from fotowand.filter.faces import Face
from fotowand.filter.report import write_report
from fotowand.filter.testrun import Result, run_test

CFG = FilterConfig()


class NoFaces:
    def find(self, image):
        return []


def chessboard(path, square=24, taken=None):
    y, x = np.indices((1024, 1024))
    gray = (((x // square) + (y // square)) % 2 * 200 + 20).astype(np.uint8)
    exif = Image.Exif()
    if taken:
        exif.get_ifd(0x8769)[36867] = taken
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(gray).save(path, "JPEG", exif=exif.tobytes())
    return path


def by_name(results):
    return {result.name: result for result in results}


def test_same_filename_in_subfolders_stays_separate(tmp_path):
    chessboard(tmp_path / "a/IMG_0001.jpg", taken="2026:05:01 12:00:00")
    chessboard(tmp_path / "b/IMG_0001.jpg", taken="2026:05:01 13:00:00")
    results = run_test(tmp_path, CFG, NoFaces())
    assert [r.name for r in results] == ["a/IMG_0001.jpg", "b/IMG_0001.jpg"]
    assert all(r.accepted and r.series is None and r.thumb for r in results)


def test_broken_file_does_not_stop_the_run(tmp_path):
    chessboard(tmp_path / "gut.jpg")
    (tmp_path / "kaputt.jpg").write_text("x", encoding="utf-8")
    results = by_name(run_test(tmp_path, CFG, NoFaces()))
    assert results["kaputt.jpg"].reasons == ("defekt",)
    assert results["kaputt.jpg"].accepted is False and results["kaputt.jpg"].score is None
    assert results["gut.jpg"].accepted


def test_error_in_one_photo_does_not_stop_the_run(tmp_path):
    class FailsOnce:
        calls = 0

        def find(self, image):
            self.calls += 1
            if self.calls == 1:
                raise RuntimeError("Modell streikt")
            return []

    chessboard(tmp_path / "a.jpg", square=24)
    chessboard(tmp_path / "b.jpg", square=96)
    results = by_name(run_test(tmp_path, CFG, FailsOnce()))
    assert results["a.jpg"].reasons == ("Fehler: Modell streikt",)
    assert results["b.jpg"].accepted


def test_series_keeps_only_one_photo(tmp_path):
    for name in ("eins.jpg", "zwei.jpg"):
        chessboard(tmp_path / name, taken="2026:05:01 12:00:00")
    results = run_test(tmp_path, CFG, NoFaces())
    assert sorted(r.accepted for r in results) == [False, True]
    loser = next(r for r in results if not r.accepted)
    keeper = next(r for r in results if r.accepted)
    assert loser.reasons == (f"Serie: besser ist {keeper.name}",)
    assert [r.series for r in results] == [1, 1]


def snapshot(folder):
    return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob("*"))


def test_command_leaves_source_untouched_and_writes_report_and_csv(tmp_path, capsys):
    source = tmp_path / "fotos"
    chessboard(source / "Gäste & Co.jpg")
    (source / "kaputt.jpg").write_text("x", encoding="utf-8")
    before = snapshot(source)
    out = tmp_path / "bericht.html"
    assert cli.main(["test", str(source), "--bericht", str(out)]) == 0
    assert snapshot(source) == before
    assert "Gäste &amp; Co.jpg" in out.read_text(encoding="utf-8")
    with out.with_suffix(".csv").open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=";"))
    assert [row["Name"] for row in rows] and {row["Ergebnis"] for row in rows} == {"freigegeben", "aussortiert"}
    assert "base64" not in out.with_suffix(".csv").read_text(encoding="utf-8-sig")
    output = capsys.readouterr().out
    assert "2 Fotos" in output and "s je Bild" in output and str(out) in output


def test_report_escapes_names_and_has_no_external_links(tmp_path):
    result = Result("Gäste <&>.jpg", False, ("Fehler: <script>",), None, None, None, None, 0.1, 0.0)
    out = tmp_path / "r.html"
    write_report([result], CFG, out)
    html = out.read_text(encoding="utf-8")
    assert "Gäste &lt;&amp;&gt;.jpg" in html
    assert "<script>&" not in html and "Fehler: &lt;script&gt;" in html
    assert "http://" not in html and "https://" not in html
    for text in ("Alle", "Freigegeben", "Aussortiert", "min_schaerfe"):
        assert text in html


def test_report_numbers_match_the_boxes(tmp_path):
    class TinyThenBig:
        def find(self, image):
            return [Face((0, 0, 4, 4), 0.0, 0.0), Face((50, 50, 150, 150), 0.9, 0.0)]

    chessboard(tmp_path / "a.jpg")
    [result] = run_test(tmp_path, CFG, TinyThenBig())
    assert "Augen zu (Person 1)" in result.reasons
    assert len(result.analysis.relevant) == 1


def test_command_reports_empty_folder_and_bad_config(tmp_path, capsys):
    assert cli.main(["test", str(tmp_path)]) == 2
    chessboard(tmp_path / "fotos/a.jpg")
    bad = tmp_path / "c.toml"
    bad.write_text("[filter]\nquatsch = 1", encoding="utf-8")
    assert cli.main(["test", str(tmp_path / "fotos"), "--config", str(bad)]) == 2
    assert "quatsch" in capsys.readouterr().err


def test_report_must_not_be_written_into_source_folder(tmp_path, capsys):
    source = tmp_path / "fotos"
    chessboard(source / "a.jpg")
    for command in ("test", "gesichter"):
        assert cli.main([command, str(source), "--bericht", str(source / "r.html")]) == 2
    assert cli.main(["test", str(source), "--bericht", str(tmp_path / "r.csv")]) == 2
    assert [p.name for p in source.iterdir()] == ["a.jpg"]


def test_special_characters_do_not_abort_on_a_windows_console(tmp_path):
    chessboard(tmp_path / "fotos/Łódź_2026.jpg")
    out = tmp_path / "r.html"
    done = subprocess.run(
        [sys.executable, "-c", "import sys; from fotowand.cli import main; sys.exit(main(sys.argv[1:]))",
         "test", str(tmp_path / "fotos"), "--bericht", str(out)],
        env={**os.environ, "PYTHONIOENCODING": "cp1252"}, capture_output=True,
    )
    assert done.returncode == 0, done.stderr.decode("cp1252", "replace")[-800:]
    assert "Łódź_2026.jpg" in out.read_text(encoding="utf-8")
