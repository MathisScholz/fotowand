import asyncio
import bisect
import hashlib
import json
import logging
import secrets
import shutil
import sys
import threading
import time
from collections import deque
from contextlib import asynccontextmanager, suppress
from dataclasses import asdict
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import anyio
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from fotowand.config import MODI, STANDARD_ORT, ConfigError, data_folder, load_config, ort_id, ort_name
from fotowand.filter import tuning
from fotowand.filter.photo import scan_photos
from fotowand.server.dashboard import add_dashboard
from fotowand.server.display_routes import add_display_routes
from fotowand.server.display_settings import DisplaySettings
from fotowand.server.einlieferung import Deliveries, add_delivery_routes
from fotowand.server import hub
from fotowand.server.hub import Client, Hub
from fotowand.server.library import KINDS, Library

WEB = Path(__file__).resolve().parent.parent / "web"
COOKIE = "regie"
WISH_SECONDS = 60
KEPT_WISHES = 5
COUNT_EVERY_S = 3.0  # Aussortierte zählen: bei tausenden nicht bei jedem Durchlauf
QUIET_AGE = 3600.0  # so alt meldet der Stand nachträglich gezeigte Fotos
HEARTBEAT = 5.0
REVIEW_STEP_S = 6.0  # im Rückblick rückt das Fenster alle so viele Sekunden um ein Foto weiter
REVIEW_TRAIL = 100  # so viele herausgerutschte Fotos bleiben auf der Anzeige noch im Umlauf (rund 10 Minuten)
SEND_TIMEOUT = 10.0
FILTER_SILENCE_S = 15.0
CARD_SILENCE_S = 15.0
LOW_SPACE = 10 * 10**9
FILTER_GRACE_S = 20.0  # so lange darf der Filter nach dem Start brauchen
log = logging.getLogger("fotowand.server")


class Login(BaseModel):
    pin: str


class Action(BaseModel):
    aktion: str
    id: str | None = None
    wert: Any = None


def _same_origin(headers) -> bool:
    origin = headers.get("origin")
    return origin is None or urlsplit(origin).netloc == headers.get("host")


class Wall:
    """Alles, was die Anfragen gemeinsam brauchen."""

    def __init__(self, config_path: Path, data_dir: Path | None, pin: str | None):
        self.config_path = config_path.resolve()
        self.config = load_config(self.config_path)
        self.config_signature = self._signature()
        self.config_error = ""
        self.data = data_dir or data_folder(self.config_path, self.config)
        self.library = Library(self.data, self.config.server.modus)
        # Vorschaubilder entstehen bei Bedarf neu; so sammelt sich nichts an
        shutil.rmtree(self.data / "cache" / "aussortiert", ignore_errors=True)
        self.display = DisplaySettings(self.data)
        self.deliveries = Deliveries(self.data)
        self.recheck: dict | None = None  # Stand von "Aussortierte neu prüfen"
        self.wish: dict | None = None  # "Als Nächstes" aus der Regie
        self.rejected = self.data / "aussortiert"
        self.rejected_count = 0
        self.counted_at = 0.0
        self.reviews: dict[str, dict] = {}  # Rückblick je Display: Startpunkt in der Zufallsreihenfolge
        self.review_lock = threading.Lock()
        self.wishes: deque[str] = deque(maxlen=KEPT_WISHES)
        self.pin = pin or self.config.server.pin or f"{secrets.randbelow(1_000_000):06d}"
        self.started = time.monotonic()
        self.hub = Hub()
        self.sessions: set[str] = set()
        self.failures: dict[str, tuple[int, float]] = {}

    def _signature(self):
        try:
            stat = self.config_path.stat()
        except OSError:
            return None
        return stat.st_size, stat.st_mtime_ns

    def reload_config(self) -> bool:
        signature = self._signature()
        if signature == self.config_signature:
            return False
        self.config_signature = signature
        try:
            self.config, self.config_error = load_config(self.config_path), ""
        except ConfigError as error:
            self.config_error = f"{error} (die bisherigen Einstellungen gelten weiter)"
        return True

    def tick(self) -> bool:
        changed = self.library.scan()
        if time.monotonic() - self.counted_at >= COUNT_EVERY_S:
            self.counted_at = time.monotonic()
            changed |= self.count_rejected()
        return changed

    def count_rejected(self) -> bool:
        since = self.library.day_start
        count = len(tuning.rejected_photos(self.data, since)) if since else len(scan_photos(self.rejected))
        changed = count != self.rejected_count
        self.rejected_count = count
        return changed

    def filter_state(self) -> str:
        try:
            age = time.time() - (self.data / "logs" / "filter.lebt").stat().st_mtime
        except OSError:
            age = None
        if age is not None and age < FILTER_SILENCE_S:
            return "läuft"
        return "startet" if time.monotonic() - self.started < FILTER_GRACE_S else "steht"

    def anzeige(self, place: str):
        return self.display.effective(self.config, place)

    def card_state(self) -> dict:
        path = self.data / "logs" / "karte.json"
        try:
            if time.time() - path.stat().st_mtime > CARD_SILENCE_S:
                return {"zustand": "steht"}
            status = json.loads(path.read_text(encoding="utf-8"))
            return status if isinstance(status, dict) else {"zustand": "steht"}
        except (OSError, ValueError):
            return {"zustand": "steht"}

    def card_hints(self) -> list[str]:
        hints = []
        ran = (self.data / "logs" / "karte.json").exists()
        watched = self.config.karte.aktiv and (sys.platform == "win32" or self.config.karte.quellen)
        if watched and ran and self.card_state()["zustand"] == "steht":
            hints.append(
                "Der Kartenteil läuft nicht: Eingesteckte Karten werden nicht kopiert. "
                "Details in data/logs/karte.log."
            )
        try:
            free = shutil.disk_usage(self.data).free
        except OSError:
            return hints
        if free < LOW_SPACE:
            hints.append(f"Wenig Speicherplatz auf dem Laptop: noch {free / 1e9:.0f} GB.")
        return hints

    def logo_url(self, place: str) -> str:
        return self.display.logo_url(self.config, self.config_path.parent, place)

    def logo(self, place: str) -> Path | None:
        return self.display.logo(self.config, self.config_path.parent, place)

    def show_next(self, id: str) -> bool:
        entry = self.library.get(id)
        if entry is None or entry.status != "frei":
            return False
        # fortlaufend, auch über Server-Neustarts: daran erkennt die Anzeige einen neuen Wunsch
        number = max(int(time.time() * 1000), (self.wish or {}).get("nr", 0) + 1)
        self.wish = {"id": id, "w": entry.w, "h": entry.h, "nr": number, "since": time.monotonic()}
        if id in self.wishes:
            self.wishes.remove(id)
        self.wishes.append(id)
        return True

    def change_day(self, undo: bool = False) -> bool:
        done = self.library.undo_new_day() if undo else (self.library.new_day() or True)
        if done:
            self.wishes.clear()
            self.wish = None
            self.counted_at = 0.0  # zählt beim nächsten Durchlauf, nicht in der Anfrage
        return done

    def _wish_state(self) -> dict | None:
        if not self.wish:
            return None
        age = time.monotonic() - self.wish["since"]
        entry = self.library.get(self.wish["id"])
        if age > WISH_SECONDS or entry is None or entry.status != "frei":
            return None
        return {**{k: self.wish[k] for k in ("id", "w", "h", "nr")}, "alter": round(age, 1)}

    def _photo(self, entry, review: bool = False) -> dict:
        age = max(0.0, time.time() - entry.released)
        if entry.quiet or review:
            age = max(age, QUIET_AGE)
        return {"id": entry.id, "w": entry.w, "h": entry.h, "alter": round(age, 1)}

    def _review(self, place: str, size: int) -> tuple[list, list, list]:
        """Rückblick: alle freigegebenen Fotos aller Tage in fester Zufallsreihenfolge, davon ein wanderndes Fenster.

        Der Startpunkt hängt an einem Foto der Reihenfolge, nicht an einer Zahl: Kommt ein Foto dazu oder fällt eines
        weg, rückt das Fenster höchstens um ein Foto, statt an eine ganz andere Stelle zu springen.
        """
        pool = sorted(
            ((hashlib.sha1(f"{place}/{entry.id}".encode()).digest(), entry) for entry in self.library.entries("frei")),
            key=lambda item: item[0],
        )
        if not pool:
            return [], [], []
        keys = [key for key, _ in pool]
        now = time.time()
        with self.review_lock:
            state = self.reviews.setdefault(place, {"key": b"", "time": now, "carry": 0.0})
            steps = state["carry"] + max(0.0, now - state["time"]) / REVIEW_STEP_S
            advance = int(steps)
            position = (bisect.bisect_left(keys, state["key"]) + advance) % len(pool)
            state.update(key=keys[position], time=now, carry=steps - advance)
        entries = [entry for _, entry in pool]
        shown = min(size, len(entries))
        window = [entries[(position + i) % len(entries)] for i in range(shown)]
        trail = min(REVIEW_TRAIL, len(entries) - shown)
        # Reihenfolge: das zuletzt herausgerutschte Foto steht hinten
        gone = [entries[(position - trail + i) % len(entries)] for i in range(trail)]
        return entries, window, gone

    def display_state(self, place: str) -> dict:
        settings = asdict(self.anzeige(place))
        if settings["rueckblick"]:
            visible, window, trailing = self._review(place, settings["rotation"])
        else:
            visible = self.library.visible()
            window, trailing = visible[-settings["rotation"]:], []
        # Ausdrücklich gewünschte Fotos bleiben verfügbar, auch wenn sie nicht mehr rotieren
        inside = {entry.id for entry in window}
        wished = [self.library.get(id) for id in list(self.wishes) if id not in inside]
        wished = [entry for entry in wished if entry and entry.status == "frei"]
        settings["logo"] = self.logo_url(place)
        return {
            "typ": "stand",
            "fotos": [self._photo(entry, settings["rueckblick"]) for entry in [*wished, *window]],
            "gesamt": len(visible),
            # Fotos, die im Rückblick gerade aus dem Fenster gerutscht sind: noch nicht von der Anzeige vergessen
            "nachlauf": [entry.id for entry in trailing],
            "pause": self.library.paused,
            "nur_logo": self.library.logo_only,
            "einstellungen": settings,
            "naechstes": self._wish_state(),
        }

    def operator_state(self, limit: int = 0) -> dict:
        visible = self.library.visible()
        shown = visible[::-1][: limit or hub.PAGE]
        waiting = self.library.entries("wartet")
        displays = self.hub.displays()
        filter_state = self.filter_state()
        hints = []
        if filter_state == "steht":
            hints.append(
                "Der Filter läuft nicht: Neue Fotos aus „eingang“ werden nicht verarbeitet. "
                "Details in data/logs/filter.log."
            )
        _, tuned, tuning_error = tuning.effective(self.config.filter, self.data)
        hints += self.card_hints()
        hints += self.deliveries.hints()
        hints += [text for text in (self.config_error, tuning_error, *self.library.warnings) if text]
        if tuned:
            hints.append(
                "Filterwerte aus der Regie sind aktiv. Änderungen an diesen Werten in config.toml "
                "wirken erst nach „Zurücksetzen“ im Reiter Filter."
            )
        for place in dict.fromkeys(["1", "2", *self.config.orte]):
            name = self.config.ort(place).logo
            hint = f"Logo nicht gefunden oder kein Bild: {name}"
            if self.display.is_linked(place):
                continue  # zeigt das Logo von Display 1
            if name and not self.display.has_uploaded_logo_entry(place) and not self.logo(place) and hint not in hints:
                hints.append(hint)
        linked = [ort_name(place) for place in self.display.active_places() if self.display.is_linked(place)]
        changed = [ort_name(place) for place in self.display.active_places() if not self.display.is_linked(place)]
        if linked and not self.display.error:
            hints.append(f"Mit Display 1 verbunden (gleiche Einstellungen und gleiches Logo): {', '.join(linked)}.")
        if self.display.error:
            hints.append(self.display.error)
        elif changed:
            hints.append(
                f"Anzeige-Einstellungen aus der Regie sind aktiv für: {', '.join(changed)}. "
                "Dort wirkt config.toml erst nach „Zurücksetzen“."
            )

        def brief(entry):
            return {**self._photo(entry), "name": entry.name}

        return {
            "typ": "stand",
            "modus": self.library.mode,
            "pause": self.library.paused,
            "nur_logo": self.library.logo_only,
            "wartet": [brief(e) for e in waiting[: hub.PAGE]],
            "frei": [brief(e) for e in shown],
            "tag_rueckgaengig": self.library.day_previous is not None,
            "status": {
                "filter": filter_state,
                "pruefung": self.recheck,
                "bilder": len(visible),
                "warten": len(waiting),
                "aussortiert": self.rejected_count,
                "warteschlange": max((c.queue for c in displays), default=0),
                "anzeigen": [
                    {"ort": c.place, "name": ort_name(c.place), "warteschlange": c.queue} for c in displays
                ],
                "hinweise": hints,
            },
        }


def create_app(
    config_path: Path, data_dir: Path | None = None, scan_interval: float = 0.5, pin: str | None = None
) -> FastAPI:
    wall = Wall(config_path, data_dir, pin)

    async def watch():
        while True:
            changed = False
            try:
                changed = await asyncio.to_thread(wall.tick)
                if wall.reload_config() or changed:
                    wall.hub.changed()
            except Exception:  # die Überwachung darf nie enden
                log.exception("Fehler beim Prüfen der Ordner")
            await asyncio.sleep(0.05 if changed else scan_interval)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(watch())
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.pin = wall.pin
    app.state.wall = wall

    def logged_in(cookies) -> bool:
        return cookies.get(COOKIE) in wall.sessions

    @app.middleware("http")
    async def no_stale_pages(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    app.mount("/static", StaticFiles(directory=WEB, check_dir=False), name="static")

    @app.get("/")
    @app.get("/display")
    def display_page():
        return FileResponse(WEB / "display" / "index.html")

    @app.get("/karte")
    def card_page():
        return FileResponse(WEB / "karte" / "index.html")

    @app.get("/api/karte")
    def card_status():
        # ohne Anmeldung: zeigt nur Zahlen, keine Fotos
        return wall.card_state()

    @app.get("/regie")
    def operator_page():
        return FileResponse(WEB / "regie" / "index.html")

    @app.get("/bild/{id}/{kind}")
    def picture(id: str, kind: str, request: Request):
        entry = wall.library.get(id)
        visible = entry is not None and (
            entry.status == "frei" or (entry.status == "wartet" and logged_in(request.cookies))
        )
        if not visible or kind not in KINDS or not wall.library.file(id, kind).is_file():
            raise HTTPException(404)
        return FileResponse(
            wall.library.file(id, kind), media_type="image/jpeg", headers={"Cache-Control": "no-store"}
        )

    @app.get("/logo/{place}")
    def logo(place: str):
        path = wall.logo(place)
        if path is None:
            raise HTTPException(404)
        # SVG darf als Bild angezeigt werden, aber nichts ausführen
        return FileResponse(path, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})

    @app.post("/api/login")
    def login(body: Login, request: Request, response: Response):
        host = request.client.host if request.client else ""
        count, locked_until = wall.failures.get(host, (0, 0.0))
        if time.monotonic() < locked_until:
            raise HTTPException(429, "Zu viele Versuche, bitte eine Minute warten.")
        if not secrets.compare_digest(body.pin.encode(), wall.pin.encode()):
            count += 1
            wall.failures[host] = (0, time.monotonic() + 60) if count >= 5 else (count, 0.0)
            raise HTTPException(403, "Falsche PIN.")
        wall.failures.pop(host, None)
        token = secrets.token_urlsafe(32)
        wall.sessions.add(token)
        response.set_cookie(
            COOKIE, token, httponly=True, samesite="strict", max_age=7 * 24 * 3600,
            secure=request.url.scheme == "https",
        )
        return {"ok": True}

    @app.post("/api/aktion")
    async def action(body: Action, request: Request):
        if not _same_origin(request.headers):
            raise HTTPException(403)
        if not logged_in(request.cookies):
            raise HTTPException(401)
        library, ok = wall.library, True
        if body.aktion == "freigeben" and body.id:
            ok = library.release(body.id)
        elif body.aktion == "alle_freigeben":
            ok = library.release_all() > 0
        elif body.aktion == "entfernen" and body.id:
            ok = library.remove(body.id)
        elif body.aktion == "naechstes" and body.id:
            ok = wall.show_next(body.id)
        elif body.aktion in ("neuer_tag", "tag_zurueck"):
            ok = wall.change_day(undo=body.aktion == "tag_zurueck")
        elif body.aktion == "modus" and body.wert in MODI:
            library.set_mode(body.wert)
        elif body.aktion == "pause" and isinstance(body.wert, bool):
            library.set_paused(body.wert)
        elif body.aktion == "nur_logo" and isinstance(body.wert, bool):
            library.set_logo_only(body.wert)
        else:
            raise HTTPException(400, "Unbekannte Aktion.")
        wall.hub.changed()
        return {"ok": ok}

    def require_operator(request: Request) -> None:
        if request.method != "GET" and not _same_origin(request.headers):
            raise HTTPException(403)
        if not logged_in(request.cookies):
            raise HTTPException(401)

    add_dashboard(app, wall, require_operator)
    add_display_routes(app, wall, require_operator)
    add_delivery_routes(app, wall)

    async def serve(socket: WebSocket, client: Client, state):
        wall.hub.clients.add(client)
        wall.hub.changed("regie")

        async def send():
            while True:
                client.dirty.clear()
                with anyio.fail_after(SEND_TIMEOUT):
                    await socket.send_json(state())
                # spätestens alle paar Sekunden senden: so merkt der Browser, dass die Leitung steht
                with anyio.move_on_after(HEARTBEAT):
                    await client.dirty.wait()

        async def receive():
            while True:
                message = await socket.receive_text()
                with suppress(ValueError, TypeError, KeyError, OverflowError):
                    data = json.loads(message)
                    if client.role == "regie":
                        client.limit = max(hub.PAGE, min(int(data["gezeigt"]), 100_000))
                        client.dirty.set()
                        continue
                    queue = int(data["warteschlange"])
                    if queue != client.queue:
                        client.queue = queue
                        wall.hub.changed("regie")

        try:
            async with anyio.create_task_group() as group:

                async def until_closed(job):
                    try:
                        await job()
                    except (WebSocketDisconnect, TimeoutError, RuntimeError, OSError):
                        pass  # Verbindung weg: der Browser meldet sich neu
                    except Exception:
                        log.exception("Fehler in der Verbindung")
                    group.cancel_scope.cancel()

                group.start_soon(until_closed, send)
                group.start_soon(until_closed, receive)
        finally:
            wall.hub.clients.discard(client)
            wall.hub.changed("regie")
            with suppress(Exception):
                await socket.close()

    @app.websocket("/ws/display")
    async def display_socket(socket: WebSocket, ort: str = STANDARD_ORT):
        await socket.accept()
        client = Client("anzeige", ort_id(ort[:40]))
        await serve(socket, client, lambda: wall.display_state(client.place))

    @app.websocket("/ws/regie")
    async def operator_socket(socket: WebSocket):
        await socket.accept()
        if not (_same_origin(socket.headers) and logged_in(socket.cookies)):
            await socket.close(code=4401)
            return
        client = Client("regie")
        await serve(socket, client, lambda: wall.operator_state(client.limit))

    return app
