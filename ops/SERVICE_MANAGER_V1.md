# Local service manager V1

The manager runs from the existing checkout and virtual environment. It installs no
launchd agent, login item, system service or shell configuration. It starts Streamlit
on loopback and only the paper monitor/daily scanner already enabled in saved settings.
It does not enable notifications, change profiles or grant broker execution authority.
Enabled services retain their normal catch-up and notification behavior.

## Commands on this Mac

These examples use the current operator configuration. Confirm the initialized
runtime and backup paths before running lifecycle commands.

```sh
cd /Users/sreedevpv/projects/AutoT
export AUTOT_DATA_DIR="$HOME/AutoT-runtime/forward-test-v1"
export AUTOT_BACKUP_DIR="$HOME/AutoT-runtime/backups"
export AUTOT_DASHBOARD_PORT=8507

./bin/autot-service status
./bin/autot-service start
./bin/autot-service dashboard
./bin/autot-service logs --service dashboard --lines 50
./bin/autot-service logs --service paper
./bin/autot-service logs --service scanner
./bin/autot-service stop --timeout 120
./bin/autot-service backup
./bin/autot-service restart --timeout 120
```

Equivalent commands are `venv/bin/python -m autot.service_manager <command>` or,
with the virtual environment activated, `python -m autot.service_manager <command>`.
No package installation or shell activation is needed for `bin/autot-service` when the
repository's existing virtual environment and dependencies are installed.
`--port` overrides `AUTOT_DASHBOARD_PORT`, which defaults to 8501 when unset.
Use the same runtime, backup directory and port for every command while a supervisor
exists. The browser command opens only `http://127.0.0.1:<port>`.

`--timeout` defaults to 60 seconds and accepts positive values up to 600. Start uses
it for readiness. Stop passes its own value to the supervisor for **each** child exit.
The stop client allows three such waits plus 60 seconds for checks, backup and
verification. Startup also includes a 60-second allowance for setup. Backup duration
has no hard bound. A client timeout does not cancel the supervisor operation.
Exit code 1 indicates refusal or failure. An `Incomplete` message with code 2 means
the outcome is unconfirmed. Inspect status and logs before retrying. A disconnected
restart client cannot initiate the next phase after shutdown.

An explicit absolute `AUTOT_DATA_DIR` is mandatory. Paths are expanded and canonicalized;
repository `data_storage`, missing required databases, aliased database files, malformed
stores and interrupted work are refused. The manager never initializes trading stores.
`AUTOT_BACKUP_DIR` uses the existing backup API's default when omitted (a sibling backup
repository). Runtime and backup paths must not contain one another. This tool cannot
prove that a directory is on persistent local disk; the operator must select appropriate
storage. It cannot determine that a healthy but wrong runtime was the intended one.

## Ownership and safety

A nonblocking lock serializes start, stop, restart and backup per runtime. The client
retains it across both restart phases. The supervisor inherits the locked descriptor
during startup and receives a copy over the Unix socket during shutdown. Its copy
protects the operation through backup and verification even if the client disconnects.
A separate lifetime lock protects supervisor ownership and excludes standalone backups
while a supervisor exists. After a failed stop, retry `stop` to finish the backup.
The supervisor retains actual `Popen` child handles.
Commands communicate through a private Unix socket, checking canonical checkout,
runtime device/inode, backup path and port. Persistent metadata is diagnostic evidence,
never permission to signal a PID. Immediately before SIGTERM, the supervisor checks its
unreaped child handle. No other thread reaps children, so a child cannot be replaced by
an unrelated process with a reused PID between that check and the signal.

Service startup reuses `autot.ops validate --service` for every selected service and
existing read-only health diagnostics. Streamlit must answer its local health endpoint, and macOS `lsof` must confirm the
owned child listens exclusively on the selected loopback address;
monitor/scanner require a held service lock, matching heartbeat PID and acceptable
health. Process existence alone is insufficient. Startup failure leaves any surviving
children supervised and reports them; it does not terminate potentially active work to
roll back a partial start. Inspect `status`, then use `stop` when work is safely quiet.

The manager refuses startup when authoritative locks or ambiguous same-user AutoT
processes are detected. Detection intentionally includes other runtimes/checkouts for
recognized worker commands: an ambiguous process is never adopted or killed. An occupied
dashboard port is refused. Stop external services through their original terminal or
supervisor, after reviewing their work. Do not delete lock files. If this supervisor
crashes, remaining services become external; the manager will not reconstruct ownership
from saved PIDs. No automatic restart/watchdog is provided.

Shutdown refuses pending/open trades (including held trades), outstanding reviews,
active update/scan locks, detached scan workers, queued/running scan records and recovery
conditions. It sends SIGTERM to owned dashboard, scanner and monitor children in order,
waiting for confirmed exits with bounded timeouts. Existing monitor/scanner handlers
finish work and release their locks. The manager repeats trading, recovery and worker
checks after dashboard exit and immediately before signalling the monitor. A failed
check stops the sequence and reports stopped and active children. The final monitor
check and signal hold the existing exclusive runtime writer lock. The manager releases
it before waiting so the monitor can persist its final heartbeat.

Shutdown is **not atomic**. External writers can bypass the lock, and even cooperative
writers can resume after the signal. Keep external writers stopped throughout maintenance.
A late change may prevent completion after children have exited. Inspect trade and
review counts and restore monitoring through the normal reviewed workflow if needed.
There is no force option or automatic SIGKILL. Existing service lock files stay in place.

After confirmed shutdown, the manager rechecks runtime state, external processes, locks
and the port, calls the same `create_backup(quiescent=True)` implementation as
`autot.ops backup --quiescent`, and explicitly verifies the resulting set. The manager
repeats the quiet checks after verification to catch changes during backup delays.
Backup failure
returns nonzero and leaves completion outstanding. Restart never proceeds after failed
shutdown or backup. `backup` never stops services; it applies the same quiet checks.
No backup sets are pruned or overwritten.

**Legacy CSV/JSON supplemental files prevent quiescent backup in the existing API.**
If the selected runtime contains such files, a stop can
finish stopping children but still fail its required backup, and restart will remain
blocked. Preserve those files. Follow `RUNTIME_DATA_PROTECTION_V2.md` for separately
reviewed migration; the manager supplies no online-backup fallback or bypass.

## Status and logs

`status` reads existing diagnostics and heartbeat/lock evidence, checks local dashboard
HTTP availability, and lists configuration, managed/external state, trade/review counts,
recovery errors, backup metadata and the existing broker recovery code. Missing or
unrecognized broker evidence displays `UNKNOWN`. Manager commands grant no broker
authorization. A busy supervisor may miss the two-second status deadline. In that
case ownership is unknown and independent health diagnostics are still shown. It never calls providers,
executes scans, repairs databases or changes saved settings. Backup verification in
status is the existing metadata assessment; use `backup` or `autot.ops verify-backup`
for full verification. Creation of private manager directories is the only setup side
effect of a first status command; operational databases are read-only.

Private manager metadata and logs live in `$AUTOT_DATA_DIR/.service-manager/` (0700;
files 0600). `ownership.json` records checkout/runtime/configuration identity and the launch commit.
An unavailable `lsof` command prevents readiness confirmation conservatively.
`manager.log`, `dashboard.log`, `paper.log` and `scanner.log` contain fixed lifecycle
messages, service names, failure categories and observed exit codes. Negative exit
codes identify terminating signals. Raw child stdout/stderr is suppressed because arbitrary provider errors can
contain credentials. This limits error detail; persisted service health remains available
through `autot.ops status`/`check` and the dashboard. Inspect those detailed diagnostics
privately. Existing detached scanner `scanner/worker.log` is owned by the existing
scanner mechanism and is not displayed by the manager.

`logs --service <name> --lines N` prints at most 1,000 lines (50 by default). There is no
follow mode or automatic log rotation/retention in V1. Archive logs manually with services
stopped; never remove lock files. The local control socket lives under the private
`/tmp/autot-manager-<uid>/<runtime-hash>/` directory (`/private/tmp` on macOS), keeping
special files outside the runtime inventory and respecting macOS socket pathname limits.
The lifetime lock owner may replace a stale socket; it never unlinks service locks.

## Limitations and recovery

This is single-user, single-host process supervision, not a security boundary against
arbitrary code running as the same user, root or hostile filesystem replacement. External
scripts and older binaries can race checks, bypass cooperative locks, or use unrecognized
command lines. The backup API's writer barrier, service locks and SQLite reservations
remain authoritative during capture. No guarantee is made for uncoordinated legacy file
writers. Review external writers before any maintenance operation.

A sleeping Mac, logout, reboot, provider stall or supervisor crash can interrupt service.
There is no boot persistence, cgroup containment, detached-child adoption, log rotation,
remote access, off-device backup or broker reconciliation. Do not change checkout code
or move/replace the runtime while supervised services are running. If a request times
out, inspect status before retrying; the supervisor may still be completing shutdown or
backup. Failed startup details and active children are reported; after ownership loss,
use the original operator workflow rather than manually signalling stored PIDs.

Linux `ops/systemd/` templates are unchanged. They remain the future dedicated-server
supervision option, with their own cgroup and restart policies. Do not run systemd and
this manager against the same runtime. This milestone installs neither systemd nor launchd.

## Offline verification

`tests/test_service_manager.py` covers path validation, startup/disabled services, locks,
concurrency, stale PIDs and child identity, external processes, port conflicts, partial
startup, trading/scan shutdown guards, graceful exit/timeouts, verified backup/failure,
restart refusal, read-only status and broker recovery evidence. Tests include real
trade admission during shutdown, delayed backup after disconnect, three child waits,
and a macOS launcher round trip with isolated stores, Streamlit, loopback HTTP and
`lsof`. No browser session or live trading services are needed. Run alongside backup, recovery, health and broker-identity regressions:

```sh
venv/bin/python -m pytest -q tests/test_service_manager.py tests/test_backup.py \
  tests/test_runtime_protection_v2.py tests/test_broker_identity.py \
  tests/test_recovery.py tests/test_system_health.py \
  tests/test_paper_monitor.py tests/test_daily_scanner.py
```
