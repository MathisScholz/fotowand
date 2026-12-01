import psutil

from fotowand import cli


def children():
    return {p.pid for p in psutil.Process().children(recursive=True)}


def test_self_check_runs_the_whole_chain_and_leaves_nothing_behind(capsys):
    before = children()
    assert cli.main(["selbsttest"]) == 0
    output = capsys.readouterr().out
    for step in ("Fotowand gestartet", "Filter läuft", "Karte kopiert", "Foto geprüft und auf der Anzeige", "Regie", "Alles in Ordnung"):
        assert step in output, output
    assert children() == before


def test_self_check_reports_the_step_that_fails(capsys, monkeypatch):
    from fotowand import selftest

    monkeypatch.setattr(selftest, "make_photo", lambda path: path.write_bytes(b"kein Bild"))
    monkeypatch.setattr(selftest, "PHOTO_TIMEOUT_S", 6)
    before = children()
    assert cli.main(["selbsttest"]) == 1
    output = capsys.readouterr().out
    assert "FEHLER" in output and "Foto" in output and "filter.log" in output
    assert children() == before
