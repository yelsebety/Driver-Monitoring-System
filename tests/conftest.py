"""Shared setup for all tests. Run from the project root:   python -m pytest

Safety: the tests NEVER use the real database in .env.
- Settings are replaced here, before anything from backend/ is imported.
- tests/test_api.py needs its own EMPTY PostgreSQL database with pgvector, given in
  TEST_DATABASE_URL (for example a new database "dms_test" in the Neon project).
  Without it, those tests are skipped and every other test still runs.
"""

import os
import sys
import types
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Settings for the tests (environment variables win over the .env file)
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL",
    "postgresql://nobody:nothing@127.0.0.1:1/not_used",   # never connected to
)
os.environ["JWT_SECRET_KEY"] = "test-jwt-secret-key-for-pytest-only-0123456789"
os.environ["CAMERA_API_KEY"] = "test-camera-key-for-pytest-only-0123456789"
os.environ["DMS_PRELOAD_MODELS"] = "0"     # never load the camera models in the tests

# winsound exists only on Windows: give other systems a silent stand-in
if sys.platform != "win32" and "winsound" not in sys.modules:
    fake = types.ModuleType("winsound")
    fake.Beep = lambda frequency, duration: None
    sys.modules["winsound"] = fake