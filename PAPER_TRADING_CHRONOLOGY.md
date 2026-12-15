# Paper trading readiness V1 — Phase 2A

## Baseline and reproduction

Verified branch `feature/paper-trading-readiness-v1`, HEAD
`868be3cdf4e90802dcce9f7527b194b140d43239`, and a clean working tree before edits.

The original service consumed all historical bars for one trade, committed its
terminal state, then evaluated the next trade. Fill-time risk read the current
ledger summary. Consequently, an exit at 13:35 released capital for a different
entry at 13:30. The deterministic regression reproduced `CANCELLED` in continuous
monitoring and `OPEN` in recovery before implementation.

## Execution architecture

The existing prospective service, bar evaluator, fill-risk engine, and ledger
remain the execution path for both manual updates and the monitor. Evidence is
fetched once per active trade for a fixed pass cutoff. Calendar eligibility,
quote units, duplicate timestamps, and recovery authorization are checked before
execution. Under one SQLite write transaction, the complete observed trade
revision set is revalidated and completed bars are processed across trades in
UTC timestamp order. Per-trade bar indexes avoid repeatedly scanning history.

All execution state and audit writes in the pass commit together. Unexpected
exceptions or interruption roll them back; known evidence gaps retain only the
safe prefix and diagnostics. The run record remains outside that transaction so
failure is visible. Existing update locking, revision checks, runtime coordination,
SQLite backup behavior, and broker isolation remain in place. No schema migration,
historical rewrite, broker operation, or automatic admission is introduced.

### Ordering rules

1. Ascending completed regular-session bar start time (existing exchange calendar).
2. At a timestamp, evaluate pending entry admissions in durable ledger insertion
   order. This is the confirmation order, independent of random trade UUIDs.
   Accepted fills, resizing, rejection, and reservation changes are visible to
   subsequent entry candidates in that same order.
3. Only after all entry decisions, evaluate position gaps, manual closes,
   stop/target touches, and marks, again in ledger order. An exit in the same
   candle cannot fund an entry in that candle. This includes known opening gaps:
   the intentionally conservative tie rule avoids assuming cross-instrument
   execution priority from OHLC data.
4. Existing stop-before-target ambiguity handling and per-trade gap/manual-close
   precedence remain unchanged. Execution cancellation timestamps now use the
   market event time; audit recording and risk recheck timestamps remain wall time.

## Incomplete evidence and compatibility

Missing pending-entry evidence blocks that candidate and later candidates in its
currency from its ordered entry slot onward; earlier candidates can retain a safe
prefix. Missing open-position evidence blocks that currency from the affected bar.
Other currencies continue independently. Diagnostics identify each affected trade.
No later candle substitutes for missing evidence.

Explicit holds and calendar recovery gates retain their existing frozen-reservation
policy: no prices, fills, released capital, or hypothetical P&L are invented for
those records, and otherwise executable trades continue against those reservations.
Authorized calendar correction still does not authorize historical account replay.

The fill persistence boundary rejects use of future creations, fills, exits,
cancellations, or processed bars, and of same-bar terminal exits, for an earlier
entry. New manual confirmations and previews require the account's executable
positions to be up to date. Idempotent existing confirmations still return the
original trade. Admission gates do not fetch data or automatically create trades.

Pre-existing out-of-order records are preserved and flagged, not repaired. If a
partial evidence prefix has already committed an exit whose timestamp conflicts
with an unresolved entry, later recovery may require reviewed reconstruction.
This phase intentionally does not implement a historical capital journal or invent
balances. Complete-data equivalence assumes identical confirmations, settings,
holds, requests and market evidence, starting from a consistent account frontier.

## Validation scope

`tests/test_paper_chronology.py` covers the original failure, later loss, multiple
closures, simultaneous entries, same-candle ordering, missing bars and recovery,
future-state rejection, currency isolation, restart/idempotency, interrupted-pass
rollback, performance equivalence, and overdue manual admission. Existing offline
suites retain their assertions for single-trade fills, holds, calendar recovery,
audit, monitor, runtime protection, backup, broker safeguards and dashboard behavior.

Known operational tradeoff: a catch-up holds the SQLite write lock while processing
its prepared evidence, so a large backlog can delay other writes. Provider IO is
outside that lock. Audit IDs, run IDs, and wall-clock recording times are expected
to differ between continuous and downtime runs; financial outcomes and event-time
execution timestamps must agree.
