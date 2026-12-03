"""Face enrollment from photos: checks each photo and turns it into an embedding.

Used by POST /drivers/{driver_id}/face-embeddings/photos (Admin only).

For every uploaded photo:
  1. it must be a readable image (JPG/PNG)
  2. it must contain EXACTLY ONE face (YuNet)
  3. the face must be big enough (at least MIN_FACE_PIXELS wide)
  4. SFace turns the face into 128 numbers (the embedding)
  5. the face must NOT match another driver: otherwise the wrong person would
     be enrolled, and recognition could later mix the two drivers up

Photos are only read in memory: they are never saved, only the 128 numbers are.
"""

from pathlib import Path
from threading import Lock

import cv2
import numpy as np

from backend.app.config import PROJECT_ROOT
from backend.core.face_recognition import FaceRecognizer

MIN_FACE_PIXELS = 60          # smaller faces give unreliable embeddings
DETECTION_SCORE = 0.6         # YuNet confidence needed to count as a face
# Same value as RECOGNITION_THRESHOLD in backend/main.py: two faces this
# similar would be recognized as the same person by the camera
SAME_PERSON_THRESHOLD = 0.55

MODELS = PROJECT_ROOT / "models"

_recognizer = None
_lock = Lock()


def get_recognizer() -> FaceRecognizer:
    """Loads YuNet + SFace once (the first enrollment takes a few seconds)."""
    global _recognizer
    with _lock:
        if _recognizer is None:
            _recognizer = FaceRecognizer(
                yunet_model=MODELS / "face_detection_yunet_2023mar.onnx",
                sface_model=MODELS / "face_recognition_sface_2021dec.onnx",
                threshold=SAME_PERSON_THRESHOLD,
            )
        return _recognizer


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def photo_to_embedding(image_bytes: bytes) -> tuple[np.ndarray | None, str | None]:
    """Returns (embedding, None) if the photo is usable, or (None, reason) if not."""
    image = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None, "not a readable image (use JPG or PNG)"

    recognizer = get_recognizer()
    height, width = image.shape[:2]
    with _lock:                                   # OpenCV models are not thread-safe
        recognizer.detector.setInputSize((width, height))
        _, faces = recognizer.detector.detect(image)

    faces = [] if faces is None else [f for f in faces if f[-1] >= DETECTION_SCORE]
    if len(faces) == 0:
        return None, "no face found"
    if len(faces) > 1:
        return None, f"{len(faces)} faces found - the photo must show only the driver"

    face = faces[0]
    face_width, face_height = int(face[2]), int(face[3])
    if min(face_width, face_height) < MIN_FACE_PIXELS:
        return None, (f"face too small ({face_width}x{face_height} pixels, "
                      f"at least {MIN_FACE_PIXELS} needed) - use a closer photo")

    with _lock:
        aligned = recognizer.recognizer.alignCrop(image, face)
        embedding = recognizer.recognizer.feature(aligned).flatten().astype(np.float32)
    return embedding, None


def find_other_driver_match(embedding: np.ndarray, others: list[tuple]) -> tuple | None:
    """others = [(driver_id, full_name, embedding), ...] of OTHER drivers.
    Returns (full_name, score) of the most similar one if it is the same person."""
    best = None
    for _, name, other in others:
        score = cosine(embedding, np.asarray(other, dtype=np.float32))
        if score >= SAME_PERSON_THRESHOLD and (best is None or score > best[1]):
            best = (name, score)
    return best