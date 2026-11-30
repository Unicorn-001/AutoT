# Sector Context V1

Sector Context is **advisory only**. It assesses the sector surrounding an existing
persisted scanner opportunity. It cannot approve, reject, resize, cancel or submit
trades. Strategy, ranking, risk, execution, existing price-context gates and eToro
restrictions remain unchanged. No broker adapter is called.

## Architecture

- `autot/sector_context/mapping.py`: explicit sector normalization and Yahoo stock
  profile adapter, with symbol identity, source and retrieval timestamp checks.
- `autot/sector_context/service.py`: immutable injectable rules, pure component,
  relative-strength and alignment calculations, explicit collection.
- `autot/sector_context/store.py`: separate append-only SQLite evidence, read-only
  persisted scanner resolution and read-only outcome linkage.
- `autot/application/sector_context_display.py`: panel inside Pre-Trade Market
  Context; only its assessment button initiates collection.

Reuse includes Broad Market Context's `component`, timestamp parsing, calendar
serialization, session freshness, Yahoo bar extraction and owned download pool.
The broad provider has an overridable symbols attribute; its default remains
SPY/QQQ/VIX. Sector collection requests only its reference ETF and SPY. Broad
Market Context's thresholds and advisory semantics are unchanged; its shared
component arithmetic now handles decimal boundaries exactly. The sector store reuses the
existing evidence schema/history methods, with a separate path and append-only
SQL triggers. Outcome linkage reuses broad-market identity and timing checks via
a temporary projection, without persisting or presenting a broad-market regime.

## Mapping methodology and providers

| Canonical sector | Reference ETF | Additional accepted metadata name |
| --- | --- | --- |
| Technology | XLK | Information Technology |
| Financials | XLF | Financial Services |
| Energy | XLE | — |
| Industrials | XLI | — |
| Healthcare | XLV | Health Care |
| Consumer Discretionary | XLY | Consumer Cyclical |
| Consumer Staples | XLP | Consumer Defensive |
| Utilities | XLU | — |
| Real Estate | XLRE | — |
| Materials | XLB | Basic Materials |
| Communication Services | XLC | — |

Normalization only strips surrounding whitespace and ignores case, then applies
the explicit table. No ticker/company-name/industry inference, fuzzy matching or
fallback sector is allowed. Unsupported values remain UNKNOWN.

The ETF mapping follows the [issuer's sector list](https://www.ssga.com/us/en/individual/capabilities/equities/sector-investing/select-sector-etfs).
Yahoo stock-profile sector metadata is available through the existing yfinance
dependency ([provider library documentation](https://ranaroussi.github.io/yfinance/reference/yfinance.sector_industry.html)).
Yahoo classification is a provider taxonomy mapped to these proxies, **not a
certification of licensed GICS classification**.

Inspection found no populated sector classifications in the existing universe
providers. Index records retain symbol, company name, market, exchange and index;
NASDAQ/CSV providers do not provide provenance-backed sectors. The optional
portfolio-risk sector field is not a classification source. No existing provider
is changed to guess sectors.

The service accepts reusable metadata only with an exact symbol, nonempty source,
recognized sector and timezone-aware nonfuture retrieval timestamp no older than
30 days. Persisted universe records can supply `sector`, `sector_source` and
`sector_classified_at` alongside an exact `yahoo_symbol`; ambiguous duplicate
records are not used. Current built-in providers do not populate these fields.
Otherwise, the explicit assessment performs a Yahoo stock-profile lookup. It
requires an exact returned symbol and `quoteType=EQUITY`. Missing, mismatched,
unsupported or failed metadata remains UNKNOWN. Prices are not requested when
classification is unknown. Each explicit assessment may refresh metadata; there
is no hidden background lookup or cross-assessment profile cache.

The snapshot records raw provider sector, normalized sector/ETF, symbol, source,
retrieval timestamp and reason codes. Retrieval time is **not** the sector's
historical effective date. Unknown/failing profiles cannot establish provenance.

Yahoo profile requests use the existing serialized pool/session lifecycle and
close calling-thread cache connections. ETF/SPY data use the same owned workers,
regular-session adjusted one-minute closes (5 days) and daily closes (1 month)
as Broad Market Context. This is public market data, not broker/executable quotes.
Failures produce UNKNOWN evidence; no retry loop or broker fallback is introduced.

## Exact calculation rules

Rule version: `sector-context-v1-exact`. All parameters are positive finite numbers in
an isolated frozen `Rules` object; the entire configuration is saved per record.
These are not trading settings or approval thresholds.

| Parameter | Default |
| --- | --- |
| Absolute direction threshold | 0.5 percent |
| Relative strength threshold | 0.25 percentage points |
| Maximum observation timestamp skew | 60 seconds |
| Live observation maximum age | 900 seconds |
| Classification metadata maximum age | 30 days |

Current reference price is the latest valid regular-session minute Close. Outside
regular hours, a newer completed daily Close is preferred. Previous close is the
daily Close of the immediately preceding expected session before the observation
session; missing daily references never cause a jump to an older session. Both
prices use the provider's adjusted Close convention.

Daily change = `(price - previous_close) / previous_close * 100`.
BULLISH means change >= +0.5%; BEARISH means change <= -0.5%; otherwise NEUTRAL.
Missing/invalid prices or ineligible freshness produce UNKNOWN direction. SPY is
calculated identically. Threshold comparisons use exact, unrounded decimal-derived ratios.

Freshness is inherited unchanged from Broad Market Context: LIVE observations
have valid regular-session timestamps and age <= 900 seconds; RECENT_SESSION
observations represent the latest expected completed session outside regular
hours (completed daily close or terminal minute). STALE and UNKNOWN cannot
participate. Future, naive and invalid session timestamps are UNKNOWN. Prior
close timestamps use calendar session close; daily observation timestamps denote
calendar close, not provider publication time. See `BROAD_MARKET_CONTEXT.md` for
the complete shared session rules.

Relative comparison requires both component directions known, both freshness
states LIVE or RECENT_SESSION, equal nonmissing observation sessions, prior-close
sessions and timestamps, equal observation kinds (minute versus daily), and
observation timestamp difference <= 60 seconds. Otherwise relative strength is
UNKNOWN and the difference is null. Individual raw daily changes remain available
as evidence, but no stale/incompatible difference is calculated.

Difference = `sector daily change - SPY daily change`, in percentage points.
OUTPERFORMING means difference >= +0.25 pp; UNDERPERFORMING means <= -0.25 pp;
otherwise IN_LINE. For example, sector -1% and SPY -2% means BEARISH absolute
direction and OUTPERFORMING relative strength, not bullish sector context.

Alignment precedence:

1. Unknown direction/relative strength or side other than BUY/SELL: UNKNOWN.
2. NEUTRAL sector direction: MIXED.
3. Absolute direction opposite the trade (BUY/BEARISH, SELL/BULLISH): OPPOSED,
   regardless of known relative strength.
4. Favorable absolute direction but adverse relative strength
   (BUY/UNDERPERFORMING, SELL/OUTPERFORMING): MIXED.
5. Favorable absolute direction with IN_LINE or favorable relative strength:
   SUPPORTIVE.

Thus falling-sector outperformance is OPPOSED for BUY and MIXED for SELL. Missing
SPY prevents full alignment even if sector direction alone is known. These labels
are informational and never feed an execution or admission decision.

Reasons include classification provenance unavailable/stale/unrecognized,
component-prefixed shared price/session/freshness/provider errors,
`RELATIVE_DATA_UNAVAILABLE`, `INCOMPATIBLE_REFERENCES`, `INVALID_RELATIVE_CHANGE`,
`ALIGNMENT_DATA_INCOMPLETE`, `SECTOR_DIRECTION_NEUTRAL`,
`ABSOLUTE_DIRECTION_OPPOSES_TRADE`, `RELATIVE_STRENGTH_CONFLICTS`, and
`DIRECTION_AND_RELATIVE_SUPPORT_TRADE`.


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

## Persistence and forward outcomes

Database: `${AUTOT_DATA_DIR}/sector_context/assessments.sqlite3`.
The `assessments` table contains assessment UUID primary key, scanner run ID,
opportunity ID (zero-based persisted scanner opportunity index), assessed-at
ISO timestamp and complete JSON payload. Indexing supports opportunity history.
Only inserts are supported; duplicate IDs, UPDATE and DELETE fail. JSON rejects
NaN/Infinity. Records are returned newest-inserted first. Nothing rewrites the
scanner database, paper ledger, earlier assessments or existing price context.

Payload includes stock symbol/side, original opportunity and signal context,
sector mapping/provenance, complete sector ETF and SPY observations (price,
previous close, sources, session identity, timestamps, change, direction,
availability and freshness), relative comparison, alignment and reasons,
provider metadata, calendar configuration, rules/version and assessment timestamp.

`evidence_timing=AT_ASSESSMENT_NOT_SIGNAL` is always explicit. `link_outcomes`
accepts already-read analytics trade snapshots and returns new linked rows.
Matching requires exact original opportunity, symbol, side, market and signal
timestamp. Missing identity yields no match. Multiple matching trade intents
remain separate; profile/version/hash, mode, currency, realized P&L and outcome
status remain attached via the shared join. Assessment between signal and trade
creation inclusive is PRE_CONFIRMATION; otherwise POST_CONFIRMATION_OR_UNKNOWN.
Pre-confirmation does not mean signal-time. Later evidence is never backdated.
This feature does not create an outcome dashboard, cohort or strategy score.

## UI and restart behavior

The Sector Context panel is inside each persisted opportunity's Pre-Trade Market
Context. **Assess sector context** explicitly collects and appends one assessment.
It displays sector/ETF, classification provenance, absolute direction, relative
strength and numerical changes, alignment, observation/reference sessions,
availability, saved freshness and display-only freshness now, reasons, and the
advisory-only notice. Saved states are labelled assessment-time observations.
A download exports the full latest evidence JSON.

Rerenders and restarts read the latest record without provider calls or new
assessments. Display-only current freshness uses the recorded calendar and never
rewrites the evidence. No scheduler, background job or automatic trade action is
introduced. Storage errors are shown locally while other workflows remain usable.

## Backup, restore and System Health

Inspection confirmed Broad Market Context was absent from the previous backup
inventory. Both broad-market and sector assessment databases are now optional
inventory entries: included automatically when present, with SQLite consistent
snapshots, integrity/schema checks, hashes and restore verification. They are
optional only because assessments may never have been used; an included database
is mandatory in that backup's manifest and cannot silently disappear. A corrupt
existing optional database fails backup. No store is initialized by backup.

The original required database inventory is unchanged. Version-1 manifests
without the additive `optional_databases` field remain verifiable/restorable;
older backups cannot contain evidence they never captured. Backup health warns
when either currently existing advisory database is absent from the latest backup.
System Health recovery diagnostics show OK/ERROR for present advisory stores and
NOT_CREATED for unused stores, without treating missing optional evidence as a
trading recovery requirement. Existing diagnostics rendering displays these rows.

Backups remain per-database snapshots, not a cross-database transaction. A new
backup should follow first panel/assessment use (rendering initializes an empty
evidence store if needed). Backups do not protect subsequent
writes until another backup occurs; ordinary backup age warnings still apply.

## Safety, limitations and future improvements

- All tests use offline fixtures; live Yahoo availability is not certified.
- Yahoo metadata can be missing, delayed or reclassified. Retrieval time does not
  prove historical classification. Alias mapping is explicit, not full GICS data.
- US sector ETFs and SPY are proxies, potentially weak context for non-US stocks;
  foreign-stock sector metadata does not make the proxy geographically local.
- Default calendar is weekday-only; authoritative holiday/early-close overrides
  remain necessary. Missing sessions never imply holidays. Calendar completion
  does not certify provider publication/finality.
- Manual collection has coverage/selection bias. Repeated assessments are separate
  evidence; future analysis must predefine one eligible record per trade and
  separate timing, mode, currency, profile and rule version.
- Future work could add authoritative sector and holiday sources, verified
  metadata caching, local-market proxies and deduplicated forward outcome reports.
  Any influence on trading decisions requires separately approved work.

## Validation and commit scope

Offline tests cover all 11 mappings and explicit aliases, unknown/untrusted/stale
metadata, bullish/bearish/neutral direction, BUY/SELL alignment, relative strength,
falling-sector outperformance, reference incompatibility, missing/stale data,
provider batching and lifecycle, append-only persistence/restart, explicit UI
behavior, timing/identity outcome linkage, legacy and new backup restore/health,
and unchanged scanner/ledger bytes and existing price decisions. Broad-market and
existing full-suite regressions are run alongside the new tests.

Recommended single feature commit: this document; the new sector package and UI;
the narrow existing panel, broad-provider symbol parameter, backup and recovery
changes; sector service/UI/backup tests; and the recovery test update for optional
database states. Exclude runtime data, caches, generated
artifacts and unrelated files. No staging, commit or push is part of this work.

Initial validation before the precision correction: focused regression selection
**195 passed**; full suite **1,580 passed**. Precision-correction results are recorded below.
No live provider/broker validation or order submission was performed.

Exact changed-file inventory:

- `SECTOR_CONTEXT.md`
- `autot/sector_context/__init__.py`
- `autot/sector_context/mapping.py`
- `autot/sector_context/service.py`
- `autot/sector_context/store.py`
- `autot/application/sector_context_display.py`
- `autot/application/market_context_display.py`
- `autot/application/recovery.py`
- `autot/broad_market_context/service.py`
- `autot/backup.py`
- `tests/test_sector_context.py`
- `tests/test_sector_context_web.py`
- `tests/test_sector_context_backup.py`
- `tests/test_recovery.py`

Additional precision-correction milestone files:

- `autot/broad_market_context/precision.py`
- `autot/application/broad_market_context_display.py`
- `tests/test_context_precision.py`
- `BROAD_MARKET_CONTEXT.md`

The shared broad/sector services and sector UI listed above are also updated by
the precision correction. Include all 18 milestone files, excluding runtime data.

Precision-correction validation (2026-11-30): **254 focused tests passed**,
including **59 new precision regressions**; full suite **1,639 passed**
(29.06 seconds). `git diff --check` passed. All validation was offline.
