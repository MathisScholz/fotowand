import io
import os
import posixpath
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from starlette.websockets import WebSocketDisconnect

from fotowand.server import dashboard
from fotowand.server.app import WEB, create_app
from test_library import jpeg_bytes

PIN = "4711"


def write_config(path, extra=""):
    path.write_text('[anzeige]\ntitel = "Fest"\n[orte.foyer]\nlayout = "einzel"\n' + extra, encoding="utf-8")


@pytest.fixture
def setup(tmp_path):
    write_config(tmp_path / "config.toml")
    app = create_app(tmp_path / "config.toml", scan_interval=0.02, pin=PIN)
    with TestClient(app) as client:
        yield client, tmp_path


def put(root, name="a.jpg", seed=0, folder="freigegeben"):
    path = root / "data" / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(jpeg_bytes(seed, size=(600, 400)))


def until(socket, condition, tries=100):
    for _ in range(tries):
        state = socket.receive_json()
        if condition(state):
            return state
    raise AssertionError(f"Bedingung nie erfüllt, letzter Stand: {state}")


def login(client, pin=PIN):
    return client.post("/api/login", json={"pin": pin})


def act(client, aktion, **extra):
    return client.post("/api/aktion", json={"aktion": aktion, **extra})


def one_photo(client, root, **kwargs):
    put(root, **kwargs)
    with client.websocket_connect("/ws/display?ort=haupt") as socket:
        return until(socket, lambda s: s["fotos"])["fotos"][0]["id"]


def test_new_photo_reaches_connected_display(setup):
    client, root = setup
    with client.websocket_connect("/ws/display?ort=haupt") as socket:
        first = socket.receive_json()
        assert first["typ"] == "stand" and first["fotos"] == [] and first["pause"] is False
        put(root)
        [photo] = until(socket, lambda s: s["fotos"])["fotos"]
    assert (photo["w"], photo["h"]) == (600, 400) and 0 <= photo["alter"] < 30
    for kind in ("gross", "klein", "grund"):
        assert client.get(f"/bild/{photo['id']}/{kind}").headers["content-type"] == "image/jpeg"
    assert client.get(f"/bild/{photo['id']}/state").status_code == 404
    assert client.get("/bild/gibtsnicht/gross").status_code == 404


def test_places_get_their_own_settings_and_follow_config_changes(setup):
    client, root = setup
    with client.websocket_connect("/ws/display?ort=haupt") as haupt, \
            client.websocket_connect("/ws/display?ort=foyer") as foyer:
        assert haupt.receive_json()["einstellungen"]["layout"] == "hero"
        settings = foyer.receive_json()["einstellungen"]
        assert (settings["layout"], settings["titel"]) == ("einzel", "Fest")
        write_config(root / "config.toml", 'standzeit = 9\n')
        until(foyer, lambda s: s["einstellungen"]["standzeit"] == 9.0)


def test_broken_config_keeps_old_values_and_warns(setup):
    client, root = setup
    login(client)
    with client.websocket_connect("/ws/regie") as regie, client.websocket_connect("/ws/display?ort=haupt") as display:
        display.receive_json()
        (root / "config.toml").write_text("[anzeige]\nlayout = 5", encoding="utf-8")
        state = until(regie, lambda s: s["status"]["hinweise"])
        assert "layout" in state["status"]["hinweise"][0]
        write_config(root / "config.toml", 'logo = "fehlt.png"\n')
        state = until(regie, lambda s: "fehlt.png" in " ".join(s["status"]["hinweise"]))
        assert until(display, lambda s: True)["einstellungen"]["titel"] == "Fest"


def test_logo_serves_only_configured_images(setup):
    client, root = setup
    (root / "logo.png").write_bytes(b"PNG")
    assert client.get("/logo/haupt").status_code == 404
    write_config(root / "config.toml", 'logo = "logo.png"\n')
    with client.websocket_connect("/ws/display?ort=foyer") as socket:
        url = until(socket, lambda s: s["einstellungen"]["logo"])["einstellungen"]["logo"]
    assert client.get(url).content == b"PNG"
    (root / "config.toml").write_text('[anzeige]\nlogo = "config.toml"', encoding="utf-8")
    time.sleep(0.2)
    assert client.get("/logo/haupt").status_code == 404


def test_actions_need_the_pin(setup):
    client, root = setup
    assert act(client, "pause", wert=True).status_code == 401
    assert login(client, "0000").status_code == 403
    with client.websocket_connect("/ws/regie") as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4401
    response = login(client)
    cookie = response.headers["set-cookie"].lower()
    assert response.status_code == 200 and "httponly" in cookie and "samesite=strict" in cookie
    assert act(client, "pause", wert=True).status_code == 200
    assert act(client, "quatsch").status_code == 400
    assert act(client, "pause", wert="ja").status_code == 400
    assert act(client, "modus", wert="x").status_code == 400


def test_pin_guessing_is_slowed_down(setup):
    client, _ = setup
    assert [login(client, str(n)).status_code for n in range(5)] == [403] * 5
    assert login(client).status_code == 429


def test_foreign_origin_is_refused(setup):
    client, _ = setup
    login(client)
    foreign = {"origin": "http://boese.example"}
    response = client.post("/api/aktion", json={"aktion": "pause", "wert": True}, headers=foreign)
    assert response.status_code == 403
    same = {"origin": "http://testserver"}
    assert client.post("/api/aktion", json={"aktion": "pause", "wert": True}, headers=same).status_code == 200
    with client.websocket_connect("/ws/regie", headers=foreign) as socket:
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()


def test_removed_photo_disappears_everywhere(setup):
    client, root = setup
    id = one_photo(client, root)
    login(client)
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        display.receive_json()
        assert act(client, "entfernen", id=id).json() == {"ok": True}
        until(display, lambda s: s["fotos"] == [])
    assert client.get(f"/bild/{id}/gross").status_code == 404


def test_waiting_photo_is_only_visible_to_the_operator(setup):
    client, root = setup
    login(client)
    act(client, "modus", wert="halbautomatisch")
    put(root)
    with client.websocket_connect("/ws/regie") as regie:
        [photo] = until(regie, lambda s: s["wartet"])["wartet"]
        assert client.get(f"/bild/{photo['id']}/klein").status_code == 200
        cookie = client.cookies.get("regie")
        client.cookies.clear()
        assert client.get(f"/bild/{photo['id']}/klein").status_code == 404
        client.cookies.set("regie", cookie)
        with client.websocket_connect("/ws/display?ort=haupt") as display:
            assert display.receive_json()["fotos"] == []
            assert act(client, "alle_freigeben").json() == {"ok": True}
            until(display, lambda s: len(s["fotos"]) == 1)
        state = until(regie, lambda s: s["frei"])
        assert state["status"]["bilder"] == 1 and state["wartet"] == []


def test_operator_sees_displays_queue_and_rejected_count(setup):
    client, root = setup
    put(root, "weg.jpg", folder="aussortiert")
    login(client)
    with client.websocket_connect("/ws/regie") as regie:
        until(regie, lambda s: s["status"]["aussortiert"] == 1)
        with client.websocket_connect("/ws/display?ort=foyer") as display:
            display.receive_json()
            display.send_json({"warteschlange": 7})
            display.send_text("kein json")
            state = until(regie, lambda s: s["status"]["warteschlange"] == 7)
            assert state["status"]["anzeigen"] == [{"ort": "2", "name": "Display 2", "warteschlange": 7}]
        until(regie, lambda s: s["status"]["anzeigen"] == [])


def test_static_files_do_not_expose_the_program(setup):
    client, _ = setup
    for path in ("/static/../config.py", "/static/%2e%2e/config.py", "/static/..%2fserver%2fapp.py"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize("page", ["/display", "/regie"])
def test_pages_load_all_their_files(setup, page):
    client, _ = setup
    todo, seen = [page], set()
    while todo:
        url = todo.pop()
        response = client.get(url)
        assert response.status_code == 200, url
        seen.add(url)
        base = url.rsplit("/", 1)[0]
        for ref in re.findall(r'''(?:src|href)="([^"#]+)"|from\s+"([^"]+)"|url\("([^"]+)"\)''', response.text):
            link = next(part for part in ref if part)
            target = link if link.startswith("/") else posixpath.normpath(f"{base}/{link}")
            if target not in seen and not link.startswith("data:"):
                todo.append(target)
    assert len(seen) >= (9 if page == "/display" else 3)


def test_nothing_is_loaded_from_the_internet():
    allowed = ("http://www.w3.org/",)
    for path in WEB.rglob("*"):
        if path.suffix in (".html", ".css", ".js"):
            text = path.read_text(encoding="utf-8")
            for namespace in allowed:
                text = text.replace(namespace, "")
            assert "http://" not in text and "https://" not in text, path


def operator_after(client, root, condition):
    login(client)
    with client.websocket_connect("/ws/regie") as regie:
        return until(regie, condition)


def sign_of_life(root, age):
    path = root / "data/logs/filter.lebt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    os.utime(path, (time.time() - age, time.time() - age))


def test_operator_sees_a_running_filter(setup):
    client, root = setup
    sign_of_life(root, age=1)
    state = operator_after(client, root, lambda s: s["status"]["filter"] == "läuft")
    assert state["status"]["hinweise"] == []


@pytest.mark.parametrize("age", [None, 120])
def test_operator_is_warned_when_the_filter_is_not_running(setup, monkeypatch, age):
    client, root = setup
    if age:
        sign_of_life(root, age)
    state = operator_after(client, root, lambda s: True)
    assert state["status"]["filter"] == "startet" and state["status"]["hinweise"] == []
    monkeypatch.setattr("fotowand.server.app.FILTER_GRACE_S", 0)
    state = operator_after(client, root, lambda s: s["status"]["filter"] == "steht")
    assert "Filter läuft nicht" in state["status"]["hinweise"][0]


def rejected_photo(root, name="12345678_dunkel.jpg", seed=3):
    put(root, name, seed=seed, folder="aussortiert")


def post(client, path, body, **kwargs):
    return client.post(f"/api/filter/{path}", json=body, **kwargs)


def test_dashboard_needs_the_pin_and_same_origin(setup):
    client, root = setup
    rejected_photo(root)
    assert client.get("/api/filter").status_code == 401
    assert client.get("/api/aussortiert/alt-00000000000000000000/bild").status_code == 401
    for path, body in (("vorschau", {"werte": {}}), ("werte", {"werte": None}), ("zeigen", {"id": "x"})):
        assert post(client, path, body).status_code == 401
    login(client)
    for path, body in (("vorschau", {"werte": {}}), ("werte", {"werte": None}), ("zeigen", {"id": "x"})):
        assert post(client, path, body, headers={"origin": "http://boese.example"}).status_code == 403


def test_dashboard_values_are_previewed_saved_and_reset(setup):
    client, root = setup
    config = (root / "config.toml").read_bytes()
    login(client)
    info = client.get("/api/filter").json()
    assert info["aktiv"] is False and info["werte"]["min_helligkeit"] == 35
    assert set(info["voreinstellungen"]) == {"Tag", "Abend", "Bühne"} and len(info["regler"]) == 8
    assert post(client, "vorschau", {"werte": {"min_helligkeit": 5}}).status_code == 200
    assert post(client, "vorschau", {"werte": {"min_gesicht": 0.2}}).status_code == 400
    assert post(client, "werte", {"werte": {"min_helligkeit": 999}}).status_code == 400
    assert not (root / "data/filter-einstellungen.json").exists()
    assert post(client, "werte", {"werte": {"min_helligkeit": 12}}).status_code == 200
    assert client.get("/api/filter").json()["werte"]["min_helligkeit"] == 12
    sign_of_life(root, age=1)
    with client.websocket_connect("/ws/regie") as regie:
        state = until(regie, lambda s: s["status"]["hinweise"])
        assert "aus der Regie" in state["status"]["hinweise"][0]
    assert post(client, "werte", {"werte": None}).status_code == 200
    assert client.get("/api/filter").json()["aktiv"] is False
    assert (root / "config.toml").read_bytes() == config


def test_dashboard_values_outside_the_slider_widen_it(setup):
    client, root = setup
    write_config(root / "config.toml", "[filter]\nmin_schaerfe = 500\n")
    time.sleep(0.2)
    login(client)
    slider = next(s for s in client.get("/api/filter").json()["regler"] if s["key"] == "min_schaerfe")
    assert slider["max"] >= 500


def test_rejected_photo_can_be_viewed_and_shown(setup):
    client, root = setup
    rejected_photo(root)
    login(client)
    act(client, "modus", wert="halbautomatisch")
    [photo] = post(client, "vorschau", {"werte": {}}).json()["bilder"]
    picture = client.get(f"/api/aussortiert/{photo['id']}/bild")
    assert picture.status_code == 200 and picture.headers["content-type"] == "image/jpeg"
    assert client.get("/api/aussortiert/..%2F..%2Fconfig/bild").status_code == 404
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        assert post(client, "zeigen", {"id": photo["id"]}).json() == {"ok": True, "meldung": ""}
        until(display, lambda s: len(s["fotos"]) == 1)
    again = post(client, "zeigen", {"id": photo["id"]}).json()
    assert again["ok"] is False and again["meldung"]
    assert post(client, "vorschau", {"werte": {}}).json()["bilder"] == []


def test_showing_a_broken_photo_explains_why_not(setup):
    client, root = setup
    path = root / "data/aussortiert/kaputt.jpg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")
    login(client)
    [photo] = post(client, "vorschau", {"werte": {}}).json()["bilder"]
    assert client.get(f"/api/aussortiert/{photo['id']}/bild").status_code == 404
    answer = post(client, "zeigen", {"id": photo["id"]}).json()
    assert answer["ok"] is False and "defekt" in answer["meldung"] and path.exists()


def test_many_previews_never_take_over_the_server(setup, monkeypatch):
    client, root = setup
    for number in range(12):
        rejected_photo(root, name=f"{number:02}.jpg", seed=number)
    login(client)
    photos = post(client, "vorschau", {"werte": {}}).json()["bilder"]
    running, peak, lock = [0], [0], threading.Lock()
    real = dashboard.load_photo

    def slow(*args):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        try:
            return real(*args)
        finally:
            with lock:
                running[0] -= 1

    monkeypatch.setattr(dashboard, "load_photo", slow)
    with ThreadPoolExecutor(12) as pool:
        codes = list(pool.map(lambda p: client.get(f"/api/aussortiert/{p['id']}/bild").status_code, photos))
    assert codes == [200] * 12
    assert peak[0] <= dashboard.THUMBS_AT_ONCE == 2


def anzeige(client, **body):
    return client.post("/api/anzeige", json=body)


def test_display_menu_changes_reach_the_display_at_once(setup):
    client, root = setup
    config = (root / "config.toml").read_bytes()
    login(client)
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        display.receive_json()
        assert anzeige(client, ort="haupt", werte={"layout": "polaroid", "titel": "Neu"}).status_code == 200
        until(display, lambda s: s["einstellungen"]["layout"] == "polaroid")
        info = client.get("/api/anzeige", params={"ort": "haupt"}).json()
        assert info["aktiv"] is True and info["werte"]["titel"] == "Neu" and {"1", "2"} <= set(info["orte"])
        assert anzeige(client, ort="haupt", werte={"layout": "x"}).status_code == 400
        assert anzeige(client, ort="haupt", werte=None).status_code == 200
        until(display, lambda s: s["einstellungen"]["titel"] == "Fest")
    assert (root / "config.toml").read_bytes() == config


def test_display_menu_presets_and_logo(setup):
    client, root = setup
    login(client)
    anzeige(client, ort="haupt", werte={"titel": "Einlass"})
    save = {"aktion": "speichern", "name": "Einlass", "ort": "haupt"}
    assert client.post("/api/anzeige/vorlage", json=save).status_code == 200
    load = {"aktion": "laden", "name": "Einlass", "ort": "foyer"}
    assert client.post("/api/anzeige/vorlage", json=load).status_code == 200
    assert client.get("/api/anzeige", params={"ort": "foyer"}).json()["werte"]["titel"] == "Einlass"
    assert client.post("/api/anzeige/vorlage", json={**load, "name": "nix"}).status_code == 400
    buffer = io.BytesIO()
    Image.new("RGB", (200, 80), "blue").save(buffer, "PNG")
    assert client.put("/api/anzeige/logo?ort=haupt", content=b"kein Bild").status_code == 400
    assert client.put("/api/anzeige/logo?ort=haupt", content=bytes(6 * 1024 * 1024)).status_code == 413
    assert client.put("/api/anzeige/logo?ort=haupt", content=buffer.getvalue()).status_code == 200
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        url = until(display, lambda s: s["einstellungen"]["logo"])["einstellungen"]["logo"]
    assert client.get(url).headers["content-type"] == "image/png"
    sign_of_life(root, age=1)
    with client.websocket_connect("/ws/regie") as regie:
        hints = until(regie, lambda s: s["status"]["hinweise"])["status"]["hinweise"]
        assert "Display 1" in hints[0] and "Display 2" in hints[0]
    assert client.delete("/api/anzeige/logo?ort=haupt").status_code == 200
    assert client.get("/logo/haupt").status_code == 404


def test_display_menu_needs_pin_and_origin(setup):
    client, _ = setup
    calls = [
        ("post", "/api/anzeige", {"json": {"ort": "haupt", "werte": None}}),
        ("post", "/api/anzeige/vorlage", {"json": {"aktion": "loeschen", "name": "a", "ort": "haupt"}}),
        ("put", "/api/anzeige/logo?ort=haupt", {"content": b"x"}),
        ("delete", "/api/anzeige/logo?ort=haupt", {}),
    ]
    assert client.get("/api/anzeige?ort=haupt").status_code == 401
    for method, url, kwargs in calls:
        assert getattr(client, method)(url, **kwargs).status_code == 401
    login(client)
    for method, url, kwargs in calls:
        response = getattr(client, method)(url, headers={"origin": "http://boese.example"}, **kwargs)
        assert response.status_code == 403


def test_show_next_reaches_displays_with_a_fresh_number(setup):
    client, root = setup
    id = one_photo(client, root)
    login(client)
    with client.websocket_connect("/ws/display?ort=haupt") as display:
        assert display.receive_json()["naechstes"] is None
        assert act(client, "naechstes", id=id).json() == {"ok": True}
        first = until(display, lambda s: s["naechstes"])["naechstes"]
        assert (first["id"], first["w"], first["h"]) == (id, 600, 400) and first["alter"] < 5
        time.sleep(0.01)
        act(client, "naechstes", id=id)
        second = until(display, lambda s: s["naechstes"]["nr"] != first["nr"])["naechstes"]
        assert second["nr"] > first["nr"]
        act(client, "entfernen", id=id)
        until(display, lambda s: s["naechstes"] is None)
    assert act(client, "naechstes", id=id).json() == {"ok": False}
