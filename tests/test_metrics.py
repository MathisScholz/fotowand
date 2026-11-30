from pathlib import Path

import cv2
import numpy as np
import pytest
from PIL import Image

from fotowand.config import FilterConfig
from fotowand.filter.metrics import exposure, sharpest_area, sharpness


def chessboard(size=256, square=8):
    y, x = np.indices((size, size))
    gray = (((x // square) + (y // square)) % 2 * 200 + 20).astype(np.uint8)
    return np.dstack([gray] * 3)


def test_blur_lowers_sharpness():
    board = chessboard()
    assert sharpness(board) > 5 * sharpness(cv2.GaussianBlur(board, (0, 0), 3))


def test_sharpness_does_not_depend_on_resolution():
    board = chessboard()
    big = cv2.resize(board, (1024, 1024), interpolation=cv2.INTER_NEAREST)
    assert sharpness(big) == pytest.approx(sharpness(board), rel=0.25)


@pytest.mark.parametrize("width", [80, 110, 170])
def test_small_sharp_face_counts_as_sharp_and_blurred_one_does_not(width):
    with Image.open(Path(__file__).parent / "fixtures/astronaut.png") as image:
        head = np.asarray(image.convert("RGB").crop((165, 60, 285, 200)))
    small = cv2.resize(head, (width, round(width * 140 / 120)), interpolation=cv2.INTER_AREA)
    assert sharpness(small) > FilterConfig().min_schaerfe
    assert sharpness(small) > 5 * sharpness(cv2.GaussianBlur(small, (0, 0), 1.5))


def test_sharpest_area_finds_a_single_sharp_tile():
    image = np.full((1024, 1024, 3), 120, np.uint8)
    image[256:512, 512:768] = chessboard(square=32)
    assert sharpest_area(image) > 3 * sharpness(image)


def test_exposure_of_black_white_and_both():
    black = np.zeros((10, 10, 3), np.uint8)
    white = np.full((10, 10, 3), 255, np.uint8)
    assert exposure([black]).dark == 1.0
    assert exposure([white]).bright == 1.0
    both = exposure([black, white])
    assert (both.dark, both.bright, both.mean) == (0.5, 0.5, 127.5)


def test_tiny_regions_do_not_fail():
    dot = np.zeros((1, 1, 3), np.uint8)
    assert sharpness(dot) == 0.0
    assert sharpest_area(dot) == 0.0
    assert exposure([dot]).dark == 1.0
