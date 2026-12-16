"""Einlese-Station: Karten kopieren, auswerfen und die Fotos über das Netz an die Fotowand schicken.

Auf der Station laufen weder Server noch Regie. Sie kennt nur die Adresse der Fotowand und einen
Schlüssel, der ausschließlich das Abliefern von Fotos erlaubt. Die Statusseite ist nur am Rechner
selbst erreichbar (localhost).
"""

import hashlib
import json
import os
import platform
import shutil
import time
import urllib.error
import urllib.request
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from fotowand.filter.photo import scan_photos

WEB = Path(__file__).resolve().parent / "web"
TIMEOUT_S = 60
PING_EVERY_S = 10.0
QUIET_S = 2.0  # so lange muss eine Datei unverändert sein: von Hand kopierte wachsen noch
RETRY_S = (2, 5, 10, 30)  # Pausen nach Fehlern, danach bleibt es bei der letzten
STATUS_SILENCE_S = 15.0
NEVER = (400, 413)  # diese Antworten ändern sich auch beim nächsten Versuch nicht


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Uploader:
    """Ein Aufruf von step() schickt höchstens ein Foto oder meldet sich beim Server.

    Was im Eingang der Station liegt, ist noch nicht angekommen. Nach dem Bestätigen durch den
    Server wandert es nach "uebertragen" (bleibt also als Sicherung auf der Station).
    """

    def __init__(self, data_dir: Path, server: str, key: str, name: str | None = None,
                 send=None, clock=time.monotonic, report=print, quiet_s: float = QUIET_S, context=None):
        self.data = data_dir
        self.inbox = data_dir / "eingang"
        self.sent = data_dir / "uebertragen"
        self.refused = data_dir / "abgelehnt"
        for folder in (self.inbox, self.sent, self.refused, data_dir / "logs"):
            folder.mkdir(parents=True, exist_ok=True)
        self.url = server.rstrip("/") + "/api/einlieferung"
        self.key = key
        self.name = name or platform.node().split(".")[0] or "Station"
        self.send = send or self._http
        # Direkt zur Fotowand: kein Proxy des Rechners, keine Weiterleitung an andere Adressen
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context), _NoRedirect()
        )
        self.clock = clock
        self.report = report
        self.quiet_s = quiet_s
        self.watch: dict[str, tuple[tuple[int, int], float]] = {}  # Pfad -> (Größe, Zeit), seit wann
        self.fails = 0
        self.not_before = 0.0
        self.pinged = -PING_EVERY_S
        self.status = {"verbindung": "unbekannt", "warten": 0, "fehler": "", "uebertragen_heute": 0}
        self._today = time.strftime("%Y-%m-%d")

    # --- Netz ---

    def _http(self, method: str, headers: dict, body: bytes | None) -> tuple[int, str]:
        request = urllib.request.Request(self.url, data=body, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=TIMEOUT_S) as response:
                return response.status, response.read(2000).decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, error.read(2000).decode("utf-8", "replace")

    def _headers(self) -> dict:
        return {"X-Station-Schluessel": self.key, "X-Station": self.name}

    # --- Ablauf ---

    def waiting(self) -> list[tuple[str, int, int]]:
        # älteste zuerst, damit die Reihenfolge auf der Leinwand stimmt
        return sorted(scan_photos(self.inbox), key=lambda item: (item[2], item[0]))

    def _ready(self, todo, now: float) -> list[tuple[str, int, int]]:
        """Nur Dateien, die sich eine Weile nicht verändert haben, also fertig kopiert sind."""
        watch = {}
        for path, size, mtime in todo:
            before = self.watch.get(path)
            watch[path] = before if before and before[0] == (size, mtime) else ((size, mtime), now)
        self.watch = watch
        return [item for item in todo if now - watch[item[0]][1] >= self.quiet_s]

    def step(self) -> bool:
        now = self.clock()
        todo = self.waiting()
        self.status["warten"] = len(todo)
        ready = self._ready(todo, now)
        if now < self.not_before:
            return False
        try:
            if ready:
                self._send(ready[0])
                return True
            if now - self.pinged >= PING_EVERY_S:
                self.pinged = now
                code, text = self.send("GET", self._headers(), None)
                self._answer(code, text)
        except OSError as error:  # Netz weg, Server aus, Zeitüberschreitung
            self._failed("fehlt", f"Fotowand nicht erreichbar: {getattr(error, 'reason', error)}")
        return False

    def _send(self, item) -> None:
        path, _, mtime_ns = item
        path = Path(path)
        try:
            body = path.read_bytes()
        except OSError as error:  # z. B. vom Virenscanner gehalten: später noch einmal
            self._failed(self.status["verbindung"], f"{path.name} nicht lesbar: {error}")
            return
        headers = {
            **self._headers(),
            "Content-Type": "image/jpeg",
            "X-Dateiname": path.name.encode("ascii", "replace").decode(),
            "X-Aenderungszeit": f"{mtime_ns / 1e9:.3f}",
            "X-Pruefsumme": hashlib.sha256(body).hexdigest(),
        }
        code, text = self.send("POST", headers, body)
        if code in NEVER:
            self.report(f"{path.name} abgelehnt ({code}): {text}")
            self._move(path, self.refused)
            self._answer(200, "")
            return
        if self._answer(code, text):
            self._move(path, self.sent)
            self._count()

    def _answer(self, code: int, text: str) -> bool:
        if code == 200:
            self.fails, self.not_before = 0, 0.0
            self.status.update(verbindung="ok", fehler="")
            return True
        try:
            detail = json.loads(text).get("detail", text)
        except (ValueError, AttributeError):
            detail = text
        if code in (403, 404, 429):
            self._failed("schluessel", f"Die Fotowand nimmt nichts an ({code}): {detail}")
        else:
            self._failed("fehler", f"Fehler bei der Fotowand ({code}): {detail}")
        return False

    def _failed(self, state: str, text: str) -> None:
        if text != self.status["fehler"]:
            self.report(text)
        self.status.update(verbindung=state, fehler=text)
        self.not_before = self.clock() + RETRY_S[min(self.fails, len(RETRY_S) - 1)]
        self.fails += 1

    def _move(self, path: Path, folder: Path) -> None:
        target = folder / path.relative_to(self.inbox)
        target.parent.mkdir(parents=True, exist_ok=True)
        number = 1
        while target.exists():
            number += 1
            target = target.with_name(f"{target.stem}_{number}{target.suffix}")
        os.replace(path, target)
        self._remove_empty(path.parent)

    def _remove_empty(self, folder: Path) -> None:
        while folder != self.inbox and folder.is_relative_to(self.inbox):
            try:
                folder.rmdir()
            except OSError:
                return
            folder = folder.parent

    def _count(self) -> None:
        today = time.strftime("%Y-%m-%d")
        if today != self._today:
            self._today, self.status["uebertragen_heute"] = today, 0
        self.status["uebertragen_heute"] += 1

    def write(self) -> None:
        target = self.data / "logs" / "uebertragung.json"
        try:
            temporary = target.with_name("uebertragung.json.tmp")
            temporary.write_text(json.dumps(self.status, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, target)
        except OSError:
            pass  # Windows: wird gerade gelesen, beim nächsten Schritt erneut


def _read_status(path: Path) -> dict | None:
    try:
        if time.time() - path.stat().st_mtime > STATUS_SILENCE_S:
            return None
        status = json.loads(path.read_text(encoding="utf-8"))
        return status if isinstance(status, dict) else None
    except (OSError, ValueError):
        return None


def status_app(data_dir: Path) -> FastAPI:
    """Nur die Statusseite für die Fotografen, ohne Fotos und ohne Knöpfe."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static/karte", StaticFiles(directory=WEB / "karte"), name="karte")
    app.mount("/static/display/fonts", StaticFiles(directory=WEB / "display" / "fonts"), name="schrift")

    @app.get("/")
    @app.get("/karte")
    def page():
        return FileResponse(WEB / "karte" / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/karte")
    def state():
        card = _read_status(data_dir / "logs" / "karte.json") or {"zustand": "steht"}
        transfer = _read_status(data_dir / "logs" / "uebertragung.json")
        card["uebertragung"] = transfer or {"verbindung": "steht"}
        try:
            card["frei_gb"] = round(shutil.disk_usage(data_dir).free / 1e9)
        except OSError:
            pass
        return JSONResponse(card, headers={"Cache-Control": "no-store"})

    return app
