"""Link a consumption reservation to the request that reserved it.

CA6 of #334. Settled consumption is billed once in `audit_events` and once in
`consumption_reservations.settled_usd_cost`. The monthly budget reads both, so
without a link it cannot tell a settled reservation that is already counted in
the audit total from one whose audit event never landed. The column is nullable
so existing rows stay valid and are treated as unlinked, which keeps charging
them rather than silently forgiving the spend.
"""

import sqlalchemy as sa
from alembic import op

revision = "20261002_01"
down_revision = "20260929_18"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "consumption_reservations",
        sa.Column("request_id", sa.String(64), nullable=True),
    )
    op.create_check_constraint(
        "ck_consumption_reservation_request_id",
        "consumption_reservations",
        "request_id IS NULL OR length(request_id) > 0",
    )
    op.create_index(
        "ix_consumption_reservations_request_id",
        "consumption_reservations",
        ["request_id"],
        postgresql_where=sa.text("request_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_consumption_reservations_request_id",
        table_name="consumption_reservations",
    )
    op.drop_constraint(
        "ck_consumption_reservation_request_id",
        "consumption_reservations",
        type_="check",
    )
    op.drop_column("consumption_reservations", "request_id")
