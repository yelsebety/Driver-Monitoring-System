import argparse
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parent

# Use the Python that runs this launcher, so whatever virtual environment is
# active (venv, driverenv, ...) is used for FastAPI and the camera as well.
# If none is active but the project has a "venv" folder, use that one.
PYTHON = sys.executable
_PROJECT_VENV = ROOT / "venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
if sys.prefix == sys.base_prefix and _PROJECT_VENV.is_file():
    PYTHON = str(_PROJECT_VENV)

RSCRIPT = None      # found by find_rscript()

API_URL = "http://127.0.0.1:8000"
DASHBOARD_URL = "http://127.0.0.1:3838"

API_PORT = 8000
DASHBOARD_PORT = 3838
PHONE_PORT = 8443          # --phone: https://<this computer>:8443 (backend/phone_proxy.py)

processes = []


def print_step(message):
    print(f"\n[STARTUP] {message}", flush=True)


def check_file(path, description):
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Missing or empty {description}: {path}")

    print(f"  [OK] {description}")


def check_python_environment():
    print_step("Checking Python environment...")

    if sys.prefix == sys.base_prefix and PYTHON == sys.executable:
        print("  [WARNING] No virtual environment is active. "
              "Activate it first if the packages are installed there.")
    print(f"  Python: {PYTHON}")

    # Only checks that the packages are INSTALLED (find_spec), without loading
    # them: importing ultralytics/torch just to check took 15-30 seconds.
    script = """
import importlib.util, sys
names = ["cv2", "mediapipe", "ultralytics", "fastapi", "uvicorn", "yaml", "pandas",
         "sqlalchemy", "psycopg", "pydantic_settings", "jwt", "multipart", "pwdlib",
         "pgvector", "email_validator", "httpx", "websockets", "cryptography"]
missing = [n for n in names if importlib.util.find_spec(n) is None]
if missing:
    print("Missing: " + ", ".join(missing), file=sys.stderr)
    sys.exit(1)
print("Python dependencies OK")
"""

    result = subprocess.run(
        [PYTHON, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "Python dependencies are missing or failed to import.\n"
            "Run: python -m pip install -r requirements.txt\n"
            f"{result.stderr[-2000:]}"
        )

    print("  [OK] Python dependencies")


def check_configuration_and_database():
    print_step("Checking configuration and database...")

    check_file(ROOT / ".env", ".env configuration file")
    check_file(ROOT / "config.yaml", "Camera configuration")

    script = """
from sqlalchemy import text
from backend.app.config import settings
from backend.app.database import engine

with engine.connect() as connection:
    connection.execute(text("SELECT 1"))

print("Configuration and database OK")
"""

    # Runs in the background while the models and R are checked
    # (connecting to Neon can take a few seconds when it was asleep).
    return subprocess.Popen(
        [PYTHON, "-c", script],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def finish_database_check(check):
    try:
        check.communicate(timeout=45)
    except subprocess.TimeoutExpired:
        check.kill()
        raise RuntimeError("The database did not answer within 45 seconds. Check your internet and .env.")

    if check.returncode != 0:
        raise RuntimeError(
            "Configuration or database connection failed.\n"
            "Check your .env configuration and database availability.\n"
            "Secret values are intentionally not displayed."
        )

    print("  [OK] Environment configuration")
    print("  [OK] Database connection (read-only check)")


def check_models():
    print_step("Checking computer vision models...")

    check_file(
        ROOT / "models" / "face_detection_yunet_2023mar.onnx",
        "YuNet face detection model",
    )

    check_file(
        ROOT / "models" / "face_recognition_sface_2021dec.onnx",
        "SFace recognition model",
    )

    check_file(
        ROOT / "models" / "face_landmarker.task",
        "MediaPipe face landmark model",
    )

    # Read the configured YOLO model from config.yaml.
    script = """
import yaml
from pathlib import Path

with open("config.yaml", encoding="utf-8") as file:
    config = yaml.safe_load(file)

print(config["object_detector"]["model"])
"""

    result = subprocess.run(
        [PYTHON, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError("Could not read the YOLO model from config.yaml.")

    model_name = result.stdout.strip()
    model_path = Path(model_name)

    if not model_path.is_absolute():
        model_path = ROOT / model_path

    if model_path.is_file() and model_path.stat().st_size > 0:
        print(f"  [OK] YOLO model: {model_name}")
    else:
        print(
            f"  [WARNING] YOLO model not found: {model_name}\n"
            "  Ultralytics may download it automatically on first run."
        )


def find_rscript(given=None):
    """Rscript.exe: --rscript, the RSCRIPT variable, PATH, the Windows registry
    (where the R installer records itself), then the usual install folders."""
    candidates = [given, os.environ.get("RSCRIPT"), shutil.which("Rscript")]

    if sys.platform == "win32":
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for key in (r"SOFTWARE\R-core\R64", r"SOFTWARE\R-core\R"):
                    try:
                        with winreg.OpenKey(hive, key) as k:
                            home = winreg.QueryValueEx(k, "InstallPath")[0]
                            candidates.append(str(Path(home) / "bin" / "Rscript.exe"))
                    except OSError:
                        pass
        except ImportError:
            pass
        folders = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "R",
                   Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "R",
                   Path(r"C:\R"), Path(r"D:\R"), Path(r"D:\Program Files\R")]
        for folder in folders:
            if folder.is_dir():
                candidates += [str(p) for p in sorted(folder.glob("R-*/bin/Rscript.exe"), reverse=True)]

    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def check_r_environment(given=None):
    global RSCRIPT
    print_step("Checking R and dashboard packages...")

    rscript = find_rscript(given)

    if not rscript:
        raise RuntimeError(
            "Rscript was not found.\n"
            "Open R (the R GUI), type  R.home(\"bin\")  and press Enter.\n"
            "Then start again with the folder it shows, for example:\n"
            '  python start_system.py --rscript "C:\\...\\R-4.4.1\\bin\\Rscript.exe"'
        )
    RSCRIPT = rscript

    expression = (
    "packages <- c('shiny','dplyr','ggplot2','DT','httr2','curl','jsonlite'); "
    "missing <- packages[!vapply(packages, requireNamespace, logical(1), quietly=TRUE)]; "
    "if (length(missing) > 0) { "
    "cat('Missing R packages:', paste(missing, collapse=', ')); "
    "quit(status=1) "
    "}; "
    "cat('R packages OK')"
)

    result = subprocess.run(
        [rscript, "-e", expression],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )

    if result.returncode != 0:
        raise RuntimeError(
            "R dashboard dependencies are missing.\n"
            f"{result.stdout}\n{result.stderr}\n"
            "Install them in R using:\n"
            'install.packages(c("shiny", "dplyr", "ggplot2", '
            '"DT", "httr2", "curl", "jsonlite"))'
        )

    print(f"  [OK] Rscript: {rscript}")
    print("  [OK] R dashboard packages")


def http_is_ready(url):
    try:
        with urllib.request.urlopen(url, timeout=2) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def port_is_open(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex(("127.0.0.1", port)) == 0


def wait_for_http(url, process, description, timeout=45):
    start = time.monotonic()

    while time.monotonic() - start < timeout:
        if process.poll() is not None:
            raise RuntimeError(
                f"{description} stopped unexpectedly during startup."
            )

        if http_is_ready(url):
            print(f"  [OK] {description} is responding")
            return

        time.sleep(0.5)

    raise RuntimeError(
        f"{description} did not become ready within {timeout} seconds."
    )


def start_process(command, description):
    print_step(f"Starting {description}...")

    process = subprocess.Popen(
        command,
        cwd=ROOT,
    )

    processes.append((process, description))
    return process


def start_api():
    # Reuse an already-running, healthy API rather than starting a duplicate.
    if http_is_ready(f"{API_URL}/health"):
        print("  [OK] An existing FastAPI server is already running.")
        return None

    if port_is_open(API_PORT):
        raise RuntimeError(
            f"Port {API_PORT} is occupied, but the expected API health "
            "endpoint is not responding. Stop the conflicting process first."
        )

    process = start_process(
        [
            PYTHON,
            "-m",
            "uvicorn",
            "backend.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(API_PORT),
        ],
        "FastAPI",
    )

    return process


def start_dashboard():
    if port_is_open(DASHBOARD_PORT):
        raise RuntimeError(
            f"Port {DASHBOARD_PORT} is already occupied. "
            "Close the existing dashboard before launching another one."
        )

    rscript = RSCRIPT

    expression = (
        "shiny::runApp("
        "appDir='frontend', "
        "host='127.0.0.1', "
        f"port={DASHBOARD_PORT}, "
        "launch.browser=FALSE)"
    )

    process = start_process(
        [rscript, "-e", expression],
        "R Shiny dashboard",
    )

    return process


def start_phone_address():
    """--phone: the whole system over HTTPS on the Wi-Fi, so a phone can be the camera."""
    if port_is_open(PHONE_PORT):
        raise RuntimeError(f"Port {PHONE_PORT} is already occupied. Close the other program first.")
    from backend.phone_proxy import lan_address, make_certificate
    address = lan_address()
    make_certificate(address)
    start_process([PYTHON, "-m", "backend.phone_proxy"], "Phone address (HTTPS)")
    return f"https://{address}:{PHONE_PORT}"


def start_camera(driver=None):
    command = [
        PYTHON,
        "-m",
        "backend.main",
    ]

    if driver:
        command.extend(["--driver", driver])

    return start_process(command, "Camera monitoring system")


def stop_processes():
    if not processes:
        return

    print_step("Stopping launched services...")

    for process, description in reversed(processes):
        if process.poll() is not None:
            continue

        print(f"  Stopping {description}...")

        process.terminate()

        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            print(f"  Force-stopping {description}...")
            process.kill()
            process.wait()


def parse_args():
    parser = argparse.ArgumentParser(
        description="Driver Monitoring System launcher"
    )

    parser.add_argument(
        "--camera-window",
        action="store_true",
        help="Also start the old camera program in its own window (backend/main.py). "
             "Normally not needed: the camera is in the driver's My dashboard.",
    )

    parser.add_argument(
        "--no-camera",
        action="store_true",
        help="(Kept for old commands: the camera program is not started anyway.)",
    )

    parser.add_argument(
        "--driver",
        help="Testing with the camera window: start a session at once for this "
             "registered driver (implies --camera-window).",
    )

    parser.add_argument(
        "--phone",
        action="store_true",
        help="Also open the system on https://<this computer>:8443, so a phone on the "
             "same Wi-Fi can log in and use its camera (browsers allow the camera only on https).",
    )

    parser.add_argument(
        "--rscript",
        help="Full path of Rscript.exe, if it is not found automatically.",
    )

    return parser.parse_args()


def main():
    args = parse_args()

    print("=" * 55)
    print("       DRIVER MONITORING SYSTEM")
    print("=" * 55)

    try:
        started = time.monotonic()
        check_python_environment()
        db_check = check_configuration_and_database()
        check_models()
        check_r_environment(args.rscript)
        finish_database_check(db_check)

        # The API and the dashboard start TOGETHER. The API loads the detection
        # models in the background; the camera itself opens in the driver's
        # browser (My dashboard -> Start). The old camera window only on request.
        print_step("Starting system components...")

        camera_window = (args.camera_window or bool(args.driver)) and not args.no_camera
        api = start_api()
        dashboard = start_dashboard()
        if camera_window:
            start_camera(args.driver)
        phone_url = start_phone_address() if args.phone else None

        if api is not None:
            wait_for_http(f"{API_URL}/health", api, "FastAPI")
        wait_for_http(DASHBOARD_URL, dashboard, "Dashboard", timeout=60)

        print_step("Opening dashboard...")
        webbrowser.open(DASHBOARD_URL)
        print(f"  Ready in {time.monotonic() - started:.0f} seconds.")

        print("\n" + "=" * 55)
        print("  DRIVER MONITORING SYSTEM IS RUNNING")
        print("=" * 55)
        print(f"  Dashboard: {DASHBOARD_URL}")
        print(f"  API:       {API_URL}")
        print(f"  API docs:  {API_URL}/docs")

        print("  Camera:    in My dashboard - a driver logs in and presses Start")
        if phone_url:
            print(f"  Phone:     {phone_url}")
            print("             same Wi-Fi; the first time tap Advanced -> Proceed (own certificate),")
            print("             and if Windows asks, allow Python on PRIVATE networks.")
        if camera_window:
            print("             (+ the camera program window: --camera-window)")

        print("\nPress Ctrl+C to stop the launched services.")

        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        print("\n[STARTUP] Shutdown requested.")

    except Exception as error:
        print(f"\n[ERROR] {error}")
        return 1

    finally:
        stop_processes()

    print("[STARTUP] System stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())