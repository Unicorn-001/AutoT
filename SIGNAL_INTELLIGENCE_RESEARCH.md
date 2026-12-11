# Signal Intelligence research consolidation V1

This capability replays completed V2 historical research runs using only their stored files. It does not download market data, import the production market-data manager, change rankings or weights, place orders, or schedule scans. The implementation lives entirely in `autot/signal_intelligence/`.

## Architecture review

| Existing module | Decision and reason |
| --- | --- |
| `historical_import.py` | Preserve candidate identities and historical evidence. No new historical importer or database writes. |
| `research_service.py` | Consume its V2 metadata, per-instrument candles, invalid-candle quarantine and compatibility decisions. Do not import its module: it imports the market-data manager and can download prices when invoked. |
| `calculations.py` | Reuse `DailyCandle`, positive finite Decimal price validation and `signed_return`. Historical signal path calculations remain unchanged. |
| `session_validation.py` | Reuse consecutive-candle validation. Its `expected_sessions` supports up to 30 completed sessions; simulation scheduling instead uses the same underlying calendar for configurable horizons up to 252 sessions and future planned entry dates. |
| `paper_trade/sessions.py` | Reuse `SessionCalendar`, timezone handling, reviewed exchange mappings, holidays, early closes and the calendar version pin. No weekday fallback. Unsupported instruments/markets fail closed. |
| `utils/financial_validation.py` | Reuse Decimal parsing and rejection of nonfinite values and booleans. |
| `execution_simulator.py` | Preserve independent hypothetical trade simulation, stop-first ambiguity, gap policy, limit targets, cost formulas and adverse slippage. Fix premature full-horizon rejection; add an optional maximum stop-distance gate. |
| `indicators/technical_indicators.py` | `add_atr` delegates to the `ta` ATR implementation and is not the requested simple mean. Supertrend contains a rolling true-range mean but couples it to a float DataFrame transform and different warm-up handling. Neither is a compatible strict, Decimal, pre-entry ATR API. `research_atr.py` implements only the required arithmetic method, with an explicit method identifier. |
| `risk/risk_reward.py` | Existing risk/reward calculation rounds the ratio to two decimal places. It cannot safely decide an exact entry-time minimum RR threshold. Preserve the simulator's unrounded Decimal ratio. No production risk utility is changed. |
| Statistical utilities | Standard-library `statistics.median`, Decimal sums, counters and grouping cover the research metrics. Production portfolio/backtest metrics are not interchangeable with independent equal-notional candidate outcomes and censored observations. |

The new modules separate immutable configurations (`simulation_profiles.py`), strict ATR history (`research_atr.py`), descriptive aggregation (`simulation_statistics.py`), and offline persistence/validation (`simulation_service.py`). The existing simulator remains the execution engine.

### Execution correctness findings

The original simulator returned `INSUFFICIENT_OBSERVATIONS` whenever fewer than the requested holding sessions were supplied, even if a known stop or target exited on the first available day. It now processes the consecutive observed prefix and completes an observed early exit. A time exit still requires the full horizon. With no observed exit it returns no return value. A missing candle after a known exit does not invalidate that exit; a gap before a potential exit does.

The existing fill geometry checks correctly reject an opening price or adverse-slipped entry fill outside the proposed stop/target interval. Risk, reward and RR use the fill, not the original signal reference or raw open. This matters when a 3% stop and 6% target are anchored to the market open: after entry slippage the actual stop percentage is not exactly 3%, and RR is not exactly 2. A minimum RR of 2 can therefore reject such a proposal. V1 profiles explicitly use a minimum of zero; they do not silently impose a new threshold.

Stop gaps fill at the opening price with adverse slippage. Target gaps fill at the target limit without favourable price improvement. If the open resolves a gap, that takes precedence over later intraday extremes. If both levels are touched with no resolving opening gap, stop-first is a conservative assumption and the outcome is marked ambiguous. Entry-session OHLC is used only for execution after open entry; it is excluded from ATR.

The simulator still requires callers to establish completed consecutive sessions and compatible price bases. The persistent service supplies that validation. It quarantines duplicate/invalid OHLC, never fills or skips a missing session, checks signal-close timestamps and timestamp ordering, and takes availability from scan completion. Entry is the first exchange open **strictly after** availability, plus zero, one or two session delays. Availability later than the source cutoff is invalid. Candles closing after the source cutoff cannot produce a completed outcome.

All research arithmetic uses a 28-digit Decimal context with `ROUND_HALF_EVEN`; stored prices and metrics remain decimal strings in JSON rather than binary float conversions. No tick rounding is invented. Fees are assessed on both entry and exit notionals. Net R divides net return by the initial fill-to-stop risk percentage, not by the realised loss; a stop gap can lose more than one R.

## Research profiles

All profiles are version 1, use a maximum of 10 exchange sessions, fees of 10 bps per side and adverse slippage of 5 bps. They include both selected and non-selected candidates, with separate summary segments. The configuration definitions and SHA-256 hashes are persisted in every run.

| Profile | Side | Delay | Levels | Anchor |
| --- | --- | ---: | --- | --- |
| `buy_original_v1` | BUY | 0 | Original stop and target | Original signal levels |
| `buy_delay2_fixed_3_6_v1` | BUY | 2 | 3% stop, 6% target | Market open |
| `buy_delay2_atr_1.5_3_v1` | BUY | 2 | 1.5 × ATR stop, 3 × ATR target | Market open |
| `buy_delay2_atr_2_4_v1` | BUY | 2 | 2 × ATR stop, 4 × ATR target | Market open |
| `sell_original_v1` | SELL | 0 | Original stop and target | Original signal levels |
| `sell_delay0_fixed_3_6_v1` | SELL | 0 | 3% stop, 6% target | Market open |
| `sell_delay1_fixed_3_6_v1` | SELL | 1 | 3% stop, 6% target | Market open |

Original baseline means retaining original protective levels and evaluating entry at the eligible market open; it does not assume execution at the historical signal's reference price. Outcomes preserve `signal_entry`, `signal_stop` and `signal_target` separately from generated levels, the market open and simulated fill. The simulator's `original_*` fields describe the levels supplied to that invocation, which may be generated levels.

Custom configurations can select `FILL` anchoring for fixed/ATR modes, set `selected` to true or false, set a minimum RR, or change fees, slippage and the holding period. Use new experimental names when changing settings. The built-in seven profiles remain unchanged. `maximum_stop_percent` defaults to null: no distance cap. `extreme_stop_percent` is an explicit research diagnostic threshold of 10%; it flags distances but does not clamp or reject them.

### ATR definition

`SMA_TR_14` requires the **15 immediately preceding consecutive exchange sessions**. Each must have a valid candle completed before the entry open. For the final 14 candles:

```text
TR = max(high - low, abs(high - previous_close), abs(low - previous_close))
ATR = sum(14 true ranges) / 14
```

The entry candle and all future candles are excluded. A missing, duplicated or invalid candle in this history invalidates ATR for that proposal. Dates and the 14 true ranges are exported for audit. Wilder ATR is not implemented and its method identifier is rejected. Generated nonpositive levels or zero distances are rejected explicitly rather than clamped. Actual proposed stop-distance percentages and extreme-distance flags remain visible.

## Running and reproducing

From this workspace, with the project's Python dependencies installed:

```sh
python -m autot.signal_intelligence.simulation_service run \
  data_storage/signal_intelligence/research_runs/91cb9f337e094a41a829035f8cbccc9b
```

The command prints a new `data_storage/signal_intelligence/simulation_runs/v1_<uuid>/` directory. It never replaces an existing run. The source metadata must identify a completed V2 run, all candidate IDs must be unique, and the declared event count must match its instrument files. Source bytes are hashed and only read. The source's `as_of` is the observation cutoff; replaying later does not extend the available history.

Optional arguments:

```text
--output-root PATH
--configurations PATH   JSON array of SimulationConfig definitions
--freeze PATH           Previously created freeze.json
```

Python API:

```python
from dataclasses import replace
from autot.signal_intelligence.simulation_profiles import profiles_v1
from autot.signal_intelligence.simulation_service import run_simulations

custom = replace(profiles_v1()[1], name="buy_fill_anchor_experiment_v1",
                 level_anchor="FILL", minimum_risk_reward="1.8",
                 maximum_stop_percent="8", holding_sessions=15)
run_simulations(source_path, configs=[custom])
```

Every run contains:

- `metadata.json`: status, run/source identities, source file hashes, observation cutoff, engine code hashes, calendar definition, Python version, Decimal policy and optional freeze hash.
- `configurations.json`: complete definitions and configuration hashes.
- `outcomes.json` and `.csv`: one row per matching event/profile, including status, evidence, level anchor, risk, costs and returns where observable.
- `summary.json` and `.csv`: profile metrics; JSON also contains market, selection, local scan-date, originating scanner-configuration and validation-label breakdowns.
- `matched_comparisons.json` and `.csv`: shared candidate counts, completed-pair candidate IDs, identical-cohort summaries and mean paired differences.
- `data_quality_exclusions.json` and `.csv`: invalid source/price/timestamp/ATR/holding observations with reasons.
- `assumptions.json`, `limitations.json`, and, if used, a copy of `freeze.json`.

A failed run retains `FAILED` metadata and its error; partial outputs must not be treated as a completed run. JSON/CSV metrics are deterministic for identical source files, configuration, calendar and engine. UUIDs and execution timestamps intentionally differ. No single mutable “latest results” file is maintained. Outputs are under the repository's existing ignored `data_storage/` directory; archive them separately when sharing or preserving research evidence.

## Outcomes and statistical denominators

| Status | Meaning |
| --- | --- |
| `COMPLETED` | Observed stop/target exit, or full-horizon time exit. Net returns and R exist. |
| `ENTRY_REJECTED` | No simulated trade: level geometry, minimum RR, optional maximum risk distance, or nonpositive generated levels. |
| `INVALID` | Unaccepted source compatibility, bad timestamps, missing/invalid required price evidence or ATR history. |
| `PENDING` | Planned entry session has not completed at the source cutoff; its daily candle cannot be used yet. |
| `INSUFFICIENT_OBSERVATIONS` | A valid entry and consecutive observations exist, but no exit or full horizon has yet been observed. |

Candidate opportunities count all source events matching the profile's side and selection filter. Eligible opportunities require accepted compatibility, valid timestamps, usable entry data and any required ATR history. Entry rejections count as eligible proposals. A post-entry observation gap retains eligibility but has an invalid, unresolved outcome. Pending entry sessions and pre-entry data exclusions do not count as eligible.

Mean/median return, win rate (strictly positive net returns), best/worst trade, average holding duration, exit distribution and mean net R use **completed trades only**. Equal-notional profit factor is sum of positive net percentage returns divided by the absolute sum of negative net percentage returns. It is null with an explicit state when there are no losses; infinity is not encoded as JSON. Stop-distance statistics cover measured proposed fills, including relevant entry rejections.

Return per eligible opportunity is completed net-return sum divided by eligible opportunities **only when every eligible outcome is resolved**. Rejections contribute no trade profit; incomplete or invalid post-entry outcomes do not become zero-return trades. The metric is null when unresolved eligible outcomes exist. The observed return sum and unresolved counts remain available. This guards against presenting censored returns as a full opportunity-return estimate.

Matched comparisons intersect candidate IDs and then retain pairs completed in both configurations. They report shared candidates, excluded/unresolved counts and completed-pair IDs. This controls event composition but does not remove outcome-dependent completion bias. Unequal completed counts and short follow-up make naive profile rankings misleading.

Date-cohort counts, largest date share, instrument exposure counts, repeated-instrument counts and unique scan/instrument counts are reported per profile and segment. These are descriptive candidate-level results, not a capital-constrained portfolio or independent statistical trials. No IID confidence interval or significance claim is produced.

## Forward validation preparation

Freeze configurations after development, listing **all** completed V2 sources used during development:

```sh
python -m autot.signal_intelligence.simulation_service freeze \
  data_storage/signal_intelligence/freezes/experiment_v1 \
  data_storage/signal_intelligence/research_runs/91cb9f337e094a41a829035f8cbccc9b
```

Creation records the actual UTC timestamp, configuration hashes, source hashes, development candidate IDs, engine code hashes, calendar/precision policy and a hash of the complete freeze. The destination must not exist. There is no backdating option. A changed configuration or research engine cannot reuse the freeze. A genuinely new experiment requires a new freeze and future observations.

Replay a later stored V2 run with `--freeze .../freeze.json`. A known development candidate or source is labelled `DEVELOPMENT`. An unseen candidate is `FORWARD_ELIGIBLE` only when its signal time, observation time and scan-completion time are all strictly after the freeze, and the source cutoff is also later. Everything else is `RETROSPECTIVE`. Without a freeze, every result is retrospective. Older signals imported later therefore cannot masquerade as forward observations.

The software never automatically labels results `OUT_OF_SAMPLE`. Forward eligibility is necessary evidence, not proof that researchers avoided future tuning or that provider history is point-in-time clean. Hashes detect accidental edits but a local file cannot cryptographically prove when it was created: archive the freeze in a trusted versioned or timestamped store for stronger evidence. Include every development source in the inventory; this service cannot discover unrecorded external research. No broker integration or new scheduler is involved.

## Validation

```sh
python -m pytest tests/test_signal_intelligence_*.py -q
```

Coverage includes existing calculations, historical research/session validation, both trading directions, gap execution, slippage geometry, costs, short-horizon early exits, missing/invalid candles, calendar delays, strict pre-entry ATR, anchor differences, risk filters, denominator handling, matched cohorts, source preservation, deterministic exports and freeze safeguards.
