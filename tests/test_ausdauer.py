import json
import os
import time
from pathlib import Path

import pytest

from fotowand.config import AnzeigeConfig, ConfigError, load_config
from fotowand.filter import tuning
from fotowand.filter.photo import find_photos, scan_photos
from fotowand.server.library import Library
from test_app import act, anzeige, login, post, setup, until  # noqa: F401
from test_library import jpeg_bytes, put, scan_twice
from test_neupruefen import EVENING, reject
from test_service import Setup, photo


class Clock:
    now = 2_000_000_000.0

    def __call__(self):
        self.now += 1
        return self.now


def filled(tmp_path, count, mode="automatisch", clock=None):
    library = Library(tmp_path, mode, clock=clock or Clock())
    for number in range(count):
        put(tmp_path, f"{number:03}.jpg", seed=number, size=(120, 80))
    for _ in range(2 + count // 8):
        library.scan()
    return library


# --- schnell auch mit sehr vielen Fotos ---

def test_scan_photos_matches_find_photos_and_delivers_sizes(tmp_path):
    for name in ("b.jpg", "A/c.JPEG", "A/._x.jpg", ".h/d.jpg", "e.png", "ordner.jpg/f.jpg"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"12345")
    found = scan_photos(tmp_path)
    assert [Path(p) for p, _, _ in found] == find_photos(tmp_path)
    assert [p.relative_to(tmp_path).as_posix() for p in find_photos(tmp_path)] == ["A/c.JPEG", "b.jpg", "ordner.jpg/f.jpg"]
    assert all(size == 5 and mtime > 0 for _, size, mtime in found)
    assert scan_photos(tmp_path / "fehlt") == []


def test_known_photos_are_not_checked_over_and_over(tmp_path, monkeypatch):
    library = filled(tmp_path, 5)
    checks = []
    real = library._complete
    monkeypatch.setattr(library, "_complete", lambda id: checks.append(id) or real(id))
    for _ in range(10):
        library.scan()
    assert checks == []
    library.recheck_s = 0
    library.scan()
    assert len(checks) == 5


def test_a_portion_of_new_photos_is_saved_once(tmp_path, monkeypatch):
    library = Library(tmp_path, "automatisch")
    for number in range(8):
        put(tmp_path, f"{number}.jpg", seed=number, size=(120, 80))
    saves = []
    real = library._save
    monkeypatch.setattr(library, "_save", lambda: saves.append(1) or real())
    scan_twice(library)
    assert len(library.entries("frei")) == 8 and len(saves) == 1
    assert len(Library(tmp_path, "automatisch").entries("frei")) == 8


def test_series_memory_is_only_read_where_new(tmp_path):
    s = Setup(tmp_path)
    series = tmp_path / "serien.jsonl"
    series.write_text('{"phash": 1, "time": 1.0, "name": "a"}\n', encoding="utf-8")
    s.service.step()
    with series.open("a", encoding="utf-8") as handle:
        handle.write('{"phash": 2, "time": 2.0, "name": "b"}\n{"phash": 3, "ti')
    s.service.step()
    assert [n for _, n in s.service._published] == ["a", "b"]
    with series.open("a", encoding="utf-8") as handle:
        handle.write('me": 3.0, "name": "c"}\n')
    s.service.step()
    assert [n for _, n in s.service._published] == ["a", "b", "c"]
    series.write_text('{"phash": 9, "time": 9.0, "name": "neu"}\n', encoding="utf-8")
    s.service.step()
    assert [n for _, n in s.service._published] == ["neu"]


def test_records_are_read_once_until_they_change(tmp_path, monkeypatch):
    reject(tmp_path)
    tuning.preview(tmp_path, EVENING)
    reads = []
    real = tuning._read_record
    monkeypatch.setattr(tuning, "_read_record", lambda path: reads.append(path) or real(path))
    first = tuning.preview(tmp_path, EVENING)
    assert reads == []
    record = next((tmp_path / "messwerte").glob("*.json"))
    data = json.loads(record.read_text(encoding="utf-8"))
    data["gruende"] = ["Serie: besser ist x"]
    record.write_text(json.dumps(data), encoding="utf-8")
    second = tuning.preview(tmp_path, EVENING)
    assert len(reads) == 1 and second["kaemen_durch"] <= first["kaemen_durch"]


# --- wie viele Fotos rotieren ---

def test_rotation_setting_is_limited(tmp_path):
    assert AnzeigeConfig().rotation == 200
    for value in (19, 501, 0):
        (tmp_path / "c.toml").write_text(f"[anzeige]\nrotation = {value}", encoding="utf-8")
        with pytest.raises(ConfigError, match="rotation"):
            load_config(tmp_path / "c.toml")


def fill_wall(client, root, count):
    for number in range(count):
        put(root / "data", f"{number:03}.jpg", seed=number, size=(120, 80))
    with client.websocket_connect("/ws/display") as display:
        until(display, lambda s: s["gesamt"] == count, tries=400)


def display_state(client, place="1"):
    with client.websocket_connect(f"/ws/display?ort={place}") as display:
        return display.receive_json()


def test_display_only_gets_the_rotation_but_counts_all(setup):
    client, root = setup
    login(client)
    fill_wall(client, root, 30)
    assert len(display_state(client)["fotos"]) == 30
    assert anzeige(client, ort="1", werte={"rotation": 20}).status_code == 200
    state = display_state(client)
    assert len(state["fotos"]) == 20 and state["gesamt"] == 30
    assert len(display_state(client, "2")["fotos"]) == 30
    newest = [e.id for e in client.app.state.wall.library.entries("frei")][-20:]
    assert [p["id"] for p in state["fotos"]] == newest
    assert anzeige(client, ort="1", werte={"rotation": 5}).status_code == 400


def test_wished_photos_outside_the_rotation_stay_available(setup):
    client, root = setup
    login(client)
    fill_wall(client, root, 30)
    anzeige(client, ort="1", werte={"rotation": 20})
    oldest = [e.id for e in client.app.state.wall.library.entries("frei")][:7]
    for id in oldest:
        assert act(client, "naechstes", id=id).json()["ok"]
    state = display_state(client)
    ids = [p["id"] for p in state["fotos"]]
    assert set(oldest[-5:]) <= set(ids) and oldest[0] not in ids and len(ids) == 25
    act(client, "entfernen", id=oldest[-1])
    assert oldest[-1] not in [p["id"] for p in display_state(client)["fotos"]]


def test_operator_gets_the_newest_and_more_on_request(setup, monkeypatch):
    client, root = setup
    monkeypatch.setattr("fotowand.server.hub.PAGE", 10)
    login(client)
    fill_wall(client, root, 25)
    with client.websocket_connect("/ws/regie") as regie:
        state = until(regie, lambda s: s["frei"])
        assert len(state["frei"]) == 10 and state["status"]["bilder"] == 25
        assert state["frei"][0]["name"] == "024.jpg"
        regie.send_json({"gezeigt": 20})
        assert len(until(regie, lambda s: len(s["frei"]) > 10)["frei"]) == 20
        regie.send_json({"gezeigt": 10**9})
        assert len(until(regie, lambda s: len(s["frei"]) > 20)["frei"]) == 25


def test_long_waiting_list_is_sent_in_pieces_but_released_completely(setup, monkeypatch):
    client, root = setup
    monkeypatch.setattr("fotowand.server.hub.PAGE", 10)
    login(client)
    act(client, "modus", wert="halbautomatisch")
    for number in range(25):
        put(root / "data", f"{number:03}.jpg", seed=number, size=(120, 80))
    with client.websocket_connect("/ws/regie") as regie:
        state = until(regie, lambda s: s["status"]["warten"] == 25, tries=400)
        assert len(state["wartet"]) == 10 and state["wartet"][0]["name"] == "000.jpg"
        act(client, "alle_freigeben")
        until(regie, lambda s: s["status"]["bilder"] == 25 and s["status"]["warten"] == 0)


# --- Neuer Tag ---

def visible(library):
    return [e.name for e in library.visible()]


def test_new_day_hides_earlier_photos_and_can_be_undone(tmp_path):
    clock = Clock()
    library = filled(tmp_path, 3, clock=clock)
    library.new_day()
    assert visible(library) == [] and len(library.entries("frei")) == 3
    put(tmp_path, "neu.jpg", seed=50, size=(120, 80))
    scan_twice(library)
    assert visible(library) == ["neu.jpg"]
    restarted = Library(tmp_path, "automatisch", clock=clock)
    assert visible(restarted) == ["neu.jpg"]
    assert restarted.undo_new_day() is True and len(visible(restarted)) == 4
    assert restarted.undo_new_day() is False


def test_new_day_is_not_removal(tmp_path):
    library = filled(tmp_path, 2)
    library.new_day()
    assert not (tmp_path / "entfernt.txt").read_text().strip()
    assert all(e.status == "frei" for e in library.entries("frei"))


def test_releasing_after_new_day_always_shows_the_photo(tmp_path):
    clock = Clock()
    library = Library(tmp_path, "halbautomatisch", clock=clock)
    path = put(tmp_path, "alt.jpg", size=(120, 80))
    os.utime(path, (1_000_000_000, 1_000_000_000))
    library.add_quiet(path)
    put(tmp_path, "wartet.jpg", seed=3, size=(120, 80))
    scan_twice(library)
    library.new_day()
    library.release_all()
    assert sorted(visible(library)) == ["alt.jpg", "wartet.jpg"]
    late = put(tmp_path, "gestern.jpg", seed=4, size=(120, 80))
    os.utime(late, (1_000_000_000, 1_000_000_000))
    library.set_mode("automatisch")
    library.add_quiet(late)
    assert "gestern.jpg" in visible(library)


def test_state_file_tolerates_unknown_fields(tmp_path):
    filled(tmp_path, 1)
    state = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    state["fotos"][0]["aus_der_zukunft"] = 1
    state["tag_start"] = "kaputt"
    (tmp_path / "state.json").write_text(json.dumps(state), encoding="utf-8")
    library = Library(tmp_path, "automatisch")
    assert len(library.visible()) == 1 and library.warnings == []


def test_new_day_in_the_control_page(setup):
    client, root = setup
    assert act(client, "neuer_tag").status_code == 401
    login(client)
    fill_wall(client, root, 3)
    first = client.app.state.wall.library.entries("frei")[0].id
    assert act(client, "neuer_tag").json() == {"ok": True}
    state = display_state(client)
    assert state["fotos"] == [] and state["gesamt"] == 0
    with client.websocket_connect("/ws/regie") as regie:
        data = until(regie, lambda s: True)
        assert data["frei"] == [] and data["status"]["bilder"] == 0 and data["tag_rueckgaengig"] is True
    act(client, "naechstes", id=first)
    assert [p["id"] for p in display_state(client)["fotos"]] == [first]
    assert act(client, "tag_zurueck").json() == {"ok": True}
    assert display_state(client)["gesamt"] == 3
    assert act(client, "tag_zurueck").json() == {"ok": False}


def test_filter_tab_and_recheck_only_look_at_the_current_day(setup):
    client, root = setup
    reject(root / "data")
    login(client)
    assert post(client, "vorschau", {"werte": {}}).json()["gesamt"] == 5
    time.sleep(0.05)
    act(client, "neuer_tag")
    assert post(client, "vorschau", {"werte": {}}).json() == {
        "gesamt": 0, "kaemen_durch": 0, "ohne_messwerte": 0, "bilder": [],
    }
    with client.websocket_connect("/ws/regie") as regie:
        until(regie, lambda s: s["status"]["aussortiert"] == 0, tries=400)
    cutoff = client.app.state.wall.library.day_start
    assert tuning.plan(root / "data", EVENING, since=cutoff).show == []
    assert len(tuning.plan(root / "data", EVENING).show) == 2
    act(client, "tag_zurueck")
    assert post(client, "vorschau", {"werte": {}}).json()["gesamt"] == 5


# --- Befunde der Prüfung ---

def test_stale_folder_listing_never_sets_a_growing_file_aside(tmp_path, monkeypatch):
    # Windows: Das Verzeichnis meldet Größe und Zeit einer Datei erst, wenn sie fertig geschrieben ist
    s = Setup(tmp_path, defekt_nach_s=30)
    path = photo(s, "a.jpg")
    data = path.read_bytes()
    path.write_bytes(data[:200])
    monkeypatch.setattr(
        "fotowand.filter.service.scan_photos", lambda folder: [(str(path), 200, 1)] if path.exists() else [], raising=False
    )
    for part in range(1, 40):
        path.write_bytes(data[: 200 + part * len(data) // 50])
        s.run(seconds=2)
    assert path.exists() and s.files("aussortiert") == []
    path.write_bytes(data)
    s.run(seconds=15)
    assert len(s.files("freigegeben")) == 1


def test_new_day_leaves_counting_to_the_watcher(setup, monkeypatch):
    client, _ = setup
    wall = client.app.state.wall

    def not_here():
        raise AssertionError("darf nicht in der Anfrage zählen")

    wall.counted_at = time.monotonic()
    with monkeypatch.context() as patch:
        patch.setattr(wall, "count_rejected", not_here)
        patch.setattr(wall.library, "scan", lambda: False)
        wall.change_day()
        assert wall.counted_at == 0.0
        wall.change_day(undo=True)
        assert wall.counted_at == 0.0


def count_reads(monkeypatch):
    reads = []
    real = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", lambda self: reads.append(self.name) or real(self))
    return reads


def test_restart_does_not_read_known_photos_again(tmp_path, monkeypatch):
    filled(tmp_path, 12)
    restarted = Library(tmp_path, "automatisch")
    reads = count_reads(monkeypatch)
    scan_twice(restarted)
    scan_twice(restarted)
    assert reads == [] and len(restarted.entries("frei")) == 12
    put(tmp_path, "neu.jpg", seed=40, size=(120, 80))
    scan_twice(restarted)
    assert reads == ["neu.jpg"] and len(restarted.entries("frei")) == 13


def test_changed_file_is_read_again_after_restart(tmp_path, monkeypatch):
    filled(tmp_path, 2)
    put(tmp_path, "000.jpg", seed=77, size=(200, 100))
    restarted = Library(tmp_path, "automatisch")
    reads = count_reads(monkeypatch)
    scan_twice(restarted)
    assert reads == ["000.jpg"] and len(restarted.entries("frei")) == 3


@pytest.mark.parametrize("content", ["Müll", "[1]", '{"a.jpg": 3}', '{"000.jpg": [1, 2, 3]}'])
def test_damaged_file_index_is_ignored(tmp_path, content):
    filled(tmp_path, 2)
    (tmp_path / "dateien.json").write_text(content, encoding="utf-8")
    restarted = Library(tmp_path, "automatisch")
    scan_twice(restarted)
    scan_twice(restarted)
    assert len(restarted.entries("frei")) == 2 and restarted.warnings == []


def test_file_index_is_ignored_when_the_state_is_lost(tmp_path):
    filled(tmp_path, 3)
    for name in ("state.json", "state.json.bak"):
        (tmp_path / name).unlink()
    restarted = Library(tmp_path, "automatisch")
    scan_twice(restarted)
    assert len(restarted.entries("wartet")) == 3


def test_removed_photo_stays_removed_with_file_index(tmp_path):
    library = filled(tmp_path, 2)
    library.remove(library.entries("frei")[0].id)
    restarted = Library(tmp_path, "automatisch")
    scan_twice(restarted)
    restarted.recheck_s = 0
    restarted.scan()
    assert len(restarted.entries("frei")) == 1


def test_show_now_brings_a_photo_from_an_earlier_day_back(tmp_path):
    clock = Clock()
    library = Library(tmp_path, "automatisch", clock=clock)
    path = put(tmp_path, "a.jpg", size=(120, 80))
    scan_twice(library)
    library.new_day()
    assert library.visible() == []
    assert library.show_now(path) is True
    assert [e.name for e in library.visible()] == ["a.jpg"]
