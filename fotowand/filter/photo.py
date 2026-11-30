from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

EXIF_IFD = 0x8769
DATE_TIME_ORIGINAL = 36867
SUBSEC_TIME_ORIGINAL = 37521


class BrokenPhoto(Exception):
    pass


@dataclass(frozen=True)
class Photo:
    path: Path
    image: np.ndarray
    time: float
    time_from_exif: bool


def find_photos(folder: Path) -> list[Path]:
    found = (
        path for path in folder.rglob("*")
        if path.suffix.lower() in (".jpg", ".jpeg")
        and not any(part.startswith(".") for part in path.relative_to(folder).parts)
        and path.is_file()
    )
    # gleiche Reihenfolge auf Mac und Windows
    return sorted(found, key=lambda path: path.relative_to(folder).as_posix())


def _exif_time(image: Image.Image) -> float | None:
    try:
        exif = image.getexif().get_ifd(EXIF_IFD)
        taken = datetime.strptime(str(exif[DATE_TIME_ORIGINAL]).strip("\x00 "), "%Y:%m:%d %H:%M:%S")
        seconds = taken.timestamp()
    except Exception:  # fehlende oder unsinnige Metadaten dürfen nie zum Abbruch führen
        return None
    subsec = str(exif.get(SUBSEC_TIME_ORIGINAL, "")).strip("\x00 ")
    return seconds + (float(f"0.{subsec}") if subsec.isdecimal() else 0.0)


def capture_time(path: Path) -> float:
    """Aufnahmezeit ohne das Bild zu dekodieren; für die Reihenfolge."""
    try:
        with Image.open(path) as image:
            taken = _exif_time(image)
    except Exception:
        taken = None
    if taken is not None:
        return taken
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _is_cut_off(path: Path) -> bool:
    """Beim Kopieren (Windows) vorab angelegt: Nullen am Ende und davor keine JPEG-Endmarke."""
    with path.open("rb") as handle:
        position = handle.seek(0, 2)
        tail = b""
        padded = False
        while position and len(tail) < 2:
            step = min(position, 65536)
            position -= step
            handle.seek(position)
            block = handle.read(step) + tail
            tail = block.rstrip(b"\0")
            padded = padded or len(tail) < len(block)
    return padded and not tail.endswith(b"\xff\xd9")


def load_photo(path: Path, max_edge: int) -> Photo:
    try:
        mtime = path.stat().st_mtime
        if _is_cut_off(path):
            raise BrokenPhoto("Datei ist unvollständig")
        with Image.open(path) as image:
            taken = _exif_time(image)
            # Quadratisch angefragt: breite Fotos werden voll dekodiert, nur so bleiben die Messwerte stabil
            image.draft("RGB", (max_edge, max_edge))
            upright = ImageOps.exif_transpose(image).convert("RGB")
        upright.thumbnail((max_edge, max_edge))
        pixels = np.asarray(upright)
    except Exception as error:  # Pillow meldet defekte Dateien mit sehr verschiedenen Fehlern
        raise BrokenPhoto(f"{path.name}: {error}") from error
    return Photo(path, pixels, taken if taken is not None else mtime, taken is not None)
