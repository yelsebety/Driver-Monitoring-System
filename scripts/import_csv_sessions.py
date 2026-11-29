"""Uploads old CSV recordings (data/sessions/Sxx_events.csv) into the database,
through the API, so the dashboard and the statistics see ALL sessions.

Run from the project root, with the venv active and uvicorn running:

    python scripts/import_csv_sessions.py --dry-run          # only shows what would happen
    python scripts/import_csv_sessions.py                    # imports every missing session
    python scripts/import_csv_sessions.py --driver "Ali Ahmed" --only S05 S06 S07

- Sessions whose code (S05, S06, ...) is already in the database are SKIPPED,
  so running it twice never creates duplicates.
- Without --driver, sessions are saved as 'unknown' (they appear in Overview
  and Statistics, but in no driver's history).
- The CSV files are only read, never changed.
"""

import argparse
import csv
import sys
from datetime import datetime, timedelta
from pathlib import Path

import httpx

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SESSIONS_DIR = PROJECT_ROOT / "data" / "sessions"
BATCH = 500


def local_time(text):
    """'2026-11-26 17:41:52' (laptop time) -> time with the laptop's time zone."""
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").astimezone()


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    events = []
    for r in rows:
        events.append({
            "timestamp": local_time(r["Timestamp"]).isoformat(),
            "behavior": r["Behavior"],
            "ear": float(r["EAR"]) if r["EAR"].strip() else None,
            "head_pose": r["Head_Pose"] or None,
            "confidence": float(r["Confidence"]) if r["Confidence"].strip() else None,
            "alert_triggered": r["Alert"].strip().upper() == "ON",
        })
    return events


def main():
    parser = argparse.ArgumentParser(description="Import CSV sessions into the database")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="FastAPI address")
    parser.add_argument("--driver", help='Assign the imported sessions to this driver, e.g. "Ali Ahmed"')
    parser.add_argument("--only", nargs="+", metavar="CODE",
                        help="Only these session codes, e.g. --only S05 S06")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be imported, change nothing")
    args = parser.parse_args()

    api = httpx.Client(base_url=args.url, timeout=30)
    try:
        existing = {s["session_code"] for s in api.get("/sessions").raise_for_status().json()}
    except httpx.HTTPError as e:
        sys.exit(f"Cannot reach the API at {args.url} ({e}). Start uvicorn first.")

    driver_id, driver_name, identity = None, None, "unknown"
    if args.driver:
        matches = [d for d in api.get("/drivers", params={"search": args.driver}).json()
                   if d["full_name"].strip().lower() == args.driver.strip().lower()]
        if len(matches) != 1:
            sys.exit(f"No single active driver named '{args.driver}'. Check GET /drivers.")
        driver_id, driver_name, identity = matches[0]["driver_id"], matches[0]["full_name"], "manual"

    files = sorted(SESSIONS_DIR.glob("S*_events.csv"))
    if args.only:
        wanted = {c.upper() for c in args.only}
        files = [f for f in files if f.name.split("_")[0].upper() in wanted]

    imported = skipped = 0
    for path in files:
        code = path.name.split("_")[0]
        if code in existing:
            print(f"{code}: already in the database - skipped")
            skipped += 1
            continue
        events = read_csv(path)
        if not events:
            print(f"{code}: empty file - skipped")
            skipped += 1
            continue

        started = events[0]["timestamp"]
        ended = (datetime.fromisoformat(events[-1]["timestamp"]) + timedelta(seconds=1)).isoformat()
        who = driver_name if driver_id else "unknown driver"
        if args.dry_run:
            print(f"{code}: would import {len(events)} events ({who})")
            continue

        session = api.post("/sessions/start", json={
            "session_code": code, "identity_status": identity,
            "driver_id": driver_id, "started_at": started,
        })
        if session.status_code != 201:
            print(f"{code}: could not create the session ({session.status_code}): {session.text[:150]}")
            continue
        session_id = session.json()["session_id"]

        for i in range(0, len(events), BATCH):
            api.post(f"/sessions/{session_id}/events",
                     json={"events": events[i:i + BATCH]}).raise_for_status()
        # The CSVs do not record why old sessions ended, so the reason is 'other'
        api.post(f"/sessions/{session_id}/stop",
                 json={"termination_reason": "other", "ended_at": ended}).raise_for_status()
        print(f"{code}: imported {len(events)} events ({who})")
        imported += 1

    if args.dry_run:
        print("\nDry run: nothing was changed.")
    else:
        print(f"\nDone: {imported} imported, {skipped} skipped.")


if __name__ == "__main__":
    main()