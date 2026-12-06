# AutoT Exchange Calendar V2

## Investigation (December 1, 2026)

Investigated branch `feature/paper-monitor-scheduler-v1`, starting at `6a593ed`.
Production SQLite was opened with `mode=ro`, without constructing `Ledger`.
No production recovery, monitor, broker operation, staging, commit or push was run.

PHM `55c9f65c-8327-4375-9cfd-c9002044d0aa` is pending with no fill or
last-checked timestamp. Its November 25 21:00 UTC signal was confirmed at
21:14:58.399184 UTC. `build_snapshot` called `next_open(max(signal, confirmation))`;
the old calendar treated all weekdays as sessions, producing November 26 14:30 UTC.
NYSE was closed for Thanksgiving. The correct opening is November 27 14:30 UTC;
that session ends at 18:00 UTC.

There are two separate defects/evidence gaps:

* Wrong calendar eligibility: the old executor would expect Thanksgiving bars.
* Provider decoding failure: a read-only replay of the original PHM request
  (November 26 14:30 through November 30 22:08:06 UTC) returned 122 timestamps,
  including null OHLC at November 27 17:50 and 17:55 UTC. The old adapter passed
  every row to `Bar`; null price validation raises `ValueError`, wrapped as
  `HistoryUnavailable`. The service then saved the generic `UPDATE_UNVERIFIED`.
  These nulls reproduce a concrete cause of the reported failure. Original logs
  did not preserve the exception, so this cannot prove every historical failed
  poll had exactly the same response. Missing expected bars alone would have
  produced a review warning, not this provider exception.

PHM's first returned opening is November 27 14:30, USD 133.38999938964844.
No corporate actions were reported in the queried window. The later daily query
reported November 25 close/adjusted close 134.83999633789062, versus stored signal
134.8350067138672. Preserve both facts; do not rewrite or normalize the signal.
The missing intraday bars and signal-price discrepancy remain unresolved.

BE `bfc39c8a-3afe-4ff2-8ec5-1c7e87810dc0` was confirmed November 21 following the
November 20 signal. November 23 14:30 UTC is the correct next regular opening.
The audit's `ENTRY_BAR_PROCESSED`, fill-risk `fill_time`, fresh Yahoo 5-minute
opening, and daily opening all agree on 176.0399932861328 USD. November 20 raw
and adjusted close both equal the saved 142.38999938964844. Yahoo reported NYQ,
EQUITY, USD, and no corporate actions in the signal-to-entry daily window.
The short stop 145.2377993774414 was below the opening reference, so
`INVALID_STOP_RELATIVE_TO_FILL` is the correct existing rule outcome. Quantity
17 was planned, approved quantity was zero; there was no actual fill. Keep the
cancellation and assessment intact. This is corroboration from the same provider,
not independent exchange tick certification. A null row at 14:40 was outside the
small 14:30–14:40 historical request and must not become execution evidence.

The scanner uses `auto_adjust=True`; execution uses Yahoo `indicators.quote`
OHLC without applying `adjclose`. Yahoo may restate history, including for splits;
the label “unadjusted 5m” does not certify immutable exchange prints. Corporate
actions returned within a monitoring window block execution. Earlier adjustments,
missing actions and revised provider history still require external verification.

## Library selection and sources

Pinned `exchange_calendars==4.13.4` (and newly introduced transitive packages).
Validated with Python 3.14.5, pandas 3.0.3 and numpy 2.4.6 in this checkout.
It provides native session lookup, historical schedules and UTC open/close times,
ships rules locally, and has a portable Python wheel with broad exchange coverage.
`pandas_market_calendars` was evaluated: also offline, with broad coverage and
useful product-specific schedules, but its extra schedule/range functionality is
unnecessary here. Neither library's mere inclusion of an exchange establishes
applicability to all instruments.

Sources checked:

* [NYSE official hours and 2026–2028 holidays](https://www.nyse.com/trade/hours-calendars)
* [Nasdaq official 2026 Thanksgiving notice](https://www.nasdaqtrader.com/TraderNews.aspx?id=ETA2026-69)
* [Nasdaq regular hours and holidays](https://www.nasdaq.com/market-activity/stock-market-holiday-schedule?display=b2b)
* [LSE business days](https://www.londonstockexchange.com/en/resources/markets-products/business-days)
* [LSE regular hours](https://www.londonstockexchange.com/en/resources/faqs/personal-investing)
* [exchange_calendars package](https://pypi.org/project/exchange_calendars/4.13.4/)
* [pandas_market_calendars package](https://pypi.org/project/pandas_market_calendars/)

## Architecture and supported scope

`autot.paper_trade.sessions.SessionCalendar` is the shared offline abstraction.
Its fixed coverage is **2000-01-01 through 2028-12-31**, independent of system
clock. The historical portion uses the library's historical rules, not an
assertion that every past date was individually verified against official notices.
The installed package version must match the reviewed pin. There is no network
request, weekday fallback, or automatic dependency update at runtime.

| Market/instrument | Mapping | Status |
| --- | --- | --- |
| US regular listed equities and ETFs | XNYS, shared NYSE/Nasdaq regular equity hours | Supported |
| UK LSE regular equities (`.L`) | XLON | Supported; not every LSE trading service |
| Indian NSE stocks (`.NS`) | None | Explicitly unavailable; BSE is not substituted for NSE |
| VIX index, options, futures, FX, crypto, other exchanges | None | Explicitly unverified/unavailable |

Symbol syntax and market mapping are checked before paper admission/monitoring.
Yahoo's returned symbol, instrument type, allowlisted venue, interval, timezone
and quote units must agree with the request's equity scope. Symbol syntax is not an instrument-master certification; a new venue or
product needs verified mapping, not a permissive suffix rule.

Methods expose actual session bounds, strictly next opening, previous session,
completed 5-minute bar starts, signal close and daily completion. Weekends,
holidays, early closes and local DST use the exchange schedule. Inject a calendar
or explicit date overrides for offline tests; overrides are serialized in evidence.
Overrides are trusted caller configuration, not an automatic holiday inference.

Integration:

* Scanner provenance validates its actual last daily candle against the session
  close. It never silently changes the input frame or strategy results. A missing,
  holiday or unfinished last candle disables paper eligibility.
* Daily scheduling uses the same session close plus the existing 30-minute buffer
  and configured local run time. Holidays have no slot. Unsupported markets raise
  an explicit calendar error. No historical scan catch-up is introduced.
* New paper confirmations record calendar provenance. Monitor and fill-time
  evaluation use the same exact historical opening and contiguous expected bars.
  Existing risk limits, quantities, strategy thresholds and rankings are unchanged.
* Broad and Sector Context share session lookup and save source/version. VIX
  freshness is UNKNOWN without an explicitly verified custom calendar; equity
  close never establishes VIX completion. Existing classification rules remain.
* Pre-Trade quote audit adds separate calendar evidence for the quote timestamp;
  provider session labels and saved historical assessments are not overwritten.
* Restart recovery reuses durable state, revision checks and existing event keys.
  Old advisory calendars without V2 provenance cannot be reconstructed as V2;
  saved historical observations and classifications remain unchanged.

## Safe existing-trade recovery

Development tested only isolated ledgers. No PHM or BE record was changed.
Read-only proposals can be inspected with:

```sh
venv/bin/python -m autot.paper_trade.recovery data_storage/paper_trading/ledger.sqlite3
```

This command opens SQLite read-only, performs no schema initialization, fetches no
prices, and cannot authorize or apply recovery. A proposal contains the trade ID,
original/corrected eligibility, signal/confirmation timestamps, original/corrected
calendar versions, reason, reviewed ledger revision, SHA-256 of immutable execution
intent (including settings, sizing and confirmation identity), and a deterministic
proposal ID. The entire canonical proposal is compared, not just its ID. Legacy absence of
calendar provenance is labelled `weekday-fallback` version `1`.

Procedure for a future, separately authorized operation:

1. Stop concurrent monitoring during operator review. Back up the ledger and audit
   evidence using the normal operational backup procedure.
2. Generate and review the exact proposal. Only an unfilled, unchecked pending
   trade whose original day is closed can qualify. Do not recover terminal BE.
3. Verify symbol, exchange, USD/GBP quote units (GBp/GBX scale explicitly), action
   history, signal price basis, provider UTC bar-start timestamps, and historical
   coverage. Obtain the **corrected session's first completed 5-minute bar** and
   all expected bars through the chosen evaluation end. Never use a later opening
   as a substitute, regenerate signals, tune stops, or use outcomes to choose dates.
4. Obtain explicit user authorization of that proposal. The operator-only
   `Ledger.authorize_calendar_recovery(trade_id, plan, authorized_by=..., calendar=...)`
   API requires a nonempty authorization reference and an exact current proposal.
   It is not called by the monitor, UI or diagnosis command. The caller must record
   real user authorization; this local API is not an identity/authentication system.
5. The API stores `calendar_recovery` separately in execution state and append-only
   review evidence, under the existing revision transaction. Original snapshot,
   eligible_at, confirmation key and signal remain unchanged. Repeated application
   of the same proposal is idempotent. Stale/tampered proposals are rejected.
6. Authorization records a reviewed calendar correction only. Historical recovery
   execution is **disabled** with `HISTORICAL_ACCOUNT_STATE_UNVERIFIED`, before any
   provider request or fill-risk evaluation. The same gate protects direct bar
   evaluation and persisted execution transitions, using the stored database
   record even if a caller removes recovery evidence from its input. General
   updates cannot inject or clear authorization records.

There is no trustworthy historical capital journal, reservation reconstruction or
account-wide execution ordering in the current schema. Present capital, later
position closures, released reservations and future profits/losses cannot authorize
an earlier fill. There is no caller-supplied verified flag or operational override.
Complete price history alone is insufficient. Enabling recovery execution requires
a separately reviewed implementation and evidence for historical account state.
Normal new-trade fill checks retain their existing risk policy.

Authorization is atomic with its audit event under `BEGIN IMMEDIATE`. A stale
revision or any altered proposal is rejected. Concurrent identical grants produce
one revision and one event; a competing modified proposal cannot replace it.
Exact replay after restart or diagnostic revisions returns the stored grant
without another event. Replaying a grant is not new execution permission; current
intent/calendar validation and the historical-account gate still apply. Audit
failure rolls back both state and authorization evidence. The authorization
reference records operator intent; it does not authenticate the operator.

## Diagnostics and price handling

Per-trade state and run summaries identify symbol, trade ID, expected session,
requested range, provider, category, reason and next action. Categories distinguish
`RECOVERY_AUTHORIZATION_REQUIRED` (with holiday-mismatch reason and corrected
session), `CALENDAR_UNAVAILABLE`, `MISSING_EXECUTION_BAR`,
`INCOMPLETE_HISTORICAL_COVERAGE`, `PROVIDER_CONNECTION_FAILURE`,
`HISTORICAL_ACCOUNT_STATE_UNVERIFIED`, `PROVIDER_METADATA_MISSING`,
`UNSUPPORTED_PROVIDER_EXCHANGE`, `CANDLE_INTERVAL_MISMATCH`,
`MARKET_METADATA_MISMATCH`, `INVALID_BAR_TIMESTAMP`, `BAR_TIMESTAMP_MISALIGNED`,
`OUTSIDE_REGULAR_SESSION`, `DUPLICATE_BAR_TIMESTAMP`, `INVALID_QUOTE_UNITS`,
`SYMBOL_MISMATCH`, and fill-risk rejection reasons such as
`INVALID_STOP_RELATIVE_TO_FILL`. Unclassified execution/persistence validation
remains `EXECUTION_UNVERIFIED`. Notifications use the run's safe category.
Raw exception text, response bodies and credentials are never included.

Yahoo OHLC/timestamp lengths, null prices and corporate actions are checked.
Only fully completed bars inside the requested time range are candidates; appended
current quotes cannot contaminate historical execution. Null **in-range** OHLC
still blocks the batch; the implementation intentionally does not interpolate it.
Mandatory metadata is symbol, instrument type, currency, exchange name, data
granularity and exchange timezone. US venues are NYQ/NMS/NGM/NCM/ASE/PCX/BTS;
UK requires LSE. Unknown venues (including OTC) fail closed. A daily response to
a 5-minute request is rejected even if its OHLC and opening timestamp look valid.
Currency and derived quote scale must match the confirmed trade. Candidate
execution candles must have integer UTC epochs, unique timestamps, alignment to
the session's five-minute grid, and fit entirely within a regular session.
Provider evidence records quote basis, request bounds, instrument metadata and
UTC start semantics. The engine separately requires every expected regular bar.

## Maintenance and validation

Before extending coverage or upgrading the pin, compare official exchange holiday
and special-session notices, run the calendar/recovery suite and full suite, and
review historical differences. Exceptional closures announced after a release
require a reviewed update/explicit override, never an inferred weekday schedule.
Record a new version with new trades; do not rewrite existing calendar evidence.
History retention (the adapter's conservative 59-day limit), provider outages,
corporate actions and missing candles can make recovery impossible. Keep such
trades unverified; this implementation cannot manufacture evidence.

Regression tests include Thanksgiving, November 27 early close, DST, weekends,
Christmas, London holidays, unsupported NSE/options/VIX, coverage boundaries,
completed candle validation, scheduling, read-only diagnosis, authorization,
missing opening bars, restart idempotency, no duplicate fills, preserved historical
calendar evidence and existing risk/strategy/accounting behavior.

## Final safety review (December 6, 2026)

The baseline is still `6a593ed` on `feature/paper-monitor-scheduler-v1`; existing
uncommitted implementation was preserved. No production monitor, authorization,
cancellation, order submission, staging, commit or push was performed.

Default `SessionCalendar()` was exercised without synthetic calendar overrides:
US Thanksgiving closure, November 27 early close and all 42 completed candles,
US DST, London holidays/early close, unsupported markets, coverage limits, daily
scan close and scheduler buffer, plus normal new-trade execution. These tests use
local pinned library schedules; they are not fresh official-exchange certification.

Adversarial checks:

* Authorization attacks: stale revision, modified dates/calendar/identity/intent,
  recomputed proposal hash, extra fields, competing and identical concurrent
  grants, audit rollback, restart/backup replay and changed authorized intent all
  fail closed or replay idempotently as appropriate.
* Original future-release probe: the short setup at 104 with stop 105 remains
  blocked both before and after a later position releases capital. Capital edits,
  subsequent profit/loss and direct persistence attempts also remain blocked.
* Provider attacks: unsupported venue, wrong interval, absent/empty mandatory
  fields, wrong symbol/currency/scale/timezone/type, misaligned/fractional/duplicate
  timestamps, and in-range pre/post-session candles are rejected explicitly.

Only the original future-release probe is identified as such in the available
checkout. The other two original probe definitions were not available; the
current authorization and provider adversarial checks above must not be described
as exact replays of those missing scripts. Their definitions remain a verification
blocker until supplied.

### PHM operational resolution

Read-only inspection confirms PHM `55c9f65c-8327-4375-9cfd-c9002044d0aa` remains
`PENDING_ENTRY`, revision 20, quantity 18, with no fill or last-checked timestamp.
Its stored November 26 eligibility is unchanged; the default calendar proposes
November 27 14:30 UTC. Ordinary monitoring blocks it before requesting prices.

An isolated mixed-trade regression confirms the monitor continues processing a
normal trade despite PHM's review gate. However, review gates increment errors:
a mixed run is `PARTIAL`, and a later run with only PHM work is `FAILED`. There is
currently no reviewed per-trade quarantine/exclusion mechanism. Thus PHM is safe
from execution, but cannot currently be isolated cleanly from monitor health.

Recommended follow-up: add an explicit audited administrative hold for the exact
trade ID that skips execution/provider work, keeps the pending reservation in all
capital/risk calculations, and reports a distinct held/review count without
turning a successful unrelated monitor cycle into a failure. Show the unresolved
hold in status and notifications; never hide real provider/persistence errors.
Do not remove PHM from the ledger, release its reserved capital, change its dates,
authorize a fill, or silently cancel it. Activation needs a separately authorized
operation. No hold was implemented or activated in this review.

Normal paper testing can continue in a separate test data directory with the
production calendar and normal risk/broker restrictions. Unattended testing on
the existing production ledger is not operationally ready for clean monitor runs
until PHM isolation is implemented/reviewed. Historical PHM recovery remains
blocked regardless of that operational fix.

BE remains `CANCELLED`, revision 1, planned quantity 17, approved quantity zero,
with no fill. A pure recheck of its saved opening 176.0399932861328 against the
original short stop 145.2377993774414 still returns
`INVALID_STOP_RELATIVE_TO_FILL`. No stored assessment or event was changed.

Validation completed in this review:

* Focused recovery, provider, production-calendar and fill-risk suite: **127 passed**.
* Full `venv/bin/python -m pytest -q`: **1,713 passed** (34.58 seconds).
* `venv/bin/python -m pip check`: no broken requirements.
* `git diff --check`: clean.
* All 12 SQLite databases passed `PRAGMA integrity_check` (`ok`) and
  `PRAGMA foreign_key_check` (no rows) on isolated byte copies including WAL.
  Production files were read as bytes, never opened writable or through `Ledger`.
* All 16 database and WAL/SHM hashes matched before and after. The production
  ledger matches the supplied expected SHA-256 exactly. This confirms stability
  during this review; only the paper ledger had an externally supplied baseline.

| Database under `data_storage/` | Unchanged SHA-256 |
| --- | --- |
| `audit_checkpoint_backups/ledger-before-paper-audit.sqlite3` | `9b256db04f541546ee6d72327b4969c2a41ebec260dbb2a9d8d35f0222949ac8` |
| `broad_market_context/assessments.sqlite3` | `412f790868b57d75caf6b893de48fec24ee8c15baab9a8c055c53607eeaeb0ef` |
| `broker/executions.sqlite3` | `5f012cbc0ecfa0b587159f7ce4182e094ece0f5af6b2929958dd2264fad19a57` |
| `market_context/market_context.sqlite3` | `54c591c38692df70f6e6f06c62974cde6a3f846c571986fdc28d2da5371c680c` |
| `paper_trading/ledger.sqlite3` | `e81081652fe71f9287c20d35c617510f5886ce137a0e449931a01be348c6b7ce` |
| `real_trade_journal/real_trade_journal.sqlite3` | `8596c0e3916673cf06afec5c3f409b091e4b95458c638f40f782acc7588ea98f` |
| `scanner/scans.sqlite3` | `3bf901fad6e6aeabefba95ca8aa1ee4703cbb569ddde10665b39d2ae023e7885` |
| `sector_context/assessments.sqlite3` | `27ff181affbc6e78d11199b58d4a3801a11d9aa8a93d922ed184fef2a1744f30` |
| `settings/settings.sqlite3` | `bebe756ea679268c3405560adbf4cbc54450635d16dd787a747736f5809c9d16` |
| `yfinance_cache/cookies.db` | `6675fd4e7e5e3611e9f7c69924e5092947bea686b2a19519520731b41375fb95` |
| `yfinance_cache/isin-tkr.db` | `2c51bd64c5755e3ca6815d0cb2c33589e36a0c0815e12bb0a6f2a6fc1a27f76c` |
| `yfinance_cache/tkr-tz.db` | `862eb6c373c0c81c2ba65485f8c2cf9341a905c8dc5e68bf22675f302c73eb0a` |

## Changed-file inventory and suggested commit

Production code: `autot/paper_trade/{sessions,recovery,service,ledger,intraday,scan_context}.py`,
`autot/broad_market_context/{sessions,service}.py`, `autot/market_data/quote.py`,
`autot/notifications.py`, `autot/application/broad_market_context_display.py`,
and `requirements.txt`.

Tests: new `tests/test_exchange_calendar.py`, `tests/test_calendar_recovery_safety.py`
and `tests/calendar_fixtures.py`;
updated `test_broad_market_context.py`, `test_context_precision.py`,
`test_paper_intraday.py`, `test_paper_performance.py`, `test_paper_web.py`,
`test_portfolio_risk.py`, `test_prospective_paper.py`, and `test_strategy_analysis.py`.
The synthetic fixture preserves currency and risk-rule coverage for unsupported
production calendars without weakening their fail-closed behavior.

Documentation: this file and V2 supersession notices in `PAPER_TRADING.md`,
`PAPER_MONITOR.md`, `DAILY_SCANNER.md`, and `BROAD_MARKET_CONTEXT.md`.

Recommended commit scope: Exchange Calendar V2, explicit holiday recovery gate,
safe historical-data diagnostics, matching regression fixtures and documentation.
Exclude production data, runtime artifacts and unrelated work. Nothing was staged,
committed or pushed during development.
