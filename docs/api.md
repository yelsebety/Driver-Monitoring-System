# API Reference

## 1. Overview

The Driver Monitoring System uses a REST API built with FastAPI to connect the computer vision engine, PostgreSQL database, and R Shiny frontend.

The API is responsible for:

- Authentication and authorization.
- Driver profile management.
- Facial recognition enrollment and embedding retrieval.
- Monitoring session creation and management.
- Behavior-event ingestion and retrieval.
- Driver statistics and driving scores.
- The drivers' Start / End buttons, the camera's commands, and the face check.
- Administrative account management.

**Base URL (local development):**

```text
http://127.0.0.1:8000
```

Interactive API documentation is available at:

- Swagger UI: `/docs`
- ReDoc: `/redoc`

## 2. Authentication and Authorization

The API uses JSON Web Tokens (JWT) for user authentication.

After a successful login, the API returns an access token. Protected endpoints require the token in the HTTP Authorization header:

```http
Authorization: Bearer <access_token>
```

The backend retrieves the current user from the database for authenticated requests. Deactivated accounts cannot continue using the API.

### User Roles

The system supports three roles:

| Role | Description |
|---|---|
| `admin` | Manages drivers, accounts, face enrollment, and administrative operations |
| `observer` | Views monitoring information, sessions, statistics, and leaderboard |
| `driver` | Starts and ends their own sessions; accesses their own profile, statistics, session events, and ranking |

### Access Control

| API Area | Admin | Observer | Driver | Camera Service |
|---|:---:|:---:|:---:|:---:|
| Authentication | Yes | Yes | Yes | No |
| Driver management | Yes | Yes (read-only) | No | Limited lookup |
| Face enrollment | Yes | No | No | No |
| Face recognition embeddings | No | No | No | Yes |
| Session creation and event ingestion | No | No | No | Yes |
| Session history and dashboard | Yes | Yes | Personal data only | No |
| Driver statistics | Yes | Yes | Personal data only | No |
| Leaderboard | Yes | Yes | No | No |
| Personal ranking | No | No | Yes | No |
| Start / End own session | No | No | Yes | No |
| Camera commands and face-check reports | No | No | No | Yes |
| Camera status (Live Monitor) | Yes | Yes | No | No |
| Review of flagged sessions | Yes | No | No | No |
| User account administration | Yes | No | No | No |

The camera service authenticates using a separate API key sent in the `X-Camera-API-Key` header rather than a user JWT.

## 3. Authentication Endpoints

Router: `backend/app/routers/auth.py`

### POST `/auth/login`

Authenticates a user using email and password.

**Request body:**

```json
{
  "email": "admin@example.com",
  "password": "your-password"
}
```

**Successful response:**

```json
{
  "access_token": "<jwt-token>",
  "token_type": "bearer"
}
```

Authentication failures return an unauthorized response. Deactivated accounts are rejected.

### GET `/auth/me`

Returns information about the currently authenticated user.

**Authentication:** All roles.

### POST `/auth/change-password`

Changes the password of the currently authenticated user.

**Request body:**

```json
{
  "current_password": "old-password",
  "new_password": "new-password"
}
```

The new password must contain between 8 and 128 characters. The current password must be correct, and the new password cannot be the same as the existing password.

**Successful response:** `204 No Content`.

## 4. Driver Management

Router: `backend/app/routers/drivers.py`

### POST `/drivers`

Creates a new driver profile.

**Access:** Admin.

**Request body:**

```json
{
  "full_name": "Ali Ahmed",
  "email": "ali@example.com"
}
```

Email is optional.

**Successful response:** `201 Created`, returning the driver profile.

### GET `/drivers`

Returns a list of drivers.

**Access:** Admin, Observer.

**Query parameters:**

| Parameter | Type | Description |
|---|---|---|
| `include_inactive` | Boolean | Include deactivated drivers; defaults to false |
| `search` | String | Search by driver name or email |

### GET `/drivers/{driver_id}`

Returns a specific driver profile.

**Access:** Admin, Observer.

### PUT `/drivers/{driver_id}`

Updates a driver's profile.

**Access:** Admin.

Supported fields:

- `full_name`
- `email`
- `is_active`

Only supplied fields are changed. Driver profiles can be reactivated by setting `is_active` to true.

### DELETE `/drivers/{driver_id}`

Deactivates a driver profile.

**Access:** Admin.

This is a soft deletion: the driver record and historical session data are preserved.

### GET `/drivers/camera/lookup`

Looks up active drivers by name for the camera service.

**Access:** Camera API key.

## 5. Face Embedding Management

Router: `backend/app/routers/face_embeddings.py`

Facial recognition uses OpenCV YuNet for face detection and OpenCV SFace for face recognition.

The system stores 128-dimensional face embeddings separately from driver profiles.

### POST `/drivers/{driver_id}/face-embeddings`

Registers a generated face embedding for an active driver.

**Access:** Admin.

**Request body:**

```json
{
  "embedding": [0.1, 0.2, 0.3],
  "model_name": "OpenCV SFace",
  "capture_method": "live_scan"
}
```

The example embedding is abbreviated for illustration. The actual request must contain exactly 128 finite numeric values.

Supported capture methods:

- `photo_upload`
- `live_scan`

### GET `/drivers/{driver_id}/face-embeddings`

Returns the metadata of a driver's face embeddings.

**Access:** Admin.

**Query parameter:**

| Parameter | Description |
|---|---|
| `include_inactive` | Include deactivated embeddings; defaults to false |

Embedding vectors are not included in this administrative response.

### DELETE `/face-embeddings/{embedding_id}`

Permanently deletes a face sample and returns it as it was.

**Access:** Admin.

Face data is biometric data, so a removed sample is deleted for real, not just hidden.

### GET `/face-embeddings/recognition`

Returns active face embeddings for active drivers.

**Access:** Camera API key.

This endpoint supplies the computer vision engine with the embedding data needed for driver recognition.

### POST `/drivers/{driver_id}/face-embeddings/photos`

Enrolls a driver using uploaded photographs.

**Access:** Admin.

The endpoint:

- Requires explicit consent through the `consent` field.
- Accepts up to 10 photographs.
- Limits each photograph to 5 MB.
- Processes photographs to generate SFace embeddings.
- Checks for duplicate faces against other active drivers.
- Stores successfully generated embeddings.
- Does not store the original uploaded photographs through this endpoint.
- Records the consent timestamp when the first successful enrollment occurs.

The response reports the number of saved and rejected photographs, the active sample count, consent timestamp, and per-photo results.

## 6. Monitoring Sessions

Router: `backend/app/routers/sessions.py`

Session management is primarily handled by the computer vision engine through camera-service authentication.

### POST `/sessions/start`

Creates a new monitoring session.

**Access:** Camera API key.

**Request body:**

```json
{
  "identity_status": "login",
  "driver_id": "00000000-0000-0000-0000-000000000000",
  "started_at": "2026-11-29T22:30:00+02:00"
}
```

Fields:

| Field | Description |
|---|---|
| `identity_status` | `login` (a driver pressed Start), `recognized`, `manual`, or `unknown` |
| `driver_id` | Required for every identity except `unknown` |
| `recognition_score` | Optional recognition score between -1 and 1 |
| `started_at` | Optional timezone-aware timestamp |
| `session_code` | Leave empty: the database counter gives the next code (`S36`, `S37`, ...). Only the CSV import script sends a code (`S` + 2-4 digits), and only if it is still free |

If the start timestamp is omitted, the server uses its current time.

The new session has a running status. A `login` session also starts with `verification_status = "pending"` until the camera reports its face check.

### PATCH `/sessions/{session_id}/identity`

Assigns a recognized driver to a running session.

**Access:** Camera API key.

The session must be running, and the driver must be active. The endpoint does not overwrite a manually assigned identity.

### POST `/sessions/{session_id}/events`

Submits behavior events for a monitoring session.

**Access:** Camera API key.

**Request body:**

```json
{
  "events": [
    {
      "timestamp": "2026-11-29T22:30:01+02:00",
      "behavior": "Normal",
      "ear": 0.28,
      "head_pose": "Forward",
      "confidence": 0.95,
      "alert_triggered": false
    },
    {
      "timestamp": "2026-11-29T22:30:02+02:00",
      "behavior": "Drowsy",
      "ear": 0.17,
      "head_pose": "Forward",
      "confidence": 0.91,
      "alert_triggered": true
    }
  ]
}
```

Supported behavior labels:

- `Normal`
- `Drowsy`
- `Distracted`
- `Using Phone`
- `Eating`
- `Drinking`

Validation rules:

| Field | Rule |
|---|---|
| `timestamp` | Timezone-aware timestamp |
| `behavior` | One of the six supported labels |
| `ear` | Optional, non-negative number |
| `head_pose` | Optional, maximum 50 characters |
| `confidence` | Optional, between 0 and 1 |
| `alert_triggered` | Boolean, defaults to false |

A batch must contain between 1 and 500 events. Events can only be submitted to a running session.

The response reports the session ID and number of inserted events.

### POST `/sessions/{session_id}/stop`

Stops a monitoring session.

**Access:** Camera API key.

**Request body:**

```json
{
  "termination_reason": "face_missing_timeout",
  "ended_at": "2026-11-29T22:35:00+02:00"
}
```

Supported termination reasons:

- `manual_stop`
- `face_missing_timeout`
- `camera_failure`
- `system_interruption`
- `driver_changed` (another enrolled driver took the seat)
- `other`

The end timestamp is optional; if omitted, the server uses its current time.

Camera failures and system interruptions produce an `interrupted` session status. Other termination reasons produce a `completed` status.

### PATCH `/sessions/{session_id}/manual-identity`

Allows an administrator to manually assign a driver to an unknown session.

**Access:** Admin.

**Request body:**

```json
{
  "driver_id": "00000000-0000-0000-0000-000000000000"
}
```

Only unknown sessions can be manually assigned, and the selected driver must be active.

### GET `/sessions/{session_id}`

Returns session details, including:

- Session information.
- Driver name.
- Total event count.
- Alert count.
- Behavior counts.

**Access:** Admin, Observer.

### GET `/sessions/{session_id}/events`

Returns behavior events for a specific session, ordered by timestamp.

**Access:** Admin, Observer.

**Query parameters:**

| Parameter | Default | Limits |
|---|---:|---|
| `limit` | 1000 | 1–10000 |
| `offset` | 0 | Minimum 0 |

### GET `/drivers/{driver_id}/sessions`

Returns the selected driver's monitoring sessions, newest first.

**Access:** Admin, Observer.

### GET `/drivers/{driver_id}/statistics`

Returns aggregate statistics for a selected driver.

**Access:** Admin, Observer.

The response includes:

- Total sessions.
- Completed sessions.
- Total driving time.
- Last session timestamp.
- Total behavior events.
- Total alerts.
- Behavior counts.
- Overall driving score.
- Individual session summaries.

## 7. Dashboard Endpoints

Router: `backend/app/routers/dashboard.py`

These endpoints supply the R Shiny dashboard with monitoring information.

All require an authenticated Admin or Observer account.

### GET `/sessions`

Returns monitoring sessions, newest first.

**Query parameters:**

| Parameter | Description |
|---|---|
| `driver_id` | Filter by driver |
| `identity_status` | Filter by `recognized`, `unknown`, or `manual` |
| `status` | Filter by `running`, `completed`, or `interrupted` |

### GET `/events/export`

Exports behavior-event information for dashboard and analysis use.

**Query parameters:**

| Parameter | Description |
|---|---|
| `driver_id` | Optional filter for a specific driver |

The exported data includes:

- Session code.
- Driver name.
- Identity status.
- Event timestamp.
- Behavior.
- EAR.
- Head pose.
- Confidence.
- Alert status.

### GET `/live/state`

Returns the latest monitoring state for the live dashboard.

**Query parameter:**

| Parameter | Default | Limits |
|---|---:|---|
| `recent` | 15 | 1–100 |

The endpoint prioritizes the newest running session. If there is no running session, it returns the newest available session.

The response includes session information, driver identity, start time, last event timestamp, elapsed time since the last event, and recent behavior events.

The frontend can periodically request this endpoint to refresh the live dashboard.

## 8. Driver Personal Dashboard

Router: `backend/app/routers/me.py`

These endpoints are exclusively available to authenticated Driver accounts.

The driver identity is derived from the authenticated account rather than a driver ID supplied by the client.

This prevents a driver from requesting another driver's personal information.

### GET `/me/driver`

Returns the logged-in driver's own profile.

### GET `/me/statistics`

Returns the logged-in driver's statistics and session summaries.

The response uses the same statistics structure as `/drivers/{driver_id}/statistics`.

### GET `/me/sessions/{session_id}/events`

Returns the events belonging to one of the logged-in driver's sessions.

**Query parameters:**

| Parameter | Default | Limits |
|---|---:|---|
| `limit` | 1000 | 1–10000 |
| `offset` | 0 | Minimum 0 |

If the session does not exist or does not belong to the logged-in driver, the API returns `404 Not Found`.

### GET `/me/rank`

Returns the logged-in driver's:

- Mean score.
- Standard deviation.
- 95% confidence interval.
- Personal rank, if eligible.
- Number of ranked drivers.
- Scoring rules.

Other drivers' names and scores are never returned by this endpoint.

## 9. Scoring and Leaderboard

Router: `backend/app/routers/scores.py`

### GET `/leaderboard`

Returns the leaderboard for active drivers.

**Access:** Admin, Observer.

The response includes:

- Driver IDs and names.
- Mean session scores.
- Standard deviation.
- 95% confidence intervals.
- Individual session scores.
- Rank, where eligible.
- Scoring rules and minimum data requirements.

Drivers with fewer than three scored sessions are included but appear without a rank.

The scoring implementation is documented separately in [Scoring Methodology](scoring.md).

## 10. User Account Administration

Router: `backend/app/routers/users.py`

All endpoints require Admin authentication.

### GET `/users`

Returns all login accounts, ordered by role and name.

The response does not include password hashes.

### POST `/users`

Creates a login account.

**Request body:**

```json
{
  "full_name": "Ali Ahmed",
  "email": "ali@example.com",
  "password": "starting-password",
  "role": "driver",
  "driver_id": "00000000-0000-0000-0000-000000000000"
}
```

Supported roles:

- `admin`
- `observer`
- `driver`

A driver account must be associated with an existing active driver profile. Each driver can have only one login account.

For Admin and Observer accounts, `driver_id` must be omitted or null, and a name is required.

Passwords must contain between 8 and 128 characters. Passwords are hashed before being stored.

### PATCH `/users/{user_id}`

Updates an account.

Supported fields:

- `full_name`
- `email`
- `is_active`

Only supplied fields are changed.

Administrators cannot deactivate their own account.

### POST `/users/{user_id}/password`

Sets a new starting password for an account.

**Request body:**

```json
{
  "new_password": "new-starting-password"
}
```

The password must contain between 8 and 128 characters.

The endpoint returns `204 No Content` after a successful update.

## 11. Driver Sessions (Start / End) and Face Check

Router: `backend/app/routers/camera_control.py`

The dashboard cannot open the camera, so a driver's Start and End go through the API: the driver's request waits in the API, and the camera program picks it up within a second. The camera's state (online, active session, waiting request) is kept in the API's memory; after an API restart the camera reports itself again within a second.

### GET `/camera/command`

**Access:** Camera API key.

**Query parameter:** `active_session_id`, the session the camera is recording now (empty when waiting).

Called by the camera program about once a second. Each call marks the camera as online. Returns:

```json
{"action": "start", "driver_id": "…", "driver_name": "Ali Ahmed", "session_id": null}
```

`action` is `none`, `start` (create a `login` session for this driver), or `stop` (end this `session_id`). A request is returned once. A Start that the camera does not pick up within 30 seconds is dropped. The camera counts as offline after 5 seconds without a call.

### GET `/camera/status`

**Access:** Admin, Observer.

Returns `online`, `seconds_since_seen`, `active_session_id` and `pending_action`. The Live Monitor uses it for its LIVE / waiting / camera-not-connected line.

### GET `/me/session`

**Access:** Driver.

The driver's Start / End card:

| Field | Description |
|---|---|
| `camera_online` | The camera program is connected |
| `camera_busy` | Another driver's session is running or starting |
| `state` | `idle`, `starting`, `running`, or `stopping` |
| `session` | The driver's running session, with its `verification_status` |
| `message` | A sentence to show the driver |

### POST `/me/session/start`

**Access:** Driver.

Asks the camera to start a session for the logged-in driver. Returns `202` with the new state (`starting`). Returns `409` when the camera is not connected or is busy.

### POST `/me/session/stop`

**Access:** Driver.

Asks the camera to end the driver's running session (`202`, state `stopping`). Cancels a Start that the camera has not picked up yet. If the camera program is gone, the API closes the driver's running session itself as `interrupted` (`system_interruption`).

### PATCH `/sessions/{session_id}/verification`

**Access:** Camera API key.

The camera reports the face check of a `login` session.

```json
{"verification_status": "mismatch", "observed_driver_id": "…", "recognition_score": 0.71}
```

| `verification_status` | Meaning |
|---|---|
| `verified` | The face is the logged-in driver |
| `mismatch` | The face is another enrolled driver; `observed_driver_id` is required |
| `not_verified` | No enrolled driver matched within 30 seconds, or no faces are enrolled |

Returns `409` for sessions that were not started with a login, or that an admin already reviewed.

### GET `/sessions/review`

**Access:** Admin.

Finished sessions whose face check was `mismatch`, `not_verified`, or never completed (`pending`), newest first. Each item includes `driver_name` (the logged-in driver) and `observed_driver_name`.

### PATCH `/sessions/{session_id}/review`

**Access:** Admin.

```json
{"driver_id": "…"}
```

The admin decides who drove: the session moves to that active driver and becomes `reviewed`, so it counts in that driver's score.

## 11b. Permanent Deletion (Admin)

Router: `backend/app/routers/deletion.py`

Deactivating a driver or an account keeps everything. These endpoints remove data for good. Each one checks that nothing is part of a running session, and the session and driver deletions require the code or name to be typed again.

| Endpoint | What it deletes |
|---|---|
| DELETE `/sessions/{session_id}?confirm_code=S42` | A finished session and all its behavior events |
| DELETE `/drivers/{driver_id}/face-data` | All face samples of the driver, and the consent date (consent withdrawn) |
| DELETE `/drivers/{driver_id}/permanent?mode=anonymize&confirm_name=...` | Name, email, face data and login; the sessions stay as "Deleted driver xxxx" so the statistics keep their numbers |
| DELETE `/drivers/{driver_id}/permanent?mode=erase_all&confirm_name=...` | The driver, face data, login, and all their sessions and events |
| DELETE `/users/{user_id}` | A login account (not your own, and not the last active admin) |

Each answer reports what was deleted (`deleted_sessions`, `deleted_events`, `deleted_face_samples`, `deleted_logins`) and a `message`. A wrong code or name returns `422`, a running session `409`.

## 11c. Emergencies (SOS)

Router: `backend/app/routers/emergencies.py`

A call for help comes from the driver's **SOS** button, the **S key** in the camera window, or automatically when the driver's eyes stay closed for **25 seconds** despite the alerts ("driver not responding"). The system never calls emergency numbers itself: the alarm appears at the top of every page of the admins and observers, with the number to call (Egypt: police 122, ambulance 123, fire brigade 180).

| Endpoint | Access | What it does |
|---|---|---|
| POST `/me/emergency` | Driver | `{"kind": "accident" \| "medical" \| "robbery" \| "fire" \| "sos", "silent": false}`; linked to the driver's running session. A robbery is always silent. Pressing again within 60 seconds returns the same call |
| GET `/me/emergencies` | Driver | The driver's latest calls and their status |
| POST `/emergencies/camera` | Camera API key | `{"kind": "sos" \| "not_responding", "session_id": "…", "details": "…"}` |
| GET `/emergencies?status=active` | Admin, Observer | `open`, `active` (open or acknowledged) or `all`; open first |
| PATCH `/emergencies/{id}` | Admin, Observer | `{"status": "acknowledged" \| "resolved", "note": "…"}`: Seen (the driver sees that help is coming) or Resolved |

Each emergency includes `driver_name`, `session_code`, `call` (who to call), `acknowledged_by_name`, and the times it was created, seen and resolved.

## 11d. What Changed? (for the dashboard)

File: `backend/app/changes.py`

### GET `/changes`

Any valid login token (admin, observer or driver). The token is checked but not looked up in the database, so the answer comes from memory in a few milliseconds:

```json
{"boot": "a1b2c3d4", "emergencies": 4, "sessions": 17, "behavior_events": 230,
 "camera": "online|<active session id>|start|<driver id>"}
```

Each number goes up when a row of that table is saved (counted automatically after every successful database commit). `camera` changes when the camera program goes online/offline, starts/ends a session, or a Start/End is waiting. `boot` changes when the API restarts (the numbers start again).

Why: the R dashboard does one thing at a time for **all** open tabs. Asking the online database every 1–3 seconds kept it busy all the time, so clicks waited minutes. Now every tab asks `/changes` once a second and loads the real data (emergencies, my session, Live Monitor) **only when the matching number changed**, plus a slow safety refresh (5–30 s).

## 11e. The Camera in My Dashboard (WebSocket)

Files: `backend/app/live_camera.py`, `backend/core/frame_processor.py`, `frontend/www/dms_camera.js`

### WebSocket `/ws/camera?token=<driver login token>&car_id=<chosen car>`

The driver presses **Start** in My dashboard; the browser opens the webcam and this WebSocket. Browsers cannot send headers on a WebSocket, so the login token goes in the address. Only an active **driver** login is accepted; one session runs at a time.

| Direction | Message | Meaning |
|---|---|---|
| API → browser | `{"type": "loading"}` | The models are loading (first Start only) |
| API → browser | `{"type": "started", "session_code": "S37", "car": "Car 1 (ABC 123)", "own_settings": {"ear_threshold": 0.16}, "face_check": true}` | The session exists (database + `data/sessions/S37_events.csv`), with the car and the driver's own settings |
| browser → API | binary: one JPEG picture (640×480) | About 10 per second; the next one only after the answer |
| API → browser | `{"type": "result", "behavior", "state", "reason", "ear", "head_pose", "confidence", "boxes", "mouth", "play", "verification_status", "seconds_without_face", "emergency_banner", "saved", ...}` | The detection result; `play` = the voice clip to play (`drowsy.wav`, ...) or `beep:<behavior>` |
| browser → API | `{"type": "stop"}` / `{"type": "calibrate"}` / `{"type": "sos"}` | End / head straight ahead / say "Help has been requested." |
| API → browser | `{"type": "ended", "reason": "manual_stop" \| "face_missing_timeout" \| "driver_changed", "message"}` | The session ended |
| API → browser | `{"type": "error", "message"}` | Not a driver, no car / not the driver's car / no car chosen, another session running, or the session could not start |

Rows are saved like the camera program saves them: one per second or at each change, to the CSV and to the database every 3 seconds; trailing "no face" rows are dropped when the session ends after 15 s without a face. The face check, the 25-second "driver not responding" alarm and the end reasons are the same. **End session** (`POST /me/session/stop`) also ends a running browser session. Closing the page ends it as `camera_failure`.

While it runs, the camera counts as online for `/live/state`, `/camera/status`, `/me/session` and `/changes`. The API loads the models in the background when it starts (`DMS_PRELOAD_MODELS=0` turns that off; the tests do).

## 11f. Cars, Each Driver's Settings, Pictures, Staying Logged In

Files: `backend/app/routers/cars.py`, `backend/app/driver_settings.py`, `backend/app/routers/photos.py`, `frontend/modules/mod_cars.R`

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/cars?include_inactive=true` | admin, observer | Every car with `label`, its `drivers` and `session_count` |
| POST | `/cars` | admin | `{"name", "plate_number", "model"}`; the plate is stored in capitals, and must be unique (409) |
| PUT | `/cars/{car_id}` | admin | Change `name`, `plate_number`, `model`, `is_active` |
| PUT | `/cars/{car_id}/drivers` | admin | `{"driver_ids": [...]}`: the full list of drivers who may drive it |
| DELETE | `/cars/{car_id}` | admin | Only a car with no sessions (409 otherwise: deactivate it) |
| GET | `/me/cars` | driver | The active cars I may drive |
| GET | `/drivers/{id}/settings` | admin, observer | `defaults` (config.yaml), `custom` (own values), `effective`, `limits` |
| PUT | `/drivers/{id}/settings` | admin | `ear_threshold` 0.10–0.40, `drowsy_seconds` 0.5–10, `yaw_threshold` 10–60, `pitch_down_threshold` 5–45, `away_seconds` 0.5–10, `object_use_seconds` 0.5–10. Not sent = config.yaml; `{}` = config.yaml for everything |
| GET / PUT / DELETE | `/me/photo` | any login | My picture (JPEG). Upload: a JPG/PNG file field `file`, up to 5 MB; it is cut to a 256×256 square |
| POST | `/auth/refresh` | any login | A new token (the dashboard asks every 10 minutes while it is open) |

`GET /me/session` also returns `cars` (the cars the driver may choose) and `last_car_id` while idle. Sessions (`SessionRead`, `GET /sessions`, `/live/state`, statistics) carry `car_id` and `car_label`.

## 11g. Driver Documents, Alerts, Phone Address

Files: `backend/app/routers/documents.py`, `backend/app/routers/alerts.py`, `backend/app/crypto.py`, `backend/app/national_id.py`, `backend/phone_proxy.py`

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/me/documents` | driver | My documents: status, masked number, expiry, `validity`, `days_left`, `message` |
| PUT | `/me/documents/{licence\|national_id}` | driver | Form: `file` (JPG/PNG ≤ 8 MB), `number`, `expires_on` (licence). Goes back to `pending` |
| GET | `/me/documents/{kind}/photo` | driver | My own photo |
| GET | `/me/licence` | driver | `state` (missing/pending/rejected/expired/expiring/valid), `days_left`, `message`, `blocks_start` |
| GET | `/drivers/{id}/documents` | admin, observer | Masked numbers, no photos |
| GET | `/documents/overview` | admin, observer | Every driver's licence status and ID status |
| GET | `/drivers/{id}/photo` | admin, observer | The driver's account picture |
| GET | `/drivers/{id}/documents/{kind}/number` | admin | The full number (logged) |
| GET | `/drivers/{id}/documents/{kind}/photo` | admin | The photo (logged) |
| POST | `/drivers/{id}/documents/{kind}/review` | admin | `{"decision": "approve"\|"reject", "reason"}`; reject needs a reason |
| GET | `/documents/access-log` | admin | Uploads, views, approvals, newest first |
| GET | `/alerts` | admin, observer | `counts` per level and `items` (level, kind, driver, title, detail) |

Starting a session (`/ws/camera`, `POST /me/session/start`) is refused with a message while the driver has no approved licence or it has expired; `GET /me/session` gives that message in `blocked_reason`. `config.yaml` → `documents.require_licence: false` keeps only the "expired" rule.

Scores (`/leaderboard`, `/me/rank`, statistics) have a `trend`: the mean of the last 3 scored sessions minus the 3 before (needs 4).

**Phone address:** `python start_system.py --phone` runs `backend/phone_proxy.py` on `https://<LAN address>:8443` with a self-signed certificate (`data/https/`, not in Git). It passes pages to the dashboard and `/dms-api/ws/...` to the API's camera WebSocket; `dms_camera.js` uses that path when the page is opened over https.

## 12. General and Health Endpoints

Router: `backend/app/main.py`

### GET `/`

Returns a welcome message and API documentation location.

### GET `/health`

Checks whether the API service is responding.

This endpoint does not require a database connection.

### GET `/health/db`

Checks database connectivity and returns database and migration information.

**Access:** Authenticated user.

A database failure returns `503 Service Unavailable`.

## 13. Common Validation and Error Behavior

The API uses Pydantic schemas to validate incoming request data.

Important validation rules include:

| Data | Validation |
|---|---|
| Driver name | 2–100 characters |
| Email | Valid email format, normalized to lowercase |
| Password | 8–128 characters for account creation/reset |
| Session timestamp | Timezone required |
| Recognition score | -1 to 1 |
| Event confidence | 0 to 1 |
| Event batch | 1–500 events |
| Face embedding | Exactly 128 finite values |

Common HTTP status codes:

| Status | Meaning |
|---|---|
| 200 | Successful request |
| 201 | Resource created |
| 204 | Successful operation with no response body |
| 400 | Invalid operation or account state |
| 401 | Missing or invalid authentication |
| 403 | Authenticated user lacks permission or account is deactivated |
| 404 | Requested resource not found or not accessible |
| 409 | Conflict, such as duplicate email |
| 422 | Request validation failure |
| 503 | Database service unavailable |

The exact response body depends on the endpoint and error condition.

## 14. Security and Privacy Considerations

The API implements several protections:

1. JWT-based authentication for user accounts.
2. Role-based authorization for administrative, observer, and driver operations.
3. A separate camera API key for computer vision service endpoints.
4. Ownership checks on driver-specific session data.
5. Password hashing before database storage.
6. Separation of face embeddings from ordinary driver profile responses.
7. Soft deactivation of driver profiles and face embeddings to preserve historical records.
8. No password hashes in user account responses.
9. No exposure of other drivers' identities or scores through the personal ranking endpoint.
10. Sessions are saved for the logged-in driver, and the face check flags sessions driven by someone else instead of counting them.

Facial embeddings are biometric data and must be protected as sensitive information. Database access, backups, and enrollment procedures should follow appropriate privacy and consent requirements.

## 15. Related Documentation

- [Project README](../README.md)
- [Database and Interface Contract](interface_contract.md)
- [Scoring Methodology](scoring.md)