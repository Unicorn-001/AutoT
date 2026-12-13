# AutoT Dashboard V2

## Scope and architecture findings

Phase 1 starts at `2885e14` on `feature/dashboard-v2`, in AutoT-intelligence only.
Streamlit 1.65.0; baseline supplied: 1,922 repository tests. This is presentation
work, with no engine, execution, research-source or risk-rule changes.

`web_app.py` initializes runtime and configuration with protected startup errors,
loads settings, selects a workspace, and dispatches to existing display functions.
Originally an unkeyed horizontal Workspace radio defaulted to Scanner. Broker and
System Health returned before scan status. All other workspaces shared the status
fragment. Saved results are loaded through `ScanStore().latest()` and retained as
`session_state['scan']` in Scanner. Latest successful/partial saved results can
predate the latest attempted run; these are separate observations.

### Service review for Home

* `ScanStore().latest()` reads saved JSON. The constructor ensures scanner schema
  and notification outbox tables exist; this existing initialization is retained.
  Home never creates a scan run or writes a result.
* `system_health.snapshot(integrity=False)` projects settings, scanner locks and
  persisted state, paper-monitor counts, recovery diagnostics and backup metadata.
  Its paper reader uses SQLite read-only mode; it does not instantiate Ledger or
  PaperTradingService. Recovery `diagnostics` reads evidence, not recovery actions.
  Lock checks briefly probe existing locks without creating or retaining them.
  Backup health reads metadata and does not create or restore backups.
* Home marks paper counts unavailable when recovery identifies missing/error
  storage, rather than interpreting the paper reader's missing-file zero defaults
  as observed counts.
* `SignalIntelligenceReader` reads allowlisted saved resources. Home lists research
  and simulation metadata and reads only the latest supported completed simulation
  summary. It never reads outcomes, instruments, configurations or freeze contents.
* Existing runtime probing and SettingsStore initialization remain unchanged.
  Read-only Home means no trading/research/configuration mutations, not a promise
  of zero startup filesystem writes.

## Functionality preservation matrix

| Workspace / display | Preserved functionality and evidence | Verification |
| --- | --- | --- |
| Scanner / scan_display | Market/index normalization, benchmark choice, CSV upload, form inputs, Run Scan, refresh; counts, failures, ranked/top results, opportunity reasons, saved source/profile evidence; paper opportunity review | test_web_app, test_scan_status_web, test_dashboard_v2 |
| Paper Trading / paper_display and paper_journal | Currency accounts, pending/open/closed trades, explicit update/cancel/close, review warnings, holds/releases, monitor and notification diagnostics, admission/exposure, fill comparison, performance journal and exports | paper, paper audit/holds/monitor, portfolio risk and notifications web tests |
| Real Trade Journal | Manual add/edit/close workflows, open/incomplete and closed records, details and execution comparisons | test_real_trade_journal_web |
| Broker / eToro Demo | Explicit connection/quote requests, linked confirmed demo orders, reconciliation, confirmed close, shadow comparison; demo-only restriction | existing broker tests; global status navigation coverage |
| Research Laboratory / signal_intelligence_display | Simple/Advanced modes; independent run selectors; Overview, Signal performance, Strategy comparison, Trade explorer, Risk intelligence, Data quality, Forward validation, Advanced evidence & exports; filters, pagination, original JSON downloads | test_signal_intelligence_display; navigation and Home read allowlist tests |
| Settings | Active profile/revision/hash, enforced vs inactive limits, profile activation, draft editing, reset/restore confirmation, explicit versioned save, protected semantics, history | test_settings_web; draft navigation regression |
| System Health / Status | 15-second fragment; locks/heartbeats, configured vs observed status, counts/holds/reviews, warnings, runtime directory, recovery and backup diagnostics | existing system health tests; global status coverage |
| Embedded context and strategy displays | Market, broad-market and sector context, supporting evidence; strategy analysis, outcome completeness, candidate observations and CSV/draft proposal exports | existing context and strategy web tests; unchanged renderers |
| New Home | Saved scan overview and ordered historical previews, paper counts, observed automation state, small research summaries, warnings and workspace shortcuts | test_dashboard_v2 |

No workspace interior was rewritten. Controls, exports and evidence remain in
their original workspaces; Home is an additional summary, not a replacement.

## Navigation and session-state contracts

Native sidebar buttons use stable `nav:<original workspace label>` keys. The
non-widget `workspace` session key defaults to Home, survives app and fragment
reruns, and resets to Home in a new browser session. Original seven dispatch
identities remain exactly unchanged. Home shortcuts use `home:<workspace>` and
the same callback. The sidebar groups WORKSPACE, TRADING, INTELLIGENCE and SYSTEM
contain only implemented pages. Streamlit owns collapse and mobile layout.

Existing `scan`, `paper_draft`, `paper_preview`, `paper_rejected_draft`,
`real_trade_detail`, and settings draft/version/epoch contracts are retained.
Research widget keys remain unchanged. Home never overwrites `scan`.

Scanner's existing `universe_mode`, `market`, `scanner_index`, `custom_benchmark`
and new explicit `scanner_period`, `scanner_interval`, `scanner_top_n` keys are
kept across navigation to prevent Streamlit widget cleanup losing submitted
values. Country/index normalization still runs before rendering the index widget.
Browser-side edits inside the scanner form are not sent until submission: leaving
before submitting may lose them. CSV uploads remain transient and must be
reattached after leaving Scanner. The Scanner UI explains both limitations.

Settings already captures field edits in `settings_draft` on each widget rerun.
That draft persists across navigation, including invalid values. The original
identity check reloads it when another settings revision/profile becomes active.
Settings profile-name, note, duplicate-profile checkbox and profile selector are
widget-local and reset after leaving, as before; this phase does not promise
persistence for those auxiliary controls. Paper confirmation form widget values
retain existing Streamlit lifecycle semantics; its durable review identity and
snapshot are unchanged. No activation or save occurs on navigation.

## Scanner submission and global status

The original form validates nonblank period/interval and in-memory CSV input
(size, UTF-8, symbol column and symbols) before assembling the same request from
saved settings. Settings warnings block submission. Only Run Scan calls the
existing background `launch`; success reruns the app. Failures stay generic in
the browser with details logged server-side. No new worker or launch path exists.

Exactly one call to unchanged `render_scan_status()` is placed after navigation
and before any workspace dispatch, including Broker, Home and System Health.
Its `@st.fragment(run_every='2s')` remains unchanged. The health workspace retains
its independent 15-second fragment. Status read failures retain existing handling.
Startup failure still exits before navigation/status, preserving startup protection.

Queued, starting, loading/fetching, analysing, ranking, completed, partial,
failed and no-work presentations are unchanged. Real processed/total counts are
used; missing totals produce no percentage. Symbol processing is not overall
completion. Durable status supports navigation and new sessions; saved results
remain available during/after a subsequent scan. Home snapshots update on full
rerun or Refresh dashboard; only the global status fragment polls every two seconds.

## Safety boundaries and presentation

Home does not call broker clients, paper trading/reconciliation services, market
price providers, research engines, configuration saves or profile activation.
It does not change frozen files, strategy calculations, ranking or risk enforcement.
Existing paper confirmation, admission checks, quote-unit acknowledgement,
idempotency and protected execution semantics remain intact. Broker remains
explicit-confirmation demo only; real-money execution is not introduced.

Home labels absent/invalid values Unavailable, preserves saved opportunity order,
shows at most five previews and explicitly labels reference prices historical in
scanner quote units. Saved market/universe/profile/period/interval come from the
saved result, never current settings. Trade quality is a score, not a success
probability. Research profile counts refer to saved simulation summary profiles,
not active trading configuration profiles. Forward labels are descriptive saved
cohorts, not proof of freeze integrity, forward profitability or trading readiness.

New reusable components supply headings, metric rows, text status indicators,
empty states, UTC timestamps, opportunity previews and advanced disclosure.
Native Streamlit containers/widgets provide responsive layout without injected
HTML, JavaScript, CSS selectors or fixed widths. `.streamlit/config.toml` sets a
dark-first palette and a light-mode accent using supported theme configuration:
https://docs.streamlit.io/develop/api-reference/configuration/config.toml
Status includes text rather than relying on colour alone.

## Implementation phases

1. **Current: shell and read-only Home.** Inventory, grouped navigation, one global
   status fragment, reusable presentation helpers, supported theme, deterministic
   safety/state tests and full regression.
2. **Future, separate scope:** refine individual workspace presentation after
   review, preserving the inventory and detailed evidence/exports.
3. **Future, separate scope:** evaluate richer summaries and usability/accessibility
   improvements with explicit requirements and further testing. No placeholder
   pages or engine changes are included here.

## Validation and operation

Existing AppTest navigation calls now select stable sidebar button keys; tests
that exercise scanner controls explicitly enter Scanner after the new Home default.
The startup failure test still exercises initialization directly. Existing
behavioural assertions remain intact. New deterministic Home/shell tests use
isolated runtime storage, synthetic saved records and forbidden-action spies.

Launch from this worktree with `python -m streamlit run web_app.py`.
Set `AUTOT_DATA_DIR` to the intended runtime directory for isolated manual review.
No commit or merge is part of this task. See final delivery for regression results.

### Phase 1 verification results

* Targeted UI regression: **153 passed** (28.46 seconds).
* Additional Home, daily-scanner, health and relocation/runtime checks:
  **107 passed** (8.24 seconds), including three further Home edge-case tests.
* Final full repository suite: **1,939 passed** (46.58 seconds), consisting of
  the 1,922-test baseline plus 17 new dashboard cases.
* `git diff --check`: clean. Streamlit 1.65.0 parses the dark/light theme and
  sidebar override. The darker selected-navigation accent has 5.56:1 contrast
  against white button text; the suggested blue remains the main dark accent.
* Initial regression failures were old navigation/default-page assumptions;
  their setup was adapted without removing behavioural assertions.
* No manual desktop/mobile browser visual review was performed. Responsive
  behaviour uses native Streamlit sidebar, columns and stretch-width controls.
* No commits, merges, engine edits or modifications to other worktrees.

## Phase 2C — Individual Stock Analysis

Starting checkpoint: `49e892b` on `feature/dashboard-v2`; independently verified
baseline of 1,970 tests. This phase changes Scanner presentation only.

The opportunity list now uses one native selector and one overview card, preserving
saved order and the saved `top_trade_opportunity_count` limit. Confidence and
agreement accompany the original symbol, signal, quality, reference, stop, target
and saved risk/reward. Counts still describe displayed versus total opportunities.
The detailed opportunity table, all qualification explanations, diagnostics, top
ranked results and full ranked results remain available without altered values.

`stock_analysis_display.py` projects saved rows only. A native Vega-Lite chart
places three labelled points on a quantitative price axis. BUY requires
stop < reference < target; SELL requires target < reference < stop. Display-only
Decimal arithmetic calculates `(level - reference) / reference * 100`; the UI
shows absolute distance, above/below direction and signed percentage change.
Risk/reward is always the original saved value, never reconstructed from rounded
prices. Missing, boolean, malformed, non-positive, non-finite, equal or wrongly
ordered levels suppress the chart and percentage output. Values that overflow,
underflow or lose ordering when converted to the chart's float representation
also suppress geometry. Raw evidence remains accessible. No candle chart is
invented from these three levels.

“Understand this opportunity” groups the saved qualification explanation,
strategy signals/features, trend/volume/support/resistance/relative-strength
values, sizing/vote evidence and historical backtest summary. Missing sections
say unavailable. Strategy signals are distinguished from raw indicator readings;
saved backtest results are not portrayed as performance of the proposed trade.
“Advanced evidence” exposes the complete original opportunity and saved scan,
universe, settings and profile identity. Summary price/score rounding never flows
back into saved data or execution.

Qualification explanations use the saved scan quality threshold first, then the
saved monitoring configuration, and only then the legacy scanner minimum of 70.
An explicitly malformed saved threshold remains unavailable. No current settings
are substituted and no opportunities are requalified, sorted or removed.

The durable `stock_analysis_selection` session entry stores a snapshot fingerprint
and original displayed index. The selector widget key includes that fingerprint,
which covers the run/timestamp, saved configuration, universe and displayed rows.
Navigation can clean up its widget without losing the durable selection. Replaced,
reordered or changed snapshots reset selection, including legacy scans with no run
ID. Neither scanner draft keys nor the global two-second status fragment changed.

### Deliberately retained workflow locations

The original market-context, broad-market and sector renderers remain together
under “Market and sector context”, still keyed by original run and opportunity
index. All displayed opportunities' panels remain accessible there, with their
existing explicit fetch/assessment actions and JSON exports. This avoids changing
context widget lifecycle or hiding another opportunity's saved assessment on
selection. The single-stock summary points to that section; it does not duplicate
assessments or fetch new observations. Invalid symbol/direction gets an explicit
unavailable message rather than an assessment control.

Paper-trade controls remain in “Paper trade a daily opportunity”, after scan
results. They intentionally remain independent of the analysis selector: an
existing draft continues to review its original stock. Eligibility, quote units,
admission, preview, acknowledgement, confirmation, rejection and duplicate checks
are unchanged. The original paper controls continue to list all opportunities as
before, independently of the presentation limit.

### Limitations and acceptance

Standard saved scan rows have no candle history or raw RSI/MACD readings. This
phase does not download or reconstruct them. Context may be absent, or may reflect
an assessment made after the signal; original timestamp/freshness labels remain.
Opening the view can retain existing context-store schema initialization, but
cannot launch a scan, fetch a quote, assess context, trade, execute research or
save/activate settings without an existing explicit user action. Native collapsed
expanders still execute their rendering code in Streamlit; they are visual
disclosure, not a lazy-loading boundary.

No new strategy-level performance query or paper-service call is added to stock
analysis. General strategy analysis remains in its existing paper workspace.
Native chart geometry uses floating-point positions; exact source strings remain
in tooltips and advanced evidence, and only percentages are display calculations.
Percentage labels use two decimal places. Manual desktop/mobile and dark/light
browser appearance has not been verified by the automated Streamlit tests.

Manual acceptance: launch `python -m streamlit run web_app.py` with
`AUTOT_DATA_DIR` pointing at an isolated runtime containing saved sample scans.
Open Scanner, select BUY and SELL opportunities, check level order and distances,
open supporting/raw evidence, and inspect both ranked tables. Change selection,
navigate Home → Settings → Scanner, and confirm selection and scanner inputs
persist. Replace the saved scan and confirm selection resets. Inspect the retained
context panels/downloads and paper review; selecting analysis alone must create
nothing. With an active scan, confirm there is one independently updating global
status component. Repeat at desktop/mobile widths and in dark/light themes.

### Phase 2C verification results

* Added **46** offline regression cases; no existing tests or assertions changed.
* Targeted UI/context/settings/paper/risk suites: **843 passed, 0 failed,
  0 skipped**, exit **0** (38.44 seconds).
* Full `python -m pytest tests/ -q --tb=short`: **2,016 passed, 0 failed,
  0 skipped**, exit **0** (50.42 seconds), using the requested AutoT venv.
* Initial targeted run: 58 passed / 3 failed due to `70.0` versus `70` threshold
  text. Presentation was corrected; all subsequent affected tests passed.
* Protected-source diff against `35075d1`: empty. Status fragment and entry point
  unchanged from `49e892b`. Whitespace checks passed, including new files.
* Final SHA-256 manifest: all 878 runtime files unchanged, including 862 files
  under `data_storage/signal_intelligence`. One comparison during the running
  suite failed; its differing paths were not captured. Two post-suite comparisons
  matched completely. A pre-existing Streamlit process was running; the transient
  discrepancy cannot be attributed from the available evidence.
* No commits, pushes, merges, changes to other worktrees, or manual browser review.
