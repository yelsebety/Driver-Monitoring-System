"""the driver's documents (driving licence, national ID) and who looked at them

Revision ID: e4a9c2b71d55
Revises: d8e3f1a25b70
Create Date: 2026-12-16
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = 'e4a9c2b71d55'
down_revision: Union[str, Sequence[str], None] = 'd8e3f1a25b70'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'driver_documents',
        sa.Column('document_id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('driver_id', sa.UUID(), nullable=False),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('number_encrypted', sa.LargeBinary(), nullable=False),
        sa.Column('number_masked', sa.String(length=40), nullable=False),
        sa.Column('expires_on', sa.Date(), nullable=True),
        sa.Column('photo_encrypted', sa.LargeBinary(), nullable=False),
        sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
        sa.Column('reject_reason', sa.Text(), nullable=True),
        sa.Column('uploaded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('reviewed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('reviewed_by', sa.UUID(), nullable=True),
        sa.CheckConstraint("kind IN ('licence', 'national_id')", name='valid_document_kind'),
        sa.CheckConstraint("status IN ('pending', 'approved', 'rejected')", name='valid_document_status'),
        sa.CheckConstraint("kind = 'national_id' OR expires_on IS NOT NULL", name='licence_has_expiry'),
        sa.ForeignKeyConstraint(['driver_id'], ['drivers.driver_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['reviewed_by'], ['users.user_id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('document_id'),
    )
    op.create_index('uq_driver_documents_driver_kind', 'driver_documents', ['driver_id', 'kind'], unique=True)

    op.create_table(
        'document_access_log',
        sa.Column('log_id', sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column('driver_id', sa.UUID(), nullable=True),
        sa.Column('kind', sa.String(length=20), nullable=False),
        sa.Column('action', sa.String(length=20), nullable=False),
        sa.Column('user_id', sa.UUID(), nullable=True),
        sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("action IN ('upload', 'view_number', 'view_photo', 'approve', 'reject')",
                           name='valid_document_action'),
        sa.ForeignKeyConstraint(['driver_id'], ['drivers.driver_id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['user_id'], ['users.user_id'], ondelete='SET NULL'),
        sa.PrimaryKeyConstraint('log_id'),
    )
    op.create_index('idx_document_access_at', 'document_access_log', ['at'])


def downgrade() -> None:
    op.drop_index('idx_document_access_at', table_name='document_access_log')
    op.drop_table('document_access_log')
    op.drop_index('uq_driver_documents_driver_kind', table_name='driver_documents')
    op.drop_table('driver_documents')
