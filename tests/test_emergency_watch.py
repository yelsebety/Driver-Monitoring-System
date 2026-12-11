"""The automatic "driver not responding" alarm (backend/core/emergency_watch.py)."""

from backend.core.emergency_watch import NOT_RESPONDING_SECONDS, NotRespondingWatch


def test_eyes_closed_for_10_seconds_raises_one_alarm():
    w = NotRespondingWatch(seconds=10)
    raised = [w.update(t) for t in (0, 1, 5, 9.9, 10.0, 11, 15, 30)]
    assert raised == [False, False, False, False, True, False, False, False]


def test_short_closures_never_raise():
    w = NotRespondingWatch(seconds=10)
    for _ in range(5):
        assert not any(w.update(t) for t in (0.2, 1.5, 6, 0))


def test_after_the_eyes_open_a_new_closure_can_raise_again():
    w = NotRespondingWatch(seconds=10)
    assert w.update(10.5) is True
    assert w.update(0) is False                       # eyes open
    assert w.update(12) is True                       # closed again for long


def test_the_alarm_waits_25_seconds():
    assert NOT_RESPONDING_SECONDS == 25
    w = NotRespondingWatch()
    raised = [w.update(t) for t in (5, 10, 20, 24.9, 25.0, 30)]
    assert raised == [False, False, False, False, True, False]
