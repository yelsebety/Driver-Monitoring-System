"""Checking that the face in the seat is the driver who pressed Start
(backend/core/identity_verifier.py)."""

from backend.core.identity_verifier import IdentityVerifier

ALI, YASSIN = "driver-ali", "driver-yassin"


def feed(v, results, start=0.0, step=0.5):
    """Feeds recognition results every 'step' seconds; returns the events."""
    events, t = [], start
    for r in results:
        t += step
        e = v.update(r, t)
        if e:
            events.append(e)
    return events, t


def test_the_logged_in_driver_is_verified_after_5_matches():
    v = IdentityVerifier(ALI, started_at=0.0)
    events, _ = feed(v, [ALI] * 4)
    assert events == [] and v.status == "pending"
    events, _ = feed(v, [ALI], start=2.0)
    assert events == ["verified"] and v.status == "verified"


def test_another_enrolled_driver_is_a_mismatch():
    v = IdentityVerifier(ALI, started_at=0.0)
    events, _ = feed(v, [YASSIN] * 5)
    assert events == ["mismatch"]
    assert v.observed_driver_id == YASSIN


def test_mixed_results_do_not_decide():
    v = IdentityVerifier(ALI, started_at=0.0)
    events, _ = feed(v, [ALI, ALI, YASSIN, ALI, ALI, None, ALI])
    assert events == [] and v.status == "pending"


def test_nobody_known_for_30_seconds_is_not_verified():
    v = IdentityVerifier(ALI, started_at=0.0)
    events, t = feed(v, [None] * 59)               # 29.5 s
    assert events == []
    assert v.update(None, 30.0) == "not_verified"


def test_not_verified_without_any_face_check():
    v = IdentityVerifier(ALI, started_at=0.0)
    assert v.timed_out(29.0) is None
    assert v.timed_out(30.0) == "not_verified"


def test_late_recognition_still_verifies():
    v = IdentityVerifier(ALI, started_at=0.0)
    v.timed_out(31.0)
    events, _ = feed(v, [ALI] * 5, start=31.0)
    assert events == ["verified"]


def test_a_different_driver_for_10_seconds_ends_the_session():
    v = IdentityVerifier(ALI, started_at=0.0)
    feed(v, [ALI] * 5)
    events, t = feed(v, [YASSIN] * 10, start=3.0, step=1.0)     # 9 s after the first sighting
    assert events == []
    assert v.update(YASSIN, t + 1.0) == "driver_changed"
    assert v.observed_driver_id == YASSIN


def test_a_short_glimpse_of_someone_else_does_not_end_it():
    v = IdentityVerifier(ALI, started_at=0.0)
    feed(v, [ALI] * 5)
    events, _ = feed(v, [YASSIN] * 5 + [ALI] + [YASSIN] * 5, start=3.0, step=1.0)
    assert events == [] and v.status == "verified"


def test_bad_light_never_ends_a_session():
    v = IdentityVerifier(ALI, started_at=0.0)
    feed(v, [ALI] * 5)
    events, _ = feed(v, [None] * 120, start=3.0, step=1.0)
    assert events == [] and v.status == "verified"


def test_a_flagged_session_stays_flagged():
    v = IdentityVerifier(ALI, started_at=0.0)
    feed(v, [YASSIN] * 5)
    events, _ = feed(v, [ALI] * 20, start=3.0)
    assert events == [] and v.status == "mismatch"