import argparse
import time

import cv2

from backend.core.alert_manager import AlertManager
from backend.core.behavior_classifier import BehaviorClassifier
from backend.core.camera import Camera, load_config
from backend.core.ear_calculator import EarTracker, average_ear
from backend.core.face_mesh import FaceMesh
from backend.core.head_pose import HeadPoseEstimator
from backend.core.object_detector import ObjectDetector
from backend.storage.api_logger import ApiLogger
from backend.storage.csv_logger import CsvLogger
from backend.utils.proximity import compute_regions


def parse_args():
    parser = argparse.ArgumentParser(description="Driver Monitoring System")
    parser.add_argument(
        "--driver",
        help='Full name of the registered driver, e.g. --driver "Ali Ahmed". '
             "Without it, the session is saved as 'unknown'.",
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

    cam = Camera(
        cam_cfg["index"],
        cam_cfg["width"],
        cam_cfg["height"]
    )

    face_mesh = FaceMesh()

    pose_est = HeadPoseEstimator(
        hp_cfg["yaw_threshold"],
        hp_cfg["pitch_down_threshold"]
    )

    ear_tracker = EarTracker(
        ear_cfg["threshold"],
        ear_cfg["drowsy_seconds"]
    )

    obj_det = ObjectDetector(
        obj_cfg["model"],
        obj_cfg["confidence"],
        obj_cfg["target_classes"]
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

    # One new session file (S01, S02, ...) per run
    log_cfg = cfg.get(
        "logging",
        {
            "sessions_dir": "data/sessions",
            "interval_seconds": 1.0
        }
    )

    logger = CsvLogger(
        log_cfg["sessions_dir"],
        log_cfg["interval_seconds"]
    )

    print(f"Logging session {logger.session_id} to {logger.path}")

    # -------------------------------------------------
    # DATABASE (through the FastAPI backend)
    # The CSV above is always written; the database is extra.
    # -------------------------------------------------

    api_cfg = cfg.get("api", {})

    api = ApiLogger(
        api_cfg.get("url", "http://127.0.0.1:8000"),
        batch_seconds=api_cfg.get("batch_seconds", 3.0),
        enabled=api_cfg.get("enabled", True) and not args.no_api,
    )

    driver_id = None
    identity_status = "unknown"

    if args.driver:
        driver_id, driver_name = api.find_driver(args.driver)
        if driver_id:
            identity_status = "manual"
            print(f"Driver: {driver_name}")
        else:
            print("Driver not found: this session is saved as 'unknown'.")

    api.start(
        session_code=logger.session_id,
        identity_status=identity_status,
        driver_id=driver_id,
    )

    # -------------------------------------------------
    # AUTOMATIC SHUTDOWN CONFIGURATION
    # -------------------------------------------------

    NO_FACE_SHUTDOWN_SECONDS = 10

    missing_face_since = None
    auto_shutdown = False

    # Why the session ended (saved in the database)
    termination_reason = "manual_stop"

    print("Driver Monitoring System Running...")
    print("1. Look straight ahead and press 'c' to calibrate head pose.")
    print("2. Press 'q' to quit.")
    print("3. System automatically shuts down after 10 seconds without a face.")

    while True:

        frame = cam.read()

        if frame is None:
            print("Camera stopped sending frames.")
            termination_reason = "camera_failure"
            break

        h, w = frame.shape[:2]

        points = face_mesh.process(frame)

        # -------------------------------------------------
        # AUTOMATIC SHUTDOWN IF FACE IS MISSING FOR 10 SEC
        # -------------------------------------------------

        if points is None:

            # Start the timer when the face first disappears.
            if missing_face_since is None:
                missing_face_since = time.monotonic()

                print("Face missing. Starting 10-second shutdown timer...")

            missing_duration = (
                time.monotonic() - missing_face_since
            )

            if missing_duration >= NO_FACE_SHUTDOWN_SECONDS:

                print(
                    "Face missing for 10 seconds. "
                    "Automatically shutting down session."
                )

                auto_shutdown = True
                termination_reason = "face_missing_timeout"
                break

        else:

            # Face detected again: reset the timer.
            missing_face_since = None

        # -------------------------------------------------
        # INITIALIZE FRAME DETECTION VALUES
        # -------------------------------------------------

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
                head_label = pose_est.classify(pitch, yaw)

        # -------------------------------------------------
        # OBJECT DETECTION AND BEHAVIOR CLASSIFICATION
        # -------------------------------------------------

        detections = obj_det.detect(frame)

        # Where the mouth and face are:
        # objects away from them are ignored.
        regions = compute_regions(points)

        state, reason = classifier.update(
            ear_state,
            head_label,
            detections,
            regions
        )

        # Trigger audio and visual alerts based on behavior.
        alert_mgr.trigger(state)

        # -------------------------------------------------
        # SAVE RESULT TO SESSION CSV
        # -------------------------------------------------

        row = dict(
            behavior=classifier.behavior,
            ear=ear_state["ear"] if points is not None else None,
            head_pose=head_label or "Away",
            confidence=classifier.confidence,
            alert=(state != "Normal"),
        )

        # The same row goes to the CSV and (in the background) to the database
        if logger.log(**row):
            api.add(**row)

        # -------------------------------------------------
        # DRAW MOUTH AREA
        # -------------------------------------------------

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

        # -------------------------------------------------
        # DRAW DETECTED OBJECTS
        # -------------------------------------------------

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

        # -------------------------------------------------
        # HUD BANNER
        # -------------------------------------------------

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
            f"EAR: {ear_state['ear']:.2f} | Head: {head_label or 'Missing'}",
            (10, 105),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2,
        )

        # Database status at the bottom of the window
        if api.enabled:
            db_text = (f"DB: {api.session_code} saved ({api.sent} events)"
                       if api.online else "DB: offline - saving to CSV")
            db_color = (0, 255, 0) if api.online else (0, 0, 255)
        else:
            db_text, db_color = "DB: off - CSV only", (200, 200, 200)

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
            break

        if key == ord("c"):
            pose_est.calibrate()
            print("Head pose calibrated.")

    # -------------------------------------------------
    # SESSION CLEANUP
    # -------------------------------------------------

    if auto_shutdown:

        print("Cleaning up final no-face rows...")

        removed_rows = logger.trim_terminal_no_face()

        print(f"Removed {removed_rows} terminal no-face rows.")

    logger.close()

    # Same rule for the database: after an auto-shutdown the final no-face
    # rows are dropped, then the session is closed with its reason
    api.stop(termination_reason, drop_trailing_no_face=auto_shutdown)

    face_mesh.close()
    cam.release()
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()