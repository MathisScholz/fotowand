"""Filterwerte aus dem Dashboard: einstellen, Wirkung vorab sehen, einzelne Fotos doch zeigen."""

import hashlib
import json
import os
import re
from bisect import bisect_left, bisect_right
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path

from fotowand.config import ConfigError, FilterConfig, check_section, load_filter_config
from fotowand.filter.faces import Face
from fotowand.filter.judge import Analysis, Verdict, judge
from fotowand.filter.metrics import Exposure
from fotowand.filter.photo import BrokenPhoto, find_photos, load_photo, scan_photos
from fotowand.filter.series import Shot, group_series, photo_hash, winner
from fotowand.filter.service import append_series, move_file, read_series, remember, similar, write_output

FILE = "filter-einstellungen.json"
LIST_LIMIT = 100

# Nur Werte, die judge() liest. Alles andere bräuchte das Bild noch einmal.
# "locker": in welche Richtung der Wert mehr Fotos durchlässt
SLIDERS = (
    {"key": "min_helligkeit", "label": "Dunkle Bilder zulassen", "min": 0, "max": 80, "step": 1, "locker": "klein"},
    {"key": "max_anteil_dunkel", "label": "Große schwarze Flächen zulassen", "min": 0.3, "max": 1, "step": 0.05, "locker": "gross"},
    {"key": "max_anteil_hell", "label": "Überstrahlte Flächen zulassen", "min": 0.1, "max": 1, "step": 0.05, "locker": "gross"},
    {"key": "min_schaerfe_gesicht", "label": "Unschärfe zulassen (mit Gesicht)", "min": 0, "max": 80, "step": 1, "locker": "klein"},
    {"key": "min_schaerfe", "label": "Unschärfe zulassen (ohne Gesicht)", "min": 0, "max": 200, "step": 1, "locker": "klein"},
    {"key": "max_blinzeln", "label": "Halb geschlossene Augen zulassen", "min": 0.2, "max": 1, "step": 0.05, "locker": "gross"},
    {"key": "max_anteil_augen_zu", "label": "Personen mit geschlossenen Augen im Gruppenbild", "min": 0, "max": 1, "step": 0.05, "locker": "gross"},
    {"key": "min_punktzahl", "label": "Schwache Gesamtnote zulassen", "min": 0, "max": 100, "step": 1, "locker": "klein"},
)
KEYS = tuple(slider["key"] for slider in SLIDERS)


def presets(cfg: FilterConfig) -> dict[str, dict]:
    """Voreinstellungen, ausgehend von den Werten in config.toml."""
    day = {key: getattr(cfg, key) for key in KEYS}
    evening = {**day, "min_helligkeit": min(day["min_helligkeit"], 15.0)}  # an Abendfotos gemessen
    stage = {  # geschätzt
        **day,
        "min_helligkeit": min(day["min_helligkeit"], 10.0),
        "max_anteil_dunkel": max(day["max_anteil_dunkel"], 0.85),
        "max_anteil_hell": max(day["max_anteil_hell"], 0.5),
    }
    return {"Tag": day, "Abend": evening, "Bühne": stage}


_FLIPPABLE = ("Unscharf", "Unterbelichtet", "Überbelichtet", "Punktzahl unter Mindestwert")
_ID = re.compile(r"[0-9a-f]{64}|alt-[0-9a-f]{20}")


def apply_values(cfg: FilterConfig, values) -> FilterConfig:
    if not isinstance(values, dict) or set(values) - set(KEYS):
        raise ConfigError("Diese Filterwerte lassen sich nicht einstellen.")
    return check_section(FilterConfig, values, "filter", cfg)


def effective(cfg: FilterConfig, data: Path) -> tuple[FilterConfig, bool, str]:
    """Werte aus config.toml, überlagert von der Einstellungsdatei: (Werte, aktiv, Fehlermeldung)."""
    path = data / FILE
    if not path.exists():
        return cfg, False, ""
    try:
        return apply_values(cfg, json.loads(path.read_text(encoding="utf-8"))), True, ""
    except Exception as error:  # wird bei jedem Stand der Regie gelesen und darf nie scheitern
        return cfg, False, (
            f"{FILE} ist fehlerhaft: {error}. Ein laufender Filter arbeitet mit den bisherigen Werten weiter, "
            "nach einem Neustart gilt config.toml. „Zurücksetzen“ im Reiter Filter behebt das."
        )


def save_values(data: Path, values) -> None:
    apply_values(FilterConfig(), values)
    data.mkdir(parents=True, exist_ok=True)
    temporary = data / (FILE + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(json.dumps(values, indent=1))
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, data / FILE)


def reset_values(data: Path) -> None:
    (data / FILE).unlink(missing_ok=True)


class SettingsWatcher:
    """Meldet dem Filter neue Werte, wenn sich config.toml oder die Einstellungsdatei ändert."""

    def __init__(self, config_path: Path, data: Path):
        self.config_path, self.data = config_path, data
        self._seen = None
        self._delivered = False

    def poll(self) -> tuple[FilterConfig | None, str]:
        signature = []
        for path in (self.config_path, self.data / FILE):
            try:
                stat = path.stat()
                signature.append((stat.st_size, stat.st_mtime_ns))
            except OSError:
                signature.append(None)
        if signature == self._seen:
            return None, ""
        self._seen = signature
        try:
            base = load_filter_config(self.config_path)
        except ConfigError as error:
            return None, f"{error} (die bisherigen Einstellungen gelten weiter)"
        cfg, _, error = effective(base, self.data)
        if error and self._delivered:
            return None, f"{error} (die bisherigen Werte gelten weiter)"
        self._delivered = True
        return cfg, error


# --- Aussortierte Fotos ---


@dataclass
class Rejected:
    id: str
    name: str
    path: Path
    reasons: list[str]
    analysis: Analysis | None
    record: Path | None
    when: float
    phash: int | None = None
    time: float | None = None


def _read_record(path: Path) -> tuple[str, str, list[str], Analysis | None, int | None, float | None]:
    data = json.loads(path.read_text(encoding="utf-8"))
    values = data["messwerte"]
    analysis = None
    if values is not None:
        def faces(items):
            return tuple(Face(tuple(f["box"]), f["blink"], f["smile"]) for f in items)

        analysis = Analysis(
            float(values["sharpness"]), Exposure(**values["exposure"]),
            faces(values["faces"]), faces(values["relevant"]),
        )
    if not isinstance(data["datei"], str):
        raise ValueError("datei")
    phash, taken = data.get("phash"), data.get("zeit")
    if not (isinstance(phash, int) and isinstance(taken, (int, float))):
        phash = taken = None
    return data["datei"], str(data["name"]), [str(r) for r in data["gruende"]], analysis, phash, taken


def _old_id(path: Path, folder: Path) -> str:
    """Kennung für Fotos ohne Messwerte, aus dem Dateinamen."""
    key = path.relative_to(folder).as_posix().encode("utf-8", "surrogateescape")
    return "alt-" + hashlib.sha256(key).hexdigest()[:20]


_records: dict[str, tuple[tuple[int, int], tuple]] = {}  # gelesene Messwerte, bis sich die Datei ändert


def _all_records(data: Path) -> dict[str, tuple]:
    """Dateiname in aussortiert -> (Datei mit Messwerten, Zeitpunkt, Inhalt)."""
    records = {}
    try:
        with os.scandir(data / "messwerte") as entries:
            for entry in entries:
                if not entry.name.endswith(".json"):
                    continue
                try:
                    stat = entry.stat()
                    signature = (stat.st_size, stat.st_mtime_ns)
                    cached = _records.get(entry.path)
                    if not cached or cached[0] != signature:
                        cached = _records[entry.path] = (signature, _read_record(Path(entry.path)))
                    datei, *rest = cached[1]
                    records[datei] = (entry.path, stat.st_mtime, *rest)
                except (OSError, ValueError, KeyError, TypeError):
                    continue
    except OSError:
        pass
    return records


def rejected_photos(data: Path, since: float = 0.0) -> list[Rejected]:
    """Fotos in aussortiert, neueste zuerst; mit since nur die seitdem aussortierten."""
    records = _all_records(data)
    folder = data / "aussortiert"
    photos = []
    for path, _, mtime in scan_photos(folder):
        known = records.get(os.path.basename(path))
        if known:
            record, when, name, reasons, analysis, phash, taken = known
            if when >= since:
                record = Path(record)
                photos.append(Rejected(record.stem, name, Path(path), reasons, analysis, record, when, phash, taken))
        elif mtime / 1e9 >= since:
            file = Path(path)
            photos.append(Rejected(_old_id(file, folder), file.name, file, [], None, None, mtime / 1e9))
    return sorted(photos, key=lambda p: p.when, reverse=True)


def valid_id(id: str) -> bool:
    return bool(_ID.fullmatch(id))


def find(data: Path, id: str) -> Rejected | None:
    """Ein einzelnes Foto, ohne alle Messwerte zu lesen: die Vorschaubilder fragen hundertfach."""
    if not valid_id(id):
        return None
    folder = data / "aussortiert"
    if id.startswith("alt-"):
        for path in find_photos(folder) if folder.is_dir() else []:
            if _old_id(path, folder) == id:
                return Rejected(id, path.name, path, [], None, None, 0.0)
        return None
    record = data / "messwerte" / f"{id}.json"
    try:
        datei, name, reasons, analysis, phash, taken = _read_record(record)
        when = record.stat().st_mtime
    except (OSError, ValueError, KeyError, TypeError):
        return None
    path = folder / datei
    if Path(datei).name != datei or not path.is_file():
        # von Hand in einen Unterordner verschoben?
        path = next((p for p in find_photos(folder) if p.name == datei), None) if folder.is_dir() else None
    return Rejected(id, name, path, reasons, analysis, record, when, phash, taken) if path else None


def _verdict(photo: Rejected, cfg: FilterConfig) -> Verdict | None:
    """Neues Urteil, wenn Regler es ändern können. Serien, defekte Dateien und Fehler ändert keiner."""
    reasons = photo.reasons
    if photo.analysis and reasons and all(r in _FLIPPABLE or r.startswith("Augen zu (") for r in reasons):
        return judge(photo.analysis, cfg)
    return None


def preview(data: Path, cfg: FilterConfig, since: float = 0.0) -> dict:
    counted = passing = unknown = 0
    pictures = []
    for photo in rejected_photos(data, since):
        accepted, reasons = None, photo.reasons
        if photo.record is None:
            unknown += 1
        else:
            counted += 1
            accepted = False
            verdict = _verdict(photo, cfg)
            if verdict:
                accepted, reasons = verdict.accepted, list(verdict.reasons)
            passing += accepted
        if len(pictures) < LIST_LIMIT:
            pictures.append({"id": photo.id, "name": photo.name, "jetzt_ok": accepted, "gruende": reasons})
    return {"gesamt": counted, "kaemen_durch": passing, "ohne_messwerte": unknown, "bilder": pictures}


def _shot(photo: Rejected, cfg: FilterConfig, score: int) -> Shot:
    """Aufnahmezeit und Bild-Prüfwert; bei älteren Einträgen aus dem Bild nachgerechnet."""
    if photo.phash is not None:
        return Shot(photo.id, photo.time, photo.phash, score, True)
    loaded = load_photo(photo.path, cfg.analyse_kante)
    return Shot(photo.id, loaded.time, photo_hash(loaded.image), score, True)


def _mark(photo: Rejected, reason: str) -> None:
    """Serien-Doppel behalten ihren Grund und werden nicht erneut angeboten."""
    if not photo.record:
        return
    with suppress(OSError, ValueError, TypeError):
        data = json.loads(photo.record.read_text(encoding="utf-8"))
        data["gruende"] = [reason]
        temporary = photo.record.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, photo.record)


@dataclass
class Item:
    photo: Rejected
    others: list[Rejected]  # übrige derselben Serie


@dataclass
class Plan:
    show: list[Item]
    duplicates: int
    failed: int
    unknown: int


def plan(data: Path, cfg: FilterConfig, since: float = 0.0) -> Plan:
    """Welche aussortierten Fotos kämen jetzt durch? Je Serie nur eines, schon Gezeigtes nicht noch einmal."""
    photos = rejected_photos(data, since)
    result = Plan([], 0, 0, sum(photo.record is None for photo in photos))
    # Nach Zeit sortiert: Verglichen wird nur mit dem, was ins Serienfenster fällt
    shown = sorted(read_series(data), key=lambda item: item[0].time)
    times = [other.time for other, _ in shown]
    candidates: dict[str, tuple[Rejected, Shot]] = {}
    for photo in photos:
        verdict = _verdict(photo, cfg)
        if not verdict or not verdict.accepted:
            continue
        try:
            shot = _shot(photo, cfg, verdict.score)
        except (BrokenPhoto, OSError):
            result.failed += 1
            continue
        first = bisect_left(times, shot.time - cfg.serien_fenster_s)
        last = bisect_right(times, shot.time + cfg.serien_fenster_s)
        neighbour = next((name for other, name in shown[first:last] if similar(shot, other, cfg)), None)
        if neighbour:
            _mark(photo, f"Serie: Nachzügler zu {neighbour}")
            result.duplicates += 1
        else:
            candidates[photo.id] = (photo, shot)
    shots = [shot for _, shot in candidates.values()]
    for group in group_series(shots, cfg.serien_fenster_s, cfg.serien_abstand):
        best = winner(group)
        others = [candidates[s.key][0] for s in group if s.key != best.key]
        result.show.append(Item(candidates[best.key][0], others))
        result.duplicates += len(others)
    result.show.sort(key=lambda item: candidates[item.photo.id][1].time)
    return result


def show(data: Path, item: Item, cfg: FilterConfig) -> Path | None:
    output = publish(data, item.photo.id, cfg)
    if output is not None:
        for other in item.others:
            _mark(other, f"Serie: besser ist {item.photo.name}")
    return output


def publish(data: Path, id: str, cfg: FilterConfig) -> Path | None:
    """Ein aussortiertes Foto doch zeigen. None, wenn es nicht (mehr) da ist."""
    photo = find(data, id)
    if photo is None:
        return None
    digest = hashlib.sha256(photo.path.read_bytes()).hexdigest()
    try:
        shot = _shot(photo, cfg, 0)
    except (BrokenPhoto, OSError):
        shot = None  # write_output meldet den Fehler gleich
    for folder in ("freigegeben", "original"):  # fehlen, wenn der Filter noch nie lief
        (data / folder).mkdir(parents=True, exist_ok=True)
    # Erst verschieben: Ist die Datei gesperrt, erscheint nichts, was als gescheitert gemeldet wird
    moved = move_file(photo.path, data / "original", digest)
    try:
        output = write_output(moved, digest, data / "freigegeben", cfg.ausgabe_kante)
    except BaseException:
        with suppress(OSError):
            os.rename(moved, photo.path)
        raise
    remember(data, digest)
    if shot:
        with suppress(OSError):  # damit der Filter Nachzügler dieses Bildes erkennt
            append_series(data, shot, photo.name)
    for leftover in (photo.record, data / "cache" / "aussortiert" / f"{photo.id}.jpg"):
        if leftover:
            with suppress(OSError):
                leftover.unlink()
    return output
