# AutoT — Product Vision and Release Charter

**AutoT Master Development Plan V1.0** · **Approved 20 December 2026** · Owner Sreedev Puthanveettil

**Implementation checkpoint** · `feature/server-readiness-v1` · uncommitted changes on `6ada469` · 2,616 passing offline tests

**M7.2B** — Accepted, committed and pushed.

**M7.2C — Host Activation and Migration Protection** · Owner accepted the development scope after [independent review and corrections](SERVER_READINESS_V1.md#m72c-adversarial-review).

**M7.2D — Coordinated Maintenance** · [Owner accepted the offline development scope](SERVER_READINESS_V1.md#m72d-requirements-traceability-and-owner-acceptance). A7 remains BLOCKED.

**Next approved development task** · M7.2E — Linux supervision, private access and monitoring · Not started.

Approval covers the development plan only. Release, deployment, migration and trading require separate authorization.

## 1. Mission

Build AutoT into a reliable, understandable and evidence-driven trading and investment platform. It should discover market opportunities, explain their supporting and contradictory evidence, evaluate risk, support deliberate decisions, execute only authorized actions, track positions and outcomes, and make performance measurable.

The immediate goal is not maximum functionality or guaranteed profits. It is a stable, supervised US-equity swing paper-trading workflow that can be operated independently of the development machine, with auditable outcomes and reliable recovery.

## 2. Product principles

1. Safety and data integrity take precedence over convenience and speed.
2. Evidence, not isolated winning trades or software test counts, determines strategy quality.
3. Separate research, simulated execution, external demo execution and live execution; never silently promote results or permissions between them.
4. Fail closed when configuration, data, authorization, ownership or recovery evidence is insufficient.
5. Preserve historical records, raw precision, saved strategy/settings versions and audit trails.
6. Keep user-facing explanations simple; expose full evidence and limitations on demand. Missing is not zero; stale is not live.
7. Use consistent timestamps, exchange sessions, quote units, currency and costs.
8. Prefer a small, modular, observable system before distributed infrastructure.
9. No release or strategy change is authorized merely by successful tests, a green health indicator or a successful preflight.
10. The owner approves scope, deployment, data migration, strategy promotion and external trading separately.

## 3. Release ladder (do not combine releases)

| Release | Primary deliverable | Entry gate | Exit gate |
|---|---|---|---|
| V1.0 | Supervised US-equity swing paper trading: ranked scans, human trade approval, automated simulated monitoring, reliable server operation and performance evidence | Current accepted foundations | All mandatory V1 acceptance criteria; representative forward observations documented; limitations signed off |
| V1.1 | Automated paper admission under explicit strategy versions, eligibility, exposure limits, idempotency, pause/kill controls and operator oversight | V1.0 release and reconciled evidence | Dry-run/shadow comparisons, supervised trials and a versioned acceptance plan; no unauthorized admissions |
| V1.2 | Supervised external broker workflow, starting in a separately isolated demo environment and only later explicit live approval | V1.1 evidence and separate authorization, broker/contract/regulatory/security review | Broker reconciliation, order lifecycle and failure tests; distinct demo/live approvals and restricted operator workflows |
| V2.0 | Controlled automated live trading | Independently approved live operating and strategy evidence, exposure controls, incident drills, applicable compliance review | Separate live release acceptance; actual results and limitations tracked; never assume profitability |
| V3.x | Broader opportunities: long-term investment research, Indian and other markets, options, day trading, news intelligence, advanced automation and potential commercial product | Product-specific design, data rights, suitability, operational and applicable regulatory review | Each capability has its own scope, data, risk, backtest, paper and authorization gates |

These version names are product milestones, not an assertion of readiness or guidance to invest. Future releases may be subdivided through the formal change process; never introduce live functionality as a shortcut.

## 4. Frozen V1.0 scope

**In:** US-equity swing scanning and ranking; strategy explanations and saved evidence; existing backtests and signal research; supervised internal simulated trades; account and portfolio risk; chronological fills/exits/recovery; exchange scheduling; paper monitor; existing notifications where approved; data integrity, backups and recovery; read-only Control Centre, scan progress, and existing research access; private single-operator Linux deployment; reproducible paper reporting and evidence review.

Existing BUY/SELL semantics and profiles are retained only as supported by the internal paper engine. Unsupported instruments, directions, data or order types must not be treated as eligible. Existing historical real-trade journaling remains separate from simulated records. External demo/live orders, broker credential transfer and broker execution are out of scope.

**Out:** automatic trade admission, external broker calls in server paper-only mode, new strategies and optimization for release, public internet dashboard, multi-user access, new markets/options/intraday/spread betting, news trading, commercial subscriptions, local AI hosting, platform rewrites, cosmetic redesign, and dashboard lifecycle buttons unless a documented release blocker requires a scope change.

## 5. Target users and workflows

Initial user: Sreedev, a single authorized operator. Primary flow: scan → review ranked evidence → choose or reject a paper opportunity → confirm an internal simulated trade → monitor pending/open/held/closed states → review outcome and data limitations → compare saved observations → approve any future strategy version deliberately. The scanner must not place a trade automatically in V1.0.

Operational flow: check runtime identity/health/backup and schedule → review restrictions → authorize appropriate maintenance → perform controlled recovery when needed. A disabled scanner, unavailable provider evidence or unknown dispatcher liveness must be presented accurately.

## 6. Design decisions

- Mac: development, offline regression, research, review; not the default always-on execution host.
- Initially one Linux x86-64 VPS or dedicated PC; native Python, systemd, persistent local SQLite, private access. Ubuntu 24.04/Python 3.12 are candidates pending validation, and 2 vCPU/8 GB/100 GB are a candidate capacity, not verified.
- Keep existing worktrees and research evidence independent; no implicit merging or runtime sharing.
- Existing Mac service manager remains supported; Linux systemd will be the intended process owner, not a nested supervisor.
- Off-host backup, restoration, controlled ownership and operator authorization precede migration of authoritative data.
- Fresh synthetic/disposable server rehearsal may occur before production migration, but it does not authorize an authoritative runtime.
- All deployment/security/compliance assumptions must be checked against the actual target before external access or live execution.

## 7. Governing documents

- [AUTOT_MASTER_ROADMAP.md](AUTOT_MASTER_ROADMAP.md): execution order, ownership, change policy and progress.
- [AUTOT_V1_ACCEPTANCE.md](AUTOT_V1_ACCEPTANCE.md): measurable release gates and evidence.
- [AUTOT_DEVELOPMENT_BACKLOG.md](AUTOT_DEVELOPMENT_BACKLOG.md): deferred ideas and defects.

When these documents conflict, stop for owner review rather than silently expanding scope. The acceptance document defines minimum release gates; the roadmap controls order; the vision defines scope.
