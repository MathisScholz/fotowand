import io
import os
import socket
import subprocess
import sys
import threading

import pytest
from PIL import Image

from fotowand import cli
from fotowand.config import ConfigError, FilterConfig, load_config
from fotowand.filter import tuning
from fotowand.filter.photo import load_photo
from fotowand.locks import AlreadyRunning, hold
from fotowand.server.display_settings import DisplaySettings
from test_app import PIN, login, post, rejected_photo, setup  # noqa: F401
from test_tuning import dim_photo, rejected

CFG = FilterConfig()


def config(tmp_path, port=8799):
    path = tmp_path / "config.toml"
    path.write_text(f'[server]\nport = {port}\ndaten = "data"\n', encoding="utf-8")
    return path


# --- nur eine Fotowand je Datenordner ---

def test_lock_is_exclusive_until_released(tmp_path):
    first = hold(tmp_path, "filter")
    with pytest.raises(AlreadyRunning):
        hold(tmp_path, "filter")
    hold(tmp_path, "server").close()
    first.close()
    hold(tmp_path, "filter").close()


def test_lock_of_a_killed_process_is_free_again(tmp_path):
    code = f"from pathlib import Path; from fotowand.locks import hold; h = hold(Path({str(tmp_path)!r}), 'start'); print('ok', flush=True); input()"
    process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stdin=subprocess.PIPE, text=True)
    assert process.stdout.readline().strip() == "ok"
    with pytest.raises(AlreadyRunning):
        hold(tmp_path, "start")
    process.kill()
    process.wait()
    hold(tmp_path, "start").close()


@pytest.mark.parametrize("role", ["start", "server", "filter"])
def test_second_instance_on_the_same_data_folder_is_refused(tmp_path, capsys, role):
    path = config(tmp_path, port=free_port())
    with hold(tmp_path / "data", role):
        assert cli.main([role, "--config", str(path)]) == 2
    assert "läuft schon" in capsys.readouterr().err


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def test_port_used_only_locally_counts_as_busy(tmp_path, capsys):
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        port = blocker.getsockname()[1]
        assert cli.main(["start", "--config", str(config(tmp_path, port))]) == 2
    assert "belegt" in capsys.readouterr().err


# --- Filter ---

def test_wide_photo_is_measured_as_before(tmp_path, monkeypatch):
    # Halbes Dekodieren verschob die Schärfewerte (Median -9 %) und damit die eingestellten Grenzwerte
    path = tmp_path / "gross.jpg"
    Image.new("RGB", (6000, 4000), "gray").save(path)
    seen = []
    real = Image.Image.thumbnail
    monkeypatch.setattr(Image.Image, "thumbnail", lambda self, size, *a, **k: seen.append(self.size) or real(self, size, *a, **k))
    assert load_photo(path, 2560).image.shape == (1707, 2560, 3)
    assert seen == [(6000, 4000)]


def test_start_is_free_of_library_noise(tmp_path):
    code = (
        "from fotowand.filter.faces import FaceAnalyzer; import numpy as np; from pathlib import Path;"
        "a = FaceAnalyzer('ausschnitt', Path('models')); a.find(np.zeros((480, 640, 3), np.uint8)); a.close()"
    )
    environment = {k: v for k, v in os.environ.items() if not k.startswith(("GLOG", "TF_", "OPENCV"))}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=environment)
    assert done.returncode == 0
    output = done.stdout + done.stderr
    assert "[ WARN" not in output and "W0000" not in output, output


# --- Dashboard ---

def test_show_leaves_nothing_visible_when_the_original_cannot_be_moved(tmp_path, monkeypatch):
    rejected(tmp_path)
    photo = tuning.preview(tmp_path, CFG)["bilder"][0]
    source = tuning.find(tmp_path, photo["id"]).path

    def locked(*args):
        raise PermissionError("gesperrt")

    monkeypatch.setattr(os, "rename", locked)
    with pytest.raises(OSError):
        tuning.publish(tmp_path, photo["id"], CFG)
    assert source.exists() and list((tmp_path / "freigegeben").glob("*")) == []


def test_show_moves_the_original_back_when_the_output_fails(tmp_path, monkeypatch):
    rejected(tmp_path)
    photo = tuning.preview(tmp_path, CFG)["bilder"][0]
    source = tuning.find(tmp_path, photo["id"]).path

    def broken(*args):
        raise OSError("voll")

    monkeypatch.setattr(tuning, "write_output", broken)
    with pytest.raises(OSError):
        tuning.publish(tmp_path, photo["id"], CFG)
    assert source.exists() and list((tmp_path / "original").glob("*")) == []
    assert tuning.find(tmp_path, photo["id"]) is not None


def test_running_filter_knows_photos_shown_from_the_dashboard(tmp_path):
    setup_ = rejected(tmp_path)
    for record in (tmp_path / "messwerte").glob("*.json"):
        record.unlink()
    (tmp_path / "verarbeitet.txt").write_text("", encoding="utf-8")
    setup_.service = setup_.make()  # kennt die Prüfsummen nur noch, wenn sie neu eingetragen werden
    photo = tuning.preview(tmp_path, CFG)["bilder"][0]
    content = tuning.find(tmp_path, photo["id"]).path.read_bytes()
    tuning.publish(tmp_path, photo["id"], CFG)
    (tmp_path / "eingang/nochmal.jpg").write_bytes(content)
    setup_.run()
    assert len(setup_.files("doppelt")) == 1


def test_day_preset_uses_the_values_from_config():
    cfg = FilterConfig(min_helligkeit=22, min_schaerfe=80)
    presets = tuning.presets(cfg)
    assert presets["Tag"]["min_helligkeit"] == 22 and presets["Tag"]["min_schaerfe"] == 80
    assert presets["Abend"]["min_helligkeit"] == 15 and presets["Abend"]["min_schaerfe"] == 80
    assert presets["Bühne"]["min_helligkeit"] == 10
    for values in presets.values():
        tuning.apply_values(cfg, values)


def test_preview_cache_is_cleared(setup):
    client, root = setup
    rejected_photo(root)
    login(client)
    [photo] = post(client, "vorschau", {"werte": {}}).json()["bilder"]
    client.get(f"/api/aussortiert/{photo['id']}/bild")
    cached = root / "data/cache/aussortiert" / f"{photo['id']}.jpg"
    assert cached.exists()
    post(client, "zeigen", {"id": photo["id"]})
    assert not cached.exists()
    cached.write_bytes(b"alt")
    from fotowand.server.app import create_app

    create_app(root / "config.toml", pin=PIN)
    assert not cached.exists()


def test_message_for_a_broken_filter_file_tells_what_happens(tmp_path):
    (tmp_path / tuning.FILE).write_text("x", encoding="utf-8")
    error = tuning.effective(CFG, tmp_path)[2]
    assert "ignoriert" not in error and "Zurücksetzen" in error and "bisherigen" in error


# --- Anzeige-Einstellungen ---

def png(size=(100, 50)):
    buffer = io.BytesIO()
    Image.new("1", size).save(buffer, "PNG")
    return buffer.getvalue()


def test_places_with_dots_can_be_edited(tmp_path):
    settings = DisplaySettings(tmp_path)
    settings.set_place("Halle 2.OG (Foyer)", {"titel": "x"})
    assert settings.active_places() == ["Halle 2.OG (Foyer)"]
    for bad in ("a/b", "a\\b", "..", ".", "a\nb"):
        with pytest.raises(ConfigError):
            settings.set_place(bad, {"titel": "x"})


def test_replaced_logos_are_deleted(tmp_path):
    settings = DisplaySettings(tmp_path)
    settings.set_logo("haupt", png())
    settings.set_logo("foyer", png((60, 60)))
    settings.set_logo("haupt", png((60, 60)))
    assert len(list((tmp_path / "logos").glob("*.png"))) == 1
    settings.reset_place("haupt")
    settings.remove_logo("foyer")
    assert list((tmp_path / "logos").glob("*.png")) == []


def test_gigantic_logo_names_the_reason(tmp_path):
    with pytest.raises(ConfigError, match="Bildpunkte"):
        DisplaySettings(tmp_path).set_logo("haupt", png((20000, 20000)))


def test_logo_is_processed_outside_the_event_loop(setup, monkeypatch):
    client, _ = setup
    login(client)
    threads = []
    monkeypatch.setattr(DisplaySettings, "set_logo", lambda self, *a: threads.append(threading.current_thread().name))
    from fotowand.server.display_settings import DisplaySettings as Settings

    monkeypatch.setattr(Settings, "set_place", lambda self, *a: threads.append(threading.current_thread().name))
    client.put("/api/anzeige/logo?ort=haupt", content=b"x")
    client.post("/api/anzeige", json={"ort": "haupt", "werte": {"titel": "a"}})
    assert threads[0] != threads[1]


def test_slideshow_layout_is_allowed(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[anzeige]\nlayout = "diashow"', encoding="utf-8")
    assert load_config(path).anzeige.layout == "diashow"


def test_report_previews_stay_small(tmp_path):
    import base64

    from fotowand.filter.testrun import run_test

    Image.new("RGB", (2000, 1500), "gray").save(tmp_path / "a.jpg")

    class NoFaces:
        def find(self, image):
            return []

    [result] = run_test(tmp_path, CFG, NoFaces())
    with Image.open(io.BytesIO(base64.b64decode(result.thumb.split(",")[1]))) as thumb:
        assert max(thumb.size) == 360


@pytest.mark.skipif(sys.platform == "win32", reason="Sperre läuft unter Windows über msvcrt")
@pytest.mark.parametrize("code", ["ENOTSUP", "ENOLCK", "EINVAL"])
def test_file_system_without_locks_does_not_block_the_start(tmp_path, monkeypatch, capsys, code):
    import errno
    import fcntl

    def unsupported(*args):
        raise OSError(getattr(errno, code), "geht hier nicht")

    monkeypatch.setattr(fcntl, "flock", unsupported)
    with hold(tmp_path, "filter"), hold(tmp_path, "filter"):
        pass
    assert "Sperre" in capsys.readouterr().out


def test_unwritable_data_folder_gives_a_message(tmp_path, capsys):
    (tmp_path / "data").write_text("keine Ordner", encoding="utf-8")
    assert cli.main(["filter", "--config", str(config(tmp_path))]) == 2
    assert "data" in capsys.readouterr().err


def test_emergency_buttons_stay_on_screen():
    from html.parser import HTMLParser

    from fotowand.server.app import WEB

    inside = {}

    class Walker(HTMLParser):
        stack = []

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag in ("input", "img", "br", "meta", "link"):
                return
            fixed = "fest" in (attrs.get("class") or "").split() or any(self.stack)
            self.stack.append(fixed)
            key = attrs.get("id") or tag
            inside[key] = fixed

        def handle_endtag(self, tag):
            if self.stack:
                self.stack.pop()

    Walker().feed((WEB / "regie/index.html").read_text(encoding="utf-8"))
    assert all(inside[key] for key in ("pause", "logo", "offline", "error", "nav"))
    assert not inside["hints"] and not inside["status"]
    css = (WEB / "regie/regie.css").read_text(encoding="utf-8")
    assert ".fest{position:sticky;top:0" in css
