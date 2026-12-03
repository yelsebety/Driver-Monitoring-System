"""Eye Aspect Ratio (backend/core/ear_calculator.py).

EAR = (|p2-p6| + |p3-p5|) / (2 |p1-p4|)
Open eyes give about 0.25-0.35, closed eyes about 0.1; the drowsiness rule uses 0.21.
"""

import numpy as np
import pytest

from backend.core.ear_calculator import EarTracker, average_ear, eye_aspect_ratio
from backend.core.face_mesh import LEFT_EYE, RIGHT_EYE

EYE = [0, 1, 2, 3, 4, 5]   # landmark order: outer corner, top1, top2, inner corner, bottom2, bottom1


def eye_points(width=30.0, opening=9.0, x0=0.0, y0=0.0):
    """6 points of one eye: corners at (x0, y0) and (x0+width, y0),
    lids 'opening' pixels apart -> EAR = opening / width."""
    w, h = width, opening / 2
    return np.array([
        [x0, y0],
        [x0 + w / 3, y0 - h], [x0 + 2 * w / 3, y0 - h],
        [x0 + w, y0],
        [x0 + 2 * w / 3, y0 + h], [x0 + w / 3, y0 + h],
    ])


def test_open_eye_has_expected_ear():
    assert eye_aspect_ratio(eye_points(30, 9), EYE) == pytest.approx(0.30)


def test_closed_eye_is_below_the_drowsy_threshold():
    assert eye_aspect_ratio(eye_points(30, 3), EYE) == pytest.approx(0.10)
    assert eye_aspect_ratio(eye_points(30, 3), EYE) < 0.21


def test_ear_does_not_depend_on_distance_or_position():
    near = eye_aspect_ratio(eye_points(60, 18, x0=100, y0=50), EYE)
    far = eye_aspect_ratio(eye_points(15, 4.5, x0=7, y0=300), EYE)
    assert near == pytest.approx(far) == pytest.approx(0.30)


def test_average_ear_uses_both_eyes():
    points = np.zeros((478, 2))
    points[RIGHT_EYE] = eye_points(30, 9, x0=100)     # EAR 0.30
    points[LEFT_EYE] = eye_points(30, 3, x0=200)      # EAR 0.10
    assert average_ear(points) == pytest.approx(0.20)


def test_open_eyes_are_never_drowsy():
    t = EarTracker(threshold=0.21, drowsy_seconds=1.5)
    for i in range(50):
        state = t.update(0.30, now=i * 0.1)
    assert not state["eye_closed"] and not state["drowsy"]
    assert state["closed_duration"] == 0


def test_eyes_closed_long_enough_means_drowsy():
    t = EarTracker(threshold=0.21, drowsy_seconds=1.5)
    assert t.update(0.10, now=0.0)["drowsy"] is False
    assert t.update(0.10, now=1.0)["drowsy"] is False
    state = t.update(0.10, now=1.6)
    assert state["drowsy"] is True
    assert state["closed_duration"] == pytest.approx(1.6)


def test_short_closure_counts_as_a_blink_not_drowsiness():
    t = EarTracker(threshold=0.21, drowsy_seconds=1.5, reopen_grace=0.3)
    t.update(0.10, now=0.0)
    t.update(0.10, now=0.2)
    t.update(0.30, now=0.4)                # inside the grace period: still closed
    state = t.update(0.30, now=0.8)        # really open again
    assert state["blink_count"] == 1
    assert state["blinks_last_minute"] == 1
    assert state["drowsy"] is False


def test_one_noisy_open_frame_does_not_restart_the_timer():
    t = EarTracker(threshold=0.21, drowsy_seconds=1.5, reopen_grace=0.3)
    t.update(0.10, now=0.0)
    t.update(0.10, now=1.0)
    t.update(0.30, now=1.1)                # flicker
    assert t.update(0.10, now=1.6)["drowsy"] is True


def test_long_closure_is_not_counted_as_a_blink():
    t = EarTracker(threshold=0.21, drowsy_seconds=1.5)
    t.update(0.10, now=0.0)
    t.update(0.10, now=2.0)
    assert t.update(0.30, now=3.0)["blink_count"] == 0


def test_old_blinks_leave_the_one_minute_window():
    t = EarTracker(threshold=0.21, window_seconds=60)
    t.update(0.10, now=0.0)
    t.update(0.30, now=1.0)                # blink at t=1
    assert t.update(0.30, now=30.0)["blinks_last_minute"] == 1
    state = t.update(0.30, now=62.0)
    assert state["blinks_last_minute"] == 0
    assert state["blink_count"] == 1       # the total keeps it