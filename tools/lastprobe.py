"""Misst, wie schnell die Fotowand mit sehr vielen Fotos ist: uv run python tools/lastprobe.py [Anzahl ...]"""

import cProfile
import hashlib
import io
import json
import os
import pstats
import shutil
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from PIL import Image

from fotowand.filter import tuning
from fotowand.server.app import Wall


def jpg(size, seed):
    noise = np.random.default_rng(seed).integers(0, 255, (size[1] // 8, size[0] // 8, 3), np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(noise).resize(size).save(buffer, "JPEG")
    return buffer.getvalue()


def prepare(folder: Path, count: int) -> None:
    data = folder / "data"
    for name in ("freigegeben", "cache", "aussortiert", "messwerte"):
        (data / name).mkdir(parents=True)
    (folder / "config.toml").write_text("", encoding="utf-8")
    base = jpg((640, 480), 1)
    values = {"sharpness": 1.0, "exposure": {"mean": 90.0, "dark": 0.0, "bright": 0.0}, "faces": [], "relevant": []}
    entries = []
    for i in range(count):
        content = base + i.to_bytes(8, "big")
        photo = data / "freigegeben" / f"{i:06}.jpg"
        photo.write_bytes(content)
        key = hashlib.sha256(content).hexdigest()[:20]
        for kind in ("gross", "klein", "grund"):
            os.link(photo, data / "cache" / f"{key}_{kind}.jpg")
        entries.append({"id": key, "name": photo.name, "w": 1920, "h": 1280, "status": "frei", "released": 1.7e9 + i})
        if i % 2 == 0:  # halb so viele aussortierte
            os.link(photo, data / "aussortiert" / photo.name)
            record = {"name": photo.name, "datei": photo.name, "gruende": ["Unscharf"], "messwerte": values,
                      "phash": i * 2654435761 % (1 << 63), "zeit": 1.7e9 + i * 7}
            (data / "messwerte" / f"{i:064x}.json").write_text(json.dumps(record), encoding="utf-8")
    state = {"modus": "automatisch", "pause": False, "nur_logo": False, "fotos": entries}
    (data / "state.json").write_text(json.dumps(state), encoding="utf-8")
    with (data / "serien.jsonl").open("w", encoding="utf-8") as handle:
        for i in range(count):
            handle.write(json.dumps({"phash": i * 40503 % (1 << 63), "time": 1.7e9 + i * 7, "name": "x"}) + "\n")


def seconds(action) -> float:
    start = time.perf_counter()
    action()
    return time.perf_counter() - start


def measure(count: int, profile: bool = False) -> None:
    folder = Path(tempfile.mkdtemp(prefix="fotowand-last-"))
    try:
        prepare(folder, count)
        wall = Wall(folder / "config.toml", None, "1")
        wall.tick()
        wall.tick()
        wall = Wall(folder / "config.toml", None, "1")  # zweiter Start, wie nach einem Neustart
        first = seconds(lambda: (wall.tick(), wall.tick()))
        steady = sorted(seconds(wall.tick) for _ in range(9))[4]
        display = wall.display_state("1")
        regie = wall.operator_state()
        state_time = seconds(lambda: (json.dumps(wall.display_state("1")), json.dumps(wall.operator_state())))
        (folder / "data/freigegeben/neu.jpg").write_bytes(jpg((2560, 1707), 7))
        wall.tick()
        add = seconds(wall.tick)
        cfg = wall.config.filter
        tuning.preview(wall.data, cfg)
        preview = seconds(lambda: tuning.preview(wall.data, cfg))
        lenient = tuning.apply_values(cfg, {"min_schaerfe": 0})
        plan = seconds(lambda: tuning.plan(wall.data, lenient))
        print(
            f"{count:>6} Fotos | Einlesen nach Neustart {first:.2f} s | Ordnerprüfung {steady * 1000:.0f} ms | "
            f"neues Foto {add:.2f} s | Stände {state_time * 1000:.0f} ms, Display {len(json.dumps(display)) / 1024:.0f} KB, "
            f"Regie {len(json.dumps(regie)) / 1024:.0f} KB | Vorschau {preview * 1000:.0f} ms | Neu prüfen planen {plan:.1f} s",
            flush=True,
        )
        if profile:
            profiler = cProfile.Profile()
            profiler.enable()
            for _ in range(5):
                wall.tick()
            profiler.disable()
            pstats.Stats(profiler).sort_stats("tottime").print_stats(8)
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    for argument in sys.argv[1:] or ["1000", "5000", "10000"]:
        measure(int(argument.rstrip("p")), argument.endswith("p"))
