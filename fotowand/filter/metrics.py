from dataclasses import dataclass

import cv2
import numpy as np

SHARPNESS_WIDTH = 256


@dataclass(frozen=True)
class Exposure:
    mean: float
    dark: float
    bright: float


def _gray(region: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(np.ascontiguousarray(region), cv2.COLOR_RGB2GRAY)


def sharpness(region: np.ndarray) -> float:
    gray = _gray(region)
    height, width = gray.shape
    # Nur verkleinern: Vergrößern glättet und ließe scharfe kleine Gesichter unscharf wirken.
    if width > SHARPNESS_WIDTH:
        new_height = max(1, round(height * SHARPNESS_WIDTH / width))
        gray = cv2.resize(gray, (SHARPNESS_WIDTH, new_height), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def sharpest_area(image: np.ndarray, grid: int = 4) -> float:
    height, width = image.shape[:2]
    ys = np.linspace(0, height, grid + 1, dtype=int)
    xs = np.linspace(0, width, grid + 1, dtype=int)
    tiles = (
        image[top:bottom, left:right]
        for top, bottom in zip(ys, ys[1:])
        for left, right in zip(xs, xs[1:])
    )
    return max((sharpness(tile) for tile in tiles if tile.size), default=0.0)


def exposure(regions: list[np.ndarray]) -> Exposure:
    pixels = np.concatenate([_gray(region).ravel() for region in regions])
    return Exposure(float(pixels.mean()), float((pixels <= 5).mean()), float((pixels >= 250).mean()))
