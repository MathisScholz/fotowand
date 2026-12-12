"""Anzeige-Einstellungen aus der Regie: je Ort über config.toml gelegt, dazu Voreinstellungen und Logos."""

import hashlib
import io
import json
import os
import re
import threading
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from urllib.parse import quote

from PIL import Image

from fotowand.config import STANDARD_ORT, AnzeigeConfig, ConfigError, check_section, ort_id, ort_name

FILE = "anzeige-einstellungen.json"
KEYS = (
    "layout", "standzeit", "hero_zeit", "zoomen", "hinweis", "titelzeile",
    "titel", "untertitel", "akzent", "hintergrund", "max_gross", "rotation", "rueckblick",
)
MAX_PRESETS = 20
MAX_PLACES = 20
MAX_TEXT = 200
MAX_LOGO_BYTES = 5 * 1024 * 1024
MAX_LOGO_PIXELS = 40_000_000
LOGO_TYPES = (".png", ".jpg", ".jpeg", ".svg", ".webp")
_NAME = re.compile(r"[^/\\\x00-\x1f]{1,40}")
_UPLOADED = re.compile(r"logos/[0-9a-f]{16}\.png")


def _check_name(name, what: str) -> str:
    if not isinstance(name, str) or name.strip() in ("", ".", "..") or not _NAME.fullmatch(name):
        raise ConfigError(f"{what}: 1 bis 40 Zeichen, ohne / und \\")
    return name


def _check_values(values) -> dict:
    if not isinstance(values, dict) or set(values) - set(KEYS):
        raise ConfigError("Diese Einstellungen gibt es nicht.")
    if any(isinstance(value, str) and len(value) > MAX_TEXT for value in values.values()):
        raise ConfigError(f"Texte dürfen höchstens {MAX_TEXT} Zeichen haben.")
    check_section(AnzeigeConfig, values, "anzeige")
    return dict(values)


def _check_overlay(overlay: dict) -> dict:
    values = dict(overlay)
    logo = values.pop("logo", None)
    linked = values.pop("verbunden", None)
    if logo is not None and logo != "" and not _UPLOADED.fullmatch(str(logo)):
        raise ConfigError("Ungültiger Logo-Eintrag.")
    if linked is not None and not isinstance(linked, bool):
        raise ConfigError("Ungültiger Eintrag für die Verbindung.")
    checked = _check_values(values)
    checked = checked if logo is None else {**checked, "logo": logo}
    return {**checked, "verbunden": True} if linked else checked


class DisplaySettings:
    def __init__(self, data_dir: Path):
        self.data = data_dir
        self.path = data_dir / FILE
        self.error = ""
        self._places: dict[str, dict] = {}
        self._presets: dict[str, dict] = {}
        self._signature = ()
        self._lock = threading.RLock()

    # --- Datei ---

    def _refresh(self) -> None:
        try:
            stat = self.path.stat()
            signature = (stat.st_size, stat.st_mtime_ns)
        except OSError:
            signature = None
        if signature == self._signature:
            return
        self._signature = signature
        self._places, self._presets, self.error = {}, {}, ""
        if signature is None:
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            places = {ort_id(_check_name(k, "Ort")): _check_overlay(v) for k, v in data["orte"].items()}
            presets = {_check_name(k, "Name"): _check_values(v) for k, v in data["vorlagen"].items()}
        except Exception as error:  # wird bei jedem Stand gelesen und darf nie scheitern
            self.error = f"{FILE} ist fehlerhaft, es gilt config.toml: {error}"
            return
        self._places, self._presets = places, presets

    def _write(self) -> None:
        self.data.mkdir(parents=True, exist_ok=True)
        if self.error and self.path.exists():
            os.replace(self.path, self.path.with_name(FILE + ".defekt"))
        temporary = self.path.with_name(FILE + ".tmp")
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump({"orte": self._places, "vorlagen": self._presets}, handle, ensure_ascii=False, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)
        self._signature, self.error = (), ""

    def _change(self, place: str, overlay: dict | None) -> None:
        if overlay is None:
            self._places.pop(place, None)
        else:
            if place not in self._places and len(self._places) >= MAX_PLACES:
                raise ConfigError(f"Es sind höchstens {MAX_PLACES} Orte möglich.")
            self._places[place] = overlay
        self._write()
        self._delete_unused_logos()

    def _delete_unused_logos(self) -> None:
        used = {overlay.get("logo") for overlay in self._places.values()}
        for path in (self.data / "logos").glob("*.png"):
            if f"logos/{path.name}" not in used:
                with suppress(OSError):
                    path.unlink()

    # --- Abfragen ---

    def _leader(self, place: str) -> str:
        """Ein verbundenes Display nimmt alle Einstellungen von Display 1. Aufrufer halten die Sperre."""
        main = ort_id(STANDARD_ORT)
        return main if place != main and self._places.get(place, {}).get("verbunden") is True else place

    def logo_url(self, config, config_dir: Path, place: str) -> str:
        """Adresse des Logos mit Version: ändert sich bei neuem Bild und beim Verbinden oder Lösen."""
        place = ort_id(place)
        path = self.logo(config, config_dir, place)
        if not path:
            return ""
        version = f"{path.stat().st_mtime_ns}{'v' if self.is_linked(place) else ''}"
        return f"/logo/{quote(place, safe='')}?v={version}"

    def is_linked(self, place: str) -> bool:
        place = ort_id(place)
        with self._lock:
            self._refresh()
            return self._leader(place) != place

    def _refuse_if_linked(self, place: str) -> None:
        if self._leader(place) != place:
            raise ConfigError(
                f"{ort_name(place)} ist mit Display 1 verbunden: bitte dort ändern oder die Verbindung lösen."
            )

    def effective(self, config, place: str) -> AnzeigeConfig:
        place = ort_id(place)
        with self._lock:
            self._refresh()
            place = self._leader(place)
            values = {k: v for k, v in self._places.get(place, {}).items() if k not in ("logo", "verbunden")}
        base = config.ort(place)
        return check_section(AnzeigeConfig, values, "anzeige", base)

    def logo(self, config, config_dir: Path, place: str) -> Path | None:
        place = ort_id(place)
        with self._lock:
            self._refresh()
            place = self._leader(place)
            uploaded = self._places.get(place, {}).get("logo")
        if uploaded is not None:
            path = self.data / uploaded if uploaded else None
        else:
            name = config.ort(place).logo
            path = config_dir / name if name else None
        return path if path and path.suffix.lower() in LOGO_TYPES and path.is_file() else None

    def has_uploaded_logo_entry(self, place: str) -> bool:
        place = ort_id(place)
        with self._lock:
            self._refresh()
            return "logo" in self._places.get(place, {})

    def active_places(self) -> list[str]:
        with self._lock:
            self._refresh()
            return sorted(self._places)

    def preset_names(self) -> list[str]:
        with self._lock:
            self._refresh()
            return sorted(self._presets)

    # --- Änderungen ---

    def set_place(self, place: str, values) -> None:
        place = ort_id(_check_name(place, "Ort"))
        checked = _check_values(values)
        with self._lock:
            self._refresh()
            self._refuse_if_linked(place)
            self._change(place, {**self._places.get(place, {}), **checked})

    def set_linked(self, place: str, linked: bool) -> None:
        place = ort_id(_check_name(place, "Ort"))
        if linked and place == ort_id(STANDARD_ORT):
            raise ConfigError("Display 1 gibt die Einstellungen vor und kann nicht mit sich selbst verbunden werden.")
        with self._lock:
            self._refresh()
            overlay = dict(self._places.get(place, {}))
            if linked:
                overlay["verbunden"] = True
            else:
                overlay.pop("verbunden", None)
            self._change(place, overlay or None)

    def reset_place(self, place: str) -> None:
        place = ort_id(_check_name(place, "Ort"))
        with self._lock:
            self._refresh()
            self._change(place, None)

    def save_preset(self, name: str, settings: AnzeigeConfig) -> None:
        _check_name(name, "Name")
        values = {k: v for k, v in asdict(settings).items() if k in KEYS}
        with self._lock:
            self._refresh()
            if name not in self._presets and len(self._presets) >= MAX_PRESETS:
                raise ConfigError(f"Es sind höchstens {MAX_PRESETS} Voreinstellungen möglich.")
            self._presets[name] = values
            self._write()

    def load_preset(self, name: str, place: str) -> None:
        with self._lock:
            self._refresh()
            if name not in self._presets:
                raise ConfigError("Diese Voreinstellung gibt es nicht.")
            self.set_place(place, self._presets[name])

    def delete_preset(self, name: str) -> None:
        with self._lock:
            self._refresh()
            if self._presets.pop(name, None) is not None:
                self._write()

    def set_logo(self, place: str, content: bytes) -> None:
        place = ort_id(_check_name(place, "Ort"))
        if len(content) > MAX_LOGO_BYTES:
            raise ConfigError("Das Logo ist größer als 5 MB.")
        with self._lock:
            self._refresh()
            self._refuse_if_linked(place)
        try:
            with Image.open(io.BytesIO(content), formats=("PNG", "JPEG", "WEBP")) as image:
                if image.width * image.height > MAX_LOGO_PIXELS:
                    raise ConfigError("Das Logo hat zu viele Bildpunkte.")
                picture = image.convert("RGBA")
            picture.thumbnail((1400, 400))
            # Neu aus den Bildpunkten gespeichert: ohne Metadaten
            clean = Image.frombytes("RGBA", picture.size, picture.tobytes())
            buffer = io.BytesIO()
            clean.save(buffer, "PNG")
        except ConfigError:
            raise
        except Image.DecompressionBombError as error:
            raise ConfigError("Das Logo hat zu viele Bildpunkte.") from error
        except Exception as error:
            raise ConfigError("Das ist kein lesbares Bild (PNG, JPEG oder WebP).") from error
        name = f"logos/{hashlib.sha256(buffer.getvalue()).hexdigest()[:16]}.png"
        with self._lock:
            self._refresh()
            self._refuse_if_linked(place)  # inzwischen verbunden? Dann nicht mehr speichern
            target = self.data / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(buffer.getvalue())
            self._change(place, {**self._places.get(place, {}), "logo": name})

    def remove_logo(self, place: str) -> None:
        place = ort_id(_check_name(place, "Ort"))
        with self._lock:
            self._refresh()
            self._refuse_if_linked(place)
            self._change(place, {**self._places.get(place, {}), "logo": ""})
