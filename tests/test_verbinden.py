import json

import pytest

from fotowand.config import ConfigError, load_config
from fotowand.server.display_settings import FILE, DisplaySettings
from test_app import anzeige, login, setup  # noqa: F401
from test_display_settings import env, image  # noqa: F401


def test_linked_display_follows_display_one(env):
    settings, config, root, data = env
    settings.set_place("2", {"titel": "Eigener Titel", "layout": "einzel"})
    settings.set_place("1", {"titel": "Für alle", "rotation": 50})
    assert settings.effective(config, "2").titel == "Eigener Titel"
    settings.set_linked("2", True)
    assert settings.effective(config, "2") == settings.effective(config, "1")
    settings.set_place("1", {"layout": "polaroid"})
    assert settings.effective(config, "2").layout == "polaroid" and settings.effective(config, "2").titel == "Für alle"


def test_unlinking_brings_back_the_own_settings(env):
    settings, config, *_ = env
    settings.set_place("2", {"titel": "Eigener Titel"})
    settings.set_linked("2", True)
    settings.set_linked("2", False)
    assert settings.effective(config, "2").titel == "Eigener Titel"
    settings.reset_place("2")
    settings.set_linked("2", True)
    settings.set_linked("2", False)
    assert settings.active_places() == []  # nichts bleibt zurück


def test_logo_follows_too(env):
    settings, config, root, data = env
    settings.set_logo("1", image())
    settings.set_linked("2", True)
    assert settings.logo(config, root, "2") == settings.logo(config, root, "1")
    settings.set_linked("2", False)
    assert settings.logo(config, root, "2") == root / "haus.png"  # der Wert aus config.toml


def test_link_survives_a_restart_and_a_linked_display_can_not_be_changed(env):
    settings, config, root, data = env
    settings.set_linked("2", True)
    again = DisplaySettings(data)
    assert again.is_linked("2") and not again.is_linked("1") and "2" in again.active_places()
    for change in (
        lambda: again.set_place("2", {"titel": "x"}),
        lambda: again.set_logo("2", image()),
        lambda: again.remove_logo("2"),
    ):
        with pytest.raises(ConfigError, match="verbunden"):
            change()
    again.save_preset("Vorlage", config.anzeige)
    with pytest.raises(ConfigError, match="verbunden"):
        again.load_preset("Vorlage", "2")
    again.reset_place("2")
    assert not again.is_linked("2")


def test_display_one_can_not_be_linked_to_itself(env):
    settings, *_ = env
    for place in ("1", "haupt"):
        with pytest.raises(ConfigError, match="Display 1"):
            settings.set_linked(place, True)


def test_a_broken_link_entry_falls_back_to_config(env):
    settings, config, root, data = env
    data.mkdir()
    (data / FILE).write_text(json.dumps({"orte": {"2": {"verbunden": "ja"}}, "vorlagen": {}}), encoding="utf-8")
    assert settings.effective(config, "2") == config.ort("2") and settings.error


def test_api_links_and_shows_display_one_settings(setup):
    client, root = setup
    assert client.post("/api/anzeige/verbinden", json={"ort": "2", "verbunden": True}).status_code == 401
    login(client)
    assert anzeige(client, ort="1", werte={"titel": "Gemeinsam"}).status_code == 200
    assert anzeige(client, ort="2", werte={"titel": "Nur Zwei"}).status_code == 200
    assert client.get("/api/anzeige?ort=2").json()["verbunden"] is False
    assert client.post("/api/anzeige/verbinden", json={"ort": "2", "verbunden": True}).json() == {"ok": True}
    info = client.get("/api/anzeige?ort=2").json()
    assert info["verbunden"] is True and info["werte"]["titel"] == "Gemeinsam"
    with client.websocket_connect("/ws/display?ort=2") as display:
        assert display.receive_json()["einstellungen"]["titel"] == "Gemeinsam"
    assert anzeige(client, ort="2", werte={"titel": "x"}).status_code == 400
    assert client.post("/api/anzeige/verbinden", json={"ort": "1", "verbunden": True}).status_code == 400
    assert client.post("/api/anzeige/verbinden", json={"ort": "2", "verbunden": False}).json() == {"ok": True}
    assert client.get("/api/anzeige?ort=2").json()["werte"]["titel"] == "Nur Zwei"


def test_regie_offers_the_switch():
    from fotowand.server.app import WEB

    assert "data-verbunden" in (WEB / "regie" / "index.html").read_text(encoding="utf-8")
