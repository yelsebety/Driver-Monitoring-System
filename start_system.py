
import argparse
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

# Always use the project's virtual environment.
if sys.platform == "win32":
    VENV_PYTHON = ROOT / "venv" / "Scripts" / "python.exe"
else:
    VENV_PYTHON = ROOT / "venv" / "bin" / "python"

PYTHON = str(VENV_PYTHON)

API_URL = "http://127.0.0.1:8000"
DASHBOARD_URL = "http://127.0.0.1:3838"

API_PORT = 8000
DASHBOARD_PORT = 3838

processes = []


def print_step(message):
    print(f"\n[STARTUP] {message}", flush=True)


def check_file(path, description):
    if not path.is_file() or path.stat().st_size == 0:
        raise RuntimeError(f"Missing or empty {description}: {path}")

    print(f"  [OK] {description}")


def check_python_environment():
    print_step("Checking Python environment...")

    if not VENV_PYTHON.is_file():
        raise RuntimeError(
            "Virtual environment not found. Expected:\n"
            f"  {VENV_PYTHON}"
        )

    script = """
import cv2
import mediapipe
import ultralytics
import fastapi
import uvicorn
import yaml
import pandas
import sqlalchemy
import psycopg
import pydantic_settings
import jwt
import multipart
import pwdlib
import pgvector
import email_validator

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

    result = subprocess.run(
        [PYTHON, "-c", script],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )

    if result.returncode != 0:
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


def check_r_environment():
    print_step("Checking R and dashboard packages...")

    rscript = shutil.which("Rscript")

    if not rscript:
        raise RuntimeError(
            "Rscript was not found. Install R and add Rscript to PATH."
        )

    expression = (
    "packages <- c('shiny','dplyr','ggplot2','DT','httr2','jsonlite','websocket'); "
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
            '"DT", "httr2", "jsonlite", "websocket"))'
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

    wait_for_http(
        f"{API_URL}/health",
        process,
        "FastAPI",
    )

    return process


def start_dashboard():
    if port_is_open(DASHBOARD_PORT):
        raise RuntimeError(
            f"Port {DASHBOARD_PORT} is already occupied. "
            "Close the existing dashboard before launching another one."
        )

    rscript = shutil.which("Rscript")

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

    wait_for_http(
        DASHBOARD_URL,
        process,
        "Dashboard",
        timeout=60,
    )

    return process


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
        "--no-camera",
        action="store_true",
        help="Start only FastAPI and the dashboard.",
    )

    parser.add_argument(
        "--driver",
        help="Optional registered driver name for the camera session.",
    )

    return parser.parse_args()


def main():
    args = parse_args()

    print("=" * 55)
    print("       DRIVER MONITORING SYSTEM")
    print("=" * 55)

    try:
        check_python_environment()
        check_configuration_and_database()
        check_models()
        check_r_environment()

        print_step("Starting system components...")

        start_api()
        start_dashboard()

        print_step("Opening dashboard...")
        webbrowser.open(DASHBOARD_URL)

        if not args.no_camera:
            start_camera(args.driver)

        print("\n" + "=" * 55)
        print("  DRIVER MONITORING SYSTEM IS RUNNING")
        print("=" * 55)
        print(f"  Dashboard: {DASHBOARD_URL}")
        print(f"  API:       {API_URL}")
        print(f"  API docs:  {API_URL}/docs")

        if args.no_camera:
            print("  Camera:    Disabled (--no-camera)")
        else:
            print("  Camera:    Running")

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
