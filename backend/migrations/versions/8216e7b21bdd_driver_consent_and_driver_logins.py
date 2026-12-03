"""driver consent and driver logins

- drivers.face_consent_at: when the driver agreed to face data storage
- users.driver_id: links a login to a driver profile (role 'driver')
- users.role may now also be 'driver'; a driver login must have a driver_id,
  admins and observers must not

Written by hand: autogenerate does not detect check constraints.

Revision ID: 8216e7b21bdd
Revises: cf784c201632
Create Date: 2026-12-03 14:33:12.437832

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8216e7b21bdd'
down_revision: Union[str, Sequence[str], None] = 'cf784c201632'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'drivers',
        sa.Column('face_consent_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        'users',
        sa.Column('driver_id', sa.UUID(), nullable=True),
    )
    op.create_unique_constraint('users_driver_id_key', 'users', ['driver_id'])
    op.create_foreign_key(
        'users_driver_id_fkey', 'users', 'drivers',
        ['driver_id'], ['driver_id'], ondelete='RESTRICT',
    )
    # The old role check may have a different name in Neon (or not exist),
    # so drop every check constraint on users that mentions the role column.
    op.execute("""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN
                SELECT conname FROM pg_constraint
                WHERE conrelid = 'users'::regclass AND contype = 'c'
                  AND pg_get_constraintdef(oid) ILIKE '%role%'
            LOOP
                EXECUTE format('ALTER TABLE users DROP CONSTRAINT %I', c.conname);
            END LOOP;
        END $$;
    """)
    op.create_check_constraint(
        'valid_user_role', 'users',
        "role IN ('admin', 'observer', 'driver')",
    )
    op.create_check_constraint(
        'valid_user_driver_link', 'users',
        "(role = 'driver' AND driver_id IS NOT NULL) OR "
        "(role <> 'driver' AND driver_id IS NULL)",
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM users WHERE role = 'driver'")
    op.drop_constraint('valid_user_driver_link', 'users', type_='check')
    op.drop_constraint('valid_user_role', 'users', type_='check')
    op.create_check_constraint(
        'valid_user_role', 'users',
        "role IN ('admin', 'observer')",
    )
    op.drop_constraint('users_driver_id_fkey', 'users', type_='foreignkey')
    op.drop_constraint('users_driver_id_key', 'users', type_='unique')
    op.drop_column('users', 'driver_id')
    op.drop_column('drivers', 'face_consent_at')