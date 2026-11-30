from pathlib import Path

import cv2
import mediapipe as mp
import numpy as np
from mediapipe.tasks.python import BaseOptions, vision

MODELS = Path(__file__).parent.parent / "models"
BLACK = np.zeros((480, 640, 3), np.uint8)


def test_landmarker_loads_from_bytes():
    options = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_buffer=(MODELS / "face_landmarker.task").read_bytes()),
        output_face_blendshapes=True,
        running_mode=vision.RunningMode.IMAGE,
    )
    with vision.FaceLandmarker.create_from_options(options) as landmarker:
        result = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=BLACK))
    assert result.face_landmarks == []


def test_yunet_loads():
    model = np.frombuffer((MODELS / "face_detection_yunet_2023mar.onnx").read_bytes(), np.uint8)
    detector = cv2.FaceDetectorYN.create("onnx", model, np.empty(0, np.uint8), (640, 480))
    _, faces = detector.detect(BLACK)
    assert faces is None
