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
from backend.core.emergency_watch import NotRespondingWatch
from backend.core.identity_verifier import IdentityVerifier
from backend.core.object_detector import ObjectDetector
from backend.storage.api_logger import ApiLogger
from backend.storage.camera_link import CameraLink
from backend.storage.csv_logger import CsvLogger
from backend.utils.proximity import compute_regions


# -------------------------------------------------
# AUTOMATIC FACE RECOGNITION SETTINGS
# -------------------------------------------------

RECOGNITION_THRESHOLD = 0.55


# -------------------------------------------------
# SESSION LIFECYCLE
# A session starts when a driver presses Start in "My dashboard" and ends
# when they press End, when nobody is in front of the camera for
# NO_FACE_END_SECONDS, or when ANOTHER enrolled driver takes the seat
# (backend/core/identity_verifier.py). Then the camera waits for the next Start.
# -------------------------------------------------

NO_FACE_END_SECONDS = 15
NOTICE_SECONDS = 10      # how long a message stays on the waiting screen


def parse_args():
    parser = argparse.ArgumentParser(description="Driver Monitoring System")

    parser.add_argument(
        "--driver",
        help='For testing: start one session right away for this registered '
             'driver, e.g. --driver "Ali Ahmed" (no Start button needed). '
             "Normally sessions start with the Start button in My dashboard.",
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
    link = None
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

        if api_enabled:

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

        else:

            print("[IDENTITY] API disabled. CSV-only mode.")

        # The Start / End buttons of the dashboard reach the camera through this
        link = CameraLink(api_cfg.get("url", "http://127.0.0.1:8000"), enabled=api_enabled)
        link.start()

        # -------------------------------------------------
        # SESSION INITIALIZATION
        # A fresh set of components is created every time.
        # -------------------------------------------------

        def start_session(driver_id=None, driver_name=None, by_login=False):
            """by_login: the driver pressed Start in My dashboard (driver_id given).
            Otherwise --driver NAME (testing) or no driver (CSV-only mode)."""

            print("\n[SESSION] Starting new monitoring session...")

            api = ApiLogger(
                api_cfg.get("url", "http://127.0.0.1:8000"),
                batch_seconds=api_cfg.get("batch_seconds", 3.0),
                enabled=api_enabled,
            )

            identity_status = "unknown"

            if by_login:
                identity_status = "login"
                print(f"[IDENTITY] Started by the driver's login: {driver_name}")

            elif manual_mode and api.enabled:
                driver_id, driver_name = api.find_driver(args.driver)
                if driver_id:
                    identity_status = "manual"
                    print(f"[IDENTITY] Manual driver selected: {driver_name}")
                else:
                    print("[IDENTITY] Manual driver was not found. Session will remain unknown.")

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

            print(f"[SESSION] Logging to CSV: {logger.path}")

            link.active_session_id = api.session_id

            # ---------------------------------------------
            # FACE CHECK: is the person in the seat the driver who pressed Start?
            # ---------------------------------------------

            verifier = None

            if by_login and api.online:
                loaded = False
                if face_recognizer is not None:
                    try:
                        records = api.get_recognition_embeddings()
                        face_recognizer.load_database_embeddings(records or [])
                        loaded = bool(face_recognizer.database_embeddings)
                    except Exception as e:
                        print(f"[VERIFY] Could not load the enrolled faces: {type(e).__name__}: {e}")
                if loaded:
                    verifier = IdentityVerifier(driver_id, started_at=time.monotonic())
                    print("[VERIFY] Checking that the face matches the logged-in driver...")
                else:
                    print("[VERIFY] No enrolled faces / recognition unavailable: "
                          "the session is marked 'not verified' for the admin.")
                    link.report_verification(api.session_id, "not_verified")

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
                mode=alert_cfg.get("mode", "voice"),
                voices_dir=alert_cfg.get("voices_dir", "sounds/alerts"),
                repeat_seconds=alert_cfg.get("repeat_seconds", 5.0),
            )

            print(f"[SESSION] Session {logger.session_id} is active.")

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

                "verifier": verifier,
                "last_check": 0.0,

                "not_responding": NotRespondingWatch(),
                "emergency_banner_until": 0.0,
            }


        # -------------------------------------------------
        # SESSION CLEANUP
        # -------------------------------------------------

        def stop_session(active_session, reason, auto_ended=False):

            if active_session is None:
                return

            logger = active_session["logger"]
            api = active_session["api"]
            verifier = active_session["verifier"]

            print(f"\n[SESSION] Ending session: {reason}")

            # Never checked successfully: the admin reviews it
            if verifier is not None and verifier.status == "pending":
                link.report_verification(api.session_id, "not_verified")

            link.active_session_id = None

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

        missing_face_since = None
        notice = None            # (text, until) shown on the waiting screen

        quit_application = False

        print("\n========================================")
        print(" DRIVER MONITORING SYSTEM")
        print("========================================")
        print("[SYSTEM] Waiting for a driver to log in and press Start.")
        print(f"[SYSTEM] A session ends with End, or after {NO_FACE_END_SECONDS} s without a face.")
        print("[SYSTEM] Press 'q' to quit, 's' to call for help (SOS).")
        print("========================================\n")

        if manual_mode:
            session = start_session()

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
            # WAITING FOR A DRIVER (no session, nothing recorded)
            # =============================================

            if session is None:

                cmd = link.next_command()

                if cmd is not None and cmd["action"] == "start":
                    session = start_session(cmd["driver_id"], cmd["driver_name"], by_login=True)
                    missing_face_since = None
                    notice = None
                    continue

                cv2.putText(frame, "WAITING FOR A DRIVER", (10, 40),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 200, 255), 2)
                cv2.putText(frame, "Log in to the dashboard and press Start", (10, 75),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2)

                if notice is not None and current_time < notice[1]:
                    cv2.putText(frame, notice[0], (10, 110),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)

                status_text = ("Dashboard connected" if link.connected
                               else "Dashboard not reachable - start the API")
                cv2.putText(frame, status_text, (10, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.6,
                            (0, 255, 0) if link.connected else (0, 0, 255), 2)

                cv2.imshow("Driver Monitoring System", frame)

                key = cv2.waitKey(1) & 0xFF

                if key == ord("q"):
                    quit_application = True

                elif key == ord("s"):
                    if link.report_emergency("sos", details="S key on the camera (no session running)"):
                        notice = ("SOS sent - help has been requested.", current_time + NOTICE_SECONDS)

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
            # END: the driver pressed End in My dashboard
            # ---------------------------------------------

            cmd = link.next_command()

            if (cmd is not None and cmd["action"] == "stop"
                    and str(cmd["session_id"]) == str(api.session_id)):
                stop_session(session, "manual_stop")
                session = None
                notice = ("Session ended with the End button.", current_time + NOTICE_SECONDS)
                continue

            # ---------------------------------------------
            # END AFTER 15 SECONDS WITHOUT A FACE (the driver left)
            # ---------------------------------------------

            if points is None:

                if missing_face_since is None:
                    missing_face_since = current_time
                    print(f"[SESSION] Face missing. Ending in {NO_FACE_END_SECONDS} s if nobody returns...")

                if current_time - missing_face_since >= NO_FACE_END_SECONDS:
                    print(f"[SESSION] No face for {NO_FACE_END_SECONDS} seconds: ending the session.")
                    stop_session(session, "face_missing_timeout", auto_ended=True)
                    session = None
                    missing_face_since = None
                    notice = (f"Session ended: nobody in the seat for {NO_FACE_END_SECONDS} s.",
                              current_time + NOTICE_SECONDS)
                    continue

            else:

                missing_face_since = None

            # ---------------------------------------------
            # FACE CHECK: the logged-in driver, someone else, or nobody known?
            # ---------------------------------------------

            verifier = session["verifier"]

            if verifier is not None:

                event = verifier.timed_out(current_time)

                if (event is None and points is not None
                        and current_time - session["last_check"] >= verifier.check_interval):

                    session["last_check"] = current_time

                    try:
                        result = face_recognizer.recognize(frame)
                        matched = result["driver_id"] if result["recognized"] else None
                        event = verifier.update(matched, current_time, result.get("score"))
                    except Exception as e:
                        print(f"[VERIFY] Recognition error: {type(e).__name__}: {e}")

                if event in ("verified", "mismatch", "not_verified"):
                    print({"verified": "[VERIFY] Face matches the logged-in driver.",
                           "mismatch": "[VERIFY] The face is ANOTHER enrolled driver: "
                                       "session flagged for the admin.",
                           "not_verified": "[VERIFY] No enrolled driver matched: "
                                           "session flagged for the admin."}[event])
                    link.report_verification(api.session_id, event,
                                             verifier.observed_driver_id, verifier.best_score)

                elif event == "driver_changed":
                    print("[VERIFY] Another enrolled driver took the seat: ending the session.")
                    stop_session(session, "driver_changed")
                    session = None
                    notice = ("Different driver detected - log in and press Start.",
                              current_time + NOTICE_SECONDS)
                    continue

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

            alert_mgr.trigger(state, classifier.behavior)

            # ---------------------------------------------
            # DRIVER NOT RESPONDING: eyes closed for 25 s despite the alerts
            # (the time is NOT_RESPONDING_SECONDS in backend/core/emergency_watch.py)
            # ---------------------------------------------

            if session["not_responding"].update(ear_state.get("closed_duration", 0.0)):
                print("[EMERGENCY] Eyes closed for "
                      f"{session['not_responding'].seconds:.0f} s: driver not responding.")
                link.report_emergency(
                    "not_responding", session_id=api.session_id,
                    details=f"Eyes closed for {session['not_responding'].seconds:.0f} seconds "
                            "despite the drowsiness alerts")
                alert_mgr.announce("not_responding")
                session["emergency_banner_until"] = current_time + 15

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

            name = session["driver_name"] or "Unknown"
            verifier = session["verifier"]
            identity_color = (255, 255, 255)

            if session["identity_status"] != "login":
                identity_text = f"Driver: {name} ({session['identity_status']})"
            elif verifier is None:
                identity_text = f"Driver: {name} - face not checked (admin will review)"
                identity_color = (0, 165, 255)
            elif verifier.status == "verified":
                identity_text = f"Driver: {name} - face verified"
                identity_color = (0, 255, 0)
            elif verifier.status == "pending":
                identity_text = f"Driver: {name} - checking face..."
            elif verifier.status == "mismatch":
                identity_text = f"Driver: {name} - FACE IS ANOTHER DRIVER (flagged)"
                identity_color = (0, 0, 255)
            else:
                identity_text = f"Driver: {name} - face not recognized (flagged)"
                identity_color = (0, 165, 255)

            cv2.putText(
                frame,
                identity_text,
                (10, 140),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                identity_color,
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

            if current_time < session["emergency_banner_until"]:
                cv2.rectangle(frame, (0, h // 2 - 35), (w, h // 2 + 25), (0, 0, 200), -1)
                cv2.putText(frame, "EMERGENCY - HELP HAS BEEN REQUESTED", (10, h // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)

            cv2.imshow("Driver Monitoring System", frame)

            key = cv2.waitKey(1) & 0xFF

            if key == ord("q"):

                quit_application = True

            elif key == ord("s"):

                # SOS from the camera window (e.g. the dashboard is not at hand)
                if link.report_emergency("sos", session_id=api.session_id,
                                         details="S key on the camera"):
                    alert_mgr.announce("sos")
                    session["emergency_banner_until"] = current_time + 15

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

        if link is not None:
            link.close()

        if face_mesh is not None:
            face_mesh.close()

        if cam is not None:
            cam.release()

        cv2.destroyAllWindows()

        print("[SYSTEM] Driver Monitoring System stopped.")


if __name__ == "__main__":
    main()