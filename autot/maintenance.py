"""Supervised offline maintenance. Never launches services or grants permission.

No production owner is installed. A trusted supervisor must return a complete
live inventory of its own child handles for the exact runtime, or raise.
For scheduler and monitor it must also supply the live locked file handle
for that child via worker_lock(config, role, child).
An empty, verified inventory is distinct from an unavailable supervisor.
"""
from contextlib import closing, contextmanager, ExitStack
from dataclasses import dataclass
import fcntl
import math
import os
from pathlib import Path
import re
import secrets
import subprocess

from autot import backup, deployment, host_activation as host, service_manager as manager
from autot.application import server_preflight
from autot.daily_scanner import active
from autot.paper_trade.locking import database_lock, lock_path
from autot.runtime_coordination import runtime_lock
from autot.runtime_inventory import DATABASES, OPTIONAL_DATABASES

_SUPERVISOR = None
ORDER = ('dashboard', 'scanner', 'notifications', 'paper')
STEPS = {
    'requested': ('ordinary', 'released'),
    'draining': ('requested', 'blocked', 'draining'),
    'blocked': ('draining',),
    'stopped': ('draining',),
    'ready': ('stopped',),
    'in progress': ('ready',),
    'validation pending': ('in progress',),
    'released': ('validation pending',),
}
LIFETIME = {'scanner': ('scanner/scans.sqlite3', 'scheduler'),
            'paper': ('paper_trading/ledger.sqlite3', 'monitor')}
PROTECTED = ('ready', 'in progress', 'validation pending', 'released')


def _require(ok, reason='Maintenance evidence is inconsistent.'):
    if not ok:
        raise deployment.Refused(reason)


@dataclass
class _Locks:
    journal: int
    lifecycle: dict
    supervisor: object

    def validate(self, root, handles=None):
        _require(self.supervisor is _SUPERVISOR, 'Supervisor changed.')
        _require(os.path.samestat(os.fstat(self.journal), host.JOURNAL.lstat()))
        paths = {root / name: handle for name, handle in self.lifecycle.items()}
        for path, handle in (paths | (handles or {})).items():
            info = path.lstat()
            _require(info.st_nlink == 1 and os.path.samestat(os.fstat(handle.fileno()), info),
                     'Reservation identity changed.')


def _lifecycle(stack, fd, root):
    try:
        manager.private_directory(root / '.service-manager')
        handles = {name: stack.enter_context(manager.exclusive(root / name))
                   for name in ('.service-manager/manager.lock', '.service-manager/supervisor.lock')}
    except (manager.Refused, OSError):
        raise deployment.Refused('Lifecycle owner active or unavailable.') from None
    return _Locks(fd, handles, _SUPERVISOR)


def check_event(last, event):
    """Replay the same rules on write and every subsequent journal read."""
    _require(last and last['state'] in ('enrolled', 'accepted')
             and all(last[key] == event[key] for key in ('runtime', 'state', 'transfer')))
    old = last.get('maintenance', {})
    item = event['maintenance']
    _require(isinstance(item, dict) and set(item) == {'phase', 'request', 'repository', 'backup', 'worker'})
    phase = item['phase']
    _require(phase in STEPS and old.get('phase', 'ordinary') in STEPS[phase])
    if phase == 'requested':
        _require(item['request'] == event['previous'] and re.fullmatch('[0-9a-f]{64}', item['repository']))
    else:
        _require(all(item[key] == old[key] for key in ('request', 'repository')))
    if phase == 'blocked':
        _require(item['worker'] in (*ORDER, 'verification'))
    else:
        _require(item['worker'] is None)
    proof = item['backup']
    if phase == 'ready':
        _require(isinstance(proof, dict) and set(proof) == {'name', 'manifest', 'content'}
                 and re.fullmatch('autot-[0-9]{8}T[0-9]{6}[.][0-9]{6}Z-[0-9a-f]{8}', proof['name'])
                 and all(re.fullmatch('[0-9a-f]{64}', proof[k]) for k in ('manifest', 'content')))
    elif phase in PROTECTED:
        _require(proof == old['backup'])
    else:
        _require(proof is None)


def describe(config, last):
    item = last.get('maintenance', {})
    phase = item.get('phase', 'ordinary')
    status = dict(phase=phase, workers='unknown or busy', release='blocked')
    if last['state'] not in ('accepted', 'enrolled'):
        status['phase'] = 'ineligible host'
    elif phase == 'released':
        status['release'] = 'recorded, no startup authority'
    if phase == 'blocked':
        status['phase'] += ' during ' + item['worker']
    if phase == 'draining':
        status['phase'] += ' or interrupted'
    if phase in ('stopped', *PROTECTED[:-1]):
        try:
            _require(item['repository'] == host._hash(host._directory(config.backups)))
            path = config.backups / '.operations.lock'
            if phase == 'stopped' and not path.exists():
                return dict(maintenance=status)
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as handle:
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
                _require(path.is_file() and path.stat().st_nlink == 1
                         and os.path.samestat(os.fstat(handle.fileno()), path.lstat()))
                if phase != 'stopped':
                    _verify(config, item)
        except BlockingIOError:
            status['release'] = 'blocked by repository contention'
        except Exception:
            status['phase'] += ' (backup or runtime inconsistent)'
        else:
            if phase == 'validation pending':
                status['release'] = 'requires fresh validation, ownership and approval'
    return dict(maintenance=status)


def _owner(config):
    _require(_SUPERVISOR is not None, 'Worker ownership unavailable.')
    try:
        children = _SUPERVISOR.children(config)
    except Exception:
        raise deployment.Refused('Worker ownership unavailable.') from None
    _require(type(children) is dict and set(children) <= set(ORDER), 'Unexpected worker inventory.')
    children = children.copy()
    owned = set()
    for role, child in children.items():
        _require(child.poll() is None and type(child.pid) is int and child.pid > 0
                 and child.pid not in owned, 'Stale or conflicting worker handle.')
        owned.add(child.pid)
        children[role] = (child, child.pid)
    try:
        candidates = manager.process_candidates(owned)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise deployment.Refused('External process inspection unavailable.') from None
    _require(candidates == [], 'External or detached AutoT process detected.')
    # A held pathname alone cannot identify its owner. Require the trusted
    # supervisor's live descriptor for this exact child, including on retry.
    for role in children.keys() & LIFETIME.keys():
        relative, kind = LIFETIME[role]
        database = config.runtime / relative
        path = lock_path(database, kind)
        try:
            handle = _SUPERVISOR.worker_lock(config, role, children[role][0])
            info = path.lstat()
            valid = (info.st_nlink == 1 and os.path.samestat(info, os.fstat(handle.fileno()))
                     and active(database, kind))
            if valid:
                # The inode may still be held by a different open file
                # description after a handoff. Only the owner can reassert it.
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            valid = False
        _require(valid, 'Worker ownership changed or lifetime lock unavailable.')
    return children


def _confirm_workers(config, expected):
    actual = _owner(config)
    _require(actual.keys() == expected.keys() and all(
        actual[k][0] is child and actual[k][1] == pid for k, (child, pid) in expected.items()),
             'Worker ownership changed during shutdown.')


def _binding(config, last, item):
    _require(deployment.configuration() == config and os.environ.get(deployment.REQUIRED) == '1'
             and not deployment.broker_configured() and deployment.fenced()
             and host._host() == last['host'] and host._binding(config.runtime) == last['runtime']
             and item['repository'] == host._hash(host._directory(config.backups)),
             'Runtime, host or repository changed.')


def _quiet(config, *, reserved=False):
    report = manager.report()
    _require(all(type(report['paper'].get(key)) is int and report['paper'][key] >= 0
                 for key in ('pending', 'open', 'held', 'outstanding_reviews'))
             and set(report['recovery']['locks']) == {'scan', 'update', 'scheduler', 'monitor'}
             and all(type(row.get('held')) is bool for row in report['recovery']['locks'].values()),
             'Incomplete trade or worker evidence.')
    if reserved:
        # Our own backup barrier holds the scan/update locks.
        manager.require_quiet_records(report)
    else:
        manager.require_quiet(report)
    # Health counters cover known active states. Unknown states and manual
    # runs left open by a crash must not look like an empty work queue.
    root = config.runtime
    with closing(backup.readonly(root / 'paper_trading/ledger.sqlite3')) as db:
        _require(not db.execute("""SELECT 1 FROM trades WHERE
            NOT json_valid(state) OR EXISTS (
                SELECT 1 FROM json_each(trades.state) GROUP BY key HAVING count(*) > 1)
            OR coalesce(json_extract(state,'$.status'),'') NOT IN ('OPEN','PENDING_ENTRY','CLOSED','CANCELLED')
            OR coalesce(json_type(state,'$.review_required'),'false') NOT IN ('true','false')
            LIMIT 1""").fetchone(), 'Unrecognized trade or review evidence.')
        _require(not db.execute("""SELECT 1 FROM paper_update_runs WHERE
            status NOT IN ('SUCCESS','NO_WORK','PARTIAL','FAILED') LIMIT 1""").fetchone(),
                 'Unresolved paper update requires review.')
    with closing(backup.readonly(root / 'scanner/scans.sqlite3')) as db:
        _require(not db.execute("""SELECT 1 FROM scan_runs WHERE
            NOT json_valid(payload) OR EXISTS (
                SELECT 1 FROM json_each(scan_runs.payload) GROUP BY key HAVING count(*) > 1)
            OR coalesce(json_extract(payload,'$.status'),'') NOT IN
            ('SUCCESS','NO_WORK','SKIPPED','PARTIAL','FAILED') LIMIT 1""").fetchone(),
                 'Unresolved scanner work requires review.')


def restriction():
    """Only public refusal reasons from the existing quiet checks reach the UI."""
    try:
        _quiet(deployment.configuration())
    except (manager.Refused, deployment.Refused) as error:
        return str(error)
    except Exception:
        return 'Safety checks unavailable.'
    return ''


def _inspect(locks, config, last, item, *, reserved=False, workers=()):
    _binding(config, last, item)
    result = server_preflight._inspect(reserved=reserved, workers=workers, lifecycle=locks.lifecycle)
    if not result['passed']:
        raise deployment.Refused(result['checks'][-1]['reason'])
    _quiet(config)


def _commit(locks, config, last, index, operator, item, *, handles=None, workers=None):
    _binding(config, last, item)
    locks.validate(config.runtime, handles)
    _require(host._history()[1:] == (host._hash(last), index), 'Journal changed during maintenance.')
    event = dict(last, operator=operator, time=backup.utcnow().isoformat(),
                 previous=host._hash(last), maintenance=item)
    host._check_transition(last, event)
    host._append(locks.journal, event, index)
    # HEAD is synced, but .pending still vetoes every ordinary reader.
    # Do not clear it if any reservation or evidence was lost during I/O.
    _require(server_preflight._paths(config) and server_preflight._inventory(config.runtime),
             'Unsafe runtime during publication.')
    if item['phase'] in PROTECTED:
        _verify(config, item)
        _quiet(config, reserved=True)
    if workers is not None:
        _confirm_workers(config, workers)
    _binding(config, last, item)
    head = host._hash(event)
    _require(host._history(publishing=head)[1:] == (head, index + 1))
    locks.validate(config.runtime, handles)
    (host.JOURNAL / '.pending').unlink()
    return event


def _databases(root):
    return [name for name in DATABASES | OPTIONAL_DATABASES if (root / name).exists()]


@contextmanager
def _freeze(config):
    root = config.runtime
    with runtime_lock(exclusive=True, root=root) as handle:
        yield {root / '.runtime-backup.lock': handle}


def _drain(locks, config, last, index, operator, item, timeout):
    # Publication precedes the first possible stop. A hard interruption
    # leaves draining, which requires a fresh approved inventory and retry.
    last = _commit(locks, config, last, index, operator, dict(item, phase='draining'))
    role = 'verification'
    try:
        expected = _owner(config)
        for role in ORDER:
            with _freeze(config) as handles:
                _inspect(locks, config, last, item, reserved=True, workers=expected)
                _confirm_workers(config, expected)
                if role not in expected:
                    continue
                child, pid = expected[role]
                with ExitStack() as reservations:
                    _inspect(locks, config, last, item, reserved=True, workers=expected)
                    if role == 'paper':
                        # Close the probe-to-signal window. Never wait on an
                        # owner while holding the runtime or SQLite barriers.
                        for relative, kinds in backup.SERVICE_LOCKS.items():
                            for kind in kinds:
                                if kind != 'monitor':
                                    database = config.runtime / relative
                                    handles[lock_path(database, kind)] = reservations.enter_context(
                                        database_lock(database, kind, blocking=False))
                        reservations.enter_context(backup.sqlite_reservations(
                            config.runtime, _databases(config.runtime)))
                        _quiet(config, reserved=True)
                    _confirm_workers(config, expected)
                    _binding(config, last, item)
                    _require(host._history()[1] == host._hash(last), 'Shutdown intent changed.')
                    locks.validate(config.runtime, handles)
                    _require(child.poll() is None and child.pid == pid, 'Worker ownership changed.')
                    child.terminate()
                expected.pop(role)
            # No runtime, database or service reservation while waiting.
            _require(child.wait(timeout=timeout) == 0 and child.poll() == 0, 'Unclean worker exit.')
        role = 'verification'
        with _freeze(config) as handles:
            _inspect(locks, config, last, item, reserved=True)
            _require(not _owner(config), 'Workers remain after shutdown.')
            with backup.sqlite_reservations(config.runtime, _databases(config.runtime)):
                _quiet(config)
                return _commit(locks, config, last, index + 1, operator, dict(item, phase='stopped'),
                               handles=handles, workers={})
    except Exception as error:
        # Never append over an interrupted journal write.
        if host._history()[1] == host._hash(last):
            _commit(locks, config, last, index + 1, operator, dict(item, phase='blocked', worker=role))
        if isinstance(error, (deployment.Refused, manager.Refused)):
            raise
        raise deployment.Refused('Partial or unverified shutdown during ' + role + '.') from None


def _commitment(item, content, attempt):
    _require(isinstance(attempt, str) and re.fullmatch('[0-9a-f]{32}', attempt))
    return dict(attempt=attempt, digest=host._hash(
        ['maintenance', item['request'], item['repository'], content, attempt]))


def _verify(config, item):
    proof = item['backup']
    path = config.backups / proof['name']
    _require(path.resolve(strict=True) == path and path.is_dir())
    manifest = backup.verify_backup(path)
    commitment = manifest.get('maintenance_commitment')
    _require(isinstance(commitment, dict))
    _require(manifest['version'] == 2 and manifest['operational_consistency'] == 'quiescent_sqlite'
             and manifest['source_data_dir'] == str(config.runtime)
             and backup.digest(path / 'manifest.json') == proof['manifest']
             and commitment == _commitment(item, proof['content'], commitment.get('attempt'))
             and host._snapshot(config.runtime) == proof['content'], 'Maintenance snapshot mismatch.')


def _prepare(config, item):
    attempt = secrets.token_hex(16)
    content = None

    def capture(root):
        nonlocal content
        _require(root == config.runtime and content is None)
        content = host._snapshot(root)
        return _commitment(item, content, attempt)

    saved = backup._create_backup(quiescent=True, maintenance=capture)
    _require(content is not None, 'Fresh maintenance snapshot required.')
    _require(saved['manifest'].get('maintenance_commitment') == _commitment(item, content, attempt),
             'Backup belongs to another attempt.')
    path = Path(saved['path'])
    _require(path.parent == config.backups and host._hash(backup.verify_backup(path)) == host._hash(saved['manifest']))
    return dict(name=path.name, manifest=backup.digest(path / 'manifest.json'), content=content)


@contextmanager
def _reserved(config):
    root = config.runtime
    with backup.repository_lock(config.backups, blocking=False) as repository, backup.snapshot_barrier(
            root, _databases(root), backup.supplemental(root), True) as handles:
        yield {config.backups / '.operations.lock': repository, **handles}


def advance(phase, *, operator, approval, timeout=30):
    """One deliberate, head-bound transition. Only rehearsal fixtures enable it."""
    _require(host._WRITES_ENABLED and os.environ.get(deployment.REQUIRED) == '1',
             'Maintenance writer disabled.')
    _require(phase in STEPS and phase not in ('blocked', 'stopped')
             and re.fullmatch('[A-Za-z0-9_-]{1,48}', operator)
             and type(timeout) in (int, float) and math.isfinite(timeout) and 0 < timeout <= 600)
    config = deployment.configuration()
    with host._locked(config, write=True) as fd, ExitStack() as stack:
        last, head, index = host._history()
        _require(last and last['state'] in ('enrolled', 'accepted'), 'No eligible host evidence.')
        old = last.get('maintenance', {})
        _require(old.get('phase', 'ordinary') in STEPS[phase], 'Invalid maintenance sequence.')
        repository = host._hash(host._directory(config.backups))
        _require(approval == host._hash(['maintenance', operator, phase, head, repository]),
                 'Explicit maintenance approval required.')
        item = dict(old, phase=phase, worker=None)
        if phase == 'requested':
            item.update(request=head, repository=repository, backup=None)
        _require(server_preflight._paths(config), 'Unsafe runtime paths.')
        _binding(config, last, item)
        locks = _lifecycle(stack, fd, config.runtime)
        if phase == 'draining':
            return _drain(locks, config, last, index, operator, item, timeout)
        if phase == 'requested':
            with _freeze(config) as handles:
                workers = _owner(config)
                _inspect(locks, config, last, item, reserved=True, workers=workers)
                _confirm_workers(config, workers)
                with backup.sqlite_reservations(config.runtime, _databases(config.runtime)):
                    _quiet(config)
                    return _commit(locks, config, last, index, operator, item, handles=handles, workers=workers)
        _inspect(locks, config, last, item)
        _require(not _owner(config), 'Shutdown is incomplete.')
        if phase == 'ready':
            item['backup'] = _prepare(config, item)
        with _reserved(config) as handles:
            _verify(config, item)
            _quiet(config, reserved=True)
            _require(not _owner(config), 'Worker inventory changed.')
            return _commit(locks, config, last, index, operator, item, handles=handles, workers={})
