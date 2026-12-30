from functools import partial
from typing import get_args

import sqlalchemy as sa
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy import CheckConstraint as CK
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, mapped_column
from sqlalchemy.sql import func
from sqlalchemy.sql import text as sql_text
from sqlalchemy.sql.schema import ForeignKeyConstraint, UniqueConstraint

from sre_agent.governance.resources import (
    CATALOG_SOURCE,
    CATALOG_STATUSES,
    CATALOG_VISIBILITIES,
    CatalogSource,
    ResourceType,
)

required = partial(mapped_column, nullable=False)


class Base(DeclarativeBase):
    pass


IncidentIdReference = sa.Table(
    "incidents", sa.MetaData(), sa.Column("incident_id", String(64)), schema="incident"
)


class PrincipalRow(Base):
    __tablename__ = "principals"
    __table_args__ = (
        CK("kind IN ('human','agent')", name="ck_principals_kind"),
        CK("status IN ('active','inactive')", name="ck_principals_status"),
        CK("updated_at >= created_at", name="ck_principals_lifecycle"),
    )
    principal_id = mapped_column(String(64), primary_key=True)
    kind = required(String(16))
    display_name = required(String(200))
    status = required(String(16))
    created_at = required(DateTime(timezone=True))
    updated_at = required(DateTime(timezone=True))


class CredentialRow(Base):
    __tablename__ = "credentials"
    __table_args__ = (
        CK("status IN ('active','revoked')", name="ck_credentials_status"),
        CK(
            "(status='active' AND revoked_at IS NULL) OR "
            "(status='revoked' AND revoked_at IS NOT NULL AND revoked_at >= created_at)",
            name="ck_credentials_lifecycle",
        ),
        CK("expires_at IS NULL OR expires_at > created_at", name="ck_credentials_expiry"),
        UniqueConstraint("prefix", name="uq_credentials_prefix"),
    )
    credential_id = mapped_column(String(64), primary_key=True)
    principal_id = required(String(64), ForeignKey("principals.principal_id"))
    prefix = required(String(16))
    key_hash = required(String(512))
    status = required(String(16))
    created_at = required(DateTime(timezone=True))
    expires_at = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at = mapped_column(DateTime(timezone=True), nullable=True)


def _among(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN (" + ",".join(f"'{value}'" for value in values) + ")"


def _owned_by_source() -> str:
    """Each resource type carries the catalog source that owns it; administrative rows none."""
    owners: dict[str | None, list[str]] = {}
    for resource_type in get_args(ResourceType):
        owners.setdefault(CATALOG_SOURCE.get(resource_type), []).append(resource_type)
    clauses = []
    for source, types in owners.items():
        if len(types) == 1:
            kind = f"resource_type='{types[0]}'"
        else:
            kind = _among("resource_type", tuple(types))
        owned = f"source='{source}'" if source else "source IS NULL"
        clauses.append(f"({kind} AND {owned})")
    return " OR ".join(clauses)


class ResourceRow(Base):
    __tablename__ = "resources"
    __table_args__ = (
        CK(
            _among("resource_type", get_args(ResourceType)),
            name="ck_resources_type",
        ),
        CK(
            _among("status", CATALOG_STATUSES),
            name="ck_resources_status",
        ),
        CK(
            "(resource_type='llm_model' AND model_alias_id IS NOT NULL AND alias IS NOT NULL "
            "AND concrete_model IS NOT NULL AND router='openrouter' "
            "AND inference_provider IS NOT NULL) OR (resource_type<>'llm_model' "
            "AND model_alias_id IS NULL AND alias IS NULL AND concrete_model IS NULL "
            "AND router IS NULL AND inference_provider IS NULL)",
            name="ck_resources_llm_assignment",
        ),
        CK(
            "(resource_type='administrative_control' AND owner_id IS NULL AND source IS NULL "
            "AND source_ref IS NULL AND display_name IS NULL AND visibility IS NULL "
            "AND description IS NULL AND tags IS NULL) OR "
            "(resource_type<>'administrative_control' AND owner_id IS NOT NULL "
            "AND source IS NOT NULL AND source_ref IS NOT NULL AND display_name IS NOT NULL "
            "AND visibility IS NOT NULL AND description IS NOT NULL)",
            name="ck_resources_catalog_projection",
        ),
        CK(
            "source IS NULL OR " + _among("source", get_args(CatalogSource)),
            name="ck_resources_catalog_source",
        ),
        CK(
            "visibility IS NULL OR " + _among("visibility", CATALOG_VISIBILITIES),
            name="ck_resources_catalog_visibility",
        ),
        CK(
            _owned_by_source(),
            name="ck_resources_catalog_owner",
        ),
        UniqueConstraint("model_alias_id", name="uq_resources_model_alias_id"),
        UniqueConstraint("alias", name="uq_resources_alias"),
    )
    resource_type = mapped_column(String(32), primary_key=True)
    resource_id = mapped_column(String(200), primary_key=True)
    status = required(String(16))
    # Optimistic-concurrency version for llm_model alias mutations. Every
    # alias PUT conditions its write on this value (expected_updated_at);
    # readers expose it so callers can mint a fresh token per attempt.
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    model_alias_id = mapped_column(String(64), nullable=True)
    alias = mapped_column(String(64), nullable=True)
    concrete_model = mapped_column(String(200), nullable=True)
    router = mapped_column(String(100), nullable=True)
    inference_provider = mapped_column(String(100), nullable=True)
    # Closed catalog projection owned by the subsystem owner of the RESOURCE.
    # Administrative control rows never carry catalog metadata; catalog rows
    # always carry owner/source/discoverability supplied by ADMIN in POST.
    owner_id = mapped_column(String(64), nullable=True)
    source = mapped_column(String(32), nullable=True)
    source_ref = mapped_column(String(200), nullable=True)
    display_name = mapped_column(String(200), nullable=True)
    visibility = mapped_column(String(16), nullable=True)
    description = mapped_column(String(500), nullable=True)
    tags = mapped_column(JSONB, nullable=True)


class MCPServerRow(Base):
    """Owner-authoritative MCP server identity; catalog rows are projections."""

    __tablename__ = "mcp_servers"
    __table_args__ = (
        CK("contract_version = '1.0.0'", name="ck_mcp_servers_contract_version"),
        CK("status IN ('registered','active','inactive')", name="ck_mcp_servers_status"),
        CK(_among("visibility", CATALOG_VISIBILITIES), name="ck_mcp_servers_visibility"),
        CK("updated_at >= created_at", name="ck_mcp_servers_lifecycle"),
    )
    server_id = mapped_column(String(64), primary_key=True)
    owner_id = required(String(64))
    contract_version = required(String(32))
    status = required(String(16))
    endpoint = required(String(500))
    display_name = required(String(200))
    visibility = required(String(16))
    description = required(String(500))
    tags = required(JSONB)
    created_at = required(DateTime(timezone=True))
    updated_at = required(DateTime(timezone=True))


class MCPToolRow(Base):
    """Owner-authoritative MCP tool identity linked to exactly one server."""

    __tablename__ = "mcp_tools"
    __table_args__ = (
        ForeignKeyConstraint(["server_id"], ["mcp_servers.server_id"]),
        CK("contract_version = '1.0.0'", name="ck_mcp_tools_contract_version"),
        CK("status IN ('registered','active','inactive')", name="ck_mcp_tools_status"),
        CK(_among("visibility", CATALOG_VISIBILITIES), name="ck_mcp_tools_visibility"),
        CK("updated_at >= created_at", name="ck_mcp_tools_lifecycle"),
        UniqueConstraint("server_id", "upstream_name", name="uq_mcp_tools_server_upstream"),
    )
    tool_id = mapped_column(String(64), primary_key=True)
    server_id = required(String(64))
    owner_id = required(String(64))
    contract_version = required(String(32))
    status = required(String(16))
    upstream_name = required(String(200))
    display_name = required(String(200))
    visibility = required(String(16))
    description = required(String(500))
    tags = required(JSONB)
    created_at = required(DateTime(timezone=True))
    updated_at = required(DateTime(timezone=True))


class SkillVersionRow(Base):
    """Owner-authoritative immutable instruction content for one Skill version."""

    __tablename__ = "skill_versions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_type", "resource_id"],
            ["resources.resource_type", "resources.resource_id"],
        ),
        CK("resource_type = 'skill'", name="ck_skill_versions_resource_type"),
        CK("resource_id = skill_id || '@' || version", name="ck_skill_versions_resource_id"),
        CK(
            "skill_id ~ '^[a-z][a-z0-9-]{2,62}[a-z0-9]$'",
            name="ck_skill_versions_skill_id",
        ),
        CK(
            "version ~ '^(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)\\.(0|[1-9][0-9]*)$'",
            name="ck_skill_versions_version",
        ),
        CK("content_sha256 ~ '^[0-9a-f]{64}$'", name="ck_skill_versions_hash"),
    )
    skill_id = mapped_column(String(64), primary_key=True)
    version = mapped_column(String(32), primary_key=True)
    resource_type = required(String(32))
    resource_id = required(String(200))
    owner_id = required(String(64))
    manifest = required(JSONB)
    content_sha256 = required(String(64))
    created_at = required(DateTime(timezone=True), server_default=func.now())


class BoKCollectionVersionRow(Base):
    """BoK-owner authority for one immutable corpus version."""

    __tablename__ = "bok_collection_versions"
    __table_args__ = (
        CK(
            "status IN ('indexing','ready','active','inactive','revoked')",
            name="ck_bok_versions_status",
        ),
        CK(_among("visibility", CATALOG_VISIBILITIES), name="ck_bok_versions_visibility"),
        CK("updated_at >= created_at", name="ck_bok_versions_lifecycle"),
        CK(
            "origin ~ '^[a-z][a-z0-9-]{1,31}(:[A-Za-z0-9._-]{1,64})?$'",
            name="ck_bok_versions_origin",
        ),
        CK("(published_by IS NULL) = (origin IS NULL)", name="ck_bok_versions_provenance"),
    )
    collection_id = mapped_column(String(100), primary_key=True)
    version = mapped_column(String(64), primary_key=True)
    owner_id = required(String(64))
    status = required(String(16))
    manifest_sha256 = required(String(64))
    display_name = required(String(200))
    description = required(String(500))
    visibility = required(String(16))
    created_at = required(DateTime(timezone=True))
    updated_at = required(DateTime(timezone=True))
    # The human who published it and the caller it came through; empty for seeded versions.
    published_by = mapped_column(String(64), nullable=True)
    origin = mapped_column(String(97), nullable=True)


class BoKDocumentRow(Base):
    """Document content owned by a specific BoK collection version."""

    __tablename__ = "bok_documents"
    __table_args__ = (
        ForeignKeyConstraint(
            ["collection_id", "version"],
            ["bok_collection_versions.collection_id", "bok_collection_versions.version"],
            name="fk_bok_documents_collection_version",
            ondelete="CASCADE",
        ),
    )
    collection_id = mapped_column(String(100), primary_key=True)
    version = mapped_column(String(64), primary_key=True)
    document_id = mapped_column(String(100), primary_key=True)
    title = required(String(300))
    source_ref = required(String(500))
    content_sha256 = required(String(64))


class BoKSectionChunkRow(Base):
    """Immutable chunk body with document/section provenance."""

    __tablename__ = "bok_section_chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["collection_id", "version", "document_id"],
            ["bok_documents.collection_id", "bok_documents.version", "bok_documents.document_id"],
            name="fk_bok_chunks_document_version",
            ondelete="CASCADE",
        ),
        CK("chunk_index >= 0", name="ck_bok_chunks_index"),
        Index(
            "ix_bok_section_chunks_english_fts",
            sql_text("to_tsvector('english', content)"),
            postgresql_using="gin",
        ),
    )
    collection_id = mapped_column(String(100), primary_key=True)
    version = mapped_column(String(64), primary_key=True)
    document_id = mapped_column(String(100), primary_key=True)
    section_id = mapped_column(String(100), primary_key=True)
    chunk_index = mapped_column(Integer, primary_key=True)
    content = required(Text())


class GrantRow(Base):
    __tablename__ = "grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["resource_type", "resource_id"],
            ["resources.resource_type", "resources.resource_id"],
        ),
        CK("effect='allow'", name="ck_grants_effect"),
        CK("status IN ('active','revoked')", name="ck_grants_status"),
        sa.Index(
            "uq_grants_active_direct",
            "principal_id",
            "action",
            "resource_type",
            "resource_id",
            unique=True,
            postgresql_where=sa.text("status = 'active'"),
        ),
    )
    grant_id = mapped_column(String(64), primary_key=True)
    principal_id = required(String(64), ForeignKey("principals.principal_id"))
    action = required(String(64))
    resource_type = required(String(32))
    resource_id = required(String(200))
    effect = required(String(16))
    status = required(String(16))
    created_at = required(DateTime(timezone=True))


class IdempotencyRecordRow(Base):
    """Scoped request binding: replay on same hash, conflict on different hash."""

    __tablename__ = "idempotency_records"
    __table_args__ = (
        CK("method IN ('POST','PUT')", name="ck_idempotency_method"),
        CK(
            "binding IN ('at_least_24h','principal_lifetime')",
            name="ck_idempotency_binding",
        ),
        CK("transition_count = 1", name="ck_idempotency_transitions"),
    )
    scope = mapped_column(String(320), primary_key=True)
    key_digest = mapped_column(String(64), primary_key=True)
    payload_sha256 = required(String(64))
    principal_id = required(String(64))
    method = required(String(16))
    canonical_path = required(String(200))
    binding = required(String(32))
    outcome = required(JSONB)
    created_at = required(DateTime(timezone=True))
    expires_at = mapped_column(DateTime(timezone=True), nullable=True)
    transition_count = required(Integer)


class ConsumptionLimitPolicyRow(Base):
    """Versioned singleton policy for incident and workspace consumption limits."""

    __tablename__ = "consumption_limit_policies"
    __table_args__ = (
        CK("policy_id = 1", name="ck_consumption_policy_singleton"),
        CK("version >= 0", name="ck_consumption_policy_version"),
        CK(
            "incident_token_limit IS NULL OR incident_token_limit >= 0",
            name="ck_consumption_policy_incident_limit",
        ),
        CK(
            "monthly_usd_limit IS NULL OR monthly_usd_limit >= 0",
            name="ck_consumption_policy_monthly_limit",
        ),
    )
    policy_id = mapped_column(Integer, primary_key=True)
    version = required(BigInteger)
    incident_token_limit = mapped_column(BigInteger, nullable=True)
    monthly_usd_limit = mapped_column(Numeric(32, 12), nullable=True)
    updated_at = required(DateTime(timezone=True))


class ConsumptionReservationRow(Base):
    """Metadata-only exposure retained for admission and later settlement."""

    __tablename__ = "consumption_reservations"
    __table_args__ = (
        CK("policy_version >= 0", name="ck_consumption_reservation_version"),
        CK("length(model) > 0", name="ck_consumption_reservation_model"),
        CK("length(provider) > 0", name="ck_consumption_reservation_provider"),
        CK(
            "period_start = date_trunc('month', period_start AT TIME ZONE 'UTC') "
            "AT TIME ZONE 'UTC'",
            name="ck_consumption_reservation_period_utc_month",
        ),
        CK(
            "token_exposure IS NULL OR token_exposure >= 0",
            name="ck_consumption_reservation_tokens",
        ),
        CK(
            "usd_exposure IS NULL OR usd_exposure >= 0",
            name="ck_consumption_reservation_usd",
        ),
        CK(
            "settled_tokens IS NULL OR settled_tokens >= 0",
            name="ck_consumption_reservation_settled_tokens",
        ),
        CK(
            "settled_usd_cost IS NULL OR settled_usd_cost >= 0",
            name="ck_consumption_reservation_settled_usd",
        ),
        CK("state IN ('reserved','settled','released')", name="ck_consumption_reservation_state"),
        ForeignKeyConstraint(
            ["incident_id"],
            [IncidentIdReference.c.incident_id],
            name="fk_consumption_reservation_incident",
        ),
        sa.Index("ix_consumption_reservations_period_incident", "period_start", "incident_id"),
        sa.Index(
            "ix_consumption_reservations_period_workspace",
            "period_start",
            postgresql_where=sa.text("incident_id IS NULL"),
        ),
    )
    reservation_id = mapped_column(String(64), primary_key=True)
    incident_id = mapped_column(String(64), nullable=True)
    period_start = required(DateTime(timezone=True))
    policy_version = required(BigInteger)
    model = required(String(200))
    provider = required(String(100))
    token_exposure = mapped_column(BigInteger, nullable=True)
    usd_exposure = mapped_column(Numeric(56, 36), nullable=True)
    settled_tokens = mapped_column(BigInteger, nullable=True)
    settled_usd_cost = mapped_column(Numeric(56, 36), nullable=True)
    state = required(String(16))
    created_at = required(DateTime(timezone=True))


# What the audit lookups filter on, as the SQL text of their expression indexes. Queries use this
# text through `literal_column`: with the JSON keys as bind parameters, or spelled as a subscript
# the way SQLAlchemy does, PostgreSQL would not match the index and would scan the table.
AUDIT_REQUEST_ID = "(correlation ->> 'request_id')"
AUDIT_INCIDENT_DIGEST = "((correlation -> 'incident_ref') ->> 'digest')"


class AuditEventRow(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        CK(
            "operation IN ('audit.accept','audit.export','audit.project','audit.redact',"
            "'credentials.authenticate','responses.create','principals.create',"
            "'mcp.discovery','mcp.invoke','usage.read',"
            "'principals.get','principals.list','principals.status.replace',"
            "'credentials.issue','credentials.list','credentials.revoke','credentials.rotate',"
            "'grants.create','grants.list','grants.revoke',"
            "'aliases.create','aliases.list','aliases.get',"
            "'aliases.assignment.replace','aliases.status.replace','catalog.create',"
            "'catalog.list','catalog.read','bok.search','bok.read','consumption_limits.get','consumption_limits.replace',"
            "'mitigation.execute')",
            name="ck_audit_events_operation",
        ),
        CK(
            "action IN ('authenticate','export','invoke','persist','read_metadata','redact',"
            "'admin.read','admin.write')",
            name="ck_audit_events_action",
        ),
        CK(
            "stage IN ('validation','authentication','authorization','routing','upstream',"
            "'response','audit')",
            name="ck_audit_events_stage",
        ),
        CK("outcome IN ('success','denied','error')", name="ck_audit_events_outcome"),
        CK(
            "reason_code IS NULL OR reason_code IN ('audit_unavailable','authentication_failed',"
            "'contract_validation_failed','grant_matched','no_matching_grant','redaction_failed',"
            "'redaction_uncertain','routing_unavailable','upstream_failed','upstream_invalid',"
            "'upstream_unavailable','resource_not_found','status_conflict',"
            "'incident_limit_exceeded','monthly_limit_exceeded',"
            "'consumption_bounds_unavailable','policy_unavailable',"
            "'index_unavailable','storage_unavailable')",
            name="ck_audit_events_reason_code",
        ),
        CK(
            "authorization_denial_cause IS NULL OR (authorization_denial_cause IN "
            "('principal_inactive','resource_missing','resource_inactive','grant_not_applicable') "
            "AND stage='authorization' AND outcome='denied' "
            "AND reason_code='no_matching_grant' AND (response_status=403 OR "
            "(response_status=404 AND action='admin.read' AND "
            "COALESCE(resource ->> 'resource_type'='administrative_control',false)))",
            name="ck_audit_events_authorization_denial_cause",
        ),
        CK("response_status BETWEEN 100 AND 599", name="ck_audit_events_response"),
        CK("latency_ms >= 0", name="ck_audit_events_latency"),
        CK(
            "content_state IN ('absent','redacted','redaction_failed')",
            name="ck_audit_events_content_state",
        ),
        CK(
            "authoritative_acceptance IN ('accepted','rejected')", name="ck_audit_events_acceptance"
        ),
        CK("ordinary_result IN ('released','suppressed')", name="ck_audit_events_result"),
        CK(
            "exporter_result IN ('not_attempted','succeeded','failed')",
            name="ck_audit_events_exporter",
        ),
        sa.Index(
            "ix_audit_events_mitigation_execute",
            sa.text("occurred_at DESC"),
            postgresql_where=sa.text("operation = 'mitigation.execute'"),
        ),
        sa.Index("ix_audit_events_request", sa.text(AUDIT_REQUEST_ID)),
        sa.Index(
            "ix_audit_events_incident",
            sa.text(AUDIT_INCIDENT_DIGEST),
            postgresql_where=sa.text(f"{AUDIT_INCIDENT_DIGEST} IS NOT NULL"),
        ),
    )
    event_id = mapped_column(String(40), primary_key=True)
    occurred_at = required(DateTime(timezone=True))
    operation = required(String(32))
    action = required(String(32))
    stage = required(String(32))
    outcome = required(String(16))
    reason_code = mapped_column(String(64), nullable=True)
    authorization_denial_cause = mapped_column(String(32), nullable=True)
    response_status = required(Integer)
    retryable = required(Boolean)
    latency_ms = required(Integer)
    correlation = required(JSONB)
    identity = mapped_column(JSONB, nullable=True)
    resource = mapped_column(JSONB, nullable=True)
    model_alias_ref = mapped_column(JSONB, nullable=True)
    policy_decision = mapped_column(JSONB, nullable=True)
    routing = mapped_column(JSONB, nullable=True)
    consumption = mapped_column(JSONB, nullable=True)
    untrusted_input = mapped_column(JSONB, nullable=True)
    redaction = required(JSONB)
    content_state = required(String(32))
    redacted_content = mapped_column(JSONB, nullable=True)
    authoritative_acceptance = required(String(16))
    ordinary_result = required(String(16))
    exporter_result = required(String(16))
    correction_of_event_id = mapped_column(String(40), nullable=True)


class RequestAttributionRow(Base):
    """Separate immutable request-routing evidence, linked to its response audit."""

    __tablename__ = "request_attributions"
    __table_args__ = (
        ForeignKeyConstraint(["audit_event_id"], ["audit_events.event_id"]),
        CK(
            "request_id ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'",
            name="ck_request_attributions_request_id",
        ),
        CK(
            "requested_alias ~ '^[a-z][a-z0-9-]{1,62}[a-z0-9]$'",
            name="ck_request_attributions_alias",
        ),
        CK(
            "requested_model ~ '^[A-Za-z0-9._-]+/[A-Za-z0-9._:-]+$'",
            name="ck_request_attributions_requested_model",
        ),
        CK(
            "requested_provider ~ '^[a-z][a-z0-9._-]{0,63}$'",
            name="ck_request_attributions_requested_provider",
        ),
        CK("requested_router ~ '[^[:space:]]'", name="ck_request_attributions_router"),
        CK(
            "credited_model IS NULL OR credited_model ~ '^[A-Za-z0-9._-]+/[A-Za-z0-9._:-]+$'",
            name="ck_request_attributions_credited_model",
        ),
        CK(
            "credited_provider IS NULL OR credited_provider ~ '^[a-z][a-z0-9._-]{0,63}$'",
            name="ck_request_attributions_credited_provider",
        ),
        UniqueConstraint("audit_event_id", name="uq_request_attributions_audit_event"),
    )
    request_id = mapped_column(String(36), primary_key=True)
    audit_event_id = required(String(40))
    requested_alias = required(String(64))
    requested_model = required(String(200))
    requested_provider = required(String(64))
    requested_router = required(String(64))
    credited_model = mapped_column(String(200), nullable=True)
    credited_provider = mapped_column(String(64), nullable=True)
    created_at = required(DateTime(timezone=True), server_default=func.now())


class AlertTriageRow(Base):
    __tablename__ = "alert_triage"
    __table_args__ = (
        CK(
            "status IN ('open','dismissed','linked','declared')",
            name="ck_alert_triage_status",
        ),
        CK(
            "severity IS NULL OR severity IN ('sev1','sev2','sev3','sev4')",
            name="ck_alert_triage_severity",
        ),
        CK(
            "(status='linked' AND incident_id IS NOT NULL) OR "
            "(status='declared' AND incident_id IS NOT NULL) OR "
            "(status IN ('open','dismissed') AND incident_id IS NULL)",
            name="ck_alert_triage_linkage",
        ),
        CK(
            "(status='declared' AND severity IS NOT NULL) OR status <> 'declared'",
            name="ck_alert_triage_declare_severity",
        ),
        CK(
            "decision_origin IN ('manual','external_automatic','unknown')",
            name="ck_alert_triage_decision_origin",
        ),
        CK(
            "(decision_origin = 'external_automatic' AND responsible_system IS NOT NULL "
            "AND responsible_system ~ '[^[:space:]]') OR "
            "(decision_origin IN ('manual','unknown') AND responsible_system IS NULL)",
            name="ck_alert_triage_provenance_pair",
        ),
    )
    alert_id = mapped_column(String(64), primary_key=True)
    status = required(String(16))
    incident_id = mapped_column(String(64), nullable=True)
    expected_version = required(Integer)
    reason = mapped_column(String(1000), nullable=True)
    severity = mapped_column(String(8), nullable=True)
    actor = required(String(64))
    decided_at = required(DateTime(timezone=True))
    decision_origin = required(String(32), server_default=sql_text("'unknown'"))
    responsible_system = mapped_column(String(64), nullable=True)
