"""Behavior classifier and alert manager (backend/core/).

The old version of this file tested an older API (update(..., now=...),
AlertManager.update) and could not run. These tests use the current code.
Time is controlled with a fake clock, so the tests are fast and exact.
"""

import pytest

import backend.core.alert_manager as alert_module
import backend.core.behavior_classifier as classifier_module
from backend.core.alert_manager import AlertManager
from backend.core.behavior_classifier import BehaviorClassifier


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(classifier_module.time, "monotonic", c)
    return c


def ear(closed_seconds=0.0, drowsy=False):
    """What EarTracker.update() returns, reduced to what the classifier reads."""
    return {"closed_duration": closed_seconds, "drowsy": drowsy}


OPEN = ear()


def obj(label, conf=0.8, box=(100, 100, 150, 150)):
    return {"label": label, "conf": conf, "box": box}


def run(classifier, clock, seconds, step=0.1, ear_state=OPEN, head="Forward", detections=(), regions=None):
    """Feed the same input for 'seconds' and return the last result."""
    result = None
    end = clock.now + seconds
    while clock.now < end - 1e-9:
        clock.now = round(clock.now + step, 6)
        result = classifier.update(ear_state, head, list(detections), regions)
    return result


# ---------------------------------------------------------------- classifier

def test_attentive_driver_is_normal(clock):
    c = BehaviorClassifier()
    state, reason = run(c, clock, 3)
    assert (state, reason) == ("Normal", "Attentive")
    assert c.behavior == "Normal" and c.confidence == pytest.approx(1.0)


def test_drowsy_when_ear_tracker_says_so(clock):
    c = BehaviorClassifier()
    state, reason = c.update(ear(1.6, drowsy=True), "Forward", [])
    assert state == "Drowsy" and c.behavior == "Drowsy"
    assert "Eyes closed" in reason
    assert 0.5 <= c.confidence <= 1.0


def test_drowsiness_has_priority_over_phone_and_head(clock):
    c = BehaviorClassifier()
    run(c, clock, 2, head="Side", detections=[obj("cell phone")])
    state, _ = c.update(ear(2.0, drowsy=True), "Side", [obj("cell phone")])
    assert state == "Drowsy" and c.behavior == "Drowsy"


def test_head_turned_away_long_enough_is_distracted(clock):
    c = BehaviorClassifier(away_seconds=2.0)
    assert run(c, clock, 1.5, head="Side")[0] == "Normal"
    state, reason = run(c, clock, 1.0, head="Side")
    assert state == "Distracted" and c.behavior == "Distracted"
    assert "Head Side" in reason


def test_missing_face_counts_as_away(clock):
    c = BehaviorClassifier(away_seconds=2.0)
    state, reason = run(c, clock, 2.5, head=None)
    assert state == "Distracted" and "Face missing" in reason


@pytest.mark.parametrize("label, behavior", [
    ("cell phone", "Using Phone"),
    ("cup", "Drinking"),
    ("bottle", "Drinking"),
    ("sandwich", "Eating"),
])
def test_objects_held_long_enough_give_the_right_behavior(clock, label, behavior):
    c = BehaviorClassifier(object_use_seconds=1.5)
    assert run(c, clock, 1.0, detections=[obj(label, conf=0.7)])[0] == "Normal"
    state, reason = run(c, clock, 1.0, detections=[obj(label, conf=0.7)])
    assert state == "Distracted"
    assert c.behavior == behavior
    assert c.confidence == pytest.approx(0.7)          # the YOLO confidence
    assert label in reason


def test_phone_wins_over_food_and_drink(clock):
    c = BehaviorClassifier()
    run(c, clock, 2, detections=[obj("cup", 0.9), obj("cell phone", 0.6)])
    assert c.behavior == "Using Phone"


def test_more_confident_of_food_and_drink_wins(clock):
    c = BehaviorClassifier()
    run(c, clock, 2, detections=[obj("cup", 0.5), obj("banana", 0.9)])
    assert c.behavior == "Eating"


def test_one_missed_yolo_frame_does_not_reset_the_object_timer(clock):
    c = BehaviorClassifier(object_use_seconds=1.5, grace_seconds=0.5)
    run(c, clock, 1.0, detections=[obj("cell phone")])
    run(c, clock, 0.2, detections=[])                     # YOLO missed it briefly
    run(c, clock, 0.5, detections=[obj("cell phone")])
    assert c.behavior == "Using Phone"


def test_object_far_from_the_driver_is_ignored(clock):
    c = BehaviorClassifier()
    regions = {"mouth": (90, 90, 160, 160), "face": (50, 20, 250, 250)}
    bottle_on_dashboard = obj("bottle", box=(500, 400, 560, 470))
    run(c, clock, 3, detections=[bottle_on_dashboard], regions=regions)
    assert c.behavior == "Normal"
    run(c, clock, 3, detections=[obj("bottle", box=(110, 110, 150, 150))], regions=regions)
    assert c.behavior == "Drinking"


# ---------------------------------------------------------------- alerts

@pytest.fixture
def beeps(monkeypatch):
    played = []
    monkeypatch.setattr(alert_module.winsound, "Beep", lambda f, d: played.append(f), raising=False)
    monkeypatch.setattr(alert_module.time, "sleep", lambda s: None)
    return played


def test_normal_state_never_alerts(beeps):
    assert AlertManager().trigger("Normal") is False
    assert beeps == []


def test_alert_sounds_and_respects_the_cooldown(monkeypatch, beeps):
    clock = FakeClock()
    monkeypatch.setattr(alert_module.time, "monotonic", clock)
    m = AlertManager(cooldown_seconds=3.0)
    clock.now = 10.0
    assert m.trigger("Drowsy") is True
    assert beeps == [2500, 2500, 2500]          # 3 urgent high beeps
    clock.now = 11.0
    assert m.trigger("Drowsy") is False         # still in the cooldown
    clock.now = 13.5
    assert m.trigger("Distracted") is True
    assert beeps[3:] == [1500, 1500]            # 2 warning beeps


def test_sound_can_be_turned_off(beeps):
    assert AlertManager(sound_enabled=False).trigger("Drowsy") is True
    assert beeps == []