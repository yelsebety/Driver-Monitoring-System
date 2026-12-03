"""driver-started sessions and identity verification

- identity_status 'login': the driver logged in and pressed Start
- termination_reason 'driver_changed': another enrolled driver took over
- sessions.verification_status: pending / verified / mismatch / not_verified / reviewed
- sessions.observed_driver_id: the enrolled driver the face matched (if not the login)

Revision ID: b41f2c7d9e03
Revises: 3a7c9e5d2b10
Create Date: 2026-12-03
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'b41f2c7d9e03'
down_revision: Union[str, Sequence[str], None] = '3a7c9e5d2b10'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_REASONS = "'manual_stop', 'face_missing_timeout', 'camera_failure', 'system_interruption', 'other'"
NEW_REASONS = ("'manual_stop', 'face_missing_timeout', 'camera_failure', "
               "'system_interruption', 'driver_changed', 'other'")


def upgrade() -> None:
    op.add_column('sessions', sa.Column('verification_status', sa.String(length=20), nullable=True))
    op.add_column('sessions', sa.Column('observed_driver_id', sa.UUID(), nullable=True))
    op.create_foreign_key('sessions_observed_driver_id_fkey', 'sessions', 'drivers',
                          ['observed_driver_id'], ['driver_id'], ondelete='SET NULL')
    op.create_check_constraint(
        'valid_verification_status', 'sessions',
        "verification_status IS NULL OR verification_status IN "
        "('pending', 'verified', 'mismatch', 'not_verified', 'reviewed')")

    op.drop_constraint('valid_identity_status', 'sessions', type_='check')
    op.create_check_constraint('valid_identity_status', 'sessions',
                               "identity_status IN ('recognized', 'unknown', 'manual', 'login')")

    op.drop_constraint('valid_termination_reason', 'sessions', type_='check')
    op.create_check_constraint('valid_termination_reason', 'sessions',
                               f"termination_reason IS NULL OR termination_reason IN ({NEW_REASONS})")


def downgrade() -> None:
    op.execute("UPDATE sessions SET termination_reason = 'other' WHERE termination_reason = 'driver_changed'")
    op.drop_constraint('valid_termination_reason', 'sessions', type_='check')
    op.create_check_constraint('valid_termination_reason', 'sessions',
                               f"termination_reason IS NULL OR termination_reason IN ({OLD_REASONS})")

    op.execute("UPDATE sessions SET identity_status = 'manual' WHERE identity_status = 'login'")
    op.drop_constraint('valid_identity_status', 'sessions', type_='check')
    op.create_check_constraint('valid_identity_status', 'sessions',
                               "identity_status IN ('recognized', 'unknown', 'manual')")

    op.drop_constraint('valid_verification_status', 'sessions', type_='check')
    op.drop_constraint('sessions_observed_driver_id_fkey', 'sessions', type_='foreignkey')
    op.drop_column('sessions', 'observed_driver_id')
    op.drop_column('sessions', 'verification_status')