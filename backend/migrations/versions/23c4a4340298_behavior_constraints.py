
"""Add behavior event constraints and session index."""

from typing import Sequence, Union

from alembic import op


# revision identifiers
revision: str = "23c4a4340298"
down_revision: Union[str, Sequence[str], None] = "54d006557e97"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Restrict behavior labels to those produced by the classifier.
    op.create_check_constraint(
        "valid_behavior_label",
        "behavior_events",
        "behavior IN ('Normal', 'Drowsy', 'Distracted', "
        "'Using Phone', 'Eating', 'Drinking')",
    )

    # Confidence may be NULL, otherwise it must be between 0 and 1.
    op.create_check_constraint(
        "valid_behavior_confidence",
        "behavior_events",
        "confidence IS NULL OR confidence BETWEEN 0 AND 1",
    )

    # Index for retrieving a driver's sessions chronologically.
    op.create_index(
        "idx_sessions_driver_started",
        "sessions",
        ["driver_id", "started_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "idx_sessions_driver_started",
        table_name="sessions",
    )

    op.drop_constraint(
        "valid_behavior_confidence",
        "behavior_events",
        type_="check",
    )

    op.drop_constraint(
        "valid_behavior_label",
        "behavior_events",
        type_="check",
    )
