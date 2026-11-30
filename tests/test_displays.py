import pytest

from fotowand import cli
from fotowand.config import ConfigError, load_config, ort_id, ort_name
from fotowand.server.display_settings import FILE, DisplaySettings
from test_app import login, setup, sign_of_life, until  # noqa: F401


@pytest.mark.parametrize("given,expected", [
    ("1", "1"), ("2", "2"), ("", "1"), ("haupt", "1"), ("foyer", "2"), ("Display 1", "1"), ("Display 2", "2"),
    ("Saal", "Saal"),
])
def test_old_and_new_names_point_to_the_same_display(given, expected):
    assert ort_id(given) == expected


def test_labels():
    assert [ort_name("1"), ort_name("2"), ort_name("Saal")] == ["Display 1", "Display 2", "Saal"]


@pytest.mark.parametrize("section", ["2", "foyer", '"Display 2"'])
def test_config_sections_for_display_two(tmp_path, section):
    path = tmp_path / "config.toml"
    path.write_text(f'[orte.{section}]\nlayout = "einzel"\n', encoding="utf-8")
    config = load_config(path)
    assert config.ort("2").layout == "einzel" and config.ort("foyer").layout == "einzel"
    assert config.ort("1").layout == "hero" and list(config.orte) == ["2"]


def test_same_display_configured_twice_is_reported(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[orte.2]\nlayout = "einzel"\n[orte.foyer]\nlayout = "hero"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="foyer"):
        load_config(path)


def test_saved_settings_from_before_still_apply(tmp_path):
    (tmp_path / FILE).write_text(
        '{"orte": {"haupt": {"layout": "diashow"}, "foyer": {"titel": "alt"}}, "vorlagen": {}}', encoding="utf-8"
    )
    path = tmp_path / "config.toml"
    path.write_text("", encoding="utf-8")
    settings, config = DisplaySettings(tmp_path), load_config(path)
    assert settings.effective(config, "1").layout == "diashow"
    assert settings.effective(config, "2").titel == "alt"
    settings.set_place("1", {"titel": "neu"})
    assert settings.active_places() == ["1", "2"]
    assert settings.effective(config, "haupt").layout == "diashow"


def test_control_page_shows_display_one_and_two(setup):
    client, root = setup
    login(client)
    sign_of_life(root, age=1)
    info = client.get("/api/anzeige").json()
    assert info["ort"] == "1" and info["orte"] == ["1", "2"]
    assert info["namen"] == {"1": "Display 1", "2": "Display 2"}
    old = client.get("/api/anzeige", params={"ort": "foyer"}).json()
    assert old["ort"] == "2" and old["orte"] == ["1", "2"]
    with client.websocket_connect("/ws/regie") as regie, client.websocket_connect("/ws/display") as first, \
            client.websocket_connect("/ws/display?ort=foyer") as second:
        first.receive_json()
        second.receive_json()
        state = until(regie, lambda s: len(s["status"]["anzeigen"]) == 2)
        assert [a["name"] for a in state["status"]["anzeigen"]] == ["Display 1", "Display 2"]
    client.post("/api/anzeige", json={"ort": "2", "werte": {"titel": "x"}})
    with client.websocket_connect("/ws/regie") as regie:
        hints = until(regie, lambda s: s["status"]["hinweise"])["status"]["hinweise"]
        assert "Display 2" in hints[0]


def test_start_window_names_the_displays(monkeypatch, capsys):
    monkeypatch.setattr(cli, "lan_addresses", lambda: [("en0", "192.0.2.5")])
    cli._print_addresses(8000)
    text = capsys.readouterr().out
    assert "Display 1: http://192.0.2.5:8000/display\n" in text
    assert "Display 2: http://192.0.2.5:8000/display?ort=2" in text
    assert "http://localhost:8000/display" in text
    assert "foyer" not in text
