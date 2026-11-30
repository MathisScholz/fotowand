import tomllib
from dataclasses import fields
from pathlib import Path

import pytest

from fotowand.config import ConfigError, FilterConfig, load_filter_config

ROOT = Path(__file__).parent.parent


def test_defaults_when_section_missing(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("", encoding="utf-8")
    assert load_filter_config(p) == FilterConfig()


@pytest.mark.parametrize("body,word", [
    ("[filter]\nmin_scharfe = 1", "min_scharfe"),
    ('[filter]\nmin_schaerfe = "hoch"', "min_schaerfe"),
    ("[filter]\nmin_punktzahl = true", "min_punktzahl"),
    ("[filter]\nanalyse_kante = 2.5", "analyse_kante"),
    ('[filter]\nvariante = "x"', "variante"),
    ("filter = 3", "filter"),
    ("[fliter]\nmin_schaerfe = 80", "fliter"),
    ("min_schaerfe = 80\n[filter]", "min_schaerfe"),
    ("[filter]\nanalyse_kante = 0", "analyse_kante"),
    ("[filter]\nanalyse_kante = -5", "analyse_kante"),
    ("[filter]\nmin_gesicht = 4", "min_gesicht"),
    ("[filter]\nmax_blinzeln = 1.5", "max_blinzeln"),
    ("[filter]\nmax_anteil_dunkel = -0.1", "max_anteil_dunkel"),
    ("[filter]\nmin_helligkeit = 300", "min_helligkeit"),
    ("[filter]\nmin_punktzahl = 101", "min_punktzahl"),
    ("[filter]\nmin_schaerfe_gesicht = -1", "min_schaerfe_gesicht"),
    ("[filter]\nserien_abstand = 65", "serien_abstand"),
    ("[filter]\nserien_fenster_s = -1", "serien_fenster_s"),
    ("[filter]\ngewicht_augen = -1", "gewicht_augen"),
    ("[filter]\nmin_schaerfe = nan", "min_schaerfe"),
    ("[filter\n", "config"),
])
def test_bad_config_names_problem(tmp_path, body, word):
    p = tmp_path / "config.toml"
    p.write_text(body, encoding="utf-8")
    with pytest.raises(ConfigError, match=word):
        load_filter_config(p)


def test_integer_is_accepted_for_decimal_value(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text("[filter]\nmin_schaerfe = 80", encoding="utf-8")
    assert load_filter_config(p).min_schaerfe == 80.0


def test_missing_file_is_reported(tmp_path):
    with pytest.raises(ConfigError, match="fehlt.toml"):
        load_filter_config(tmp_path / "fehlt.toml")


def test_repo_config_loads_and_lists_every_key():
    # Werte dürfen vom Standard abweichen: config.toml wird beim Einstellen geändert.
    load_filter_config(ROOT / "config.toml")
    section = tomllib.loads((ROOT / "config.toml").read_text(encoding="utf-8"))["filter"]
    assert set(section) == {field.name for field in fields(FilterConfig)}
