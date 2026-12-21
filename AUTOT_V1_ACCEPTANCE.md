# AutoT — V1.0 Acceptance Criteria

**AutoT Master Development Plan V1.0** · **Approved 20 December 2026** · Owner Sreedev Puthanveettil

**Implementation checkpoint** · `feature/server-readiness-v1` · uncommitted changes on `6ada469` · 2,616 passing offline tests

**M7.2B** — Accepted, committed and pushed.

**M7.2C — Host Activation and Migration Protection** · Owner accepted the development scope after [independent review and corrections](SERVER_READINESS_V1.md#m72c-adversarial-review).

**M7.2D — Coordinated Maintenance** · [Owner accepted the offline development scope](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance). A7 remains BLOCKED.

**Next approved development task** · M7.2E — Linux supervision, private access and monitoring · Not started.

**Release scope** — Supervised US-equity swing paper trading. Approval establishes the criteria. Each release gate still requires its own evidence.

## Rules for acceptance

- Mark PASS only with evidence for the relevant release commit and environment. Use FAIL, NOT TESTED, BLOCKED or N/A (with approved reason) otherwise.
- Existing passing tests are supporting evidence, not proof of Linux behavior, strategy performance or live trading readiness.
- All mandatory gates must pass before operational release. Unavailable critical evidence is not a pass. Known noncritical limitations require recorded owner acceptance.
- Document each gate's evidence: commit, test command/platform/results, fixture or runtime identity, observed result, log/report reference, date and reviewer. Never publish secrets or actual sensitive account data.
- Keep operational acceptance distinct from strategy promotion; automatic paper and external trading remain disabled in V1.0.

## A1 — Scan and strategy correctness
- [ ] Supported US-equity universe and symbol handling; market/session timing, data source, period and interval recorded.
- [ ] Missing/duplicate/invalid/nonfinite/stale data handled explicitly; no fabricated signals, candle histories or scores.
- [ ] Saved scan ordering, reasons, profile/version, diagnostics and display limits preserved. Scan progress and navigation behave during running and completed scans.
- [ ] Ranking, decision, risk/reward and backtest outputs reproduce on fixed inputs; tested BUY/SELL/unsupported direction handling and invalid data paths.
- [ ] Manual and scheduled scan identities and jobs do not duplicate admitted work; missed-slot calendar behavior documented.

## A2 — Paper execution and ledger
- [ ] Human must approve each new internally simulated trade; no automated admission.
- [ ] Pending/open/held/closed/cancelled/review and associated event/history counts reconcile with ledger.
- [ ] No duplicate fills, closes, trade IDs or events during repeated jobs, restart or interruption.
- [ ] Completed bars processed chronologically across account; same-timestamp funding rule, fill-before-exit policy and conservative treatment of missing history verified.
- [ ] Slippage/cost, fill price, currency/quote unit and risk calculation evidence retained; no fabricated execution.
- [ ] Recovery, holds, provider gaps and malformed history fail safely; unresolved reviews block affected operations as designed; no silent alteration of historical records.
- [ ] Manual journal, backtest, demo, and simulated forward records remain distinct.

## A3 — Portfolio and account risk
- [ ] Approved paper settings and version retained with trades; validate eligibility, sizing, maximum risk/size, reservations, pending commitments, exposure, available currency and fill-time admission.
- [ ] Reconcile balances, realized/unrealized values when supported, and fees; do not aggregate unsupported FX conversion.
- [ ] Changes to settings and manual confirmation remain audited; stale drafts and conflicting changes rejected or refreshed.
- [ ] No admission bypass due to workspace navigation, multiple sessions, duplicate submission or incomplete data.

## A4 — User interface
- [ ] Actual dashboard browser session at intended runtime; Home, Scanner, Paper Trading, Control Centre, Settings, System Health and Research Laboratory navigation; refresh, return, errors and saved outcomes.
- [ ] Scan status visible during workspace switches; paper draft/confirmation and evidence identities preserved.
- [ ] Technical evidence, original exports, risk and chart data preserved; unavailable values/invalid geometry handled.
- [ ] Runtime/checkout identity, service health snapshot timestamp, configured vs observed status, backup/recovery/authorization distinctions display correctly; no misleading green readiness indicator.
- [ ] Desktop dark/light and narrow/mobile layout checked for essential controls; noncritical cosmetic issues may be accepted if documented.
- [ ] Server paper-only mode restricts broker access at both interface and backend.

## A5 — Research and reproducibility
- [ ] Original historical research and saved outputs untouched; read-only research sources verified or integrity explicitly unavailable, never asserted without checking.
- [ ] Repeatable historical simulation with saved configurations, data quality, costs, matched comparisons, unresolved outcomes and forward-validation separation.
- [ ] Dynamic profiles/horizons, timestamp/source mismatch warnings and exports retain raw evidence. Advanced requests bounded and explicit.
- [ ] No future leakage intended; test versioned data/time alignment and known limitations. Backtest outcomes not represented as forward outcomes.
- [ ] Research development is isolated from production runtime; any new strategy variant enters backlog unless approved under change control.

## A6 — Runtime safety and local operations
- [ ] Verify environment-selected persistent paths; no implicit repository fallback for server; inventory required and optional databases and identity witnesses.
- [ ] Preserve broker quarantine and fail-closed recovery, no arbitrary PID trust, no force killing or lock deletion as automatic recovery.
- [ ] Backup verification and isolated restore tests include active SQLite/WAL consistency, manifest/schema/integrity/unknown-inventory refusals, legacy supplemental handling and failure cases.
- [ ] Verified safe shutdown/restart and partial refusal behavior; no unowned child cleanup assumptions.
- [ ] Actual historical runtime and other worktrees preserved via isolation, explicit scope and, where appropriate/authorized, before/after evidence.

## A7 — Server readiness and operations (mandatory release blocker)
### 7.1 Deployment and ownership

**Gate status — BLOCKED.** M7.2B supplies offline evidence for strict preflight and broker isolation. The owner accepted M7.2C within its development scope after independent review of synthetic host activation, inactive restore and supervised migration. The owner accepted M7.2D within its offline development scope after independent review and requirements tracing. Ubuntu and operational fencing validation remain outstanding. A successful preflight grants no authority to start operations. All checks below remain subject to release-specific verification.

- [ ] Strict server intent, canonical external runtime/backup paths and valid profile enforced at supported startup/worker paths. Missing/malformed/corrupt/incompatible/unclassified stores refuse as appropriate before operational initialization; diagnostics do not intentionally mutate durable records.
- [ ] Preflight cannot grant activation; host-local controls, inactive restore, revocation and single-authoritative-host procedure independently tested. State residual trust assumptions; independent hosts/local filesystem locks cannot prove mutual exclusion. Require fencing evidence before migration and acceptance of supervised boundary or independent enforcement.
- [ ] Actual source and destination identities explicitly authorized; no accidental copying of test runtime as authoritative; backup/restore inventories and committed records match. Rollback before and after destination writes demonstrated in isolation.
- [ ] No broker credentials transferred; client/account/quote/order/close/identity adoption blocked in paper-only deployment; verify transport spies zero prohibited calls and historical broker data untouched.

### 7.2 Target compatibility and supervision
- [ ] Clean Ubuntu candidate/Python candidate install with verified compatible dependencies, lock or reproducible wheel manifest; full offline tests on target and Mac with platform-specific skips justified.
- [ ] Linux native process/listener, locks, UNIX sockets, descriptors, permissions and local SQLite tests; actual browser WebSocket rendering with intended profile and systemd.
- [ ] systemd service user, explicit configuration, loopback port, bounded restart, safe stop/recovery and cgroup worker lifecycle confirmed; no new orphan test supervisors, duplicate scheduling or automatic admission.
- [ ] Simulated restart/reboot, provider failure, missing history, stalled progress and disk/backup failure cases have actionable evidence; recovery does not cause look-ahead, duplicate fills or silent data loss.
- [ ] DST, holidays, early closures, UTC timestamps and exchange-aware schedule tested.
- [ ] Candidate capacity benchmarked for admitted workload: scan time, CPU, memory, disk growth, UI response, backup duration. Owner records acceptable measured thresholds and headroom before choosing runtime size.

### 7.3 Access, backup and operational acceptance
- [ ] Private remote dashboard access tested; loopback-only listener; public external port blocked; actual SSH/firewall/service-account controls reviewed; secrets outside Git and sanitized logs.
- [ ] Verified backup transfer to independent encrypted storage, key recovery and isolated restore from that copy proven before authoritative migration; separate access identity and retention/failure alerts reviewed.
- [ ] Backup freshness and verified-at-creation vs fresh recheck clearly recorded. Proposed daily-copy/24h loss/60min restoration targets agreed and measured; actual limitations disclosed.
- [ ] Coordinated maintenance and source fencing; no unsafe stop with active work; partial failure/restart recovery and reverse migration documented and exercised.
- [ ] Owner authorizes release host and exact commit; operational runbook records startup, status, diagnostics, pause/hold, backup, safe stop, recovery and incident contacts. No live broker execution.
- [ ] Representative initial supervised service run with successful scan and paper monitor cycle evidence (including no-work/disabled cases correctly interpreted); observed provider/data limitations documented.

## A8 — Forward performance evidence
Metrics must use an identified cohort and observation window. Report all denominators, costs, missing/unresolved data and limits. Do not force a value when evidence insufficient.
- [ ] Starting balance and cohort/profile/settings identifiers; date range, currencies, data source and time basis.
- [ ] Count scanned opportunities, eligible/admitted/rejected and closed/pending/open/held/unresolved; track reasons, selection, exclusions and data coverage when saved.
- [ ] Wins/losses/breakevens among eligible closed trades; win rate with denominator; net realized return/P&L after modeled costs; gross profit/loss and profit factor (undefined if no losses, as appropriate); mean and median return; expectancy on documented unit/denominator.
- [ ] Account equity/drawdown only when supported by time-consistent marks and known external flows; report unrealized exposure and capital use with valuation coverage, risk and missing marks. Do not convert currencies without known rates.
- [ ] Planned vs actual entry/exit/risk/reward, stop/target/other exits, slippage, holding duration and performance by profile/direction/market context where sample supports it.
- [ ] Reconcile account and ledger totals; export reproducible saved evidence (versions and time windows); report sample uncertainty and separate backtest vs forward and completed-only vs unresolved.
- [ ] Periodic report is accessible to operator; reporting does not change trading logic or promotion.

## A9 — Observation and review
- [ ] Owner approves study protocol before observation: universe, strategy/profile and settings, data and session policy, simulated costs, decision policy, initial balance and report schedule.
- [ ] Initial observation window proposed 4–8 weeks; set minimum meaningful trade count and coverage before evaluation based on expected frequency and uncertainty; extend if not met. Do not choose retrospectively to favor results.
- [ ] Record daily health and backup checks, weekly performance/ledger review, rejected/missed signals where evidence exists, downtime, incident and recovery outcomes.
- [ ] Segment observation when version/settings changes; no selection or retrospective edits hiding adverse outcomes.
- [ ] No critical unresolved operational defects. Complete deliberate downtime/recovery and restore rehearsal. Investigate material differences from expected execution.
- [ ] Assess strategy evidence honestly: sufficient/insufficient sample, uncertainty, costs, drawdowns, coverage and regime limitations. Operational release may state inconclusive strategy results; no automated strategy promotion unless separately approved with evidence.

## A10 — Release signoff
- [ ] All mandatory operational gates A1–A9 satisfied or explicitly N/A with justification consistent with scope; no critical/high release blockers.
- [ ] Exact branch/commit, verified tag after signoff, test report, manual acceptance, known limitations and rollback source documented.
- [ ] Owner signs release, deployment and maintenance instructions, backup/restore evidence, data segregation and paper-only restrictions.
- [ ] V1.1 automation scope and gates separately drafted and approved; V1.2+ broker/live risk, security, legal/compliance and provider terms review required before promotion.
- [ ] Final operating checklist and handover stored with release.

## Evidence template

| Gate | Status | Commit / environment | Evidence reference | Date / reviewer | Limitation / decision |
|---|---|---|---|---|---|
| A7.1 | BLOCKED | `00fb7ee` · macOS arm64, Python 3.14.5 | [M7.2B safety review](SERVER_READINESS_V1.md#phase-2b-independent-safety-review) · 2,442 passing tests | 20 December 2026 · Plan approval | Host activation, fencing and migration evidence outstanding |
| A7.1 | BLOCKED | Uncommitted M7.2C on `7aaef8f` · macOS arm64, Python 3.14.5 | [Offline handover and reversal](SERVER_READINESS_V1.md#m72c-local-validation) · 2,473 passing tests | 21 December 2026 · Implementation only | Independent review, supervised trust acceptance and target verification outstanding |
| A7.1 | BLOCKED | M7.2C review on `7aaef8f` · uncommitted · macOS arm64, Python 3.14.5 | [Adversarial review](SERVER_READINESS_V1.md#m72c-adversarial-review) · 2,493 tests passed | 21 December 2026 · Codex offline review | Owner accepted the M7.2C development scope only. Operational fencing and target verification remain outstanding. |
| A7.3 | BLOCKED | Uncommitted M7.2D on `6ada469` · macOS arm64, CPython 3.14.5 | [Maintenance review](SERVER_READINESS_V1.md#m72d-independent-acceptance-review) · 2,616 passing offline tests | 21 December 2026 · [Owner accepted offline scope](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance) | Operational fencing, actual supervisor and Ubuntu validation outstanding |

Do not mark a gate passed merely because a task has an implementation report. Evidence must match the scope of the gate.
