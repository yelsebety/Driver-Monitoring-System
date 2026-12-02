
"""Sends the camera program's session and events to the FastAPI backend.

Works alongside the CSV logger, never instead of it.

Responsibilities:
- Create and track monitoring sessions.
- Look up registered drivers.
- Fetch active face embeddings for local recognition.
- Update session identity after successful recognition.
- Send behavior events in background batches.
- Preserve CSV logging as a backup.
"""

import threading
import time
from collections import deque
from datetime import datetime, timezone

import httpx

from backend.app.config import settings


TIMEOUT_SECONDS = 5.0
MAX_BATCH = 500
MAX_PENDING = 20000


def _now():
    """Return current time with timezone information."""
    return datetime.now(timezone.utc).astimezone()


class ApiLogger:

    def __init__(self, base_url, batch_seconds=3.0, enabled=True):
        self.base_url = base_url.rstrip("/")
        self.batch_seconds = batch_seconds
        self.enabled = enabled

        self.session_id = None
        self.session_code = None

        # Current session identity
        self.identity_status = "unknown"
        self.driver_id = None

        self.online = False
        self.sent = 0

        # Every camera request automatically includes the service API key.
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=TIMEOUT_SECONDS,
            headers={
                "X-Camera-API-Key": settings.camera_api_key
            }
        )

        self._queue = deque()
        self._held_no_face = []
        self._last_kept_time = None

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread = None

    # -------------------------------------------------
    # DRIVER LOOKUP
    # -------------------------------------------------

    def find_driver(self, name):
        """Find one active driver by exact full name.

        Returns:
            (driver_id, full_name), or (None, None).
        """

        if not self.enabled:
            return None, None

        try:
            resp = self._client.get(
                "/drivers/camera/lookup",
                params={"search": name}
            )
            resp.raise_for_status()

        except httpx.HTTPError as e:
            print(
                f"[API] Could not look up driver '{name}': {e}"
            )
            return None, None

        matches = [
            driver
            for driver in resp.json()
            if driver["full_name"].strip().lower()
            == name.strip().lower()
        ]

        if len(matches) != 1:
            names = ", ".join(
                driver["full_name"]
                for driver in resp.json()
            ) or "none"

            print(
                f"[API] No single active driver named '{name}' "
                f"(found: {names})"
            )

            return None, None

        return (
            matches[0]["driver_id"],
            matches[0]["full_name"]
        )

    # -------------------------------------------------
    # FETCH FACE EMBEDDINGS
    # -------------------------------------------------

    def get_recognition_embeddings(self):
        """Fetch active face embeddings for local recognition.

        The returned records contain biometric vectors.
        They should remain in memory and must not be logged.
        """

        if not self.enabled:
            return []

        try:
            resp = self._client.get(
                "/face-embeddings/recognition"
            )
            resp.raise_for_status()

            embeddings = resp.json()

            print(
                f"[API] Loaded {len(embeddings)} active "
                "face embeddings for recognition."
            )

            return embeddings

        except httpx.HTTPError as e:
            print(
                f"[API] Could not load recognition embeddings: "
                f"{type(e).__name__}."
            )
            return []

    # -------------------------------------------------
    # START SESSION
    # -------------------------------------------------

    def start(
        self,
        session_code,
        identity_status="unknown",
        driver_id=None,
        recognition_score=None
    ):
        """Create a new monitoring session."""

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
            resp = self._client.post(
                "/sessions/start",
                json=body
            )

        except httpx.HTTPError as e:
            print(
                f"[API] Not reachable at {self.base_url} "
                f"({type(e).__name__}). "
                "Saving to CSV only."
            )
            self.enabled = False
            return False

        if resp.status_code == 409 and session_code is not None:

            print(
                f"[API] Code {session_code} already exists; "
                "using the next free code."
            )

            body["session_code"] = None

            try:
                resp = self._client.post(
                    "/sessions/start",
                    json=body
                )

            except httpx.HTTPError as e:
                print(
                    f"[API] Not reachable ({type(e).__name__}). "
                    "Saving to CSV only."
                )
                self.enabled = False
                return False

        if resp.status_code != 201:
            print(
                f"[API] Could not start session "
                f"({resp.status_code}): {resp.text[:200]}"
            )
            self.enabled = False
            return False

        data = resp.json()

        self.session_id = data["session_id"]
        self.session_code = data["session_code"]

        self.identity_status = data["identity_status"]
        self.driver_id = data["driver_id"]

        self.online = True

        print(
            f"[API] Session {self.session_code} saved "
            f"({self.identity_status})."
        )

        self._thread = threading.Thread(
            target=self._sender_loop,
            daemon=True
        )
        self._thread.start()

        return True

    # -------------------------------------------------
    # UPDATE SESSION IDENTITY
    # -------------------------------------------------

    def update_identity(self, driver_id, recognition_score):
        """Assign a recognized driver to the current session.

        Manual assignments cannot be overwritten.
        An already recognized session cannot switch drivers.
        """

        if not self.enabled or self.session_id is None:
            return False

        if not driver_id:
            print("[API] Identity update skipped: missing driver ID.")
            return False

        if self.identity_status == "manual":
            print(
                "[API] Identity update skipped: "
                "session has a manual driver assignment."
            )
            return False

        if self.identity_status == "recognized":

            if str(self.driver_id) != str(driver_id):
                print(
                    "[API] Identity update rejected: "
                    "session is already assigned to another driver."
                )
                return False

            return True

        try:
            resp = self._client.patch(
                f"/sessions/{self.session_id}/identity",
                params={
                    "driver_id": driver_id,
                    "recognition_score": recognition_score,
                }
            )

            if resp.status_code == 200:

                data = resp.json()

                self.identity_status = data["identity_status"]
                self.driver_id = data["driver_id"]

                self.online = True

                print(
                    f"[API] Session {self.session_code} identity "
                    f"recognized: score {recognition_score:.4f}."
                )

                return True

            print(
                f"[API] Could not update identity "
                f"({resp.status_code}): {resp.text[:200]}"
            )

            self.online = False
            return False

        except httpx.HTTPError as e:
            print(
                f"[API] Identity update failed "
                f"({type(e).__name__})."
            )
            self.online = False
            return False

    # -------------------------------------------------
    # ADD BEHAVIOR EVENTS
    # -------------------------------------------------

    def add(self, behavior, ear, head_pose, confidence, alert):
        """Queue one behavior event for background submission."""

        if not self.enabled or self.session_id is None:
            return

        row = {
            "timestamp": _now().isoformat(),
            "behavior": behavior,
            "ear": (
                None if ear is None
                else round(float(ear), 3)
            ),
            "head_pose": head_pose,
            "confidence": (
                None if confidence is None
                else min(
                    1.0,
                    max(0.0, round(float(confidence), 3))
                )
            ),
            "alert_triggered": bool(alert),
        }

        no_face = ear is None and head_pose == "Away"

        with self._lock:

            if no_face:
                self._held_no_face.append(row)
                return

            self._queue.extend(self._held_no_face)
            self._held_no_face.clear()

            self._queue.append(row)
            self._last_kept_time = row["timestamp"]

            while len(self._queue) > MAX_PENDING:
                self._queue.popleft()

    # -------------------------------------------------
    # SEND EVENTS
    # -------------------------------------------------

    def _send_pending(self):
        """Send up to MAX_BATCH queued events."""

        with self._lock:
            batch = [
                self._queue[i]
                for i in range(min(MAX_BATCH, len(self._queue)))
            ]

        if not batch:
            return True

        try:
            resp = self._client.post(
                f"/sessions/{self.session_id}/events",
                json={"events": batch}
            )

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

            print(
                f"[API] Dropped {len(batch)} invalid events: "
                f"{resp.text[:200]}"
            )

            with self._lock:
                for _ in range(len(batch)):
                    self._queue.popleft()

        return False

    def _sender_loop(self):
        """Background thread that periodically sends queued events."""

        while not self._stop_event.wait(self.batch_seconds):

            while self._queue and self._send_pending():
                pass

    # -------------------------------------------------
    # STOP SESSION
    # -------------------------------------------------

    def stop(
        self,
        termination_reason,
        drop_trailing_no_face=False
    ):
        """Flush events and close the database session."""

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
                    self._last_kept_time = (
                        self._held_no_face[-1]["timestamp"]
                    )

            self._held_no_face.clear()

        # Try to send remaining events
        for _ in range(3):

            while self._queue and self._send_pending():
                pass

            if not self._queue:
                break

            time.sleep(1)

        if self._queue:
            print(
                f"[API] {len(self._queue)} events could not be sent. "
                "They remain safe in the CSV file."
            )

        ended_at = (
            self._last_kept_time
            if drop_trailing_no_face and self._last_kept_time
            else _now().isoformat()
        )

        try:
            resp = self._client.post(
                f"/sessions/{self.session_id}/stop",
                json={
                    "termination_reason": termination_reason,
                    "ended_at": ended_at,
                }
            )

            if resp.status_code == 200:

                data = resp.json()

                print(
                    f"[API] Session {self.session_code} closed: "
                    f"{data['status']}, "
                    f"{data['duration_seconds']} s, "
                    f"{self.sent} events, "
                    f"reason: {termination_reason}."
                )

            else:
                print(
                    f"[API] Could not close session "
                    f"({resp.status_code}): {resp.text[:200]}"
                )

        except httpx.HTTPError as e:
            print(
                f"[API] Could not close session "
                f"({type(e).__name__}). "
                "It stays 'running' in the database; "
                "the CSV is complete."
            )

        finally:
            self._client.close()
