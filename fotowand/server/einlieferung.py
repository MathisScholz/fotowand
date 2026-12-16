"""Einlieferung: Die Einlese-Station schickt Fotos über das Netz in den Eingang.

Die Station bekommt damit nur eine Möglichkeit: JPEGs abliefern. Regie, Einstellungen und
gezeigte Fotos bleiben ihr verschlossen. Abgelieferte Fotos laufen wie jedes andere durch den Filter.
"""

import hashlib
import os
import re
import secrets
import shutil
import time
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException, Request

MAX_BYTES = 200 * 10**6  # größer ist kein Kamera-JPEG
SPACE_RESERVE = 2 * 10**9
SILENT_AFTER_S = 60.0  # so lange darf eine bekannte Station schweigen, bevor die Regie es meldet
MAX_FAILS = 5
LOCK_S = 60.0
NAME = re.compile(r"[^\w\- .()]+")


def clean_name(text: str, fallback: str, limit: int = 60) -> str:
    """Nur harmlose Zeichen, nie ein Pfad: aus "../x" wird "x"."""
    text = NAME.sub("_", text.replace("\\", "/").rsplit("/", 1)[-1]).strip(" ._")
    return text[:limit] or fallback


class Deliveries:
    """Merkt sich, was schon angekommen ist, und wann sich welche Station zuletzt gemeldet hat."""

    def __init__(self, data_dir: Path, clock=time.monotonic):
        self.data = data_dir
        self.clock = clock
        self.inbox = data_dir / "eingang"
        self.running = self.inbox / ".einlieferung"  # versteckt: der Filter sieht halbe Dateien nie
        shutil.rmtree(self.running, ignore_errors=True)
        self.memory = data_dir / "einlieferung.txt"
        try:
            self.known = set(self.memory.read_text(encoding="utf-8", errors="replace").split())
        except OSError:
            self.known = set()
        self.stations: dict[str, float] = {}  # Name -> letzte Meldung
        self.failures: dict[str, tuple[int, float]] = {}

    def seen(self, station: str) -> None:
        self.stations[station] = self.clock()

    def hints(self) -> list[str]:
        now = self.clock()
        return [
            f"Die Einlese-Station „{name}“ meldet sich seit {int((now - last) // 60) or 1} Minute(n) nicht. "
            "Fotos bleiben dort gespeichert und kommen nach, sobald sie wieder erreichbar ist."
            for name, last in sorted(self.stations.items())
            if now - last > SILENT_AFTER_S
        ]

    def check_key(self, given: str | None, expected: str, host: str) -> None:
        count, locked_until = self.failures.get(host, (0, 0.0))
        if self.clock() < locked_until:
            raise HTTPException(429, "Zu viele falsche Schlüssel, bitte eine Minute warten.")
        if not expected:
            raise HTTPException(404, "Einlieferung ist aus: [station] schluessel fehlt in config.toml.")
        if not given or not secrets.compare_digest(given.encode(), expected.encode()):
            count += 1
            self.failures[host] = (0, self.clock() + LOCK_S) if count >= MAX_FAILS else (count, 0.0)
            raise HTTPException(403, "Falscher Schlüssel.")
        self.failures.pop(host, None)

    def accept(self, temporary: Path, digest: str, station: str, name: str, mtime: float | None) -> dict:
        """Datei aus dem versteckten Ordner in den Eingang legen. Ohne await: läuft am Stück."""
        if digest in self.known:
            temporary.unlink(missing_ok=True)
            return {"ok": True, "doppelt": True}
        if mtime is not None:
            os.utime(temporary, (mtime, mtime))
        folder = self.inbox / f"Station {station} {datetime.now():%Y-%m-%d}"
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / name  # der Filter stellt beim Ablegen selbst die Prüfsumme voran
        number = 1
        while target.exists():
            number += 1
            target = folder / f"{Path(name).stem}_{number}{Path(name).suffix}"
        os.rename(temporary, target)
        self.known.add(digest)
        with self.memory.open("a", encoding="utf-8") as handle:
            handle.write(digest + "\n")
        return {"ok": True, "doppelt": False}


def add_delivery_routes(app, wall) -> None:
    deliveries: Deliveries = wall.deliveries

    def station_of(request: Request) -> str:
        host = request.client.host if request.client else ""
        deliveries.check_key(request.headers.get("x-station-schluessel"), wall.config.station.schluessel, host)
        name = clean_name(request.headers.get("x-station", ""), "Station", 40)
        deliveries.seen(name)
        return name

    @app.get("/api/einlieferung")
    def ping(request: Request):
        """Lebenszeichen der Station; prüft dabei den Schlüssel."""
        station_of(request)
        return {"ok": True}

    @app.post("/api/einlieferung")
    async def deliver(request: Request):
        station = station_of(request)
        name = clean_name(request.headers.get("x-dateiname", ""), "foto.jpg")
        if not name.lower().endswith((".jpg", ".jpeg")):
            raise HTTPException(400, "Nur JPEG-Dateien.")
        expected = (request.headers.get("x-pruefsumme") or "").lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise HTTPException(400, "Prüfsumme fehlt.")
        try:
            mtime = float(request.headers["x-aenderungszeit"])
            mtime = mtime if 0 < mtime < 4e9 else None
        except (KeyError, ValueError):
            mtime = None
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > MAX_BYTES:
            raise HTTPException(413, "Datei zu groß.")
        try:
            free = shutil.disk_usage(wall.data).free
        except OSError:
            free = 0
        if free < SPACE_RESERVE:
            raise HTTPException(507, "Der Speicher der Fotowand ist voll.")

        if expected in deliveries.known:  # schon da: nichts erneut übertragen
            return {"ok": True, "doppelt": True}
        deliveries.running.mkdir(parents=True, exist_ok=True)
        temporary = deliveries.running / f"{secrets.token_hex(8)}.tmp"
        hasher, size, head = hashlib.sha256(), 0, b""
        try:
            with temporary.open("wb") as handle:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise HTTPException(413, "Datei zu groß.")
                    if len(head) < 3:
                        head += chunk[:3]
                    hasher.update(chunk)
                    handle.write(chunk)
            if hasher.hexdigest() != expected:
                raise HTTPException(422, "Prüfsumme stimmt nicht, bitte erneut senden.")
            if not head.startswith(b"\xff\xd8\xff"):
                raise HTTPException(400, "Keine JPEG-Datei.")
            return deliveries.accept(temporary, expected, station, name, mtime)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
