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

import wave                                                             # noqa: E402


@pytest.fixture
def beeps(monkeypatch):
    played = []
    monkeypatch.setattr(alert_module.winsound, "Beep", lambda f, d: played.append(f), raising=False)
    monkeypatch.setattr(alert_module.time, "sleep", lambda s: None)
    return played


@pytest.fixture
def alert_clock(monkeypatch):
    c = FakeClock()
    monkeypatch.setattr(alert_module.time, "monotonic", c)
    return c


@pytest.fixture
def voices(tmp_path, monkeypatch):
    """Voice clips of known length in a temporary folder; records what is played."""
    folder = tmp_path / "alerts"
    folder.mkdir()
    lengths = {"drowsy.wav": 3.0, "phone.wav": 2.0, "distracted.wav": 1.5,
               "eating.wav": 1.5, "drinking.wav": 1.5}
    for name, seconds in lengths.items():
        with wave.open(str(folder / name), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
            w.writeframes(b"\x00\x00" * int(8000 * seconds))
    played = []
    monkeypatch.setattr(alert_module, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(alert_module.winsound, "PlaySound",
                        lambda path, flags: played.append(path.split("/")[-1].split("\\")[-1]),
                        raising=False)
    monkeypatch.setattr(alert_module.winsound, "SND_FILENAME", 0x20000, raising=False)
    monkeypatch.setattr(alert_module.winsound, "SND_ASYNC", 0x1, raising=False)
    return played


def voice_manager():
    return AlertManager(mode="voice", voices_dir="alerts", repeat_seconds=5.0)


def test_normal_state_never_alerts(beeps):
    assert AlertManager(mode="beep").trigger("Normal") is False
    assert beeps == []


def test_beep_mode_sounds_and_respects_the_cooldown(alert_clock, beeps):
    m = AlertManager(mode="beep", cooldown_seconds=3.0)
    alert_clock.now = 10.0
    assert m.trigger("Drowsy") is True
    assert beeps == [2500, 2500, 2500]          # 3 urgent high beeps
    alert_clock.now = 11.0
    assert m.trigger("Drowsy") is False         # still in the cooldown
    alert_clock.now = 13.5
    assert m.trigger("Distracted") is True
    assert beeps[3:] == [1500, 1500]            # 2 warning beeps


def test_sound_can_be_turned_off(beeps, voices):
    assert AlertManager(sound_enabled=False, mode="beep").trigger("Drowsy") is True
    assert AlertManager(sound_enabled=False, mode="voice", voices_dir="alerts").trigger("Drowsy") is True
    assert beeps == [] and voices == []


@pytest.mark.parametrize("state, behavior, clip", [
    ("Drowsy", "Drowsy", "drowsy.wav"),
    ("Distracted", "Using Phone", "phone.wav"),
    ("Distracted", "Distracted", "distracted.wav"),
    ("Distracted", "Eating", "eating.wav"),
    ("Distracted", "Drinking", "drinking.wav"),
])
def test_each_behavior_has_its_own_message(alert_clock, voices, beeps, state, behavior, clip):
    assert voice_manager().trigger(state, behavior) is True
    assert voices == [clip] and beeps == []


def test_the_same_message_repeats_every_5_seconds(alert_clock, voices):
    m = voice_manager()
    for t in (0.0, 1.0, 3.0, 4.9, 5.0, 7.0, 10.0):
        alert_clock.now = t
        m.trigger("Drowsy", "Drowsy")
    assert voices == ["drowsy.wav"] * 3             # at 0, 5 and 10 s


def test_a_more_dangerous_behavior_interrupts(alert_clock, voices):
    m = voice_manager()
    alert_clock.now = 0.0
    m.trigger("Distracted", "Eating")
    alert_clock.now = 0.5
    m.trigger("Drowsy", "Drowsy")                   # more dangerous: at once
    assert voices == ["eating.wav", "drowsy.wav"]


def test_a_less_dangerous_behavior_waits_for_the_message_to_finish(alert_clock, voices):
    m = voice_manager()
    alert_clock.now = 0.0
    m.trigger("Drowsy", "Drowsy")                   # 3-second clip
    alert_clock.now = 1.0
    m.trigger("Distracted", "Using Phone")
    assert voices == ["drowsy.wav"]
    alert_clock.now = 3.5
    m.trigger("Distracted", "Using Phone")
    assert voices == ["drowsy.wav", "phone.wav"]


def test_a_missing_clip_falls_back_to_beeps(alert_clock, voices, beeps, tmp_path):
    (tmp_path / "alerts" / "phone.wav").unlink()
    m = voice_manager()
    assert m.trigger("Distracted", "Using Phone") is True
    assert voices == [] and beeps == [1500, 1500]

def test_an_announcement_is_not_cut_off_by_alerts(alert_clock, voices, tmp_path):
    with wave.open(str(tmp_path / "alerts" / "not_responding.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
        w.writeframes(b"\x00\x00" * 8000 * 3)                 # 3 seconds
    m = voice_manager()
    alert_clock.now = 10.0
    m.announce("not_responding")
    alert_clock.now = 11.0
    assert m.trigger("Drowsy", "Drowsy") is False           # still announcing
    alert_clock.now = 13.5
    assert m.trigger("Drowsy", "Drowsy") is True
    assert voices == ["not_responding.wav", "drowsy.wav"]
