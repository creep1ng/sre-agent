# Porting rules

The backend in `src/sre_agent` (Python) is the specification. `blood/` must answer every request
the same way and leave the same rows. Alembic (`migrations/`) keeps owning the schema.

## Acceptance

`blood/parity/parity.py <case>` sends the same steps to both backends on twin databases and
compares status, contract headers, bodies and every table row. A module is done when a case that
covers each route, each refusal and each branch that writes passes. `parity/cases/principals.py`
is the example. Never relax the comparison to hide a difference: fix it, or report it.
A step's `status` states what the case expects of Python, so an unreached branch shows up.

## Shape

- Routes are plain functions over a `sre.gate.Call`. Read and validate the request, then
  `admit(...)?`, then the use case. `src/control/principals.blood` is the example.
- One namespace per module, `routes(mut b)` and `answer(route, req)` in its `routes.blood`; the
  hundreds of a route id name the module.
- Repositories are functions with `needs { sql.Db }`. The same function runs alone or inside
  `sql.tx { mut tx => provide { sql.InTx(tx.id()) } { .. } }`.
- `sre.gate.Refused { why }` is an answer to the caller. `sql.Error` is a storage failure: let it
  out (`?`) unless Python maps it. Never write `?? []`, `?? ""` or `catch { _ => .. }` over a
  `sql.Error` that Python would raise: that hides a broken query as an empty result.
- `sre.time.Ts` for instants, `sre.json` for JSON trees, canonical text and closed bodies,
  `sre.Runtime.setting(name)` for settings, `http.Client` for outbound calls.
- After a unique violation the transaction is dead: find out what collided after it ends.
- SQLAlchemy wrote an absent JSONB member as JSON `null`, not SQL NULL (unless the column says
  `none_as_null`). Keep that.
- Plain English comments that state a rule or a reason, no history, no reference to Python.

## Language notes (Blood 0.0.28)

- Reference clone at the same version: `~/.cache/blood-eval/blood` (`pkg/`, `std/`,
  `skills/blood/`). Use `grep` in it. Do not run `blood map` there: it indexes the compiler.
- `slice` of a `str` borrows: `.clone()` to keep it. `m.lookup(k)` clones, `v[i]` traps.
- A trap ends the whole server. Use `get_view`, `checked_*` and `parse_*` on request data.
- A closure type can only forward `fails E`; prefer plain functions to callbacks.
- `catch` with several error types: name each (`sre.gate.Refused { why } =>`), last arm `e =>`.
- `$name` interpolates in every string, also in `sql"..."`, where it binds a parameter. `$$` is `$`.

## Work limits

- Work only in your own copy of `blood/` and only in the files your brief names. Never edit the
  worktree, `git`, the Compose stack or its database; the harness makes its own databases.
- Never print a key from `.env`. Do not kill processes you did not start (never `pkill -f`).
- Keep commands under about a minute; run independent checks in parallel. The host has 4 cores and
  8 GB, shared with other work: one build and one parity run at a time per copy.
- If something cannot be ported faithfully, stop at it, say so and go on with the rest.
