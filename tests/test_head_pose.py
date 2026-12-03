"""Head pose (backend/core/head_pose.py).

The test builds a face from the same 3D model the estimator uses, turns it by a
known angle, projects it onto a 640x480 "camera image" with OpenCV, and checks
that the estimator finds that angle again.
"""

import cv2
import numpy as np
import pytest

from backend.core.head_pose import LANDMARK_IDS, MODEL_POINTS, HeadPoseEstimator

W, H = 640, 480


def face_points(pitch=0.0, yaw=0.0, distance=2500.0):
    """All 478 face-mesh points (only the 6 used ones matter) for a head turned
    by pitch / yaw degrees, about 'distance' mm in front of the camera."""
    rx, ry = np.radians(pitch), np.radians(yaw)
    rot_x = np.array([[1, 0, 0], [0, np.cos(rx), -np.sin(rx)], [0, np.sin(rx), np.cos(rx)]])
    rot_y = np.array([[np.cos(ry), 0, np.sin(ry)], [0, 1, 0], [-np.sin(ry), 0, np.cos(ry)]])
    rvec, _ = cv2.Rodrigues(rot_x @ rot_y)
    camera = np.array([[W, 0, W / 2], [0, W, H / 2], [0, 0, 1]], dtype=np.float64)
    projected, _ = cv2.projectPoints(MODEL_POINTS, rvec, np.array([0, 0, distance], dtype=np.float64),
                                     camera, np.zeros((4, 1)))
    points = np.zeros((478, 2))
    points[LANDMARK_IDS] = projected.reshape(-1, 2)
    return points


def test_looking_straight_gives_zero_angles():
    pitch, yaw, _ = HeadPoseEstimator().estimate(face_points(0, 0), W, H)
    assert pitch == pytest.approx(0, abs=1)
    assert yaw == pytest.approx(0, abs=1)


@pytest.mark.parametrize("yaw", [-40, -20, 15, 35])
def test_turning_the_head_is_measured(yaw):
    _, measured, _ = HeadPoseEstimator().estimate(face_points(0, yaw), W, H)
    assert measured == pytest.approx(yaw, abs=2)


@pytest.mark.parametrize("pitch", [-15, 10, 30])
def test_looking_up_or_down_is_measured(pitch):
    measured, _, _ = HeadPoseEstimator().estimate(face_points(pitch, 0), W, H)
    assert measured == pytest.approx(pitch, abs=2)


def test_classify_uses_the_thresholds():
    e = HeadPoseEstimator(yaw_threshold=25, pitch_down_threshold=20)
    assert e.classify(0, 0) == "Forward"
    assert e.classify(0, 24) == "Forward"
    assert e.classify(0, 30) == "Side"
    assert e.classify(0, -30) == "Side"
    assert e.classify(25, 0) == "Down"
    assert e.classify(-25, 0) == "Forward"        # looking up is not "Down"
    assert e.classify(25, 30) == "Side"           # turning wins over looking down


def test_estimated_pose_is_classified_correctly():
    e = HeadPoseEstimator()
    assert e.classify(*e.estimate(face_points(0, 40), W, H)[:2]) == "Side"
    assert e.classify(*e.estimate(face_points(30, 0), W, H)[:2]) == "Down"
    assert e.classify(*e.estimate(face_points(5, 5), W, H)[:2]) == "Forward"


def test_calibrate_makes_the_current_pose_forward():
    e = HeadPoseEstimator()
    e.estimate(face_points(12, -10), W, H)     # the driver's normal position is a bit off
    e.calibrate()
    pitch, yaw, _ = e.estimate(face_points(12, -10), W, H)
    assert pitch == pytest.approx(0, abs=1)
    assert yaw == pytest.approx(0, abs=1)