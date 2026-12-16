import hashlib
import json
import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fotowand import cli
from fotowand.cards import CardImporter
from fotowand.config import ConfigError, load_config
from fotowand.filter.photo import find_photos
from fotowand.server.app import create_app
from fotowand.server.einlieferung import Deliveries, clean_name
from fotowand.station import Uploader, status_app
from test_karte import make_card
from test_library import jpeg_bytes

KEY = "geheim-geheim-geheim"


@pytest.fixture
def server(tmp_path):
    (tmp_path / "config.toml").write_text(f'[station]\nschluessel = "{KEY}"\n', encoding="utf-8")
    app = create_app(tmp_path / "config.toml", scan_interval=0.02, pin="4711")
    with TestClient(app) as client:
        yield client, tmp_path / "data"


def deliver(client, body, name="IMG_0001.JPG", key=KEY, digest=None, mtime="1700000000"):
    headers = {
        "X-Station-Schluessel": key, "X-Station": "Back Office", "X-Dateiname": name,
        "X-Pruefsumme": digest or hashlib.sha256(body).hexdigest(), "X-Aenderungszeit": mtime,
    }
    return client.post("/api/einlieferung", content=body, headers=headers)


def arrived(data: Path) -> list[Path]:
    return find_photos(data / "eingang")


def test_delivered_photo_lands_in_the_inbox_once(server):
    client, data = server
    body = jpeg_bytes(1)
    response = deliver(client, body)
    assert response.json() == {"ok": True, "doppelt": False}
    [photo] = arrived(data)
    assert photo.read_bytes() == body and photo.parent.name.startswith("Station Back Office ")
    assert photo.name == "IMG_0001.JPG" and int(photo.stat().st_mtime) == 1_700_000_000
    assert deliver(client, body).json() == {"ok": True, "doppelt": True}
    assert len(arrived(data)) == 1
    assert not list((data / "eingang" / ".einlieferung").glob("*"))


def test_delivery_needs_the_key(server):
    client, data = server
    body = jpeg_bytes(2)
    assert [deliver(client, body, key="falsch").status_code for _ in range(5)] == [403] * 5
    assert deliver(client, body).status_code == 429  # auch der richtige wartet jetzt eine Minute
    assert client.get("/api/einlieferung").status_code == 429
    assert arrived(data) == []


def test_without_key_nothing_is_accepted(tmp_path):
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    with TestClient(create_app(tmp_path / "config.toml", pin="4711")) as client:
        assert deliver(client, jpeg_bytes(3), key="").status_code == 404
        assert client.get("/api/einlieferung", headers={"X-Station-Schluessel": "x" * 20}).status_code == 404


def test_delivery_refuses_broken_or_foreign_files(server):
    client, data = server
    body = jpeg_bytes(4)
    assert deliver(client, body, digest="0" * 64).status_code == 422
    assert deliver(client, b"<script>", name="x.jpg").status_code == 400
    assert deliver(client, body, name="x.exe").status_code == 400
    assert deliver(client, body, digest="kurz").status_code == 400
    assert arrived(data) == []
    assert not list((data / "eingang" / ".einlieferung").glob("*"))


def test_file_names_never_become_paths(server):
    client, data = server
    deliver(client, jpeg_bytes(5), name="../../config.jpg")
    deliver(client, jpeg_bytes(6), name="..\\..\\b.jpg")
    names = sorted(p.name for p in arrived(data))
    assert names == ["b.jpg", "config.jpg"]
    assert all(p.is_relative_to(data / "eingang") for p in arrived(data))
    assert clean_name("/", "x") == "x" and clean_name("a/b:c*d.jpg", "x") == "b_c_d.jpg"


def test_same_name_from_two_cards_is_kept_apart(server):
    client, data = server
    deliver(client, jpeg_bytes(8))
    deliver(client, jpeg_bytes(9))
    assert sorted(p.name for p in arrived(data)) == ["IMG_0001.JPG", "IMG_0001_2.JPG"]


def test_silent_station_is_reported(tmp_path):
    now = [0.0]
    deliveries = Deliveries(tmp_path, clock=lambda: now[0])
    deliveries.seen("Back Office")
    assert deliveries.hints() == []
    now[0] = 200
    [hint] = deliveries.hints()
    assert "Back Office" in hint and "3 Minute" in hint


def test_station_key_must_be_long_and_server_an_address(tmp_path):
    config = tmp_path / "config.toml"
    config.write_text('[station]\nschluessel = "kurz"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="16 Zeichen"):
        load_config(config)
    config.write_text(f'[station]\nschluessel = "{KEY}"\nserver = "192.168.1.10"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="Adresse"):
        load_config(config)
    config.write_text(f'[station]\nschluessel = "{KEY}"\nserver = "http://192.168.1.10:8000"\n', encoding="utf-8")
    assert load_config(config).station.server == "http://192.168.1.10:8000"


# --- Übertragung an der Station ---


def put_in_buffer(station: Path, name="Karte 1/100CANON/IMG_0001.JPG", seed=0, mtime=1_700_000_000) -> Path:
    path = station / "eingang" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg_bytes(seed))
    os.utime(path, (mtime, mtime))
    return path


class FakeServer:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, method, headers, body):
        self.calls.append((method, headers, body))
        answer = self.answers.pop(0) if self.answers else (200, "{}")
        if isinstance(answer, Exception):
            raise answer
        return answer


def make_uploader(tmp_path, send, clock, quiet_s=0):
    return Uploader(tmp_path / "station", "http://fotowand:8000/", KEY, name="BO", send=send,
                    clock=clock, report=lambda text: None, quiet_s=quiet_s)


def test_uploader_sends_oldest_first_and_keeps_a_copy(tmp_path):
    now = [0.0]
    fake = FakeServer([])
    uploader = make_uploader(tmp_path, fake, lambda: now[0])
    put_in_buffer(tmp_path / "station", "Karte 1/b.jpg", seed=1, mtime=1_700_000_020)
    put_in_buffer(tmp_path / "station", "Karte 1/a.jpg", seed=2, mtime=1_700_000_010)
    assert uploader.step() and uploader.step()
    names = [headers["X-Dateiname"] for _, headers, _ in fake.calls]
    assert names == ["a.jpg", "b.jpg"]
    assert fake.calls[0][1]["X-Pruefsumme"] == hashlib.sha256(fake.calls[0][2]).hexdigest()
    assert fake.calls[0][1]["X-Station-Schluessel"] == KEY
    assert sorted(p.name for p in find_photos(tmp_path / "station" / "uebertragen")) == ["a.jpg", "b.jpg"]
    assert not (tmp_path / "station" / "eingang" / "Karte 1").exists()
    uploader.step()
    assert uploader.status["verbindung"] == "ok" and uploader.status["warten"] == 0
    assert uploader.status["uebertragen_heute"] == 2


def test_growing_file_is_not_sent_half(tmp_path):
    now = [0.0]
    fake = FakeServer([])
    uploader = make_uploader(tmp_path, fake, lambda: now[0], quiet_s=2)
    photo = put_in_buffer(tmp_path / "station")
    whole = photo.read_bytes()
    for now[0] in (0.0, 1.5, 3.0):  # wächst bei jedem Blick
        photo.write_bytes(whole[: 1000 + int(now[0] * 1000)])
        uploader.step()
    photo.write_bytes(whole)
    now[0] = 4.5
    uploader.step()
    assert not [call for call in fake.calls if call[0] == "POST"] and uploader.status["warten"] == 1
    now[0] = 6.5
    uploader.step()
    assert fake.calls[-1][0] == "POST" and fake.calls[-1][2] == whole


def test_uploader_keeps_photos_while_the_wall_is_away(tmp_path):
    now = [0.0]
    fake = FakeServer([OSError("Netz weg"), (500, '{"detail": "kaputt"}')])
    uploader = make_uploader(tmp_path, fake, lambda: now[0])
    photo = put_in_buffer(tmp_path / "station")
    assert not uploader.step()
    assert uploader.status["verbindung"] == "fehlt" and photo.exists()
    uploader.step()
    assert len(fake.calls) == 1  # wartet erst
    now[0] = 3
    uploader.step()
    assert uploader.status["verbindung"] == "fehler" and "kaputt" in uploader.status["fehler"] and photo.exists()
    now[0] = 9
    uploader.step()
    assert not photo.exists() and uploader.status["verbindung"] == "ok"


def test_uploader_reports_a_wrong_key_and_sets_aside_refused_files(tmp_path):
    now = [0.0]
    fake = FakeServer([(403, '{"detail": "Falscher Schlüssel."}'), (400, '{"detail": "Keine JPEG-Datei."}')])
    uploader = make_uploader(tmp_path, fake, lambda: now[0])
    photo = put_in_buffer(tmp_path / "station")
    uploader.step()
    assert uploader.status["verbindung"] == "schluessel" and photo.exists()
    now[0] = 5
    uploader.step()
    assert not photo.exists()
    assert [p.name for p in find_photos(tmp_path / "station" / "abgelehnt")] == ["IMG_0001.JPG"]


def test_station_and_wall_work_together(server, tmp_path):
    client, data = server

    def send(method, headers, body):
        response = client.request(method, "/api/einlieferung", content=body, headers=headers)
        return response.status_code, response.text

    uploader = make_uploader(tmp_path, send, time.monotonic)
    put_in_buffer(tmp_path / "station", seed=7)
    put_in_buffer(tmp_path / "station", "Karte 2/IMG_0001.JPG", seed=7)  # dieselbe Datei noch einmal
    while uploader.step():
        pass
    [photo] = arrived(data)
    assert photo.read_bytes() == jpeg_bytes(7)
    assert len(find_photos(tmp_path / "station" / "uebertragen")) == 2
    uploader.pinged = -100
    uploader.step()
    assert uploader.status["verbindung"] == "ok"
    assert "BO" in client.app.state.wall.deliveries.stations


def test_status_page_of_the_station_shows_card_and_transfer(tmp_path):
    station = tmp_path / "station"
    (station / "logs").mkdir(parents=True)
    (station / "logs" / "karte.json").write_text(json.dumps({"zustand": "fertig", "ausgeworfen": True}))
    with TestClient(status_app(station)) as client:
        state = client.get("/api/karte").json()
        assert state["zustand"] == "fertig" and state["uebertragung"] == {"verbindung": "steht"}
        (station / "logs" / "uebertragung.json").write_text(json.dumps({"verbindung": "ok", "warten": 3}))
        assert client.get("/api/karte").json()["uebertragung"]["warten"] == 3
        assert "karte.js" in client.get("/karte").text
        assert client.get("/static/karte/karte.js").status_code == 200
        assert client.get("/static/display/fonts/HankenGrotesk.ttf").status_code == 200
        assert client.get("/regie").status_code == 404 and client.get("/display").status_code == 404


# --- Auswerfen ---


class EjectSetup:
    def __init__(self, tmp_path, works=True):
        self.now = [0.0]
        self.inserted: list[Path] = []
        self.ejected: list[Path] = []
        self.works = works
        self.data = tmp_path / "data"
        self.importer = CardImporter(
            self.data, lambda: list(self.inserted), report=lambda text: None, eject=self.eject,
            clock=lambda: self.now[0],
        )

    def eject(self, card):
        if self.works == "kaputt":
            raise OSError("Gerät belegt")
        self.ejected.append(card)
        if self.works:
            self.inserted.remove(card)
        return self.works

    def run(self):
        for _ in range(100):
            if not self.importer.step():
                break

    def status(self):
        return json.loads((self.data / "logs" / "karte.json").read_text(encoding="utf-8"))


def test_card_is_ejected_and_done_stays_visible(tmp_path):
    s = EjectSetup(tmp_path)
    card = make_card(tmp_path)
    s.inserted.append(card)
    s.run()
    assert s.ejected == [card] and s.inserted == []
    assert s.status()["zustand"] == "fertig" and s.status()["ausgeworfen"] is True
    s.now[0] = 10
    s.run()
    assert s.status()["zustand"] == "fertig"
    s.now[0] = 30
    s.run()
    assert s.status()["zustand"] == "warten"
    s.inserted.append(card)  # dieselbe Karte noch einmal: nichts Neues, aber wieder ausgeworfen
    s.run()
    assert s.ejected == [card, card] and s.status()["neu"] == 0
    assert len(find_photos(s.data / "eingang")) == 2


def test_a_new_card_ends_the_done_screen_at_once(tmp_path):
    s = EjectSetup(tmp_path)
    s.inserted.append(make_card(tmp_path / "a"))
    s.run()
    s.inserted.append(make_card(tmp_path / "b", files=("100CANON/X.JPG",)))
    s.importer.step()
    assert s.status()["zustand"] == "kopiert" and s.status()["ausgeworfen"] is False


@pytest.mark.parametrize("works", [False, "kaputt"])
def test_failed_eject_still_lets_the_card_go(tmp_path, works):
    s = EjectSetup(tmp_path, works=works)
    card = make_card(tmp_path)
    s.inserted.append(card)
    s.run()
    assert s.status()["zustand"] == "fertig" and s.status()["ausgeworfen"] is False
    s.inserted.clear()
    s.run()
    assert s.status()["zustand"] == "warten"  # gezogen: sofort bereit für die nächste


def test_station_refuses_to_start_without_settings(tmp_path, capsys):
    (tmp_path / "config.toml").write_text("", encoding="utf-8")
    assert cli.main(["station", "--config", str(tmp_path / "config.toml")]) == 2
    assert "[station]" in capsys.readouterr().err
