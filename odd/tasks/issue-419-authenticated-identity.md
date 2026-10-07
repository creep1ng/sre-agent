# Issue 419 — authenticated identity

## Objective / problem / why
Expose safe current-principal lookup and make review commands satisfy run-command:1.0.0 without trusting client identity. The original base lacked command/UI dependencies; local dependency-first completion was explicitly selected.

## Scope / authorization / constraints
Local dependency integration and #419 implementation authorized; current gh session now authorized to publish #419, request/wait for Codex review and merge #419 subject to repository gates. On 2026-10-06 the user explicitly authorized resolving/integrating #458/#416/#410/#413 with the current gh session in creep1ng/sre-agent. No waiver of size/evidence/human-review gates. Live Project #8 midnight.agent: #419/#330 Todo on 2026-10-06.
Route: delegated direct. Keep the required actor_reference contract; the #330 handler checks authenticated identity and server-resolved authority. Whoami returns principal_id only, with no admin.read, arbitrary lookup or identity cache. Imported dependency commits remain separate; the own delivery unit is under 400 additions+deletions. English artifacts and real sanitized evidence only; no new post-code unit tests.
TDD: ON, global gentle-ai state strict_tdd=true; exact runners: isolated PostgreSQL/cached checks image pytest, then original Compose python-checks recipe and containerized Playwright. RED before own source, GREEN/refactor observed. RDD: disabled/unmanaged (global).

## Acceptance / observed outcomes
Existing bearer lifecycle rejects missing/malformed/unknown/revoked/expired/inactive with generic 401. Original packaged application exposes typed, documented GET /v1/whoami with principal_id only and no-store. Browser resolves its own principal afresh for each command and invalidates outstanding UI work after credential clear/change. Real commands satisfy the published schema; mismatched principal is denied before any decision.

## Tasks
- [x] ID419-1: Import exact PR #458/#416 and provisioning #410/#413 locally; reconcile duplicate provisioned grants in existing fixtures and verify isolated dependency integration.
- [x] ID419-2: Test-first whoami acceptance for two principals/lifecycle/no leakage; implement shared-auth minimal endpoint and documented response; verify actual packaged mounting.
- [x] ID419-3: Test-first browser identity/command alignment; verify schema-valid command, mismatch rejection, credential change/clear, real sanitized receipt and applicable checks.

## Verification / checkpoints
- Original base: fe6fca024fec4f89f7538dc5dc03159a99f12a2a. Prepared dependency base: 683d1acc97adb3392e7b26e39b99c9c558a5c0bf. PR458 source5339f976; PR416 source7894a68c/738c86dd; PR410 source254f4254/30dc2b7a; PR413 sourced9c65537. PR410 test patch reconciled by three-way apply preserving existing cleanup.
- Baseline before grants: Python57/browser9 pass. New provisioning exposed duplicate manual run.command/run.approve and run.start fixture grants; removed only redundant fixture inserts. Obsolete static JS principal_id ban removed while keeping no editable identity in HTML.
- Genuine RED: endpoint9 failed/19 existing passed, browser4 failed/7 passed. Initial invalid expiry fixture was corrected and not counted as feature RED. Writer relevant GREEN78; independent browser GREEN11.
- Real original-Dockerfile API/web replay: whoami200, approve202/current_state verifying, mismatched claim403. SQL: accepted incident one decision; mismatch remained mitigating/zero decisions. PNG inspected and responses retained at docs/evidence/issue-419; packaged source hashes match current behavior source.
- First full suite1562pass/1skip/2fail/11errors: stale fixture/UI assumptions plus migration DROP ROLE blocked by demo DB on same cluster. PostgreSQL roles are cluster-global: preserved replay, removed only own resources and recreated checks-only cluster; no migrations/runtime changes to mask it.
- Final independent full suite:1575 passed,1 skipped in283.00s; skip is opt-in live OpenRouter smoke. Exact Compose reproduction:96 passed. Repository-wide Ruff lint/format, offline uv lock, run API validator, five import contracts, mypy13 source files, database isolation guard, shellcheck and Alembic check all passed. git diff --check passed.
- First API networkless build lacked uv download; normal locked-dependency build passed. First live replay raced Uvicorn startup (502); ready replay passed. No unresolved local failure. Hosted CI, live OpenRouter, human acceptance and remote integration not performed.

## Publication progress / next step
- [x] ID419-4: Publish bounded dependent draft PR, attach real evidence, request Codex review and wait for its candidate-bound result.
- [ ] ID419-5: Integrate to main only after dependency PR integration, refreshed candidate/base/evidence, passing checks and human acceptance.
2026-10-06: user authorized publication/Codex review/merge of #419. Main remains fe6fca0; dependencies #458/#416/#410/#413 remain open (#416 CHANGES_REQUESTED). Entire chain to main is1468 lines; own candidate320. Publish supporting codex/issue-419-dependencies base (683d1ac) and own head as dependent draft, not an acceptance of imported dependencies. Do not merge into that supporting branch as a substitute for main integration. Existing local verification resources already cleaned.

- [x] ID419-6: Correct existing browser concurrency test synchronization exposed by hosted CI, then repeat browser checks. CI observed disabled submit before whoami completed; the test asserted the command array before the request arrived. Keep production behavior and test intent unchanged.
Published draft PR #488 (322 lines); Codex acknowledged review with eyes. Hosted static-web failed the existing in-flight test (0 requests at premature assertion); governance reports Policy incomplete. Other jobs pending.

- [x] ID419-7: Reproduce Codex P2 action-switch race during pending whoami with browser test first; fix bounded submission state, verify RED/GREEN and request review on refreshed candidate. Review https://github.com/creep1ng/sre-agent/pull/488#discussion_r4201800448 bound to2e5284c.

ID419-7 implementation verified: genuine browser RED (two commands; enabled action during pending identity), GREEN12 passed; parent independently56 passed/59 skipped across offline static journeys, explicitly excluding two showcase cases requiring public assets. Submission action/comment/key now remain stable; review.js SHA2564ed113aceceafe65897b860007c6b790e1de065da3159556a2be1de9117cde01. Candidate re-review pending; original packaged PNG is historical, not refreshed web proof.

- [x] ID419-8: Test-first fix Codex P2 refresh releasing pending command lock (review81796a1, discussion_r4201862877); preserve credential invalidation and usable refresh after settlement. Verify refreshed candidate and obey400linePR limit without cosmetic reductions.

Second Codex review completed on81796a1; ID419-8 RED confirmed enabled Refresh while POST pending. GREEN12 review journeys; parent independent12passed15.9s. Current review.js SHA256e2aae809388567c9813209903c581459e06541974542c29137d49bdccb00111a. Split refresh correction atop81796a1 into codex/issue-419-refresh-lock; no main/dependency merge. Child publication/review and all main acceptance gates remain pending. Hosted81796a1 static-web passed; unit/contracts pending.

Publication/review observed: draftPR48881796a1 (388lines) and draftPR489fa4c0d4 (44lines) attached. Codex completed both parent reviews with P2 findings corrected; child review completed2026-10-07T00:50:10Z without major issues (comment6028420180). Currentsource exactDockerfile reproduction12passed27.1s; hostedstatic-web bothpassed, parentunitpassed, parentcontracts/childunit+contracts stillpending; governancefailswhile drafts. Live dependencies458/416/410/413 stillOPEN,416CHANGES_REQUESTED, mainfe6fca0. Fresh packagedreplay and humanacceptancepending; no mergeattempt/gatewaiver. This final local tracking update not yet committed/pushed; do not stale reviewer binding tofa4c0d4.

## Authorized dependency integration continuation
- [ ] ID419-9: Audit live Projects/heads/reviews/evidence for #458/#416/#410/#413; resolve confirmed findings test-first and integrate in dependency order only after their acceptance gates.
- [x] ID419-10: Refresh actual packaged UI/HTTP/SQL proof for the latest identity/submission behavior and publish source-bound evidence without credentials.
- [ ] ID419-11: Restack/retarget #488/#489 after accepted dependencies, repeat current-candidate checks/Codex review as applicable, obtain independent human acceptance, then merge to main and verify commit identity.
2026-10-06 continuation: main stillfe6fca0. All functional hosted CI checks on #48881796a1 and #489fa4c0d4 now SUCCESS, including contracts, Compose smoke, production browser and quality gate; governance fails drafts. Previous pending CI statements are historical. TDD global ON/RDD off rechecked; exact runners unchanged. Next: narrow read-only dependency audit and current packaged proof.

ID419-10 observed: current packaged replay onfa4c0d4 source produced200/202/403 and valid SQLverifying1/mitigating0; current PNG visually inspected and credential-free. OriginalAPIimage04a5880 reused with matching behavior; rebuiltweb92248a7 contains exactsourcee2aae809. Initial SQL field guesses failed; safe repeated seed/replay and inspected schema yielded actual linked SQL. Internal owned explicit subnet used after allocator exhaustion; owncontainers/network/credentialfile cleaned. Artifact publication next.
