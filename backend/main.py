import argparse
import time

import cv2

from backend.core.alert_manager import AlertManager
from backend.core.behavior_classifier import BehaviorClassifier
from backend.core.camera import Camera, load_config
from backend.core.ear_calculator import EarTracker, average_ear
from backend.core.face_mesh import FaceMesh
from backend.core.face_recognition import FaceRecognizer
from backend.core.head_pose import HeadPoseEstimator
from backend.core.object_detector import ObjectDetector
from backend.storage.api_logger import ApiLogger
from backend.storage.csv_logger import CsvLogger
from backend.utils.proximity import compute_regions


# -------------------------------------------------
# AUTOMATIC FACE RECOGNITION SETTINGS
# -------------------------------------------------

RECOGNITION_THRESHOLD = 0.55
RECOGNITION_INTERVAL = 0.5
REQUIRED_CONSECUTIVE_MATCHES = 5
RECOGNITION_TIMEOUT_SECONDS = 30


# -------------------------------------------------
# SESSION LIFECYCLE SETTINGS
# -------------------------------------------------

FACE_START_SECONDS = 3
NO_FACE_END_SECONDS = 10


def parse_args():
    parser = argparse.ArgumentParser(description="Driver Monitoring System")

    parser.add_argument(
        "--driver",
        help='Full name of the registered driver, e.g. --driver "Ali Ahmed". '
             "Without it, the session is saved as 'unknown' unless "
             "automatic recognition identifies the driver.",
    )

    parser.add_argument(
        "--no-api",
        action="store_true",
        help="Do not send anything to the API (CSV only, like before).",
    )

    return parser.parse_args()


def main():
    args = parse_args()
    cfg = load_config()

    cam_cfg = cfg["camera"]
    hp_cfg = cfg["head_pose"]
    ear_cfg = cfg["ear"]
    obj_cfg = cfg["object_detector"]
    beh_cfg = cfg["behavior_classifier"]

    alert_cfg = cfg.get(
        "alert_manager",
        {"sound_enabled": True, "cooldown_seconds": 3.0}
    )

    log_cfg = cfg.get(
        "logging",
        {
            "sessions_dir": "data/sessions",
            "interval_seconds": 1.0
        }
    )

    api_cfg = cfg.get("api", {})

    # -------------------------------------------------
    # APPLICATION-LEVEL COMPONENTS
    # These are initialized only once.
    # -------------------------------------------------

    cam = None
    face_mesh = None
    obj_det = None
    face_recognizer = None

    session = None

    try:
        cam = Camera(
            cam_cfg["index"],
            cam_cfg["width"],
            cam_cfg["height"]
        )

        if not cam.is_open():
            raise RuntimeError("Could not open camera.")

        face_mesh = FaceMesh()

        obj_det = ObjectDetector(
            obj_cfg["model"],
            obj_cfg["confidence"],
            obj_cfg["target_classes"]
        )

        print("[SYSTEM] Camera and detection models initialized.")

        # -------------------------------------------------
        # LOAD FACE RECOGNITION MODEL ONCE
        # -------------------------------------------------

        api_enabled = (
            api_cfg.get("enabled", True)
            and not args.no_api
        )

        manual_mode = bool(args.driver)

        if api_enabled and not manual_mode:

            try:
                face_recognizer = FaceRecognizer(
                    threshold=RECOGNITION_THRESHOLD
                )

                print("[IDENTITY] Recognition model ready.")

            except Exception as e:
                face_recognizer = None

                print(
                    "[IDENTITY] Recognition unavailable: "
                    f"{type(e).__name__}: {e}"
                )

        elif manual_mode:

            print("[IDENTITY] Manual driver mode enabled.")

        else:

            print("[IDENTITY] API disabled. CSV-only mode.")

        # -------------------------------------------------
        # SESSION INITIALIZATION
        # A fresh set of components is created every time.
        # -------------------------------------------------

        def start_session():

            print("\n[SESSION] Starting new monitoring session...")

            api = ApiLogger(
                api_cfg.get("url", "http://127.0.0.1:8000"),
                batch_seconds=api_cfg.get("batch_seconds", 3.0),
                enabled=api_enabled,
            )

            driver_id = None
            driver_name = None
            identity_status = "unknown"

            # ---------------------------------------------
            # MANUAL DRIVER IDENTIFICATION
            # ---------------------------------------------

            if manual_mode and api.enabled:

                driver_id, driver_name = api.find_driver(args.driver)

                if driver_id:
                    identity_status = "manual"

                    print(
                        f"[IDENTITY] Manual driver selected: "
                        f"{driver_name}"
                    )

                else:
                    print(
                        "[IDENTITY] Manual driver was not found. "
                        "Session will remain unknown."
                    )

            elif manual_mode:

                print(
                    "[IDENTITY] API disabled. "
                    "Manual driver lookup unavailable."
                )

            # ---------------------------------------------
            # CREATE DATABASE SESSION, THEN THE CSV BACKUP
            # The database gives the session code (S36, S37, ...) and
            # the CSV backup gets the same name. Without the database,
            # the CSV takes the next free local number as before.
            # ---------------------------------------------

            api.start(
                session_code=None,
                identity_status=identity_status,
                driver_id=driver_id,
            )

            logger = CsvLogger(
                log_cfg["sessions_dir"],
                log_cfg["interval_seconds"],
                session_id=api.session_code if api.online else None,
            )

            print(
                f"[SESSION] Logging to CSV: {logger.path}"
            )

            # ---------------------------------------------
            # SESSION-SPECIFIC RECOGNITION STATE
            # ---------------------------------------------

            recognition_candidate_id = None
            recognition_candidate_count = 0

            last_recognition_time = 0.0
            recognition_started_at = None
            recognition_timed_out = False

            identity_assigned = identity_status in (
                "manual",
                "recognized"
            )

            recognition_available = False

            if (
                not manual_mode
                and api.enabled
                and api.session_id is not None
                and face_recognizer is not None
            ):

                print("[IDENTITY] Loading active driver embeddings...")

                try:
                    embedding_records = api.get_recognition_embeddings()

                    if embedding_records:

                        face_recognizer.load_database_embeddings(
                            embedding_records
                        )

                        if face_recognizer.database_embeddings:

                            recognition_available = True
                            recognition_started_at = time.monotonic()

                            print(
                                "[IDENTITY] Automatic recognition enabled."
                            )

                        else:
                            print(
                                "[IDENTITY] No valid embeddings available. "
                                "Session will remain unknown."
                            )

                    else:
                        face_recognizer.load_database_embeddings([])

                        print(
                            "[IDENTITY] No active embeddings retrieved. "
                            "Session will remain unknown."
                        )

                except Exception as e:

                    face_recognizer.load_database_embeddings([])

                    print(
                        "[IDENTITY] Could not retrieve embeddings: "
                        f"{type(e).__name__}: {e}"
                    )

            elif manual_mode:

                print(
                    "[IDENTITY] Automatic recognition skipped "
                    "(manual mode)."
                )

            elif not api.enabled:

                print(
                    "[IDENTITY] API unavailable or disabled. "
                    "Automatic recognition skipped."
                )

            elif face_recognizer is None:

                print(
                    "[IDENTITY] Recognition model unavailable. "
                    "Session will remain unknown."
                )

            # ---------------------------------------------
            # FRESH MONITORING COMPONENTS
            # ---------------------------------------------

            pose_est = HeadPoseEstimator(
                hp_cfg["yaw_threshold"],
                hp_cfg["pitch_down_threshold"]
            )

            ear_tracker = EarTracker(
                ear_cfg["threshold"],
                ear_cfg["drowsy_seconds"]
            )

            classifier = BehaviorClassifier(
                ear_threshold=beh_cfg["ear_threshold"],
                drowsy_seconds=beh_cfg["drowsy_seconds"],
                away_seconds=beh_cfg["away_seconds"],
                object_use_seconds=beh_cfg["object_use_seconds"],
                log_csv=beh_cfg["log_csv"],
            )

            alert_mgr = AlertManager(
                sound_enabled=alert_cfg["sound_enabled"],
                cooldown_seconds=alert_cfg["cooldown_seconds"],
            )

            print(
                f"[SESSION] Session {logger.session_id} is active."
            )

            return {
                "logger": logger,
                "api": api,
                "pose_est": pose_est,
                "ear_tracker": ear_tracker,
                "classifier": classifier,
                "alert_mgr": alert_mgr,

                "driver_id": driver_id,
                "driver_name": driver_name,

                "identity_status": identity_status,
                "identity_assigned": identity_assigned,

                "recognition_candidate_id": recognition_candidate_id,
                "recognition_candidate_count": recognition_candidate_count,
                "recognition_started_at": recognition_started_at,
                "last_recognition_time": last_recognition_time,
                "recognition_timed_out": recognition_timed_out,
                "recognition_available": recognition_available,
            }

        # -------------------------------------------------
        # SESSION CLEANUP
        # -------------------------------------------------

        def stop_session(active_session, reason, auto_ended=False):

            if active_session is None:
                return

            logger = active_session["logger"]
            api = active_session["api"]

            print(f"\n[SESSION] Ending session: {reason}")

            if auto_ended:

                print("[SESSION] Cleaning up final no-face rows...")

                removed_rows = logger.trim_terminal_no_face()

                print(
                    f"[SESSION] Removed {removed_rows} "
                    "terminal no-face CSV rows."
                )

            logger.close()

            api.stop(
                reason,
                drop_trailing_no_face=auto_ended
            )

            print("[SESSION] Session cleanup complete.")

        # -------------------------------------------------
        # APPLICATION STATE
        # -------------------------------------------------

        face_start_since = None
        missing_face_since = None

        quit_application = False

        print("\n========================================")
        print(" DRIVER MONITORING SYSTEM")
        print("========================================")
        print("[SYSTEM] Waiting for a driver...")
        print(
            f"[SYSTEM] Face must be visible for "
            f"{FACE_START_SECONDS} seconds to start."
        )
        print("[SYSTEM] Press 'q' to quit.")
        print("========================================\n")

        # -------------------------------------------------
        # MAIN CAMERA LOOP
        # -------------------------------------------------

        while not quit_application:

            frame = cam.read()

            if frame is None:

                print("[ERROR] Camera stopped sending frames.")

                if session is not None:
                    stop_session(
                        session,
                        "camera_failure"
                    )
                    session = None

                break

            h, w = frame.shape[:2]

            # FaceMesh runs continuously, including standby.
            points = face_mesh.process(frame)

            current_time = time.monotonic()

            # =============================================
            # STANDBY MODE
            # =============================================

            if session is None:

                if points is not None:

                    if face_start_since is None:

                        face_start_since = current_time

                        print(
                            "[STANDBY] Face detected. "
                            "Starting 3-second confirmation..."
                        )

                    visible_duration = (
                        current_time - face_start_since
                    )

                    remaining = max(
                        0,
                        FACE_START_SECONDS - visible_duration
                    )

                    cv2.putText(
                        frame,
                        "FACE DETECTED",
                        (10, 40),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.9,
                        (0, 255, 0),
                        2
                    )

                    cv2.putText(
                        frame,
                        f"Starting in: {remaining:.1f}s",
                        (10, 80),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.8,
                        (0, 255, 0),
                        2
                    )

                    if visible_duration >= FACE_START_SECONDS:

                        session = start_session()

                        # The face that triggered startup is already
                        # visible, so the missing-face timer is clear.
                        missing_face_since = None

                        # Reset the standby timer.
                        face_start_since = None

                else:

                    # The face must remain continuously visible.
                    face_start_since = None

                    cv2.putText(
                        frame,
                        "WAITING FOR DRIVER...",
                        (10, 40),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.9,
                        (0, 200, 255),
                        2
                    )

                cv2.putText(
                    frame,
                    "STANDBY MODE",
                    (10, h - 20),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    (200, 200, 200),
                    2
                )

                cv2.imshow("Driver Monitoring System", frame)

                key = cv2.waitKey(1) & 0xFF

                if key == ord("q"):
                    quit_application = True

                continue

            # =============================================
            # ACTIVE MONITORING SESSION
            # =============================================

            logger = session["logger"]
            api = session["api"]

            pose_est = session["pose_est"]
            ear_tracker = session["ear_tracker"]
            classifier = session["classifier"]
            alert_mgr = session["alert_mgr"]

            # ---------------------------------------------
            # END SESSION AFTER 10 SECONDS WITHOUT A FACE
            # ---------------------------------------------

            if points is None:

                if missing_face_since is None:

                    missing_face_since = current_time

                    print(
                        "[SESSION] Face missing. "
                        "Starting 10-second end timer..."
                    )

                missing_duration = (
                    current_time - missing_face_since
                )

                if missing_duration >= NO_FACE_END_SECONDS:

                    print(
                        "[SESSION] Face missing for 10 seconds. "
                        "Ending session and returning to standby."
                    )

                    stop_session(
                        session,
                        "face_missing_timeout",
                        auto_ended=True
                    )

                    session = None
                    missing_face_since = None
                    face_start_since = None

                    continue

            else:

                missing_face_since = None

            # ---------------------------------------------
            # AUTOMATIC DRIVER RECOGNITION
            # ---------------------------------------------

            if (
                face_recognizer is not None
                and session["recognition_available"]
                and not session["identity_assigned"]
                and not session["recognition_timed_out"]
            ):

                current_time = time.monotonic()

                recognition_started_at = (
                    session["recognition_started_at"]
                )

                if (
                    recognition_started_at is not None
                    and current_time - recognition_started_at
                    >= RECOGNITION_TIMEOUT_SECONDS
                ):

                    session["recognition_timed_out"] = True

                    session["recognition_candidate_id"] = None
                    session["recognition_candidate_count"] = 0

                    print(
                        "[IDENTITY] Recognition timed out after "
                        f"{RECOGNITION_TIMEOUT_SECONDS} seconds. "
                        "Session will remain unknown."
                    )

                elif (
                    points is not None
                    and current_time - session["last_recognition_time"]
                    >= RECOGNITION_INTERVAL
                ):

                    session["last_recognition_time"] = current_time

                    try:

                        result = face_recognizer.recognize(frame)

                        if result["recognized"]:

                            current_driver_id = result["driver_id"]
                            recognition_score = result["score"]

                            if (
                                current_driver_id
                                == session["recognition_candidate_id"]
                            ):

                                session["recognition_candidate_count"] += 1

                            else:

                                session["recognition_candidate_id"] = (
                                    current_driver_id
                                )

                                session["recognition_candidate_count"] = 1

                            print(
                                f"[IDENTITY] Candidate match: "
                                f"{session['recognition_candidate_count']}/"
                                f"{REQUIRED_CONSECUTIVE_MATCHES}, "
                                f"score: {recognition_score:.4f}"
                            )

                            if (
                                session["recognition_candidate_count"]
                                >= REQUIRED_CONSECUTIVE_MATCHES
                            ):

                                print(
                                    "[IDENTITY] Stable match confirmed. "
                                    "Updating session..."
                                )

                                success = api.update_identity(
                                    current_driver_id,
                                    recognition_score
                                )

                                if success:

                                    session["identity_assigned"] = True

                                    print(
                                        "[IDENTITY] Driver successfully "
                                        f"assigned: {current_driver_id}"
                                    )

                                else:

                                    print(
                                        "[IDENTITY] API identity update "
                                        "failed. Will retry recognition."
                                    )

                        else:

                            session["recognition_candidate_id"] = None
                            session["recognition_candidate_count"] = 0

                    except Exception as e:

                        print(
                            "[IDENTITY] Recognition error: "
                            f"{type(e).__name__}: {e}"
                        )

                        # Disable recognition for this session only.
                        session["recognition_available"] = False

            # ---------------------------------------------
            # FRAME DETECTION VALUES
            # ---------------------------------------------

            ear_state = {
                "ear": 0.0,
                "eye_closed": False,
                "closed_duration": 0.0,
                "drowsy": False,
                "blink_count": 0,
            }

            head_label = None

            if points is not None:

                ear_val = average_ear(points)

                ear_state = ear_tracker.update(ear_val)

                pose_res = pose_est.estimate(points, w, h)

                if pose_res is not None:

                    pitch, yaw, _ = pose_res

                    head_label = pose_est.classify(
                        pitch,
                        yaw
                    )

            # ---------------------------------------------
            # OBJECT DETECTION AND BEHAVIOR CLASSIFICATION
            # ---------------------------------------------

            detections = obj_det.detect(frame)

            regions = compute_regions(points)

            state, reason = classifier.update(
                ear_state,
                head_label,
                detections,
                regions
            )

            alert_mgr.trigger(state)

            # ---------------------------------------------
            # SAVE RESULT TO SESSION CSV AND API
            # ---------------------------------------------

            row = dict(
                behavior=classifier.behavior,
                ear=ear_state["ear"] if points is not None else None,
                head_pose=head_label or "Away",
                confidence=classifier.confidence,
                alert=(state != "Normal"),
            )

            if logger.log(**row):
                api.add(**row)

            # ---------------------------------------------
            # DRAW MOUTH AREA
            # ---------------------------------------------

            if regions["mouth"] is not None:

                mx1, my1, mx2, my2 = map(
                    int,
                    regions["mouth"]
                )

                cv2.rectangle(
                    frame,
                    (mx1, my1),
                    (mx2, my2),
                    (255, 128, 0),
                    1
                )

            # ---------------------------------------------
            # DRAW DETECTED OBJECTS
            # ---------------------------------------------

            for det in detections:

                x1, y1, x2, y2 = det["box"]

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    (0, 165, 255),
                    2
                )

                cv2.putText(
                    frame,
                    f"{det['label']} ({det['conf']:.2f})",
                    (x1, max(20, y1 - 8)),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 165, 255),
                    2,
                )

            # ---------------------------------------------
            # HUD BANNER
            # ---------------------------------------------

            colors = {
                "Normal": (0, 255, 0),
                "Distracted": (0, 165, 255),
                "Drowsy": (0, 0, 255)
            }

            banner_color = colors.get(
                state,
                (255, 255, 255)
            )

            cv2.putText(
                frame,
                f"State: {classifier.behavior}",
                (10, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                1.0,
                banner_color,
                2
            )

            cv2.putText(
                frame,
                f"Reason: {reason}",
                (10, 70),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                banner_color,
                2
            )

            cv2.putText(
                frame,
                f"EAR: {ear_state['ear']:.2f} | "
                f"Head: {head_label or 'Missing'}",
                (10, 105),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (255, 255, 255),
                2,
            )

            # ---------------------------------------------
            # IDENTITY STATUS ON HUD
            # ---------------------------------------------

            if api.identity_status == "manual":

                identity_text = (
                    f"Driver: {session['driver_name'] or 'Manual'}"
                )

            elif api.identity_status == "recognized":

                identity_text = (
                    f"Driver: {str(api.driver_id)[:8]}"
                )

            elif session["recognition_timed_out"]:

                identity_text = (
                    "Driver: Unknown (Recognition timed out)"
                )

            elif session["recognition_candidate_count"] > 0:

                identity_text = (
                    f"Identifying: "
                    f"{session['recognition_candidate_count']}/"
                    f"{REQUIRED_CONSECUTIVE_MATCHES}"
                )

            elif session["recognition_available"]:

                identity_text = "Driver: Unknown"

            else:

                identity_text = "Driver: Recognition unavailable"

            cv2.putText(
                frame,
                identity_text,
                (10, 140),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (255, 255, 255),
                2,
            )

            # ---------------------------------------------
            # DATABASE STATUS
            # ---------------------------------------------

            if api.enabled:

                db_text = (
                    f"DB: {api.session_code} saved "
                    f"({api.sent} events)"
                    if api.online
                    else "DB: offline - saving to CSV"
                )

                db_color = (
                    (0, 255, 0)
                    if api.online
                    else (0, 0, 255)
                )

            else:

                db_text = "DB: off - CSV only"
                db_color = (200, 200, 200)

            cv2.putText(
                frame,
                db_text,
                (10, h - 15),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                db_color,
                2,
            )

            cv2.imshow("Driver Monitoring System", frame)

            key = cv2.waitKey(1) & 0xFF

            if key == ord("q"):

                quit_application = True

            elif key == ord("c"):

                pose_est.calibrate()

                print("[SYSTEM] Head pose calibrated.")

    except KeyboardInterrupt:

        print("\n[SYSTEM] Keyboard interrupt received.")

    except Exception as e:

        print(
            f"\n[ERROR] {type(e).__name__}: {e}"
        )

        raise

    finally:

        # ---------------------------------------------
        # CLOSE ANY ACTIVE SESSION
        # ---------------------------------------------

        if session is not None:

            try:
                stop_session(
                    session,
                    "manual_stop"
                )

            except Exception as e:

                print(
                    "[SESSION] Cleanup error: "
                    f"{type(e).__name__}: {e}"
                )

        # ---------------------------------------------
        # CLOSE APPLICATION-LEVEL COMPONENTS
        # ---------------------------------------------

        if face_mesh is not None:
            face_mesh.close()

        if cam is not None:
            cam.release()

        cv2.destroyAllWindows()

        print("[SYSTEM] Driver Monitoring System stopped.")


if __name__ == "__main__":
    main()