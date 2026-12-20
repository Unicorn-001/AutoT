# Paper Trading Control Centre V1

The **WORKSPACE → Paper Trading Control Centre** page presents saved operational evidence. Refresh is manual; the existing global scanner-progress fragment continues its independent polling. Rendering performs no scans, downloads, simulations, delivery attempts, backups, recovery, trading or lifecycle actions.

## Phase 6A presentation

The runtime basename, observation time and manual refresh stay visible. Expand **Technical information** to distinguish runtimes with the same basename and check the full directory, checkout, branch, Git commit and OS/Python environment.

The operational summary groups backup warnings, broker restrictions, recovery advisories, service issues and missing evidence from one observation. The summary never assigns a readiness rating or authorizes execution. Guard results describe only their own prerequisites. The four paper counts share one row on wide screens. The two service rows pair dashboard with notifications and paper monitor with automatic scanner. Streamlit columns stack on narrow screens and use the existing theme.

- Green marks Running or Idle, orange marks Stale or Degraded, red marks Stopped or blocked, and neutral marks Disabled or Unavailable. Every service state has a text label.
- Notification configuration is independent of process evidence. Disabled configuration leaves independent dispatcher liveness unavailable. Expand delivery evidence for pending counts and historical outcomes.
- Heartbeat ages use days, hours, minutes and seconds. Worker expanders retain exact whole seconds, timestamps, results and error counts. Invalid or future ages remain unavailable.
- Recovery evidence lists each advisory in order, database states, interrupted run counts, lock evidence and catch-up statuses. Known messages are allowlisted. Unclassified filenames, unknown free text and raw errors stay private. Repeated explanations are grouped in the summary.
- The dashboard request confirms only its own execution. The existing supervisor status RPC requires a manager whose constructor prepares private directories and launches Git. No independent authoritative read-only ownership API was found. The page leaves ownership unavailable and does not probe sockets, inspect saved PIDs for ownership or add manager commands.

## Architecture and evidence

- `web_app.py` dispatches this workspace before `initialize_runtime()` and `ConfigurationManager()`. All existing workspace dispatches remain intact. Navigation does not modify paper-confirmation or scanner state.
- `application/system_health.snapshot(integrity=False)` owns service classification, lock detection, timing, paper counts, recovery diagnostics and backup metadata. The adapter translates its classifications into Running, Idle, Disabled, Stopped, Stale, Degraded and Unavailable; it does not calculate new liveness deadlines.
- `paper_monitor.read_status()` supplies ledger counts, the last scheduled cycle/success/failure, heartbeat and expected run. Counts are displayed only when recovery diagnostics confirm readable paper storage. Missing storage is never presented as zero trades.
- `application/recovery.diagnostics()` supplies database validation, interrupted-work evidence, catch-up status, runtime inventory and broker recovery state.
- `service_manager.require_valid()` and `require_quiet()` are reused as pure guards to explain operational restrictions. No `Manager` is constructed, no supervisor RPC is issued, and no runtime coordination lock is created by this page.
- `backup.backup_health()` reads backup metadata. Verification at creation is distinct from a new integrity check. This page never invokes `verify_backup()`.
- `notifications.read_status()` supplies paper/scanner outbox counts and timestamps. A read-only schema-presence check prevents missing outboxes from appearing empty. Notification payloads, account identity, raw exceptions and logs are excluded from display.
- Runtime identity uses `runtime.data_dir()` and `PROJECT_ROOT`; application version is the Git HEAD commit read directly from metadata, including linked-worktree and packed-ref layouts. No Git subprocess runs during rendering. The page identifies local OS/Python environment and explicitly leaves deployment role unknown.
- Broker restrictions come from recovery diagnostics, with documented explanations for restored environment, missing history, unverified identity and adoption-required quarantine. Unknown evidence never becomes permission to execute.

The existing Home, System Health, paper dashboard, runtime coordination, recovery, backup and service manager were inspected before implementation. Their trading, risk, recovery and process-management implementations are unchanged.

## Limits

- Dashboard Running means this request is executing; it does not establish supervisor ownership or future availability.
- Independent notification dispatcher liveness is unavailable. Delivery history does not prove continued delivery.
- Scanner diagnostics do not expose a dedicated last-success query; an earlier success is unavailable when the latest run is not successful.
- Provider failures/counts and monitoring history are shown; raw messages remain private. No market-bar freshness check or provider-history catch-up validation is performed.
- Snapshots across stores are observations, not an atomic cross-database transaction. No automatic workspace refresh is scheduled; use Refresh or navigate back.
- Git HEAD identifies the checkout baseline, not the contents of uncommitted changes. No deployment-role or broker-account identity is inferred from a directory name.
- Existing SQLite `mode=ro` diagnostics can create transient empty WAL/shared-memory read-lock sidecars. They do not initialize schemas or change durable database contents. The regression test checks unchanged pre-existing bytes and permits only these SQLite sidecars.
- Existing diagnostic readers perform their normal inventory and metadata work once per requested snapshot; no integrity scan, market work or lifecycle operation is added.

## Manual browser acceptance checklist

Use an **isolated disposable runtime**, never an existing forward-testing runtime for acceptance setup. Earlier manual browser verification confirmed rendering and agreement with available terminal diagnostics before this refinement. Streamlit AppTest covers the revised layout and navigation. The revised wide and narrow layouts still need visual confirmation in both themes.

- [ ] Open Control Centre from the grouped sidebar; confirm the runtime identifier, then expand Technical information for the directory, checkout, branch, Git commit and environment.
- [ ] Navigate to Home, Scanner, Paper Trading, Settings, System Health and Research Laboratory, then back; verify layout/theme and existing exports remain usable.
- [ ] With fixture scanner progress active, navigate through Control Centre and verify one global progress display remains visible and advances normally.
- [ ] Prepare a paper confirmation in the disposable runtime; visit Control Centre and return. Verify draft, preview and rejection/confirmation safeguards persist.
- [ ] Inspect fresh waiting, actively working, disabled, stopped, stale and degraded fixture services. Configuration and saved PID must not imply live operation.
- [ ] Compare an empty initialized ledger with missing/corrupt storage: zero counts versus Unavailable.
- [ ] Inspect held/review trades, recovery requirements, validation failures and safe-shutdown/backup restrictions.
- [ ] Expand service, notification and recovery evidence. Confirm timestamps/counts remain useful and no raw payloads, secrets or logs appear.
- [ ] Inspect backup metadata. Confirm verification at creation never claims a fresh check.
- [ ] Inspect each broker quarantine state and unavailable evidence. Confirm there is no execution authorization or action button.
- [ ] Refresh repeatedly; verify no jobs, provider requests, trades, delivery attempts, backups or managed processes are created.
- [ ] Check narrow and wide windows and existing dashboard themes for readable stacking and expanders.

## Phase 6A validation record

Branch `feature/paper-control-centre-v1` remained at `17f9b4457068233bcfc599c0fa98af65d9d01fa5`. The supplied baseline was 2,319 passing tests, including the existing service-manager cleanup correction. Eight new presentation cases cover layout, identity, ages, advisory privacy, uncertainty and refresh. Existing assertions remain intact.

```sh
env -u AUTOT_DATA_DIR -u AUTOT_BACKUP_DIR venv/bin/python -m pytest -q tests/test_control_centre.py tests/test_dashboard_v2.py tests/test_web_app.py tests/test_system_health.py tests/test_recovery.py tests/test_backup.py tests/test_yfinance_cache.py
env -u AUTOT_DATA_DIR -u AUTOT_BACKUP_DIR venv/bin/python -m pytest -q
```

- Control Centre alone passed 52 tests in 4.91 seconds.
- Focused offline regression passed 185 tests in 21.28 seconds.
- Full offline regression passed 2,327 tests in 72.97 seconds.
- All 348 tracked files outside the four pre-existing tracked edits matched HEAD. Starting hashes matched for navigation, app dispatch, web tests, service-manager tests and the untracked read-only adapter. This refinement changed only the display, Control Centre tests and this document.
- Before and after SHA-256 inventories matched for 9,933 files across repository runtime data, logs, performance outputs, other worktrees and external runtime and backup directories. These included 28 forward-test-v1 files. The inventory excluded Git metadata, bytecode, pytest caches, node_modules and standard venv/.venv directories.
- The same three Python PIDs remained after testing. No new Python, Streamlit or AutoT processes or temporary asm- runtime directories remained. Seven additional manager socket paths remained on disk. No process held those paths according to lsof. They were left untouched. No operator runtime lifecycle commands were issued.
- Tracked diff and untracked file whitespace checks passed. All work remains uncommitted.
