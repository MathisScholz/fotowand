"""Prüft auf diesem Rechner die ganze Kette in einem Wegwerf-Ordner: starten, Foto filtern, anzeigen."""

import http.cookiejar
import json
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import numpy as np
import psutil
from PIL import Image
from websockets.sync.client import connect

START_TIMEOUT_S = 90
PHOTO_TIMEOUT_S = 60
PIN = "4711"


def make_photo(path: Path) -> None:
    """Ein scharfes, gut belichtetes Testbild, das der Filter annehmen muss."""
    blocks = np.random.default_rng(1).integers(0, 2, (24, 32)) * 180 + 40
    picture = Image.fromarray(blocks.astype(np.uint8)).resize((2400, 1800), Image.NEAREST)
    picture.convert("RGB").save(path, "JPEG", quality=92)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _end(process: subprocess.Popen) -> None:
    """Beendet die Fotowand samt Unterprozessen, auch unter Windows."""
    try:
        parent = psutil.Process(process.pid)
        everyone = [parent, *parent.children(recursive=True)]
    except psutil.NoSuchProcess:
        everyone = []
    for item in everyone:
        try:
            item.kill()
        except psutil.NoSuchProcess:
            pass
    psutil.wait_procs(everyone, timeout=10)
    process.wait(timeout=10)


def _until(condition, seconds: float):
    end = time.monotonic() + seconds
    while True:
        try:
            result = condition()
            if result:
                return result
        except OSError:
            pass
        if time.monotonic() > end:
            return None
        time.sleep(0.5)


def run(report=print) -> int:
    report(f"Selbsttest auf {platform.system()} {platform.release()} ({platform.machine()}), Python {platform.python_version()}")
    folder = Path(tempfile.mkdtemp(prefix="fotowand-selbsttest-"))
    port = _free_port()
    config = folder / "config.toml"
    card = folder / "Karte ö"  # eine nachgestellte Karte, nie ein echtes Laufwerk
    (card / "DCIM" / "100TEST").mkdir(parents=True)
    config.write_text(
        f'[server]\nport = {port}\npin = "{PIN}"\ndaten = "Prüfung ä"\n'
        f'[karte]\nstatusseite_oeffnen = false\nquellen = "{(folder / "eingesteckt").as_posix()}"\n',
        encoding="utf-8",
    )
    data = folder / "Prüfung ä"  # Umlaute und Leerzeichen im Pfad müssen funktionieren
    log = (folder / "start.log").open("wb")
    process = subprocess.Popen(
        [sys.executable, "-m", "fotowand", "start", "--config", str(config)], stdout=log, stderr=subprocess.STDOUT
    )
    base = f"http://127.0.0.1:{port}"
    failed = True
    try:
        if not _until(lambda: urllib.request.urlopen(f"{base}/display", timeout=2).status == 200, START_TIMEOUT_S):
            report("FEHLER: Die Fotowand ist nicht gestartet.")
            return 1
        report("OK  Fotowand gestartet")

        if not _until(lambda: (data / "logs" / "filter.lebt").exists(), START_TIMEOUT_S):
            report("FEHLER: Der Filter läuft nicht.")
            return 1
        report("OK  Filter läuft")

        make_photo(card / "DCIM" / "100TEST" / "Gäste 1.jpg")
        started = time.monotonic()
        card.rename(folder / "eingesteckt")
        status = data / "logs" / "karte.json"
        if not _until(lambda: status.exists() and '"fertig"' in status.read_text(encoding="utf-8"), PHOTO_TIMEOUT_S):
            report("FEHLER: Die Karte wurde nicht kopiert.")
            return 1
        report("OK  Karte kopiert")
        with connect(f"ws://127.0.0.1:{port}/ws/display", max_size=None) as display:
            def photos():
                return json.loads(display.recv(timeout=10))["fotos"]

            found = _until(photos, PHOTO_TIMEOUT_S)
        if not found:
            report("FEHLER: Das Foto ist nicht auf der Anzeige angekommen.")
            return 1
        picture = urllib.request.urlopen(f"{base}/bild/{found[0]['id']}/gross", timeout=10)
        if picture.status != 200:
            report("FEHLER: Das Foto lässt sich nicht abrufen.")
            return 1
        report(f"OK  Foto geprüft und auf der Anzeige nach {time.monotonic() - started:.1f} s")

        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        login = urllib.request.Request(
            f"{base}/api/login", json.dumps({"pin": PIN}).encode(), {"Content-Type": "application/json"}
        )
        opener.open(login, timeout=5)
        opener.open(f"{base}/api/filter", timeout=10)
        report("OK  Regie: Anmeldung und Filterwerte")
        report("Alles in Ordnung.")
        failed = False
        return 0
    except Exception as error:
        report(f"FEHLER: {type(error).__name__}: {error}")
        return 1
    finally:
        _end(process)
        log.close()
        if failed:
            report(f"Protokolle zum Nachsehen: {data / 'logs' / 'filter.log'}, server.log und {folder / 'start.log'}")
            for name in (folder / "start.log", data / "logs" / "filter.log", data / "logs" / "server.log"):
                if name.exists():
                    tail = name.read_text(encoding="utf-8", errors="replace")[-1500:]
                    report(f"--- {name.name} ---\n{tail}")
        else:
            shutil.rmtree(folder, ignore_errors=True)
