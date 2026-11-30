import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from fotowand.config import FilterConfig
from fotowand.filter.judge import Analysis, analyse, judge
from fotowand.filter.photo import BrokenPhoto, find_photos, load_photo
from fotowand.filter.report import thumbnail
from fotowand.filter.series import Shot, group_series, photo_hash, winner


@dataclass(frozen=True)
class Result:
    name: str
    accepted: bool
    reasons: tuple[str, ...]
    score: int | None
    series: int | None
    analysis: Analysis | None
    thumb: str | None
    seconds: float
    time: float


def _failed(name: str, reason: str, seconds: float, taken: float) -> Result:
    return Result(name, False, (reason,), None, None, None, None, seconds, taken)


def run_test(
    folder: Path, cfg: FilterConfig, analyzer, progress: Callable[[int, int, str], None] | None = None
) -> list[Result]:
    results: dict[str, Result] = {}
    shots: list[Shot] = []
    paths = find_photos(folder)
    for done, path in enumerate(paths, 1):
        name = path.relative_to(folder).as_posix()
        if progress:
            progress(done, len(paths), name)
        start = time.perf_counter()
        taken = 0.0
        try:
            photo = load_photo(path, cfg.analyse_kante)
            taken = photo.time
            analysis = analyse(photo.image, analyzer.find(photo.image), cfg)
            verdict = judge(analysis, cfg)
            phash = photo_hash(photo.image)
            seconds = time.perf_counter() - start
            # Nur die bewerteten Gesichter zeichnen, damit "Person N" zu den Nummern passt.
            thumb = thumbnail(photo.image, analysis.relevant, 360)
        except BrokenPhoto:
            results[name] = _failed(name, "defekt", time.perf_counter() - start, taken)
            continue
        except Exception as error:  # ein einzelnes Bild darf den Lauf nie abbrechen
            results[name] = _failed(name, f"Fehler: {error}", time.perf_counter() - start, taken)
            continue
        results[name] = Result(
            name, verdict.accepted, verdict.reasons, verdict.score, None, analysis, thumb, seconds, taken
        )
        shots.append(Shot(name, taken, phash, verdict.score, verdict.accepted))

    groups = [g for g in group_series(shots, cfg.serien_fenster_s, cfg.serien_abstand) if len(g) > 1]
    for number, group in enumerate(groups, 1):
        best = winner(group)
        for shot in group:
            result = replace(results[shot.key], series=number)
            if result.accepted and shot.key != best.key:
                result = replace(result, accepted=False, reasons=(f"Serie: besser ist {best.key}",))
            results[shot.key] = result
    return sorted(results.values(), key=lambda r: (r.time, r.name))
