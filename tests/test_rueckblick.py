import pytest

from fotowand.config import AnzeigeConfig, ConfigError, load_config
from fotowand.server import app as app_module
from test_app import act, anzeige, login, setup  # noqa: F401
from test_ausdauer import display_state, fill_wall

STEP = app_module.REVIEW_STEP_S


def ids(client, place="1"):
    return [p["id"] for p in display_state(client, place)["fotos"]]


def at(monkeypatch, seconds):
    monkeypatch.setattr(app_module.time, "time", lambda: seconds)


def review(client, on=True, rotation=20, place="1"):
    assert anzeige(client, ort=place, werte={"rueckblick": on, "rotation": rotation}).status_code == 200


def test_review_is_off_by_default_and_must_be_true_or_false(tmp_path):
    assert AnzeigeConfig().rueckblick is False
    (tmp_path / "c.toml").write_text('[anzeige]\nrueckblick = "ja"', encoding="utf-8")
    with pytest.raises(ConfigError, match="rueckblick"):
        load_config(tmp_path / "c.toml")


def test_review_mixes_all_days_instead_of_the_newest(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    library = client.app.state.wall.library
    everything = [e.id for e in library.entries("frei")]
    assert act(client, "neuer_tag").json()["ok"]
    assert library.visible() == []  # sonst läuft nichts mehr, weil der neue Tag leer ist
    at(monkeypatch, 1_000_000.0)
    review(client)
    shown = ids(client)
    assert len(shown) == 20 and len(set(shown)) == 20 and set(shown) <= set(everything)
    assert shown != everything[-20:]
    assert display_state(client)["gesamt"] == 60


def test_review_is_stable_between_requests_and_moves_on_with_time(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    at(monkeypatch, 1_000_000.0)
    first = ids(client)
    assert ids(client) == first
    at(monkeypatch, 1_000_000.0 + 5 * STEP)
    later = ids(client)
    assert later[:-5] == first[5:] and set(later[-5:]).isdisjoint(first)


def test_every_photo_comes_up_eventually(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 45)
    review(client)
    seen = set()
    for step in range(45):
        at(monkeypatch, 2_000_000.0 + step * STEP)
        seen |= set(ids(client))
    assert seen == {e.id for e in client.app.state.wall.library.entries("frei")}


def test_small_wall_shows_each_photo_once(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 12)
    review(client, rotation=20)
    at(monkeypatch, 3_000_000.0 + 7 * STEP)
    shown = ids(client)
    assert len(shown) == 12 == len(set(shown))


def test_nothing_in_the_review_counts_as_new(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 30)
    review(client)
    at(monkeypatch, 4_000_000.0)
    assert all(p["alter"] >= 3600 for p in display_state(client)["fotos"])


def test_review_is_per_display(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client, place="1")
    at(monkeypatch, 5_000_000.0)
    newest = [e.id for e in client.app.state.wall.library.entries("frei")][-60:]
    assert ids(client, "2") == newest[-200:]  # Display 2 zeigt weiter die neuesten
    assert len(ids(client, "1")) == 20


def test_review_off_again_shows_the_newest(setup):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    review(client, on=False)
    newest = [e.id for e in client.app.state.wall.library.entries("frei")][-20:]
    assert ids(client) == newest


def test_regie_offers_the_switch():
    from fotowand.server.display_settings import KEYS
    from fotowand.server.app import WEB

    assert "rueckblick" in KEYS
    assert 'name="rueckblick"' in (WEB / "regie" / "index.html").read_text(encoding="utf-8")


# --- Befunde der Prüfung ---

def state(client, place="1"):
    return display_state(client, place)


def test_a_new_photo_does_not_make_the_window_jump(setup, monkeypatch):
    from test_library import put

    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    at(monkeypatch, 6_000_000.0)
    before = ids(client)
    put(root / "data", "zzz.jpg", seed=99, size=(120, 80))
    with client.websocket_connect("/ws/display") as display:
        from test_app import until

        until(display, lambda s: s["gesamt"] == 61, tries=400)
    after = ids(client)
    assert len(set(before) & set(after)) >= 19


def test_a_removed_photo_leaves_the_window_without_a_jump(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    at(monkeypatch, 7_000_000.0)
    before = ids(client)
    assert act(client, "entfernen", id=before[3]).json()["ok"]
    after = ids(client)
    assert before[3] not in after and len(set(before) & set(after)) >= 19


def test_photos_that_left_the_window_are_reported_as_trailing(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    at(monkeypatch, 8_000_000.0)
    first = state(client)
    assert len(first["nachlauf"]) == 40 and not set(first["nachlauf"]) & {p["id"] for p in first["fotos"]}
    at(monkeypatch, 8_000_000.0 + 5 * STEP)
    later = state(client)
    # das zuletzt herausgerutschte Foto steht hinten
    assert later["nachlauf"] == first["nachlauf"][5:] + [p["id"] for p in first["fotos"][:5]]
    assert not set(later["nachlauf"]) & {p["id"] for p in later["fotos"]}


def test_a_removed_photo_is_not_trailing(setup, monkeypatch):
    client, root = setup
    login(client)
    fill_wall(client, root, 60)
    review(client)
    at(monkeypatch, 9_000_000.0)
    first = ids(client)
    at(monkeypatch, 9_000_000.0 + 5 * STEP)
    assert first[1] in state(client)["nachlauf"]
    assert act(client, "entfernen", id=first[1]).json()["ok"]
    now = state(client)
    assert first[1] not in now["nachlauf"] and first[1] not in [p["id"] for p in now["fotos"]]


def test_trailing_is_empty_without_the_review(setup):
    client, root = setup
    login(client)
    fill_wall(client, root, 30)
    assert state(client)["nachlauf"] == []
