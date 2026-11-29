"""Sends the camera program's session and events to the FastAPI backend.

It works NEXT TO the CSV logger, never instead of it:
- every row written to the CSV is also queued here;
- a background thread sends the queued rows to the API every few seconds,
  in one batch (never one request per camera frame);
- if the API or the internet is down, nothing crashes: rows wait in memory
  and are retried, and the CSV file always keeps everything.

Typical use (see backend/main.py):

    api = ApiLogger(url, batch_seconds=3)
    api.start(session_code="S22", identity_status="manual", driver_id=...)
    api.add(behavior=..., ear=..., head_pose=..., confidence=..., alert=...)
    ...
    api.stop("manual_stop")
"""

import threading
import time
from collections import deque
from datetime import datetime, timezone

import httpx

TIMEOUT_SECONDS = 5.0
MAX_BATCH = 500            # the API accepts at most 500 events per request
MAX_PENDING = 20000        # keep at most ~5.5 hours of 1-per-second rows in memory


def _now():
    """Current time WITH the time zone (the API refuses times without one)."""
    return datetime.now(timezone.utc).astimezone()


class ApiLogger:

    def __init__(self, base_url, batch_seconds=3.0, enabled=True):
        self.base_url = base_url.rstrip("/")
        self.batch_seconds = batch_seconds
        self.enabled = enabled

        self.session_id = None          # the database id (UUID) of this session
        self.session_code = None
        self.online = False             # did the last request succeed?
        self.sent = 0                   # events saved in the database so far

        self._client = httpx.Client(base_url=self.base_url, timeout=TIMEOUT_SECONDS)
        self._queue = deque()           # rows waiting to be sent
        self._held_no_face = []         # trailing no-face rows (see add())
        self._last_kept_time = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None

    # -------------------------------------------------
    # START
    # -------------------------------------------------
    def find_driver(self, name):
        """Returns (driver_id, full_name) of the ACTIVE driver with this exact name
        (case does not matter), or (None, None) if not found / API down."""
        if not self.enabled:
            return None, None
        try:
            resp = self._client.get("/drivers", params={"search": name})
            resp.raise_for_status()
        except httpx.HTTPError as e:
            print(f"[API] Could not look up driver '{name}': {e}")
            return None, None
        matches = [d for d in resp.json()
                   if d["full_name"].strip().lower() == name.strip().lower()]
        if len(matches) != 1:
            names = ", ".join(d["full_name"] for d in resp.json()) or "none"
            print(f"[API] No single active driver named '{name}' (found: {names})")
            return None, None
        return matches[0]["driver_id"], matches[0]["full_name"]

    def start(self, session_code, identity_status="unknown", driver_id=None,
              recognition_score=None):
        """Creates the session in the database. Returns True if it worked.
        If it fails, the API part is switched off for this run (CSV continues)."""
        if not self.enabled:
            print("[API] Disabled: saving to CSV only.")
            return False

        body = {
            "session_code": session_code,
            "identity_status": identity_status,
            "driver_id": driver_id,
            "recognition_score": recognition_score,
            "started_at": _now().isoformat(),
        }
        try:
            resp = self._client.post("/sessions/start", json=body)
        except httpx.HTTPError as e:
            print(f"[API] Not reachable at {self.base_url} ({type(e).__name__}). "
                  f"Is uvicorn running? Saving to CSV only.")
            self.enabled = False
            return False
        if resp.status_code == 409 and session_code is not None:
            # This code is already used in the database (e.g. recorded on another
            # laptop): let the database choose the next free code instead
            print(f"[API] Code {session_code} already exists in the database; "
                  f"using the next free code there.")
            body["session_code"] = None
            try:
                resp = self._client.post("/sessions/start", json=body)
            except httpx.HTTPError as e:
                print(f"[API] Not reachable ({type(e).__name__}). Saving to CSV only.")
                self.enabled = False
                return False
        if resp.status_code != 201:
            print(f"[API] Could not start the session ({resp.status_code}): "
                  f"{resp.text[:200]}. Saving to CSV only.")
            self.enabled = False
            return False

        data = resp.json()
        self.session_id = data["session_id"]
        self.session_code = data["session_code"]
        self.online = True
        print(f"[API] Session {self.session_code} saved in the database "
              f"({identity_status}).")

        self._thread = threading.Thread(target=self._sender_loop, daemon=True)
        self._thread.start()
        return True

    # -------------------------------------------------
    # EVENTS
    # -------------------------------------------------
    def add(self, behavior, ear, head_pose, confidence, alert):
        """Queues one row. Call it with exactly what was written to the CSV.

        Rows with no face (no EAR, head 'Away') are held back until a face
        is seen again. If the session ends by the 10-second auto-shutdown,
        those held rows are dropped, exactly like the CSV's
        trim_terminal_no_face()."""
        if not self.enabled or self.session_id is None:
            return

        row = {
            "timestamp": _now().isoformat(),
            "behavior": behavior,
            "ear": None if ear is None else round(float(ear), 3),
            "head_pose": head_pose,
            "confidence": None if confidence is None
                          else min(1.0, max(0.0, round(float(confidence), 3))),
            "alert_triggered": bool(alert),
        }
        no_face = ear is None and head_pose == "Away"

        with self._lock:
            if no_face:
                self._held_no_face.append(row)
                return
            # A face is back: the held rows were in the middle, so keep them
            self._queue.extend(self._held_no_face)
            self._held_no_face.clear()
            self._queue.append(row)
            self._last_kept_time = row["timestamp"]
            while len(self._queue) > MAX_PENDING:   # never use unlimited memory
                self._queue.popleft()

    def _send_pending(self):
        """Sends up to 500 queued rows. Keeps them if sending fails."""
        with self._lock:
            batch = [self._queue[i] for i in range(min(MAX_BATCH, len(self._queue)))]
        if not batch:
            return True
        try:
            resp = self._client.post(f"/sessions/{self.session_id}/events",
                                     json={"events": batch})
        except httpx.HTTPError:
            self.online = False
            return False

        if resp.status_code == 201:
            with self._lock:
                for _ in range(len(batch)):
                    self._queue.popleft()
            self.sent += len(batch)
            self.online = True
            return True

        self.online = False
        if resp.status_code == 422:
            # The API refused the data itself: retrying will never work, so drop it
            print(f"[API] Dropped {len(batch)} invalid events: {resp.text[:200]}")
            with self._lock:
                for _ in range(len(batch)):
                    self._queue.popleft()
        return False

    def _sender_loop(self):
        """Background thread: every few seconds, send what is waiting."""
        while not self._stop_event.wait(self.batch_seconds):
            while self._queue and self._send_pending():
                pass

    # -------------------------------------------------
    # STOP
    # -------------------------------------------------
    def stop(self, termination_reason, drop_trailing_no_face=False):
        """Sends the last events, then closes the session with a reason:
        manual_stop, face_missing_timeout, camera_failure, system_interruption."""
        if self._thread is not None:
            self._stop_event.set()
            self._thread.join(timeout=TIMEOUT_SECONDS + 1)

        if not self.enabled or self.session_id is None:
            self._client.close()
            return

        with self._lock:
            if not drop_trailing_no_face:
                self._queue.extend(self._held_no_face)
                if self._held_no_face:
                    self._last_kept_time = self._held_no_face[-1]["timestamp"]
            self._held_no_face.clear()

        # Last attempts to send what is left
        for _ in range(3):
            while self._queue and self._send_pending():
                pass
            if not self._queue:
                break
            time.sleep(1)
        if self._queue:
            print(f"[API] {len(self._queue)} events could not be sent. "
                  f"They are safe in the CSV file.")

        # After an auto-shutdown, the session ends at the last moment a face was seen
        ended_at = (self._last_kept_time
                    if drop_trailing_no_face and self._last_kept_time
                    else _now().isoformat())
        try:
            resp = self._client.post(f"/sessions/{self.session_id}/stop",
                                     json={"termination_reason": termination_reason,
                                           "ended_at": ended_at})
            if resp.status_code == 200:
                d = resp.json()
                print(f"[API] Session {self.session_code} closed: {d['status']}, "
                      f"{d['duration_seconds']} s, {self.sent} events, "
                      f"reason: {termination_reason}.")
            else:
                print(f"[API] Could not close the session ({resp.status_code}): "
                      f"{resp.text[:200]}")
        except httpx.HTTPError as e:
            print(f"[API] Could not close the session ({type(e).__name__}). "
                  f"It stays 'running' in the database; the CSV is complete.")
        finally:
            self._client.close()