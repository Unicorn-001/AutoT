# AutoT — Controlled Development Backlog

**AutoT Master Development Plan V1.0** · **Approved 20 December 2026** · Owner Sreedev Puthanveettil

**Implementation checkpoint** · `feature/server-readiness-v1` · uncommitted changes on `6ada469` · 2,616 passing offline tests

**M7.2B** — Accepted, committed and pushed.

**M7.2C — Host Activation and Migration Protection** · Owner accepted the development scope after [independent review and corrections](SERVER_READINESS_V1.md#m72c-adversarial-review).

**M7.2D — Coordinated Maintenance** · [Owner accepted the offline development scope](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance). A7 remains BLOCKED.

**Next approved development task** · M7.2E — Linux supervision, private access and monitoring · Not started.

The owner approved this backlog as part of the plan. Deferred items remain subject to change control.

Only active milestone tasks may enter implementation. This register is not authorization to start a task or trade. Use the [Master Roadmap](AUTOT_MASTER_ROADMAP.md) for execution order.

## Priority definitions

P0: safety, data loss, security, unauthorized operation or unrecoverable state; interrupts only with evidence and review.
P1: release-blocking requirement already within approved V1 scope.
P2: beneficial improvement; defer unless approved as a true existing gate blocker.
P3: future product scope, no implementation in V1.

## Current and planned V1 work

| ID | Priority | Item | Milestone | State / next step |
|---|---|---|---|---|
| SR-2B | P0 | Strict profile/preflight, startup and broker isolation independent review | M7.2B | Accepted, committed and pushed at `00fb7ee` · 2,442 passing tests |
| SR-2C | P0 | Host activation, inactive restore, trusted launch and source fencing / supervised cutover | M7.2C | Owner accepted the development scope after five review findings were corrected. 2,493 passing offline tests. A7 remains BLOCKED. |
| SR-2D | P0 | Reusable Linux maintenance, safe shutdown/restart, active work coordination | M7.2D | Owner accepted the offline scope · 848 focused and 2,616 full tests passed · A7 remains BLOCKED |
| SR-2E | P0/P1 | Harden supervision, private access, lifecycle, cgroup workers, health/progress, logs and disk | M7.2E | Next approved development task · Not started |
| SR-2F | P0 | Verified off-host backup/restore, key and retention policy, legacy supplemental compatibility | M7.2F | Queued |
| SR-ID | P0 | Confirm authoritative forward runtime and distinguish test, historical, research cohorts | M7.2C/F/4 | Metadata and owner verification before migration |
| SR-3 | P1 | Clean Ubuntu/Python candidate dependencies, reproducible lock, full regression, actual browser/systemd | M7.3 | Pending Linux rehearsal |
| SR-CAP | P1 | Resource benchmark (CPU/memory/disk/scan time/backup latency) and hosting cost decision | M7.3/4 | Pending data |
| SR-4 | P0/P1 | Private server setup, verified cutover, recovery and rollback | M7.4 | Blocked until preceding gates pass |
| PERF-01 | P1 | Inspect current dashboard/strategy analysis; fill forward reporting gaps only | M8 | Pending scope review |
| FWD-01 | P1 | Freeze observation protocol and initial cohort; supervised paper observation | M9 | Pending stable deployment |
| FWD-02 | P1 | Weekly evidence, incident log, reconciliation and downtime/recovery verification | M9 | Pending |
| REL-01 | P1 | V1 acceptance record, versioned release, operator runbook | M10 | Pending |

## Known follow-up defects and limitations (triage; not independently verified)

| ID | Priority | Finding | Disposition |
|---|---|---|---|
| K-01 | P1 | Linux Python 3.12 install, Linux-only dependencies, wheels/builds and native process behavior unverified | SR-3 |
| K-02 | P0 | Local locks cannot independently fence separate hosts; activation remains disabled | SR-2C; honest residual boundary |
| K-03 | P0 | Missing authoritative runtime confirmation; separate historical and test runtimes exist | SR-ID; do not copy by directory-name inference |
| K-04 | P1 | Dashboard supervisor ownership, deployment role, independent notification liveness and market-bar freshness may be unavailable | Preserve honest indicators; only required evidence addressed in SR-2E/M8 |
| K-05 | P1 | No historical account-wide capital journal; inconsistent historical frontier may block recovery | Preserve fail-closed behavior; only reopen if required to operate/recover V1 safely, otherwise deferred |
| K-06 | P1 | Large chronological catch-up can hold SQLite write lock; unknown target capacity | Benchmark, handle real blocking errors in M7, no speculative redesign |
| K-07 | P1 | Legacy CSV/JSON may block quiescent backup | SR-2F inventory and appropriate verified method |
| K-08 | P2 | Previously abandoned childless test supervisors whose runtime disappeared; inactive socket paths | Verify current state; do not force-kill or remove locks; normal host restart if needed and safe; prior test cleanup fixed |
| K-09 | P2 | Light/mobile theme not fully manually accepted | A4 check; fix only essential control/accessibility issues |
| K-10 | P2 | Research preview truncation/file size cap, memory parsing and freeze integrity unavailable | Retain explicit limitations; avoid new engine/UI changes in V1 |
| K-11 | P2 | Legacy research home paths / packaged release version fallback | Address only if necessary for intended deployment; otherwise defer |
| K-12 | P1 | Broker/profile safety trust depends on launch environment and controlled operator | SR-2B documented and tested the profile. SR-2E must establish server intent independently of optional configuration and test the trusted launcher. |

## Deferred enhancements — not authorized for V1

| ID | Priority | Idea | Target / prerequisite |
|---|---|---|---|
| AUTO-01 | P3 | Automated paper-trade admission with strategy-specific eligibility, portfolio gating, cooldown, idempotency and pause controls | V1.1; forward evidence |
| AUTO-02 | P3 | Shadow operation, supervised automation and outage/duplicate testing | V1.1 |
| BROKER-01 | P3 | Broker demo client verification, account/positions, mapping units, order state reconciliation and idempotent execution | V1.2 explicit scope and authorization |
| BROKER-02 | P3 | Supervised real-money broker actions, manual confirmation and restrictive execution controls | V1.2 separate live approvals, provider/security/compliance review |
| LIVE-01 | P3 | Automated external trading, loss/exposure limits, independent stop and incident controls | V2.0, evidence and approved live acceptance |
| STRAT-01 | P2 | Refine stop/target policies, ATR and delayed entry; analyze missed moves and stop-outs | Isolated research, versioned out-of-sample evaluation; no unreviewed V1 production change |
| STRAT-02 | P3 | New technical indicators, regime-adaptive strategies, portfolio optimization | Future research milestones |
| OPS-UI | P2 | Dashboard start/stop/restart/backup actions | After M7; authorization, ownership and dashboard self-stop design; only if owner prioritizes |
| OPS-ADV | P2 | Boot persistence for Mac, advanced watchdogs, richer diagnostics and auto-log rotation beyond V1 requirements | Post-V1; prefer server supervision now |
| NEWS-01 | P3 | News/event intelligence, market sentiment, source lineage and historical event studies | Separate existing worktree; research-only initially |
| OPT-01 | P3 | Options research, chains/Greeks, multi-leg simulated trades, volatility/risk models | Separate options worktree; dedicated acceptance and data requirements |
| MARKETS-01 | P3 | Indian/other equities, broker suitability mapping, exchange/currency/quote units | After US-equity scope; market-specific review |
| INTRA-01 | P3 | Day trading, spread betting and other execution modes | Dedicated data, latency, risk and product acceptance |
| INVEST-01 | P3 | Long-term investment research, fundamentals, allocation and separate portfolios | Separate product scope; no mixing with swing paper cohort |
| MOBILE-01 | P3 | Native mobile app, richer remote access | Private browser/tunnel sufficient initially |
| AI-01 | P3 | Local AI/LLM-assisted research, additional hardware or GPU hosting | New privacy, evidence and resource assessment |
| COMM-01 | P3 | Multi-user/commercial subscription, public frontend, authentication, tenancy, data licenses and legal review | Independent product/release; no public V1 dashboard |
| ARCH-01 | P3 | Containers, PostgreSQL, distributed worker infrastructure | Only if measured capacity or product need justifies architecture change |

## New issue/change request template

ID / date / reporter:
- Finding and reproducible evidence:
- Priority and affected release acceptance gate:
- Smallest corrective scope:
- Alternatives, including defer:
- Expected impact, safety/data risks, operational interruptions:
- Test/recovery/rollback requirements:
- Owner decision (approve/reject/defer) and date:
- Acceptance evidence and commit:

## Rules

Add a backlog record when a new idea or defect is raised. Do not promote P2/P3 into V1 to fill time or consume available Codex credits. No roadmap expansion without owner approval. P0 findings may block release immediately; remedy is reviewed and tracked. Remove or close entries only with evidence and explicit disposition; leave the record for traceability. Weekly review determines ordering inside approved scope; no new development sprint while an active package is awaiting safety review unless owner approves a documented exception.
