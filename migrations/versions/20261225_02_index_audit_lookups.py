"""Index the two lookups of audit evidence: by request and by incident reference digest.

`GET /v1/audit-events` and the usage reads scanned all of audit_events for the few rows of one
request or one incident. The expressions are repeated in `sre_agent.persistence.models`, where the
queries take them from: PostgreSQL uses an expression index only for that same expression.

They are expression indexes and not a generated column, because adding a stored column rewrites the
table and stops its reads. CREATE INDEX holds a SHARE lock until this upgrade commits: reads go on,
audit writes wait. See 20261225_01 for why it is not CONCURRENTLY.
"""

from alembic import op

revision = "20261225_02"
down_revision = "20261225_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_audit_events_request ON audit_events ((correlation ->> 'request_id'))"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_incident ON audit_events "
        "(((correlation -> 'incident_ref') ->> 'digest')) "
        "WHERE ((correlation -> 'incident_ref') ->> 'digest') IS NOT NULL"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_audit_events_incident")
    op.execute("DROP INDEX ix_audit_events_request")
