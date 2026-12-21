# AutoT Server Readiness V1

## Phase 1 conclusion and Phase 2A scope

The December 19 audit at `17f9b44` found independent foreground processes,
durable SQLite state, POSIX ownership locks, recovery diagnostics and verified
V2 backups. The Control Centre and test supervisor cleanup are included in
`7870250`. The dashboard can report evidence but cannot certify host ownership.
The deployment decision remains **hold**.

The target is Ubuntu 24.04 LTS x86-64, CPython 3.12 in a native virtual
environment, with systemd supervising Streamlit, the paper monitor and the
continuous scanner. Keep SQLite on local storage, the dashboard on loopback
behind a private SSH tunnel and external broker access disabled. The initial
2 vCPU / 8 GB / 100 GB NVMe sizing needs measurement. Keep UTC on the host
and retain exchange calendars and market-local scheduling inside AutoT.

Phase 2A prepares source and dependency inputs only. It adds no service units,
activation controls, broker permissions or data migration.

## Portable paths and process behaviour

- The service-manager fixture creates a unique private directory under the
  canonical POSIX `/tmp` on both platforms. macOS resolves its symlink before
  runtime identity comparisons. The manager still uses its short per-user,
  per-runtime socket directory. Tests check the byte limit and private modes.
  Teardown still acquires both ownership locks before deleting test data and
  preserves the runtime if ownership remains. The launcher test serves a blank
  script from a disposable checkout with synthetic stores.
- The Nasdaq provider now resolves its default universe cache at construction.
  Previously a runtime override after import could leave it writing into the
  original tree. Explicit relative cache overrides remain project-relative.
  Set absolute `AUTOT_DATA_DIR` and `AUTOT_BACKUP_DIR` **before process start**.
  Yahoo cache databases stay bound to one location per process. Its default
  path test uses a fresh interpreter so externally isolated test runs work.
- The local manager expects `venv/bin/python` under the checkout. Its wide
  `ps` command, PID-filtered `lsof` listener check, Unix descriptor passing,
  nonblocking `flock`, child handles and new subprocess sessions showed no
  confirmed Linux defect in source review. Keep those checks intact. Linux
  must exercise actual procps output, loopback ownership and lock release.
  A new session does not establish a separate systemd control group.
- The historical import and research runner intentionally guard
  `~/projects/AutoT-intelligence`. Leave them outside normal server operation.
  The legacy portfolio and journal helpers use relative `data_storage/processed`
  defaults in the manual main workflow. The scheduler imports the analysis
  function without running that workflow. Inventory legacy files separately
  before migration. No historical paths, trading rules or time logic changed.

## Dependency evidence

`requirements/runtime.in` preserves the existing pins for the server stack,
including packaging used by main, Beautiful Soup for HTML, Jinja2 for pandas
Styler and tzdata for market calendars. `requirements/test.in` includes runtime
plus pytest and benchmark-only psutil. Keep the broad `requirements.txt` for
development. Notebook, IPython, debugging, plotting and optional Alpaca / python-dotenv tooling
are outside the server inputs. The Darwin marker on appnope remains intact.

The local check compared all 131 original pins with installed distribution
metadata on macOS arm64, Python 3.14.5. No declared Requires-Python excluded
3.12.0. Twelve pins had no declaration, including yfinance 1.4.1, peewee 4.0.8
and ta 0.11.0. Retain the first two together because the cache adapter checks
their exact versions and private API layout. Streamlit 1.65.0 declares Python
>=3.10, pandas 3.0.3 and NumPy 2.4.6 >=3.11, exchange_calendars 4.13.4 >=3.10
and <4, and curl_cffi 0.15.0 >=3.10.

Evaluating installed dependency markers for Linux x86-64 and Python 3.12
identified Streamlit's non-Darwin dependency `watchdog>=2.1.5,<7`, absent
locally. Pip must resolve it on Ubuntu. Confirm native artifacts for NumPy,
pandas, curl_cffi, pydantic-core, PyArrow and psutil, plus any source builds.
The inputs pin selected packages only. No Linux resolution, wheel verification,
Ubuntu execution or validated lock exists yet.

## Ubuntu installation and rehearsal

Use an unprivileged user in a disposable Ubuntu 24.04 x86-64 machine with no
broker credentials, operator home, live stores, existing AutoT processes or
automatic startup. Start in a clean Git checkout containing these changes.
Record its revision and exact Python and pip versions. Use Git because backup
tests inspect revision metadata. Installation needs package network access.
The test phase needs only loopback. Keep outbound traffic blocked during tests.

On the rehearsal machine only, prepare the prerequisites and build a wheel
directory. Use a new private directory for each resolution. Review native
build failures before adding build tools or changing pins.

```bash
set -eu
umask 077
test "$(uname -m)" = x86_64
sudo apt-get update
sudo apt-get install -y python3.12-venv git procps lsof ca-certificates tzdata
git rev-parse HEAD
work=$(mktemp -d)
python3.12 -m venv "$work/build"
"$work/build/bin/python" -VV
"$work/build/bin/python" -m pip --version
"$work/build/bin/python" -m pip wheel --wheel-dir "$work/wheels" -r requirements/test.in
(cd "$work/wheels" && sha256sum ./*.whl > ../SHA256SUMS)
```

Retain the wheel directory, checksums, input files and environment records
together for repeat runs on the same platform. Disconnect external network
access while retaining loopback. In the same shell, install the runtime first
to catch undeclared dependencies that test packages could hide.

```bash
(cd "$work/wheels" && sha256sum -c ../SHA256SUMS)
python3.12 -m venv "$work/run"
py="$work/run/bin/python"
"$py" -m pip install --no-index --find-links "$work/wheels" -r requirements/runtime.in
"$py" -m pip check
"$py" -m pip freeze > "$work/runtime-freeze.txt"
mkdir "$work/home" "$work/tmp"
offline() {
  env -i PATH="$work/run/bin:/usr/bin:/bin" HOME="$work/home" TMPDIR="$work/tmp" \
    AUTOT_DATA_DIR="$work/runtime" AUTOT_BACKUP_DIR="$work/backups" \
    PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false "$py" "$@"
}
offline -c 'import streamlit, pandas, numpy, ta, exchange_calendars, curl_cffi, yfinance, peewee, main, web_app, autot.daily_scanner, autot.paper_monitor, autot.notifications, autot.ops'
"$py" -m pip install --no-index --find-links "$work/wheels" -r requirements/test.in
"$py" -m pip check
"$py" -m pip freeze > "$work/test-freeze.txt"
ps -u "$(id -u)" -o pid,comm
offline -m pytest -p no:cacheprovider -q tests/test_linux_runtime.py tests/test_service_manager.py \
  tests/test_runtime.py tests/test_universe_providers.py tests/test_yfinance_cache.py
offline -m pytest -p no:cacheprovider -q
ps -u "$(id -u)" -o pid,comm
git diff --check
git status --short
```

Check for orphaned fixture processes and unexpected checkout writes. Keep any
failed ownership fixture intact for diagnosis. Reinstall from the saved wheels
in another empty environment and compare results before proposing a reviewed
Linux lock. A freeze from the Mac cannot supply this evidence.

### Dashboard startup acceptance on Ubuntu

The launcher round trip in `tests/test_service_manager.py` exercises the shell
launcher, supervisor, owned loopback listener, HTTP health response, stop and
verified backup. The original test never opened a browser session. Its inert
script preserves that lifecycle coverage but bypasses the actual checkout's
dashboard file, Streamlit configuration and virtual environment layout.

Streamlit AppTest runs the real `web_app.py` in these offline tests.

- `tests/test_dashboard_v2.py::test_default_navigation_and_shortcuts` checks
  Home, every workspace, shortcuts and a fresh session.
- `tests/test_runtime.py::test_relocated_fresh_checkout_starts_from_another_cwd`
  runs in a separate interpreter with read-only source, an external runtime
  and a different working directory. It opens Scanner without submitting work.
- `tests/test_control_centre.py::test_navigation_preserves_confirmation_and_global_progress`
  checks reruns and state. `tests/test_web_app.py::test_startup_permission_errors_are_private_but_logged`
  checks the startup error path.

During the isolated Ubuntu rehearsal, verify the complete browser path before
installing test dependencies. Use a standalone browser and the runtime-only
environment with synthetic stores, workers disabled and external traffic blocked.

1. Launch the real `web_app.py` using the proposed service command, account,
   working directory, configuration and permissions. Verify the expected PID
   owns only the intended loopback listener and the health endpoint responds.
2. Open a browser session through the planned private access path. Verify the
   WebSocket connects and Home renders without startup errors. Open Control
   Centre and Scanner without initiating work. Check the expected runtime path,
   refresh and reconnect in a fresh session.
3. Check logs for import, configuration and permission errors. Verify persistent
   writes stay outside the checkout. Stop and restart, repeat the browser check,
   then confirm final shutdown releases the port and leaves no fixture children.
   Record the revision, environment and results. HTTP health alone cannot
   establish application readiness.

## Remaining blockers and Phase 2B entry criteria

Proceed to **offline Phase 2B implementation** after independent review of
the path changes, unchanged protected sources, dependency inputs and successful
focused and full regressions. Carry the Ubuntu checks forward explicitly.
The original baseline was 2,327 tests. The added cases cover runtime and backup
overrides, private short paths, package metadata and process diagnostics.

Before server activation, require the following evidence.

- Validate the authoritative runtime, required database inventory and legacy
  supplemental files. Strict preflight must reject wrong or missing stores.
- Implement maintenance safety, single-host fencing, inactive restoration and
  explicit paper-only isolation. Preserve unconditional broker execution denial.
- Demonstrate private dashboard access, verified encrypted off-host recovery
  and rollback with the latest committed state.
- Rehearse Ubuntu installation, real procps and lsof diagnostics, Unix sockets,
  descriptor passing, local SQLite locking and interrupted worker recovery.
  Exercise control-group shutdown during a manual scan, rate-limited restarts,
  provider stalls, log rotation, resource limits and exchange DST boundaries in
  an isolated later rehearsal. Do not install or enable services in Phase 2A.

### Phase 2A local validation

On macOS arm64 with CPython 3.14.5, 304 focused tests and 2,335 full-suite
tests passed. No new Python, pytest, Streamlit or AutoT processes remained.
The checkout storage metadata fingerprint was unchanged. A Python 3.12
grammar screen of 306 application and test files passed on this interpreter.
The shell examples passed Bash syntax checks. Neither a Linux host nor a
Python 3.12 interpreter was available for the target rehearsal.

## Phase 2B — Server diagnostics and operational refusal

**No server startup is authorised.** A pass evaluates a local runtime at one
point in time. Phase 2B has no activation command, token, flag or override.
This section supersedes Phase 2A's prospective startup steps for the server
profile. Rehearse only the diagnostic surface with synthetic data until Phase 2C.

### Profile and trust boundary

`autot/deployment.py` is the common policy for launchers, application code,
preflight and broker boundaries. Use the following exact values.

| Launch environment | Behaviour |
|---|---|
| No deployment markers, or only `AUTOT_DEPLOYMENT_PROFILE=local` | Existing local behaviour, including the Mac service manager and existing broker quarantine |
| `AUTOT_DEPLOYMENT_PROFILE=server-paper-only` | Server restrictions apply, even if paths or credentials are invalid |
| `AUTOT_SERVER_REQUIRED=1` | Independently requires the exact server profile. Missing, empty and local profiles fail |
| Other values or unsupported markers under `AUTOT_SERVER`, `AUTOT_DEPLOYMENT`, `AUTOT_ACTIVATION` or `AUTOT_PAPER_ONLY` | Invalid configuration. No operational startup or broker access |

A trusted server launcher must set the requirement independently of the
profile file. The example in `ops/autot.env.example` shows the complete desired
environment. Existing units were not installed or hardened. Do not deploy
old environment files or enable units. If an operator removes **all** markers,
the process has the same inputs as a local launch. Paths, platform and saved
PIDs never establish server intent. Protect the launcher, environment, files
and user account independently. Neither the profile nor the Python guards
constrain an attacker who controls the host, interpreter or application code.

### Offline preflight

Use an isolated, already provisioned test runtime, an existing separate
backup directory and a clean environment. Substitute canonical absolute paths
for both example directories. No provider or broker connectivity is needed.

```bash
env -i PATH="$PATH" HOME="$HOME" PYTHONDONTWRITEBYTECODE=1 \
  AUTOT_SERVER_REQUIRED=1 AUTOT_DEPLOYMENT_PROFILE=server-paper-only \
  AUTOT_DATA_DIR=/srv/autot-rehearsal/runtime \
  AUTOT_BACKUP_DIR=/srv/autot-rehearsal/backups \
  venv/bin/python -m autot.ops server-preflight
```

The command always requires a server profile. Exit 0 means preflight passed.
Exit 1 means refusal. JSON includes `profile`, `passed`, `activation_authorized`,
`broker_execution_allowed` and ordered `checks`. Both authority fields are
always false. Each check has an `id`, `status` (passed, advisory or failed),
`reason` and `guidance`. Inspect the first failure, correct the cause offline
and repeat. Unreached checks have no result. Unexpected failures produce
static text without exception payloads, supplied paths or credential values.

`autot/application/server_preflight.py` checks the following prerequisites.

1. Explicit, distinct, non-nested directories outside the checkout. Reject
   fallback storage, aliases, symlinks, special files, missing paths and
   insufficient permission evidence. Access and mode bits cannot prove free
   space, future writes or continuing ownership.
2. The existing runtime inventory defines required stores, optional stores
   and known cache exclusions. Validate optional stores when present and
   reject orphan sidecars, unexpected broker history loss and unclassified
   databases. A completely absent optional feature with no surviving evidence
   cannot be distinguished from one never enabled. Compare against the
   authoritative source inventory during a later migration.
3. Use SQLite URI `mode=ro` with integrity and foreign-key checks, schema
   checks, current user versions, saved profiles and revision validation.
   An initialized account may have zero trades. A no-op settings save may
   have no revision. Missing schemas and invalid saved configurations fail.
   No constructors, migrations, repairs, lock removal or write probes run.
4. Verify existing identity witnesses and recovery restrictions. Use recovery
   diagnostics and nonblocking local lock evidence. Interrupted work without
   a conflicting owner is advisory. Never clear a run or retry a consumed
   slot during inspection. An inconsistent or moved binding requires review.

SQLite reads include committed WAL frames. SQLite may create transient WAL
or shared-memory sidecars and update shared reader state. Validation never
uses immutable reads for active stores, checkpoints the WAL or deletes
sidecars. Individual reads are not a coordinated snapshot across stores.
Repeat validation under controlled conditions if the runtime is changing.

### Entry points and recovery

| Path | Server behaviour |
|---|---|
| Streamlit | Diagnostic Control Centre only, before workspace dispatch or runtime initialization. Failed checks show sanitized reasons and refresh. A pass also permits read-only scanner and health evidence |
| Scanner, detached job, manual submission, paper monitor, notification worker, legacy main and Mac manager | Refuse operational work before launch, initialization or provider requests |
| `ops status`, `ops check`, scanner and paper `--status` | Return server diagnostics without starting work |
| `ops validate` | Always nonzero in server mode, even on a preflight pass. Never use preflight alone as a service admission check |
| `ops backup`, pruning and broker adoption | Refused in server mode |
| Explicit backup verification, listing and isolated restore | Existing recovery operations remain separate from operational startup. Valid deployment paths are required. A damaged source database need not pass preflight to verify a backup |

Use recovery commands only with operator authorisation. Existing restore
protections require an unused destination and retain broker quarantine.
A restored copy has no activation authority. Preflight itself never restores
or creates anything. No changes were made to trading calculations or to the
unconditional execution denial in `autot/broker/recovery.py`.

### Broker boundary

Remove all `ETORO_`, `ALPACA_`, `APCA_` and `AUTOT_BROKER_` variables, including
empty placeholders, from server environments. Configuration checks inspect
variable names. The legacy dotenv loader is guarded before import. Keep
developer environment files and Streamlit secrets off the server. No secrets
are needed. The server has no broker workspace, client creation, account or
quote access, demo or live execution, position closure or identity adoption.
The transport guard applies even to an existing client. Local historical
evidence and existing execution quarantine remain intact. Future internal
paper operations and ordinary market data require separate activation.

### Phase 2C entry criteria and remaining blockers

Independently review the policy, redaction, WAL and recovery tests, verify
local regression compatibility and confirm the inactive default. Keep this
phase's operational refusal until an independently reviewed replacement is
available. Phase 2C must address trusted host-local activation outside copied
data, inactive restores, explicit source fencing, destination checks and safe
rollback. Two hosts with independent copies can both pass these local checks.

Ubuntu and Python 3.12 acceptance, authoritative runtime identification,
private access, independent recovery, capacity testing and Phase 2D maintenance
coordination remain open. No server provisioning or cutover is part of this phase.

### Phase 2B local validation

On macOS arm64, Python 3.14.5, all 92 new tests passed. The final focused
run passed 582 tests in 40.84 seconds. The complete offline run passed 2,427
tests in 75.60 seconds, up from 2,335. Both runs had zero failures and zero
skips. Tests used isolated homes, runtime and backup directories, synthetic
stores and inert loopback launcher fixtures. The final process check found no
remaining test workers. Live operator data was excluded from verification.
Ubuntu, Python 3.12 and cross-host operation remain unverified.

### Phase 2B independent safety review

The trusted launcher must establish `AUTOT_SERVER_REQUIRED=1` independently
of the profile file and ensure the effective child environment retains it.
The checked-in systemd templates currently rely on the environment file.
An older file containing only directory settings still selects local behaviour.
The example is documentation, not enforcement. Keep these units disabled
until the launch contract and activation controls are reviewed and tested.

The review added checks at broker retry and cached worker boundaries. Server
Control Centre scan status now comes from an allowlisted snapshot on refresh.
The local interactive progress fragment remains unchanged. Preflight checks
the exact ordered columns and non-partial uniqueness of the trade intent
index. Server backup listing and verification expose verification outcomes
without raw manifest fields or per-set errors. Use an absolute canonical
restore destination outside the checkout, configured backup repository and
live data. Existing source and destination checks and quarantine still apply.

The server profile covers supported application and worker entry points.
It is not a sandbox for arbitrary Python, developer utilities or independent
research scripts. Keep historical import, offline simulations and benchmarks
out of the service launch environment. The paper calendar recovery proposal
CLI is a separate read-only operator tool. Do not expose it as a dashboard
or service endpoint.

After the safety corrections, all 15 new acceptance cases passed. The focused
run passed 597 tests in 42.99 seconds. The full offline suite passed 2,442 in
79.31 seconds with zero failures and zero skips on macOS arm64, Python 3.14.5.
An additional 59-test in-process check recorded zero Python socket connection,
send or DNS attempts under the review hook. The hook did not cover subprocesses
or native transports. These results do not establish Ubuntu acceptance.

## M7.2C — Host activation and supervised migration

### Design and trust boundary (recorded before implementation)

The manager already pins the canonical runtime directory and owns local
lifecycle locks. Broker identity witnesses pin specific files and can be
absent on paper-only installations. Never invent a broker identity or
rebind moved witnesses. V2 copies allowlisted stores, verifies staged
content and replaces the recovery marker on every restore. Its writer uses
`status` while the old preflight reader expected `state`. Validate the
actual blocked marker and preserve the separate binding refusal.

Use one private host journal outside code, runtime and backups. Bind its
history to the Linux machine identity, journal directory and event files.
Bind approval to the canonical runtime path, device/inode of root and
critical stores, existing identity witnesses and restore provenance.
Use an exclusive host lock, ordered checksummed events and a separate
latest-event witness. Ambiguous writes require investigation. Denial survives
restart. A runtime-side fence only forbids fallback to local mode.
The journal writer is disabled in shipped code. Exercise it with synthetic
fixtures only. No activation CLI, dashboard action or operational permission.

All systemd service commands must enter a fixed server-only refusal path
even when the environment file loses every marker. Preserve M7.2B guards
on direct application and broker calls. Keep validation, restore provenance,
host evidence and unconditional execution refusal separate in diagnostics.

Supervision assumes a trusted operator, protected code and launch account,
independently provisioned machine identity and private host storage, no
uncontrolled writers and an authenticated out-of-band record of the latest
handover. Local files and locks cannot detect whole-host clones, coordinated
rollback of all witnesses, dishonest attestations or a second independent
host. A stronger unattended guarantee requires independent fencing or
lease enforcement. No such infrastructure is approved here.

The source must be stopped and externally fenced before recording retirement.
Only a retired source can seal a new quiescent V2 backup for a specified
destination. Require independent operator confirmation of its receipt,
fresh verification and restored content comparison before handover.
Even rollback with zero destination writes uses a fresh reverse transfer
after handover. Never revive an old directory. Exercise interrupted stages,
content drift, concurrency and restart offline before independent review.

### Evidence and managed startup

M7.2C supersedes earlier launcher notes. All four service templates enter
`autot.server_launch`, which requires the explicit server requirement, checks
the existing profile through preflight and always exits 1. No worker, web
server or backup process is dispatched. Leave the units and timer disabled.
For diagnostics only, use the existing preflight command or restricted
Control Centre. A missing, malformed or local profile cannot select local
dispatch in this launcher. Direct unmarked development commands remain local
on ordinary local data. A server restore or rehearsal enrollment creates
`.server-only` to veto that fallback, including the Mac manager. V2 inventory
records the filename without copying the file. Restore also recreates the
veto for an inventoried fenced source through the local recovery path.
Protect the launcher, marker and service account. An old binary or arbitrary
direct invocation after removal of every sign of server intent is outside
this guarantee.

Preflight reports `passed` independently of `activation_evidence` and
`migration`. Missing, unavailable and invalid or inconsistent evidence
never establish ownership. A restored copy is inactive until a distinct
handover is recorded. Enrolled and accepted denote evidence only. Revoked
is terminal. Retired and sealed indicate a fenced source before and after
final backup. A different directory can have inconsistent evidence while
also being a new inactive restore. Server execution, activation authorization
and external broker permission remain false for every state.

`autot.host_activation` reads a fixed private directory
`/var/lib/autot-ownership` (0700, files 0600, effective owner, canonical and
separate) and a fingerprint of `/etc/machine-id`. Do not provision either
for development. Tests substitute both. One journal covers one authoritative
lineage per host. Each event binds the prior digest, operator label, UTC
time, action, host, directory and event inode, runtime fingerprint and
transfer context. File digests protect supplemental witnesses. Mutable
databases use file identity during normal ownership and exact content
comparison during transfer. Events are created exclusively, synced and
checked against an atomically replaced HEAD. Readers refuse conflicts,
unexpected files, broken chains, aliases and unsafe modes. Protect this
directory separately from service writes before any future release.
Checksums detect accidental changes. Operator labels and confirmation
digests do not authenticate people or prove the physical fence.

### Supervised rehearsal protocol

1. Obtain owner confirmation of the exact host, runtime, cohort and revision.
   Compare settings revisions, inventory, schema, chronology, account and
   trade/event counts, outstanding work, scanner history and broker witnesses
   with the approved observation ledger. The Mac forward-test directory
   remains a candidate only. Exclude service-manager fixtures, checkout
   history, research and other worktrees. Resolve unknown files and legacy
   supplements before proceeding. Never select a cohort by its path alone.
2. For an original, unrestored source only, enrollment requires an empty
   private journal and approval bound to operator, host, runtime, previous
   head, action and transfer inputs. For every move, freeze admissions and
   arrange approved safe shutdown through the owner. Verify supervisor,
   workers, listeners, timers and other writers independently. Disable
   automatic starts, isolate the source and record the physical or
   administrative fence. Do not force a stop, remove locks or infer
   shutdown from a PID. Preflight and the existing manager quiet check
   supplement this evidence. They cannot impose a maintenance freeze.
3. Record retirement first. With the source still fenced, seal a new
   quiescent V2 backup for the destination host and its expected journal
   head. Reverify the set. Record the receipt independently through a
   trusted operator channel, including sender, recipient, retirement digest,
   target head, previous manifest and final manifest digest. A backup
   alone cannot supply approval. Preserve the journal and final set.
4. Verify transfer against that independent receipt. Restore to an unused
   canonical directory. Keep both sides offline. Check strict preflight,
   compare inventory and all critical file hashes except the deliberately
   renewed recovery marker, reject pending WAL or rollback content, repeat
   the cohort checks and reconfirm source isolation. The destination
   reserves the SQLite stores through handover. Existing broker identity
   conflicts, including moved adopted witnesses, still block preflight.
   A validated no-broker-history restore remains quarantined.
5. Approve the exact receipt and destination binding separately. A previously
   sealed host accepts a return only from its selected peer, linked to its
   last outgoing manifest and current head. No step here starts services.
   Retain the source fence indefinitely. Recheck both journals and the
   operator's external record after interruption or restart.
6. Before retirement, cancel only under the existing owner's control.
   After retirement, retry sealing only if the journal is intact and still
   retired. Disregard unpublished sets. After sealing, resume from that
   same verified set to the specified destination. If the destination
   cannot be verified, stop. Never clear a partial journal or infer success
   from a failed write. For cancellation after sealing, complete a verified
   inactive handover and reverse it under supervision, or remain fenced
   pending independent recovery review.
7. After handover, with zero writes or any possible writes, retire and fence
   the destination, take a fresh verified quiescent backup and return it
   to a new directory on the original host. Validate and approve the reverse
   receipt. Never restart the stale source. If evidence diverges, retain both
   copies offline for reconciliation. No automatic failover is supported.

This is a synthetic protocol only. Linux maintenance, independent storage,
production host selection, distributed fencing and deployment remain outside
this implementation.

### M7.2C local validation

21 December 2026, macOS arm64, CPython 3.14.5, uncommitted changes on
`feature/server-readiness-v1` at `7aaef8f` following `00fb7ee`.
Initial implementation evidence before independent review. A7 remained blocked.

Used the isolated environment described above with the checkout interpreter,
fresh temporary HOME, TMPDIR, runtime and backups per run. The unchanged
baseline passed 2,442 tests in 77.24 seconds. The initial focused selection
passed 397 tests in 28.85 seconds. The complete offline suite passed 2,473
tests in 79.98 seconds, with no failures or skips.

```bash
offline -m pytest -p no:cacheprovider -q tests/test_host_activation.py tests/test_server*.py tests/test_backup.py \
  tests/test_runtime_protection_v2.py tests/test_broker_identity.py tests/test_service_manager.py \
  tests/test_control_centre.py tests/test_recovery.py tests/test_runtime.py tests/test_linux_runtime.py
offline -m pytest -p no:cacheprovider -q
```

The 31 new cases in `tests/test_host_activation.py` use synthetic host files,
real temporary SQLite stores, service lock contention, subprocess restart,
Control Centre AppTest and injected failures. Independently repeat with an
empty launcher environment, copied history, interrupted revocation and
sealing, a mismatched target, changed data and a reverse transfer after
committed writes. Review the operator channel and physical fence assumptions
before accepting the supervised boundary. Actual Ubuntu 24.04, Python 3.12,
systemd, machine identity, permissions, directory locks and sync durability,
browser and service lifecycle rehearsal remain open. No real runtime or
backup was selected for migration or inspected to establish authority.

### M7.2C adversarial review

Review scope is the offline M7.2C package. The following corrections supersede
the original implementation notes where they differ.

- A new operator approval could pair a valid stale quiescent backup with a
  current receipt or change its origin, parent or retirement reference.
  The final V2 manifest now commits to the two hosts, prior destination
  head, parent manifest and source retirement digest. The separately
  confirmed receipt must match that commitment and the manifest digest.
  The backup contains no journal, positive authority or operator approval.
  Ordinary V2 and older sets remain recoverable through existing procedures.
  A set without that commitment is ineligible for handover.
- A committed write on an unchanged SQLite inode after retirement was
  previously invisible to the seal. Retirement now fingerprints committed
  SQLite images, including WAL frames, under the existing V2 reservations.
  Sealing rechecks the fingerprint inside the final snapshot barrier.
  A mismatch leaves the source retired. The rehearsal uses SQLite
  serialization one database at a time. Confirm support and measure peak
  memory against the largest store during target capacity testing.
- Removing both the runtime veto and environment markers previously let an
  ordinary direct invocation select local mode despite surviving host
  evidence. The reserved host journal path now independently vetoes local
  dispatch on the entire provisioned host, including unreadable evidence.
  Keep unmarked local development on an unprovisioned development host.
- A failure syncing the directory after HEAD replacement could leave an
  apparently completed event. A separate pending file now invalidates the
  history until publication sync succeeds. A pending file surviving a crash
  requires investigation. Never remove it automatically.
- Handover now compares recovery completion time and broker-history inclusion
  with the verified manifest. Preflight validates the timestamp shape.
  Quarantine remains independent of these checks.

Treat the digest and receipt as consistency checks. The supervised operator
must independently confirm the latest published source event, authenticated
receipt and external fence. A person able to rewrite all records and
recompute their checksums, an entire cloned host or simultaneous rollback
of all evidence remains outside the guarantee. No cross-host exclusion or
physical durability claim follows from fault injection on one Mac.

The review used the same isolated pytest settings as above. A temporary
Python audit hook blocked external socket connect, send and name resolution
attempts while allowing loopback and Unix sockets. Its coverage excludes
native transports and interpreters that bypass the hook. The additional
suite covers interrupted journal writes, surviving host evidence, changed
or stale transfer context, committed WAL changes, competing transitions,
aliases and directory replacement, broker refusal, and interrupted reverse
restore followed by exact trade, event and account row comparisons.

```bash
offline -m pytest -p no:cacheprovider -q tests/test_host_activation*.py tests/test_server*.py \
  tests/test_backup.py tests/test_runtime_protection_v2.py tests/test_broker_identity.py \
  tests/test_service_manager.py tests/test_control_centre.py tests/test_recovery.py \
  tests/test_runtime.py tests/test_linux_runtime.py tests/test_paper_monitor*.py \
  tests/test_paper_chronology.py tests/test_prospective_paper.py tests/test_paper_audit.py
offline -m pytest -p no:cacheprovider -q
```

**Offline review decision — PASS after corrections, 21 December 2026.**
Uncommitted on `7aaef8f`, macOS arm64 and CPython 3.14.5. The 20 additional
cases include eight that reproduced the five issues above before correction.
The final focused run passed 573 tests in 35.76 seconds and the full run
passed 2,493 in 83.42 seconds with no failures or skips. The guard recorded
no blocked external attempts in either final run. No matching Python, AutoT,
pytest or Streamlit processes remained. The checkout storage metadata
fingerprint was unchanged. Real forward data and backup repositories were
excluded from testing. Ubuntu rehearsal and target validation remain outstanding.

### M7.2C owner decision

**Accepted within the approved development scope.** The owner accepted
M7.2C after the independent review confirmed corrections to all five
findings. The final baseline is **2,493 passing offline tests**. Handover
still requires supervision and independent source fencing.

**M7.2D — Coordinated Maintenance** is the next approved development task.
Work has not started. **A7 remains BLOCKED.** Production activation, actual
migration, deployment and external broker execution remain unauthorized.
