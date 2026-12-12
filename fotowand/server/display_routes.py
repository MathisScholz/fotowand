"""Adressen für den Reiter "Anzeige" der Regie."""

from dataclasses import asdict
from urllib.parse import quote

import anyio
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel

from fotowand.config import STANDARD_ORT, ConfigError, ort_id, ort_name
from fotowand.server.display_settings import KEYS, MAX_LOGO_BYTES


class PlaceValues(BaseModel):
    ort: str
    werte: dict | None = None


class Link(BaseModel):
    ort: str
    verbunden: bool


class Preset(BaseModel):
    aktion: str
    name: str
    ort: str


def add_display_routes(app: FastAPI, wall, require_operator) -> None:
    guard = [Depends(require_operator)]

    def apply(change) -> dict:
        try:
            change()
        except ConfigError as error:
            raise HTTPException(400, str(error)) from error
        except OSError as error:
            raise HTTPException(500, f"Speichern nicht möglich: {error}") from error
        wall.hub.changed()
        return {"ok": True}

    @app.get("/api/anzeige", dependencies=guard)
    async def current(ort: str = STANDARD_ORT):
        ort = ort_id(ort)
        settings = asdict(wall.anzeige(ort))
        logo = wall.logo(ort)
        places = {
            "1", "2", *wall.config.orte, *wall.display.active_places(),
            *(client.place for client in wall.hub.displays()),
        }
        return {
            "orte": sorted(places),
            "namen": {place: ort_name(place) for place in places},
            "ort": ort,
            "werte": {key: settings[key] for key in KEYS},
            "logo": f"/logo/{quote(ort, safe='')}?v={logo.stat().st_mtime_ns}" if logo else "",
            "aktiv": ort in wall.display.active_places(),
            "verbunden": wall.display.is_linked(ort),
            "vorlagen": wall.display.preset_names(),
            "fehler": wall.display.error,
        }

    @app.post("/api/anzeige", dependencies=guard)
    async def store(body: PlaceValues):
        if body.werte is None:
            return apply(lambda: wall.display.reset_place(body.ort))
        return apply(lambda: wall.display.set_place(body.ort, body.werte))

    @app.post("/api/anzeige/verbinden", dependencies=guard)
    async def link(body: Link):
        return apply(lambda: wall.display.set_linked(body.ort, body.verbunden))

    @app.post("/api/anzeige/vorlage", dependencies=guard)
    async def preset(body: Preset):
        actions = {
            "speichern": lambda: wall.display.save_preset(body.name, wall.anzeige(body.ort)),
            "laden": lambda: wall.display.load_preset(body.name, body.ort),
            "loeschen": lambda: wall.display.delete_preset(body.name),
        }
        if body.aktion not in actions:
            raise HTTPException(400, "Unbekannte Aktion.")
        return apply(actions[body.aktion])

    @app.put("/api/anzeige/logo", dependencies=guard)
    async def upload(request: Request, ort: str):
        content = bytearray()
        async for chunk in request.stream():
            content += chunk
            if len(content) > MAX_LOGO_BYTES:
                raise HTTPException(413, "Das Logo ist größer als 5 MB.")
        # Große Bilder zu verkleinern dauert: nebenher, damit die Anzeigen weiter ihren Stand bekommen
        try:
            await anyio.to_thread.run_sync(wall.display.set_logo, ort, bytes(content))
        except ConfigError as error:
            raise HTTPException(400, str(error)) from error
        except OSError as error:
            raise HTTPException(500, f"Speichern nicht möglich: {error}") from error
        wall.hub.changed()
        return {"ok": True}

    @app.delete("/api/anzeige/logo", dependencies=guard)
    async def remove(ort: str):
        return apply(lambda: wall.display.remove_logo(ort))
