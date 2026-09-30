# Issue 45: prerequisite documentation evidence

**Rendered documentation only; no live MCP acceptance.** This report records the
first stacked-to-main stage. Read the [operator guide](../../issue-45-grafana-mcp-operator-runbook.md)
and view its [actual screenshot](prerequisites.png).

## Demonstrated artifacts

| Artifact | SHA-256 |
|---|---|
| Operator guide | `4e7b75726b9c155ebb9ec759a46188e9d1c76833590b4e6b82a997c7ee8be3fc` |
| PNG (container-rendered) | `9c5ba3021db252a4fa8bc47f09eecc2bcb1eb3c15d3f5d41164678d5f59acedf` |

Base: `5b6109bd2c8100455136cf12ce91c52830833c7f`. The PR body binds the
committed tested SHA separately; this report does not reference its own commit.
The guide bytes are unchanged; the PNG is now produced by the committed container
renderer described below.

## Observed readback

From the checkout root, with the verified harness image already cached:

```sh
docker run --rm --pull never --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --entrypoint node \
  -v "$PWD/docs/issue-45-grafana-mcp-operator-runbook.md:/evidence/operator.md:ro" \
  sha256:060b50ea88cf38bb3c2b6b0bb5920f2460091056381db72d802424c5f1df697d \
  -e 'const fs=require("node:fs"); const text=fs.readFileSync("/evidence/operator.md","utf8"); if(!text.startsWith("# Issue 45:") || !text.includes("documentation, not new probe commands or live acceptance") || !text.includes("stacked-to-main")) process.exit(1); process.stderr.write(`Node ${process.version}\n`); process.stdout.write(text);'
```

Observed: exit 0, stderr `Node v22.14.0`, stdout byte-identical to the guide.
The run used an empty inherited environment except local executable lookup and
an anonymous Docker configuration. No credentials, pull, build or services were used.

## Portability: build recipe, not executed for this stage

The local image ID above is not a distributable registry reference. The public
Node digest pinned by the [harness Dockerfile](../../../docker/harness.Dockerfile)
is `node:22.14-alpine@sha256:9bef0ef1e268f60627da9ba7d7605e8831d5b56ad07487d24d1aa386336d1944`.
An exact local inspection returned “No such image”; the cached public Node image
listing was empty. No registry lookup, pull or new build was attempted.

For a separate authorized reproduction, prepare a private ignored `.env` from
`.env.example` with non-production settings and no provider credentials. Run the
existing `scripts/bootstrap-worktree.py` safe configuration setup to generate the
unique `.env.worktree`; never print, source, attach or commit either file.
The [wrapper](../../../scripts/worktree-compose) reads those files in that order.
The equivalent Docker commands below use that generated identity, not a shared
project name. Building may require public registry/npm network access and
containerized `npm ci`; obtain the applicable permission first.

```sh
docker compose --project-directory "$PWD" --env-file .env --env-file .env.worktree \
  -f compose.yaml --profile checks build harness
docker compose --project-directory "$PWD" --env-file .env --env-file .env.worktree \
  -f compose.yaml --profile checks run --rm --no-deps --no-build \
  -v "$PWD/docs/issue-45-grafana-mcp-operator-runbook.md:/evidence/operator.md:ro" \
  harness node -e 'process.stderr.write(`Node ${process.version}\n`); process.stdout.write(require("node:fs").readFileSync("/evidence/operator.md","utf8"));'
```

Expected: the guide and Node version, without starting API, DB or demo services.
These source-validated Compose commands were **not executed for this stage**;
they are not a claim of current build success. No environment setup was needed
or performed for the observed cached-image readback above.

## Screenshot and checks

The screenshot is rendered **inside a container** by the committed renderer
`scripts/render_markdown_capture.mjs`, so the capture is repeatable without a
host browser. It converts the exact guide bytes to self-contained HTML with a
`source SHA-256` footer, then the container's own Chromium writes the PNG:

```sh
docker run --rm --pull never --network none --memory=1g --memory-swap=1g \
  -v "$PWD/scripts/render_markdown_capture.mjs:/app/render.mjs:ro" \
  -v "$PWD/docs/issue-45-grafana-mcp-operator-runbook.md:/app/guide.md:ro" \
  -v "$PWD/.capture:/out" \
  --entrypoint node mcr.microsoft.com/playwright@sha256:eff16c30e6f3f4af0a03fa4b706120d5e9b0891c344a27d64559aff5900a4a27 \
  /app/render.mjs /app/guide.md /out

docker run --rm --pull never --network none --memory=1g --memory-swap=1g \
  -v "$PWD/.capture:/out" \
  --entrypoint /ms-playwright/chromium-1243/chrome-linux64/chrome \
  mcr.microsoft.com/playwright@sha256:eff16c30e6f3f4af0a03fa4b706120d5e9b0891c344a27d64559aff5900a4a27 \
  --headless --no-sandbox --disable-gpu --disable-dev-shm-usage --hide-scrollbars \
  --screenshot=/out/prerequisites.png --window-size=1600,6000 file:///out/guide.html
```

Observed: the renderer printed the guide SHA-256
`4e7b75726b9c155ebb9ec759a46188e9d1c76833590b4e6b82a997c7ee8be3fc`, matching the
committed guide byte for byte. Chromium (Playwright image, Node 24.20.0, no network,
no pull) produced the raw capture; the trailing blank margin is trimmed deterministically
by the documented crop step, giving the committed **1592×2652** PNG of **297134** bytes
with SHA-256 `9c5ba3021db252a4fa8bc47f09eecc2bcb1eb3c15d3f5d41164678d5f59acedf`.
The image was visually inspected: every guide section, the shell block and the
`source SHA-256` footer are legible. It is a real render of this guide, not a
generated image and not a historical full-candidate reuse.

This replaces the earlier host-browser capture; the container renderer is now the
repeatable path. Fifteen relative links, three shell blocks and whitespace checks
passed without executing document text. Guide, tracker, report and visible
screenshot were privacy-checked; no environment files, secrets, private absolute
paths or provider payloads are included. All original recovery source
hashes/status/HEAD remain preserved. A local tracker mirror refresh is pending;
it is not acceptance evidence.

## Limits and rollback

All real CA1–CA8 and original live acceptance tasks remain open. Historical
13/13 plus independent 3/3 belong to the full recovery, not this documentation
stage, and strict-TDD authority comes from the issue handoff packet rather than
`AGENTS.md`. Portable build execution of the harness image, public evidence
binding, hosted CI and human review remain pending. Revert the guide, tracker,
report, renderer and PNG together; the renderer is an offline documentation tool,
so no runtime, configuration, dependency or producer source changes.
