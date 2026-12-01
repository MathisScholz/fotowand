"""Bildbestand und Zustand der Fotowand, unabhängig vom Webserver."""

import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, fields
from pathlib import Path

from PIL import Image, ImageFilter, ImageOps

from fotowand.config import MODI
from fotowand.filter.photo import BrokenPhoto, load_photo, scan_photos

KINDS = ("gross", "klein", "grund")
PORTION = 8  # neue Bilder je Durchlauf, damit auch eine ganze Karte laufend erscheint
RECHECK_S = 60  # so selten wird geprüft, ob zu bekannten Fotos noch alle Ableitungen da sind


@dataclass
class Entry:
    id: str
    name: str
    w: int
    h: int
    status: str
    released: float
    quiet: bool = False  # nachträglich gezeigt: ohne Hinweis "Gerade aufgenommen"


class Library:
    def __init__(self, data_dir: Path, default_mode: str, clock=time.time):
        self.source = data_dir / "freigegeben"
        self.cache = data_dir / "cache"
        self.state_file = data_dir / "state.json"
        self.backup_file = data_dir / "state.json.bak"
        self.removed_file = data_dir / "entfernt.txt"
        self.index_file = data_dir / "dateien.json"  # welche Datei zu welchem Bild gehört
        self.source.mkdir(parents=True, exist_ok=True)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.mode = default_mode
        self.paused = False
        self.logo_only = False
        self._notices: dict[str, str] = {}  # je Ursache ein Hinweis, damit keiner einen anderen verdeckt
        self._removed: set[str] = set()
        self.day_start = 0.0  # "Neuer Tag": früher Freigegebenes bleibt von den Anzeigen
        self.day_previous: float | None = None
        self.recheck_s = RECHECK_S
        self._checked_at = time.monotonic()
        self._dirty = False
        self._clock = clock
        self._entries: dict[str, Entry] = {}
        self._seen: dict[str, tuple[int, int]] = {}
        self._done: dict[str, tuple[tuple[int, int], str | None]] = {}
        self._lock = threading.RLock()
        self._taking = threading.RLock()  # Überwachung und "Zeigen" verarbeiten nie gleichzeitig
        self._index_changed = False
        self._load()
        self._load_index()

    # --- Zustand ---

    @property
    def warnings(self) -> list[str]:
        with self._lock:
            return list(self._notices.values())

    @property
    def warning(self) -> str:
        return " ".join(self.warnings)

    def _load(self) -> None:
        list_lost = False
        if self.removed_file.exists():
            try:
                self._removed = set(self.removed_file.read_text(encoding="ascii").split())
            except (OSError, UnicodeDecodeError):
                list_lost = True
        broken = []
        loaded = False
        for path in (self.state_file, self.backup_file):
            if not path.exists():
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                # Felder aus neueren Versionen stören nicht
                known_fields = {f.name for f in fields(Entry)}
                entries = {
                    item["id"]: Entry(**{k: v for k, v in item.items() if k in known_fields}) for item in data["fotos"]
                }
                mode, paused, logo_only = data["modus"], bool(data["pause"]), bool(data["nur_logo"])
                if mode not in MODI:
                    raise ValueError(mode)
            except (OSError, ValueError, KeyError, TypeError):
                broken.append(path)
                continue
            self.mode, self.paused, self.logo_only, self._entries = mode, paused, logo_only, entries
            start, previous = data.get("tag_start"), data.get("tag_vorher")
            self.day_start = float(start) if isinstance(start, (int, float)) else 0.0
            self.day_previous = float(previous) if isinstance(previous, (int, float)) else None
            loaded = True
            break

        if loaded:
            for entry in self._entries.values():
                if entry.id in self._removed:
                    entry.status = "entfernt"
            known = {entry.id for entry in self._entries.values() if entry.status == "entfernt"}
            if not (known <= self._removed) or list_lost:
                self._removed |= known
                self._save()
            return

        # Kein lesbarer Zustand, obwohl die Fotowand schon lief: nichts von allein zeigen
        ran_before = any(self.cache.glob("*_gross.jpg")) or self.removed_file.exists()
        if broken or ran_before:
            for path in broken:
                os.replace(path, path.with_name(path.name + ".defekt"))
            self.mode = "halbautomatisch"
            text = (
                "Die Zustandsdatei fehlte oder war defekt. Zur Sicherheit steht die Freigabe auf "
                "Halbautomatisch, bitte neu freigeben. "
            )
            if list_lost or not self.removed_file.exists():
                text += "Auch früher entfernte Bilder können wieder dabei sein."
            else:
                text += "Entfernte Bilder bleiben entfernt."
            self._notices["zustand"] = text
            self._save()

    def _save(self) -> None:
        state = json.dumps(
            {
                "modus": self.mode,
                "pause": self.paused,
                "nur_logo": self.logo_only,
                "tag_start": self.day_start,
                "tag_vorher": self.day_previous,
                "fotos": [vars(entry) for entry in self._entries.values()],  # asdict wäre bei tausenden zu langsam
            },
            ensure_ascii=False,
        )
        removed = "".join(f"{id}\n" for id in sorted(self._removed))
        try:
            # Die Entfernt-Liste zuerst. Der Zustand liegt doppelt in gleicher Fassung:
            # Ist eine Datei defekt, fehlt in der anderen keine Entfernung.
            for target, text in ((self.removed_file, removed), (self.state_file, state), (self.backup_file, state)):
                temporary = target.with_name(target.name + ".tmp")
                with temporary.open("w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, target)
        except OSError as error:
            self._dirty = True
            self._notices["speichern"] = f"Zustand kann nicht gespeichert werden: {error}"
        else:
            self._dirty = False
            self._notices.pop("speichern", None)

    # --- Datei-Verzeichnis: erspart nach einem Neustart, alle Fotos erneut zu lesen ---

    def _load_index(self) -> None:
        try:
            items = json.loads(self.index_file.read_text(encoding="utf-8")).items()
            for name, (size, mtime, id) in items:
                # Nur was der Zustand kennt; alles andere wird neu gelesen
                if id in self._entries or id in self._removed:
                    path = str(self.source / name)
                    self._seen[path] = (size, mtime)
                    self._done[path] = ((size, mtime), id)
        except (OSError, ValueError, TypeError, AttributeError):
            self._seen.clear()
            self._done.clear()

    def _save_index(self) -> None:
        prefix = len(str(self.source)) + 1
        index = {
            path[prefix:].replace(os.sep, "/"): [*signature, id]
            for path, (signature, id) in list(self._done.items())
            if id and path in self._seen
        }
        try:
            temporary = self.index_file.with_name(self.index_file.name + ".tmp")
            temporary.write_text(json.dumps(index), encoding="utf-8")
            os.replace(temporary, self.index_file)
            self._index_changed = False
        except OSError:
            pass  # dann liest der nächste Start eben alles neu

    # --- Abfragen ---

    def entries(self, status: str) -> list[Entry]:
        with self._lock:
            return sorted((e for e in self._entries.values() if e.status == status), key=lambda e: e.released)

    def visible(self) -> list[Entry]:
        """Freigegebene Fotos seit dem letzten "Neuer Tag", ältestes zuerst."""
        with self._lock:
            return [entry for entry in self.entries("frei") if entry.released >= self.day_start]

    def new_day(self) -> None:
        with self._lock:
            self.day_previous, self.day_start = self.day_start, self._clock()
            self._save()

    def undo_new_day(self) -> bool:
        with self._lock:
            if self.day_previous is None:
                return False
            self.day_start, self.day_previous = self.day_previous, None
            self._save()
            return True

    def get(self, id: str) -> Entry | None:
        return self._entries.get(id)

    def file(self, id: str, kind: str) -> Path:
        return self.cache / f"{id}_{kind}.jpg"

    # --- Aktionen ---

    def _set_status(self, entry: Entry, status: str) -> None:
        entry.status = status
        # Nachträglich gezeigte behalten ihren Platz in der Reihenfolge, außer er läge vor dem Tagesanfang
        if not entry.quiet or entry.released < self.day_start:
            entry.released = self._clock()

    def release(self, id: str) -> bool:
        with self._lock:
            entry = self._entries.get(id)
            if entry is None or entry.status != "wartet":
                return False
            self._set_status(entry, "frei")
            self._save()
            return True

    def release_all(self) -> int:
        with self._lock:
            waiting = self.entries("wartet")
            for entry in waiting:
                self._set_status(entry, "frei")
            if waiting:
                self._save()
            return len(waiting)

    def remove(self, id: str) -> bool:
        with self._lock:
            entry = self._entries.get(id)
            if entry is None or entry.status == "entfernt":
                return False
            self._set_status(entry, "entfernt")
            self._removed.add(id)
            self._save()
            return True

    def set_mode(self, mode: str) -> None:
        if mode not in MODI:
            raise ValueError(f"Unbekannter Modus: {mode}")
        with self._lock:
            self.mode = mode
            self._notices.pop("zustand", None)  # gelesen und entschieden
            self._save()

    def set_paused(self, value: bool) -> None:
        with self._lock:
            self.paused = bool(value)
            self._save()

    def set_logo_only(self, value: bool) -> None:
        with self._lock:
            self.logo_only = bool(value)
            self._save()

    # --- Eingang ---

    def _complete(self, id: str) -> bool:
        return all(self.file(id, kind).exists() for kind in KINDS)

    def scan(self) -> bool:
        ready = []
        seen = {}
        recheck = time.monotonic() - self._checked_at >= self.recheck_s
        if recheck:
            self._checked_at = time.monotonic()
        for path, size, mtime in scan_photos(self.source):
            signature = (size, mtime)
            seen[path] = signature
            if self._seen.get(path) != signature:
                continue  # noch in Bewegung
            done = self._done.get(path)
            if done and done[0] == signature:
                if not recheck:
                    continue
                id = done[1]
                entry = self._entries.get(id) if id else None
                if entry is None or entry.status == "entfernt" or self._complete(id):
                    continue
            ready.append((mtime, os.path.basename(path), path, signature))
        self._seen = seen
        with self._lock:
            present = {f"datei:{path}" for path in seen}
            for key in [k for k in self._notices if k.startswith("datei:") and k not in present]:
                del self._notices[key]
            retried = self._dirty
            if retried:
                self._save()
                retried = not self._dirty

        added = 0
        for _, _, path, signature in sorted(ready):
            added += self._take(Path(path), signature, save=False)
            if added >= PORTION:
                break
        if added:  # einmal je Portion statt je Foto
            with self._lock:
                self._save()
        if self._index_changed:
            self._save_index()
        return added > 0 or retried

    def show_now(self, path: Path) -> bool:
        """Ein bewusst gewähltes Foto sofort zeigen, auch im Halbautomatik-Modus."""
        try:
            stat = path.stat()
        except OSError:
            return False
        self._take(path, (stat.st_size, stat.st_mtime_ns))
        with self._lock:
            done = self._done.get(str(path))
            entry = self._entries.get(done[1]) if done and done[1] else None
            if entry is None or entry.status == "entfernt":
                return False
            # auch ein Foto von vor "Neuer Tag" muss jetzt wirklich erscheinen
            if entry.status == "wartet" or entry.released < self.day_start:
                self._set_status(entry, "frei")
                self._save()
            return True

    def intake(self):
        """Solange gehalten, nimmt die Überwachung nichts auf (mit add_quiet verwenden)."""
        return self._taking

    def add_quiet(self, path: Path) -> bool:
        """Nimmt ein nachträglich ausgewähltes Foto gemäß dem Freigabemodus auf."""
        try:
            stat = path.stat()
        except OSError:
            return False
        self._take(path, (stat.st_size, stat.st_mtime_ns))
        with self._lock:
            done = self._done.get(str(path))
            entry = self._entries.get(done[1]) if done and done[1] else None
            if entry is None or entry.status == "entfernt":
                return False
            entry.quiet = True
            # Einsortiert nach Aufnahmezeit (die trägt die Datei): Die Anzeigen halten nur die
            # neuesten Bilder, nachgeholte dürfen laufende nicht verdrängen.
            entry.released = max(min(stat.st_mtime, self._clock()), self.day_start)
            self._save()
            return True

    def _take(self, path: Path, signature: tuple[int, int], save: bool = True) -> bool:
        with self._taking:
            return self._take_one(path, signature, save)

    def _take_one(self, path: Path, signature: tuple[int, int], save: bool) -> bool:
        try:
            id = hashlib.sha256(path.read_bytes()).hexdigest()[:20]
            entry = self._entries.get(id)
            if id in self._removed or (entry and self._complete(id)):
                self._done[str(path)] = (signature, id)
                self._index_changed = True
                return False
            photo = load_photo(path, 1920)
            size = self._derive(id, Image.fromarray(photo.image))
        except BrokenPhoto:
            self._done[str(path)] = (signature, None)  # erst bei Änderung erneut versuchen
            return False
        except OSError as error:
            with self._lock:
                self._notices[f"datei:{path}"] = f"{path.name} kann nicht verarbeitet werden: {error}"
            return False
        with self._lock:
            self._notices.pop(f"datei:{path}", None)
            self._done[str(path)] = (signature, id)
            self._index_changed = True
            if id not in self._entries:
                status = "frei" if self.mode == "automatisch" else "wartet"
                name = path.relative_to(self.source).as_posix()
                self._entries[id] = Entry(id, name, *size, status, self._clock())
                if save:
                    self._save()
        return True

    def _derive(self, id: str, image: Image.Image) -> tuple[int, int]:
        large = image.copy()
        large.thumbnail((1920, 1080))
        small = large.copy()
        small.thumbnail((640, 640))
        # Fertig weichgezeichnet, damit die Anzeige keinen Live-Filter braucht
        back = ImageOps.fit(small, (480, 270)).filter(ImageFilter.GaussianBlur(12))
        for kind, picture in zip(KINDS, (large, small, back)):
            target = self.file(id, kind)
            temporary = target.with_name(target.name + ".tmp")
            picture.save(temporary, "JPEG", quality=85)
            os.replace(temporary, target)
        return large.size
