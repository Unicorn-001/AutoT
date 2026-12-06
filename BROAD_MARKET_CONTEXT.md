# Broader Market Context V1

> Calendar V2 supersedes the weekday-calendar limitations described below. See
> [EXCHANGE_CALENDAR.md](EXCHANGE_CALENDAR.md) for supported markets, diagnostics
> and the authorization-required existing-trade recovery procedure.

Broad-market context is **advisory only**. V1 does not alter trade decisions,
strategy signals, rankings, risk sizing, execution, existing market-context
thresholds, or broker safety rules. It cannot approve, reject, cancel, resize or
submit a trade. Its purpose is to collect forward observations before any future
proposal to influence trading decisions.

## Architecture

- `autot/broad_market_context/service.py`: Yahoo adapter, immutable injectable
  `Rules`, pure component/regime/alignment classification, and collection service.
- `autot/broad_market_context/sessions.py`: session relevance and serializable
  calendar provenance using the existing `SessionCalendar`.
- `autot/broad_market_context/store.py`: append-only assessments, read-only
  resolution of persisted scanner opportunities, and pure outcome linkage.
- `autot/application/broad_market_context_display.py`: explicit assessment action
  inside each opportunity's existing Pre-Trade Market Context expander.

Trading decision modules do not import this service. No new scheduled task or
background assessment is enabled. Nothing is backfilled into historical scans or
paper trades. The existing symbol-level EMA20/EMA50/ADX regime remains separate;
these broad-market states are not replacements for its conventions or thresholds.

## Provider and reference prices

V1 explicitly uses Yahoo through the existing `YahooDownloadPool`: one batch
for `SPY`, `QQQ`, and `^VIX` with five days of one-minute bars, plus one month of
daily bars. This is the same historical download abstraction used by
`autot.data.market_data`; the strategy loader's 50-row minimum is not appropriate
for a previous-close lookup, so the adapter uses the underlying owned pool.
Existing adjusted-price settings and worker/session cleanup are retained. Minute
and daily failures are isolated; either source's failure does not discard the other.
No dependencies or eToro credentials are required. Injectable providers expose
`source`, `metadata`, and `snapshot()`, returning current price/timestamp plus a
`daily_closes` mapping from ISO session date to daily Close for each component.

During regular US trading, current/reference price is the latest available minute
close. Its timestamp is the provider's bar-start timestamp. Outside regular hours,
a newer completed daily Close is preferred; otherwise the latest minute observation
is retained. Only calendar sessions whose close has already passed are eligible
for daily observation selection. In-progress and future daily bars are excluded.

**Previous close is the Yahoo daily Close of the immediately preceding expected
session before the observation's session.** The calendar identifies this date;
missing daily data does not cause a jump to an older session or a final-minute
substitute. The comparison is `(current_price - previous_close) / previous_close
* 100`. After close and in pre-market, the latest completed session's daily Close
is compared with the session before it, preserving that completed day's move.
For example, Tuesday pre-market displays Monday Close versus Friday Close;
Tuesday regular trading displays Tuesday's minute observation versus Monday Close.

Yahoo daily index values are session-date labels, not observation timestamps.
Timezone-aware labels are converted to the existing US market timezone; naive
midnight daily labels are accepted as Yahoo date labels. Intraday timestamps still
require a timezone. Non-midnight/duplicate daily labels are rejected as ambiguous.
A daily observation's timestamp is the calendar close, not the provider's publication
time. Prices use Yahoo's adjusted Close consistently; this is a provider daily
close, not an independently certified official exchange/settlement price.

VIX uses the same Yahoo daily history for prior-session comparisons, with no proxy
substitution. **Same-local-date VIX daily bars are not accepted as completed
observations**, since the existing calendar describes US equities rather than a
verified VIX session. VIX can be LIVE within the equity regular-session observation
window/tolerance. A VIX minute bar at the equity close alone cannot establish
RECENT_SESSION. Prior-date daily VIX bars can be RECENT_SESSION before the next
expected equity session. Unverified same-date completion adds
`VIX_SESSION_COMPLETION_UNVERIFIED`; missing VIX remains explicitly UNKNOWN.

The eToro adapter exposes execution quotes without prior-session history; its
exact-symbol resolver does not accept `^VIX`. It is not used here. Provider/source,
minute/daily request metadata, per-price provenance and session dates are saved.
Live provider availability is not certified by the offline suite.

## Exact deterministic rules

Rule version: `broad-market-v1-session-daily-exact`. Earlier saved records retain their original version and meaning. All thresholds are positive, finite, validated
fields in a frozen `Rules` object. Its full configuration is saved per assessment.
They do not change scanner settings or existing market-context thresholds.

| Component | Positive direction | Negative direction | Otherwise |
| --- | --- | --- | --- |
| SPY / QQQ | BULLISH at change >= +0.5% | BEARISH at change <= -0.5% | NEUTRAL |
| VIX | RISING at change >= +5% | FALLING at change <= -5% | NEUTRAL |

Direction describes the move against the previous observed session reference,
not an EMA trend or a prediction. VIX direction describes volatility, not equity
price direction. Absolute VIX levels do not affect classification in V1.

Observation age (`age_seconds`) and `observation_freshness`
(WITHIN_TOLERANCE / AGED / UNKNOWN) are separate from session relevance (`freshness`):

| Session relevance | Exact rule |
| --- | --- |
| LIVE | Valid regular-session minute timestamp, nonnegative age <= 900 seconds, during active trading or from the most recently completed session immediately after close. |
| RECENT_SESSION | No regular session is active; observation belongs to the latest expected completed US session and is a completed daily close or the terminal minute (bar start + 1 minute >= close). VIX restrictions above also apply. |
| STALE | Timestamp/session is valid but data is too old for live use or does not represent the latest expected completed session outside regular hours. |
| UNKNOWN | Missing, naive, future, out-of-session or otherwise unresolvable timestamp/session identity; also unverified VIX carry-forward completion. |

LIVE and RECENT_SESSION may participate in classification when a positive current
price and exact preceding-session daily Close are available. STALE and UNKNOWN
cannot. Aged midday data is not carried overnight merely because it has the right
date. RECENT_SESSION expires at the next expected regular open; missing new-session
observations do not preserve yesterday's eligibility. At the exact close, a daily
bar is eligible; at the exact open, a session is active. These rules do not affect
any existing quote or execution freshness rules.

The existing `SessionCalendar` is injected into the advisory service and its model
and holiday/early-close overrides are saved. Default bounds are the existing US
09:30–16:00 local weekday schedule, with timezone/DST conversion owned by that
calendar. **The default is not an authoritative holiday calendar.** Weekends work
without overrides; holidays/early closes require explicit overrides. Missing bars
never imply a holiday. Without overrides, a missing expected session leads to
STALE/UNKNOWN rather than skipping ahead. UI relevance-now uses the recorded
calendar configuration; legacy/custom calendars that cannot be reconstructed show
UNKNOWN instead of silently adopting different rules.

Regime precedence:

1. Either equity component UNKNOWN -> UNKNOWN.
2. Both equities BULLISH and VIX not RISING -> RISK_ON.
3. Both equities BEARISH and VIX not FALLING -> RISK_OFF.
4. All other combinations with both equities known -> NEUTRAL.

Missing VIX does not prevent equity agreement from producing RISK_ON/RISK_OFF;
it always adds `VOLATILITY_CONTEXT_UNAVAILABLE`. VIX alone cannot establish a
regime. When all components are unavailable both regime and alignment are UNKNOWN.
VIX moving against an otherwise agreed equity direction produces NEUTRAL/MIXED.
Neutral VIX does not veto an agreed equity direction.

Alignment: BUY/RISK_ON or SELL/RISK_OFF -> SUPPORTIVE; BUY/RISK_OFF or
SELL/RISK_ON -> OPPOSED; NEUTRAL regime -> MIXED; UNKNOWN regime or unsupported
trade side -> UNKNOWN. These are information labels, never approval gates.

Reasons include per-symbol PRICE_UNAVAILABLE, PRIOR_CLOSE_UNAVAILABLE,
INVALID_CHANGE, STALE_DATA, FRESHNESS_UNKNOWN and PROVIDER_DATA_UNAVAILABLE;
overall reasons include EQUITY_CONTEXT_INCOMPLETE, EQUITIES_BULLISH,
EQUITIES_BEARISH, EQUITIES_NEUTRAL, COMPONENTS_CONFLICT and
VOLATILITY_CONTEXT_UNAVAILABLE.


## Exact arithmetic and evidence versioning

New calculations parse provider prices with `Decimal(str(value))`, never
`Decimal(float_value)`. This preserves the supplied decimal representation,
including strings/Decimals with more digits than a binary float can retain.
Yahoo extraction preserves these values through minute/daily selection. Missing,
boolean, nonfinite, nonpositive and values outside the existing positive finite
JSON-float input envelope remain unavailable.

Percentage calculations use exact rational numbers (`Fraction`) constructed from
those Decimals. The calculation `(price - prior) * 100 / prior`, sector-minus-SPY
subtraction, and threshold comparisons therefore remain exact even when division
has a repeating decimal expansion. Thresholds are likewise interpreted through
`Decimal(str(threshold))`. There is no epsilon, quantization, rounding before
comparison, or dependency on the process-wide Decimal precision. A finite Decimal
division alone would not guarantee this for ratios arbitrarily near a threshold.

Existing numeric JSON fields remain compatibility float projections, but they are
**never inputs to classification or relative subtraction**. New components also
store `price_text`, `prior_close_text`, `daily_change_percent_exact` (numerator and
denominator strings), and `daily_change_percent_text`. Relative evidence stores
`difference_percentage_points_exact`, `difference_percentage_points_text`, and
exact sector/SPY change text. All fields are ordinary JSON values; no custom
Decimal encoder is required. Derived values outside finite JSON-number range
remain UNKNOWN with invalid-change reasons.

The UI shows saved exact text: a terminating decimal in full, or an exact fraction
for a repeating ratio (for example `100/3` percent). Numeric compatibility fields
can lose digits and should not be used to reproduce classifications; use the
exact ratio fields. This avoids displaying a rounded threshold next to a genuinely
below-threshold classification. Legacy records fall back to their original saved
numeric values and states.

New rule versions are `broad-market-v1-session-daily-exact` and
`sector-context-v1-exact`. Earlier versions keep their original meaning and any
historical floating-point boundary errors. No migration, backfill, recalculation,
UPDATE or DELETE runs. An explicit new assessment appends a new versioned record.
Thresholds, session/freshness rules, regime/alignment rules and advisory semantics
are unchanged; only numerical boundary correctness changes.

Regression cases include 70 to 70.35 = exactly +0.5%; 70 to 69.65 = exactly -0.5%;
sector 100 to 99.5 versus SPY 80 to 79.4 = exactly +0.25 pp; negative relative
boundaries; immediately adjacent decimal inputs; BUY/SELL alignment; VIX ±5%;
repeating ratios whose exact difference is a boundary; invalid inputs; provider
extraction; JSON/store round-trips; and legacy UI/restart preservation.

Limitations: a float already supplied by a provider has only its string
representation available; this cannot recover precision lost upstream. Exact
arithmetic does not certify provider accuracy, session calendars or classification
provenance. The separate eToro execution-journal backup gap remains unchanged and
requires a separate milestone.

## Persistence schema

Database: `${AUTOT_DATA_DIR}/broad_market_context/assessments.sqlite3`, default
`data_storage/broad_market_context/assessments.sqlite3`. This is separate from both
scanner history, the existing price-context database and the paper ledger.

Table `assessments`:

| Column | Type / purpose |
| --- | --- |
| assessment_id | TEXT primary key, UUID |
| scanner_run_id | TEXT, nullable run linkage |
| opportunity_id | TEXT, nullable zero-based scanner opportunity index |
| assessed_at | TEXT, required ISO timestamp |
| payload | TEXT, required complete JSON snapshot |

An index covers `(scanner_run_id, opportunity_id)`. Inserts never update existing
rows; duplicate assessment IDs fail. History is returned in insertion order,
newest first. Scanner opportunity indices are **not paper ledger opportunity IDs**.

Payload includes the above identity fields; symbol and side; SPY, QQQ and VIX
component objects; market_regime; alignment; reason_codes; provider and provider
metadata; rule_version, configuration and calendar metadata; advisory_only; evidence_timing;
original_opportunity; and available paper_signal_context under `signal_context`.
Each component contains symbol/source, price, prior_close, both timestamps,
daily_change_percent, state, age_seconds, observation_freshness, freshness,
observation_kind/session, price_source, prior_close_source/session, availability
(AVAILABLE/PARTIAL/UNAVAILABLE), and reason_codes. Nonfinite prices become null;
JSON persistence rejects NaN/Infinity. Collection failures produce saved UNKNOWN
evidence rather than aborting other AutoT workflows. Storage failures are surfaced
in the UI without changing scanner or trading data.

## UI and restart behavior

Within Pre-Trade Market Context, **Assess broad market** explicitly fetches and
saves one observation linked to the selected persisted opportunity. The quote
provider selector for the existing price assessment does not change the broad
market provider. Yahoo provenance is shown separately.

The panel displays component states/prices/change/availability/timestamps/source,
observation kind, daily reference source/session, observation age,
freshness at assessment and freshness now, overall regime, alignment and reason
codes. Download broad-market evidence exports the saved JSON. Rerenders and
restarts display the latest saved record without fetching or inserting. Saved
states are never silently recomputed; freshness-now is display-only. A separate
click creates a new snapshot. Manual price assessments remain independent.

## Forward evidence and eventual outcomes

The stored regime, alignment and component states describe **assessment time**,
not the historical signal time. `evidence_timing=AT_ASSESSMENT_NOT_SIGNAL` makes
this distinction explicit. The existing scanner's original signal context is
retained where available; absent legacy context is never invented.

`link_outcomes(assessment, trades)` accepts trade snapshots already supplied by
existing performance/strategy analytics, for example
`[entry['trade'] for entry in report['journal']]`. It returns a new list without
modifying the report, assessment or ledger. Matching requires exact original
opportunity equality, symbol, side, market and signal timestamp. Missing identity
returns no matches; it never joins just on ticker. Multiple matching paper intents
are returned separately, not silently collapsed into one trade.

Each linked row includes assessment ID, trade ID/status, mode/currency, realized
P&L/close time, profile identity/version/configuration hash, regime, alignment and
component states. A matching observation between signal time and paper creation
is PRE_CONFIRMATION; otherwise it is POST_CONFIRMATION_OR_UNKNOWN. This is a
read-time join, not a stored outcome rewrite. V1 does not add an outcome dashboard
or fold these fields into existing strategy scoring/cohorts automatically.

Future evaluation should predefine one eligible assessment per trade (to prevent
repeated-assessment duplication), exclude later observations, separate currency,
mode, profile and rule version, report missing/stale coverage, and compare forward
outcome distributions with adequate sample sizes. Observational differences are
not causal evidence. Non-admitted opportunities have no counterfactual outcomes
here. No optimization, reweighting or strategy promotion is included.

## Limitations and V1.1 backlog

- Calendar defaults are weekday-only. Authoritative holiday/early-close coverage
  remains a prerequisite for stronger session guarantees.
- Yahoo daily/minute data can be delayed, missing or revised. Calendar completion
  does not certify provider publication/finality; daily timestamps represent the
  expected close. No live network data was used in validation.
- VIX's own full session calendar is not modeled; same-date completed VIX daily
  observations remain unavailable, and no proxy is fabricated.
- US benchmarks may be less relevant to UK/Indian opportunities.
- Collection is manual, so missing coverage and selection bias must be measured.
- V1.1 could add an authoritative calendar adapter, verified VIX session/finality
  metadata, additional provider adapters, separately approved forward capture
  scheduling, and deduplicated outcome cohorts with sample/coverage reporting.
- Every such extension requires separate review. **V1 does not alter trade
  decisions.**

## Validation

Offline tests cover bullish/bearish/conflicting markets, missing VIX, stale and
invalid timestamps/data, total provider failure, BUY/SELL alignment, configurable
thresholds, completed daily reference selection, pre-market/live/after-close/weekend behavior,
explicit holidays/early closes, timestamp/session ambiguity, Yahoo extraction, append-only persistence, restart/UI
rendering, exact/timing-aware outcome linkage, unchanged scanner/ledger bytes and
unchanged existing price-context decisions. The full existing suite also exercises
strategy/settings checkpoint and broker safety regressions.

## Milestone commit scope (nothing staged or committed)

Include only:

- `BROAD_MARKET_CONTEXT.md`
- `autot/broad_market_context/__init__.py`
- `autot/broad_market_context/service.py`
- `autot/broad_market_context/sessions.py`
- `autot/broad_market_context/store.py`
- `autot/application/broad_market_context_display.py`
- `autot/application/market_context_display.py`
- `tests/test_broad_market_context.py`
- `tests/test_broad_market_context_web.py`

Explicitly exclude pre-existing eToro work: `ETORO_INTEGRATION.md`,
`autot/broker/etoro/client.py`, `autot/broker/etoro/market.py`, and
`tests/test_etoro.py`. Also exclude unrelated performance artifacts:
`autot_perf.py`, `autot_perf.csv`, `autot_perf.report.txt`, `autot_scan_perf.csv`.
Do not include runtime databases, caches or generated files.

Precision-correction validation (2026-11-30): **254 focused tests passed**,
including **59 new precision regressions**; full suite **1,639 passed**
(29.06 seconds). `git diff --check` passed. All validation was offline.
