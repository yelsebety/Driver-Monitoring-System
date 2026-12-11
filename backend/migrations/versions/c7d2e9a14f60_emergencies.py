"""emergencies (SOS button, S key, driver not responding)

Revision ID: c7d2e9a14f60
Revises: b41f2c7d9e03
Create Date: 2026-12-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'c7d2e9a14f60'
down_revision: Union[str, Sequence[str], None] = 'b41f2c7d9e03'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'emergencies',
        sa.Column('emergency_id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('session_id', sa.UUID(), nullable=True),
        sa.Column('driver_id', sa.UUID(), nullable=True),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('source', sa.String(length=20), nullable=False),
        sa.Column('silent', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('status', sa.String(length=20), server_default='open', nullable=False),
        sa.Column('details', sa.Text(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('acknowledged_by', sa.UUID(), nullable=True),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('accident', 'medical', 'robbery', 'fire', 'sos', 'not_responding')",
                           name='valid_emergency_kind'),
        sa.CheckConstraint("source IN ('driver_button', 'camera_key', 'automatic')",
                           name='valid_emergency_source'),
        sa.CheckConstraint("status IN ('open', 'acknowledged', 'resolved')",
                           name='valid_emergency_status'),
        sa.ForeignKeyConstraint(['session_id'], ['sessions.session_id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['driver_id'], ['drivers.driver_id'], ondelete='SET NULL'),
        sa.ForeignKeyConstraint(['acknowledged_by'], ['users.user_id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('emergency_id'),
    )
    op.create_index('idx_emergencies_status_created', 'emergencies', ['status', 'created_at'])


def downgrade() -> None:
    op.drop_index('idx_emergencies_status_created', table_name='emergencies')
    op.drop_table('emergencies')
