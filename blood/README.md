# SRE agent backend in Blood

A port of `src/sre_agent` to Blood 0.0.28 (pinned in `package.blood`). It serves the same API over
the same database; Alembic (`migrations/`) keeps owning the schema.

| Program | Entry | Replaces |
|---|---|---|
| `sre-agent` | `sre.main` | the API, the investigator and the Telegram taps worker |
| `sre-executor` | `sre.executor.main` | the deploy-executor |
| `sre-seeds` | `sre.seeds.main` | the governance and MCP seeds (not `--seed-bok`) |
| `sre-chat` | `sre.chat.main` | the Telegram gateway and its operator commands |

```sh
cd blood
blood check && blood test && blood build -o sre-agent
for p in executor seeds chat; do blood build sre.$p.main -o sre-$p; done
DATABASE_URL='postgres://user:pass@127.0.0.1:5432/db?sslmode=disable' AUDIT_HMAC_KEY=... AGENT_DIR=../agent ./sre-agent
```

[PORTING.md](PORTING.md) has the rules of the port. `contract/openapi.json` is a copy of the
document Python generates: nothing here derives it from the code, so dump it again when a route changes.

## Checks against Python

Each script needs the Compose stack of the worktree and a migrated, seeded `parity_seed` database.
It sends the same requests to both backends and compares answers and every table row.

```sh
python3 parity/parity.py [case ...]     # the API
python3 parity/executor_parity.py
python3 parity/seeds_parity.py          # keeps `parity_migrated_edge`: drop it when migrations change
python3 parity/chat_parity.py
```

## Comparisons

`bench/bench.py` measures load and `bench/quality.py` counts code by the same rules on both sides.
`bench/results/` keeps what was measured and when.
