# System Interface Contract

## 1. Purpose

This document describes the current interfaces and data exchange between the components of the Driver Monitoring System.

The system uses FastAPI as its central backend, PostgreSQL for persistent storage, a Python computer vision engine for driver monitoring, and an R Shiny frontend for dashboard and administration.

## 2. System Architecture

```text
                 ┌──────────────────────┐
                 │    R Shiny Frontend  │
                 │ Dashboard / Admin   │
                 └──────────┬───────────┘
                            │ HTTP / REST
                            ▼
                 ┌──────────────────────┐
                 │     FastAPI Backend  │
                 │ Authentication      │
                 │ Business Logic       │
                 │ Data Validation      │
                 └──────────┬───────────┘
                            │ SQLAlchemy
                            ▼
                 ┌──────────────────────┐
                 │   PostgreSQL (Neon)  │
                 │ Drivers / Sessions   │
                 │ Events / Embeddings  │
                 │ Users                │
                 └──────────────────────┘
                            ▲
                            │ HTTP / REST
                 ┌──────────┴───────────┐
                 │ Python Camera Engine │
                 │ Face Recognition     │
                 │ Behavior Detection   │
                 │ Event Logging        │
                 └──────────────────────┘
```

The frontend and camera engine communicate with the database through FastAPI. Neither component connects directly to PostgreSQL.

## 3. Main Components

| Component | Responsibility |
|---|---|
| Python Camera Engine | Camera processing, face recognition, behavior classification, alerts, and session lifecycle |
| FastAPI Backend | Authentication, authorization, validation, database operations, and API services |
| PostgreSQL | Persistent storage for drivers, users, embeddings, sessions, and behavior events |
| R Shiny Frontend | Live monitoring dashboard, statistics, leaderboard, and administration |
| Analysis Scripts | Statistical analysis and evaluation of recorded monitoring data |

## 4. Database Interface

The database contains five main entities.

### Drivers

Stores driver profile information.

| Field | Description |
|---|---|
| `driver_id` | UUID primary key |
| `full_name` | Driver's name |
| `email` | Optional driver email |
| `is_active` | Whether the driver profile is active |
| `face_consent_at` | Face enrollment consent timestamp |
| `created_at` | Record creation timestamp |
| `updated_at` | Last update timestamp |

### Face Embeddings

Stores biometric representations used for facial recognition.

| Field | Description |
|---|---|
| `embedding_id` | UUID primary key |
| `driver_id` | Foreign key referencing drivers |
| `embedding` | 128-dimensional vector |
| `model_name` | Face recognition model |
| `capture_method` | `photo_upload` or `live_scan` |
| `is_active` | Whether the embedding is active |
| `created_at` | Record creation timestamp |

Each embedding belongs to a driver. Deleting a driver through a database-level cascade removes its associated embedding records.

### Sessions

Stores individual monitoring sessions.

| Field | Description |
|---|---|
| `session_id` | UUID primary key |
| `session_code` | Unique human-readable session identifier |
| `driver_id` | Optional foreign key referencing drivers |
| `started_at` | Session start timestamp |
| `ended_at` | Session end timestamp |
| `duration_seconds` | Session duration |
| `status` | `running`, `completed`, or `interrupted` |
| `termination_reason` | `manual_stop`, `face_missing_timeout`, `camera_failure`, `system_interruption`, `driver_changed`, or `other` |
| `identity_status` | `login` (the driver pressed Start), `recognized`, `manual`, or `unknown` |
| `recognition_score` | Face similarity score of the face check |
| `verification_status` | For `login` sessions: `pending`, `verified`, `mismatch`, `not_verified`, or `reviewed`; empty for other sessions |
| `observed_driver_id` | For a `mismatch`: the other enrolled driver the face matched |
| `created_at` | Record creation timestamp |

Sessions are normally started by a driver (`login`), so they always have a driver. Older sessions can be `unknown` (no driver) until an admin assigns one.

Session codes (`S36`, `S37`, ...) come from the database sequence `session_code_seq`, so every session gets the next number, even when two start at the same moment.

### Behavior Events

Stores behavior observations recorded during monitoring.

| Field | Description |
|---|---|
| `event_id` | Auto-incrementing primary key |
| `session_id` | Foreign key referencing sessions |
| `timestamp` | Event timestamp |
| `behavior` | Classified behavior |
| `ear` | Eye Aspect Ratio |
| `head_pose` | Estimated head orientation |
| `confidence` | Classification confidence |
| `alert_triggered` | Whether an alert was triggered |
| `created_at` | Record creation timestamp |

Supported behavior labels:

- `Normal`
- `Drowsy`
- `Distracted`
- `Using Phone`
- `Eating`
- `Drinking`

### Users

Stores login accounts and their permissions.

| Field | Description |
|---|---|
| `user_id` | UUID primary key |
| `full_name` | Account holder's name |
| `email` | Unique login email |
| `password_hash` | Hashed password |
| `role` | `admin`, `observer`, or `driver` |
| `driver_id` | Optional link to a driver profile |
| `is_active` | Whether the account is active |
| `created_at` | Account creation timestamp |
| `updated_at` | Last update timestamp |

A driver account must be associated with a driver profile. Admin and Observer accounts are not linked to driver profiles.

## 5. Entity Relationships

- One driver can have multiple face embeddings.
- One driver can have multiple monitoring sessions.
- One monitoring session can contain multiple behavior events.
- A session can have no assigned driver when identity is unknown (older sessions only).
- A `mismatch` session also points to the driver whose face was seen (`observed_driver_id`).
- A driver can have one associated login account.
- A session's historical data is preserved when a driver profile is deactivated.

```text
Drivers
  │
  ├──────────< Face Embeddings
  │
  ├──────────< Sessions
  │               │
  │               └──────────< Behavior Events
  │
  └─────────── Users (one-to-one, optional)
```

## 6. Camera Engine ↔ FastAPI Interface

The Python camera engine communicates with FastAPI using HTTP requests.

Camera-service requests authenticate through the `X-Camera-API-Key` header.

### Start and End requests

`GET /camera/command?active_session_id=...`

The camera engine calls this about once a second from a background thread (`backend/storage/camera_link.py`). Each call:

- tells the API that the camera is online and which session it is recording;
- returns what to do: `none`, `start` (with the driver who pressed Start), or `stop` (with the session to end).

### Session Creation

`POST /sessions/start`

When a `start` request arrives, the camera creates the session with `identity_status = "login"` and the driver's id. The API gives the session code, and the camera names its CSV backup the same way.

### Face Verification

1. At the start of the session, the engine loads the active embeddings of all drivers from `GET /face-embeddings/recognition`.
2. About twice a second, it compares the face in the seat with them (`backend/core/identity_verifier.py`).
3. After 5 matches in a row, or 30 seconds without a match, it reports the result with `PATCH /sessions/{session_id}/verification`: `verified`, `mismatch` (with the other driver), or `not_verified`.
4. It keeps checking during the whole session: another enrolled driver seen for 10 seconds in a row ends the session with `driver_changed`.

### Identity Updates

`PATCH /sessions/{session_id}/identity`

Assigns a recognized driver to a running `unknown` session. Only used by sessions that start without a login.

### Behavior Event Submission

`POST /sessions/{session_id}/events`

Sends behavior events to the backend in batches of up to 500 events.

### Session Termination

`POST /sessions/{session_id}/stop`

Ends the monitoring session and records its termination reason.

## 7. Driver Enrollment Interface

Administrators manage driver profiles and facial enrollment through the Admin interface.

The enrollment workflow is:

1. Create a driver profile through `POST /drivers`.
2. Select the driver in the Admin interface.
3. Upload up to 10 face photographs.
4. Confirm consent.
5. Submit the photographs through `POST /drivers/{driver_id}/face-embeddings/photos`.
6. The backend validates the images, generates embeddings, checks for duplicate faces, and stores successful samples.

The photo enrollment endpoint does not retain the original uploaded photographs.

## 8. FastAPI ↔ R Shiny Interface

The R Shiny frontend communicates with FastAPI through HTTP requests.

The frontend uses the API for:

- Authentication.
- Driver management.
- User account management.
- Face enrollment.
- Session history.
- Behavior-event retrieval.
- Driver statistics.
- Live monitoring state.
- Leaderboard and scoring information.

The frontend does not query PostgreSQL directly.

The live dashboard retrieves the latest monitoring state through `GET /live/state`, and whether a session is live through `GET /camera/status`.

Drivers use `GET /me/session`, `POST /me/session/start` and `POST /me/session/stop` for the Start / End buttons. Admins decide who drove a flagged session with `GET /sessions/review` and `PATCH /sessions/{session_id}/review`.

## 9. Authentication and Permissions

The system supports three user roles:

| Role | Permissions |
|---|---|
| Admin | Driver and user management, enrollment, and full dashboard access |
| Observer | Read-only monitoring, session, statistics, and leaderboard access |
| Driver | Start and end their own sessions; their own profile, statistics, session events, and ranking |

User requests authenticate using JWT bearer tokens.

Camera-service requests use a separate API key.

## 10. Session Lifecycle

Sessions are started and ended by the driver from *My dashboard*.

```text
       ┌──────────────────────────────┐
       │  Camera waiting for a driver │ <────────────────────────────┐
       └──────────────┬───────────────┘                              │
                      │ driver logs in and presses Start             │
                      ▼                                              │
       ┌──────────────────────────────┐                              │
       │  Session starts (login)      │                              │
       │  saved for that driver       │                              │
       └──────────────┬───────────────┘                              │
                      ▼                                              │
       ┌──────────────────────────────┐                              │
       │  Monitoring + face check     │                              │
       │  verified / mismatch /       │                              │
       │  not verified                │                              │
       └──────────────┬───────────────┘                              │
                      │ End button (manual_stop)                     │
                      │ or no face for 15 s (face_missing_timeout)   │
                      │ or another driver for 10 s (driver_changed)  │
                      ▼                                              │
       ┌──────────────────────────────┐                              │
       │  Session ends and is saved   │ ─────────────────────────────┘
       └──────────────────────────────┘
```

- Only one session runs at a time (one camera). Another driver's Start is refused with "The camera is busy".
- If the camera program stops during a session, the driver's End button closes the session as `interrupted` (`system_interruption`).
- Sessions with a `mismatch` or `not_verified` face check receive no driving score until an admin reviews them.
- For testing, `python -m backend.main --driver "Name"` starts one session right away (`manual`).

In the camera window, `c` calibrates the head pose and `q` exits the camera application.

## 11. Data and Interface Constraints

- Driver IDs, session IDs, and embedding IDs use UUIDs.
- Session codes are `S` followed by 2 to 4 digits, such as `S36`, and are unique.
- Behavior labels must match the supported values.
- Event timestamps must be timezone-aware.
- Event confidence values must be between 0 and 1.
- Recognition scores must be between -1 and 1.
- Face embeddings must contain exactly 128 finite numeric values.
- Behavior-event batches contain between 1 and 500 events.
- Only running sessions accept new behavior events.
- Inactive drivers cannot be used for new sessions or assignments, and their logins stop working.
- Only sessions started with a login (`identity_status = "login"`) receive a face-check result.

## 12. Related Documentation

- [Project README](../README.md)
- [API Reference](api.md)
- [Scoring Methodology](scoring.md)