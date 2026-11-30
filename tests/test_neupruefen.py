import json
import os
import time

import numpy as np
import pytest
from PIL import Image

from fotowand.config import FilterConfig
from fotowand.filter import tuning
from fotowand.server.library import Library
from test_library import put
from test_app import act, anzeige, login, post, setup, sign_of_life, until  # noqa: F401
from test_service import Setup

CFG = FilterConfig()
EVENING = tuning.apply_values(CFG, {"min_helligkeit": 15, "min_schaerfe": 0})


def motif(setup_, name, seed, level, taken):
    """Eigenes Zufallsmuster je Motiv, damit sich die Bild-Prüfwerte wie bei echten Fotos unterscheiden."""
    blocks = np.random.default_rng(seed).integers(0, 2, (12, 16)) * (2 * level - 16) + 8
    image = Image.fromarray(blocks.astype(np.uint8)).resize((1024, 768), Image.NEAREST)
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = taken
    path = setup_.root / "eingang" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path, "JPEG", exif=exif.tobytes(), quality=95)


def reject(root):
    """Zwei fast gleiche dunkle Bilder, ein anderes dunkles, ein Nachbar eines gezeigten, ein zu dunkles."""
    s = Setup(root)
    motif(s, "hell.jpg", 1, 120, "2026:05:01 18:00:00")
    motif(s, "nachbar.jpg", 1, 22, "2026:05:01 18:00:02")
    motif(s, "doppel1.jpg", 2, 22, "2026:05:01 19:00:00")
    motif(s, "doppel2.jpg", 2, 24, "2026:05:01 19:00:01")
    motif(s, "einzel.jpg", 3, 22, "2026:05:01 20:00:00")
    motif(s, "finster.jpg", 4, 9, "2026:05:01 21:00:00")
    s.run(seconds=60)
    return s


def names(items):
    return sorted(item.name for item in items)


def test_only_one_of_each_series_is_chosen(tmp_path):
    s = reject(tmp_path)
    assert len(s.files("freigegeben")) == 1
    plan = tuning.plan(tmp_path, EVENING)
    chosen = names(item.photo for item in plan.show)
    assert "einzel.jpg" in chosen and len([n for n in chosen if n.startswith("doppel")]) == 1
    assert "nachbar.jpg" not in chosen and "finster.jpg" not in chosen
    assert plan.duplicates == 2 and plan.unknown == 0


def test_records_keep_hash_and_time_and_old_records_still_work(tmp_path):
    reject(tmp_path)
    records = list((tmp_path / "messwerte").glob("*.json"))
    assert all({"phash", "zeit"} <= set(json.loads(r.read_text(encoding="utf-8"))) for r in records)
    for record in records:
        data = json.loads(record.read_text(encoding="utf-8"))
        del data["phash"], data["zeit"]
        record.write_text(json.dumps(data), encoding="utf-8")
    plan = tuning.plan(tmp_path, EVENING)
    assert len(plan.show) == 2 and plan.duplicates == 2


def test_second_run_shows_nothing_again(tmp_path):
    reject(tmp_path)
    for item in tuning.plan(tmp_path, EVENING).show:
        assert tuning.show(tmp_path, item, EVENING) is not None
    again = tuning.plan(tmp_path, EVENING)
    assert again.show == [] and again.duplicates == 0
    reasons = {p.name: p.reasons for p in tuning.rejected_photos(tmp_path)}
    assert reasons["nachbar.jpg"][0].startswith("Serie")
    assert any(r[0].startswith("Serie") for n, r in reasons.items() if n.startswith("doppel"))


def test_running_filter_learns_what_was_shown(tmp_path):
    s = reject(tmp_path)
    s.service.step()
    for item in tuning.plan(tmp_path, EVENING).show:
        tuning.show(tmp_path, item, EVENING)
    before = len(s.files("freigegeben"))
    s.cfg = s.service.cfg = EVENING
    motif(s, "spaet.jpg", 3, 23, "2026:05:01 20:00:03")
    s.run(seconds=60)
    assert len(s.files("freigegeben")) == before


def test_broken_candidate_is_reported_not_fatal(tmp_path):
    reject(tmp_path)
    for record in (tmp_path / "messwerte").glob("*.json"):
        data = json.loads(record.read_text(encoding="utf-8"))
        del data["phash"], data["zeit"]
        record.write_text(json.dumps(data), encoding="utf-8")
    next(p for p in (tmp_path / "aussortiert").glob("*einzel.jpg")).write_text("x", encoding="utf-8")
    plan = tuning.plan(tmp_path, EVENING)
    assert plan.failed == 1 and len(plan.show) == 1


def old_rejects(root, count=1):
    folder = root / "data/aussortiert"
    folder.mkdir(parents=True, exist_ok=True)
    for number in range(count):
        (folder / f"alt{number}.jpg").write_bytes(b"x")


def recheck(client):
    return client.post("/api/filter/neu_pruefen", json={})


def finished(client):
    with client.websocket_connect("/ws/regie") as regie:
        return until(regie, lambda s: s["status"]["pruefung"] and not s["status"]["pruefung"]["laeuft"], tries=400)


@pytest.mark.parametrize("mode,shown,waiting", [("automatisch", 2, 0), ("halbautomatisch", 0, 2)])
def test_button_uses_saved_values_and_respects_the_mode(setup, mode, shown, waiting):
    client, root = setup
    reject(root / "data")
    old_rejects(root)
    config = (root / "config.toml").read_bytes()
    login(client)
    act(client, "modus", wert=mode)
    post(client, "werte", {"werte": {"min_helligkeit": 15, "min_schaerfe": 0}})
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        display.receive_json()
        assert recheck(client).json() == {"ok": True, "meldung": ""}
        state = finished(client)
    result = state["status"]["pruefung"]
    assert (result["gezeigt"], result["doppelt"], result["fehler"]) == (2, 2, 0)
    assert "ohne Messwerte" in result["text"]
    library = client.app.state.wall.library
    quiet = [e for e in library.entries("frei") + library.entries("wartet") if e.quiet]
    assert len(quiet) == 2 and {e.status for e in quiet} == ({"frei"} if shown else {"wartet"})
    if shown:
        with client.websocket_connect("/ws/display?ort=haupt") as display:
            photos = {p["id"]: p for p in display.receive_json()["fotos"]}
        assert all(photos[e.id]["alter"] > 120 for e in quiet)
    assert (root / "config.toml").read_bytes() == config


def test_recheck_needs_login_and_origin_and_runs_once(setup, monkeypatch):
    client, root = setup
    assert recheck(client).status_code == 401
    login(client)
    assert client.post("/api/filter/neu_pruefen", json={}, headers={"origin": "http://boese.example"}).status_code == 403
    real = tuning.plan

    def slow(*args):
        time.sleep(0.5)
        return real(*args)

    monkeypatch.setattr(tuning, "plan", slow)
    assert recheck(client).json()["ok"] is True
    second = recheck(client).json()
    assert second["ok"] is False and "läuft" in second["meldung"]
    assert finished(client)["status"]["pruefung"]["gezeigt"] == 0
    assert recheck(client).json()["ok"] is True
    finished(client)


def test_failure_while_planning_ends_the_run(setup, monkeypatch):
    client, _ = setup
    login(client)

    def broken(*args):
        raise RuntimeError("kaputt")

    monkeypatch.setattr(tuning, "plan", broken)
    recheck(client)
    assert "kaputt" in finished(client)["status"]["pruefung"]["text"]


def test_old_siblings_stay_out_after_many_published_photos(tmp_path):
    reject(tmp_path)
    with (tmp_path / "serien.jsonl").open("a", encoding="utf-8") as handle:
        for number in range(700):
            handle.write(json.dumps({"phash": number, "time": 5.0 + number * 100, "name": "f"}) + "\n")
    Setup(tmp_path)  # Neustart des Filters darf nichts vergessen
    assert "nachbar.jpg" not in names(item.photo for item in tuning.plan(tmp_path, EVENING).show)


@pytest.mark.parametrize("mode", ["automatisch", "halbautomatisch"])
def test_rechecked_photos_do_not_push_live_photos_away(tmp_path, mode):
    clock = iter(range(2_000_000_000, 2_000_001_000)).__next__
    library = Library(tmp_path, mode, clock=clock)
    for number in range(3):
        put(tmp_path, f"live{number}.jpg", seed=number, size=(300, 200))
    library.scan()
    library.scan()
    library.release_all()
    old = put(tmp_path, "alt.jpg", seed=9, size=(300, 200))
    os.utime(old, (1_000_000_000, 1_000_000_000))  # Aufnahmezeit, wie sie die Ausgabe trägt
    assert library.add_quiet(old) is True
    library.release_all()
    order = [e.name for e in library.entries("frei")]
    assert order[0] == "alt.jpg" and len(order) == 4


def test_future_camera_clock_does_not_put_it_in_front_of_everything(tmp_path):
    library = Library(tmp_path, "automatisch", clock=lambda: 2_000_000_000)
    path = put(tmp_path, "a.jpg", size=(300, 200))
    os.utime(path, (3_000_000_000, 3_000_000_000))
    library.add_quiet(path)
    assert library.entries("frei")[0].released == 2_000_000_000
