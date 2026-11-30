import cv2
import numpy as np

from fotowand.filter.series import Shot, group_series, photo_hash, winner


def shot(key, time, phash=0, score=50, accepted=True):
    return Shot(key, time, phash, score, accepted)


def keys(groups):
    return [[s.key for s in g] for g in groups]


def test_chain_within_window_is_one_group():
    groups = group_series([shot("c", 8), shot("a", 0), shot("b", 4)], 5, 10)
    assert keys(groups) == [["a", "b", "c"]]


def test_gap_larger_than_window_splits():
    assert keys(group_series([shot("a", 0), shot("b", 6)], 5, 10)) == [["a"], ["b"]]


def test_different_motifs_split():
    assert keys(group_series([shot("a", 0, 0), shot("b", 0, 0xFFFF)], 5, 10)) == [["a"], ["b"]]


def test_two_photographers_interleaved():
    shots = [shot("a1", 0, 0), shot("b1", 1, 0xFFFF), shot("a2", 2, 0), shot("b2", 3, 0xFFFF)]
    assert keys(group_series(shots, 5, 10)) == [["a1", "a2"], ["b1", "b2"]]


def test_empty_input():
    assert group_series([], 5, 10) == []


def test_winner_ignores_rejected():
    group = [shot("a", 0, score=90, accepted=False), shot("b", 1, score=60), shot("c", 2, score=70)]
    assert winner(group).key == "c"
    assert winner([shot("a", 0, accepted=False)]) is None


def test_winner_tie_takes_earlier():
    assert winner([shot("b", 1, score=70), shot("a", 0, score=70)]).key == "a"


def test_hash_is_stable_under_slight_brightening():
    rng = np.random.default_rng(3)
    image = cv2.resize(rng.integers(0, 200, (8, 8, 3), np.uint8), (400, 400), interpolation=cv2.INTER_CUBIC)
    brighter = cv2.add(image, (10, 10, 10, 0))
    assert bin(photo_hash(image) ^ photo_hash(brighter)).count("1") <= 4
