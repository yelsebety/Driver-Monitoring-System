"""cars and driver assignments, the car of each session, account pictures,
each driver's own detection settings

Revision ID: d8e3f1a25b70
Revises: c7d2e9a14f60
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = 'd8e3f1a25b70'
down_revision: Union[str, Sequence[str], None] = 'c7d2e9a14f60'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- cars ----
    op.create_table(
        'cars',
        sa.Column('car_id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('name', sa.String(length=100), nullable=False),
        sa.Column('plate_number', sa.String(length=20), nullable=False),
        sa.Column('model', sa.String(length=100), nullable=True),
        sa.Column('is_active', sa.Boolean(), server_default='true', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('car_id'),
        sa.UniqueConstraint('plate_number'),
    )

    # ---- which drivers may drive which car ----
    op.create_table(
        'car_assignments',
        sa.Column('car_id', sa.UUID(), nullable=False),
        sa.Column('driver_id', sa.UUID(), nullable=False),
        sa.Column('assigned_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['car_id'], ['cars.car_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['driver_id'], ['drivers.driver_id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('car_id', 'driver_id'),
    )
    op.create_index('idx_car_assignments_driver', 'car_assignments', ['driver_id'])

    # ---- the car of each session (old sessions: none) ----
    op.add_column('sessions', sa.Column('car_id', sa.UUID(), nullable=True))
    op.create_foreign_key('sessions_car_id_fkey', 'sessions', 'cars', ['car_id'], ['car_id'],
                          ondelete='SET NULL')
    op.create_index('idx_sessions_car', 'sessions', ['car_id'])

    # ---- account pictures ----
    op.add_column('users', sa.Column('photo', sa.LargeBinary(), nullable=True))
    op.add_column('users', sa.Column('photo_updated_at', sa.DateTime(timezone=True), nullable=True))

    # ---- each driver's own detection settings (empty = config.yaml) ----
    op.add_column('drivers', sa.Column('detection_settings',
                                       postgresql.JSONB(astext_type=sa.Text()), nullable=True))


def downgrade() -> None:
    op.drop_column('drivers', 'detection_settings')
    op.drop_column('users', 'photo_updated_at')
    op.drop_column('users', 'photo')
    op.drop_index('idx_sessions_car', table_name='sessions')
    op.drop_constraint('sessions_car_id_fkey', 'sessions', type_='foreignkey')
    op.drop_column('sessions', 'car_id')
    op.drop_index('idx_car_assignments_driver', table_name='car_assignments')
    op.drop_table('car_assignments')
    op.drop_table('cars')
