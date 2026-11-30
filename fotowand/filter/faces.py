import os
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision

Box = tuple[int, int, int, int]

# YuNet findet Gesichter von etwa 10 bis 300 Pixeln zuverlässig, deshalb zwei Bildgrößen.
DETECT_EDGES = (1280, 320)
CROP_MARGIN = 0.4


@contextmanager
def _quiet_native_output():
    """Die C++-Teile schreiben beim Start englische Meldungen direkt auf den Fehlerkanal.

    Echte Fehler kommen als Python-Ausnahme an und bleiben sichtbar.
    """
    sys.stderr.flush()
    saved = os.dup(2)
    try:
        with open(os.devnull, "w") as nothing:
            os.dup2(nothing.fileno(), 2)
            yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)


@dataclass(frozen=True)
class Face:
    box: Box
    blink: float | None
    smile: float | None


def expand_box(box: Box, margin: float, width: int, height: int) -> Box:
    x, y, w, h = box
    left = max(0, round(x - w * margin))
    top = max(0, round(y - h * margin))
    right = min(width, round(x + w * (1 + margin)))
    bottom = min(height, round(y + h * (1 + margin)))
    return left, top, right - left, bottom - top


def _landmark_box(landmarks, width: int, height: int) -> Box:
    xs = [min(max(point.x, 0.0), 1.0) * width for point in landmarks]
    ys = [min(max(point.y, 0.0), 1.0) * height for point in landmarks]
    left, top = round(min(xs)), round(min(ys))
    return left, top, round(max(xs)) - left, round(max(ys)) - top


def _scores(blendshapes) -> tuple[float, float]:
    values = {shape.category_name: shape.score for shape in blendshapes}
    blink = min(values["eyeBlinkLeft"], values["eyeBlinkRight"])
    smile = (values["mouthSmileLeft"] + values["mouthSmileRight"]) / 2
    return blink, smile


class FaceAnalyzer:
    def __init__(self, variant: str, models_dir: Path, max_faces: int = 30):
        if variant not in ("ganz", "ausschnitt"):
            raise ValueError(f"Unbekannte Variante: {variant}")
        self.variant = variant
        self.max_faces = max_faces
        with _quiet_native_output():
            self._load(models_dir)
            # Einmal vorab rechnen: auch die Meldungen des ersten Bildes fallen dann hier an
            empty = np.zeros((240, 320, 3), np.uint8)
            self._landmarks(empty)
            if self._detector is not None:
                self._detect_boxes(empty)

    def _load(self, models_dir: Path) -> None:
        options = vision.FaceLandmarkerOptions(
            # Als Bytes laden: Pfade mit Umlauten scheitern unter Windows
            base_options=BaseOptions(model_asset_buffer=(models_dir / "face_landmarker.task").read_bytes()),
            running_mode=vision.RunningMode.IMAGE,
            num_faces=self.max_faces if self.variant == "ganz" else 3,
            output_face_blendshapes=True,
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(options)
        self._detector = None
        if self.variant == "ausschnitt":
            model = np.frombuffer((models_dir / "face_detection_yunet_2023mar.onnx").read_bytes(), np.uint8)
            self._detector = cv2.FaceDetectorYN.create(
                "onnx", model, np.empty(0, np.uint8), (320, 320), score_threshold=0.7
            )

    def close(self) -> None:
        self._landmarker.close()

    def find(self, image: np.ndarray) -> list[Face]:
        if self.variant == "ganz":
            faces = self._find_whole(image)
        else:
            faces = [self._inspect(image, box) for box in self._detect_boxes(image)]
        return sorted(faces, key=lambda face: face.box[0])

    def _landmarks(self, image: np.ndarray):
        data = np.ascontiguousarray(image)
        return self._landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=data))

    def _find_whole(self, image: np.ndarray) -> list[Face]:
        height, width = image.shape[:2]
        result = self._landmarks(image)
        return [
            Face(_landmark_box(points, width, height), *_scores(shapes))
            for points, shapes in zip(result.face_landmarks, result.face_blendshapes)
        ]

    def _detect_boxes(self, image: np.ndarray) -> list[Box]:
        height, width = image.shape[:2]
        bgr = cv2.cvtColor(np.ascontiguousarray(image), cv2.COLOR_RGB2BGR)
        boxes: list[list[float]] = []
        scores: list[float] = []
        for scale in sorted({min(1.0, edge / max(width, height)) for edge in DETECT_EDGES}):
            size = (max(1, round(width * scale)), max(1, round(height * scale)))
            small = cv2.resize(bgr, size, interpolation=cv2.INTER_AREA) if scale < 1 else bgr
            self._detector.setInputSize(size)
            _, found = self._detector.detect(small)
            for row in found if found is not None else []:
                boxes.append([float(value) / scale for value in row[:4]])
                scores.append(float(row[-1]))
        if not boxes:
            return []
        keep = np.array(cv2.dnn.NMSBoxes(boxes, scores, 0.0, 0.3)).ravel()
        clipped = (expand_box(tuple(boxes[i]), 0.0, width, height) for i in keep)
        usable = [box for box in clipped if box[2] > 0 and box[3] > 0]
        return sorted(usable, key=lambda box: box[2] * box[3], reverse=True)[: self.max_faces]

    def _inspect(self, image: np.ndarray, box: Box) -> Face:
        height, width = image.shape[:2]
        left, top, w, h = expand_box(box, CROP_MARGIN, width, height)
        result = self._landmarks(image[top:top + h, left:left + w])
        # Im Ausschnitt kann ein Nachbar liegen: nur das Gesicht zählt, das zur Box passt.
        x, y, bw, bh = box
        best, best_distance = None, None
        for points, shapes in zip(result.face_landmarks, result.face_blendshapes):
            px, py, pw, ph = _landmark_box(points, w, h)
            cx, cy = left + px + pw / 2, top + py + ph / 2
            if not (x <= cx <= x + bw and y <= cy <= y + bh):
                continue
            distance = (cx - x - bw / 2) ** 2 + (cy - y - bh / 2) ** 2
            if best_distance is None or distance < best_distance:
                best, best_distance = shapes, distance
        return Face(box, *_scores(best)) if best is not None else Face(box, None, None)
