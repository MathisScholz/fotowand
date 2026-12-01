import errno
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from fotowand import cards, cli, windows
from fotowand.cards import CardImporter
from fotowand.config import ConfigError, KarteConfig, load_config
from fotowand.filter.photo import find_photos
from test_app import login, setup, sign_of_life, until  # noqa: F401


def make_card(root: Path, files=("100CANON/IMG_0001.JPG", "100CANON/IMG_0002.JPG"), size=2000) -> Path:
    card = root / "karte"
    for number, name in enumerate(files):
        path = card / "DCIM" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(bytes([number % 250 + 1]) * (size + number))
        os.utime(path, (1_700_000_000 + number * 10,) * 2)
    (card / "DCIM").mkdir(parents=True, exist_ok=True)
    return card


class Setup:
    def __init__(self, tmp_path, **options):
        self.root = tmp_path
        self.data = tmp_path / "data"
        self.inserted: list[Path] = []
        self.options = options
        self.importer = self.make()

    def make(self):
        return CardImporter(self.data, lambda: list(self.inserted), report=lambda text: None, **self.options)

    def run(self, steps=200):
        for _ in range(steps):
            if not self.importer.step():
                break

    def status(self):
        return json.loads((self.data / "logs/karte.json").read_text(encoding="utf-8"))

    def arrived(self):
        return sorted(p.name for p in find_photos(self.data / "eingang"))


def snapshot(card):
    return sorted((str(p), p.stat().st_size, p.stat().st_mtime_ns) for p in card.rglob("*"))


def test_card_is_copied_and_never_changed(tmp_path):
    s = Setup(tmp_path)
    s.importer.step()
    assert s.status()["zustand"] == "warten"
    card = make_card(tmp_path, ["100CANON/IMG_0001.JPG", "101CANON/b.jpeg", "100CANON/IMG_0001.CR3", "MISC/x.txt", "._a.jpg"])
    before = snapshot(card)
    s.inserted = [card]
    s.run()
    assert snapshot(card) == before
    assert s.arrived() == ["IMG_0001.JPG", "b.jpeg"]
    status = s.status()
    assert (status["zustand"], status["neu"], status["gesamt"]) == ("fertig", 2, 2)
    assert (status["karten_heute"], status["fotos_heute"]) == (1, 2)
    copied = next((s.data / "eingang").rglob("IMG_0001.JPG"))
    assert copied.relative_to(s.data / "eingang").parts[0].startswith("Karte ")
    assert copied.relative_to(s.data / "eingang").parts[1] == "100CANON"
    assert copied.stat().st_mtime == pytest.approx((card / "DCIM/100CANON/IMG_0001.JPG").stat().st_mtime)
    s.inserted = []
    s.run()
    assert s.status()["zustand"] == "warten" and s.status()["fotos_heute"] == 2


def test_status_shows_progress_while_copying(tmp_path):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path, [f"{n}.jpg" for n in range(5)])]
    for _ in range(3):  # annehmen, lesen, erste Datei
        s.importer.step()
    status = s.status()
    assert status["zustand"] == "kopiert" and status["gesamt"] == 5 and 0 < status["fertig"] < 5


def test_same_card_again_copies_only_new_photos_even_after_restart(tmp_path):
    s = Setup(tmp_path)
    card = make_card(tmp_path)
    s.inserted = [card]
    s.run()
    shutil.rmtree(s.data / "eingang")  # der Filter hat die Dateien weggeräumt
    s.inserted = []
    s.run()
    new = card / "DCIM/100CANON/IMG_0003.JPG"
    new.write_bytes(b"n" * 999)
    s.importer = s.make()
    s.inserted = [card]
    s.run()
    assert s.arrived() == ["IMG_0003.JPG"] and (s.status()["neu"], s.status()["gesamt"]) == (1, 3)


def test_same_names_on_two_cards_are_both_kept(tmp_path):
    s = Setup(tmp_path)
    first = make_card(tmp_path / "eins", size=2000)
    second = make_card(tmp_path / "zwei", size=3000)
    s.inserted = [first, second]
    s.run()
    assert s.status()["zustand"] == "fertig"
    s.inserted = [second]
    s.run()
    assert len(s.arrived()) == 4


def test_card_pulled_in_the_middle(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    card = make_card(tmp_path, [f"{n}.jpg" for n in range(4)])
    s.inserted = [card]
    for _ in range(4):
        s.importer.step()
    done = len(s.arrived())
    assert 0 < done < 4

    def gone(source, target, *args, **kwargs):
        Path(target).write_bytes(b"halb")
        s.inserted.clear()
        raise OSError(errno.EIO, "weg")

    monkeypatch.setattr(cards.shutil, "copyfile", gone)
    s.importer.step()
    status = s.status()
    assert status["zustand"] == "fehler" and "zu früh" in status["text"]
    assert len(s.arrived()) == done and list((s.data / "eingang/.laufend").glob("*")) == []
    s.importer.step()
    assert s.status()["zustand"] == "fehler"  # Meldung bleibt, bis wieder eine Karte kommt
    monkeypatch.undo()
    s.inserted = [card]
    s.run()
    assert len(s.arrived()) == 4 and s.status()["neu"] == 4 - done


def test_unreadable_file_does_not_stop_the_rest(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path, ["a.jpg", "kaputt.jpg", "c.jpg"])]
    real = shutil.copyfile

    def copy(source, target, *args, **kwargs):
        if Path(source).name == "kaputt.jpg":
            raise OSError(errno.EIO, "Lesefehler")
        return real(source, target, *args, **kwargs)

    monkeypatch.setattr(cards.shutil, "copyfile", copy)
    s.run()
    assert s.arrived() == ["a.jpg", "c.jpg"]
    assert s.status()["zustand"] == "fehler" and "1" in s.status()["text"] and "nicht lesbar" in s.status()["text"]


def test_short_copy_is_not_accepted(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path, ["a.jpg"])]
    monkeypatch.setattr(cards.shutil, "copyfile", lambda source, target, **k: Path(target).write_bytes(b"x"))
    s.run()
    assert s.arrived() == [] and s.status()["zustand"] == "fehler"
    assert not (s.data / "karten.txt").exists() or (s.data / "karten.txt").read_text() == ""


def test_not_enough_space_stops_before_copying(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path)]
    monkeypatch.setattr(cards.shutil, "disk_usage", lambda p: SimpleNamespace(free=10**9, total=10**12, used=0))
    s.run()
    assert s.arrived() == []
    assert s.status()["zustand"] == "fehler" and "Speicherplatz" in s.status()["text"]


@pytest.mark.parametrize("files,words", [([], "keine Fotos"), (["a.CR3", "b.NEF"], "nur RAW")])
def test_cards_without_jpegs_say_why(tmp_path, files, words):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path, files)]
    s.run()
    assert s.status()["zustand"] == "fehler" and words in s.status()["text"]


def test_leftovers_from_a_crash_are_cleared(tmp_path):
    (tmp_path / "data/eingang/.laufend").mkdir(parents=True)
    (tmp_path / "data/eingang/.laufend/halb.jpg").write_bytes(b"x")
    Setup(tmp_path)
    assert list((tmp_path / "data/eingang/.laufend").glob("*")) == []


# --- Erkennung ---

def partition(mount, fstype="exfat", opts="rw,removable"):
    return SimpleNamespace(mountpoint=str(mount), fstype=fstype, opts=opts)


def test_only_suitable_drives_count_as_cards(tmp_path):
    names = ["system", "daten", "karte", "festplatte", "netz", "cd", "leer", "ohne"]
    for name in names:
        (tmp_path / name).mkdir()
        if name not in ("ohne", "leer"):
            (tmp_path / name / "DCIM").mkdir()
    (tmp_path / "daten/fotowand").mkdir()
    devices = {name: number for number, name in enumerate(names)}
    devices["fotowand"] = devices["daten"]
    parts = [
        partition(tmp_path / "system", "ntfs", "rw,fixed"), partition(tmp_path / "daten"), partition(tmp_path / "karte"),
        partition(tmp_path / "festplatte", "ntfs", "rw,fixed"), partition(tmp_path / "netz", "smbfs", "rw,remote"),
        partition(tmp_path / "cd", "cdfs", "ro,cdrom"), partition(tmp_path / "leer", "", "removable"),
        partition(tmp_path / "ohne"),
    ]
    found = cards.list_cards(
        tmp_path / "daten/fotowand", partitions=parts,
        device=lambda path: devices[Path(path).name], system=tmp_path / "system",
    )
    # eine externe Festplatte mit DCIM zählt auch (manche Leser melden sich so)
    assert sorted(p.name for p in found) == ["festplatte", "karte"]


def test_real_enumeration_never_includes_the_system_drive(tmp_path):
    found = cards.list_cards(tmp_path)
    assert Path(os.path.abspath(os.sep)) not in found


# --- Konfiguration, Server, Start ---

def test_card_settings(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text("", encoding="utf-8")
    config = load_config(path)
    assert (config.karte.aktiv, config.karte.statusseite_oeffnen, config.karte.quellen) == (True, True, "")


def write_status(root, age=0.0, **values):
    path = root / "data/logs/karte.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"zustand": "warten", **values}), encoding="utf-8")
    stamp = path.stat().st_mtime - age
    os.utime(path, (stamp, stamp))


def test_status_page_needs_no_pin_and_notices_a_stopped_part(setup, monkeypatch):
    client, root = setup
    monkeypatch.setattr("fotowand.server.app.sys.platform", "win32")
    assert client.get("/karte").status_code == 200
    assert client.get("/api/karte").json()["zustand"] == "steht"
    write_status(root, zustand="kopiert", fertig=3, gesamt=9)
    assert client.get("/api/karte").json()["fertig"] == 3
    write_status(root, age=120)
    assert client.get("/api/karte").json()["zustand"] == "steht"
    (root / "data/logs/karte.json").write_text("Müll", encoding="utf-8")
    assert client.get("/api/karte").json()["zustand"] == "steht"
    login(client)
    write_status(root, age=120)
    sign_of_life(root, age=1)
    with client.websocket_connect("/ws/regie") as regie:
        hints = until(regie, lambda s: s["status"]["hinweise"])["status"]["hinweise"]
    assert "Kartenteil" in hints[0]


def test_low_disk_space_is_shown_in_the_control_page(setup, monkeypatch):
    client, root = setup
    monkeypatch.setattr("fotowand.server.app.shutil.disk_usage", lambda p: SimpleNamespace(free=3 * 10**9))
    sign_of_life(root, age=1)
    login(client)
    with client.websocket_connect("/ws/regie") as regie:
        hints = until(regie, lambda s: s["status"]["hinweise"])["status"]["hinweise"]
    assert "Speicherplatz" in hints[0]


def test_edge_kiosk_command(tmp_path, monkeypatch):
    monkeypatch.setattr(windows, "find_edge", lambda: r"C:\Edge\msedge.exe")
    command = windows.kiosk_command("http://localhost:8000/karte", tmp_path / "profil")
    assert command[:3] == [r"C:\Edge\msedge.exe", "--kiosk", "http://localhost:8000/karte"]
    assert "--edge-kiosk-type=fullscreen" in command and any(a.startswith("--user-data-dir=") for a in command)
    monkeypatch.setattr(windows, "find_edge", lambda: None)
    assert windows.kiosk_command("x", tmp_path) is None


def test_console_helpers_never_fail():
    windows.silence_drive_dialogs()
    windows.quiet_console(minimize=False)
    assert windows.autoplay_enabled() in (True, False, None)


def test_card_check_reads_without_copying(tmp_path, capsys):
    card = make_card(tmp_path, ["a.jpg", "b.jpg", "c.CR3"])
    before = snapshot(card)
    path = tmp_path / "config.toml"
    path.write_text(f'[karte]\nquellen = "{card.as_posix()}"\n[server]\ndaten = "d"\n', encoding="utf-8")
    assert cli.main(["kartentest", "--config", str(path)]) == 0
    output = capsys.readouterr().out
    assert "2 JPEG" in output and "1 RAW" in output and "MB/s" in output
    assert snapshot(card) == before and not (tmp_path / "d/eingang").exists()


# --- Befunde der Prüfung ---

def three(tmp_path):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path, ["a.jpg", "b.jpg", "c.jpg"])]
    return s


def flaky(monkeypatch, failures, error=PermissionError):
    """rename und unlink scheitern die ersten Male, wie bei einem Virenscanner."""
    real_rename, real_unlink = os.rename, Path.unlink
    left = {"rename": failures, "unlink": failures}

    def rename(source, target):
        if str(source).endswith(".jpg") and left["rename"] > 0:
            left["rename"] -= 1
            raise error("gesperrt")
        return real_rename(source, target)

    def unlink(self, *args, **kwargs):
        if ".laufend" in str(self) and left["unlink"] > 0:
            left["unlink"] -= 1
            raise PermissionError("gesperrt")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(cards.os, "rename", rename)
    monkeypatch.setattr(Path, "unlink", unlink)


@pytest.mark.parametrize("error", [PermissionError, ValueError])
def test_briefly_locked_file_is_retried_and_arrives(tmp_path, monkeypatch, error):
    s = three(tmp_path)
    flaky(monkeypatch, 1, error)
    s.run()
    assert s.arrived() == ["a.jpg", "b.jpg", "c.jpg"]
    assert (s.status()["zustand"], s.status()["neu"]) == ("fertig", 3)


def test_never_green_when_a_photo_is_missing(tmp_path, monkeypatch):
    s = three(tmp_path)
    flaky(monkeypatch, 99)
    s.run()
    status = s.status()
    assert status["zustand"] == "fehler" and "3" in status["text"] and s.arrived() == []
    assert not (s.data / "karten.txt").exists()


def test_reading_state_is_shown_before_the_card_is_listed(tmp_path):
    s = Setup(tmp_path)
    first = make_card(tmp_path / "eins")
    s.inserted = [first]
    s.run()
    assert s.status()["zustand"] == "fertig"
    s.inserted = [make_card(tmp_path / "zwei", size=3000)]
    s.importer.step()
    assert s.status()["zustand"] == "kopiert" and "gelesen" in s.status()["text"]


def test_unreadable_entries_are_counted_and_the_rest_is_copied(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    card = make_card(tmp_path, ["100/a.jpg", "101/b.jpg"])
    s.inserted = [card]
    real = os.scandir

    def scandir(path):
        if str(path).endswith("101"):
            raise OSError(errno.EIO, "kaputt")
        return real(path)

    monkeypatch.setattr(cards.os, "scandir", scandir)
    s.run()
    assert s.arrived() == ["a.jpg"]
    assert s.status()["zustand"] == "fehler" and "nicht lesbar" in s.status()["text"]


def test_card_that_is_not_ready_at_once_is_tried_again(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path)]
    real = cards.card_files
    calls = []

    def late(card):
        calls.append(1)
        if len(calls) < 3:
            raise OSError(errno.EIO, "noch nicht bereit")
        return real(card)

    monkeypatch.setattr(cards, "card_files", late)
    s.run()
    assert s.status()["zustand"] == "fertig" and len(s.arrived()) == 2


def test_card_that_stays_unreadable_says_so(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path)]

    def broken(card):
        raise OSError(errno.EIO, "kaputt")

    monkeypatch.setattr(cards, "card_files", broken)
    s.run()
    assert s.status()["zustand"] == "fehler" and "nicht lesbar" in s.status()["text"]


def test_card_pulled_while_being_read(tmp_path, monkeypatch):
    s = Setup(tmp_path)
    s.inserted = [make_card(tmp_path)]

    def gone(card):
        s.inserted.clear()
        raise OSError(errno.EIO, "weg")

    monkeypatch.setattr(cards, "card_files", gone)
    s.importer.step()
    s.importer.step()
    s.importer.step()
    assert s.status()["zustand"] == "fehler" and "zu früh" in s.status()["text"]


def test_older_photos_can_be_left_on_the_card(tmp_path):
    s = Setup(tmp_path, since=1_700_000_015)
    s.inserted = [make_card(tmp_path, ["a.jpg", "b.jpg", "c.jpg"])]
    s.run()
    assert s.arrived() == ["c.jpg"]
    status = s.status()
    assert (status["zustand"], status["neu"], status["uebersprungen"]) == ("fertig", 1, 2)


def test_card_with_only_older_photos_says_so(tmp_path):
    s = Setup(tmp_path, since=1_800_000_000)
    s.inserted = [make_card(tmp_path)]
    s.run()
    assert s.arrived() == [] and s.status()["zustand"] == "fehler" and "ältere" in s.status()["text"]


def test_start_date_in_config(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[karte]\nab = "2026-12-05"', encoding="utf-8")
    assert load_config(path).karte.ab == "2026-12-05"
    for bad in ('"05.12.2026"', '"2026-13-40"', "5"):
        path.write_text(f"[karte]\nab = {bad}", encoding="utf-8")
        with pytest.raises(ConfigError, match="ab"):
            load_config(path)


@pytest.mark.parametrize("platform,sources,active,expected", [
    ("win32", "", True, True), ("darwin", "", True, False), ("linux", "", True, False),
    ("darwin", "/tmp/karte", True, True), ("win32", "", False, False),
])
def test_real_drives_are_only_watched_on_windows(monkeypatch, platform, sources, active, expected):
    monkeypatch.setattr(cli.sys, "platform", platform)
    config = SimpleNamespace(karte=KarteConfig(aktiv=active, quellen=sources))
    assert cli.cards_enabled(config) is expected
