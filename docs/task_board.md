# Project Task Board

## 1. Project Status

The Driver Monitoring System's software is complete: monitoring, Start / End sessions with face verification, the backend, the dashboard, scoring, tests and documentation. The remaining work is real-data collection, evaluation and the final report.

## 2. Completed Work

| Area            | Task                                                    | Status      |
| --------------- | ------------------------------------------------------- | ----------- |
| Computer Vision | Camera initialization and frame processing              | Complete    |
| Computer Vision | Face detection using YuNet                              | Complete    |
| Computer Vision | Face recognition using SFace                            | Complete    |
| Computer Vision | Face verification of the logged-in driver               | Complete    |
| Computer Vision | Behavior classification                                 | Complete    |
| Computer Vision | Drowsiness detection using EAR                          | Complete    |
| Computer Vision | Head-pose estimation                                    | Complete    |
| Computer Vision | Object detection for phone and food/drink usage         | Complete    |
| Monitoring      | Audio alerts                                            | Complete    |
| Monitoring      | CSV backup of every session (same code as the database) | Complete    |
| Monitoring      | Start / End from the driver's dashboard                 | Complete    |
| Monitoring      | Automatic end: 15 s without a face, or driver changed   | Complete    |
| Backend         | FastAPI application                                     | Complete    |
| Backend         | PostgreSQL integration through SQLAlchemy and Alembic   | Complete    |
| Backend         | Driver management endpoints                             | Complete    |
| Backend         | Session and behavior-event endpoints                    | Complete    |
| Backend         | Session codes from a database counter                   | Complete    |
| Backend         | Face embedding management and photo enrollment          | Complete    |
| Backend         | JWT authentication and role-based access control        | Complete    |
| Backend         | User account administration                             | Complete    |
| Backend         | Camera commands and face-check reports                  | Complete    |
| Backend         | Driving score, statistics and leaderboard               | Complete    |
| Frontend        | R Shiny dashboard                                       | Complete    |
| Frontend        | Admin panel (drivers, logins, enrollment, reviews)      | Complete    |
| Frontend        | My dashboard with Start / End buttons                   | Complete    |
| Frontend        | Live Monitor with LIVE / waiting / offline status       | Complete    |
| Frontend        | Leaderboard with driver comparison tests                | Complete    |
| Analysis        | Statistical analysis scripts (database or CSV)          | Complete    |
| Testing         | Automated test suite                                    | Complete    |
| Deployment      | One-command system launcher                             | Complete    |
| Documentation   | README, API reference, interface contract, scoring      | Complete    |
| Cleanup         | Empty placeholder files and unused model removed        | Complete    |

## 3. Current Verification Results

| Check                                                    | Result     |
| -------------------------------------------------------- | ---------- |
| Full automated test suite (with a test database)         | 102 passed |
| Start / End with the real camera program (face pictures) | Passed     |
| Face check: verified, mismatch, driver changed           | Passed     |
| Automatic end after 15 s without a face                  | Passed     |
| Sessions to review: keep / move to another driver        | Passed     |
| Live Monitor with an online (slow) database              | Passed     |
| One-command launcher (API and dashboard)                 | Passed     |

Rerun `python -m pytest` before the final release.

## 4. Remaining Work

| Area          | Task                                                     | Priority | Status  |
| ------------- | -------------------------------------------------------- | -------- | ------- |
| Data          | Remove test sessions from the database                   | High     | Pending |
| Evaluation    | Enroll every driver's face from photos                   | High     | Pending |
| Evaluation    | Record 3–5 real sessions per driver                      | High     | Pending |
| Evaluation    | Evaluate behavior detection against ground truth         | High     | Pending |
| Evaluation    | Evaluate face verification (verified vs. flagged)        | High     | Pending |
| Evaluation    | Run the statistics and review the scores on real data    | High     | Pending |
| Documentation | Write the final project report                           | High     | Pending |
| Security      | Remove face photos from the git history                  | High     | Pending |
| Deployment    | Test a clean installation from the README                | Medium   | Pending |

## 5. Evaluation Plan

Real-world evaluation should be conducted using consented participants and controlled recording conditions.

Initial data collection target:

- 3–5 monitoring sessions per driver.
- Multiple drivers with different facial appearances and lighting conditions.
- Sessions containing both normal and non-normal driving behaviors where safely and appropriately simulated.
- Review of false positives and false negatives.
- Comparison between predicted behavior and manually labeled ground truth.

Evaluation should consider:

- Driver recognition accuracy.
- Behavior classification performance.
- False positive and false negative rates.
- Alert reliability.
- Session lifecycle reliability.
- Driving score consistency.

All evaluation data should be handled carefully, especially biometric information.

## 6. Finalization Checklist

- [ ] Remove test sessions from the database.
- [ ] Enroll every driver's face and create their logins.
- [ ] Record and label real evaluation sessions.
- [ ] Evaluate behavior detection and face verification.
- [ ] Run `scripts/run_statistics.R` on the real data and review the scores.
- [ ] Write the final project report.
- [ ] Remove the face photos from the git history.
- [ ] Test a clean installation and the launcher from the README.

## 7. Project Completion Criteria

The project will be considered ready for final release when:

1. All major system components work together reliably.
2. Automated tests pass.
3. Real-data evaluation has been completed and documented.
4. Database and API behavior are verified.
5. Documentation accurately reflects the implementation.
6. A new user can install and launch the system using the documented instructions.
7. No secrets or private biometric data are exposed in the repository.