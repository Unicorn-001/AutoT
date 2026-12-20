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
