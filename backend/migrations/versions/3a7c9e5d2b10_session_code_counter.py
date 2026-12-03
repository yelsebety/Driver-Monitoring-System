"""session code counter

Session codes (S01, S02, ...) used to be "the highest code + 1". One odd code
(for example S89926518) then made every later session continue from it, and
the camera's CSV numbering and the database numbering drifted apart.

Now a database counter (sequence) gives the codes. It starts after the highest
NORMAL code (S + 2 to 4 digits); odd codes are ignored for numbering.

Revision ID: 3a7c9e5d2b10
Revises: 8216e7b21bdd
Create Date: 2026-12-03
"""
from typing import Sequence, Union

from alembic import op


revision: str = '3a7c9e5d2b10'
down_revision: Union[str, Sequence[str], None] = '8216e7b21bdd'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE IF NOT EXISTS session_code_seq START WITH 1")
    # Continue after the highest normal code (is_called = false: the next value is exactly this)
    op.execute("""
        SELECT setval(
            'session_code_seq',
            COALESCE((SELECT max(substring(session_code FROM 2)::int)
                      FROM sessions
                      WHERE session_code ~ '^S[0-9]{2,4}$'), 0) + 1,
            false)
    """)


def downgrade() -> None:
    op.execute("DROP SEQUENCE IF EXISTS session_code_seq")