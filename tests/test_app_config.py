import tomllib
from dataclasses import fields
from pathlib import Path

import pytest

from fotowand.config import AnzeigeConfig, AppConfig, ConfigError, ServerConfig, load_config

ROOT = Path(__file__).parent.parent


def load(tmp_path, body):
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    return load_config(path)


def test_defaults(tmp_path):
    config = load(tmp_path, "")
    assert (config.server, config.anzeige, config.orte) == (ServerConfig(), AnzeigeConfig(), {})


def test_place_inherits_from_display_section(tmp_path):
    config = load(tmp_path, '[orte.foyer]\nlayout = "einzel"\n[anzeige]\ntitel = "Fest"')
    assert (config.ort("foyer").layout, config.ort("foyer").titel) == ("einzel", "Fest")
    assert config.ort("gibtsnicht") == config.anzeige
    assert config.anzeige.layout == "hero"


@pytest.mark.parametrize("body,word", [
    ('[anzeige]\nlayout = "x"', "layout"),
    ('[anzeige]\nakzent = "rot"', "akzent"),
    ("[anzeige]\nstandzeit = 0", "standzeit"),
    ("[anzeige]\nzoomen = 1", "zoomen"),
    ("[anzeige]\nmax_gross = 0", "max_gross"),
    ("[orte.foyer]\nquatsch = 1", "foyer.*quatsch"),
    ("orte = 3", "orte"),
    ("[orte]\nfoyer = 3", "foyer"),
    ('[server]\nmodus = "x"', "modus"),
    ("[server]\nport = 0", "port"),
    ("[server]\npin = 1234", "pin"),
])
def test_bad_values_name_the_key(tmp_path, body, word):
    with pytest.raises(ConfigError, match=word):
        load(tmp_path, body)


def test_repo_config_lists_every_key():
    load_config(ROOT / "config.toml")
    data = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))
    assert set(data["server"]) == {f.name for f in fields(ServerConfig)}
    assert set(data["anzeige"]) == {f.name for f in fields(AnzeigeConfig)}
