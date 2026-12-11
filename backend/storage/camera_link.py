"""The camera program's line to the Start / End buttons in the dashboard.

A background thread asks the API about once a second what to do
(GET /camera/command) and tells it which session the camera is recording.
Commands ("start" for a driver, "stop" for a session) wait in a queue that the
camera loop reads with next_command(), so the video never stutters.

Also reports the face check of a driver-started session
(PATCH /sessions/{id}/verification) and emergencies (POST /emergencies/camera).
"""

import queue
import threading

import httpx

from backend.app.config import settings

POLL_SECONDS = 1.0


class CameraLink:

    def __init__(self, base_url, enabled=True):
        self.enabled = enabled
        self.connected = False             # last poll reached the API
        self.active_session_id = None      # set by the camera loop
        self._commands = queue.Queue()
        self._stop = threading.Event()
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=3.0,
            headers={"X-Camera-API-Key": settings.camera_api_key},
        )
        self._thread = None

    def start(self):
        if self.enabled:
            self._thread = threading.Thread(target=self._loop, daemon=True)
            self._thread.start()

    def close(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=3)
        self._client.close()

    def next_command(self):
        """The next command, or None. Never waits."""
        try:
            return self._commands.get_nowait()
        except queue.Empty:
            return None

    def report_verification(self, session_id, status, observed_driver_id=None, score=None):
        if not self.enabled or session_id is None:
            return False
        body = {"verification_status": status}
        if observed_driver_id:
            body["observed_driver_id"] = str(observed_driver_id)
        if score is not None:
            body["recognition_score"] = max(-1.0, min(1.0, float(score)))
        try:
            r = self._client.patch(f"/sessions/{session_id}/verification", json=body)
            if r.status_code == 200:
                return True
            print(f"[VERIFY] Could not report '{status}' ({r.status_code}): {r.text[:150]}")
        except httpx.HTTPError as e:
            print(f"[VERIFY] Could not report '{status}' ({type(e).__name__})")
        return False

    def report_emergency(self, kind, session_id=None, details=None):
        """kind: 'sos' (S key) or 'not_responding'. Returns True when the dashboard got it."""
        if not self.enabled:
            return False
        body = {"kind": kind}
        if session_id:
            body["session_id"] = str(session_id)
        if details:
            body["details"] = details[:500]
        try:
            r = self._client.post("/emergencies/camera", json=body)
            if r.status_code == 201:
                print(f"[EMERGENCY] '{kind}' sent to the dashboard.")
                return True
            print(f"[EMERGENCY] Could not send '{kind}' ({r.status_code}): {r.text[:150]}")
        except httpx.HTTPError as e:
            print(f"[EMERGENCY] Could not send '{kind}' ({type(e).__name__}) - API not reachable")
        return False

    def _loop(self):
        was_connected = None
        while not self._stop.is_set():
            params = {}
            if self.active_session_id:
                params["active_session_id"] = str(self.active_session_id)
            try:
                r = self._client.get("/camera/command", params=params)
                self.connected = r.status_code == 200
                if self.connected:
                    cmd = r.json()
                    if cmd.get("action") in ("start", "stop"):
                        self._commands.put(cmd)
                elif r.status_code == 401:
                    print("[CAMERA] The API refused the camera key (check CAMERA_API_KEY in .env).")
            except httpx.HTTPError:
                self.connected = False
            if self.connected != was_connected:
                print("[CAMERA] Connected to the dashboard: waiting for Start."
                      if self.connected else "[CAMERA] API not reachable: Start/End buttons unavailable.")
                was_connected = self.connected
            self._stop.wait(POLL_SECONDS)