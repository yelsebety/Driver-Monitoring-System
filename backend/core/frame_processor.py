"""The detection of ONE session, frame by frame, for the camera in My dashboard.

The browser sends camera frames to the API (backend/app/live_camera.py), and
the API gives each frame to FrameProcessor.process(). It runs the same steps
and the same rules as the camera program (backend/main.py):

    face points (MediaPipe) -> EAR + head pose -> objects (YOLOv8s)
    -> behavior (BehaviorClassifier) -> alert -> "not responding" check
    -> face check (YuNet + SFace, IdentityVerifier) -> 15 s without a face

It does not save anything and does not draw on the image: it returns a
dictionary with the result, the boxes to draw, the clip the browser should
play, and the row to save. backend/app/live_camera.py saves the rows (CSV +
database) and sends the result back to the browser.

The heavy models are loaded once for the whole API (SharedModels) and used by
one session at a time.
"""

import time

from backend.core.alert_manager import AlertManager
from backend.core.behavior_classifier import BehaviorClassifier
from backend.core.camera import load_config
from backend.core.ear_calculator import EarTracker, average_ear
from backend.core.emergency_watch import NotRespondingWatch
from backend.core.head_pose import HeadPoseEstimator
from backend.core.identity_verifier import IdentityVerifier
from backend.utils.proximity import compute_regions

RECOGNITION_THRESHOLD = 0.55      # same as backend/main.py
NO_FACE_END_SECONDS = 15          # same as backend/main.py


class SharedModels:
    """MediaPipe, YOLOv8s and YuNet/SFace, loaded once (a few seconds)."""

    def __init__(self, cfg=None):
        from backend.core.face_mesh import FaceMesh
        from backend.core.object_detector import ObjectDetector

        self.cfg = cfg or load_config()
        obj_cfg = self.cfg["object_detector"]
        self.face_mesh = FaceMesh()
        self.object_detector = ObjectDetector(obj_cfg["model"], obj_cfg["confidence"],
                                              obj_cfg["target_classes"])
        try:
            from backend.core.face_recognition import FaceRecognizer
            self.face_recognizer = FaceRecognizer(threshold=RECOGNITION_THRESHOLD)
        except Exception as e:                       # missing model files
            print(f"[LIVE] Face recognition unavailable: {type(e).__name__}: {e}")
            self.face_recognizer = None


class FrameProcessor:
    """One session's trackers, timers and face check."""

    def __init__(self, models, driver_id, driver_name, embeddings=None, clock=None, cfg=None):
        """cfg: config.yaml with this driver's own values written in
        (backend/app/driver_settings.py); None = config.yaml as it is."""
        self.models = models
        self.clock = clock or (lambda: time.monotonic())
        cfg = cfg or models.cfg
        hp, ear, beh = cfg["head_pose"], cfg["ear"], cfg["behavior_classifier"]
        alert_cfg = cfg.get("alert_manager", {})

        self.driver_id = str(driver_id)
        self.driver_name = driver_name
        self.pose = HeadPoseEstimator(hp["yaw_threshold"], hp["pitch_down_threshold"])
        self.ear_tracker = EarTracker(ear["threshold"], ear["drowsy_seconds"])
        self.classifier = BehaviorClassifier(
            ear_threshold=beh["ear_threshold"], drowsy_seconds=beh["drowsy_seconds"],
            away_seconds=beh["away_seconds"], object_use_seconds=beh["object_use_seconds"],
            log_csv=beh.get("log_csv"))
        self.alerts = AlertManager(
            sound_enabled=alert_cfg.get("sound_enabled", True),
            cooldown_seconds=alert_cfg.get("cooldown_seconds", 3.0),
            mode="browser",
            voices_dir=alert_cfg.get("voices_dir", "sounds/alerts"),
            repeat_seconds=alert_cfg.get("repeat_seconds", 5.0))
        self.not_responding = NotRespondingWatch()

        now = self.clock()
        self.missing_face_since = None
        self.emergency_until = 0.0
        self.last_check = 0.0

        # Face check: only when enrolled faces and the recognition models exist
        self.verifier = None
        recognizer = models.face_recognizer
        if recognizer is not None and embeddings:
            recognizer.load_database_embeddings(
                [{"driver_id": str(r["driver_id"]), "embedding": r["embedding"]} for r in embeddings])
            if recognizer.database_embeddings:
                self.verifier = IdentityVerifier(self.driver_id, started_at=now)

    # ------------------------------------------------------------------

    def calibrate(self):
        """The driver looks straight ahead and presses Calibrate."""
        self.pose.calibrate()

    def sos_announcement(self):
        """SOS pressed: say 'Help has been requested.' in the browser."""
        self.alerts.announce("sos")
        self.emergency_until = self.clock() + 15
        return self.alerts.take_clip()

    def process(self, frame):
        """frame: a BGR image (numpy array). Returns a dict (see the end)."""
        now = self.clock()
        h, w = frame.shape[:2]
        points = self.models.face_mesh.process(frame)

        out = {"end": None, "verification": None, "emergency": False}

        # ---- 15 s without a face: the driver left -------------------------
        if points is None:
            if self.missing_face_since is None:
                self.missing_face_since = now
            if now - self.missing_face_since >= NO_FACE_END_SECONDS:
                out["end"] = "face_missing_timeout"
                return out
        else:
            self.missing_face_since = None

        # ---- face check ---------------------------------------------------
        if self.verifier is not None:
            event = self.verifier.timed_out(now)
            if (event is None and points is not None
                    and now - self.last_check >= self.verifier.check_interval):
                self.last_check = now
                try:
                    result = self.models.face_recognizer.recognize(frame)
                    matched = str(result["driver_id"]) if result["recognized"] else None
                    event = self.verifier.update(matched, now, result.get("score"))
                except Exception as e:
                    print(f"[LIVE] Recognition error: {type(e).__name__}: {e}")
            if event == "driver_changed":
                out["end"] = "driver_changed"
                return out
            if event in ("verified", "mismatch", "not_verified"):
                out["verification"] = {"status": event,
                                       "observed_driver_id": self.verifier.observed_driver_id,
                                       "score": self.verifier.best_score}

        # ---- eyes and head ------------------------------------------------
        ear_state = {"ear": 0.0, "eye_closed": False, "closed_duration": 0.0,
                     "drowsy": False, "blink_count": 0}
        head = None
        if points is not None:
            ear_state = self.ear_tracker.update(average_ear(points))
            pose = self.pose.estimate(points, w, h)
            if pose is not None:
                pitch, yaw, _ = pose
                head = self.pose.classify(pitch, yaw)

        # ---- objects and behavior -----------------------------------------
        detections = self.models.object_detector.detect(frame)
        regions = compute_regions(points)
        state, reason = self.classifier.update(ear_state, head, detections, regions)
        self.alerts.trigger(state, self.classifier.behavior)

        # ---- eyes closed 25 s despite the alerts --------------------------
        if self.not_responding.update(ear_state.get("closed_duration", 0.0)):
            out["emergency"] = True
            self.alerts.announce("not_responding")
            self.emergency_until = now + 15

        behavior = self.classifier.behavior
        out.update({
            "state": state,
            "behavior": behavior,
            "reason": reason,
            "ear": None if points is None else round(float(ear_state["ear"]), 3),
            "head_pose": head or ("Away" if points is None else None),
            "confidence": round(float(self.classifier.confidence), 3),
            "face_found": points is not None,
            "seconds_without_face": None if self.missing_face_since is None
                                    else round(now - self.missing_face_since, 1),
            "boxes": [{"label": d["label"], "conf": round(float(d["conf"]), 2),
                       "box": [int(v) for v in d["box"]]} for d in detections],
            "mouth": None if regions.get("mouth") is None
                     else [int(v) for v in regions["mouth"]],
            "play": self.alerts.take_clip(),
            "emergency_banner": now < self.emergency_until,
            "verification_status": None if self.verifier is None else self.verifier.status,
            "frame_size": [w, h],
        })
        # the row saved to the CSV and the database (same as the camera program)
        out["row"] = dict(behavior=behavior, ear=out["ear"], head_pose=head or "Away",
                          confidence=out["confidence"], alert=(state != "Normal"))
        return out
