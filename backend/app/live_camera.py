"""The camera in My dashboard: the browser sends the webcam, the API detects.

    driver presses Start in My dashboard
        -> the browser asks "Allow camera?" and opens a WebSocket:
           ws://127.0.0.1:8000/ws/camera?token=<the driver's login token>&car_id=<the chosen car>
        -> the API checks the driver may drive that car (backend/app/routers/cars.py)
        -> the API starts the session (code S37, CSV backup S37_events.csv) with the
           car, and with the driver's OWN detection settings if the admin gave them
           any (backend/app/driver_settings.py; e.g. a lower eye threshold)
    then about 10 times a second:
        browser -> API : one camera frame (a JPEG picture)
        API -> browser : the behavior, the boxes to draw, the alert to play
    End (the End button, or the browser sends {"type": "stop"}),
    15 s without a face, or another driver in the seat -> the session ends.

The detection itself is backend/core/frame_processor.py (the same models and
rules as the camera program). The rows are saved exactly like the camera
program saves them: one per second or at each change, to a CSV file in
data/sessions AND to the database every 3 seconds; trailing "no face" rows are
dropped when the session ends because the driver left.

The heavy work runs in ONE worker thread (the models are not shared between
threads), so the API keeps answering the dashboard while a session runs.
One camera session at a time, like the camera program.

Messages the browser may send as text:
    {"type": "stop"}       end the session
    {"type": "calibrate"}  the driver looks straight ahead: head pose = 0, 0
    {"type": "sos"}        say "Help has been requested." (the SOS itself is POST /me/emergency)
"""

import asyncio
import json
import os
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import insert, select

from backend.app.database import SessionLocal
from backend.app.models import BehaviorEvent, Driver, FaceEmbedding, MonitoringSession
from backend.app.routers import camera_control
from backend.app.routers.auth import user_from_token

router = APIRouter(tags=["Camera in My dashboard"])

SAVE_EVERY_SECONDS = 3.0
MAX_FRAME_BYTES = 2 * 1024 * 1024        # one JPEG frame; 640x480 is about 40 KB

_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dms-camera")
_models = None
_models_lock = threading.Lock()
_one_session = threading.Lock()          # one camera session at a time


def _now():
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# The models: loaded once, the first time a driver presses Start
# (or at API start, see preload_models in backend/app/main.py)
# ---------------------------------------------------------------------------

def get_models():
    global _models
    with _models_lock:
        if _models is None:
            from backend.core.frame_processor import SharedModels
            started = time.monotonic()
            _models = SharedModels()
            print(f"[LIVE] Detection models loaded in {time.monotonic() - started:.1f} s.")
        return _models


def preload_models():
    """Load the models in the background so the first Start is quick."""
    _worker.submit(lambda: _safe(get_models))


def _safe(fn):
    try:
        return fn()
    except Exception as e:
        print(f"[LIVE] Could not load the detection models: {type(e).__name__}: {e}")


# ---------------------------------------------------------------------------
# Saving the rows: the same rules as backend/storage/api_logger.py, but straight
# to the database (the API is the database's only door anyway)
# ---------------------------------------------------------------------------

class DatabaseLogger:
    def __init__(self):
        self.session_id = None
        self.session_code = None
        self.saved = 0
        self._queue = deque()
        self._held_no_face = []          # no-face rows wait for the next face row
        self._last_kept_time = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None

    def start(self, driver_id, car_id=None):
        from backend.app.routers.sessions import _next_session_code
        with SessionLocal() as db:
            for _ in range(3):
                s = MonitoringSession(session_code=_next_session_code(db), driver_id=driver_id,
                                      car_id=car_id,
                                      identity_status="login", status="running",
                                      verification_status="pending")
                db.add(s)
                try:
                    db.commit()
                    break
                except Exception:
                    db.rollback()
            else:
                raise RuntimeError("Could not create a unique session code")
            self.session_id, self.session_code = s.session_id, s.session_code
        self._thread = threading.Thread(target=self._saver, daemon=True)
        self._thread.start()

    def add(self, behavior, ear, head_pose, confidence, alert):
        row = {"timestamp": _now(), "behavior": behavior,
               "ear": None if ear is None else round(float(ear), 3), "head_pose": head_pose,
               "confidence": None if confidence is None else min(1.0, max(0.0, round(float(confidence), 3))),
               "alert_triggered": bool(alert)}
        with self._lock:
            if ear is None and head_pose == "Away":
                self._held_no_face.append(row)
                return
            self._queue.extend(self._held_no_face)
            self._held_no_face.clear()
            self._queue.append(row)
            self._last_kept_time = row["timestamp"]

    def _save_pending(self):
        with self._lock:
            batch = list(self._queue)
        if not batch:
            return
        with SessionLocal() as db:
            db.execute(insert(BehaviorEvent), [{"session_id": self.session_id, **r} for r in batch])
            db.commit()
        with self._lock:
            for _ in range(len(batch)):
                self._queue.popleft()
        self.saved += len(batch)

    def _saver(self):
        while not self._stop.wait(SAVE_EVERY_SECONDS):
            try:
                self._save_pending()
            except Exception as e:
                print(f"[LIVE] Could not save events (will retry): {type(e).__name__}: {e}")

    def stop(self, reason, drop_trailing_no_face=False):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
        with self._lock:
            if not drop_trailing_no_face:
                self._queue.extend(self._held_no_face)
                if self._held_no_face:
                    self._last_kept_time = self._held_no_face[-1]["timestamp"]
            self._held_no_face.clear()
        try:
            self._save_pending()
        except Exception as e:
            print(f"[LIVE] {len(self._queue)} events could not be saved (they are in the CSV): {e}")
        ended = self._last_kept_time if (drop_trailing_no_face and self._last_kept_time) else _now()
        with SessionLocal() as db:
            s = db.get(MonitoringSession, self.session_id)
            if s is None or s.status != "running":
                return
            s.ended_at = max(ended, s.started_at)
            s.duration_seconds = int((s.ended_at - s.started_at).total_seconds())
            s.termination_reason = reason
            s.status = "interrupted" if reason in ("camera_failure", "system_interruption") else "completed"
            if s.verification_status == "pending":
                s.verification_status = "not_verified"     # never decided: the admin reviews it
            db.commit()


def _report_verification(session_id, status, observed_driver_id, score):
    with SessionLocal() as db:
        s = db.get(MonitoringSession, session_id)
        if s is None or s.verification_status == "reviewed":
            return
        s.verification_status = status
        s.observed_driver_id = observed_driver_id if status == "mismatch" else None
        if score is not None:
            s.recognition_score = max(-1.0, min(1.0, float(score)))
        db.commit()


def _report_not_responding(session_id, driver_id, seconds):
    from backend.app.routers.emergencies import _create
    with SessionLocal() as db:
        _create(db, kind="not_responding", source="automatic", driver_id=driver_id,
                session_id=session_id,
                details=f"Eyes closed for {seconds:.0f} seconds despite the drowsiness alerts")


def _load_embeddings():
    with SessionLocal() as db:
        rows = db.execute(
            select(FaceEmbedding.driver_id, FaceEmbedding.embedding)
            .join(Driver, FaceEmbedding.driver_id == Driver.driver_id)
            .where(FaceEmbedding.is_active.is_(True), Driver.is_active.is_(True))
        ).all()
    return [{"driver_id": str(d), "embedding": np.asarray(e, dtype=np.float32)} for d, e in rows]


# ---------------------------------------------------------------------------
# One running session
# ---------------------------------------------------------------------------

class LiveSession:
    def __init__(self, driver_id, driver_name, car_id=None, own_settings=None):
        from backend.app import driver_settings
        from backend.core.camera import load_config
        from backend.storage.csv_logger import CsvLogger
        from backend.core.frame_processor import FrameProcessor

        self.driver_id, self.driver_name = driver_id, driver_name
        models = get_models()
        if models is None:
            raise RuntimeError("The detection models could not be loaded (see the API terminal).")
        self.db = DatabaseLogger()
        self.db.start(driver_id, car_id)
        log_cfg = load_config().get("logging", {})
        self.csv = CsvLogger(log_cfg.get("sessions_dir", "data/sessions"),
                             log_cfg.get("interval_seconds", 1.0), session_id=self.db.session_code)
        embeddings = _load_embeddings() if models.face_recognizer is not None else []
        # config.yaml with this driver's own values written in (none = config.yaml as it is)
        self.own_settings = driver_settings.clean(own_settings)
        cfg = driver_settings.apply_to_config(models.cfg, self.own_settings) \
            if self.own_settings else None
        self.processor = FrameProcessor(models, driver_id, driver_name, embeddings, cfg=cfg)
        if self.processor.verifier is None:
            # no enrolled faces / no recognition models: the admin reviews the session
            _report_verification(self.db.session_id, "not_verified", None, None)
        self.frames = 0
        self.ended = None
        print(f"[LIVE] Session {self.db.session_code} started for {driver_name} "
              f"(CSV: {self.csv.path.name})"
              + (f", own settings {self.own_settings}" if self.own_settings else "") + ".")

    def handle_frame(self, jpeg_bytes):
        import cv2
        frame = cv2.imdecode(np.frombuffer(jpeg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            return {"type": "error", "message": "The picture from the camera could not be read."}
        self.frames += 1
        out = self.processor.process(frame)
        if out["verification"]:
            v = out["verification"]
            _report_verification(self.db.session_id, v["status"], v["observed_driver_id"], v["score"])
        if out["end"]:
            return {"type": "result", **{k: v for k, v in out.items() if k != "row"}}
        if out["emergency"]:
            _safe(lambda: _report_not_responding(self.db.session_id, self.driver_id,
                                                 self.processor.not_responding.seconds))
        if self.csv.log(**out["row"]):
            self.db.add(**out["row"])
        result = {k: v for k, v in out.items() if k != "row"}
        result.update(type="result", session_code=self.db.session_code, saved=self.db.saved)
        return result

    def finish(self, reason):
        if self.ended:
            return
        self.ended = reason
        auto = reason == "face_missing_timeout"
        if auto:
            self.csv.trim_terminal_no_face()
        self.csv.close()
        self.db.stop(reason, drop_trailing_no_face=auto)
        print(f"[LIVE] Session {self.db.session_code} ended: {reason} "
              f"({self.frames} frames, {self.db.saved} events saved).")


END_MESSAGES = {
    "manual_stop": "Session ended.",
    "face_missing_timeout": "Session ended: nobody was in front of the camera for 15 seconds.",
    "driver_changed": "Session ended: another driver took the seat. That driver must log in and press Start.",
    "camera_failure": "Session ended: the camera stopped.",
}


def _mark_camera(session_id):
    """Tell camera_control that the camera in My dashboard is (still) recording."""
    cam = camera_control.camera
    with cam.lock:
        cam.browser_live = session_id is not None
        cam.active_session_id = session_id
        cam.last_seen = time.monotonic() if session_id is not None else None


def _stop_was_pressed(session_id):
    """The End button of My dashboard (POST /me/session/stop) leaves a 'stop' request."""
    cam = camera_control.camera
    with cam.lock:
        p = cam.pending_now()
        if p and p["action"] == "stop" and str(p["session_id"]) == str(session_id):
            cam.pending = None
            return True
    return False


# ---------------------------------------------------------------------------
# The WebSocket
# ---------------------------------------------------------------------------

@router.websocket("/ws/camera")
async def camera_socket(ws: WebSocket, token: str = "", car_id: str = ""):
    from backend.app.routers.cars import car_for_driver
    from backend.app.routers.documents import licence_problem

    await ws.accept()
    loop = asyncio.get_running_loop()

    car_error = None
    with SessionLocal() as db:
        user = user_from_token(token, db)
        driver = db.get(Driver, user.driver_id) if user is not None and user.role == "driver" else None
        driver_name = driver.full_name if driver else None
        own_settings = driver.detection_settings if driver else None
        car = None
        if driver is not None:
            car_error = licence_problem(db, driver.driver_id)        # approved, not expired licence?
            if not car_error:
                try:
                    car = car_for_driver(db, driver.driver_id, car_id)   # may this driver drive it?
                except ValueError as e:
                    car_error = str(e)
        car_key, car_label = (car.car_id, car.label) if car is not None else (None, None)
    if driver is None:
        await ws.send_json({"type": "error", "message": "Please log in as a driver again."})
        await ws.close(code=4401)
        return
    if car_error:
        await ws.send_json({"type": "error", "message": car_error})
        await ws.close(code=4403)
        return

    cam = camera_control.camera
    with cam.lock:
        busy = cam.online() and cam.active_session_id is not None
    if busy or not _one_session.acquire(blocking=False):
        await ws.send_json({"type": "error",
                            "message": "Another driver's session is running. Try again when it has ended."})
        await ws.close(code=4409)
        return

    live = None
    try:
        await ws.send_json({"type": "loading",
                            "message": "Loading the detection models (the first time takes a few seconds)..."})
        try:
            live = await loop.run_in_executor(_worker, LiveSession, driver.driver_id, driver_name,
                                              car_key, own_settings)
        except Exception as e:
            print(f"[LIVE] Could not start: {type(e).__name__}: {e}")
            await ws.send_json({"type": "error", "message": f"The session could not start: {e}"})
            await ws.close(code=1011)
            return

        session_id = live.db.session_id
        _mark_camera(session_id)
        await ws.send_json({"type": "started", "session_code": live.db.session_code,
                            "driver_name": driver_name, "car": car_label,
                            "own_settings": live.own_settings,
                            "face_check": live.processor.verifier is not None})

        while True:
            msg = await ws.receive()
            if msg["type"] == "websocket.disconnect":
                live.ended or await loop.run_in_executor(_worker, live.finish, "camera_failure")
                return
            _mark_camera(session_id)                       # still recording

            if _stop_was_pressed(session_id):
                break

            if msg.get("bytes") is not None:
                if len(msg["bytes"]) > MAX_FRAME_BYTES:
                    await ws.send_json({"type": "error", "message": "Camera picture too large."})
                    continue
                result = await loop.run_in_executor(_worker, live.handle_frame, msg["bytes"])
                if result.get("end"):
                    await loop.run_in_executor(_worker, live.finish, result["end"])
                    await ws.send_json({"type": "ended", "reason": result["end"],
                                        "message": END_MESSAGES.get(result["end"], "Session ended.")})
                    await ws.close()
                    return
                await ws.send_json(result)
                continue

            try:
                data = json.loads(msg.get("text") or "{}")
            except json.JSONDecodeError:
                continue
            if data.get("type") == "stop":
                break
            if data.get("type") == "calibrate":
                await loop.run_in_executor(_worker, live.processor.calibrate)
                await ws.send_json({"type": "info", "message": "Head position calibrated."})
            elif data.get("type") == "sos":
                clip = await loop.run_in_executor(_worker, live.processor.sos_announcement)
                await ws.send_json({"type": "info", "play": clip,
                                    "message": "Help has been requested."})

        # End pressed
        await loop.run_in_executor(_worker, live.finish, "manual_stop")
        await ws.send_json({"type": "ended", "reason": "manual_stop", "message": END_MESSAGES["manual_stop"]})
        await ws.close()

    except WebSocketDisconnect:
        if live is not None and not live.ended:
            await loop.run_in_executor(_worker, live.finish, "camera_failure")
    except Exception as e:                               # e.g. sending to a closed page
        print(f"[LIVE] Connection error: {type(e).__name__}: {e}")
    finally:
        if live is not None and not live.ended:          # any other error
            await loop.run_in_executor(_worker, live.finish, "camera_failure")
        _mark_camera(None)
        _one_session.release()
