"""FastAPI backend, end to end: logins, roles, camera key, sessions, driver data,
scores and login accounts.

These tests need their OWN empty PostgreSQL database with pgvector, for example
a new database "dms_test" in the Neon project (Neon -> Databases -> New database).
Put its connection string in TEST_DATABASE_URL and run (PowerShell):

    $env:TEST_DATABASE_URL = "postgresql://...neon.tech/dms_test?sslmode=require"
    python -m pytest tests/test_api.py -v

Without TEST_DATABASE_URL these tests are skipped. The test database is EMPTIED at
the start of every run, so the tests refuse any database that already has the
project's tables but was not created by these tests (e.g. the real database).
"""

import os
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

if not os.environ.get("TEST_DATABASE_URL"):
    pytest.skip("TEST_DATABASE_URL is not set (see the top of tests/test_api.py)",
                allow_module_level=True)

from fastapi.testclient import TestClient
from sqlalchemy import inspect, text

from backend.app.config import settings
from backend.app.database import Base, SessionLocal, engine
from backend.app.main import app
from backend.app.models import User
from backend.app.security import password_hasher

MARKER = "dms_pytest_marker"
CAMERA = {"X-Camera-API-Key": settings.camera_api_key}
PASSWORD = "test-pass-123"


# ---------------------------------------------------------------- setup

@pytest.fixture(scope="module")
def client():
    tables = set(inspect(engine).get_table_names())
    if "users" in tables and MARKER not in tables:
        pytest.exit("TEST_DATABASE_URL points to a database with real project tables. "
                    "Use an EMPTY database for the tests.", returncode=1)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        conn.execute(text(f"CREATE TABLE IF NOT EXISTS {MARKER} (created_at timestamptz DEFAULT now())"))
    # Fresh tables every run, so they always match models.py (safe: this database
    # carries the marker table, so it is the test database)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)

    with SessionLocal() as db:
        for name, email, role in [("Test Admin", "admin@test.example", "admin"),
                                  ("Test Observer", "observer@test.example", "observer")]:
            db.add(User(full_name=name, email=email, role=role, is_active=True,
                        password_hash=password_hasher.hash(PASSWORD)))
        db.commit()

    with TestClient(app) as c:
        yield c


def login(client, email, password=PASSWORD):
    r = client.post("/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["access_token"]}


@pytest.fixture(scope="module")
def admin(client):
    return login(client, "admin@test.example")


@pytest.fixture(scope="module")
def observer(client):
    return login(client, "observer@test.example")


def new_driver(client, admin, name=None):
    name = name or f"Driver {uuid.uuid4().hex[:6]}"
    r = client.post("/drivers", headers=admin,
                    json={"full_name": name, "email": f"{uuid.uuid4().hex[:8]}@drivers.example"})
    assert r.status_code == 201, r.text
    return r.json()


def record_session(client, driver_id, drowsy=0, phone=0, normal=100, identity="recognized"):
    """What the camera program does: start, send events, stop."""
    start = datetime.now(timezone.utc) - timedelta(minutes=10)
    body = {"identity_status": identity, "started_at": start.isoformat()}
    if driver_id:
        body["driver_id"] = driver_id
    r = client.post("/sessions/start", headers=CAMERA, json=body)
    assert r.status_code == 201, r.text
    sid = r.json()["session_id"]
    behaviors = ["Drowsy"] * drowsy + ["Using Phone"] * phone + ["Normal"] * normal
    events = [{"timestamp": (start + timedelta(seconds=i)).isoformat(), "behavior": b,
               "ear": 0.15 if b == "Drowsy" else 0.3, "head_pose": "Forward",
               "confidence": 0.9, "alert_triggered": b != "Normal"}
              for i, b in enumerate(behaviors)]
    r = client.post(f"/sessions/{sid}/events", headers=CAMERA, json={"events": events})
    assert r.status_code in (200, 201), r.text
    r = client.post(f"/sessions/{sid}/stop", headers=CAMERA,
                    json={"termination_reason": "manual_stop",
                          "ended_at": (start + timedelta(seconds=len(events))).isoformat()})
    assert r.status_code == 200, r.text
    return sid


# ---------------------------------------------------------------- logins

def test_health_is_open(client):
    assert client.get("/health").json()["status"] == "ok"


@pytest.mark.parametrize("path", ["/drivers", "/sessions", "/events/export", "/live/state",
                                  "/leaderboard", "/users", "/auth/me", "/health/db"])
def test_data_needs_a_login(client, path):
    assert client.get(path).status_code == 401


def test_wrong_password_is_refused(client):
    r = client.post("/auth/login", json={"email": "admin@test.example", "password": "wrong-password"})
    assert r.status_code == 401


def test_me_shows_the_role(client, admin, observer):
    assert client.get("/auth/me", headers=admin).json()["role"] == "admin"
    assert client.get("/auth/me", headers=observer).json()["role"] == "observer"


def test_observer_reads_but_cannot_change(client, admin, observer):
    assert client.get("/drivers", headers=observer).status_code == 200
    assert client.post("/drivers", headers=observer, json={"full_name": "Nope"}).status_code == 403
    assert client.get("/users", headers=observer).status_code == 403


# ---------------------------------------------------------------- camera

def test_camera_endpoints_need_the_camera_key(client, admin):
    body = {"identity_status": "unknown"}
    assert client.post("/sessions/start", json=body).status_code == 401
    assert client.post("/sessions/start", json=body,
                       headers={"X-Camera-API-Key": "wrong-key"}).status_code == 401
    # a dashboard login is not a camera
    assert client.post("/sessions/start", json=body, headers=admin).status_code == 401


def test_a_recorded_session_gets_its_events_and_score(client, admin):
    d = new_driver(client, admin)
    sid = record_session(client, d["driver_id"], drowsy=10, normal=90)
    events = client.get(f"/sessions/{sid}/events", headers=admin).json()
    assert len(events) == 100
    stats = client.get(f"/drivers/{d['driver_id']}/statistics", headers=admin).json()
    assert stats["total_sessions"] == 1
    assert stats["sessions"][0]["score"] == pytest.approx(70.0)      # 10% drowsy x 3
    assert stats["score"]["mean"] == pytest.approx(70.0)


def test_admin_assigns_an_unknown_session(client, admin, observer):
    d = new_driver(client, admin)
    sid = record_session(client, None, identity="unknown")
    assert client.patch(f"/sessions/{sid}/manual-identity", headers=observer,
                        json={"driver_id": d["driver_id"]}).status_code == 403
    r = client.patch(f"/sessions/{sid}/manual-identity", headers=admin, json={"driver_id": d["driver_id"]})
    assert r.status_code == 200, r.text
    s = client.get(f"/sessions/{sid}", headers=admin).json()
    assert s["identity_status"] == "manual" and s["driver_id"] == d["driver_id"]


def test_face_photos_need_the_drivers_consent(client, admin):
    d = new_driver(client, admin)
    r = client.post(f"/drivers/{d['driver_id']}/face-embeddings/photos", headers=admin,
                    data={"consent": "false"},
                    files=[("photos", ("face.jpg", b"not really a photo", "image/jpeg"))])
    assert r.status_code == 422
    assert "consent" in r.text


# ---------------------------------------------------------------- driver logins

@pytest.fixture(scope="module")
def two_drivers(client, admin):
    """Driver A (careful, 3 sessions, with a login) and driver B (risky, 3 sessions)."""
    a = new_driver(client, admin, "Careful Driver")
    b = new_driver(client, admin, "Risky Driver")
    a_sessions = [record_session(client, a["driver_id"], drowsy=k, normal=100 - k) for k in (0, 2, 4)]
    b_sessions = [record_session(client, b["driver_id"], drowsy=10 + k, phone=5, normal=85 - k) for k in (0, 3, 6)]
    r = client.post("/users", headers=admin, json={"email": "Careful@Drivers.example ",
                                                    "password": "driver-pass-1", "role": "driver",
                                                    "driver_id": a["driver_id"]})
    assert r.status_code == 201, r.text
    return {"a": a, "b": b, "a_sessions": a_sessions, "b_sessions": b_sessions, "a_user": r.json()}


def test_driver_login_is_created_correctly(two_drivers):
    u = two_drivers["a_user"]
    assert u["email"] == "careful@drivers.example"          # cleaned
    assert u["full_name"] == "Careful Driver"               # taken from the driver
    assert u["driver_name"] == "Careful Driver"
    assert "password_hash" not in u


@pytest.mark.parametrize("body, status", [
    ({"role": "driver"}, 422),                                         # no driver chosen
    ({"role": "driver", "driver_id": "same"}, 409),                    # driver already has a login
    ({"role": "observer", "full_name": "X", "driver_id": "same"}, 422),  # staff linked to a driver
    ({"role": "observer", "full_name": "X", "password": "short"}, 422),  # password too short
    ({"role": "observer", "full_name": "X", "email": "admin@test.example"}, 409),  # email taken
])
def test_bad_new_logins_are_refused(client, admin, two_drivers, body, status):
    data = {"email": f"{uuid.uuid4().hex[:8]}@x.example", "password": "long-enough-1"} | body
    if data.get("driver_id") == "same":
        data["driver_id"] = two_drivers["a"]["driver_id"]
    assert client.post("/users", headers=admin, json=data).status_code == status


def test_a_driver_sees_only_their_own_data(client, two_drivers):
    me = login(client, "careful@drivers.example", "driver-pass-1")
    info = client.get("/auth/me", headers=me).json()
    assert info["role"] == "driver" and info["driver_id"] == two_drivers["a"]["driver_id"]

    for path in ["/drivers", "/sessions", "/events/export", "/live/state", "/leaderboard",
                 "/users", "/health/db", f"/drivers/{two_drivers['b']['driver_id']}/statistics",
                 f"/sessions/{two_drivers['b_sessions'][0]}/events"]:
        assert client.get(path, headers=me).status_code == 403, path

    assert client.get("/me/driver", headers=me).json()["full_name"] == "Careful Driver"
    stats = client.get("/me/statistics", headers=me).json()
    assert stats["driver_id"] == two_drivers["a"]["driver_id"] and stats["total_sessions"] == 3
    own = two_drivers["a_sessions"][0]
    assert client.get(f"/me/sessions/{own}/events", headers=me).status_code == 200
    other = two_drivers["b_sessions"][0]
    assert client.get(f"/me/sessions/{other}/events", headers=me).status_code == 404


def test_leaderboard_and_my_rank(client, observer, two_drivers):
    board = client.get("/leaderboard", headers=observer).json()
    ranked = [r["full_name"] for r in board["drivers"] if r["rank"] is not None]
    assert ranked[:2] == ["Careful Driver", "Risky Driver"]
    careful = next(r for r in board["drivers"] if r["full_name"] == "Careful Driver")
    assert careful["rank"] == 1 and careful["scored_sessions"] == 3
    assert careful["ci_low"] <= careful["mean"] <= careful["ci_high"]

    me = login(client, "careful@drivers.example", "driver-pass-1")
    mine = client.get("/me/rank", headers=me).json()
    assert mine["rank"] == 1 and mine["ranked_drivers"] == board["ranked_drivers"]
    assert "Risky Driver" not in str(mine)                 # no other driver's name


def test_staff_cannot_use_the_driver_pages(client, admin):
    assert client.get("/me/statistics", headers=admin).status_code == 403


def test_passwords_can_be_changed_and_reset(client, admin, two_drivers):
    me = login(client, "careful@drivers.example", "driver-pass-1")
    bad = client.post("/auth/change-password", headers=me,
                      json={"current_password": "wrong-one", "new_password": "new-pass-123"})
    assert bad.status_code == 400
    ok = client.post("/auth/change-password", headers=me,
                     json={"current_password": "driver-pass-1", "new_password": "new-pass-123"})
    assert ok.status_code == 204
    assert client.post("/auth/login", json={"email": "careful@drivers.example",
                                            "password": "driver-pass-1"}).status_code == 401
    uid = two_drivers["a_user"]["user_id"]
    assert client.post(f"/users/{uid}/password", headers=admin,
                       json={"new_password": "driver-pass-1"}).status_code == 204
    login(client, "careful@drivers.example", "driver-pass-1")


def test_deactivating_stops_the_login(client, admin, two_drivers):
    me = login(client, "careful@drivers.example", "driver-pass-1")
    uid = two_drivers["a_user"]["user_id"]
    client.patch(f"/users/{uid}", headers=admin, json={"is_active": False})
    assert client.post("/auth/login", json={"email": "careful@drivers.example",
                                            "password": "driver-pass-1"}).status_code == 403
    assert client.get("/me/driver", headers=me).status_code == 401      # old token stops too
    client.patch(f"/users/{uid}", headers=admin, json={"is_active": True})

    # deactivating the DRIVER blocks their login as well
    client.delete(f"/drivers/{two_drivers['a']['driver_id']}", headers=admin)
    assert client.post("/auth/login", json={"email": "careful@drivers.example",
                                            "password": "driver-pass-1"}).status_code == 403
    client.put(f"/drivers/{two_drivers['a']['driver_id']}", headers=admin, json={"is_active": True})
    login(client, "careful@drivers.example", "driver-pass-1")


def test_admin_cannot_deactivate_themselves(client, admin):
    my_id = client.get("/auth/me", headers=admin).json()["user_id"]
    assert client.patch(f"/users/{my_id}", headers=admin, json={"is_active": False}).status_code == 400

# ---------------------------------------------------------------- session codes

def start_unknown(client, code=None):
    body = {"identity_status": "unknown"}
    if code:
        body["session_code"] = code
    return client.post("/sessions/start", headers=CAMERA, json=body)


def test_session_codes_count_up_one_by_one(client):
    a = start_unknown(client).json()["session_code"]
    b = start_unknown(client).json()["session_code"]
    assert a.startswith("S") and b.startswith("S")
    assert int(b[1:]) == int(a[1:]) + 1


@pytest.mark.parametrize("code", ["S89926518", "S1", "X12", "S12a"])
def test_odd_session_codes_are_refused(client, code):
    assert start_unknown(client, code).status_code == 422


def test_codes_taken_by_the_csv_import_are_skipped(client):
    last = int(start_unknown(client).json()["session_code"][1:])
    imported = f"S{last + 1:02d}"                        # an old CSV file takes the next number
    assert start_unknown(client, imported).json()["session_code"] == imported
    assert start_unknown(client, imported).status_code == 409
    assert start_unknown(client).json()["session_code"] == f"S{last + 2:02d}"

# ---------------------------------------------------------------- Start / End buttons

from backend.app.routers import camera_control                    # noqa: E402


@pytest.fixture
def cam(client):
    """A fresh camera state; cam.poll() = the camera program asking for a command."""
    camera_control.reset_camera_state()

    class Cam:
        active = None

        def poll(self):
            params = {"active_session_id": self.active} if self.active else {}
            r = client.get("/camera/command", headers=CAMERA, params=params)
            assert r.status_code == 200, r.text
            return r.json()

        def start(self, cmd):
            r = client.post("/sessions/start", headers=CAMERA,
                            json={"identity_status": "login", "driver_id": cmd["driver_id"]})
            assert r.status_code == 201, r.text
            self.active = r.json()["session_id"]
            return r.json()

        def events(self, n_normal=40, n_drowsy=0):
            start = datetime.now(timezone.utc) - timedelta(minutes=5)
            beh = ["Drowsy"] * n_drowsy + ["Normal"] * n_normal
            client.post(f"/sessions/{self.active}/events", headers=CAMERA, json={"events": [
                {"timestamp": (start + timedelta(seconds=i)).isoformat(), "behavior": b}
                for i, b in enumerate(beh)]})

        def stop(self, reason="manual_stop"):
            r = client.post(f"/sessions/{self.active}/stop", headers=CAMERA,
                            json={"termination_reason": reason})
            assert r.status_code == 200, r.text
            self.active = None
            return r.json()

    yield Cam()
    camera_control.reset_camera_state()


def new_car(client, admin, driver_ids=(), name=None):
    plate = f"T {uuid.uuid4().hex[:6]}"
    r = client.post("/cars", headers=admin, json={"name": name or f"Car {plate}",
                                                  "plate_number": plate, "model": "Test model"})
    assert r.status_code == 201, r.text
    car = r.json()
    if driver_ids:
        r = client.put(f"/cars/{car['car_id']}/drivers", headers=admin,
                       json={"driver_ids": list(driver_ids)})
        assert r.status_code == 200, r.text
        car = r.json()
    return car


def document_photo():
    import cv2
    import numpy as np
    image = np.full((400, 640, 3), 230, dtype=np.uint8)
    cv2.putText(image, "LICENCE", (40, 200), cv2.FONT_HERSHEY_SIMPLEX, 2, (40, 40, 40), 4)
    return cv2.imencode(".jpg", image)[1].tobytes()


def give_licence(client, admin, driver_headers, driver_id, expires_on=None):
    """The driver uploads a licence and the admin approves it (Start needs one)."""
    expires_on = expires_on or (date.today() + timedelta(days=400)).isoformat()
    r = client.put("/me/documents/licence", headers=driver_headers,
                   data={"number": "DL12345678", "expires_on": expires_on},
                   files={"file": ("licence.jpg", document_photo(), "image/jpeg")})
    assert r.status_code == 200, r.text
    r = client.post(f"/drivers/{driver_id}/documents/licence/review", headers=admin,
                    json={"decision": "approve"})
    assert r.status_code == 200, r.text


@pytest.fixture(scope="module")
def drivers_with_logins(client, admin):
    """Two drivers with a login and ONE car each (picked for them at Start)."""
    out = {}
    for key in ("d1", "d2"):
        d = new_driver(client, admin, f"Start Test {key}")
        email = f"{key}.{uuid.uuid4().hex[:6]}@start.example"
        r = client.post("/users", headers=admin, json={"email": email, "password": "driver-pass-1",
                                                        "role": "driver", "driver_id": d["driver_id"]})
        assert r.status_code == 201, r.text
        out[key] = d
        out[key + "_login"] = login(client, email, "driver-pass-1")
        out[key + "_car"] = new_car(client, admin, [d["driver_id"]], name=f"Car of {key}")
        give_licence(client, admin, out[key + "_login"], d["driver_id"])
    return out


def test_start_needs_the_camera_program(client, cam, drivers_with_logins):
    me = drivers_with_logins["d1_login"]
    state = client.get("/me/session", headers=me).json()
    assert state["camera_online"] is False and state["state"] == "idle"
    assert client.post("/me/session/start", headers=me).status_code == 409


def test_start_and_end_buttons_drive_the_camera(client, cam, admin, drivers_with_logins):
    d1, me = drivers_with_logins["d1"], drivers_with_logins["d1_login"]
    other = drivers_with_logins["d2_login"]
    assert cam.poll()["action"] == "none"                       # camera online, nothing to do
    assert client.get("/me/session", headers=me).json()["state"] == "idle"

    r = client.post("/me/session/start", headers=me)
    assert r.status_code == 202 and r.json()["state"] == "starting"
    assert client.post("/me/session/start", headers=other).status_code == 409   # camera busy

    cmd = cam.poll()
    assert cmd["action"] == "start" and cmd["driver_id"] == d1["driver_id"]
    s = cam.start(cmd)
    assert s["identity_status"] == "login" and s["verification_status"] == "pending"
    cam.poll()                                                  # reports its active session
    state = client.get("/me/session", headers=me).json()
    assert state["state"] == "running" and state["session"]["session_code"] == s["session_code"]
    assert client.get("/camera/status", headers=admin).json()["active_session_id"] == s["session_id"]

    r = client.patch(f"/sessions/{s['session_id']}/verification", headers=CAMERA,
                     json={"verification_status": "verified", "recognition_score": 0.8})
    assert r.json()["verification_status"] == "verified"
    cam.events(n_normal=40)

    assert client.post("/me/session/stop", headers=me).json()["state"] == "stopping"
    cmd = cam.poll()
    assert cmd["action"] == "stop" and cmd["session_id"] == s["session_id"]
    cam.stop()
    cam.poll()
    assert client.get("/me/session", headers=me).json()["state"] == "idle"

    stats = client.get("/me/statistics", headers=me).json()
    done = next(x for x in stats["sessions"] if x["session_id"] == s["session_id"])
    assert done["verification_status"] == "verified" and done["score"] == 100.0


def test_a_mismatch_is_not_scored_until_an_admin_reviews_it(client, cam, admin, drivers_with_logins):
    d1, d2, me = drivers_with_logins["d1"], drivers_with_logins["d2"], drivers_with_logins["d1_login"]
    cam.poll()
    client.post("/me/session/start", headers=me)
    s = cam.start(cam.poll())
    r = client.patch(f"/sessions/{s['session_id']}/verification", headers=CAMERA,
                     json={"verification_status": "mismatch", "observed_driver_id": d2["driver_id"],
                           "recognition_score": 0.7})
    assert r.status_code == 200 and r.json()["observed_driver_id"] == d2["driver_id"]
    cam.events(n_normal=40)
    cam.stop()

    stats = client.get("/me/statistics", headers=me).json()
    flagged = next(x for x in stats["sessions"] if x["session_id"] == s["session_id"])
    assert flagged["score"] is None                              # not counted

    review = client.get("/sessions/review", headers=admin).json()
    item = next(x for x in review if x["session_id"] == s["session_id"])
    assert item["driver_name"] == "Start Test d1" and item["observed_driver_name"] == "Start Test d2"

    r = client.patch(f"/sessions/{s['session_id']}/review", headers=admin, json={"driver_id": d2["driver_id"]})
    assert r.status_code == 200 and r.json()["verification_status"] == "reviewed"
    d2_stats = client.get(f"/drivers/{d2['driver_id']}/statistics", headers=admin).json()
    moved = next(x for x in d2_stats["sessions"] if x["session_id"] == s["session_id"])
    assert moved["score"] == 100.0                               # now it counts, for driver 2
    assert all(x["session_id"] != s["session_id"]
               for x in client.get("/sessions/review", headers=admin).json())


def test_driver_changed_is_a_valid_end_reason(client, cam, drivers_with_logins):
    cam.poll()
    client.post("/me/session/start", headers=drivers_with_logins["d1_login"])
    cam.start(cam.poll())
    assert cam.stop("driver_changed")["termination_reason"] == "driver_changed"


def test_end_still_works_if_the_camera_program_died(client, cam, drivers_with_logins):
    me = drivers_with_logins["d1_login"]
    cam.poll()
    client.post("/me/session/start", headers=me)
    s = cam.start(cam.poll())
    camera_control.reset_camera_state()                          # camera gone
    state = client.post("/me/session/stop", headers=me).json()
    assert state["state"] == "idle"
    closed = client.get(f"/me/statistics", headers=me).json()["sessions"]
    closed = next(x for x in closed if x["session_id"] == s["session_id"])
    assert closed["status"] == "interrupted" and closed["verification_status"] == "not_verified"


def test_only_the_right_roles_use_the_buttons(client, cam, admin, observer):
    assert client.post("/me/session/start", headers=admin).status_code == 403
    assert client.get("/camera/command").status_code == 401
    assert client.get("/camera/command", headers=admin).status_code == 401
    assert client.get("/sessions/review", headers=observer).status_code == 403

# ---------------------------------------------------------------- one-request views

def test_drivers_overview_counts_in_one_request(client, admin, observer, two_drivers):
    rows = client.get("/drivers/overview", headers=observer).json()
    careful = next(r for r in rows if r["full_name"] == "Careful Driver")
    assert careful["session_count"] == 3 and careful["face_samples"] == 0
    assert client.get("/drivers/overview").status_code == 401


def test_live_state_includes_the_camera(client, cam, admin, drivers_with_logins):
    assert client.get("/live/state", headers=admin).json()["camera_online"] is False
    cam.poll()
    client.post("/me/session/start", headers=drivers_with_logins["d1_login"])
    s = cam.start(cam.poll())
    cam.poll()
    live = client.get("/live/state", headers=admin).json()
    assert live["camera_online"] is True
    assert live["camera_session_code"] == s["session_code"] == live["session_code"]
    assert live["verification_status"] == "pending"
    cam.stop()

# ---------------------------------------------------------------- permanent deletion

def test_delete_a_session_needs_its_code(client, admin, observer):
    d = new_driver(client, admin)
    sid = record_session(client, d["driver_id"], normal=40)
    code = client.get(f"/sessions/{sid}", headers=admin).json()["session_code"]
    assert client.delete(f"/sessions/{sid}", headers=observer, params={"confirm_code": code}).status_code == 403
    assert client.delete(f"/sessions/{sid}", headers=admin, params={"confirm_code": "S00"}).status_code == 422
    r = client.delete(f"/sessions/{sid}", headers=admin, params={"confirm_code": code.lower()})
    assert r.status_code == 200 and r.json()["deleted_events"] == 40
    assert client.get(f"/sessions/{sid}", headers=admin).status_code == 404


def test_a_running_session_cannot_be_deleted(client, admin):
    r = client.post("/sessions/start", headers=CAMERA, json={"identity_status": "unknown"})
    s = r.json()
    assert client.delete(f"/sessions/{s['session_id']}", headers=admin,
                         params={"confirm_code": s["session_code"]}).status_code == 409
    client.post(f"/sessions/{s['session_id']}/stop", headers=CAMERA, json={"termination_reason": "manual_stop"})


def _add_face(driver_id):
    from backend.app.models import FaceEmbedding
    with SessionLocal() as db:
        db.add(FaceEmbedding(driver_id=driver_id, embedding=[0.1] * 128,
                             model_name="OpenCV SFace", capture_method="photo_upload", is_active=True))
        db.commit()


def test_removing_a_face_sample_really_deletes_it(client, admin):
    d = new_driver(client, admin)
    _add_face(d["driver_id"])
    sample = client.get(f"/drivers/{d['driver_id']}/face-embeddings", headers=admin).json()[0]
    assert client.delete(f"/face-embeddings/{sample['embedding_id']}", headers=admin).status_code == 200
    left = client.get(f"/drivers/{d['driver_id']}/face-embeddings", headers=admin,
                      params={"include_inactive": True}).json()
    assert left == []                                    # gone, not just hidden


def test_withdrawing_consent_deletes_all_face_data(client, admin):
    d = new_driver(client, admin)
    _add_face(d["driver_id"]); _add_face(d["driver_id"])
    r = client.delete(f"/drivers/{d['driver_id']}/face-data", headers=admin)
    assert r.json()["deleted_face_samples"] == 2
    assert client.get(f"/drivers/{d['driver_id']}", headers=admin).json()["face_consent_at"] is None


def _driver_with_everything(client, admin):
    d = new_driver(client, admin, f"Erase Me {uuid.uuid4().hex[:4]}")
    _add_face(d["driver_id"])
    sid = record_session(client, d["driver_id"], normal=40)
    email = f"{uuid.uuid4().hex[:8]}@erase.example"
    client.post("/users", headers=admin, json={"email": email, "password": "erase-pass-1",
                                               "role": "driver", "driver_id": d["driver_id"]})
    return d, sid, email


def test_erase_a_driver_completely(client, admin):
    d, sid, email = _driver_with_everything(client, admin)
    bad = client.delete(f"/drivers/{d['driver_id']}/permanent", headers=admin,
                        params={"mode": "erase_all", "confirm_name": "someone else"})
    assert bad.status_code == 422
    r = client.delete(f"/drivers/{d['driver_id']}/permanent", headers=admin,
                      params={"mode": "erase_all", "confirm_name": d["full_name"].upper()})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["deleted_sessions"], out["deleted_events"], out["deleted_face_samples"],
            out["deleted_logins"]) == (1, 40, 1, 1)
    assert client.get(f"/drivers/{d['driver_id']}", headers=admin).status_code == 404
    assert client.get(f"/sessions/{sid}", headers=admin).status_code == 404
    assert client.post("/auth/login", json={"email": email, "password": "erase-pass-1"}).status_code == 401


def test_anonymize_a_driver_keeps_the_sessions(client, admin):
    d, sid, email = _driver_with_everything(client, admin)
    r = client.delete(f"/drivers/{d['driver_id']}/permanent", headers=admin,
                      params={"mode": "anonymize", "confirm_name": d["full_name"]})
    assert r.status_code == 200 and r.json()["deleted_logins"] == 1
    after = client.get(f"/drivers/{d['driver_id']}", headers=admin).json()
    assert after["full_name"].startswith("Deleted driver") and after["email"] is None
    assert after["is_active"] is False and after["face_consent_at"] is None
    assert client.get(f"/sessions/{sid}", headers=admin).status_code == 200      # statistics keep it
    assert client.get(f"/drivers/{d['driver_id']}/face-embeddings", headers=admin,
                      params={"include_inactive": True}).json() == []


def test_delete_login_accounts_safely(client, admin):
    r = client.post("/users", headers=admin, json={"full_name": "Temp Observer", "role": "observer",
                                                   "email": f"{uuid.uuid4().hex[:8]}@x.example",
                                                   "password": "temp-pass-12"})
    uid = r.json()["user_id"]
    assert client.delete(f"/users/{uid}", headers=admin).status_code == 200
    me = client.get("/auth/me", headers=admin).json()["user_id"]
    assert client.delete(f"/users/{me}", headers=admin).status_code == 400

# ---------------------------------------------------------------- emergencies (SOS)

def test_driver_sos_reaches_the_staff_and_back(client, cam, admin, observer, drivers_with_logins):
    me, d1 = drivers_with_logins["d1_login"], drivers_with_logins["d1"]
    cam.poll()
    client.post("/me/session/start", headers=me)
    s = cam.start(cam.poll())

    r = client.post("/me/emergency", headers=me, json={"kind": "accident"})
    assert r.status_code == 201, r.text
    e = r.json()
    assert e["driver_id"] == d1["driver_id"] and e["session_code"] == s["session_code"]
    assert e["status"] == "open" and "123" in e["call"]
    again = client.post("/me/emergency", headers=me, json={"kind": "accident"}).json()
    assert again["emergency_id"] == e["emergency_id"]                 # pressing twice = one alarm

    open_now = client.get("/emergencies", headers=observer, params={"status": "open"}).json()
    assert any(x["emergency_id"] == e["emergency_id"] for x in open_now)

    seen = client.patch(f"/emergencies/{e['emergency_id']}", headers=observer,
                        json={"status": "acknowledged", "note": "Called the driver"}).json()
    assert seen["status"] == "acknowledged" and seen["acknowledged_by_name"] == "Test Observer"
    mine = client.get("/me/emergencies", headers=me).json()[0]
    assert mine["status"] == "acknowledged"                           # the driver sees it was seen
    done = client.patch(f"/emergencies/{e['emergency_id']}", headers=admin, json={"status": "resolved"})
    assert done.json()["status"] == "resolved" and done.json()["resolved_at"]
    assert client.patch(f"/emergencies/{e['emergency_id']}", headers=admin,
                        json={"status": "resolved"}).status_code == 409
    cam.stop()


def test_robbery_is_always_silent(client, drivers_with_logins):
    e = client.post("/me/emergency", headers=drivers_with_logins["d2_login"], json={"kind": "robbery"}).json()
    assert e["silent"] is True and e["call"].startswith("Police")


def test_camera_reports_not_responding(client, cam, admin, drivers_with_logins):
    cam.poll()
    client.post("/me/session/start", headers=drivers_with_logins["d1_login"])
    s = cam.start(cam.poll())
    r = client.post("/emergencies/camera", headers=CAMERA,
                    json={"kind": "not_responding", "session_id": s["session_id"],
                          "details": "Eyes closed for 10 s despite the alerts"})
    assert r.status_code == 201 and r.json()["source"] == "automatic"
    assert r.json()["driver_name"] == "Start Test d1"
    assert client.post("/emergencies/camera", headers=admin, json={"kind": "sos"}).status_code == 401
    cam.stop()


def test_emergency_permissions(client, admin, drivers_with_logins):
    me = drivers_with_logins["d1_login"]
    assert client.get("/emergencies", headers=me).status_code == 403
    assert client.post("/me/emergency", headers=admin, json={"kind": "sos"}).status_code == 403
    assert client.post("/me/emergency", headers=me, json={"kind": "party"}).status_code == 422


def test_changes_counts_what_was_saved(client, cam, admin, drivers_with_logins):
    """GET /changes: the dashboard reloads only when a counter it needs went up."""
    me = drivers_with_logins["d2_login"]
    assert client.get("/changes").status_code in (401, 403)              # needs a login
    assert client.get("/changes", headers={"Authorization": "Bearer nonsense"}).status_code == 401

    before = client.get("/changes", headers=me).json()
    assert before["camera"].startswith("offline")
    e = client.post("/me/emergency", headers=me, json={"kind": "medical"}).json()
    after_sos = client.get("/changes", headers=admin).json()
    assert after_sos["boot"] == before["boot"]
    assert after_sos["emergencies"] == before.get("emergencies", 0) + 1
    client.patch(f"/emergencies/{e['emergency_id']}", headers=admin, json={"status": "resolved"})
    assert client.get("/changes", headers=me).json()["emergencies"] == after_sos["emergencies"] + 1

    cam.poll()                                                    # the camera comes online
    online = client.get("/changes", headers=me).json()
    assert online["camera"].startswith("online") and online["camera"] != before["camera"]
    client.post("/me/session/start", headers=me)
    assert client.get("/changes", headers=me).json()["camera"].endswith(
        drivers_with_logins["d2"]["driver_id"])                       # a Start is waiting
    cam.start(cam.poll())
    started = client.get("/changes", headers=me).json()
    assert started["sessions"] > online.get("sessions", 0)
    cam.events(n_normal=5)
    assert client.get("/changes", headers=me).json()["behavior_events"] > \
        started.get("behavior_events", 0)
    cam.stop()


def test_a_deactivated_driver_login_is_refused(client, admin):
    d = new_driver(client, admin, "Soon Inactive")
    email = f"inactive.{uuid.uuid4().hex[:6]}@start.example"
    client.post("/users", headers=admin, json={"email": email, "password": "driver-pass-1",
                                               "role": "driver", "driver_id": d["driver_id"]})
    me = login(client, email, "driver-pass-1")
    assert client.get("/auth/me", headers=me).status_code == 200
    client.delete(f"/drivers/{d['driver_id']}", headers=admin)      # deactivates the profile
    assert client.get("/auth/me", headers=me).status_code == 401


# ---------------------------------------------------------------- the camera in My dashboard

class _FakeProcessor:
    """Stands in for backend/core/frame_processor.py: 'Normal' frames, then what
    the test asks for (a verification, the end of the session)."""
    script = {}

    last_cfg = None

    def __init__(self, models, driver_id, driver_name, embeddings=None, cfg=None):
        _FakeProcessor.last_cfg = cfg         # the driver's own settings, written into config.yaml
        self.n = 0
        self.verifier = object()            # "the face is being checked"
        self.not_responding = type("W", (), {"seconds": 25})()

    def process(self, frame):
        self.n += 1
        out = {"end": None, "verification": None, "emergency": False, "state": "Normal",
               "behavior": "Normal", "reason": "Attentive", "ear": 0.3, "head_pose": "Forward",
               "confidence": 1.0, "face_found": True, "seconds_without_face": None, "boxes": [],
               "mouth": None, "play": None, "emergency_banner": False,
               "verification_status": "pending", "frame_size": [64, 48]}
        out.update(self.script.get(self.n, {}))
        out["row"] = dict(behavior=out["behavior"], ear=out["ear"], head_pose=out["head_pose"],
                          confidence=out["confidence"], alert=out["behavior"] != "Normal")
        return out

    def calibrate(self):
        pass


@pytest.fixture
def live(monkeypatch, tmp_path, client):
    """The camera WebSocket with stand-in models; CSV backups go to a temporary folder."""
    import cv2
    import numpy as np
    from backend.app import live_camera
    from backend.core import frame_processor
    from backend.storage import csv_logger

    camera_control.reset_camera_state()
    from backend.core.camera import load_config
    monkeypatch.setattr(live_camera, "get_models",
                        lambda: type("M", (), {"face_recognizer": None, "cfg": load_config()})())
    monkeypatch.setattr(frame_processor, "FrameProcessor", _FakeProcessor)
    monkeypatch.setattr(csv_logger, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(live_camera, "SAVE_EVERY_SECONDS", 0.2)
    _FakeProcessor.script = {}
    ok, jpeg = cv2.imencode(".jpg", np.zeros((48, 64, 3), dtype=np.uint8))
    return jpeg.tobytes()


def _token(headers):
    return headers["Authorization"].split()[1]


def _connect(client, headers, car_id=None):
    url = f"/ws/camera?token={_token(headers)}"
    if car_id:
        url += f"&car_id={car_id}"
    return client.websocket_connect(url)


def _until(ws, kind):
    while True:
        msg = ws.receive_json()
        if msg["type"] == kind:
            return msg


def test_dashboard_camera_records_a_session(client, admin, drivers_with_logins, live):
    import time
    me, d1 = drivers_with_logins["d1_login"], drivers_with_logins["d1"]
    _FakeProcessor.script = {3: {"behavior": "Drowsy", "state": "Drowsy", "play": "drowsy.wav"},
                             4: {"verification": {"status": "verified", "observed_driver_id": None,
                                                  "score": 0.8}}}
    with _connect(client, me) as ws:
        started = _until(ws, "started")
        code = started["session_code"]
        state = client.get("/me/session", headers=me).json()
        assert state["state"] == "running" and state["session"]["session_code"] == code
        live_state = client.get("/live/state", headers=admin).json()
        assert live_state["camera_online"] is True and live_state["session_code"] == code
        results = []
        for _ in range(6):
            ws.send_bytes(live)
            results.append(_until(ws, "result"))
            time.sleep(0.05)
        assert results[2]["behavior"] == "Drowsy" and results[2]["play"] == "drowsy.wav"
        ws.send_json({"type": "stop"})
        ended = _until(ws, "ended")
    assert ended["reason"] == "manual_stop"
    s = client.get(f"/sessions/{started_session_id(client, admin, code)}", headers=admin).json()
    assert s["status"] == "completed" and s["termination_reason"] == "manual_stop"
    assert s["verification_status"] == "verified" and s["driver_id"] == d1["driver_id"]
    events = client.get(f"/sessions/{s['session_id']}/events", headers=admin).json()
    assert [e["behavior"] for e in events].count("Drowsy") == 1 and len(events) >= 2
    assert client.get("/me/session", headers=me).json()["state"] == "idle"


def started_session_id(client, admin, code):
    rows = client.get("/sessions", headers=admin, params={"limit": 50}).json()
    rows = rows["items"] if isinstance(rows, dict) else rows
    return next(r["session_id"] for r in rows if r["session_code"] == code)


def test_dashboard_camera_end_button_and_auto_end(client, admin, drivers_with_logins, live):
    me = drivers_with_logins["d2_login"]
    # End button (REST) while the camera sends frames
    with _connect(client, me) as ws:
        code = _until(ws, "started")["session_code"]
        ws.send_bytes(live)
        _until(ws, "result")
        assert client.post("/me/session/stop", headers=me).status_code == 202
        ws.send_bytes(live)
        assert _until(ws, "ended")["reason"] == "manual_stop"
    # nobody in the seat for 15 s (the processor says so)
    _FakeProcessor.script = {2: {"end": "face_missing_timeout"}}
    with _connect(client, me) as ws:
        code2 = _until(ws, "started")["session_code"]
        ws.send_bytes(live)
        _until(ws, "result")
        ws.send_bytes(live)
        assert _until(ws, "ended")["reason"] == "face_missing_timeout"
    assert code2 != code
    s = client.get(f"/sessions/{started_session_id(client, admin, code2)}", headers=admin).json()
    assert s["termination_reason"] == "face_missing_timeout" and s["status"] == "completed"


def test_dashboard_camera_closed_page_and_rules(client, admin, drivers_with_logins, live):
    me, other = drivers_with_logins["d1_login"], drivers_with_logins["d2_login"]
    # staff and bad tokens cannot open the camera
    with _connect(client, admin) as ws:
        assert ws.receive_json()["type"] == "error"
    with client.websocket_connect("/ws/camera?token=nonsense") as ws:
        assert ws.receive_json()["type"] == "error"
    # one session at a time; closing the page ends it as a camera failure
    with _connect(client, me) as ws:
        code = _until(ws, "started")["session_code"]
        with _connect(client, other) as ws2:
            assert "Another driver" in ws2.receive_json()["message"]
        ws.send_bytes(live)
        _until(ws, "result")
    import time
    for _ in range(50):
        s = client.get(f"/sessions/{started_session_id(client, admin, code)}", headers=admin).json()
        if s["status"] != "running":
            break
        time.sleep(0.1)
    assert s["status"] == "interrupted" and s["termination_reason"] == "camera_failure"
    assert client.get("/live/state", headers=admin).json()["camera_online"] is False


def test_dashboard_camera_not_responding_calls_for_help(client, admin, live):
    d = new_driver(client, admin, "Sleepy Driver")         # no earlier call of this driver
    email = f"sleepy.{uuid.uuid4().hex[:6]}@start.example"
    client.post("/users", headers=admin, json={"email": email, "password": "driver-pass-1",
                                               "role": "driver", "driver_id": d["driver_id"]})
    me = login(client, email, "driver-pass-1")
    new_car(client, admin, [d["driver_id"]])
    give_licence(client, admin, me, d["driver_id"])
    _FakeProcessor.script = {2: {"emergency": True, "play": "not_responding.wav",
                                 "emergency_banner": True}}
    with _connect(client, me) as ws:
        code = _until(ws, "started")["session_code"]
        ws.send_bytes(live)
        _until(ws, "result")
        ws.send_bytes(live)
        assert _until(ws, "result")["play"] == "not_responding.wav"
        ws.send_json({"type": "stop"})
        _until(ws, "ended")
    calls = client.get("/emergencies", headers=admin, params={"status": "all"}).json()
    assert any(c["kind"] == "not_responding" and c["session_code"] == code and c["source"] == "automatic"
               for c in calls)


def test_an_abandoned_session_ends_at_its_last_event(client, cam, admin, drivers_with_logins):
    """S47: the camera closed without ending the session; days later End closed it.
    It must end at its last event, not 'now' (it showed 47 hours)."""
    me = drivers_with_logins["d2_login"]
    cam.poll()
    client.post("/me/session/start", headers=me)
    s = cam.start(cam.poll())
    started = datetime.fromisoformat(s["started_at"])
    client.post(f"/sessions/{s['session_id']}/events", headers=CAMERA, json={"events": [
        {"timestamp": (started + timedelta(seconds=i)).isoformat(), "behavior": "Normal"}
        for i in range(0, 300, 5)]})                           # 5 minutes of driving
    camera_control.reset_camera_state()                        # camera gone
    client.post("/me/session/stop", headers=me)
    closed = client.get(f"/sessions/{s['session_id']}", headers=admin).json()
    assert closed["status"] == "interrupted" and closed["duration_seconds"] == 295


# ---------------------------------------------------------------- cars

def test_cars_are_managed_by_the_admin(client, admin, observer):
    d1, d2 = new_driver(client, admin, "Car Driver A"), new_driver(client, admin, "Car Driver B")
    r = client.post("/cars", headers=admin, json={"name": " Blue  van ", "plate_number": " xyz  987 ",
                                                  "model": "Toyota Hiace"})
    assert r.status_code == 201, r.text
    car = r.json()
    assert (car["name"], car["plate_number"], car["label"]) == ("Blue van", "XYZ 987", "Blue van (XYZ 987)")
    # the same plate, written differently, is refused
    assert client.post("/cars", headers=admin, json={"name": "Copy", "plate_number": "xyz 987"}).status_code == 409
    # only the admin changes cars; the observer can look
    assert client.post("/cars", headers=observer, json={"name": "X", "plate_number": "OBS 1"}).status_code == 403
    assert client.get("/cars", headers=observer).status_code == 200
    # assign two drivers, then only one
    r = client.put(f"/cars/{car['car_id']}/drivers", headers=admin,
                   json={"driver_ids": [d1["driver_id"], d2["driver_id"]]})
    assert sorted(x["full_name"] for x in r.json()["drivers"]) == ["Car Driver A", "Car Driver B"]
    r = client.put(f"/cars/{car['car_id']}/drivers", headers=admin, json={"driver_ids": [d2["driver_id"]]})
    assert [x["full_name"] for x in r.json()["drivers"]] == ["Car Driver B"]
    assert client.put(f"/cars/{car['car_id']}/drivers", headers=admin,
                      json={"driver_ids": [str(uuid.uuid4())]}).status_code == 404
    # edit and deactivate
    r = client.put(f"/cars/{car['car_id']}", headers=admin, json={"name": "Van 1", "is_active": False})
    assert (r.json()["name"], r.json()["is_active"]) == ("Van 1", False)
    listed = client.get("/cars", headers=admin, params={"include_inactive": "false"}).json()
    assert car["car_id"] not in [c["car_id"] for c in listed]
    # a car without sessions can be deleted
    assert client.delete(f"/cars/{car['car_id']}", headers=admin).status_code == 204
    assert client.put(f"/cars/{car['car_id']}", headers=admin, json={"name": "x"}).status_code == 404


def test_the_driver_chooses_one_of_their_cars(client, admin, live):
    d = new_driver(client, admin, "Two Cars Driver")
    email = f"twocars.{uuid.uuid4().hex[:6]}@start.example"
    client.post("/users", headers=admin, json={"email": email, "password": "driver-pass-1",
                                               "role": "driver", "driver_id": d["driver_id"]})
    me = login(client, email, "driver-pass-1")
    give_licence(client, admin, me, d["driver_id"])

    # no car yet: Start is refused with a clear message
    state = client.get("/me/session", headers=me).json()
    assert state["cars"] == [] and "no car" in state["message"]
    with _connect(client, me) as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error" and "no car" in msg["message"]

    car_a = new_car(client, admin, [d["driver_id"]], name="A car")
    car_b = new_car(client, admin, [d["driver_id"]], name="B car")
    stranger_car = new_car(client, admin, [], name="C car")
    assert [c["name"] for c in client.get("/me/cars", headers=me).json()] == ["A car", "B car"]
    state = client.get("/me/session", headers=me).json()
    assert [c["name"] for c in state["cars"]] == ["A car", "B car"] and state["last_car_id"] is None

    # two cars: the driver must choose, and only one of THEIR cars
    with _connect(client, me) as ws:
        assert "Choose the car" in ws.receive_json()["message"]
    with _connect(client, me, stranger_car["car_id"]) as ws:
        assert "not assigned" in ws.receive_json()["message"]

    with _connect(client, me, car_b["car_id"]) as ws:
        started = _until(ws, "started")
        assert started["car"] == car_b["label"]
        live_state = client.get("/live/state", headers=admin).json()
        assert live_state["car_label"] == car_b["label"]
        ws.send_bytes(live)
        _until(ws, "result")
        ws.send_json({"type": "stop"})
        _until(ws, "ended")

    sessions = client.get("/sessions", headers=admin, params={"driver_id": d["driver_id"]}).json()
    assert [s["car_label"] for s in sessions] == [car_b["label"]]
    stats = client.get(f"/drivers/{d['driver_id']}/statistics", headers=admin).json()
    assert stats["sessions"][0]["car_label"] == car_b["label"]
    mine = client.get("/me/statistics", headers=me).json()
    assert mine["sessions"][0]["car_id"] == car_b["car_id"]
    # next time, the last car is chosen first; a car with sessions cannot be deleted
    assert client.get("/me/session", headers=me).json()["last_car_id"] == car_b["car_id"]
    r = client.delete(f"/cars/{car_b['car_id']}", headers=admin)
    assert r.status_code == 409 and "Deactivate" in r.json()["detail"]
    # a deactivated car is no longer offered
    client.put(f"/cars/{car_a['car_id']}", headers=admin, json={"is_active": False})
    assert [c["name"] for c in client.get("/me/cars", headers=me).json()] == ["B car"]
    with _connect(client, me, car_a["car_id"]) as ws:
        assert "not assigned" in ws.receive_json()["message"]
    assert client.get("/me/cars", headers=admin).status_code == 403


# ---------------------------------------------------------------- each driver's settings

def test_each_driver_can_have_their_own_settings(client, admin, observer, drivers_with_logins, live):
    d1, me = drivers_with_logins["d1"], drivers_with_logins["d1_login"]
    url = f"/drivers/{d1['driver_id']}/settings"
    s = client.get(url, headers=observer).json()
    assert s["custom"] == {} and s["effective"] == s["defaults"]
    assert s["defaults"]["ear_threshold"] == 0.21 and s["limits"]["ear_threshold"]["min"] == 0.10

    # narrow eyes: a lower eye threshold; a value equal to config.yaml is not stored
    r = client.put(url, headers=admin, json={"ear_threshold": 0.16, "drowsy_seconds": 1.5})
    assert r.status_code == 200, r.text
    assert r.json()["custom"] == {"ear_threshold": 0.16}
    assert r.json()["effective"]["ear_threshold"] == 0.16
    assert r.json()["effective"]["yaw_threshold"] == s["defaults"]["yaw_threshold"]

    # wrong values and other roles are refused
    assert client.put(url, headers=admin, json={"ear_threshold": 0.9}).status_code == 422
    assert client.put(url, headers=admin, json={"made_up": 1}).status_code == 422
    assert client.put(url, headers=observer, json={"ear_threshold": 0.18}).status_code == 403
    assert client.get(url, headers=me).status_code == 403

    # the camera uses them from the next session on
    with _connect(client, me) as ws:
        started = _until(ws, "started")
        assert started["own_settings"] == {"ear_threshold": 0.16}
        ws.send_json({"type": "stop"})
        _until(ws, "ended")
    cfg = _FakeProcessor.last_cfg
    assert cfg["ear"]["threshold"] == 0.16 and cfg["behavior_classifier"]["ear_threshold"] == 0.16

    # back to config.yaml
    assert client.put(url, headers=admin, json={}).json()["custom"] == {}
    with _connect(client, me) as ws:
        assert _until(ws, "started")["own_settings"] == {}
        ws.send_json({"type": "stop"})
        _until(ws, "ended")
    assert _FakeProcessor.last_cfg is None


def test_frame_processor_follows_the_driver_settings():
    from backend.app import driver_settings
    from backend.core.camera import load_config
    from backend.core.frame_processor import FrameProcessor

    cfg = driver_settings.apply_to_config(load_config(), {"ear_threshold": 0.15, "yaw_threshold": 40})
    models = type("M", (), {"cfg": load_config(), "face_recognizer": None})()
    p = FrameProcessor(models, "d", "Driver", cfg=cfg)
    assert p.ear_tracker.threshold == 0.15 and p.pose.yaw_threshold == 40
    assert FrameProcessor(models, "d", "Driver").ear_tracker.threshold == 0.21


# ---------------------------------------------------------------- account pictures, staying logged in

def test_every_account_can_have_a_picture(client, observer, drivers_with_logins):
    import cv2
    import numpy as np

    for headers in (observer, drivers_with_logins["d2_login"]):
        assert client.get("/auth/me", headers=headers).json()["has_photo"] is False
        assert client.get("/me/photo", headers=headers).status_code == 404
        image = np.zeros((300, 500, 3), dtype=np.uint8)
        image[:, 200:300] = (0, 0, 255)
        ok, png = cv2.imencode(".png", image)
        r = client.put("/me/photo", headers=headers, files={"file": ("me.png", png.tobytes(), "image/png")})
        assert r.status_code == 204, r.text
        assert client.get("/auth/me", headers=headers).json()["has_photo"] is True
        r = client.get("/me/photo", headers=headers)
        assert r.headers["content-type"] == "image/jpeg"
        small = cv2.imdecode(np.frombuffer(r.content, np.uint8), cv2.IMREAD_COLOR)
        assert small.shape == (256, 256, 3)
        assert small[128, 128, 2] > 200                  # cut around the middle (the red band)
        r = client.put("/me/photo", headers=headers, files={"file": ("x.png", b"not a picture", "image/png")})
        assert r.status_code == 422
        assert client.delete("/me/photo", headers=headers).status_code == 204
        assert client.get("/auth/me", headers=headers).json()["has_photo"] is False
    assert client.get("/me/photo").status_code in (401, 403)


def test_an_open_dashboard_gets_a_new_token(client, admin):
    email = f"refresh.{uuid.uuid4().hex[:6]}@test.example"
    r = client.post("/users", headers=admin, json={"email": email, "password": "observer-pass",
                                                   "full_name": "Refresh", "role": "observer"})
    user = r.json()
    me = login(client, email, "observer-pass")
    r = client.post("/auth/refresh", headers=me)
    assert r.status_code == 200
    fresh = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert client.get("/auth/me", headers=fresh).json()["email"] == email
    # a deactivated account gets no new token
    client.patch(f"/users/{user['user_id']}", headers=admin, json={"is_active": False})
    assert client.post("/auth/refresh", headers=fresh).status_code == 401
    assert client.post("/auth/refresh").status_code in (401, 403)


# ---------------------------------------------------------------- licence and national ID

def _new_driver_login(client, admin, name):
    d = new_driver(client, admin, name)
    email = f"doc.{uuid.uuid4().hex[:6]}@start.example"
    client.post("/users", headers=admin, json={"email": email, "password": "driver-pass-1",
                                               "role": "driver", "driver_id": d["driver_id"]})
    return d, login(client, email, "driver-pass-1")


def test_documents_upload_approve_and_privacy(client, admin, observer):
    from sqlalchemy import text
    d, me = _new_driver_login(client, admin, "Document Driver")
    url = f"/drivers/{d['driver_id']}/documents"

    # wrong numbers are refused with a clear message
    for number, words in [("123", "14 digits"), ("29913150123456", "real date"), ("29901159923456", "governorate")]:
        r = client.put("/me/documents/national_id", headers=me, data={"number": number},
                       files={"file": ("id.jpg", document_photo(), "image/jpeg")})
        assert r.status_code == 422 and words in r.json()["detail"], r.text
    r = client.put("/me/documents/licence", headers=me, data={"number": "DL1", "expires_on": "2030-01-01"},
                   files={"file": ("l.jpg", document_photo(), "image/jpeg")})
    assert r.status_code == 422
    r = client.put("/me/documents/licence", headers=me,
                   data={"number": "DL998877", "expires_on": (date.today() - timedelta(days=1)).isoformat()},
                   files={"file": ("l.jpg", document_photo(), "image/jpeg")})
    assert r.status_code == 422 and "expired" in r.json()["detail"]
    r = client.put("/me/documents/national_id", headers=me, data={"number": "29901150123456"},
                   files={"file": ("id.jpg", b"not a picture", "image/jpeg")})
    assert r.status_code == 422

    # a good upload: Arabic digits and spaces are accepted, pending until the admin approves
    r = client.put("/me/documents/national_id", headers=me, data={"number": "٢٩٩٠١١٥ ٠١٢٣٤٥٦"},
                   files={"file": ("id.jpg", document_photo(), "image/jpeg")})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], r.json()["number_masked"]) == ("pending", "2990******3456")

    # observers see the masked number only, never the photo or the full number
    docs = client.get(url, headers=observer).json()
    assert docs[0]["number_masked"] == "2990******3456" and "29901150123456" not in str(docs)
    assert client.get(f"{url}/national_id/photo", headers=observer).status_code == 403
    assert client.get(f"{url}/national_id/number", headers=observer).status_code == 403
    assert client.post(f"{url}/national_id/review", headers=observer, json={"decision": "approve"}).status_code == 403
    # another driver cannot see them either
    assert client.get(url, headers=me).status_code == 403

    # the admin opens the number and the photo: both are logged
    assert client.get(f"{url}/national_id/number", headers=admin).json()["number"] == "29901150123456"
    r = client.get(f"{url}/national_id/photo", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    log = client.get("/documents/access-log", headers=admin).json()
    assert {(x["action"], x["driver_name"]) for x in log[:3]} >= {("view_number", "Document Driver"),
                                                                ("view_photo", "Document Driver")}
    assert client.get("/documents/access-log", headers=observer).status_code == 403

    # stored encrypted: the database does not contain the number or a JPEG
    from backend.app.database import engine
    with engine.connect() as conn:
        raw_number, raw_photo = conn.execute(text(
            "SELECT number_encrypted, photo_encrypted FROM driver_documents WHERE driver_id = :d"),
            {"d": d["driver_id"]}).one()
    assert b"29901150123456" not in bytes(raw_number) and not bytes(raw_photo).startswith(b"\xff\xd8")

    # reject needs a reason; the driver sees it
    assert client.post(f"{url}/national_id/review", headers=admin, json={"decision": "reject"}).status_code == 422
    client.post(f"{url}/national_id/review", headers=admin, json={"decision": "reject", "reason": "Blurry photo"})
    mine = client.get("/me/documents", headers=me).json()
    assert (mine[0]["status"], mine[0]["reject_reason"]) == ("rejected", "Blurry photo")
    # a new upload goes back to pending
    client.put("/me/documents/national_id", headers=me, data={"number": "29901150123456"},
               files={"file": ("id.jpg", document_photo(), "image/jpeg")})
    assert client.get("/me/documents", headers=me).json()[0]["status"] == "pending"


def test_no_valid_licence_no_session(client, admin, live):
    d, me = _new_driver_login(client, admin, "Licence Driver")
    car = new_car(client, admin, [d["driver_id"]])

    def start_message():
        with _connect(client, me) as ws:
            msg = ws.receive_json()
            if msg["type"] == "error":
                return msg["message"]
            _until(ws, "started")
            ws.send_json({"type": "stop"})
            _until(ws, "ended")
            return "started"

    # no licence
    state = client.get("/me/session", headers=me).json()
    assert "upload your driving licence" in state["blocked_reason"]
    assert "upload your driving licence" in start_message()
    # uploaded, waiting for approval
    client.put("/me/documents/licence", headers=me, data={"number": "DL555666", "expires_on": "2031-05-01"},
               files={"file": ("l.jpg", document_photo(), "image/jpeg")})
    assert "waiting for the admin" in start_message()
    # approved: the session starts
    client.post(f"/drivers/{d['driver_id']}/documents/licence/review", headers=admin, json={"decision": "approve"})
    assert client.get("/me/session", headers=me).json()["blocked_reason"] is None
    assert start_message() == "started"
    # expired (the date passes): blocked again, with the date
    from backend.app.database import SessionLocal
    from backend.app.models import DriverDocument
    with SessionLocal() as db:
        doc = db.query(DriverDocument).filter_by(driver_id=d["driver_id"], kind="licence").one()
        doc.expires_on = date.today() - timedelta(days=3)
        db.commit()
    assert "expired on" in start_message()
    lic = client.get("/me/licence", headers=me).json()
    assert lic["state"] == "expired" and lic["days_left"] == -3 and "3 days ago" in lic["message"]


def test_licence_status_words():
    from backend.app.routers.documents import how_long, licence_status
    from backend.app.models import DriverDocument
    today = date(2026, 12, 16)
    doc = DriverDocument(kind="licence", status="approved", expires_on=date(2027, 3, 1))
    assert licence_status(doc, today).state == "valid" and how_long(75) == "2 months 15 days"
    doc.expires_on = date(2027, 1, 5)
    st = licence_status(doc, today)
    assert (st.state, st.days_left, st.blocks_start) == ("expiring", 20, False)
    doc.expires_on = date(2026, 12, 10)
    st = licence_status(doc, today)
    assert (st.state, st.blocks_start) == ("expired", True) and "6 days ago" in st.message
    assert how_long(800) == "2 years 2 months"
    assert licence_status(None, today).state == "missing"


def test_alerts_and_driver_overview(client, admin, observer):
    d, me = _new_driver_login(client, admin, "Alert Driver")
    give_licence(client, admin, me, d["driver_id"], expires_on=(date.today() + timedelta(days=10)).isoformat())
    client.put("/me/documents/national_id", headers=me, data={"number": "29901150123456"},
               files={"file": ("id.jpg", document_photo(), "image/jpeg")})
    a = client.get("/alerts", headers=observer).json()
    mine = {x["kind"] for x in a["items"] if x["driver_id"] == d["driver_id"]}
    assert {"licence_expiring", "document_pending", "no_car"} <= mine
    assert "licence_missing" not in mine and "national_id_missing" not in mine
    assert a["counts"]["warning"] >= 1 and a["items"][0]["level"] in ("danger", "warning")
    over = {x["full_name"]: x for x in client.get("/documents/overview", headers=observer).json()}
    row = over["Alert Driver"]
    assert row["licence"]["state"] == "expiring" and row["licence"]["days_left"] == 10
    assert (row["national_id_status"], row["national_id_masked"]) == ("pending", "2990******3456")
    assert client.get("/alerts", headers=me).status_code == 403


def test_score_trend_is_reported(client, admin, observer):
    d, me = _new_driver_login(client, admin, "Trend Driver")
    for drowsy in (0, 0, 0, 40, 40, 40):          # good sessions first, then much worse
        record_session(client, d["driver_id"], drowsy=drowsy, normal=100 - drowsy)
    rank = client.get("/me/rank", headers=me).json()
    assert rank["trend"] is not None and rank["trend"] < -10
    board = {r["full_name"]: r for r in client.get("/leaderboard", headers=observer).json()["drivers"]}
    assert board["Trend Driver"]["trend"] == rank["trend"]
    falling = [x for x in client.get("/alerts", headers=admin).json()["items"]
               if x["driver_id"] == d["driver_id"] and x["kind"] == "score_falling"]
    assert len(falling) == 1


def test_driver_picture_for_staff(client, observer, drivers_with_logins):
    import cv2
    import numpy as np
    d2 = drivers_with_logins["d2"]
    assert client.get(f"/drivers/{d2['driver_id']}/photo", headers=observer).status_code == 404
    png = cv2.imencode(".png", np.zeros((300, 300, 3), dtype=np.uint8))[1].tobytes()
    client.put("/me/photo", headers=drivers_with_logins["d2_login"], files={"file": ("me.png", png, "image/png")})
    r = client.get(f"/drivers/{d2['driver_id']}/photo", headers=observer)
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    client.delete("/me/photo", headers=drivers_with_logins["d2_login"])
