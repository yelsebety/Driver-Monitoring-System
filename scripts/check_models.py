"""Prints the tables described in backend/app/models.py.

Run from the project root, with the venv active:
    python scripts/check_models.py

It does NOT connect to the database and changes nothing.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.database import Base   # noqa: E402
import backend.app.models  # noqa: E402,F401  (registers the tables on Base)
from sqlalchemy.dialects import postgresql  # noqa: E402

PG = postgresql.dialect()

for table in Base.metadata.sorted_tables:
    print(f"\n{table.name}")
    for col in table.columns:
        flags = []
        if col.primary_key:
            flags.append("PRIMARY KEY")
        for fk in col.foreign_keys:
            flags.append(f"-> {fk.target_fullname}")
        if not col.nullable and not col.primary_key:
            flags.append("required")
        if col.unique:
            flags.append("unique")
        print(f"   {col.name:<20} {col.type.compile(dialect=PG):<26} {' '.join(flags)}")

print(f"\n{len(Base.metadata.tables)} tables defined. Nothing was changed in the database.")