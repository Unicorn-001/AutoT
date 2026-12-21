# AutoT — Master Development Roadmap V1.0

**AutoT Master Development Plan V1.0** · **Approved 20 December 2026** · Owner Sreedev Puthanveettil

**Implementation checkpoint** · `feature/server-readiness-v1` · uncommitted changes on `6ada469` · 2,616 passing offline tests

**M7.2B** — Accepted, committed and pushed.

**M7.2C — Host Activation and Migration Protection** · Owner accepted the development scope after [independent review and corrections](SERVER_READINESS_V1.md#m72c-adversarial-review).

**M7.2D — Coordinated Maintenance** · [Owner accepted the offline development scope](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance). A7 remains BLOCKED.

**Next approved development task** · M7.2E — Linux supervision, private access and monitoring · Not started.

The approved baseline is under change control. No deployment or trading is authorized.

**Scope:** [Product Vision](AUTOT_PRODUCT_VISION.md) | **Gates:** [V1 Acceptance](AUTOT_V1_ACCEPTANCE.md) | **Backlog:** [Development Backlog](AUTOT_DEVELOPMENT_BACKLOG.md)

## 1. Baseline and evidence

These checkpoints record implementation progress. Production acceptance remains subject to the V1 release gates.

| Checkpoint | Commit / status |
|---|---|
| Signal Intelligence research | 35075d1 |
| Research Laboratory | 2885e14 |
| Dashboard V2 technical overview | a898b41 |
| Runtime protection V2 | 868be3c |
| Account-wide chronological paper execution | 8edae2d |
| Local Service Manager V1 | 17f9b44 |
| Paper Trading Control Centre | 7870250 |
| Server Phase 2A portability | fe07cdd, pushed on feature/server-readiness-v1, 2,335 reported tests |
| Server Phase 2B (M7.2B) | `00fb7ee` on `feature/server-readiness-v1` · 2,442 passing tests · Accepted, committed and pushed |
| Server Phase 2C (M7.2C) | Owner accepted the development scope · 2,493 passing offline tests · `6ada469` |
| Coordinated Maintenance (M7.2D) | Uncommitted on `6ada469` · 2,616 passing tests · owner accepted the offline development scope |

The Mac paper runtime previously used is ~/AutoT-runtime/forward-test-v1 (candidate authoritative forward cohort; must be explicitly verified before migration). The service-manager-test-v1 runtime is isolated and must never be mistaken for authoritative history. Repository data_storage and the separate research, options and news worktrees contain other evidence and must not be implicitly combined. Last confirmed service status was stopped; verify again before any maintenance. Actual source code, production identity, Linux compatibility, capacity, live provider behavior and performance evidence have not been independently verified by this plan.

## 2. Working method

- One active development package at a time. The owner may continue observation on a separately deployed stable release.
- ChatGPT: design, risk and scope review, acceptance, backlog and prompt preparation.
- Codex: source inspection, implementation, test execution and reports in the correct checkout.
- Owner: approves scope changes, commits/pushes, environment decisions and activation; verifies screenshots and operating evidence.
- Weekly review: inspect progress, test evidence, operational incident and performance log; reprioritize only through section 7.
- Reported counts are snapshots, not targets to inflate. Preserve existing assertions and investigate failures.
- No actual trade or service action is authorized by this document.

## 3. V1.0 milestones

| ID | Deliverable | State at baseline | Acceptance |
|---|---|---|---|
| M1 | Core stock scanner, market/universe handling, features, strategy votes/ranking, backtest | Implemented | A1 |
| M2 | Paper order/position lifecycle, calendar, chronological account-wide execution, recovery and journals | Implemented | A2 |
| M3 | Account admission, quote-unit/currency checks, sizing, exposure, reservation and risk controls | Implemented | A3 |
| M4 | Dashboard V2, scan progress, navigation, stock analysis, paper review, Control Centre | Implemented, desktop reviewed | A4 |
| M5 | Saved evidence, Signal Intelligence, historical research, versioned profiles, exports | Implemented | A5 |
| M6 | Runtime identity, V2 backup, local service manager, audit/hold/recovery | Implemented | A6 |
| M7 | Server readiness and secure release deployment | In progress | A7 |
| M8 | Reliable forward performance reports and observation ledger | Pending completeness review | A8 |
| M9 | Supervised continuous paper observation and incident/recovery drills | Pending | A9 |
| M10 | Release acceptance, runbooks, tagged release | Pending | A10 |

M1–M6 are provisionally complete. Do not reopen for feature expansion. Revisit only an acceptance blocker, supported defect, or required safety fix.

## 4. Execution order — M7 is the critical path

### M7.2A — Portability (done, Linux validation outstanding)
- fe07cdd: POSIX test paths, runtime-aware Nasdaq cache, separate runtime/test dependency inputs, documented clean install.
- Do not call the dependency files a verified Linux lock; resolve in rehearsal.

### M7.2B — Strict validation and paper-only isolation (accepted)
- The independent review covered the deployment policy, trusted server intent, invalid profiles, read-only preflight, startup and broker boundaries, and the existing Mac workflow.
- Validation covered missing, corrupt, empty and aliased databases, committed WAL records, durable record preservation, sanitized diagnostics and restrictions on broker clients, transport and identity adoption.
- Review corrections and permanent tests are included in `00fb7ee`. The full offline suite passed 2,442 tests on macOS. Linux validation remains open.
- Server operational startup remains blocked regardless of preflight result until activation controls and further deployment gates are approved.
- **Exit:** review accepted; no critical/high unresolved in scope; green offline tests; actual services stopped unless separately authorized.

### M7.2C — Host Activation and Migration Protection (accepted)
- Design explicit host-local activation, stored independently of restore payload, with runtime identity, operator intent and revocation; preserve inactive restore and broker quarantine.
- Establish one active authoritative host with a documented, tested source-fencing/cutover protocol. Local locks and copied files cannot guarantee independent hosts never run simultaneously. If a cross-host lease/fence is needed to meet the intended unattended guarantee, implement and test an independent authority or narrow the guarantee to supervised handover; never claim a guarantee beyond the mechanism.
- Test duplicate owners, stale/copy/revoked activation, restart, interrupted cutover, source retirement, rollback before and after destination writes, fail-closed refusal where evidence is uncertain. Keep production activation disabled until M7 acceptance gates.
- Identify authoritative data by evidence and owner approval; compare cohorts (forward paper, historical, research). Plan inventory only; no live migration yet.
- **Exit:** source cannot be casually reactivated under managed deployment after cutover; documented residual trust assumptions; tested restore-inactive behavior and supervised migration/reverse migration with synthetic records.

### M7.2D — Coordinated Maintenance (accepted within offline development scope)
- Reuse existing maintenance checks and runtime writer locks; do not copy or weaken guard calculations.
- Define admission freeze, active scanner/worker checks, ordered shutdown, recheck before monitor stop, verification of inactivity, verified final backup, restart/recovery prerequisites; report partial/refused shutdown.
- Do not stop with pending/open/held/review or active work unless a separately approved tested maintenance/recovery procedure explicitly covers it. Never force-kill a production process or bypass ownership locks to make a test pass.
- Test concurrent admissions, partial shutdown, timeout, interruption, external process ambiguity, scan workers, same-timestamp and downtime recovery; no duplicate paper fills/events.
- **Exit:** tested maintenance safety, recovery runbook, evidence of no data loss in rehearsal.

### M7.2E — Linux supervision, private access and monitoring
- Reuse/harden existing systemd units; systemd is sole Linux owner. Explicit service account, configuration, interpreter paths, loopback listener/port, service prerequisites, bounded restart and graceful stop, writable dirs and journal/worker logs.
- Enforce trusted launch intent, profile and activation policy on every managed operational service. Review direct invocation as part of threat model. Separate diagnostics; never enable broker credentials.
- Resolve manual detached-worker/cgroup behavior. Expose heartbeats, missed cycles, progress, stale data, repeated restarts, disk, backup age and actionable diagnostics. No automatic blind restart of stalled work; test a safe policy before enabling.
- Private dashboard via SSH tunnel initially; restricted service account and firewall, secrets outside Git, no public Streamlit port. Validate actual host settings in rehearsal.
- **Exit:** static configuration plus Linux rehearsal evidence for process ownership, startup/stop/restart, worker behavior and private access.

### M7.2F — Recovery, backups and migration preparation
- Reuse V2 backup/verify/restore. Resolve legacy supplemental files by inventory and coordinated policy; no relabeling online backups as quiescent. Select authoritative runtime, inspect approved metadata, record schema/checksum and critical record comparisons.
- Plan independent encrypted off-host storage, restricted identity, a recoverable key, transfer verification, retention and alerts. Keep verification-at-creation distinct from current integrity.
- Draft source-to-target and reverse migration runbook with recovery checkpoints. Avoid live SQLite file copies; use verified backup/restore.
- Set proposed operating targets: daily successful independent copies, maximum 24h disaster-data-loss objective conditional on last successful copy, zero committed-record loss for planned migration, 60min restore objective measured after a replacement host is available. Owner approves or revises targets based on tests.
- **Exit:** synthetic/approved test backup and restore from independent copy verified; documented retention and failure procedure; actual data not activated.

### M7.3 — Isolated Ubuntu rehearsal (not a production move)
- Acquire a short-lived test Linux environment only after confirming cost, access and suitability with owner. A disposable Ubuntu VM/VPS is acceptable; no actual traded ledger or credentials required.
- Clean x86-64 Ubuntu 24.04/Python 3.12 candidate install and transitive resolution, wheel/build and import checks; create reproducible verified lock/manifest after success. Run full tests on target and Mac; record actual versions/results.
- Exercise actual web_app.py in a browser (HTTP and WebSocket, Home, Control Centre, scanner navigation, refresh/reconnection), systemd, locks, ps/lsof, lifecycle/restart, worker interruption, backup restore, fail-closed policy, market calendar/DST/early close/holiday cases.
- Make controlled resource observations (CPU, memory, disk growth, scan duration, responsiveness and backup time). Benchmark supported workload; adjust candidate capacity only with evidence.
- Synthetic market fixtures and optionally owner-approved isolated live market-data paper observations only; no external broker calls. Record limitations and remaining failures.
- **Exit:** target compatibility accepted; no required security/operational checks unknown; actual source remains fenced or independent.

### M7.4 — VPS/PC preparation and controlled deployment
- Choose hosting/hardware after rehearsal evidence and owner approval; decide ongoing cost limit. Secure administrative access, firewall, service account, persistent paths, private tunnel, time sync, independent backups and alert route. Record host identity and exact release.
- Before using authoritative history, confirm source data identity with owner; freeze admissions, safely stop and fence source, inventory, final verified backup, transfer, restore inactive to unused destination, compare critical records, verify quarantine and preflight, confirm source fenced, then explicitly authorize destination.
- Begin with supervised paper-only operation; disable or restrict features not accepted. No actual broker access; no automatic admission. Test reboot, controlled restart, backup and recovery.
- If rollback follows destination writes, reverse-migrate latest verified state after fencing destination; old Mac copy is stale.
- **Exit:** A7 passes. Stable release runs independently of Mac. Capture release commit, host/run identity, access status and operator signoff.

## 5. M8–M10 — Obtain evidence and release

### M8 — Forward performance reporting
First inventory existing Paper Dashboard/Strategy Analysis and Research Laboratory. Reuse them; implement only reporting gaps needed for A8. Define forward cohort, starting balance, approved strategy/settings versions, eligible/admitted/rejected/pending/held/unresolved/closed counts; fill/exit timestamps, size, direction, slippage and costs, data-quality and market-session evidence. Reconcile per-currency accounts and ledger. Compute disclosed metrics with denominators, missing values, and appropriate valuation caveats; do not mix backtest, demo, historical manual and forward cohorts. Export reproducible reports with period and source identity. M8 reporting definition can be planned now; coding stays behind M7 unless a minimal observation contract is an M7 launch blocker approved through change control.

### M9 — Observation programme
- Start evidence on accepted stable release, not continuously changing source. Human approval only. Pre-register baseline profile/settings, universe, observation rules, metrics and review cadence. Record rejected or missed opportunities when evidence is available.
- Suggested initial window 4–8 weeks from deployment, with representative sessions and an owner-approved minimum sample/coverage requirement based on strategy frequency and uncertainty. Extend if sample inadequate; no promise of profitability or preset arbitrary win-rate target.
- Daily health/backup/alert check, weekly reconcile and review, session notes, incident log and controlled downtime drill. Any strategy or material risk-setting change creates a new version/cohort, with reason and observation boundary.
- If no edge or evidence is inconclusive, continue research in separate workspace. Do not promote to auto or live. V1 operational release may be accepted with clearly labeled inconclusive strategy evidence, but automation promotion remains blocked.

### M10 — V1 release
- Resolve mandatory operational release gates. Record exact test/platform evidence, acceptance report, known non-blocking limitations, restore instructions and owner approval.
- Create release tag only after acceptance; protect active release and maintain release notes/rollback plan.
- Treat automation readiness as a separate gate. No external deployment permissions or investment decisions implied.

## 6. Cadence and task checklist

Before a task:
- [ ] Identify milestone/task ID and release objective.
- [ ] Check correct folder, branch, HEAD, clean/known working tree, runtime/service status.
- [ ] Define allowed files, non-goals, test plan, expected results and rollback.
- [ ] Check Codex allowance; avoid redundant audit work.

After a task:
- [ ] Review diff and test assertions (including new code and untracked files).
- [ ] Run focused tests, then full offline suite where implementation changed; keep platform/skip caveats.
- [ ] Confirm no unintended provider/broker calls, orphan processes or protected-data writes; distinguish isolation evidence from direct hashes.
- [ ] Verify applicable manual UI acceptance, source/data protection, whitespace and documentation.
- [ ] Owner validates and commits/pushes scoped files; verify clean state.
- [ ] Update milestone record; do not invent commit/test counts.

Operational cadence once accepted: daily service health, source freshness and backup review; weekly ledger reconciliation, performance/incident report and plan review; monthly restore drill (and before migration). Review time estimates after rehearsal; progress is measured by gates, not dates or test counts.

## 7. Governance and change control

- The owner approved and froze the V1.0 baseline on 20 December 2026. No new phase or target version without explicit agreement.
- Classify proposed work P0 (data loss, safety, unauthorized actions, security, unrecoverable operation), P1 (required release feature/blocker), P2 (useful enhancement), P3 (future idea). P0 can interrupt; P1 only if needed by an existing gate. P2/P3 go to backlog.
- Change request format: ID, reason/evidence, affected gate, alternatives/defer option, impact on schedule/scope/data/security, tests, rollback, owner decision/date.
- Log changes in roadmap and linked backlog; update acceptance criteria only by approved revision, never silently lower safety criteria to finish.
- Avoid branch proliferation; continue feature/server-readiness-v1 for M7 packages unless owner approves another worktree/branch. Use explicit staged files and no implicit merge. Separate feature worktrees for research/options/news until planned release.
- A code review finding is not permission for a new feature. Repair the smallest verified defect and document residual issues.
- External broker or money-related capability is always a separate approval and release.

## 8. Status register (update after each package)

| Date | Task | Evidence / status | Owner decision |
|---|---|---|---|
| 20 Dec 2026 | M6 Control Centre | 7870250, 2,327 reported tests, revised desktop screenshots reviewed | Previously committed |
| 20 Dec 2026 | M7.2A | fe07cdd, 2,335 reported tests; review accepted; Linux rehearsal open | Previously committed |
| 20 Dec 2026 | M7.2B | `00fb7ee` · Independent safety review complete · 2,442 passing tests | Accepted, committed and pushed |
| 20 Dec 2026 | AutoT Master Development Plan V1.0 | Product vision, roadmap, acceptance criteria and backlog | Approved as the change-controlled baseline |
| 20 Dec 2026 | M7.2C | Host Activation and Migration Protection | Approved as the next development task only |
| 21 Dec 2026 | M7.2C | Uncommitted on `7aaef8f` · 397 focused and 2,473 full tests passed · [Synthetic evidence](SERVER_READINESS_V1.md#m72c-local-validation) | Submitted for independent review |
| 21 Dec 2026 | M7.2C review | [Adversarial review](SERVER_READINESS_V1.md#m72c-adversarial-review) · 573 focused and 2,493 full tests passed after corrections · uncommitted on `7aaef8f` | Owner accepted M7.2C within its development scope |
| 21 Dec 2026 | M7.2D | 780 focused and 2,548 full offline tests passed on macOS · synthetic supervisor and V2 maintenance rehearsal | Submitted for independent review |
| 21 Dec 2026 | M7.2D review | [Independent offline review](SERVER_READINESS_V1.md#m72d-independent-acceptance-review) passed after corrections · 848 focused and 2,616 full tests passed · uncommitted on `6ada469` | Independent review passed · A7 blocked |
| 21 Dec 2026 | M7.2D traceability | [All 27 offline requirements verified](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance) · prior 2,616-test result retained | Owner accepted M7.2D within offline scope · M7.2E approved next, not started |

## 9. Immediate next action

M7.2E is the next approved development task and has not started. A7 remains BLOCKED. Production activation, migration, deployment and external broker execution remain unauthorized.

**A7 remains BLOCKED.** Ubuntu validation and operational fencing evidence remain outstanding. Production activation, actual migration, deployment and external broker execution remain unauthorized.
