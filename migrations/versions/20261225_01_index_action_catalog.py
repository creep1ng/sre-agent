"""Index what the action catalog reads on every poll: executed mitigations and a run's decisions.

`GET /v1/action-catalog` scanned the whole of audit_events for its few `mitigation.execute` rows,
and incident.decisions once per attempt. The decisions index also serves the dispatch-receipt
trigger (`enqueue_dispatch_chat_messages`) and the chat's decision message, which look a run up too.

CREATE INDEX holds a SHARE lock until this upgrade commits: reads go on, writes to the two tables
wait. It is not CONCURRENTLY because that cannot run inside the one transaction migrations/env.py
keeps for the whole upgrade. audit_events, the large table, is locked last.
"""

from alembic import op

revision = "20261225_01"
down_revision = "20261103_01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX ix_incident_decisions_run_decided ON incident.decisions (run_id, decided_at)"
    )
    op.execute(
        "CREATE INDEX ix_audit_events_mitigation_execute ON audit_events (occurred_at DESC) "
        "WHERE operation = 'mitigation.execute'"
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_audit_events_mitigation_execute")
    op.execute("DROP INDEX incident.ix_incident_decisions_run_decided")
