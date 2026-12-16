"""Repairs sessions that were closed long after they really ended.

Before the fix in backend/app/routers/camera_control.py, a session the camera
never closed (the camera program crashed or was closed) was closed with the
time someone pressed End later, e.g. 2 days later: S47 had 5 minutes of
events but a duration of 47 h 35 min, and the driver's total driving time was
wrong too.

A session is repaired when it ended more than 2 minutes after its last event
(or, without events, more than 2 minutes after it started). Its end becomes the
time of its last event and its duration is recalculated. Nothing else changes.

Run from the project folder (it uses the database in .env):

    python scripts/fix_session_durations.py            # only SHOWS what would change
    python scripts/fix_session_durations.py --apply    # changes the database
"""

import argparse
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from backend.app.database import SessionLocal  # noqa: E402
from backend.app.models import BehaviorEvent, MonitoringSession  # noqa: E402

TOLERANCE = timedelta(minutes=2)


def fmt(seconds):
    seconds = int(seconds or 0)
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return f"{h}h {m:02d}m {s:02d}s" if h else f"{m}m {s:02d}s"


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--apply", action="store_true", help="Change the database (default: only show)")
    args = parser.parse_args()

    with SessionLocal() as db:
        last_event = (select(BehaviorEvent.session_id, func.max(BehaviorEvent.timestamp).label("last"))
                      .group_by(BehaviorEvent.session_id).subquery())
        rows = db.execute(
            select(MonitoringSession, last_event.c.last)
            .outerjoin(last_event, last_event.c.session_id == MonitoringSession.session_id)
            .where(MonitoringSession.status != "running", MonitoringSession.ended_at.is_not(None))
            .order_by(MonitoringSession.started_at)
        ).all()

        to_fix = []
        for s, last in rows:
            real_end = max(last or s.started_at, s.started_at)
            if s.ended_at - real_end > TOLERANCE:
                to_fix.append((s, real_end))

        if not to_fix:
            print("All sessions are fine: nothing to repair.")
            return

        print(f"{len(to_fix)} session(s) ended long after their last event:\n")
        print(f"{'Session':<9}{'Started':<20}{'Duration now':<16}{'Real duration':<16}End reason")
        for s, real_end in to_fix:
            real = (real_end - s.started_at).total_seconds()
            print(f"{s.session_code:<9}{s.started_at:%Y-%m-%d %H:%M}    {fmt(s.duration_seconds):<16}"
                  f"{fmt(real):<16}{s.termination_reason}")

        if not args.apply:
            print("\nNothing was changed. To repair them run:  python scripts/fix_session_durations.py --apply")
            return

        for s, real_end in to_fix:
            s.ended_at = real_end
            s.duration_seconds = int((real_end - s.started_at).total_seconds())
        db.commit()
        print(f"\nRepaired {len(to_fix)} session(s).")


if __name__ == "__main__":
    main()
