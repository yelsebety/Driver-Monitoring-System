"""A cheap "did anything change?" check for the dashboard.

Why: the R dashboard does ONE thing at a time for ALL open tabs. It used to ask
the API every 1-3 seconds for full answers (emergencies, my session, my SOS calls,
live state). With the online database each answer takes about a second, so the
dashboard was busy all the time and every click waited in a queue.

Now each tab asks GET /changes about once a second. The answer comes from memory
(no database, a few milliseconds):

    {"boot": "a1b2c3d4", "emergencies": 4, "sessions": 17, "behavior_events": 230,
     "camera": "online|<session id>|start|<driver id>"}

The numbers go up every time a row of that table is saved (counted automatically
after every successful commit, see the listeners below). The dashboard asks for
the full data ONLY when a number it cares about changed.

"boot" changes when the API restarts (the numbers start again from 0).
"""

import threading
import uuid

from fastapi import APIRouter, Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import InvalidTokenError
from sqlalchemy import event
from sqlalchemy.orm import Session

from backend.app.security import decode_access_token

BOOT = uuid.uuid4().hex[:8]
_lock = threading.Lock()
_counts: dict[str, int] = {}


def bump(table: str) -> None:
    with _lock:
        _counts[table] = _counts.get(table, 0) + 1


def snapshot() -> dict[str, int]:
    with _lock:
        return dict(_counts)


# ---------------------------------------------------------------------------
# Count the tables touched by every committed database session
# ---------------------------------------------------------------------------

def _touched(session: Session) -> set:
    return session.info.setdefault("dms_touched_tables", set())


@event.listens_for(Session, "after_flush")
def _after_flush(session, flush_context):
    # rows added, changed or deleted through the ORM (db.add, obj.x = ..., db.delete)
    for obj in list(session.new) + list(session.dirty) + list(session.deleted):
        table = getattr(obj, "__table__", None)
        if table is not None:
            _touched(session).add(table.name)


@event.listens_for(Session, "do_orm_execute")
def _bulk_statement(state):
    # db.execute(insert(...)), update(...), delete(...)
    if state.is_insert or state.is_update or state.is_delete:
        table = getattr(state.statement, "table", None)
        if table is not None:
            _touched(state.session).add(table.name)


@event.listens_for(Session, "after_commit")
def _after_commit(session):
    for table in session.info.pop("dms_touched_tables", set()):
        bump(table)


@event.listens_for(Session, "after_rollback")
def _after_rollback(session):
    session.info.pop("dms_touched_tables", None)


# ---------------------------------------------------------------------------
# GET /changes
# ---------------------------------------------------------------------------

router = APIRouter(tags=["Dashboard"])
_bearer = HTTPBearer()


@router.get("/changes")
def changes(credentials: HTTPAuthorizationCredentials = Depends(_bearer)):
    """Counters of what changed. Any valid login token works; the token is only
    checked, not looked up in the database, so this answers in milliseconds.
    (It shows no data, only numbers.) Each data request still checks the account."""
    try:
        decode_access_token(credentials.credentials)
    except (InvalidTokenError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")

    from backend.app.routers.camera_control import camera   # the camera's state in memory
    with camera.lock:
        pending = camera.pending_now()
        online = camera.online()
        cam = "|".join([
            "online" if online else "offline",
            str(camera.active_session_id) if online else "",
            pending["action"] if pending else "",
            str(pending.get("driver_id") or "") if pending else "",
        ])
    return {"boot": BOOT, **snapshot(), "camera": cam}
