"""add identity status and session rules

Adds to the sessions table:
- identity_status: 'recognized' / 'unknown' / 'manual'
- recognition_score: the face match score (SFace cosine, -1 to 1)
- fixed allowed values for termination_reason

Written by hand: Alembic's autogenerate does not detect check constraints.

Revision ID: cf784c201632
Revises: 23c4a4340298
Create Date: 2026-11-29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'cf784c201632'
down_revision: Union[str, Sequence[str], None] = '23c4a4340298'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TERMINATION_REASONS = (
    "'manual_stop', 'face_missing_timeout', 'camera_failure', "
    "'system_interruption', 'other'"
)


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'sessions',
        sa.Column('identity_status', sa.String(length=20),
                  server_default='unknown', nullable=False),
    )
    op.add_column(
        'sessions',
        sa.Column('recognition_score', sa.Float(), nullable=True),
    )

    # Old sessions that already have a driver were assigned by a person,
    # so mark them 'manual' instead of 'unknown'
    op.execute(
        "UPDATE sessions SET identity_status = 'manual' WHERE driver_id IS NOT NULL"
    )

    # Any old free-text termination reason that is not in the new list becomes 'other'
    op.execute(
        "UPDATE sessions SET termination_reason = 'other' "
        f"WHERE termination_reason IS NOT NULL "
        f"AND termination_reason NOT IN ({TERMINATION_REASONS})"
    )

    op.create_check_constraint(
        'valid_identity_status', 'sessions',
        "identity_status IN ('recognized', 'unknown', 'manual')",
    )
    op.create_check_constraint(
        'valid_termination_reason', 'sessions',
        f"termination_reason IS NULL OR termination_reason IN ({TERMINATION_REASONS})",
    )
    op.create_check_constraint(
        'valid_recognition_score', 'sessions',
        "recognition_score IS NULL OR recognition_score BETWEEN -1 AND 1",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint('valid_recognition_score', 'sessions', type_='check')
    op.drop_constraint('valid_termination_reason', 'sessions', type_='check')
    op.drop_constraint('valid_identity_status', 'sessions', type_='check')
    op.drop_column('sessions', 'recognition_score')
    op.drop_column('sessions', 'identity_status')