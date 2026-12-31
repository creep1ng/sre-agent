# Digest verified against Docker Hub on 2026-09-08. Keep the tag for
# recognition and the digest for repeatable builds.
FROM python:3.12-slim@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea AS base

# The base image ships its standard library without bytecode and the containers never write any, so
# every process (each health check, each server a test starts) compiled all it imports. Compile it
# once in the image: here the standard library, below src and, through uv, the dependencies.
# checked-hash compares the source's content, so an edited source is recompiled.
RUN python -m compileall -q --invalidation-mode checked-hash -x site-packages /usr/local/lib/python3.12

ARG SRE_AGENT_APPLICATION_VERSION=""
ARG SRE_AGENT_CONTRACT_VERSION=""
ARG SRE_AGENT_BUILD_REVISION=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    VIRTUAL_ENV=/app/.venv \
    PATH="/app/.venv/bin:${PATH}" \
    SRE_AGENT_APPLICATION_VERSION=${SRE_AGENT_APPLICATION_VERSION} \
    SRE_AGENT_CONTRACT_VERSION=${SRE_AGENT_CONTRACT_VERSION} \
    SRE_AGENT_BUILD_REVISION=${SRE_AGENT_BUILD_REVISION}

WORKDIR /app
COPY pyproject.toml uv.lock ./

# uv is build-only. The runtime stage receives only the locked virtual
# environment and application sources, never the quality-tool dependency group.
# Every stage installs the locked dependencies before it copies the sources, so
# an edit under src/ or migrations/ reuses those layers and reinstalls only the project.
# The cache mount keeps uv's downloads between builds and out of the image.
ARG UV_VERSION=0.8.14
RUN --mount=type=cache,target=/root/.cache/uv pip install --no-cache-dir "uv==${UV_VERSION}" \
    && uv sync --locked --no-dev --no-install-project

FROM base AS runtime-dependencies

FROM runtime-dependencies AS checks

RUN --mount=type=cache,target=/root/.cache/uv apt-get update \
    && apt-get install --no-install-recommends -y git shellcheck \
    && rm -rf /var/lib/apt/lists/* \
    && uv sync --locked --extra dev --no-install-project

COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --extra dev \
    && python -m compileall -q --invalidation-mode checked-hash src

COPY tests ./tests
COPY demo ./demo
COPY infra ./infra
COPY scripts ./scripts
COPY schemas ./schemas
COPY public ./public
COPY styles ./styles
COPY agent ./agent
COPY docs ./docs
COPY .github ./.github
COPY docker ./docker
COPY .dockerignore compose.yaml compose.mcp.yaml compose.demo.yaml README.md .importlinter playwright.config.js playwright.production.config.js ./

USER 65532:65532
CMD ["sh", "-c", "python scripts/assert_test_database_isolated.py && shellcheck docker/harness-entrypoint.sh scripts/worktree-compose && ruff check --no-cache . && ruff format --check --no-cache . && uv lock --check --no-cache && lint-imports --no-cache && mypy --cache-dir=/tmp/mypy src/sre_agent/incident/commands.py src/sre_agent/incident/persistence.py src/sre_agent/incident/runtime.py src/sre_agent/governance/dto.py src/sre_agent/governance/authorization.py src/sre_agent/investigator && pytest && alembic check"]

FROM base AS runtime

COPY --from=runtime-dependencies /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev \
    && python -m compileall -q --invalidation-mode checked-hash src
COPY agent/workflows ./agent/workflows
# The deploy-executor runs from this image too (compose.yaml overrides the command) and owns
# its idempotency journal volume as the unprivileged runtime user.
COPY agent/executor ./agent/executor
RUN mkdir -p /var/lib/deploy-executor && chown 65532:65532 /var/lib/deploy-executor

USER 65532:65532
EXPOSE 8000
CMD ["uvicorn", "sre_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
