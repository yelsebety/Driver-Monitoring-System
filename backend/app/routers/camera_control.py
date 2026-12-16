"""Start / End buttons for drivers, and the camera that follows them.

TWO CAMERAS can record a session:

1. THE CAMERA IN MY DASHBOARD (normal use, backend/app/live_camera.py): the
   driver presses Start, the browser opens the webcam and sends the frames to
   the API over a WebSocket (/ws/camera). While it runs it marks the camera
   "online" here (browser_live = True), so the Live Monitor, the End button and
   GET /changes work the same way.

2. THE CAMERA PROGRAM (python -m backend.main, its own window; kept for
   testing): it cannot be reached by the browser, so:

  driver presses Start  ->  POST /me/session/start   (a "start" request is waiting)
  camera program asks   ->  GET  /camera/command     (about once a second, with the
                                                      camera key) and starts the session
  driver presses End    ->  POST /me/session/stop    (a "stop" request is waiting)
  camera program asks   ->  GET  /camera/command     and ends the session

While a session runs, the camera checks the face and reports it with
PATCH /sessions/{id}/verification (verified / mismatch / not_verified).
Sessions that are not verified go to the admin's review list:
GET /sessions/review and PATCH /sessions/{id}/review.

There is one camera. Its state (last seen, its active session, the waiting
request) is kept in memory: after an API restart the camera simply reports
itself again within a second.
"""

import threading
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import BehaviorEvent, Driver, MonitoringSession, User
from backend.app.routers.auth import (
    require_admin,
    require_authenticated_user,
    require_camera_service,
    require_driver,
)
from backend.app.schemas import (
    CameraCommand,
    CameraStatus,
    MyCar,
    MySessionState,
    ReviewDecision,
    ReviewItem,
    SessionRead,
    VerificationUpdate,
)

router = APIRouter(tags=["Driver sessions (Start / End)"])

CAMERA_OFFLINE_AFTER = 5.0      # seconds without a camera poll -> offline
REQUEST_EXPIRES_AFTER = 30.0    # a Start the camera never picked up is dropped


class _CameraState:
    def __init__(self):
        self.lock = threading.Lock()
        self.last_seen: float | None = None
        self.active_session_id: uuid.UUID | None = None
        self.pending: dict | None = None     # {"action", "driver_id", ..., "at"}
        self.browser_live = False            # the camera in My dashboard is recording

    def online(self) -> bool:
        return self.last_seen is not None and time.monotonic() - self.last_seen < CAMERA_OFFLINE_AFTER

    def pending_now(self) -> dict | None:
        if self.pending and time.monotonic() - self.pending["at"] > REQUEST_EXPIRES_AFTER:
            self.pending = None
        return self.pending


camera = _CameraState()


def reset_camera_state():
    """Used by the tests."""
    global camera
    camera = _CameraState()


# ---------------------------------------------------------------------------
# The camera program
# ---------------------------------------------------------------------------

@router.get("/camera/command", response_model=CameraCommand)
def camera_command(
    active_session_id: uuid.UUID | None = Query(
        None, description="The session the camera is recording now (empty = none)"),
    camera_service=Depends(require_camera_service),
):
    """The camera program asks about once a second what to do. Each call also says
    'the camera is online' and which session it is recording."""
    with camera.lock:
        if camera.browser_live:              # the camera in My dashboard is recording
            return CameraCommand()
        camera.last_seen = time.monotonic()
        camera.active_session_id = active_session_id
        pending = camera.pending_now()
        if pending is None:
            return CameraCommand()
        camera.pending = None
        return CameraCommand(**{k: v for k, v in pending.items() if k != "at"})


@router.patch("/sessions/{session_id}/verification", response_model=SessionRead)
def report_verification(
    session_id: uuid.UUID,
    body: VerificationUpdate,
    db: Session = Depends(get_db),
    camera_service=Depends(require_camera_service),
):
    """The camera reports whether the face matches the logged-in driver."""
    s = db.get(MonitoringSession, session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if s.identity_status != "login":
        raise HTTPException(status_code=409, detail="Only sessions started by a driver are verified")
    if s.verification_status == "reviewed":
        raise HTTPException(status_code=409, detail="An admin already reviewed this session")
    if body.verification_status == "mismatch":
        if body.observed_driver_id is None or body.observed_driver_id == s.driver_id:
            raise HTTPException(status_code=422, detail="A mismatch needs the other driver's id")
        if db.get(Driver, body.observed_driver_id) is None:
            raise HTTPException(status_code=404, detail="Observed driver not found")
    s.verification_status = body.verification_status
    s.observed_driver_id = body.observed_driver_id if body.verification_status == "mismatch" else None
    if body.recognition_score is not None:
        s.recognition_score = body.recognition_score
    db.commit()
    db.refresh(s)
    return s


@router.get("/camera/status", response_model=CameraStatus)
def camera_status(current_user=Depends(require_authenticated_user)):
    """Admin / observer: is the camera program connected?"""
    with camera.lock:
        pending = camera.pending_now()
        return CameraStatus(
            online=camera.online(),
            seconds_since_seen=None if camera.last_seen is None
            else round(time.monotonic() - camera.last_seen, 1),
            active_session_id=camera.active_session_id if camera.online() else None,
            pending_action=pending["action"] if pending else None,
        )


# ---------------------------------------------------------------------------
# The driver's Start / End card
# ---------------------------------------------------------------------------

def _my_running_session(db: Session, user: User) -> MonitoringSession | None:
    return db.scalar(
        select(MonitoringSession)
        .where(MonitoringSession.driver_id == user.driver_id,
               MonitoringSession.identity_status == "login",
               MonitoringSession.status == "running")
        .order_by(MonitoringSession.started_at.desc())
    )


def _with_cars(db: Session, user: User, state: MySessionState) -> MySessionState:
    """An idle driver also gets the cars they may choose at Start, and the car of
    their last session (chosen first in the list)."""
    from backend.app.routers.cars import my_cars
    state.cars = [MyCar.model_validate(c) for c in my_cars(db, user.driver_id)]
    state.last_car_id = db.scalar(
        select(MonitoringSession.car_id)
        .where(MonitoringSession.driver_id == user.driver_id,
               MonitoringSession.car_id.is_not(None))
        .order_by(MonitoringSession.started_at.desc())
        .limit(1)
    )
    from backend.app.routers.documents import licence_problem
    problem = licence_problem(db, user.driver_id)
    if problem:
        state.blocked_reason = state.message = problem
    elif not state.cars and not state.camera_busy:
        state.blocked_reason = state.message = \
            "You have no car yet. Ask the admin to assign you a car, then press Start."
    return state


def _state(db: Session, user: User) -> MySessionState:
    online = camera.online()
    pending = camera.pending_now()
    mine = _my_running_session(db, user)
    active = camera.active_session_id if online else None

    if mine is not None and active == mine.session_id:
        stopping = pending is not None and pending["action"] == "stop"
        return MySessionState(
            camera_online=True, camera_busy=False,
            state="stopping" if stopping else "running", session=SessionRead.model_validate(mine),
            message="Ending the session..." if stopping else f"Session {mine.session_code} is running.")
    if pending is not None and pending["action"] == "start" and pending["driver_id"] == user.driver_id:
        return MySessionState(camera_online=online, camera_busy=False, state="starting",
                              message="Starting... the camera will begin in a moment.")
    if not online:
        # the camera in My dashboard: the browser opens the webcam when Start is pressed
        return MySessionState(camera_online=False, camera_busy=False, state="idle",
                              message="Ready. Press Start when you are in the driver's seat: "
                                      "your browser will ask to use the camera.")
    if active is not None or pending is not None:
        return MySessionState(camera_online=True, camera_busy=True, state="idle",
                              message="The camera is busy with another driver's session.")
    return MySessionState(camera_online=True, camera_busy=False, state="idle",
                          message="Ready. Press Start when you are in the driver's seat.")


@router.get("/me/session", response_model=MySessionState)
def my_session(db: Session = Depends(get_db), current_user: User = Depends(require_driver)):
    """Is my session running? Can I press Start? (and with which cars)"""
    with camera.lock:
        state = _state(db, current_user)
    if state.state == "idle":
        state = _with_cars(db, current_user, state)
    return state


@router.post("/me/session/start", response_model=MySessionState, status_code=202)
def start_my_session(db: Session = Depends(get_db), current_user: User = Depends(require_driver)):
    """Ask the camera to start a session for me (the logged-in driver)."""
    with camera.lock:
        state = _state(db, current_user)
        if state.state != "idle":
            return state
        if not state.camera_online:
            raise HTTPException(status_code=409, detail=state.message)
        if state.camera_busy:
            raise HTTPException(status_code=409, detail=state.message)
        from backend.app.routers.documents import licence_problem
        problem = licence_problem(db, current_user.driver_id)
        if problem:
            raise HTTPException(status_code=409, detail=problem)
        driver = db.get(Driver, current_user.driver_id)
        camera.pending = {"action": "start", "driver_id": driver.driver_id,
                          "driver_name": driver.full_name, "session_id": None,
                          "at": time.monotonic()}
        return _state(db, current_user)


@router.post("/me/session/stop", response_model=MySessionState, status_code=202)
def stop_my_session(db: Session = Depends(get_db), current_user: User = Depends(require_driver)):
    """Ask the camera to end my session. If the camera is gone, the session is closed here."""
    with camera.lock:
        state = _state(db, current_user)
        if state.state == "starting":
            camera.pending = None                    # cancel a Start not picked up yet
            return _state(db, current_user)
        if state.state == "running":
            camera.pending = {"action": "stop", "session_id": state.session.session_id,
                              "driver_id": None, "driver_name": None, "at": time.monotonic()}
            return _state(db, current_user)

        mine = _my_running_session(db, current_user)
        if mine is not None:                         # the camera stopped without closing it
            close_abandoned_session(db, mine)
            db.commit()
        return _state(db, current_user)


def close_abandoned_session(db: Session, s: MonitoringSession) -> None:
    """Closes a session the camera never closed (it crashed or was closed).

    The session really ended when its LAST EVENT was recorded, not now: closing it
    with the current time made a 5-minute session last 47 hours (S47), and the
    driver's total driving time went wrong with it."""
    last = db.scalar(select(func.max(BehaviorEvent.timestamp))
                     .where(BehaviorEvent.session_id == s.session_id))
    s.status = "interrupted"
    s.ended_at = max(last or s.started_at, s.started_at)
    s.duration_seconds = int((s.ended_at - s.started_at).total_seconds())
    s.termination_reason = "system_interruption"
    if s.verification_status == "pending":
        s.verification_status = "not_verified"


# ---------------------------------------------------------------------------
# Admin review of sessions that were not verified
# ---------------------------------------------------------------------------

def _review_item(db: Session, s: MonitoringSession) -> ReviewItem:
    item = ReviewItem.model_validate(s)
    if s.driver_id:
        d = db.get(Driver, s.driver_id)
        item.driver_name = d.full_name if d else None
    if s.observed_driver_id:
        d = db.get(Driver, s.observed_driver_id)
        item.observed_driver_name = d.full_name if d else None
    return item


@router.get("/sessions/review", response_model=list[ReviewItem])
def sessions_to_review(db: Session = Depends(get_db), current_user=Depends(require_admin)):
    """Finished sessions where the face was another driver or nobody known."""
    rows = db.execute(
        select(MonitoringSession)
        .where(MonitoringSession.verification_status.in_(("mismatch", "not_verified", "pending")),
               MonitoringSession.status != "running")
        .order_by(MonitoringSession.started_at.desc())
    ).scalars().all()
    return [_review_item(db, s) for s in rows]


@router.patch("/sessions/{session_id}/review", response_model=ReviewItem)
def review_session(
    session_id: uuid.UUID,
    body: ReviewDecision,
    db: Session = Depends(get_db),
    current_user=Depends(require_admin),
):
    """Admin decides who drove: keep the logged-in driver or move it to another driver.
    The session then counts in that driver's score."""
    s = db.get(MonitoringSession, session_id)
    if s is None:
        raise HTTPException(status_code=404, detail="Session not found")
    if s.verification_status not in ("mismatch", "not_verified", "pending"):
        raise HTTPException(status_code=409, detail="This session does not need a review")
    if s.status == "running":
        raise HTTPException(status_code=409, detail="Wait until the session has ended")
    driver = db.get(Driver, body.driver_id)
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver not found")
    if not driver.is_active:
        raise HTTPException(status_code=409, detail="Driver is deactivated")
    s.driver_id = driver.driver_id
    s.verification_status = "reviewed"
    db.commit()
    db.refresh(s)
    return _review_item(db, s)