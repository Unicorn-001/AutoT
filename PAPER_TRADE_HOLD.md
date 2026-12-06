# Paper Trade Hold and Isolation V1

Implemented on `feature/paper-monitor-scheduler-v1`, baseline `351110c`.

## Architecture

An operational hold isolates an explicitly selected, unfilled `PENDING_ENTRY`
paper trade. It does not change its status, immutable signal snapshot, execution
state, historical evidence, or recovery authorization. Open positions cannot be
held. Pending reservations continue to consume capital, portfolio stop risk and
position slots through the existing accounting and risk paths.

`paper_trade_holds` stores the current isolation record separately from execution
state. `paper_hold_events` stores an append-only HOLD/RELEASE history with trade
ID, before/after revision, reason, UTC timestamp, operator label and unique
authorization key. Both tables belong to the paper ledger and are created by its
normal transactional schema initialization. No existing trade needs alteration
for migration.

`Ledger.authorize_hold` requires `confirmed=True`, the reviewed trade ID and
revision, action (`HOLD` or `RELEASE`), nonempty reason/operator/key. A reused key
returns its original receipt only when the entire request matches. A changed
request or stale revision is rejected. A replay after release returns the old
receipt and does not reactivate the hold. Distinct concurrent requests against
one revision cannot both succeed.

Authorization takes the same cross-process update lock as manual and scheduled
monitor passes, then a SQLite `BEGIN IMMEDIATE` transaction. The hold record,
revision increment and audit event commit together or roll back together. A hold
submitted during a pass waits; if that pass changes the trade, the operator must
review and confirm the new revision. Once authorization completes, subsequent
monitor passes skip the trade before calendar or provider calls. General ledger
updates reject held trades, including stale workers and evaluator callbacks.
Recovery authorization also refuses to mutate a held trade.

## Operation

In Paper Trading, expand the pending trade's details. Review its ID, revision,
execution evidence and reservations. Enter a hold reason, tick the explicit
confirmation checkbox, then choose **Place on hold**. There is no automatic hold
policy. The action preserves outstanding review warnings.

The dashboard displays held count, reason, timestamp, reserved capital and stop
risk by currency, and the hold audit history. The confirmation form is keyed to
trade ID, revision and action. It records the local UI operator label; this is
an operational confirmation boundary, not a multi-user identity system.

To release, review the current trade and audit history, enter a release reason,
tick the fresh explicit confirmation and choose **Release hold**. Release changes
only isolation and revision. The next ordinary pass must still pass calendar,
historical account recovery, bar verification and fill-time risk checks. Release
is not historical recovery permission and never repairs or manufactures evidence.

## Monitor and health semantics

Held trades are omitted from `trades_considered` and returned processed-trade
results. Each run's `summary_json` records `held_trade_ids`, `held_count`, and
`operational_status`. A successful pass with holds uses `SUCCESS` for existing
run/notification compatibility and `HEALTHY_WITH_HOLDS` for operational status.
A successful clear pass uses `CLEAR`; an empty clear ledger retains `NO_WORK`.
Errors and warnings on monitored trades still produce FAILED/PARTIAL.

System Health displays held count, active monitoring count (pending plus open
minus held), all outstanding review warnings, and monitor operational status.
A live, timely monitor with holds is `HEALTHY_WITH_HOLDS`; stopped processes,
stale heartbeats and genuine run failures retain their existing precedence.
Historical failures remain visible. Healthy with holds does not mean every
trade's underlying execution problem has been resolved.

Holds do not emit recurring provider/execution failure events or hold messages.
Their durable audit is the notification of the action in the UI. Existing
transition-based monitor health notifications can report recovery once; repeated
identical held cycles do not enqueue duplicate messages. Provider recovery still
requires actual processing evidence.

## Backup, restart and transaction protection

Existing backup/restore copies complete SQLite snapshots and verifies their
checksums, schemas, integrity and foreign keys. Consequently both hold tables,
their append-only triggers, revision changes and audit events travel together;
no export allowlist or backup format change is needed. Old backups remain valid
and receive the empty hold tables on normal ledger initialization. Restores only
target new directories, as before.

Tests cover restart reconstruction, full backup/restore, duplicate and competing
authorizations, write failure rollback, append-only audit protection, provider
cycle serialization, blocked execution, preserved reservations, independent
trade progress, genuine failures, release safety, and unchanged recovery gates.

## Limitations and deployment

V1 supports pending paper entries only. There is no expiry, bulk authorization,
automatic isolation, broker integration or open-position hold. Holding a trade
does not free resources. An operator may need to wait for an in-progress monitor
pass before a hold can be recorded.

The trusted local application and filesystem boundary is unchanged: anyone with
arbitrary SQL write access can circumvent application authorization. The operator
label is not authenticated identity. Use the existing trusted deployment access
controls. Do not run older application binaries against a ledger containing
active holds: older monitors do not understand isolation. Stop old workers before
deploying this version; do not downgrade while holds remain active.

The actual PHM trade `55c9f65c-8327-4375-9cfd-c9002044d0aa` has not been held,
released or otherwise modified by this implementation. Production stores have
not been opened through migrating constructors. Validation uses isolated test
ledgers; production integrity is checked on temporary copies with before/after
SHA-256 comparisons of database files and sidecars. No production recovery was
authorized and no broker orders or trading/risk settings were changed.

Recommended commit scope: hold persistence and authorization, monitor/health
projections, Paper Trading confirmation UI, focused regression tests, updated
health UI expectations, and this document as one feature commit. Deployment and
any actual trade authorization are separate operational actions.

## Validation results

- Focused hold, UI, monitor, recovery, backup, portfolio risk, fill-time risk and
  notification regression run: **249 passed**.
- Full suite: **1,730 passed**.
- `venv/bin/python -m pip check`: no broken requirements.
- `git diff --check`: clean.
- All **16** production database/sidecar SHA-256 hashes unchanged; integrity and
  foreign-key checks passed on temporary copies of all production databases.
- PHM independently verified on a temporary copy: `PENDING_ENTRY`, revision 20,
  no fill, review required. No operational hold was applied.
- No staging, commit, push or production schema migration performed.

There are no implementation/test blockers. PHM's historical execution problem
remains unresolved; this feature provides isolation only after a separate,
explicit authorization. Before deploying, stop any older monitor processes.

## Final pre-commit safety review

All 11 changed files were reviewed against `351110c`: the hold module, ledger,
execution service, paper monitor, Paper Trading UI, health projection, health UI,
hold tests, hold UI tests, existing health tests, and this document.

The scheduled monitor, manual update and restart catch-up all use
`PaperTradingService.update_positions`. The update lock covers provider work and
persistence; hold authorization takes that same lock. The ledger independently
checks the persisted hold under `BEGIN IMMEDIATE` before running an evaluator.
If a direct ledger execution transaction wins first, a pending hold request sees
a changed revision and fails; if the hold wins first, execution is rejected.
Cancellation and manual-close entry points cannot remove or execute a held trade.
Confirmation replay returns the existing held trade. Recovery authorization does
not mutate a held trade. The private `_update_positions` helper is not a supported
external entry point; all repository callers use the locking public method.
`evaluate_bars` is a pure calculation, not a persistence or order-submission path;
its result cannot bypass the ledger hold check.

The legacy `PaperTrader`/`PaperExecution` classes operate on separate broker or
portfolio objects and do not read this prospective ledger or its trade IDs.
A hold is specific to one ledger trade, not a symbol-wide prohibition on separate
new paper decisions or a broker-account control.

Performance totals continue to include only CLOSED trades. A held entry remains
PENDING_ENTRY with no fill, P&L outcome or actual-fill return; it is not a winner,
loser, breakeven or cancellation. Hold details/audit are shown in pending-trade
details, independently of the execution journal. Pending capital, position slots
and stop-risk exposure remain unchanged. Legacy databases without hold tables
can be read by status diagnostics and receive empty hold tables on initialization
without rewriting existing trade, account or audit rows.

Health precedence remains: current provider/execution failures produce
FAILED/PARTIAL and ATTENTION for a live monitor, regardless of holds. Healthy
clear monitoring is HEALTHY while updating or IDLE while waiting; healthy held
monitoring is HEALTHY_WITH_HOLDS. A stopped process is STOPPED, not healthy;
historical failed runs remain visible in Recent warnings / errors. Outstanding
review warnings include held trades and are not cleared by isolation.

### Exact PHM UI procedure (documented only; not performed)

1. During deployment, stop all old paper-monitor processes and old UI/server
   processes capable of manual updates, including any supervisor that would
   restart them. Deploy the reviewed version and restart those processes from
   that version using the same intended `AUTOT_DATA_DIR`. Do not run an old
   checkout or downgrade while active holds exist. Old workers lack the hold
   guard; the restriction is operational, not an automatic version interlock.
2. Open **Paper Trading**. Under **Pending Entries**, expand
   **Details / actions · PHM · 55c9f65c-8327-4375-9cfd-c9002044d0aa**.
3. Verify that exact trade ID, `PENDING_ENTRY`, no fill, the historical review
   evidence, and the current displayed revision. Revision 20 was the last
   inspected production value, not an authorization for a future action. Review
   current account and portfolio exposure before proceeding. If it is OPEN,
   do not attempt a V1 hold.
4. In **Hold reason**, enter:
   `Isolate unresolved PHM historical execution review from routine monitoring; retain all evidence, capital and portfolio risk reservations. No historical recovery authorization.`
5. Only after reviewing that trade and revision, tick
   **I explicitly confirm place on hold for this trade and revision**, then
   click **Place on hold** once. This is the separate production authorization;
   this review has not provided or executed it.
6. If the revision changes or the request is rejected, reload, inspect the new
   evidence and revision, and confirm afresh. Never edit database rows, bypass
   the checkbox, or authorize recovery to make the hold succeed.
7. After success, verify the **Operational hold** reason, **Hold timestamp**,
   **Hold audit history** HOLD row and incremented revision. Confirm the status
   remains PENDING_ENTRY, with no fill and unchanged evidence/reservations.
   **Held trades** increases by one and **Active monitoring** decreases by one
   relative to the pre-action counts (assuming no other concurrent changes).
8. Let the normal scheduled cycle run. In **System Health / Status**, verify a
   fresh heartbeat and HEALTHY_WITH_HOLDS if there are no other failures.
   Existing review warnings and historical failures should remain visible;
   other current failures must still show ATTENTION. A stopped monitor remains
   STOPPED until it is actually running. Do not use **Update Paper Positions**
   merely to verify the hold: it may execute unaffected eligible paper trades.
9. Keep the hold until a separately reviewed release is appropriate. Release
   requires **Release reason**, a fresh explicit release checkbox and
   **Release hold** for the current revision. It resumes ordinary safety-gated
   monitoring and does not authorize historical recovery.

Final review validation: **290 focused regression tests passed**, including the
additional restart, direct-ledger race/evaluator, performance/position occupancy,
legacy migration, authorization replay and stale UI confirmation cases.
No confirmed implementation safety blockers were found; this review changed
only tests and documentation. Production implementation files were unchanged,
so the prior **1,730-pass** full-suite run remains the implementation validation;
the full suite was not rerun for these test/documentation-only additions.
`git diff --check` passed. All 16 production database/sidecar hashes remained
unchanged and integrity/foreign-key checks passed on temporary copies. No hold,
production mutation, order submission, staging, commit or push was performed.
Deployment remains conditional on retiring older monitor and UI processes;
there is no automatic protection from running a pre-hold version of the code.
