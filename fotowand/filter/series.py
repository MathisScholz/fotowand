from dataclasses import dataclass

import imagehash
import numpy as np
from PIL import Image


@dataclass(frozen=True)
class Shot:
    key: str
    time: float
    phash: int
    score: int
    accepted: bool


def photo_hash(image: np.ndarray) -> int:
    return int(str(imagehash.phash(Image.fromarray(np.ascontiguousarray(image)))), 16)


def group_series(shots: list[Shot], window_s: float, max_distance: int) -> list[list[Shot]]:
    groups: list[list[Shot]] = []
    open_groups: list[list[Shot]] = []
    for shot in sorted(shots, key=lambda s: (s.time, s.key)):
        open_groups = [g for g in open_groups if shot.time - g[-1].time <= window_s]
        for group in open_groups:
            if any(bin(shot.phash ^ other.phash).count("1") <= max_distance for other in group):
                group.append(shot)
                break
        else:
            group = [shot]
            groups.append(group)
            open_groups.append(group)
    return groups


def winner(group: list[Shot]) -> Shot | None:
    candidates = [shot for shot in group if shot.accepted]
    return min(candidates, key=lambda s: (-s.score, s.time, s.key), default=None)
