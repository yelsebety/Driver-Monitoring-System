"""The camera in My dashboard: backend/core/frame_processor.py.

The models are replaced by stand-ins (a face with chosen eyes and head angle,
and chosen YOLO boxes), and the clock is moved by hand, so every rule can be
checked quickly: the same rules as the camera program.
"""

import time

import numpy as np
import pytest

from backend.core.camera import load_config
from backend.core.face_mesh import LEFT_EYE, RIGHT_EYE
from backend.core.frame_processor import NO_FACE_END_SECONDS, FrameProcessor
from tests.test_head_pose import face_points

FRAME = np.zeros((480, 640, 3), dtype=np.uint8)


def driver_face(opening=9.0):
    """A face looking straight at the camera; eyes 30 px wide, 'opening' px open
    (9 -> EAR 0.30 open, 2 -> EAR 0.07 closed); lips in the middle of the face."""
    points = face_points(0, 0)
    for eye, x0 in ((RIGHT_EYE, 280.0), (LEFT_EYE, 330.0)):
        w, h = 30.0, opening / 2
        points[eye] = [[x0, 200], [x0 + w / 3, 200 - h], [x0 + 2 * w / 3, 200 - h],
                       [x0 + w, 200], [x0 + 2 * w / 3, 200 + h], [x0 + w / 3, 200 + h]]
    points[[13, 14]] = [[320, 280], [320, 290]]
    used = points[np.any(points != 0, axis=1)]
    points[np.all(points == 0, axis=1)] = used.mean(axis=0)     # unused points: inside the face
    return points


class FakeMesh:
    def __init__(self):
        self.face = driver_face()

    def process(self, frame):
        return self.face


class FakeDetector:
    def __init__(self):
        self.boxes = []

    def detect(self, frame):
        return self.boxes


class FakeModels:
    def __init__(self):
        self.cfg = load_config()
        self.face_mesh = FakeMesh()
        self.object_detector = FakeDetector()
        self.face_recognizer = None


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    return now


def run(proc, clock, seconds, step=0.1):
    out = None
    for _ in range(int(seconds / step)):
        clock[0] += step
        out = proc.process(FRAME)
        if out["end"]:
            break
    return out


def test_attentive_driver_is_normal_and_silent(clock):
    proc = FrameProcessor(FakeModels(), "d1", "Ali")
    out = run(proc, clock, 3)
    assert out["behavior"] == "Normal" and out["play"] is None
    assert out["ear"] == pytest.approx(0.30, abs=0.01)
    assert out["row"]["head_pose"] == "Forward" and out["end"] is None


def test_closed_eyes_become_drowsy_and_say_wake_up(clock):
    models = FakeModels()
    proc = FrameProcessor(models, "d1", "Ali")
    run(proc, clock, 1)
    models.face_mesh.face = driver_face(opening=2.0)
    played = []
    for _ in range(25):                       # 2.5 s with closed eyes
        clock[0] += 0.1
        out = proc.process(FRAME)
        played.append(out["play"])
    assert out["behavior"] == "Drowsy" and out["row"]["alert"] is True
    assert "drowsy.wav" in played             # the browser plays the clip once
    assert played.count("drowsy.wav") == 1


def test_phone_at_the_face_is_using_phone(clock):
    models = FakeModels()
    proc = FrameProcessor(models, "d1", "Ali")
    models.object_detector.boxes = [{"label": "cell phone", "conf": 0.8, "box": (360, 180, 420, 300)}]
    out = run(proc, clock, 2)
    assert out["behavior"] == "Using Phone"
    assert out["boxes"][0]["label"] == "cell phone" and out["confidence"] == pytest.approx(0.8)


def test_no_face_for_15_seconds_ends_the_session(clock):
    models = FakeModels()
    proc = FrameProcessor(models, "d1", "Ali")
    models.face_mesh.face = None
    out = run(proc, clock, NO_FACE_END_SECONDS - 1)
    assert out["end"] is None and out["row"]["ear"] is None and out["row"]["head_pose"] == "Away"
    out = run(proc, clock, 2)
    assert out["end"] == "face_missing_timeout"


def test_eyes_closed_25_seconds_calls_for_help_once(clock):
    models = FakeModels()
    proc = FrameProcessor(models, "d1", "Ali")
    models.face_mesh.face = driver_face(opening=2.0)
    alarms = 0
    for _ in range(300):                      # 30 s
        clock[0] += 0.1
        out = proc.process(FRAME)
        alarms += out["emergency"]
    assert alarms == 1 and out["emergency_banner"]


def test_without_enrolled_faces_there_is_no_face_check(clock):
    proc = FrameProcessor(FakeModels(), "d1", "Ali", embeddings=[])
    assert proc.verifier is None
    assert run(proc, clock, 1)["verification_status"] is None
