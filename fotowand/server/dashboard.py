"""Adressen für den Reiter "Filter" der Regie."""

import asyncio
import logging
import os
import threading
from dataclasses import asdict

import anyio
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import FileResponse
from PIL import Image
from pydantic import BaseModel

from fotowand.config import ConfigError
from fotowand.filter import tuning
from fotowand.filter.photo import BrokenPhoto, load_photo

THUMB_EDGE = 480
log = logging.getLogger("fotowand.server")
THUMBS_AT_ONCE = 2  # mehr würde der Leinwand die Rechenzeit nehmen


class Values(BaseModel):
    werte: dict | None = None


class Chosen(BaseModel):
    id: str


def add_dashboard(app: FastAPI, wall, require_operator) -> None:
    guard = [Depends(require_operator)]
    showing = asyncio.Lock()  # ein Doppeltipp zeigt das Bild nur einmal
    # Wartende Vorschaubilder belegen so keine Arbeitsplätze, die die Leinwand braucht
    thumbnails = asyncio.Semaphore(THUMBS_AT_ONCE)

    def applied(values):
        try:
            return tuning.apply_values(wall.config.filter, values)
        except ConfigError as error:
            raise HTTPException(400, str(error)) from error

    @app.get("/api/filter", dependencies=guard)
    def current():
        cfg, active, error = tuning.effective(wall.config.filter, wall.data)
        values = {key: asdict(cfg)[key] for key in tuning.KEYS}
        # Liegt ein Wert außerhalb des Reglers (aus config.toml), wächst der Regler mit
        sliders = [
            {**s, "min": min(s["min"], values[s["key"]]), "max": max(s["max"], values[s["key"]])}
            for s in tuning.SLIDERS
        ]
        return {
            "regler": sliders, "werte": values, "aktiv": active,
            "voreinstellungen": tuning.presets(wall.config.filter), "fehler": error,
        }

    @app.post("/api/filter/vorschau", dependencies=guard)
    def preview(body: Values):
        cfg = tuning.effective(wall.config.filter, wall.data)[0]
        if body.werte is not None:
            cfg = applied(body.werte)
        return tuning.preview(wall.data, cfg, since=wall.library.day_start)

    @app.post("/api/filter/werte", dependencies=guard)
    async def store(body: Values):
        if body.werte is not None:
            applied(body.werte)
        try:
            if body.werte is None:
                tuning.reset_values(wall.data)
            else:
                tuning.save_values(wall.data, body.werte)
        except OSError as error:
            raise HTTPException(500, f"Speichern nicht möglich: {error}") from error
        wall.hub.changed("regie")
        return {"ok": True}

    def publish(id: str) -> str:
        """Leer bei Erfolg, sonst eine Erklärung."""
        try:
            output = tuning.publish(wall.data, id, wall.config.filter)
        except BrokenPhoto:
            return "Die Datei ist defekt und lässt sich nicht zeigen."
        except (OSError, ValueError, OverflowError) as error:
            return f"Das hat nicht geklappt: {error}"
        if output is None:
            return "Das Bild ist nicht mehr da."
        if not wall.library.show_now(output):
            return "Das Bild wurde früher entfernt oder kann nicht angezeigt werden."
        return ""

    @app.post("/api/filter/zeigen", dependencies=guard)
    async def show(body: Chosen):
        async with showing:
            message = await anyio.to_thread.run_sync(publish, body.id)
        wall.hub.changed()
        return {"ok": not message, "meldung": message}

    def render(id: str, cached) -> None:
        photo = tuning.find(wall.data, id)
        if photo is None:
            raise HTTPException(404)
        try:
            picture = Image.fromarray(load_photo(photo.path, THUMB_EDGE).image)
            cached.parent.mkdir(parents=True, exist_ok=True)
            temporary = cached.with_name(f"{id}.{threading.get_ident()}.tmp")
            picture.save(temporary, "JPEG", quality=80)
            os.replace(temporary, cached)
        except (BrokenPhoto, OSError) as error:
            raise HTTPException(404) from error

    running: set[asyncio.Task] = set()

    def show_quietly(item, cfg) -> bool:
        try:
            with wall.library.intake():
                output = tuning.show(wall.data, item, cfg)
                return output is not None and wall.library.add_quiet(output)
        except Exception:  # ein Foto darf den Lauf nicht beenden
            log.exception("Foto %s lässt sich nicht zeigen", item.photo.name)
            return False

    async def check_again(state: dict) -> None:
        try:
            # Immer die übernommenen Werte, nie etwas vom Browser
            cfg = tuning.effective(wall.config.filter, wall.data)[0]
            async with showing:
                since = wall.library.day_start
                plan = await anyio.to_thread.run_sync(tuning.plan, wall.data, cfg, since)
            state.update(gesamt=len(plan.show), doppelt=plan.duplicates, fehler=plan.failed)
            for item in plan.show:
                async with showing:
                    done = await anyio.to_thread.run_sync(show_quietly, item, cfg)
                state["fertig"] += 1
                state["gezeigt" if done else "fehler"] += 1
                wall.hub.changed()
            semi = wall.library.mode == "halbautomatisch"
            text = f"{state['gezeigt']} Fotos {'in die Freigabe gelegt' if semi else 'auf die Leinwand gebracht'}"
            if state["doppelt"]:
                text += f", {state['doppelt']} Serien-Doppel übersprungen"
            if state["fehler"]:
                text += f", {state['fehler']} nicht möglich"
            if plan.unknown:
                text += f". {plan.unknown} ältere ohne Messwerte bleiben unverändert"
            state["text"] = text + "."
        except Exception as error:
            log.exception("Erneutes Prüfen abgebrochen")
            state["text"] = f"Die Prüfung ist abgebrochen: {error}"
        finally:
            state["laeuft"] = False
            wall.hub.changed()

    @app.post("/api/filter/neu_pruefen", dependencies=guard)
    async def recheck():
        if wall.recheck and wall.recheck["laeuft"]:
            return {"ok": False, "meldung": "Die Prüfung läuft schon."}
        wall.recheck = {
            "laeuft": True, "gesamt": 0, "fertig": 0, "gezeigt": 0, "doppelt": 0, "fehler": 0,
            "text": "Aussortierte Fotos werden geprüft …",
        }
        task = asyncio.create_task(check_again(wall.recheck))
        running.add(task)  # sonst darf Python die Aufgabe verwerfen
        task.add_done_callback(running.discard)
        wall.hub.changed("regie")
        return {"ok": True, "meldung": ""}

    @app.get("/api/aussortiert/{id}/bild", dependencies=guard)
    async def thumbnail(id: str):
        if not tuning.valid_id(id):
            raise HTTPException(404)
        cached = wall.data / "cache" / "aussortiert" / f"{id}.jpg"
        if not cached.is_file():
            async with thumbnails:
                if not cached.is_file():
                    await anyio.to_thread.run_sync(render, id, cached)
        return FileResponse(cached, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
