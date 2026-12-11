# Signal Intelligence V1 — saved research results

Source: `91cb9f337e094a41a829035f8cbccc9b`, observation cutoff **2026-12-10 21:07:45 UTC**. All results are development research, not out-of-sample results. The 1,017 source events comprise 744 calculated events, 263 reference mismatches and 10 price-data-unavailable events. Unaccepted source events remain excluded for every applicable profile.

[Primary outputs](data_storage/signal_intelligence/simulation_runs/v1_167dcf5c445b4c84bc8f545cf896b7f4/summary.json) · [CSV summary](data_storage/signal_intelligence/simulation_runs/v1_167dcf5c445b4c84bc8f545cf896b7f4/summary.csv) · [Per-event CSV](data_storage/signal_intelligence/simulation_runs/v1_167dcf5c445b4c84bc8f545cf896b7f4/outcomes.csv) · [Matched comparisons](data_storage/signal_intelligence/simulation_runs/v1_167dcf5c445b4c84bc8f545cf896b7f4/matched_comparisons.json)

Independent replay `v1_3822930d15cf431d9db650bd343f982f` produced byte-identical configurations, outcome exports, summaries, matched comparisons and exclusion JSON. Source file hashes remained identical to those recorded before implementation validation. Historical outputs and the first implementation-check simulation run were preserved.

## Observation completeness

Counts below are per profile. An event appears in each applicable experiment; these rows must not be summed as unique signals.

| Profile | Eligible | Completed | Rejected | Insufficient observations | Invalid |
| --- | ---: | ---: | ---: | ---: | ---: |
| buy_original_v1 | 542 | 488 | 16 | 38 | 188 |
| buy_delay2_fixed_3_6_v1 | 540 | 389 | 0 | 150 | 191 |
| buy_delay2_atr_1.5_3_v1 | 540 | 324 | 0 | 213 | 193 |
| buy_delay2_atr_2_4_v1 | 540 | 278 | 0 | 258 | 194 |
| sell_original_v1 | 202 | 119 | 82 | 1 | 85 |
| sell_delay0_fixed_3_6_v1 | 202 | 193 | 0 | 9 | 85 |
| sell_delay1_fixed_3_6_v1 | 202 | 187 | 0 | 15 | 85 |

No entry sessions are pending in this particular snapshot. Invalid counts include source exclusions and any required missing/invalid session. Eight profile/event outcomes became unresolved because of holding-session data gaps; six proposals lacked usable delayed-entry data. Source exclusions account for the remaining 1,007 invalid profile/event rows.

**Return per eligible opportunity is null for every profile because each has unresolved eligible observations.** Incomplete observations have no net-return field. Completed-only means below can be biased by early exits and unequal follow-up; they are not full-cohort performance estimates or a basis for selecting a winner.

## Completed-trade descriptive statistics

Values are rounded here for reading; JSON and CSV preserve Decimal values.

| Profile | Mean net % | Median net % | Win % | Profit factor | Mean net R |
| --- | ---: | ---: | ---: | ---: | ---: |
| buy_original_v1 | -1.2692 | -2.1060 | 20.2869 | 0.3350 | -0.5855 |
| buy_delay2_fixed_3_6_v1 | -0.5819 | -3.2939 | 36.5039 | 0.7174 | -0.1909 |
| buy_delay2_atr_1.5_3_v1 | 0.0570 | -0.2104 | 48.7654 | 1.0263 | -0.0230 |
| buy_delay2_atr_2_4_v1 | 1.0187 | 1.2164 | 60.0719 | 1.5941 | 0.1191 |
| sell_original_v1 | -0.1118 | -0.8357 | 37.8151 | 0.9159 | -0.1019 |
| sell_delay0_fixed_3_6_v1 | -0.0295 | -3.3062 | 38.3420 | 0.9855 | -0.0097 |
| sell_delay1_fixed_3_6_v1 | -0.2483 | -3.3062 | 35.8289 | 0.8881 | -0.0814 |

The fixed 3% market-open-anchored stops produce actual fill-to-stop risks of approximately **3.0485% BUY** and **3.0515% SELL** after 5 bps entry slippage. ATR 1.5× proposals have mean risk 4.5933%, maximum 13.5219%, and 12 proposals above the explicit 10% diagnostic threshold. ATR 2× proposals have mean risk 6.1078%, maximum 18.0125%, and 37 above that threshold. No stop-distance cap was applied.

## Concentration and dependence

Across the 730 BUY candidates, 226 (30.96%) share the 2026-11-15 local scan date. There are 306 unique instruments and 12 scan runs; 154 instruments recur, with as many as eight BUY observations for one instrument.

Across the 287 SELL candidates, 98 (34.15%) share the 2026-11-25 local scan date. There are 129 unique instruments and 10 scan runs; 73 instruments recur, with as many as six SELL observations for one instrument.

These cohort shares describe all side-matching source candidates, including data exclusions. Detailed eligible/completed counts, scanner configuration, market, selection and scan-date metrics are in `summary.json`. Outcomes overlap in time and instrument exposure; no independence or statistical significance is asserted. Matched completed-event comparisons retain the same IDs on both sides but still have completion-selection bias.

## Frozen experiment record

Freeze timestamp: **2026-12-11T08:26:13.991911+00:00**.

Freeze SHA-256: `8e7aa7ac4d67dbd5260f30b17ec9d520d2d5fba4d107871519091d1af738aeb5`.

[Freeze record](data_storage/signal_intelligence/freezes/signal_research_v1_20261211T082613916353Z/freeze.json) contains all seven configuration definitions/hashes, this development source inventory, candidate IDs and the execution/validation code hashes. The saved replay used this freeze and labels all historical observations `DEVELOPMENT`. Only future unseen observations passing the timestamp gate can become `FORWARD_ELIGIBLE`; the software does not emit an out-of-sample certification.

Validation: **126 Signal Intelligence tests passed**, including the original 72 and 54 additional cases. Offline network-blocked replay, non-default Decimal contexts, strict ATR history, gap/ambiguity handling, censored outcomes, persistence and freeze checks are covered.

See [architecture, assumptions and usage](SIGNAL_INTELLIGENCE_RESEARCH.md) for exact denominators, execution assumptions, limitations and commands.
