# Driver Monitoring System (DMS)

An AI-powered Driver Monitoring System that detects potentially unsafe driving behaviors, recognizes registered drivers, records driving sessions, and provides performance analytics through a web dashboard.

## Overview

The Driver Monitoring System uses computer vision and machine learning to monitor driver behavior in real time. It identifies behaviors associated with unsafe driving, records monitoring sessions, and makes the collected information available through a centralized backend and interactive dashboard.

The system also supports driver registration, facial recognition enrollment, individual driver accounts, session history, and driving score comparisons.

## Key Features

### Real-Time Driver Monitoring
- Detects drowsiness and distraction.
- Detects mobile phone usage.
- Detects eating and drinking.
- Monitors head pose and eye-related indicators.
- Provides visual and audio alerts.
- Records behavior events during monitoring sessions.

### Driver Recognition
- Registers drivers through an administrative interface.
- Supports facial enrollment using uploaded photographs.
- Generates 128-dimensional face embeddings using OpenCV SFace.
- Recognizes registered drivers during monitoring.
- Supports unknown-driver sessions and manual identity assignment.

### Automatic Session Management
- Waits in standby mode until a driver is detected.
- Starts a session after a three-second face-presence period.
- Automatically ends a session after ten seconds without a detected face.
- Returns to standby mode for the next driver.
- Associates recognized drivers with their monitoring sessions.

### Web Dashboard
- Live monitoring information.
- Driver and session management.
- Individual driver statistics.
- Session history and behavior-event details.
- Driving score comparisons and leaderboard.
- Administrative management of login accounts and driver enrollment.

### Authentication and Access Control

The system supports three account roles:

| Role | Capabilities |
|---|---|
| Admin | Manage drivers, accounts, face enrollment, and monitoring data |
| Observer | View monitoring data, statistics, and leaderboard |
| Driver | Access personal profile, statistics, session events, and ranking |

Driver accounts can only access their own information.

## System Architecture

The application consists of three main components:

1. **Computer Vision Engine:** Processes camera input, detects driver behaviors, performs facial recognition, and manages monitoring sessions.
2. **FastAPI Backend:** Handles authentication, database operations, face embeddings, session management, behavior events, and scoring.
3. **R Shiny Frontend:** Provides the administrative interface, live dashboard, driver dashboards, session history, and analytics.

The frontend communicates with the backend through REST API endpoints. It does not connect directly to the database.

```text
             Camera Input
                  |
                  v
       Computer Vision Engine
       - Face Detection
       - Face Recognition
       - Behavior Detection
       - Session Management
                  |
                  v
             FastAPI Backend
       - Authentication
       - Driver Management
       - Session Management
       - Behavior Events
       - Scoring & Analytics
                  |
                  v
          PostgreSQL Database
                  |
                  v
             R Shiny Frontend
       - Admin Dashboard
       - Observer Dashboard
       - Driver Dashboard
       - Statistics & History
```

## Technology Stack

| Component | Technologies |
|---|---|
| Programming Language | Python |
| Computer Vision | OpenCV, MediaPipe |
| Object Detection | YOLOv8 |
| Face Recognition | OpenCV YuNet and SFace |
| Backend | FastAPI |
| ORM | SQLAlchemy |
| Database | PostgreSQL with pgvector |
| Database Migrations | Alembic |
| Frontend | R Shiny |
| Data Analysis | R, Pandas |
| Authentication | JWT, Argon2 password hashing |
| Testing | Pytest |

## Database Design

The system uses PostgreSQL with five main tables:

| Table | Purpose |
|---|---|
| `drivers` | Registered driver profiles |
| `face_embeddings` | Facial recognition embeddings |
| `sessions` | Individual monitoring sessions |
| `behavior_events` | Detected behaviors and event information |
| `users` | Login accounts and access roles |

### Main Relationships

- One driver can have multiple face embeddings.
- One driver can have multiple monitoring sessions.
- One session can contain multiple behavior events.
- A driver can have one associated login account.

Facial embeddings are stored separately from driver profile information.

## Driving Score

Each completed session receives a score between 0 and 100, provided it contains at least 30 behavior events.

The score is calculated using the frequency of detected behaviors and their assigned risk weights.

| Behavior | Risk Weight |
|---|---:|
| Drowsy | 3.0 |
| Using Phone | 2.0 |
| Distracted | 1.5 |
| Eating | 1.0 |
| Drinking | 1.0 |
| Normal | 0.0 |

The driver's overall score is the mean of their scored sessions.

The system also calculates a 95% confidence interval using the t-distribution. A driver needs at least three scored sessions to appear in the ranked leaderboard.

See [Scoring Methodology](docs/scoring.md) for further details.

## Getting Started

### Prerequisites

- Windows 10/11
- Python 3.12
- R and Rscript
- PostgreSQL database with pgvector support
- A working camera
- Git

### 1. Clone the Repository

```powershell
git clone https://github.com/yelsebety/Driver-Monitoring-System.git
cd Driver-Monitoring-System
```

### 2. Create and Activate a Virtual Environment

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

### 3. Install Python Dependencies

```powershell
python -m pip install -r requirements.txt
```

### 4. Configure Environment Variables

Create a local `.env` file using `.env.example` as a reference.

Configure the required database connection and application secrets.

**Important:** Never commit your `.env` file or expose database credentials, JWT secrets, or camera API keys.

### 5. Configure the Database

Configure your PostgreSQL connection and ensure that the required database migrations have been applied.

The application uses Alembic for database schema management. Do not initialize or recreate an existing database without reviewing its migration state.

### 6. Install R Dependencies

Install the R packages required by the frontend:

```r
install.packages(c(
  "shiny",
  "dplyr",
  "ggplot2",
  "DT",
  "httr2",
  "jsonlite",
  "websocket"
))
```

## Running the Application

The project includes a one-click launcher that performs environment checks and starts the application components.

From the project root:

```powershell
python start_system.py
```

The launcher:
- Checks the Python environment and required dependencies.
- Validates configuration and database connectivity.
- Checks required computer vision models.
- Starts the FastAPI backend.
- Starts the R Shiny frontend.
- Opens the dashboard in your browser.
- Starts the camera monitoring engine.
- Shuts down processes launched by the script when interrupted with `Ctrl+C`.

To start the backend and dashboard without opening the camera:

```powershell
python start_system.py --no-camera
```

## API Documentation

FastAPI automatically provides interactive API documentation.

Once the backend is running, visit:

- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- Health check: `http://127.0.0.1:8000/health`

For the full endpoint reference, see [API Documentation](docs/api.md).

## Testing

The project uses Pytest for automated testing.

Run the test suite:

```powershell
python -m pytest -v
```

API tests require a separate test database configured through the `TEST_DATABASE_URL` environment variable.

**Never point the automated test suite at the production database.**

## Privacy and Security

- Passwords are stored as hashes, not plaintext.
- API access is protected by JWT authentication and role-based authorization.
- Camera-service endpoints require a separate API key.
- Drivers can only access their own personal monitoring data.
- Facial embeddings are stored separately from driver profiles.
- Uploaded enrollment photographs are processed to generate embeddings; the photo enrollment endpoint does not store the raw photographs.

Facial recognition data is biometric information. Enrollment should only take place with appropriate consent and secure handling of the database and backups.

## Current Project Status

The system includes real-time monitoring, automatic session management, facial recognition integration, database-backed driver management, authentication, dashboards, and automated tests.

Further work includes expanded real-world evaluation, performance assessment, documentation, and deployment preparation.

## Repository Structure

```text
Driver-Monitoring-System/
│
├── analysis/                 # Analysis scripts and generated results
├── backend/
│   ├── app/                  # FastAPI application, routers, models and schemas
│   └── core/                 # Computer vision and detection components
├── data/
│   └── sessions/              # Monitoring session data
├── docs/                     # Project documentation
├── frontend/                 # R Shiny application
├── models/                   # Computer vision model files
├── scripts/                  # Utility and evaluation scripts
├── tests/                    # Automated tests
│
├── start_system.py            # One-click application launcher
├── config.yaml                # Monitoring configuration
├── requirements.txt           # Python dependencies
├── alembic.ini                # Database migration configuration
└── README.md
```

## Disclaimer

This project is intended for educational and research purposes. Its behavior classifications and driving scores should not be treated as a certified assessment of driver safety or as a replacement for professional driver-monitoring systems.