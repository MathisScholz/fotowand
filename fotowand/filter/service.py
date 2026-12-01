"""Dauerbetrieb: eingang prüfen, Gutes nach freigegeben, Originale aufheben."""

import csv
import hashlib
import json
import math
import os
import time
from collections import deque
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from fotowand.config import FilterConfig
from fotowand.filter.judge import analyse, judge
from fotowand.filter.photo import BrokenPhoto, capture_time, find_photos, load_photo
from fotowand.filter.report import VALUE_LABELS, result_values
from fotowand.filter.series import Shot, group_series, photo_hash, winner

RETRY_S = 5.0
PUBLISHED_KEPT = 500


def move_file(path: Path, folder: Path, digest: str) -> Path:
    """Verschiebt nach folder/<hash8>_<name>, ohne je etwas zu überschreiben."""
    target = folder / f"{digest[:8]}_{path.name}"
    number = 1
    while target.exists():
        number += 1
        target = folder / f"{digest[:8]}_{number}_{path.name}"
    # Nur umbenennen: shutil.move würde bei gesperrten Dateien kopieren und so die Platte füllen
    os.rename(path, target)
    return target


def write_output(path: Path, digest: str, folder: Path, max_edge: int) -> Path:
    """Fertiges Foto für die Leinwand: verkleinert, gedreht, ohne Metadaten (also ohne Standort)."""
    photo = load_photo(path, max_edge)
    stamp = datetime.fromtimestamp(photo.time)
    target = folder / f"{stamp:%Y%m%d-%H%M%S}_{digest[:8]}.jpg"
    temporary = target.with_name(target.name + ".tmp")
    Image.fromarray(photo.image).save(temporary, "JPEG", quality=90)
    os.utime(temporary, (photo.time, photo.time))
    os.replace(temporary, target)
    return target


def remember(data_dir: Path, digest: str) -> None:
    with (data_dir / "verarbeitet.txt").open("a", encoding="utf-8") as handle:
        handle.write(digest + "\n")


def save_record(data_dir: Path, digest: str, name: str, target: Path, reasons, candidate=None) -> None:
    """Messwerte eines aussortierten Fotos: damit rechnet das Dashboard die Vorschau."""
    analysis = candidate.analysis if candidate else None
    record = {
        "name": name,
        "datei": target.name,
        "gruende": list(reasons),
        "messwerte": asdict(analysis) if analysis else None,
    }
    if analysis:  # für die Seriengruppierung beim erneuten Prüfen
        record.update(phash=candidate.shot.phash, zeit=candidate.shot.time)
    folder = data_dir / "messwerte"
    folder.mkdir(exist_ok=True)
    temporary = folder / f"{digest}.tmp"
    temporary.write_text(json.dumps(record, ensure_ascii=False, default=float), encoding="utf-8")
    os.replace(temporary, folder / f"{digest}.json")


def series_line(shot: Shot, name: str) -> str:
    return json.dumps({"phash": shot.phash, "time": shot.time, "name": name}) + "\n"


def parse_series(lines) -> list[tuple[Shot, str]]:
    """Keine Zeile darf einen Fehler auslösen."""
    published = []
    for line in lines:
        try:
            item = json.loads(line)
            shot = Shot("", float(item["time"]), int(item["phash"]), 0, True)
            if math.isfinite(shot.time):
                published.append((shot, str(item["name"])))
        except Exception:
            continue
    return published


def read_series(data_dir: Path) -> list[tuple[Shot, str]]:
    """Alles schon Veröffentlichte, neueste zuletzt.

    Die Datei wird nie gekürzt: Beim erneuten Prüfen zählt die ganze Veranstaltung.
    """
    try:
        return parse_series((data_dir / "serien.jsonl").read_text(encoding="utf-8", errors="replace").splitlines())
    except OSError:
        return []


def append_series(data_dir: Path, shot: Shot, name: str) -> None:
    with (data_dir / "serien.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(series_line(shot, name))


@dataclass
class Candidate:
    shot: Shot
    name: str
    path: Path | None  # None: fertig, zählt nur noch für die Seriengruppe
    digest: str
    arrived: float
    analysis: object = None
    target: str | None = None  # "original" oder "aussortiert", sobald entschieden
    reasons: tuple[str, ...] = ()
    retry_at: float = 0.0


def similar(a: Shot, b: Shot, cfg: FilterConfig) -> bool:
    return (
        abs(a.time - b.time) <= cfg.serien_fenster_s
        and bin(a.phash ^ b.phash).count("1") <= cfg.serien_abstand
    )


class FilterService:
    def __init__(self, data_dir: Path, cfg: FilterConfig, analyzer, clock=time.monotonic, report=print):
        self.data = data_dir
        self.cfg = cfg
        self.analyzer = analyzer
        self.clock = clock
        self.report = report
        self.inbox = data_dir / "eingang"
        for name in ("eingang", "freigegeben", "aussortiert", "original", "doppelt", "logs"):
            (data_dir / name).mkdir(parents=True, exist_ok=True)
        self.memory = data_dir / "verarbeitet.txt"
        self.done: set[str] = set()
        self._memory_size = -1
        self._read_memory()
        self._watch: dict[Path, tuple[tuple[int, int], float]] = {}
        self._times: dict[Path, float] = {}
        self._retry: dict[Path, float] = {}
        self._pending: list[Candidate] = []
        # schon Veröffentlichtes, damit Nachzügler auch nach einem Neustart auffallen
        self._series_file = data_dir / "serien.jsonl"
        self._published: deque[tuple[Shot, str]] = deque(maxlen=PUBLISHED_KEPT)
        self._series_read = 0
        self._read_published()

    def _read_memory(self) -> None:
        """Auch die Regie trägt hier Fotos ein ("Zeigen")."""
        try:
            size = self.memory.stat().st_size
            if size != self._memory_size:
                self.done.update(self.memory.read_text(encoding="utf-8", errors="replace").split())
                self._memory_size = size
        except OSError:
            pass

    # --- Merkdatei der Serien ---

    def _read_published(self) -> None:
        """Liest nur Neues; auch die Regie trägt hier ein, was sie nachträglich zeigt."""
        try:
            size = self._series_file.stat().st_size
            if size < self._series_read:  # Datei wurde ersetzt
                self._series_read = 0
                self._published.clear()
            if size == self._series_read:
                return
            with self._series_file.open("rb") as handle:
                handle.seek(self._series_read)
                content = handle.read()
        except OSError:
            return
        complete = content.rfind(b"\n") + 1  # eine halb geschriebene Zeile bleibt für später
        self._series_read += complete
        self._published.extend(parse_series(content[:complete].decode("utf-8", "replace").splitlines()))

    # --- ein Durchlauf ---

    def step(self) -> bool:
        now = self.clock()
        self._read_memory()
        self._read_published()
        self._look(now)
        busy = {c.path for c in self._pending if c.path}
        ready = sorted(
            (
                path for path, (_, since) in self._watch.items()
                if now - since >= self.cfg.ruhe_s and path not in busy and now >= self._retry.get(path, 0)
            ),
            key=lambda path: (self._time(path), str(path)),
        )
        acted = False
        remaining = list(ready)
        while remaining and not acted:
            path = remaining.pop(0)
            try:
                acted = self._process(path, now)
            except Exception as error:  # eine Datei darf die anderen nie aufhalten
                self.report(f"{path.name}: {error} (neuer Versuch folgt)")
                self._retry[path] = now + RETRY_S
        next_time = self._time(remaining[0]) if remaining else None
        acted = self._decide(now, next_time) or acted
        self._sign_of_life()
        return acted

    def _sign_of_life(self) -> None:
        """Daran erkennt die Regie, dass der Filter arbeitet."""
        try:
            (self.data / "logs" / "filter.lebt").touch()
        except OSError:
            pass

    def _look(self, now: float) -> None:
        seen = {}
        for path in find_photos(self.inbox):
            # Jede Datei frisch abfragen: Unter Windows meldet das Verzeichnis Größe und Zeit
            # einer Datei erst, wenn sie fertig geschrieben ist.
            try:
                stat = os.stat(path)
            except OSError:
                continue
            signature = (stat.st_size, stat.st_mtime_ns)
            known = self._watch.get(path)
            if known and known[0] == signature:
                seen[path] = known
            else:
                seen[path] = (signature, now)
                self._times.pop(path, None)
                self._retry.pop(path, None)
                # Geänderte Datei wird neu geprüft
                self._pending = [c for c in self._pending if c.path != path]
        self._watch = seen
        self._pending = [c for c in self._pending if c.path is None or c.path in seen]

    def _time(self, path: Path) -> float:
        if path not in self._times:
            self._times[path] = capture_time(path)
        return self._times[path]

    # --- eine Datei prüfen ---

    def _process(self, path: Path, now: float) -> bool:
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        name = path.relative_to(self.inbox).as_posix()
        if digest in self.done or any(c.digest == digest and c.path for c in self._pending):
            self._move(path, "doppelt", digest)
            self._log(name, "doppelt", ("schon verarbeitet",))
            return True

        blank = Shot(digest, self._time(path), 0, 0, False)
        try:
            photo = load_photo(path, self.cfg.analyse_kante)
        except BrokenPhoto:
            give_up = self._watch[path][1] + self.cfg.defekt_nach_s
            if now < give_up:
                self._retry[path] = give_up
                return False
            target = self._move(path, "aussortiert", digest)
            self._record(digest, name, target, ("defekt",))
            self._log(name, "aussortiert", ("defekt",))
            return True

        if not self.cfg.vorauswahl:
            candidate = Candidate(replace(blank, time=photo.time, accepted=True), name, path, digest, now)
            self._pending.append(candidate)
            self._publish(candidate, now)
            return True

        try:
            analysis = analyse(photo.image, self.analyzer.find(photo.image), self.cfg)
            verdict = judge(analysis, self.cfg)
            shot = Shot(digest, photo.time, photo_hash(photo.image), verdict.score, verdict.accepted)
            reasons = verdict.reasons
        except OSError:
            raise
        except Exception as error:
            analysis, shot, reasons = None, replace(blank, time=photo.time), (f"Fehler: {error}",)

        candidate = Candidate(shot, name, path, digest, now, analysis)
        if shot.accepted:
            late = next((other for s, other in self._published if similar(shot, s, self.cfg)), None)
            if late:
                reasons = (f"Serie: Nachzügler zu {late}",)
                candidate.shot = replace(shot, accepted=False)
        self._pending.append(candidate)
        if not candidate.shot.accepted:
            candidate.target, candidate.reasons = "aussortiert", reasons
            self._finish(candidate, now)
        return True

    # --- Serien entscheiden ---

    def _decide(self, now: float, next_time: float | None) -> bool:
        acted = False
        for candidate in [c for c in self._pending if c.path and c.target]:
            if now >= candidate.retry_at:
                acted |= self._finish(candidate, now)

        if not self.cfg.vorauswahl:
            for candidate in [c for c in self._pending if c.path and not c.target and now >= c.retry_at]:
                acted |= self._publish(candidate, now)
            self._pending = [c for c in self._pending if c.path]
            return acted

        by_key = {id(c.shot): c for c in self._pending}
        shots = [c.shot for c in self._pending]
        for group in group_series(shots, self.cfg.serien_fenster_s, self.cfg.serien_abstand):
            members = [by_key[id(shot)] for shot in group]
            if next_time is not None:
                due = abs(next_time - group[-1].time) > self.cfg.serien_fenster_s
            else:
                due = now - max(c.arrived for c in members) >= self.cfg.serien_warten_s
            if not due:
                continue
            open_members = [c for c in members if c.path and not c.target]
            if open_members:
                if any(now < c.retry_at for c in open_members):
                    continue
                best_shot = winner([c.shot for c in open_members])
                best = next(c for c in open_members if c.shot is best_shot)
                if not self._publish(best, now):
                    continue
                acted = True
                for loser in open_members:
                    if loser is not best:
                        loser.target, loser.reasons = "aussortiert", (f"Serie: besser ist {best.name}",)
                        self._finish(loser, now)
            gone = {id(c) for c in members if c.path is None}
            self._pending = [c for c in self._pending if id(c) not in gone]
        return acted

    def _publish(self, candidate: Candidate, now: float) -> bool:
        try:
            write_output(candidate.path, candidate.digest, self.data / "freigegeben", self.cfg.ausgabe_kante)
        except (OSError, BrokenPhoto, ValueError, OverflowError) as error:
            self.report(f"{candidate.name}: Ausgabe nicht möglich: {error} (neuer Versuch folgt)")
            candidate.retry_at = now + RETRY_S
            return False
        self._published.append((candidate.shot, candidate.name))
        if self.cfg.vorauswahl:
            try:
                append_series(self.data, candidate.shot, candidate.name)
            except OSError as error:
                self.report(f"Serien-Merkdatei nicht beschreibbar: {error}")
        candidate.target, candidate.reasons = "original", ()
        self._finish(candidate, now)
        return True

    def _finish(self, candidate: Candidate, now: float) -> bool:
        try:
            target = self._move(candidate.path, candidate.target, candidate.digest)
        except OSError as error:
            self.report(f"{candidate.name}: Verschieben nicht möglich: {error} (neuer Versuch folgt)")
            candidate.retry_at = now + RETRY_S
            return False
        result = "freigegeben" if candidate.target == "original" else "aussortiert"
        if result == "aussortiert":
            self._record(candidate.digest, candidate.name, target, candidate.reasons, candidate)
        self._log(candidate.name, result, candidate.reasons, candidate)
        candidate.path = None
        if result == "freigegeben" and not self.cfg.vorauswahl:
            self._pending.remove(candidate)
        return True

    # --- Dateien ---

    def _move(self, path: Path, folder: str, digest: str) -> Path:
        target = move_file(path, self.data / folder, digest)
        self._watch.pop(path, None)
        self._times.pop(path, None)
        if folder != "doppelt" and digest not in self.done:
            self.done.add(digest)
            try:
                remember(self.data, digest)
            except OSError as error:  # verschoben ist die Datei trotzdem
                self.report(f"Merkliste nicht beschreibbar: {error}")
        return target

    def _record(self, digest, name, target, reasons, candidate=None) -> None:
        try:
            save_record(self.data, digest, name, target, reasons, candidate)
        except OSError as error:
            self.report(f"Messwerte nicht speicherbar: {error}")

    def _log(self, name: str, result: str, reasons, candidate: Candidate | None = None) -> None:
        analysis = candidate.analysis if candidate else None
        score = candidate.shot.score if candidate else None
        values = [value for _, value in result_values(SimpleNamespace(analysis=analysis, score=score))]
        path = self.data / "logs" / "filter.csv"
        try:
            new = not path.exists()
            with path.open("a", encoding="utf-8-sig" if new else "utf-8", errors="replace", newline="") as handle:
                writer = csv.writer(handle, delimiter=";")
                if new:
                    writer.writerow(["Zeit", "Datei", "Ergebnis", "Gründe", *VALUE_LABELS])
                writer.writerow([f"{datetime.now():%Y-%m-%d %H:%M:%S}", name, result, ", ".join(reasons), *values])
        except OSError as error:  # zum Beispiel unter Windows in Excel geöffnet
            self.report(f"Protokoll nicht beschreibbar: {error}")
        self.report(f"{result}: {name} {', '.join(reasons)}".rstrip())
