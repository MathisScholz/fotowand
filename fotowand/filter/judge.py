from dataclasses import dataclass

import numpy as np

from fotowand.config import FilterConfig
from fotowand.filter.faces import Face
from fotowand.filter.metrics import Exposure, exposure, sharpest_area, sharpness


@dataclass(frozen=True)
class Analysis:
    sharpness: float
    exposure: Exposure
    faces: tuple[Face, ...]
    relevant: tuple[Face, ...]


@dataclass(frozen=True)
class Verdict:
    accepted: bool
    score: int
    reasons: tuple[str, ...]


def analyse(image: np.ndarray, faces: list[Face], cfg: FilterConfig) -> Analysis:
    long_edge = max(image.shape[:2])
    relevant = tuple(face for face in faces if face.box[3] / long_edge >= cfg.min_gesicht)
    crops = [image[y:y + h, x:x + w] for x, y, w, h in (face.box for face in relevant)]
    crops = [crop for crop in crops if crop.size]
    if crops:
        return Analysis(max(sharpness(c) for c in crops), exposure(crops), tuple(faces), relevant)
    return Analysis(sharpest_area(image), exposure([image]), tuple(faces), relevant)


def _ratio(value: float, limit: float) -> float:
    if limit <= 0:
        return 1.0 if value > 0 else 0.0
    return min(value / limit, 1.0)


def judge(a: Analysis, cfg: FilterConfig) -> Verdict:
    reasons = []
    min_sharpness = cfg.min_schaerfe_gesicht if a.relevant else cfg.min_schaerfe
    if a.sharpness < min_sharpness:
        reasons.append("Unscharf")

    blinks = [(number, face.blink) for number, face in enumerate(a.relevant, 1) if face.blink is not None]
    closed = [number for number, blink in blinks if blink > cfg.max_blinzeln]
    if closed and len(closed) / len(blinks) > cfg.max_anteil_augen_zu:
        reasons.extend(f"Augen zu (Person {number})" for number in closed)

    if a.exposure.dark > cfg.max_anteil_dunkel or a.exposure.mean < cfg.min_helligkeit:
        reasons.append("Unterbelichtet")
    if a.exposure.bright > cfg.max_anteil_hell:
        reasons.append("Überbelichtet")

    parts = [
        (cfg.gewicht_schaerfe, _ratio(a.sharpness, 2 * min_sharpness) if min_sharpness > 0 else 1.0),
        (cfg.gewicht_belichtung, 1 - max(
            _ratio(a.exposure.dark, cfg.max_anteil_dunkel),
            _ratio(a.exposure.bright, cfg.max_anteil_hell),
        )),
    ]
    if a.relevant:
        parts.append((cfg.gewicht_gesichter, min(len(a.relevant) / 5, 1.0)))
        if blinks:
            parts.append((cfg.gewicht_augen, 1 - len(closed) / len(blinks)))
        smiles = [face.smile for face in a.relevant if face.smile is not None]
        if smiles:
            parts.append((cfg.gewicht_laecheln, sum(smiles) / len(smiles)))

    total = sum(weight for weight, _ in parts)
    score = round(100 * sum(weight * value for weight, value in parts) / total) if total > 0 else 0
    if not reasons and score < cfg.min_punktzahl:
        reasons.append("Punktzahl unter Mindestwert")
    return Verdict(not reasons, score, tuple(reasons))
