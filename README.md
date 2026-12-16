# Driver Monitoring System (DMS)

An AI-powered Driver Monitoring System that detects potentially unsafe driving behaviors, verifies who is driving, records driving sessions, and provides statistics and driving scores through a web dashboard.

## Overview

The Driver Monitoring System uses computer vision to monitor a driver in real time. It detects behaviors associated with unsafe driving, records every monitoring session in a PostgreSQL database, and makes the data available to administrators, observers and the drivers themselves through an R Shiny dashboard.

A driver logs in to the dashboard and presses **Start session**. The camera then monitors the driver, checks that the face in the seat belongs to the logged-in driver, and records what happens until the driver presses **End session**.

## Key Features

### Real-Time Driver Monitoring
- Detects drowsiness (eyes closed for 1.5 seconds or more, using the Eye Aspect Ratio).
- Detects distraction (head turned away or face missing).
- Detects mobile phone use, eating and drinking (YOLOv8 object detection).
- Estimates head pose.
- Gives visual alerts and **spoken alerts** for each behavior ("Wake up! Wake up!", "Put the phone down", ...), or beeps.
- Records a behavior event about once per second, and immediately when the behavior changes.

### Driver Sessions (Start / End) and the camera in My dashboard
- The camera is **built into the driver's page**: the driver logs in and presses **Start session** in *My dashboard*, the browser asks to use the webcam, and the live video appears in the page with the detected behavior, the object boxes and the spoken alerts.
- The browser sends the pictures (about 10 per second) to the API over a WebSocket; the API runs the models and the rules and sends back the result (`backend/app/live_camera.py`, `backend/core/frame_processor.py`). No separate camera window is needed.
- The session is saved for the logged-in driver from the first second (CSV backup in `data/sessions` and the database).
- A session ends when:
  - the driver presses **End session**,
  - nobody is in front of the camera for **15 seconds**, or
  - **another enrolled driver** is seen in the seat for **10 seconds** in a row (end reason `driver_changed`).
- Closing or reloading the page also ends the session (end reason `camera_failure`).
- One session runs at a time. Another driver's Start shows "Another driver's session is running".
- **Calibrate head position** under the video sets the current head position as "looking straight ahead".
- The browser allows the camera only on `http://127.0.0.1` / `localhost` (or HTTPS), so open the dashboard on the computer that runs the system.
- The old camera program with its own window (`backend/main.py`) still works for testing: `python start_system.py --camera-window`.

### Face Verification
- Drivers are enrolled from photos in the Admin tab, with their recorded consent.
- Each photo becomes a 128-number face embedding (OpenCV YuNet + SFace); the photo itself is not stored.
- During a session the camera compares the face in the seat with every enrolled driver. After 5 matches in a row (about 3 seconds):
  - **verified**: the face is the logged-in driver;
  - **mismatch**: the face is another enrolled driver;
  - **not verified**: no enrolled driver matched within 30 seconds.
- Sessions that are not verified get **no driving score** until an admin decides who drove (*Admin → Sessions to review*).

### Emergencies (SOS)
- **SOS button** in *My dashboard*: Accident, Medical emergency, Fire, Robbery (silent alarm) or Other.
- While the camera runs, the page also says "Help has been requested." (never for the silent robbery alarm). In the old camera window, the **S key** sends an SOS.
- **Driver not responding:** if the driver's eyes stay closed for 25 seconds despite the alerts, the camera asks for help automatically and announces it.
- The alarm appears at the top of **every page** of admins and observers, with a short sound and the number to call. They mark it **Seen** (the driver sees that help is coming) and **Resolved**. The system never calls emergency numbers itself.
- *Admin → Emergency history* lists every call.

### Cars, Pictures and Each Driver's Own Settings
- **Cars** (admin tab): add the fleet's cars (name, plate, model) and tick the drivers who may drive each car. A driver can have several cars and a car several drivers.
- At **Start**, a driver with one car drives it automatically; a driver with several cars chooses one (the car of their last session is chosen first). A driver with no car cannot start. Every session remembers its car (sessions tables, Live Monitor).
- **Each driver's own detection settings** (*Admin → a driver*): for example a lower "eyes closed" threshold for a driver whose eyes are naturally narrow, who would otherwise be called Drowsy all the time. Values not changed still come from `config.yaml`. Used from the driver's next session (camera in My dashboard).
- **My picture**: every account (admin, observer, driver) can put its own picture, shown at the top of the page.
- **Refreshing the page keeps you logged in** (the login is kept in that browser tab). An open page renews its login every 10 minutes; Log out or closing the tab ends it.

### Driver Documents (Licence and National ID)
- In *My dashboard* the driver uploads a photo of their **driving licence** (number + expiry date) and **national ID** (14-digit Egyptian number, checked: century, real birth date, governorate code).
- The admin checks each one and presses **Approve** or **Reject** (with a reason the driver sees). A new upload waits for approval again.
- **A driver can only start a session with an approved licence that has not expired** (`config.yaml` → `documents`).
- Everywhere the licence shows how long it is still valid: green "expires in 1 year 2 months", orange within 30 days, red "expired 5 days ago".
- **Privacy:** numbers and photos are stored **encrypted** (`DOCUMENTS_KEY` in `.env`); photos are re-saved without hidden data (e.g. GPS). Observers see numbers masked (`2990******3456`) and no photos; only the admin can show a full number or open a photo, and every look is written in an access log (*Admin → Who looked at the documents*). Deleting a driver deletes their documents.

### Alerts, Score Trend, Phone Camera
- **Alerts** tab (admin, observer), with a badge showing the number of warnings: expired / expiring / missing licences, documents to approve, falling scores, drivers without a car or national ID.
- **Score trend:** the last 3 sessions against the 3 before (an arrow on the driver's rank card and in the Leaderboard).
- **A phone as the camera:** `python start_system.py --phone` opens the whole system on `https://<this computer>:8443` for phones on the same Wi-Fi (browsers allow the camera only on https). The phone uses its front camera.

### Web Dashboard
- **Live Monitor**: shows whether a session is live (driver, face check, running time), the current behavior, and the recent risky events.
- **Overview, Statistics, Session Explorer**: charts, statistical tests and session details.
- **Drivers and Driver Dashboard**: each driver's sessions, behaviors and driving score.
- **Leaderboard**: driver scores with 95% confidence intervals, ranks, and tests of whether drivers really differ.
- **Alerts** (admin, observer): everything that needs attention, in one list.
- **Cars** (admin): the fleet and which drivers may drive each car.
- **Admin**: drivers, face enrollment, each driver's own detection settings, driver logins and other accounts, unknown sessions, and sessions to review.
- **My dashboard** (drivers): the Start / End buttons, the driver's own profile, sessions, statistics, score and rank.

### Authentication and Access Control

| Role | What they can do |
|---|---|
| Admin | Everything, including drivers, face enrollment, login accounts and session reviews |
| Observer | Every tab except Admin; reads all monitoring data, no changes |
| Driver | Only *My dashboard*: start and end their own sessions, and see only their own data and rank |

The server enforces these rules: a driver can never read another driver's data, and the rank shows only the driver's own place ("#2 of 3 drivers"), never other names.

## System Architecture

The system has three programs that talk to each other only through the FastAPI backend:

1. **The camera in My dashboard** (`frontend/www/dms_camera.js`): the driver's browser opens the webcam and sends the pictures to the API over a WebSocket.
2. **FastAPI backend** (`backend/app/`): logins, roles, drivers, sessions, events, face embeddings, scores, and the detection itself (`backend/app/live_camera.py` runs `backend/core/frame_processor.py`: MediaPipe, YOLOv8s, YuNet + SFace and the behavior rules).
3. **R Shiny dashboard** (`frontend/`): every page of the web interface.

```text
   Driver's browser (My dashboard)          Admin / observer browser
   Start / End + the webcam video           (Live Monitor, statistics, Admin)
        |               \                         /
        |                v                       v
        |              R Shiny dashboard (frontend/)
        |                           |
        | WebSocket: camera         | HTTP (JWT login token)
        | pictures -> results       v
        +------------------> FastAPI backend (backend/app/)
                             - detection: live_camera.py + core/frame_processor.py
                             - CSV backup copy (data/sessions)
                                    |
                                    | SQLAlchemy
                                    v
                       PostgreSQL + pgvector (Neon)
```

## Technology Stack

| Component | Technologies |
|---|---|
| Computer vision | OpenCV, MediaPipe Face Landmarker, YOLOv8 (Ultralytics) |
| Face recognition | OpenCV YuNet (detection) and SFace (128-number embeddings) |
| Backend | Python, FastAPI, Pydantic, SQLAlchemy, Alembic |
| Database | PostgreSQL with pgvector (Neon) |
| Frontend | R Shiny, httr2, ggplot2, DT |
| Statistics | R (chi-square, Poisson GLM, Kruskal-Wallis, Welch ANOVA, Wilcoxon) |
| Security | JWT logins, Argon2 password hashing, a separate camera API key |
| Testing | Pytest |

## Database Design

| Table | Purpose |
|---|---|
| `drivers` | Driver profiles, including the date of face-data consent |
| `face_embeddings` | Face embeddings used for recognition |
| `sessions` | Monitoring sessions: driver, start and end, end reason, face-check result |
| `behavior_events` | The behavior recorded about once per second during a session |
| `users` | Login accounts (admin, observer, driver); a driver login is linked to one driver; the account's picture |
| `cars` | The fleet's cars (name, plate number, model, active) |
| `car_assignments` | Which drivers may drive which car |
| `driver_documents` | Each driver's licence and national ID: encrypted number and photo, masked number, expiry, approval |
| `document_access_log` | Who uploaded, looked at, approved or rejected a document, and when |

`sessions.car_id` is the car chosen at Start, and `drivers.detection_settings` holds a driver's own detection values (only the ones the admin changed).

- Session codes (`S36`, `S37`, ...) come from a database counter, so every session gets the next number. The camera names its CSV backup the same way.
- Tables change only through Alembic migrations (`backend/migrations/versions/`), never by hand in the database.

See the [Interface Contract](docs/interface_contract.md) for every field.

## Driving Score

Each finished session of at least 30 events (about 30 seconds) gets a score from 0 to 100:

```text
score = 100 x (1 - sum of (weight x share of the session spent in that behavior)), never below 0
```

| Behavior | Weight |
|---|---:|
| Drowsy | 3.0 |
| Using Phone | 2.0 |
| Distracted | 1.5 |
| Eating | 1.0 |
| Drinking | 1.0 |
| Normal | 0.0 |

For example, 10% of a session spent drowsy gives a score of 70.

- A driver's score is the mean of their session scores, with a 95% confidence interval (t distribution).
- A driver is ranked after 3 scored sessions.
- Sessions whose face check failed (mismatch or not verified) are not scored until an admin reviews them.

See [Scoring Methodology](docs/scoring.md) for details.

## Getting Started

### Prerequisites

- Windows 10/11
- Python 3.12
- R (4.x)
- A PostgreSQL database with pgvector (the project uses Neon)
- A webcam
- Git

### 1. Clone the repository

```powershell
git clone https://github.com/yelsebety/Driver-Monitoring-System.git
cd Driver-Monitoring-System
```

### 2. Create and activate a virtual environment

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

Any name or location works (for example `..\driverenv`). The launcher uses whichever environment is active, or the project's `venv` folder if none is.

### 3. Install the Python packages

```powershell
python -m pip install -r requirements.txt
```

### 4. Create the `.env` file

Copy `.env.example` to `.env` and fill in:

| Variable | What it is |
|---|---|
| `DATABASE_URL` | The PostgreSQL connection string (Neon: *Connect* → copy the connection string) |
| `DATABASE_URL_POOLED` | Optional: Neon's pooled connection string (not used by the code yet) |
| `JWT_SECRET_KEY` | A random secret of at least 32 characters, used to sign logins |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Optional: how long a login lasts in minutes (default `30`) |
| `CAMERA_API_KEY` | A random secret of at least 32 characters, shared by the API and the camera program |

**Never commit `.env`.** It is listed in `.gitignore`.

### 5. Create or update the database tables

```powershell
alembic upgrade head
alembic check
```

`alembic check` should print `No new upgrade operations detected.` Run `alembic upgrade head` again after every `git pull` that adds a migration.

### 6. Create the first admin account

```powershell
python -m backend.create_admin
```

All other accounts (observers and driver logins) are created from the dashboard's Admin tab.

### 7. Get the face model files

Two face models are not stored in git because of their size. Download them from the OpenCV model zoo into the `models` folder:

| File | Download page |
|---|---|
| `face_detection_yunet_2023mar.onnx` | [opencv_zoo / face_detection_yunet](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) |
| `face_recognition_sface_2021dec.onnx` | [opencv_zoo / face_recognition_sface](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) |

`models/face_landmarker.task` is already in the repository. The YOLO model `yolov8s.pt` downloads by itself the first time the camera program runs, if it is missing.

### 8. Make the spoken alerts

```powershell
python scripts/make_voice_alerts.py
```

This creates `sounds/alerts/*.wav` with Windows' own speech voices (no download). `--list-voices` shows the voices on the PC, and `--voice "Name"` picks one. To use your own voice or another language, record WAV files with the same names instead. Without the clips, the system beeps. `alert_manager.mode` in `config.yaml` switches between `voice` and `beep`.

### 9. Install the R packages

In R:

```r
install.packages(c("shiny", "dplyr", "ggplot2", "DT", "httr2", "curl", "jsonlite"))
```

## Running the System

From the project folder, with the virtual environment active:

```powershell
python start_system.py
```

The launcher checks the environment, the `.env` file, the database, the model files and R, then starts:

- the **FastAPI backend** at `http://127.0.0.1:8000`;
- the **dashboard** at `http://127.0.0.1:3838`, which opens in your browser.

The API loads the detection models in the background (a few seconds). The camera opens in the driver's browser when they press **Start**.

**Ctrl + C** in the terminal stops everything.

| Option | What it does |
|---|---|
| `--camera-window` | Also starts the old camera program in its own window (testing) |
| `--driver "Name"` | For testing: the camera window starts one session right away for that driver, without the Start button |
| `--rscript "C:\...\Rscript.exe"` | Uses this R if it is not found automatically |

### A monitoring session, step by step

1. The admin creates the driver and enrolls their face from photos (*Admin* → click the driver → *Enroll from photos*), then creates the driver's login in the same panel.
2. The driver logs in and presses **Start session** in *My dashboard* and allows the camera. The video appears, and within a few seconds the page shows **Face verified**.
3. The driver drives. Risky behavior triggers an alert and is recorded.
4. The driver presses **End session**. The session, its score and its rank appear in *My dashboard*.

To watch a session live on the same computer, open a **second browser tab**, log in as admin or observer, and open **Live Monitor**. Each tab has its own login.

Under the video, **Calibrate head position** sets "looking straight ahead". (In the old camera window: **c** calibrates, **s** sends an SOS, **q** closes it.)

## Statistics

The statistical analysis reads the sessions from the database through the API:

```powershell
Rscript scripts/run_statistics.R
```

It asks for a dashboard email and password (admin or observer), or uses `DMS_EMAIL` and `DMS_PASSWORD` if they are set. It writes its results to `analysis/output/`, including `statistics_summary.txt`:

- chi-square tests of how often each risky behavior occurs, overall and by session;
- a Poisson model of the rate of risky events per minute;
- a driver comparison of the driving scores: Kruskal-Wallis, Welch ANOVA, and pairwise Wilcoxon tests with Holm correction.

The dashboard's **Statistics** tab (`frontend/modules/mod_statistics.R`) shows the results as a page: a summary strip (sessions, readings, risky events, how many tests found a real difference), then one card per test with the question, a badge (significant or not), the answer in plain words, a chart, the exact numbers and the detail tables, and the limitations. **Re-run statistics** runs the script again with the current data; **Download full report** gives `statistics_summary.txt`. For the page the script also writes `stats_results.csv`, `stats_info.csv`, `stats_limitations.txt` and `stats_chart_<n>.png`. `scripts/run_evaluation.R` compares the detections with hand-labeled ground truth (`data/ground_truth.csv`).

If `Rscript` is not recognized in the terminal, use its full path, for example `& "C:\Program Files\R\R-4.4.1\bin\Rscript.exe" scripts/run_statistics.R`.

## API Documentation

While the backend runs:

- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- Health check: `http://127.0.0.1:8000/health`

The full reference is in [API Documentation](docs/api.md).

## Testing

```powershell
python -m pytest
```

| Test file | What it checks |
|---|---|
| `test_ear.py` | Eye Aspect Ratio, blinks and drowsiness timing |
| `test_head_pose.py` | Head angles and Forward / Side / Down |
| `test_behavior_alerts.py` | Behavior priorities, object timers, alerts and cooldown |
| `test_scoring.py` | Session score, confidence interval and ranking |
| `test_identity_verifier.py` | The face check: verified, mismatch, not verified, driver changed |
| `test_api.py` | The API end to end: logins, roles, camera key, sessions, Start / End, reviews, session codes |

`test_api.py` needs its **own empty database**, for example a new database called `dms_test` in the Neon project:

```powershell
$env:TEST_DATABASE_URL = "postgresql://...neon.tech/dms_test?sslmode=require"
python -m pytest
```

Without `TEST_DATABASE_URL` the API tests are skipped. The tests refuse to run on a database that already holds the project's real tables.

## Privacy and Security

- Passwords are stored only as Argon2 hashes.
- Every request needs a login token (JWT), and each role sees only what it is allowed to.
- The camera program uses its own API key, separate from user logins.
- Drivers can only read their own data.
- Face photos are turned into embeddings and are not stored; enrollment requires the driver's recorded consent.
- Face embeddings are biometric data: protect the database and its backups accordingly.

## Repository Structure

```text
Driver-Monitoring-System/
├── analysis/output/          # Results of the statistics scripts
├── backend/
│   ├── app/                  # FastAPI: routers, models, schemas, scoring, face enrollment
│   ├── core/                 # Camera, face mesh, EAR, head pose, objects, behaviors,
│   │                         #   alerts, face recognition, face verification
│   ├── migrations/           # Alembic database migrations
│   ├── storage/              # CSV backup, API logger, link to the Start / End buttons
│   ├── utils/                # Small helpers
│   ├── create_admin.py       # Creates the first admin account
│   └── main.py               # The camera program
├── data/                     # Session CSV backups and hand-labeled ground truth
├── docs/                     # API reference, interface contract, scoring, task board
├── frontend/
│   ├── R/                    # API client and data loading
│   ├── modules/              # Drivers, My dashboard, Admin, Leaderboard
│   ├── utils/                # Data loading and evaluation helpers
│   └── app.R                 # The dashboard
├── models/                   # Model files (see step 7)
├── scripts/                  # Statistics, evaluation and import scripts
├── tests/                    # Automated tests
├── start_system.py           # One-command launcher
├── config.yaml               # Detection thresholds and settings
├── requirements.txt          # Python packages
├── alembic.ini               # Migration settings
└── README.md
```

## Disclaimer

This project is for education and research. Its behavior classifications and driving scores are not a certified assessment of driver safety and do not replace professional driver-monitoring systems.