#!/usr/bin/env bash
# The full Python suite, split like the CI unit job and run at the same time:
#
#   scripts/run_tests_sharded.sh [SHARDS]    (default 4)
#
# Each shard is its own Compose project with its own python-checks-db, because migrations create
# cluster-global roles and the tests reset their database. The project names are new in every run,
# so two runs never share one; the containers, networks and image tags go away at the end.
# tests/conftest.py gives each test file to exactly one shard, so the shards together run what one
# `pytest` runs. As in CI, each shard ends with `alembic check`. Every shard runs to the end; the exit status is 1 if any failed.
# One log per shard lands in SHARD_LOGS (default: a new temporary directory). Use fewer shards on
# a busy machine: each one is a test process, its application processes and a PostgreSQL server.
set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
total="${1:-4}"
[[ $total =~ ^[1-9][0-9]*$ ]] || { echo "usage: $0 [SHARDS]" >&2; exit 2; }
[[ -f .env.worktree ]] || { echo "Run scripts/bootstrap-worktree.py first." >&2; exit 2; }
project="$(sed -n 's/^COMPOSE_PROJECT_NAME=//p' .env.worktree)"
[[ -n $project ]] || { echo ".env.worktree has no COMPOSE_PROJECT_NAME" >&2; exit 2; }
LOGS="${SHARD_LOGS:-$(mktemp -d "${TMPDIR:-/tmp}/test-shards.XXXXXX")}"
mkdir -p "$LOGS"
LOGS="$(cd "$LOGS" && pwd)"

shard() { scripts/worktree-compose --project-name "$project-$$-shard$1" --profile checks "${@:2}"; }

pids=()
# Invoked by the traps below.
# shellcheck disable=SC2317,SC2329
cleanup() {
  local index
  trap - EXIT
  trap '' INT TERM
  # Whole process groups, and wait for them: a `compose run` left alive could still start a
  # container after its project is down.
  for index in "${pids[@]}"; do kill -TERM -- "-$index" 2> /dev/null || true; done
  wait
  for ((index = 1; index <= total; index++)); do
    shard "$index" down -v --remove-orphans --rmi local > /dev/null 2>&1 &
  done
  wait
}
trap cleanup EXIT
trap 'exit 130' INT TERM

# The first build fills the layer cache; the other projects only tag the same layers.
for ((index = 1; index <= total; index++)); do
  shard "$index" build python-checks > "$LOGS/build$index.log" 2>&1 ||
    { cat "$LOGS/build$index.log"; exit 1; }
done

set -m # each shard leads a process group, which cleanup ends as a whole
for ((index = 1; index <= total; index++)); do
  shard "$index" run --rm -T -e PYTEST_SHARD="$index/$total" python-checks sh -c \
    'python scripts/assert_test_database_isolated.py && pytest &&
    PYTHONPATH=tests python -c "from database_support import migrate_database; migrate_database()" &&
    alembic check' > "$LOGS/shard$index.log" 2>&1 < /dev/null &
  pids+=("$!")
done
set +m

failed=0
for ((index = 1; index <= total; index++)); do
  rc=0
  wait "${pids[index - 1]}" || rc=$?
  ((rc == 0)) || { failed=1; tail -n 60 "$LOGS/shard$index.log"; }
  summary="$(grep -E '^=+ .*(passed|failed|error).* =+$' "$LOGS/shard$index.log" | tail -n 1 || true)"
  printf 'shard %s/%s rc=%s %s\n' "$index" "$total" "$rc" "$summary"
done
pids=()
echo "Logs: $LOGS"
exit "$failed"
