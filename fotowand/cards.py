"""Speicherkarten erkennen und neue Fotos in den Eingang kopieren. Auf die Karte wird nie geschrieben."""

import errno
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

import psutil

RAW_TYPES = (".cr2", ".cr3", ".nef", ".nrw", ".arw", ".raf", ".rw2", ".orf", ".pef", ".dng")
NETWORK_TYPES = ("smbfs", "nfs", "cifs", "afpfs", "webdav")
SPACE_FACTOR = 1.3  # neben dem Original entsteht noch die Fassung für die Leinwand
SPACE_RESERVE = 2 * 10**9


def list_cards(data_dir: Path, partitions=None, device=None, system: Path | None = None) -> list[Path]:
    """Laufwerke mit Ordner DCIM, aber nie das System- oder das Laufwerk der Fotowand."""
    partitions = psutil.disk_partitions(all=False) if partitions is None else partitions
    device = device or (lambda path: os.stat(path).st_dev)
    if system is None:
        system = Path(os.environ.get("SystemDrive", "C:") + "\\") if sys.platform == "win32" else Path("/")
    own = data_dir.resolve()
    while not own.exists():
        own = own.parent
    excluded = {device(system), device(own)}
    found = []
    for part in partitions:
        options = part.opts.split(",")
        if not part.fstype or "cdrom" in options or "remote" in options or part.fstype.lower() in NETWORK_TYPES:
            continue  # leere Kartenfächer, CD und Netzlaufwerke
        mount = Path(part.mountpoint)
        try:
            if device(mount) not in excluded and (mount / "DCIM").is_dir():
                found.append(mount)
        except OSError:
            continue
    return found


def card_files(card: Path) -> tuple[list[tuple[Path, int, float]], int]:
    """(JPEGs als (Pfad, Größe, Änderungszeit), Anzahl RAW-Dateien) unter DCIM."""

    def fail(error):
        raise error

    pictures, raw = [], 0
    for directory, folders, names in os.walk(card / "DCIM", onerror=fail):
        folders[:] = [f for f in folders if not f.startswith(".")]
        for name in names:
            if name.startswith("."):
                continue
            suffix = os.path.splitext(name)[1].lower()
            if suffix in RAW_TYPES:
                raw += 1
            elif suffix in (".jpg", ".jpeg"):
                path = Path(directory) / name
                stat = path.stat()
                pictures.append((path, stat.st_size, stat.st_mtime))
    return sorted(pictures, key=lambda item: (item[2], str(item[0]))), raw


def _key(name: str, size: int, mtime: float) -> str:
    # FAT merkt sich Zeiten nur auf zwei Sekunden genau
    return f"{name}|{size}|{int(mtime // 2)}"


class CardImporter:
    """Ein Aufruf von step() erledigt einen kleinen Schritt: Karte annehmen oder eine Datei kopieren."""

    def __init__(self, data_dir: Path, find_cards, report=print, extra_status=None):
        self.data = data_dir
        self.find_cards = find_cards
        self.report = report
        self.extra = extra_status or {}
        self.inbox = data_dir / "eingang"
        self.running = self.inbox / ".laufend"  # versteckt: der Filter sieht halbe Dateien nie
        (data_dir / "logs").mkdir(parents=True, exist_ok=True)
        shutil.rmtree(self.running, ignore_errors=True)
        self.running.mkdir(parents=True, exist_ok=True)
        self.memory = data_dir / "karten.txt"
        try:
            self.known = set(self.memory.read_text(encoding="utf-8").splitlines())
        except OSError:
            self.known = set()
        self.finished: set = set()  # eingesteckte Karten, die fertig behandelt sind
        self.job: dict | None = None
        self.pulled = False
        self.status = self._waiting()

    # --- Ablauf ---

    def step(self) -> bool:
        present = self._present()
        self.finished &= set(present)
        if self.job and self.job["identity"] not in present:
            self._abort()
            return True
        if self.job:
            self._copy_next()
            return True
        waiting = [(identity, card) for identity, card in present.items() if identity not in self.finished]
        if waiting:
            self._begin(*waiting[0])
            return True
        if not present and not self.pulled and self.status["zustand"] != "warten":
            self.status = self._waiting()
        self._write()
        return False

    def _present(self) -> dict:
        present = {}
        for card in self.find_cards():
            try:
                stat = os.stat(card / "DCIM")
            except OSError:
                continue
            present[(str(card), stat.st_dev, stat.st_mtime_ns)] = card
        return present

    def _begin(self, identity, card: Path) -> None:
        self.pulled = False
        try:
            pictures, raw = card_files(card)
        except OSError as error:
            self._done_with(identity, "fehler", f"Die Karte ist nicht lesbar: {error}")
            return
        if not pictures:
            text = (
                "Auf der Karte sind nur RAW-Dateien, keine JPEGs. Bitte die Kamera auf JPEG oder RAW+JPEG stellen."
                if raw else "Auf der Karte sind keine Fotos."
            )
            self._done_with(identity, "fehler", text)
            return
        todo = [p for p in pictures if _key(p[0].name, p[1], p[2]) not in self.known]
        needed = sum(size for _, size, _ in todo) * SPACE_FACTOR + SPACE_RESERVE
        free = shutil.disk_usage(self.data).free
        if todo and free < needed:
            self._done_with(identity, "fehler", (
                f"Der Speicherplatz reicht nicht: {needed / 1e9:.0f} GB nötig, {free / 1e9:.0f} GB frei. "
                "Bitte dem Veranstalter Bescheid geben."
            ))
            return
        stamp = f"Karte {datetime.now():%Y-%m-%d %H-%M-%S}"
        folder, number = self.inbox / stamp, 1
        while folder.exists():
            number += 1
            folder = self.inbox / f"{stamp} ({number})"
        self.job = {
            "identity": identity, "card": card, "todo": todo, "count": len(todo), "done": 0, "new": 0,
            "failed": 0, "total": len(pictures), "folder": folder,
        }
        self.report(f"Karte {card}: {len(pictures)} Fotos, davon {len(todo)} neu")
        if not todo:
            self._finish()
            return
        self._show("kopiert", "Karte wird kopiert. Nicht entnehmen!")

    def _copy_next(self) -> None:
        job = self.job
        source, size, mtime = job["todo"].pop(0)
        temporary = self.running / f"{job['done']}-{source.name}"
        try:
            shutil.copyfile(source, temporary)
            if temporary.stat().st_size != size:
                raise OSError(errno.EIO, "unvollständig kopiert")
            os.utime(temporary, (mtime, mtime))
            target = job["folder"] / source.relative_to(job["card"] / "DCIM")
            target.parent.mkdir(parents=True, exist_ok=True)
            os.rename(temporary, target)
        except OSError as error:
            temporary.unlink(missing_ok=True)
            if job["identity"] not in self._present():
                self._abort()
                return
            if error.errno == errno.ENOSPC:
                self.job = None
                self._done_with(job["identity"], "fehler", "Der Speicher des Laptops ist voll.")
                return
            self.report(f"{source.name} nicht lesbar: {error}")
            job["failed"] += 1
        else:
            job["new"] += 1
            self._remember(_key(source.name, size, mtime))
            self._count(photos=1)
        job["done"] += 1
        if job["todo"]:
            self._show("kopiert", "Karte wird kopiert. Nicht entnehmen!")
        else:
            self._finish()

    def _finish(self) -> None:
        job, self.job = self.job, None
        self._count(cards=1)
        if job["failed"]:
            state, text = "fehler", (
                f"{job['failed']} Foto(s) auf der Karte sind nicht lesbar, die übrigen wurden kopiert. "
                "Karte nicht formatieren und dem Veranstalter zeigen."
            )
        else:
            state, text = "fertig", "Fertig. Die Karte kann entnommen werden."
        self.finished.add(job["identity"])
        self._show(state, text, job)
        self.report(f"{text} ({job['new']} neu)")

    def _abort(self) -> None:
        job, self.job = self.job, None
        shutil.rmtree(self.running, ignore_errors=True)
        self.running.mkdir(parents=True, exist_ok=True)
        self.pulled = True
        self._show("fehler", "Die Karte wurde zu früh entnommen. Bitte noch einmal einstecken.", job)
        self.report("Karte zu früh entnommen")

    def _done_with(self, identity, state: str, text: str) -> None:
        self.finished.add(identity)
        self._show(state, text)
        self.report(text)

    # --- Merken, Zählen, Anzeigen ---

    def _remember(self, key: str) -> None:
        self.known.add(key)
        try:
            with self.memory.open("a", encoding="utf-8") as handle:
                handle.write(key + "\n")
        except OSError as error:
            self.report(f"Merkliste der Karten nicht beschreibbar: {error}")

    def _today(self) -> dict:
        today = f"{datetime.now():%Y-%m-%d}"
        try:
            data = json.loads((self.data / "karten-heute.json").read_text(encoding="utf-8"))
            if data["datum"] == today:
                return {"datum": today, "karten": int(data["karten"]), "fotos": int(data["fotos"])}
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return {"datum": today, "karten": 0, "fotos": 0}

    def _count(self, cards: int = 0, photos: int = 0) -> None:
        today = self._today()
        today["karten"] += cards
        today["fotos"] += photos
        try:
            (self.data / "karten-heute.json").write_text(json.dumps(today), encoding="utf-8")
        except OSError:
            pass

    def _waiting(self) -> dict:
        return {"zustand": "warten", "text": "Bitte Karte einstecken", "fertig": 0, "zu_kopieren": 0, "gesamt": 0, "neu": 0}

    def _show(self, state: str, text: str, job: dict | None = None) -> None:
        job = job or self.job or {}
        self.status = {
            "zustand": state, "text": text, "fertig": job.get("done", 0), "zu_kopieren": job.get("count", 0),
            "gesamt": job.get("total", 0), "neu": job.get("new", 0),
        }
        self._write()

    def _write(self) -> None:
        today = self._today()
        try:
            free = shutil.disk_usage(self.data).free / 1e9
        except OSError:
            free = 0
        status = {
            **self.status, **self.extra, "karten_heute": today["karten"], "fotos_heute": today["fotos"],
            "frei_gb": round(free),
        }
        target = self.data / "logs" / "karte.json"
        try:
            temporary = target.with_name("karte.json.tmp")
            temporary.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")
            os.replace(temporary, target)
        except OSError:
            pass  # Windows: wird gerade gelesen, beim nächsten Schritt erneut
