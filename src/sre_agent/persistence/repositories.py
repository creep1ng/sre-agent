"""Narrow async persistence ports for governance reads and audit appends."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import ColumnElement, Text, literal, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from sre_agent.governance.authorization import ResourceAuthorizationFact
from sre_agent.governance.dto import (
    AuditEvent,
    CredentialReference,
    Grant,
    MCPServer,
    MCPTool,
    ModelAlias,
    Principal,
    PrincipalContext,
    Resource,
    ResourceCatalogEntry,
    SkillManifest,
    SkillVersionRecord,
)
from sre_agent.governance.resources import CATALOG_TYPES
from sre_agent.persistence.api_keys import (
    VERIFIED_KEYS,
    api_key_prefix,
    candidate_prefixes,
    generate_api_key,
    hash_api_key,
    off_loop,
    verify_api_key,
)
from sre_agent.persistence.models import (
    AUDIT_INCIDENT_DIGEST,
    AUDIT_REQUEST_ID,
    AuditEventRow,
    CredentialRow,
    GrantRow,
    IdempotencyRecordRow,
    MCPServerRow,
    MCPToolRow,
    PrincipalRow,
    ResourceRow,
    SkillVersionRow,
)
from sre_agent.persistence.projections import (
    project_audit_event,
    project_catalog_entry,
    project_credential,
    project_grant,
    project_mcp_server,
    project_mcp_tool,
    project_model_alias,
    project_principal,
    project_resource,
)


class PrincipalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, principal_id: str) -> Principal | None:
        row = await self._session.get(PrincipalRow, principal_id)
        return project_principal(row) if row is not None else None

    async def create(
        self,
        principal_id: str,
        kind: str,
        display_name: str,
        *,
        now: datetime | None = None,
    ) -> Principal:
        issued_at = now or datetime.now(UTC)
        row = PrincipalRow(
            principal_id=principal_id,
            kind=kind,
            display_name=display_name,
            status="active",
            created_at=issued_at,
            updated_at=issued_at,
        )
        self._session.add(row)
        await self._session.flush()
        return project_principal(row)

    async def list(self, *, limit: int) -> tuple[list[Principal], bool]:
        rows = (
            await self._session.scalars(
                select(PrincipalRow)
                .order_by(PrincipalRow.created_at.asc(), PrincipalRow.principal_id.asc())
                .limit(limit + 1)
            )
        ).all()
        truncated = len(rows) > limit
        return [project_principal(row) for row in rows[:limit]], truncated

    async def replace_status(
        self,
        principal_id: str,
        status: str,
        *,
        expected_updated_at: datetime,
        now: datetime | None = None,
    ) -> Principal | None:
        """Deterministic status replace guarded by optimistic concurrency.

        Returns ``None`` when the principal is absent; raises ``StaleWriteError``
        when ``expected_updated_at`` no longer matches the stored row.
        """
        replacement_at = now or datetime.now(UTC)
        result = await self._session.execute(
            update(PrincipalRow)
            .where(
                PrincipalRow.principal_id == principal_id,
                PrincipalRow.updated_at == expected_updated_at,
            )
            .values(status=status, updated_at=replacement_at)
            .returning(PrincipalRow)
        )
        row = result.scalar_one_or_none()
        if row is not None:
            return project_principal(row)

        exists = await self._session.scalar(
            select(PrincipalRow.principal_id).where(PrincipalRow.principal_id == principal_id)
        )
        if exists is None:
            return None
        raise StaleWriteError(principal_id)


class StaleWriteError(RuntimeError):
    """An optimistic-concurrency guard rejected a stale status replace."""

    def __init__(self, principal_id: str) -> None:
        super().__init__(f"status_conflict: {principal_id}")
        self.principal_id = principal_id


@dataclass(frozen=True, slots=True)
class IssuedAPIKey:
    credential: CredentialReference
    key: str = field(repr=False)
    replaced_credential_id: None = None
    secret_revealed: bool = True


def _context(
    credential: CredentialRow, principal: PrincipalRow, authenticated_at: datetime
) -> PrincipalContext:
    return PrincipalContext(
        principal=project_principal(principal),
        credential_id=credential.credential_id,
        authenticated_at=authenticated_at,
    )


class CredentialRepository:
    ISSUANCE_ATTEMPTS = 5

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, credential_id: str) -> CredentialReference | None:
        row = await self._session.get(CredentialRow, credential_id)
        return project_credential(row) if row is not None else None

    async def issue(
        self,
        principal_id: str,
        *,
        expires_at: datetime | None = None,
        now: datetime | None = None,
    ) -> IssuedAPIKey:
        issued_at = now or datetime.now(UTC)
        for _attempt in range(self.ISSUANCE_ATTEMPTS):
            key = generate_api_key()
            row = CredentialRow(
                credential_id=f"credential-{uuid4().hex}",
                principal_id=principal_id,
                prefix=api_key_prefix(key),
                key_hash=await off_loop(hash_api_key, key),
                status="active",
                created_at=issued_at,
                expires_at=expires_at,
                revoked_at=None,
            )
            try:
                async with self._session.begin_nested():
                    self._session.add(row)
                    await self._session.flush()
            except IntegrityError as error:
                constraint = getattr(getattr(error.orig, "diag", None), "constraint_name", None)
                if constraint == "uq_credentials_prefix":
                    continue
                raise
            return IssuedAPIKey(credential=project_credential(row), key=key)
        raise RuntimeError("credential issuance exhausted after prefix collisions")

    async def authenticate(
        self, key: str, *, now: datetime | None = None
    ) -> PrincipalContext | None:
        context = await self.resolve_authorization_context(key, now=now)
        if context is None or context.principal.status != "active":
            return None
        return context

    async def resolve_authorization_context(
        self, key: str, *, now: datetime | None = None
    ) -> PrincipalContext | None:
        """Resolve a valid credential while preserving Principal status for authorization.

        A key this process has verified before is accepted on the rows just read. Any other key is
        verified in a thread, and under load the request waits for one. It holds no connection
        meanwhile (unless the caller opened the transaction), and the rows are read again before
        the key is accepted, so a revocation, rotation, expiry or inactivation committed during
        the wait applies to it.
        """
        authenticated_at = now or datetime.now(UTC)
        release = not self._session.in_transaction()
        rows = await self._usable(now, CredentialRow.prefix.in_(candidate_prefixes(key)))
        for credential, principal in rows:
            if VERIFIED_KEYS.matches(credential.credential_id, credential.key_hash, key):
                return _context(credential, principal, authenticated_at)
        stored = [(credential.credential_id, credential.key_hash) for credential, _ in rows]
        if release:
            await self._session.commit()
        for credential_id, key_hash in stored:
            if await off_loop(verify_api_key, key, key_hash):
                for credential, principal in await self._usable(
                    now, CredentialRow.credential_id == credential_id
                ):
                    VERIFIED_KEYS.remember(credential_id, key_hash, key)
                    return _context(credential, principal, authenticated_at)
        return None

    async def _usable(
        self, now: datetime | None, condition: ColumnElement[bool]
    ) -> list[tuple[CredentialRow, PrincipalRow]]:
        """The active, unexpired credentials that match, as they are stored at this moment."""
        rows = await self._session.execute(
            select(CredentialRow, PrincipalRow)
            .join(PrincipalRow, PrincipalRow.principal_id == CredentialRow.principal_id)
            .where(condition)
            .execution_options(populate_existing=True)
        )
        at = now or datetime.now(UTC)
        return [
            (credential, principal)
            for credential, principal in rows
            if credential.status == "active"
            and (credential.expires_at is None or credential.expires_at > at)
        ]

    async def revoke(
        self, credential_id: str, *, now: datetime | None = None
    ) -> CredentialReference | None:
        revoked_at = now or datetime.now(UTC)
        await self._session.execute(
            update(CredentialRow)
            .where(
                CredentialRow.credential_id == credential_id,
                CredentialRow.status == "active",
            )
            .values(status="revoked", revoked_at=revoked_at)
        )
        row = await self._session.get(CredentialRow, credential_id)
        return project_credential(row) if row is not None else None

    async def list_for_principal(
        self, principal_id: str, *, limit: int
    ) -> tuple[list[CredentialReference], bool]:
        """Metadata-only credential list ordered by (created_at, id) descending."""
        rows = (
            await self._session.scalars(
                select(CredentialRow)
                .where(CredentialRow.principal_id == principal_id)
                .order_by(CredentialRow.created_at.desc(), CredentialRow.credential_id.desc())
                .limit(limit + 1)
            )
        ).all()
        truncated = len(rows) > limit
        return [project_credential(row) for row in rows[:limit]], truncated

    async def rotate(
        self,
        credential_id: str,
        *,
        expires_at: datetime | None = None,
        now: datetime | None = None,
    ) -> IssuedAPIKey | None:
        """Atomically revoke one active credential and issue its replacement.

        Returns ``None`` when the credential is absent; revocation converges
        (a revoked row stays revoked). Any issuance failure rolls the whole
        transaction back, leaving the old credential active.
        """
        row = await self._session.scalar(
            select(CredentialRow)
            .where(CredentialRow.credential_id == credential_id)
            .with_for_update()
        )
        if row is None:
            return None
        revoked_at = now or datetime.now(UTC)
        if row.status != "active" or (row.expires_at is not None and row.expires_at <= revoked_at):
            return None
        row.status = "revoked"
        row.revoked_at = revoked_at
        await self._session.flush()
        issued = await self.issue(row.principal_id, expires_at=expires_at, now=revoked_at)
        return IssuedAPIKey(
            credential=issued.credential,
            key=issued.key,
            replaced_credential_id=row.credential_id,  # type: ignore[typeddict-item]
            secret_revealed=True,
        )


@dataclass(frozen=True, slots=True)
class IdempotencyOutcome:
    response_status: int
    resource_id: str
    replayed: bool
    response_payload: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class IdempotencyBinding:
    outcome: IdempotencyOutcome
    replayed: bool


class GrantConflictError(RuntimeError):
    """A new grant repeats an existing one: its `grant_id` (active or revoked), or the active
    grant with the same principal, action and resource; None when the database did not say."""

    REPEATS = {"grants_pkey": "grant_id", "uq_grants_active_direct": "active_grant"}

    def __init__(self, repeats: str | None) -> None:
        super().__init__(repeats or "grant")
        self.repeats = repeats


class IdempotencyConflictError(RuntimeError):
    """The retained key binding conflicts with the request payload hash."""

    def __init__(self, scope: str) -> None:
        super().__init__(f"idempotency_conflict: {scope}")
        self.scope = scope


class IdempotencyRepository:
    """Scoped request bindings: same hash replays, other hash conflicts."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def claim_or_replay(
        self,
        *,
        scope: str,
        key_digest: str,
        payload_sha256: str,
        principal_id: str,
        method: str,
        canonical_path: str,
        binding: str,
        outcome: IdempotencyOutcome,
        now: datetime | None = None,
        expires_at: datetime | None = None,
    ) -> IdempotencyBinding:
        created_at = now or datetime.now(UTC)
        if binding == "at_least_24h":
            minimum_expiry = created_at + timedelta(hours=24)
            retained_until = max(expires_at or minimum_expiry, minimum_expiry)
        elif binding == "principal_lifetime":
            retained_until = None
        else:
            raise ValueError(f"unsupported idempotency binding: {binding}")
        row = await self._session.get(IdempotencyRecordRow, (scope, key_digest))
        if row is not None and row.expires_at is not None and row.expires_at <= created_at:
            await self._session.delete(row)
            await self._session.flush()
            row = None
        if row is None:
            claim = (
                postgres_insert(IdempotencyRecordRow)
                .values(
                    scope=scope,
                    key_digest=key_digest,
                    payload_sha256=payload_sha256,
                    principal_id=principal_id,
                    method=method,
                    canonical_path=canonical_path,
                    binding=binding,
                    outcome={
                        "response_status": outcome.response_status,
                        "resource_id": outcome.resource_id,
                        "replayed": False,
                        "response_payload": outcome.response_payload,
                    },
                    created_at=created_at,
                    expires_at=retained_until,
                    transition_count=1,
                )
                .on_conflict_do_nothing(index_elements=("scope", "key_digest"))
                .returning(IdempotencyRecordRow.scope)
            )
            inserted = await self._session.scalar(claim)
            if inserted is not None:
                return IdempotencyBinding(outcome=outcome, replayed=False)
            row = await self._session.get(IdempotencyRecordRow, (scope, key_digest))
            if row is None:
                raise RuntimeError("idempotency claim was not retained")
        if row.principal_id != principal_id or row.payload_sha256 != payload_sha256:
            raise IdempotencyConflictError(scope)
        stored = row.outcome
        return IdempotencyBinding(
            outcome=IdempotencyOutcome(
                response_status=stored["response_status"],
                resource_id=stored["resource_id"],
                replayed=True,
                response_payload=dict(stored.get("response_payload", {})),
            ),
            replayed=True,
        )

    async def peek(
        self,
        *,
        scope: str,
        key_digest: str,
        payload_sha256: str,
        now: datetime | None = None,
    ) -> IdempotencyBinding | None:
        """Read-only replay check: same hash replays, other hash conflicts.

        Returns None when no unexpired binding exists, without creating one,
        so genuinely-new requests can still be validated before any claim.
        Expired rows are treated as absent; claim_or_replay reaps them.
        """
        created_at = now or datetime.now(UTC)
        row = await self._session.get(IdempotencyRecordRow, (scope, key_digest))
        if row is None:
            return None
        if row.expires_at is not None and row.expires_at <= created_at:
            return None
        if row.payload_sha256 != payload_sha256:
            raise IdempotencyConflictError(scope)
        stored = row.outcome
        return IdempotencyBinding(
            outcome=IdempotencyOutcome(
                response_status=stored["response_status"],
                resource_id=stored["resource_id"],
                replayed=True,
                response_payload=dict(stored.get("response_payload", {})),
            ),
            replayed=True,
        )

    async def set_response_payload(
        self,
        *,
        scope: str,
        key_digest: str,
        response_payload: dict[str, object],
    ) -> None:
        """Persist secret-free replay metadata after a successful transition."""
        row = await self._session.get(IdempotencyRecordRow, (scope, key_digest))
        if row is None:
            raise LookupError("idempotency binding is absent")
        row.outcome = {**row.outcome, "response_payload": response_payload}
        await self._session.flush()


class ResourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def authorization_view(
        self, resource_type: str, resource_id: str
    ) -> ResourceAuthorizationFact | None:
        row = (
            await self._session.execute(
                select(
                    ResourceRow.resource_type,
                    ResourceRow.resource_id,
                    ResourceRow.status,
                ).where(
                    ResourceRow.resource_type == resource_type,
                    ResourceRow.resource_id == resource_id,
                )
            )
        ).one_or_none()
        if row is None:
            return None
        return ResourceAuthorizationFact(*row)

    async def get(self, resource_type: str, resource_id: str) -> Resource | None:
        view = await self.authorization_view(resource_type, resource_id)
        return project_resource(view) if view is not None else None

    async def resolve_assignment(self, resource_type: str, resource_id: str) -> ModelAlias | None:
        row = (
            await self._session.execute(
                select(
                    ResourceRow.model_alias_id,
                    ResourceRow.alias,
                    ResourceRow.concrete_model,
                    ResourceRow.router,
                    ResourceRow.inference_provider,
                    ResourceRow.status,
                ).where(
                    ResourceRow.resource_type == resource_type,
                    ResourceRow.resource_id == resource_id,
                    ResourceRow.resource_type == "llm_model",
                    ResourceRow.status == "active",
                )
            )
        ).one_or_none()
        return project_model_alias(row._mapping) if row is not None else None


class OwnerResourceFactReader:
    """Read authorization state from MCP owner rows, not catalog shadows."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def authorization_view(
        self, resource_type: str, resource_id: str
    ) -> ResourceAuthorizationFact | None:
        if resource_type == "mcp_server":
            row = await self._session.get(MCPServerRow, resource_id)
            if row is None:
                return None
            return ResourceAuthorizationFact(
                resource_type="mcp_server",
                resource_id=row.server_id,
                status="active" if row.status == "active" else "inactive",
            )
        if resource_type == "mcp_tool":
            row = await self._session.get(MCPToolRow, resource_id)
            if row is None:
                return None
            return ResourceAuthorizationFact(
                resource_type="mcp_tool",
                resource_id=row.tool_id,
                status="active" if row.status == "active" else "inactive",
            )
        return await ResourceRepository(self._session).authorization_view(
            resource_type, resource_id
        )


class ModelAliasRepository:
    """Closed ModelAlias reads and creates over llm_model resource rows.

    Only active llm_model assignments are visible as aliases: absent rows,
    inactive rows, and non-llm resources never enumerate through this port.
    """

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        model_alias_id: str,
        alias: str,
        concrete_model: str,
        router: str,
        inference_provider: str,
        *,
        owner_id: str,
        source_ref: str,
        display_name: str,
        visibility: str,
        description: str,
        tags: list[str],
        now: datetime | None = None,
    ) -> ModelAlias:
        issued_at = now or datetime.now(UTC)
        row = ResourceRow(
            resource_type="llm_model",
            resource_id=model_alias_id,
            status="active",
            updated_at=issued_at,
            model_alias_id=model_alias_id,
            alias=alias,
            concrete_model=concrete_model,
            router=router,
            inference_provider=inference_provider,
            owner_id=owner_id,
            source="model_alias",
            source_ref=source_ref,
            display_name=display_name,
            visibility=visibility,
            description=description,
            tags=list(tags),
        )
        self._session.add(row)
        await self._session.flush()
        return project_model_alias(row)

    async def get(self, model_alias_id: str) -> ModelAlias | None:
        row = await self._session.scalar(
            select(ResourceRow).where(
                ResourceRow.resource_type == "llm_model",
                ResourceRow.model_alias_id == model_alias_id,
                ResourceRow.status == "active",
            )
        )
        return project_model_alias(row) if row is not None else None

    async def list(self, *, limit: int) -> tuple[list[ModelAlias], bool]:
        rows = (
            await self._session.scalars(
                select(ResourceRow)
                .where(
                    ResourceRow.resource_type == "llm_model",
                    ResourceRow.status == "active",
                )
                .order_by(ResourceRow.model_alias_id.asc(), ResourceRow.alias.asc())
                .limit(limit + 1)
            )
        ).all()
        truncated = len(rows) > limit
        return [project_model_alias(row) for row in rows[:limit]], truncated

    async def replace_assignment(
        self,
        model_alias_id: str,
        *,
        concrete_model: str,
        router: str,
        inference_provider: str,
        expected_updated_at: datetime,
        now: datetime | None = None,
    ) -> ModelAlias | None:
        """Deterministically replace an alias assignment guarded by optimistic concurrency.

        Returns ``None`` when the alias is absent, inactive, or hidden behind a
        non-llm resource; raises ``StaleWriteError`` when ``expected_updated_at``
        no longer matches the stored row. The alias slug itself is immutable.
        """
        replacement_at = now or datetime.now(UTC)
        result = await self._session.execute(
            update(ResourceRow)
            .where(
                ResourceRow.resource_type == "llm_model",
                ResourceRow.model_alias_id == model_alias_id,
                ResourceRow.status == "active",
                ResourceRow.updated_at == expected_updated_at,
            )
            .values(
                concrete_model=concrete_model,
                router=router,
                inference_provider=inference_provider,
                updated_at=replacement_at,
            )
            .returning(ResourceRow)
        )
        row = result.scalar_one_or_none()
        if row is not None:
            return project_model_alias(row)
        if await self.get(model_alias_id) is None:
            return None
        raise StaleWriteError(model_alias_id)

    async def replace_status(
        self,
        model_alias_id: str,
        status: str,
        *,
        expected_updated_at: datetime,
        now: datetime | None = None,
    ) -> ModelAlias | None:
        """Deterministically replace an alias status guarded by optimistic concurrency.

        Returns ``None`` when the alias is absent, inactive, or hidden behind a
        non-llm resource; raises ``StaleWriteError`` when ``expected_updated_at``
        no longer matches the stored row.
        """
        replacement_at = now or datetime.now(UTC)
        result = await self._session.execute(
            update(ResourceRow)
            .where(
                ResourceRow.resource_type == "llm_model",
                ResourceRow.model_alias_id == model_alias_id,
                ResourceRow.status == "active",
                ResourceRow.updated_at == expected_updated_at,
            )
            .values(status=status, updated_at=replacement_at)
            .returning(ResourceRow)
        )
        row = result.scalar_one_or_none()
        if row is not None:
            return project_model_alias(row)
        if await self.get(model_alias_id) is None:
            return None
        raise StaleWriteError(model_alias_id)


# What projecting a stored catalog row can raise: `ValidationError` for a value the catalog model
# rejects, and `TypeError` from `list(row.tags)` when the JSONB `tags` holds a number or a boolean
# (no CHECK constrains its type). Reads skip such a row (a list leaves it out, a read finds none).
_UNREADABLE_CATALOG_ROW = (ValidationError, TypeError)


class CatalogRepository:
    """Closed owner-backed catalog reads and admin creates over resource rows.

    Only catalog resource types enumerate here; administrative_control never
    does, and a row that does not project as a catalog entry reads as absent.
    Which visibilities and states a caller may find is the use case's
    decision (`control/catalog.py`). The projection never leaks ModelAlias
    routing or secrets.
    """

    CATALOG_TYPES = CATALOG_TYPES

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def create(
        self,
        resource_type: str,
        resource_id: str,
        owner_id: str,
        source: str,
        source_ref: str,
        status: str,
        display_name: str,
        visibility: str,
        description: str,
        tags: list[str],
        *,
        now: datetime | None = None,
    ) -> ResourceCatalogEntry:
        issued_at = now or datetime.now(UTC)
        row = ResourceRow(
            resource_type=resource_type,
            resource_id=resource_id,
            status=status,
            updated_at=issued_at,
            model_alias_id=None,
            alias=None,
            concrete_model=None,
            router=None,
            inference_provider=None,
            owner_id=owner_id,
            source=source,
            source_ref=source_ref,
            display_name=display_name,
            visibility=visibility,
            description=description,
            tags=list(tags),
        )
        self._session.add(row)
        await self._session.flush()
        return project_catalog_entry(row)

    async def get(self, resource_type: str, resource_id: str) -> ResourceCatalogEntry | None:
        row = await self._session.get(ResourceRow, (resource_type, resource_id))
        if row is None or row.resource_type not in self.CATALOG_TYPES:
            return None
        try:
            return project_catalog_entry(row)
        except _UNREADABLE_CATALOG_ROW:
            return None

    async def list(
        self,
        *,
        resource_type: str | None = None,
        owner_id: str | None = None,
        status: str | None = None,
        visibility: str | None = None,
        excluding: dict[str, tuple[str, ...]] | None = None,
        limit: int,
    ) -> tuple[list[ResourceCatalogEntry], bool]:
        """`excluding` names, per column (`visibility`, `status`), the values a list leaves out."""
        statement = select(ResourceRow).where(ResourceRow.resource_type.in_(self.CATALOG_TYPES))
        for column, values in (excluding or {}).items():
            statement = statement.where(getattr(ResourceRow, column).not_in(values))
        if resource_type is not None:
            statement = statement.where(ResourceRow.resource_type == resource_type)
        if owner_id is not None:
            statement = statement.where(ResourceRow.owner_id == owner_id)
        if status is not None:
            statement = statement.where(ResourceRow.status == status)
        if visibility is not None:
            statement = statement.where(ResourceRow.visibility == visibility)
        rows = (
            await self._session.scalars(
                statement.order_by(
                    ResourceRow.resource_type.asc(), ResourceRow.resource_id.asc()
                ).limit(limit + 1)
            )
        ).all()
        truncated = len(rows) > limit
        items = []
        for row in rows[:limit]:
            try:
                items.append(project_catalog_entry(row))
            except _UNREADABLE_CATALOG_ROW:
                continue
        return items, truncated

    async def project_mcp_server(self, server: MCPServer) -> ResourceCatalogEntry:
        row = await self._session.get(ResourceRow, ("mcp_server", server.server_id))
        if row is None:
            row = ResourceRow(
                resource_type="mcp_server",
                resource_id=server.server_id,
                status=server.status,
                updated_at=server.updated_at,
                owner_id=server.owner_id,
                source="mcp",
                source_ref=f"mcp-owner/{server.server_id}",
                display_name=server.display_name,
                visibility=server.visibility,
                description=server.description,
                tags=list(server.tags),
            )
            self._session.add(row)
        else:
            self._refresh_mcp_projection(row, server, source_ref=f"mcp-owner/{server.server_id}")
        await self._session.flush()
        return project_catalog_entry(row)

    async def project_mcp_tool(self, tool: MCPTool) -> ResourceCatalogEntry:
        row = await self._session.get(ResourceRow, ("mcp_tool", tool.tool_id))
        if row is None:
            row = ResourceRow(
                resource_type="mcp_tool",
                resource_id=tool.tool_id,
                status=tool.status,
                updated_at=tool.updated_at,
                owner_id=tool.owner_id,
                source="mcp",
                source_ref=f"mcp-owner/{tool.server_id}/{tool.tool_id}",
                display_name=tool.display_name,
                visibility=tool.visibility,
                description=tool.description,
                tags=list(tool.tags),
            )
            self._session.add(row)
        else:
            self._refresh_mcp_projection(
                row, tool, source_ref=f"mcp-owner/{tool.server_id}/{tool.tool_id}"
            )
        await self._session.flush()
        return project_catalog_entry(row)

    @staticmethod
    def _refresh_mcp_projection(
        row: ResourceRow, resource: MCPServer | MCPTool, *, source_ref: str
    ) -> None:
        row.status = resource.status
        row.updated_at = resource.updated_at
        row.owner_id = resource.owner_id
        row.source = "mcp"
        row.source_ref = source_ref
        row.display_name = resource.display_name
        row.visibility = resource.visibility
        row.description = resource.description
        row.tags = list(resource.tags)


class SkillVersionConflictError(RuntimeError):
    """An immutable Skill identity is already bound to another publication."""


class SkillVersionRepository:
    """Persist immutable Skill bodies alongside their governed catalog projection."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def publish(
        self,
        *,
        skill_id: str,
        version: str,
        owner_id: str,
        manifest: SkillManifest,
        content_sha256: str,
        now: datetime | None = None,
    ) -> SkillVersionRecord:
        resource_id = f"{skill_id}@{version}"
        existing = await self._session.get(SkillVersionRow, (skill_id, version))
        if existing is not None:
            if existing.owner_id != owner_id or existing.content_sha256 != content_sha256:
                raise SkillVersionConflictError(resource_id)
            return self._project(existing)

        created_at = now or datetime.now(UTC)
        row = SkillVersionRow(
            skill_id=skill_id,
            version=version,
            resource_type="skill",
            resource_id=resource_id,
            owner_id=owner_id,
            manifest=manifest.model_dump(mode="json"),
            content_sha256=content_sha256,
            created_at=created_at,
        )
        catalog_row = await self._session.get(ResourceRow, ("skill", resource_id))
        if catalog_row is not None:
            if catalog_row.owner_id != owner_id:
                raise SkillVersionConflictError(resource_id)
            if catalog_row.status not in ("draft", "published"):
                raise SkillVersionConflictError(resource_id)
            catalog_row.source = "skill"
            catalog_row.source_ref = resource_id
            catalog_row.status = "published"
            catalog_row.display_name = manifest.display_name
            catalog_row.visibility = "private"
            catalog_row.description = manifest.description
            catalog_row.tags = []
            catalog_row.updated_at = created_at
            await self._session.flush()
        else:
            await CatalogRepository(self._session).create(
                resource_type="skill",
                resource_id=resource_id,
                owner_id=owner_id,
                source="skill",
                source_ref=resource_id,
                status="published",
                display_name=manifest.display_name,
                visibility="private",
                description=manifest.description,
                tags=[],
                now=created_at,
            )
        self._session.add(row)
        await self._session.flush()
        return self._project(row)

    async def get(self, skill_id: str, version: str) -> SkillVersionRecord | None:
        row = await self._session.get(SkillVersionRow, (skill_id, version))
        return self._project(row) if row is not None else None

    async def replace_status(
        self,
        skill_id: str,
        version: str,
        status: str,
        *,
        expected_updated_at: datetime,
        now: datetime | None = None,
    ) -> tuple[ResourceCatalogEntry, datetime] | None:
        resource_id = f"{skill_id}@{version}"
        if await self.get(skill_id, version) is None:
            return None
        statement = (
            update(ResourceRow)
            .where(
                ResourceRow.resource_type == "skill",
                ResourceRow.resource_id == resource_id,
                ResourceRow.updated_at == expected_updated_at,
                ResourceRow.status != status,
            )
            .values(status=status, updated_at=now or datetime.now(UTC))
            .returning(ResourceRow)
        )
        row = (await self._session.execute(statement)).scalar_one_or_none()
        if row is None:
            row = await self._session.get(ResourceRow, ("skill", resource_id))
            if row is None:
                return None
            if row.updated_at != expected_updated_at:
                raise StaleWriteError(resource_id)
        return project_catalog_entry(row), row.updated_at

    async def get_status(
        self, skill_id: str, version: str
    ) -> tuple[ResourceCatalogEntry, datetime] | None:
        resource_id = f"{skill_id}@{version}"
        if await self.get(skill_id, version) is None:
            return None
        row = await self._session.get(ResourceRow, ("skill", resource_id))
        if row is None:
            return None
        return project_catalog_entry(row), row.updated_at

    @staticmethod
    def _project(row: SkillVersionRow) -> SkillVersionRecord:
        return SkillVersionRecord.model_validate(
            {
                "skill_id": row.skill_id,
                "version": row.version,
                "owner_id": row.owner_id,
                "resource_id": row.resource_id,
                "manifest": row.manifest,
                "content_sha256": row.content_sha256,
                "created_at": row.created_at,
            }
        )


class GrantRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def find_active(
        self, principal_id: str, action: str, resource_type: str, resource_id: str
    ) -> Grant | None:
        row = await self._session.scalar(
            select(GrantRow).where(
                GrantRow.principal_id == principal_id,
                GrantRow.action == action,
                GrantRow.resource_type == resource_type,
                GrantRow.resource_id == resource_id,
                GrantRow.effect == "allow",
                GrantRow.status == "active",
            )
        )
        if row is None:
            return None
        return self._project(row)

    async def get(self, grant_id: str) -> Grant | None:
        row = await self._session.get(GrantRow, grant_id)
        return self._project(row) if row is not None else None

    async def create(
        self,
        grant_id: str,
        principal_id: str,
        action: str,
        resource_type: str,
        resource_id: str,
        *,
        now: datetime | None = None,
    ) -> Grant:
        row = GrantRow(
            grant_id=grant_id,
            principal_id=principal_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            effect="allow",
            status="active",
            created_at=now or datetime.now(UTC),
        )
        self._session.add(row)
        try:
            await self._session.flush()
        except IntegrityError as error:
            diagnostic = getattr(error.orig, "diag", None)
            constraint = getattr(diagnostic, "constraint_name", None)
            raise GrantConflictError(GrantConflictError.REPEATS.get(constraint or "")) from error
        return self._project(row)

    async def list_filtered(
        self,
        *,
        principal_id: str | None,
        resource_id: str | None,
        limit: int,
    ) -> tuple[list[Grant], bool]:
        if (principal_id is None) == (resource_id is None):
            raise ValueError("exactly one grant filter is required")
        statement = select(GrantRow)
        if principal_id is not None:
            statement = statement.where(GrantRow.principal_id == principal_id)
        else:
            statement = statement.where(GrantRow.resource_id == resource_id)
        rows = (
            await self._session.scalars(
                statement.order_by(GrantRow.created_at.desc(), GrantRow.grant_id.desc()).limit(
                    limit + 1
                )
            )
        ).all()
        return [self._project(row) for row in rows[:limit]], len(rows) > limit

    @staticmethod
    def _project(row: GrantRow) -> Grant:
        return project_grant(
            {
                "grant_id": row.grant_id,
                "principal_id": row.principal_id,
                "action": row.action,
                "resource": {
                    "resource_type": row.resource_type,
                    "resource_id": row.resource_id,
                },
                "effect": row.effect,
                "status": row.status,
                "created_at": row.created_at,
            }
        )

    async def revoke(self, grant_id: str) -> Grant | None:
        """Converge an existing direct grant on revoked without deleting its trace."""
        await self._session.execute(
            update(GrantRow)
            .where(GrantRow.grant_id == grant_id, GrantRow.status == "active")
            .values(status="revoked")
        )
        row = await self._session.get(GrantRow, grant_id)
        if row is None:
            return None
        return self._project(row)


class AuditRepository:
    MAX_READ_LIMIT = 100

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def append(self, event: AuditEvent) -> None:
        # Validate at the persistence boundary too: callers can construct or copy a
        # Pydantic model without running its validators, but stored DTOs must not
        # associate provider consumption with non-LLM resources.
        event = AuditEvent.model_validate(event.model_dump(mode="python"))
        if event.latency_ms is None:
            raise ValueError("latency_ms is required for persistence")
        values = event.model_dump(mode="json")
        values["occurred_at"] = event.occurred_at
        self._session.add(AuditEventRow(**values))
        await self._session.flush()

    async def read_recent(self, *, limit: int) -> list[AuditEvent]:
        if not 1 <= limit <= self.MAX_READ_LIMIT:
            raise ValueError(f"limit must be between 1 and {self.MAX_READ_LIMIT}")
        rows = await self._session.scalars(
            select(AuditEventRow)
            .order_by(AuditEventRow.occurred_at.desc(), AuditEventRow.event_id.desc())
            .limit(limit)
        )
        return [project_audit_event(row) for row in rows]

    async def query_filtered(
        self,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
        request_id: str | None = None,
        decision: str | None = None,
        principal_digest: str | None = None,
        model_alias_digest: str | None = None,
        incident_digest: str | None = None,
        run_digest: str | None = None,
        task_digest: str | None = None,
        trace_digest: str | None = None,
        limit: int = 100,
    ) -> tuple[list[AuditEvent], bool]:
        """Filter audit rows in storage for the published 2.3.0 list surface.

        Digest filters match opaque HMAC references computed by the caller;
        the repository never sees keys. Window is ``start <= occurred_at`` and
        ``occurred_at < end``. Fixed ordering (occurred_at DESC, event_id
        DESC); no cursor exists on this surface. Returns ``(items, has_more)``.
        """
        if not 1 <= limit <= self.MAX_READ_LIMIT:
            raise ValueError(f"limit must be between 1 and {self.MAX_READ_LIMIT}")
        statement = select(AuditEventRow)
        if start is not None:
            statement = statement.where(AuditEventRow.occurred_at >= start)
        if end is not None:
            statement = statement.where(AuditEventRow.occurred_at < end)
        if request_id is not None:
            statement = statement.where(
                literal_column(AUDIT_REQUEST_ID, Text) == literal(request_id)
            )
        if incident_digest is not None:
            statement = statement.where(
                literal_column(AUDIT_INCIDENT_DIGEST, Text) == literal(incident_digest)
            )
        if decision is not None:
            statement = statement.where(
                AuditEventRow.policy_decision["decision"].as_string() == decision
            )
        if principal_digest is not None:
            statement = statement.where(
                AuditEventRow.identity["principal_ref"]["digest"].as_string() == principal_digest
            )
        if model_alias_digest is not None:
            statement = statement.where(
                AuditEventRow.model_alias_ref["digest"].as_string() == model_alias_digest
            )
        ref_filters = (
            ("run_ref", run_digest),
            ("task_ref", task_digest),
            ("trace_ref", trace_digest),
        )
        for key, digest in ref_filters:
            if digest is not None:
                statement = statement.where(
                    AuditEventRow.correlation[key]["digest"].as_string() == digest
                )
        rows = (
            await self._session.scalars(
                statement.order_by(
                    AuditEventRow.occurred_at.desc(), AuditEventRow.event_id.desc()
                ).limit(limit + 1)
            )
        ).all()
        return [project_audit_event(row) for row in rows[:limit]], len(rows) > limit


class MCPOwnerRepository:
    """Authoritative MCP server/tool lifecycle over dedicated owner tables."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_server(self, server_id: str) -> MCPServer | None:
        row = await self._session.get(MCPServerRow, server_id)
        return project_mcp_server(row) if row is not None else None

    async def get_tool(self, tool_id: str) -> MCPTool | None:
        row = await self._session.get(MCPToolRow, tool_id)
        return project_mcp_tool(row) if row is not None else None

    async def register_server(self, server: MCPServer) -> MCPServer:
        row = MCPServerRow(**server.model_dump())
        self._session.add(row)
        await self._session.flush()
        return project_mcp_server(row)

    async def update_server(self, server_id: str, **changes: object) -> MCPServer:
        row = await self._session.get(MCPServerRow, server_id)
        if row is None:
            raise ValueError("MCP server is not registered")
        current = project_mcp_server(row)
        allowed = {"status", "endpoint", "display_name", "visibility", "description", "tags"}
        for attribute in changes:
            if attribute not in allowed:
                raise ValueError(f"MCP server field is immutable: {attribute}")
        MCPServer.model_validate({**current.model_dump(), **changes})
        for attribute, value in changes.items():
            setattr(row, attribute, value)
        row.updated_at = datetime.now(UTC)
        await self._session.flush()
        return project_mcp_server(row)

    async def deactivate_server(self, server_id: str) -> tuple[MCPServer, list[MCPTool]]:
        server = await self.update_server(server_id, status="inactive")
        rows = (
            await self._session.scalars(select(MCPToolRow).where(MCPToolRow.server_id == server_id))
        ).all()
        now = datetime.now(UTC)
        for row in rows:
            row.status = "inactive"
            row.updated_at = now
        await self._session.flush()
        return server, [project_mcp_tool(row) for row in rows]

    async def register_tool(self, tool: MCPTool) -> MCPTool:
        server = await self._session.get(MCPServerRow, tool.server_id)
        if server is None:
            raise ValueError("MCP tool server relation is absent")
        if server.owner_id != tool.owner_id:
            raise ValueError("MCP tool owner must match its server owner")
        row = MCPToolRow(**tool.model_dump())
        self._session.add(row)
        await self._session.flush()
        return project_mcp_tool(row)

    async def update_tool(self, tool_id: str, **changes: object) -> MCPTool:
        row = await self._session.get(MCPToolRow, tool_id)
        if row is None:
            raise ValueError("MCP tool is not registered")
        current = project_mcp_tool(row)
        allowed = {"status", "display_name", "visibility", "description", "tags"}
        for attribute in changes:
            if attribute not in allowed:
                raise ValueError(f"MCP tool field is immutable: {attribute}")
        MCPTool.model_validate({**current.model_dump(), **changes})
        for attribute, value in changes.items():
            setattr(row, attribute, value)
        row.updated_at = datetime.now(UTC)
        await self._session.flush()
        return project_mcp_tool(row)
