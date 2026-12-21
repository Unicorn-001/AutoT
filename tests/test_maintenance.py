"""Offline maintenance rehearsal. All supervisor handles and stores are synthetic."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, ExitStack
import fcntl
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from threading import Event
from unittest.mock import Mock

import pytest

from autot import backup, deployment as dep, host_activation as host, maintenance as maint
from autot import daily_scanner, notifications, paper_monitor, service_manager, server_launch
from autot.application.scan_store import ScanStore
from autot.application.server_preflight import preflight
from autot.broker.etoro.client import BrokerError, Client
from autot.paper_trade.ledger import Ledger
from autot.paper_trade.locking import database_lock
from autot.runtime_coordination import runtime_lock
from autot.settings.store import SettingsStore
from tests.test_backup import stores
from tests.test_host_activation import approve, site, transfer
from tests.test_host_activation_review import commit_fixture, history, LEDGER
from tests.test_server_preflight import records, runtime

SCANS = 'scanner/scans.sqlite3'


class Supervisor:
    def __init__(self, config):
        self.config = config
        self.live = {}
        self.signals = []
        self.locks = ExitStack()
        self.handles = {}

    def children(self, config):
        assert config == self.config
        return self.live

    def worker_lock(self, config, role, child):
        assert config == self.config and self.live[role] is child
        return self.handles[child]

    def add(self, role, *, timeout=False, on_stop=None):
        child = Mock(pid=101 + maint.ORDER.index(role))
        child.poll.return_value = None
        self.live[role] = child
        locks = self.locks.enter_context(ExitStack())
        if role in ('scanner', 'paper'):
            name, kind = (SCANS, 'scheduler') if role == 'scanner' else (LEDGER, 'monitor')
            self.handles[child] = locks.enter_context(database_lock(self.config.runtime / name, kind))

        def stop():
            self.signals.append(role)
            if on_stop:
                on_stop()

        def wait(**kwargs):
            if timeout:
                raise subprocess.TimeoutExpired('fixture', kwargs['timeout'])
            locks.close()
            self.live.pop(role)
            child.poll.return_value = 0
            return 0

        child.terminate.side_effect = stop
        child.wait.side_effect = wait
        return child


@pytest.fixture
def owner(site, monkeypatch):
    approve('enrolled')
    supervisor = Supervisor(dep.configuration())
    monkeypatch.setattr(maint, '_SUPERVISOR', supervisor)
    monkeypatch.setattr(service_manager, 'process_candidates', lambda owned=(): [])
    with supervisor.locks:
        yield supervisor


def authorization(phase):
    repo = host._hash(host._directory(dep.configuration().backups))
    return host._hash(['maintenance', 'fixture_maintainer', phase, host._history()[1], repo])


def step(phase, approval=None):
    return maint.advance(phase, operator='fixture_maintainer', approval=approval or authorization(phase),
                         timeout=0.1)['maintenance']


def through(phase):
    for action in ('requested', 'draining', 'ready', 'in progress', 'validation pending', 'released'):
        item = step(action)
        if item['phase'] == phase:
            return item
    raise AssertionError(phase)


def status():
    return preflight()['maintenance']


def test_ordinary_development(stores):
    with Ledger().connection() as db:
        assert db.execute('SELECT count(*) FROM trades').fetchone()[0] == 0
    assert dep.local()
    with pytest.raises(dep.Refused, match='disabled'):
        maint.advance('requested', operator='local', approval='yes')


def test_ordered_shutdown_release_and_no_restart(runtime, owner):
    commit_fixture(runtime, 'closed-a', '1000')
    original = history(runtime)
    assert status()['phase'] == 'ordinary'
    for role in reversed(maint.ORDER):
        owner.add(role)
    step('requested')
    assert status()['phase'] == 'requested'
    assert step('draining')['phase'] == 'stopped'
    assert owner.signals == list(maint.ORDER)
    item = step('ready')
    saved = backup.backup_directory() / item['backup']['name']
    manifest = backup.verify_backup(saved)
    assert manifest['operational_consistency'] == 'quiescent_sqlite'
    assert 'fixture_maintainer' not in json.dumps(manifest)
    assert not any('maintenance' in e['path'] for e in manifest['files'])
    assert history(saved) == original
    step('in progress')
    with pytest.raises(dep.Refused):
        step('released')
    step('validation pending')
    assert 'approval' in status()['release']
    with pytest.raises(dep.Refused):
        step('released', 'no')
    step('released')
    assert status()['phase'] == 'released'
    assert not preflight()['execution_authorized'] and not owner.live
    assert history(runtime) == original
    assert step('requested')['request'] != item['request']


@pytest.mark.parametrize('kind', ['pending', 'open', 'review', 'hold', 'queued', 'running'])
def test_unsafe_paper_and_scan_records(runtime, owner, kind):
    commit_fixture(runtime, 'saved', '1000')
    with closing(sqlite3.connect(runtime / LEDGER)) as db, db:
        if kind == 'hold':
            db.execute("INSERT INTO paper_trade_holds VALUES ('saved', 1, '{}')")
        elif kind in ('queued', 'running'):
            with closing(sqlite3.connect(runtime / SCANS)) as scanner, scanner:
                scanner.execute("INSERT INTO scan_runs VALUES ('job',?,NULL)", (json.dumps(dict(status=kind.upper())),))
        else:
            state = dict(status=dict(pending='PENDING_ENTRY', open='OPEN', review='CLOSED')[kind],
                         review_required=kind == 'review')
            db.execute('UPDATE trades SET state=?', (json.dumps(state),))
    before = history(runtime)
    with pytest.raises(service_manager.Refused, match='Pending|Interrupted'):
        step('requested')
    assert status()['phase'] == 'ordinary'
    assert not owner.signals and history(runtime) == before


def test_monitor_recheck_after_partial_shutdown(runtime, owner):
    def change():
        commit_fixture(runtime, 'late', '2000')
        with closing(sqlite3.connect(runtime / LEDGER)) as db, db:
            db.execute("""UPDATE trades SET state='{"status":"OPEN"}'""")
    owner.add('notifications', on_stop=change)
    paper = owner.add('paper')
    step('requested')
    with pytest.raises(service_manager.Refused):
        step('draining')
    paper.terminate.assert_not_called()
    assert 'blocked during paper' in status()['phase']
    with pytest.raises(dep.Refused):
        step('ready')


def test_timeout_does_not_force_kill_or_release(runtime, owner):
    scanner = owner.add('scanner', timeout=True)
    paper = owner.add('paper')
    step('requested')
    with pytest.raises(dep.Refused, match='Partial'):
        step('draining')
    assert 'blocked during scanner' in status()['phase']
    scanner.kill.assert_not_called()
    paper.terminate.assert_not_called()
    with pytest.raises(dep.Refused):
        step('released')


@pytest.mark.parametrize('failure', ['missing', 'external', 'unknown', 'stale', 'lock lost'])
def test_worker_ambiguity(runtime, owner, monkeypatch, failure):
    if failure == 'missing':
        monkeypatch.setattr(maint, '_SUPERVISOR', None)
    elif failure == 'external':
        monkeypatch.setattr(service_manager, 'process_candidates', lambda owned: [182])
    elif failure == 'unknown':
        owner.live['other'] = Mock()
    elif failure == 'stale':
        owner.add('dashboard').poll.return_value = 0
    else:
        owner.live['paper'] = Mock(pid=23, poll=lambda: None)
    with pytest.raises(dep.Refused):
        step('requested')
    assert not owner.signals and status()['phase'] == 'ordinary'


@pytest.mark.parametrize('database,kind', [(SCANS, 'scan'), (SCANS, 'submission'), (LEDGER, 'update'),
                                           (SCANS, 'notifications'), (LEDGER, 'notifications')])
def test_work_in_flight(runtime, owner, database, kind):
    with database_lock(runtime / database, kind):
        with pytest.raises(dep.Refused):
            step('requested')
    assert not owner.signals
    step('requested')


def test_queued_writer_checks_again_after_reservation(stores, monkeypatch):
    ledger = Ledger()
    waiting = Event()
    original = fcntl.flock

    def observe(fd, flags):
        if flags == fcntl.LOCK_SH:
            waiting.set()
        return original(fd, flags)

    def late_admission():
        with ledger.connection() as db:
            db.execute("INSERT INTO accounts VALUES ('USD','900')")

    monkeypatch.setattr(fcntl, 'flock', observe)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with runtime_lock(exclusive=True):
            task = pool.submit(late_admission)
            assert waiting.wait(5)
            (stores / dep.FENCE).touch()
        with pytest.raises(dep.Refused):
            task.result(timeout=5)
    assert history(stores)[2] == []


def test_inflight_writer_finishes_before_freeze(stores, monkeypatch):
    entered, finish = Event(), Event()

    def write():
        with Ledger().connection() as db:
            db.execute("INSERT INTO accounts VALUES ('USD','850')")
            entered.set()
            assert finish.wait(10)

    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(write)
        try:
            assert entered.wait(5)
            with pytest.raises(BlockingIOError):
                with runtime_lock(exclusive=True):
                    pytest.fail('writer bypassed')
        finally:
            finish.set()
        task.result(timeout=5)
    assert history(stores)[2] == [('USD', '850')]


@pytest.mark.parametrize('phase', ['requested', 'released'])
def test_contending_transitions(runtime, owner, phase, monkeypatch):
    if phase == 'released':
        through('validation pending')
    approval = authorization(phase)
    entered, finish = Event(), Event()
    original = host._append

    def pause(*args):
        entered.set()
        assert finish.wait(10)
        original(*args)

    monkeypatch.setattr(host, '_append', pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(step, phase, approval)
        try:
            assert entered.wait(5)
            with pytest.raises(BlockingIOError):
                step(phase, approval)
            with pytest.raises(BlockingIOError):
                backup.create_backup()
        finally:
            finish.set()
        assert task.result(timeout=5)['phase'] == phase
    with pytest.raises(dep.Refused):
        step(phase, approval)


def test_maintenance_blocks_all_operational_paths(runtime, owner):
    through('in progress')
    before = records(runtime)
    for operation in (Ledger, ScanStore, lambda: SettingsStore()._write().__enter__(),
                      backup.create_backup, backup.prune_backups, lambda: approve('retired', stopped_and_fenced=True)):
        with pytest.raises((dep.Refused, backup.BackupError)):
            operation()
    for entry, args in ((service_manager.main, ['restart']), (paper_monitor.main, []),
                        (daily_scanner.main, []), (notifications.main, [])):
        assert entry(args) == 1
    assert server_launch.main() == 1
    with pytest.raises(BrokerError):
        Client()
    assert records(runtime) == before


@pytest.mark.parametrize('case', ['journal', 'host', 'runtime', 'repository', 'fence'])
def test_lost_authority_never_releases(runtime, owner, case):
    through('validation pending')
    token = authorization('released')
    if case == 'journal':
        (host.JOURNAL / 'HEAD').write_text('invalid')
    elif case == 'host':
        host.MACHINE.write_text('2' * 32)
    elif case == 'runtime':
        path = runtime / LEDGER
        path.rename(runtime / 'old.log')
        path.write_bytes((runtime / 'old.log').read_bytes())
    elif case == 'repository':
        repo = backup.backup_directory()
        repo.rename(repo.with_name('moved'))
        repo.mkdir()
    else:
        (runtime / dep.FENCE).unlink()
    with pytest.raises((ValueError, OSError)):
        step('released', token)
    assert not preflight()['execution_authorized']
    assert status()['phase'] != 'released'


@pytest.mark.parametrize('case', ['missing', 'modified', 'runtime', 'stale', 'corrupt'])
def test_post_validation_drift(runtime, owner, case):
    stale = Path(backup.create_backup(quiescent=True)['path'])
    proof = through('validation pending')['backup']
    path = backup.backup_directory() / proof['name']
    if case == 'runtime':
        commit_fixture(runtime, 'later', '999')
    elif case == 'missing':
        path.rename(path.with_name('absent'))
    elif case == 'modified':
        (path / LEDGER).write_bytes(b'bad')
    elif case == 'corrupt':
        (runtime / SCANS).write_bytes(b'bad')
    else:
        path.rename(path.with_name('newer'))
        stale.rename(path)
    with pytest.raises((ValueError, OSError)):
        step('released')
    assert host._history()[0]['maintenance']['phase'] == 'validation pending'
    assert not preflight()['execution_authorized']


def test_failed_final_backup_and_nonblocking_retry(runtime, owner, monkeypatch):
    through('stopped')
    with backup.repository_lock(backup.backup_directory()):
        assert status()['release'] == 'blocked by repository contention'
        with pytest.raises(BlockingIOError):
            step('ready')
    with monkeypatch.context() as patch:
        patch.setattr(backup, 'verify_backup', Mock(side_effect=backup.BackupError('failure')))
        with pytest.raises(backup.BackupError):
            step('ready')
    assert status()['phase'] == 'stopped'
    with pytest.raises(dep.Refused):
        step('released')
    assert step('ready')['backup']


def test_stale_verified_set_cannot_prepare(runtime, owner, monkeypatch):
    old = backup.create_backup(quiescent=True)
    through('stopped')
    monkeypatch.setattr(backup, '_create_backup', lambda *args, **kw: old)
    with pytest.raises(dep.Refused):
        step('ready')
    assert status()['phase'] == 'stopped'


def test_interrupted_publication(runtime, owner, monkeypatch):
    through('in progress')
    original = host._save

    def interrupt(path, content):
        if path.name == '.next':
            raise InterruptedError('failed')
        original(path, content)

    monkeypatch.setattr(host, '_save', interrupt)
    with pytest.raises(InterruptedError):
        step('validation pending')
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    with pytest.raises(ValueError):
        step('released')
    assert (host.JOURNAL / '.pending').exists()


def test_interrupted_drain_requires_deliberate_retry(runtime, owner):
    child = owner.add('dashboard')
    child.terminate.side_effect = KeyboardInterrupt
    step('requested')
    with pytest.raises(KeyboardInterrupt):
        step('draining')
    assert 'interrupted' in status()['phase']
    with pytest.raises(dep.Refused):
        step('ready')
    child.terminate.side_effect = None
    assert step('draining')['phase'] == 'stopped'


def test_restarted_process_and_control_centre(runtime, owner):
    from streamlit.testing.v1 import AppTest
    through('in progress')
    before = records(runtime), records(host.JOURNAL), records(backup.backup_directory())
    script = """
import sys,json
from pathlib import Path
from autot import host_activation as host
from autot.application.server_preflight import preflight
host.JOURNAL, host.MACHINE = map(Path, sys.argv[1:])
print(json.dumps(preflight()))
"""
    result = subprocess.run([sys.executable, '-c', script, str(host.JOURNAL), str(host.MACHINE)],
                            capture_output=True, text=True, check=True, timeout=20)
    report = json.loads(result.stdout)
    assert report['maintenance']['phase'] == 'in progress' and not report['execution_authorized']
    app = AppTest.from_file(str(dep.PROJECT_ROOT / 'web_app.py')).run()
    app.button(key='control_refresh').click().run()
    assert not app.exception
    text = ' '.join(i.value for i in app.text)
    assert 'Maintenance · in progress' in text and 'Release · blocked' in text
    assert 'fixture_maintainer' not in text
    assert before == (records(runtime), records(host.JOURNAL), records(backup.backup_directory()))


def test_retired_source_and_inactive_restore(runtime, site, monkeypatch):
    approve('enrolled')
    dest = runtime.parent / 'destination'
    transfer(site, runtime, dest, 1, 2)
    for number, root in ((2, dest), (1, runtime)):
        site(number, root)
        monkeypatch.setattr(maint, '_SUPERVISOR', Supervisor(dep.configuration()))
        with pytest.raises(dep.Refused, match='eligible'):
            step('requested')
        assert not preflight()['activation_authorized']


def test_revoke_during_maintenance(runtime, owner):
    through('validation pending')
    approve('revoked')
    with pytest.raises(dep.Refused):
        step('released')
    assert preflight()['activation_evidence'] == 'revoked'


def test_irregular_update_evidence(runtime, owner):
    with closing(sqlite3.connect(runtime / LEDGER)) as db, db:
        db.execute("""INSERT INTO paper_update_runs
            (run_id,started_at,trigger_type,provider,status,summary_json)
            VALUES ('fixture','2026-01-01T00:00:00Z','MANUAL','fixture','RUNNING','{}')""")
    with pytest.raises(dep.Refused, match='paper update'):
        step('requested')
    assert not owner.signals


def test_other_runtime_does_not_unfence_cached_store(runtime, owner, monkeypatch):
    through('ready')
    store = SettingsStore()
    monkeypatch.setenv('AUTOT_DATA_DIR', str(runtime.parent / 'development'))
    monkeypatch.delenv(dep.PROFILE)
    monkeypatch.delenv(dep.REQUIRED)
    with pytest.raises(dep.Refused):
        with store._write():
            pytest.fail('cached settings gained authority')


def test_repository_barrier_held_through_release(runtime, owner, monkeypatch):
    through('validation pending')
    original = host._append

    def check(fd, event, index):
        with pytest.raises(BlockingIOError):
            with backup.repository_lock(backup.backup_directory(), blocking=False):
                pytest.fail('repository not reserved')
        with closing(sqlite3.connect(runtime / LEDGER, timeout=0)) as db:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                db.execute('BEGIN IMMEDIATE')
        original(fd, event, index)

    monkeypatch.setattr(host, '_append', check)
    step('released')


def test_fresh_owner_required_at_release(runtime, owner, monkeypatch):
    through('validation pending')
    monkeypatch.setattr(maint, '_SUPERVISOR', None)
    with pytest.raises(dep.Refused, match='ownership'):
        step('released')
    assert status()['phase'] == 'validation pending'


def test_ambiguous_counts_are_not_quiet(runtime, owner, monkeypatch):
    report = service_manager.report()
    del report['paper']['held']
    monkeypatch.setattr(service_manager, 'report', lambda: report)
    with pytest.raises(dep.Refused, match='Incomplete'):
        step('requested')
    assert 'Incomplete' in status()['restriction']


def test_scanner_owner_replaced_during_drain(runtime, owner):
    def swap():
        owner.live['scanner'] = Mock(pid=102, poll=lambda: None)
    owner.add('dashboard', on_stop=swap)
    scanner = owner.add('scanner')
    step('requested')
    with pytest.raises(dep.Refused, match='ownership changed'):
        step('draining')
    scanner.terminate.assert_not_called()
    owner.live['scanner'].terminate.assert_not_called()
    assert 'blocked' in status()['phase']


def test_backup_authority_excluded_from_restore(runtime, owner, site):
    proof = through('ready')['backup']
    dest = runtime.parent / 'isolated'
    backup.restore_backup(backup.backup_directory() / proof['name'], dest)
    site(2, dest)
    report = preflight()
    assert report['migration'] == 'restored inactive'
    assert report['maintenance']['phase'] == 'unverified'
    assert not report['execution_authorized']
    with pytest.raises(dep.Refused):
        step('released')


@pytest.mark.parametrize('name', ['manager.lock', 'supervisor.lock'])
def test_other_lifecycle_owner_blocks_request(runtime, owner, name):
    home = runtime / '.service-manager'
    home.mkdir(mode=0o700)
    with service_manager.exclusive(home / name):
        with pytest.raises(dep.Refused):
            step('requested')
    assert status()['phase'] == 'ordinary'


def test_other_lifecycle_cannot_enter_at_final_release(runtime, owner, monkeypatch):
    (runtime / '.service-manager').mkdir(mode=0o700)
    through('validation pending')
    original = host._append

    def check(fd, event, index):
        home = runtime / '.service-manager'
        for name in ('manager.lock', 'supervisor.lock'):
            with pytest.raises(service_manager.Refused):
                with service_manager.exclusive(home / name):
                    pytest.fail('concurrent lifecycle admitted')
        original(fd, event, index)

    monkeypatch.setattr(host, '_append', check)
    step('released')


def test_supervisor_evidence_disappears_after_verification(runtime, owner, monkeypatch):
    through('validation pending')
    original = maint._verify

    def change(config, item):
        original(config, item)
        monkeypatch.setattr(maint, '_SUPERVISOR', None)

    monkeypatch.setattr(maint, '_verify', change)
    with pytest.raises(dep.Refused, match='ownership unavailable'):
        step('released')
    assert host._history()[0]['maintenance']['phase'] == 'validation pending'


def test_empty_process_inventory_is_not_shutdown(monkeypatch):
    monkeypatch.setattr(service_manager.subprocess, 'run', Mock(return_value=Mock(stdout='')))
    with pytest.raises(service_manager.Refused, match='inventory unavailable'):
        service_manager.process_candidates()


def test_malformed_trade_status(runtime, owner):
    commit_fixture(runtime, 'bad', '1250')
    with closing(sqlite3.connect(runtime / LEDGER)) as db, db:
        db.execute("UPDATE trades SET state='{}'")
    with pytest.raises(dep.Refused, match='trade or review'):
        step('requested')
    assert not owner.signals


@pytest.mark.parametrize('fault', ['manager', 'repository', 'runtime', 'update', 'owner', 'manifest', 'host'])
def test_loss_while_publishing_release(runtime, owner, monkeypatch, fault):
    proof = through('validation pending')['backup']
    repo = backup.backup_directory()
    paths = {'manager': runtime / '.service-manager/manager.lock', 'repository': repo / '.operations.lock',
             'runtime': runtime / '.runtime-backup.lock', 'update': runtime / (LEDGER + '.update.lock')}
    original = host._save

    def change(path, content):
        original(path, content)
        if path.name == '.next':
            if fault in paths:
                lock = paths[fault]
                lock.rename(lock.with_suffix('.old'))
                lock.touch(mode=0o600)
            elif fault == 'owner':
                monkeypatch.setattr(maint, '_SUPERVISOR', None)
            elif fault == 'manifest':
                (repo / proof['name'] / 'manifest.json').write_text('{}')
            else:
                host.MACHINE.write_text('2' * 32)

    monkeypatch.setattr(host, '_save', change)
    with pytest.raises((ValueError, OSError)):
        step('released')
    assert (host.JOURNAL / '.pending').exists()
    assert preflight()['maintenance']['phase'] == 'unverified'


@pytest.mark.parametrize('fault', ['pid', 'review', 'write', 'exit'])
def test_last_monitor_check(runtime, owner, monkeypatch, fault):
    commit_fixture(runtime, 'last', '987')
    paper = owner.add('paper')
    step('requested')
    original = maint._confirm_workers
    checks = iter(maint.ORDER)

    with closing(sqlite3.connect(runtime / LEDGER, timeout=0)) as db:
        def change(config, expected):
            original(config, expected)
            if next(checks, None) != 'paper':
                return
            if fault == 'pid':
                paper.pid += 1
            elif fault == 'review':
                db.execute("""UPDATE trades SET state='{"status":"CLOSED","review_required":true}'""")
                db.commit()
            elif fault == 'write':
                db.execute('BEGIN IMMEDIATE')
            elif fault == 'exit':
                paper.poll.return_value = 1

        monkeypatch.setattr(maint, '_confirm_workers', change)
        with pytest.raises((dep.Refused, service_manager.Refused)):
            step('draining')
        paper.terminate.assert_not_called()
        assert host._history()[0]['maintenance']['phase'] == 'blocked'


@pytest.mark.parametrize('state', ['{"status":"CLOSED","status":"OPEN"}',
                                   '{"status":"CLOSED","review_required":false,"review_required":true}'])
def test_conflicting_paper_evidence(runtime, owner, state):
    commit_fixture(runtime, 'ambiguous', '1000')
    with closing(sqlite3.connect(runtime / LEDGER)) as db, db:
        db.execute('UPDATE trades SET state=?', (state,))
    with pytest.raises(dep.Refused):
        step('requested')


def test_incomplete_process_listing(monkeypatch):
    monkeypatch.setattr(service_manager.subprocess, 'run', Mock(return_value=Mock(stdout='501 123\n')))
    with pytest.raises(service_manager.Refused):
        service_manager.process_candidates()


def test_prune_rechecks_after_wait(stores, monkeypatch):
    original = fcntl.flock

    def changed(fd, flags):
        original(fd, flags)
        (stores / dep.FENCE).touch()

    monkeypatch.setattr(fcntl, 'flock', changed)
    with pytest.raises(dep.Refused):
        backup.prune_backups(dry_run=True)


def test_identity_adoption_rechecks_after_reservation(stores, monkeypatch):
    from autot.broker.identity import adopt_legacy, ExecutionBinding
    from tests.broker_fixtures import legacy_journal
    legacy_journal()
    binding = ExecutionBinding.capture()
    original = fcntl.flock

    def changed(fd, flags):
        original(fd, flags)
        (stores / dep.FENCE).touch()

    monkeypatch.setattr(fcntl, 'flock', changed)
    with pytest.raises((BrokerError, dep.Refused)):
        adopt_legacy(binding, operator='fixture', confirmed=True)
    assert not (stores / 'runtime_identity.json').exists()


@pytest.mark.parametrize('constructor', [Ledger, ScanStore])
def test_refused_initialization_creates_no_directory(runtime, owner, constructor):
    path = runtime / 'unexpected' / 'db.sqlite3'
    with pytest.raises(dep.Refused):
        constructor(path)
    assert not path.parent.exists()


def test_same_request_orphan_backup_is_not_fresh(runtime, owner, monkeypatch):
    through('stopped')
    previous = {}
    create = backup._create_backup

    def lost_result(**kwargs):
        previous.update(create(**kwargs))
        raise InterruptedError

    monkeypatch.setattr(backup, '_create_backup', lost_result)
    with pytest.raises(InterruptedError):
        step('ready')
    assert backup.verify_backup(previous['path'])
    monkeypatch.setattr(backup, '_create_backup', lambda **kwargs: previous)
    with pytest.raises(dep.Refused):
        step('ready')
    assert status()['phase'] == 'stopped'


def test_release_busy_repository_diagnostic(runtime, owner):
    through('validation pending')
    with backup.repository_lock(backup.backup_directory()):
        with pytest.raises(BlockingIOError):
            step('released')
        assert status()['release'] == 'blocked by repository contention'
    assert status()['phase'] == 'validation pending'


def test_ordinary_backup_queued_before_server_intent(stores, monkeypatch):
    original = fcntl.flock

    def fence(fd, flags):
        original(fd, flags)
        monkeypatch.setenv(dep.REQUIRED, '1')

    monkeypatch.setattr(fcntl, 'flock', fence)
    with pytest.raises(dep.Refused):
        backup.create_backup()
    assert not backup.list_backups()


def test_cached_manager_cannot_stop_after_fencing(stores, monkeypatch):
    manager = service_manager.Manager(stores.resolve())
    monkeypatch.setattr(manager, 'rpc', Mock(return_value={}))
    (stores / dep.FENCE).touch()
    with pytest.raises(dep.Refused):
        manager.stop()
    manager.rpc.assert_not_called()


def test_release_wal_only(runtime, owner):
    commit_fixture(runtime, 'original', '987')
    through('validation pending')
    with closing(sqlite3.connect(runtime / LEDGER)) as db:
        db.execute('PRAGMA wal_checkpoint(TRUNCATE)')
        before = (runtime / LEDGER).read_bytes()
        commit_fixture(runtime, 'wal-only', '1234')
        assert (runtime / LEDGER).read_bytes() == before
        after = history(runtime)
        with pytest.raises(dep.Refused):
            step('released')
        assert 'inconsistent' in status()['phase']
        assert history(runtime) == after and after[2] == [('USD', '1234')]


def test_entire_replay_matrix():
    # Independent specification of all predecessor/successor pairs.
    allowed = {'ordinary': ['requested'], 'requested': ['draining'],
               'draining': ['draining', 'stopped', 'blocked'], 'blocked': ['draining'],
               'stopped': ['ready'], 'ready': ['in progress'],
               'in progress': ['validation pending'], 'validation pending': ['released'],
               'released': ['requested']}
    assert set(maint.STEPS) == allowed.keys() - {'ordinary'}
    proof = dict(name='autot-20261221T123456.123456Z-abcdef01', manifest='a'*64, content='b'*64)

    def item(phase):
        return dict(phase=phase, repository='a'*64, request='b'*64,
                    backup=proof if phase in ('ready', 'in progress', 'validation pending', 'released') else None,
                    worker='paper' if phase == 'blocked' else None)

    for state in ('enrolled', 'accepted'):
        for old, permitted in allowed.items():
            last = dict(state=state, runtime='a'*64, transfer={})
            if old != 'ordinary':
                last['maintenance'] = item(old)
            for new in [*allowed, 'unknown']:
                event = dict(last, previous='b'*64, maintenance=item(new))
                if new in permitted:
                    maint.check_event(last, event)
                else:
                    with pytest.raises(dep.Refused):
                        maint.check_event(last, event)


_CHILD = """
import os, sys, json
from pathlib import Path
from tests.test_maintenance import (host, maint, service_manager, backup, dep,
    Supervisor, preflight, step, Ledger, ScanStore, SettingsStore, notifications)
host.JOURNAL, host.MACHINE = map(Path, sys.argv[1:3])
assert host.JOURNAL.parent == dep.configuration().runtime.parent
"""


def isolated_child(code, *args):
    return subprocess.run([sys.executable, '-c', _CHILD + code, str(host.JOURNAL), str(host.MACHINE), *args],
                          capture_output=True, text=True, timeout=25)


@pytest.mark.parametrize('prior,action,point,expected', [
    (None, 'requested', 'before', 'ordinary'),
    (None, 'requested', 'event', 'unverified'),
    (None, 'requested', 'pending', 'unverified'),
    (None, 'requested', 'next', 'unverified'),
    (None, 'requested', 'publication', 'unverified'),
    (None, 'requested', 'done', 'requested'),
    ('requested', 'draining', 'publication', 'unverified'),
    ('requested', 'draining', 'intent', 'draining or interrupted'),
    *[('requested', 'draining', role, 'draining or interrupted') for role in maint.ORDER[1:]],
    ('requested', 'draining', 'waiting', 'draining or interrupted'),
    ('requested', 'draining', 'blocked', 'blocked during dashboard'),
    ('requested', 'draining', 'stopping', 'unverified'),
    ('requested', 'draining', 'signal', 'draining or interrupted'),
    ('requested', 'draining', 'verified', 'stopped'),
    ('stopped', 'ready', 'creation', 'stopped'),
    ('stopped', 'ready', 'verification', 'stopped'),
    ('stopped', 'ready', 'publication', 'unverified'),
    ('stopped', 'ready', 'done', 'ready'),
    ('ready', 'in progress', 'publication', 'unverified'),
    ('ready', 'in progress', 'protected', 'in progress'),
    ('in progress', 'validation pending', 'done', 'validation pending'),
    ('validation pending', 'released', 'event', 'unverified'),
    ('validation pending', 'released', 'pending', 'unverified'),
    ('validation pending', 'released', 'next', 'unverified'),
    ('validation pending', 'released', 'veto', 'unverified'),
    ('validation pending', 'released', 'done', 'released'),
    ('in progress', 'validation pending', 'publication', 'unverified'),
    ('validation pending', 'released', 'publication', 'unverified'),
])
def test_hard_exit_then_fresh_reader(runtime, owner, prior, action, point, expected):
    commit_fixture(runtime, 'preserved', '5321')
    if prior:
        through(prior)
    before = history(runtime)
    died = isolated_child("""
host._WRITES_ENABLED = True
maint._SUPERVISOR = Supervisor(dep.configuration())
service_manager.process_candidates = lambda owned: []
action, point = sys.argv[3:]
def die(*args, **kwargs):
    os._exit(73)
if point == 'before':
    host._append = die
elif point in ('event','pending','next'):
    save = host._save
    def interrupted_save(path, content):
        save(path, content)
        if path.name == '.' + point or (point == 'event' and path.suffix == '.json'):
            die()
    host._save = interrupted_save
elif point == 'veto':
    unlink = Path.unlink
    def interrupted_unlink(path, *args, **kwargs):
        if path == host.JOURNAL / '.pending':
            die()
        return unlink(path, *args, **kwargs)
    Path.unlink = interrupted_unlink
elif point in ('publication', 'stopping'):
    original = host._append
    def interrupt(*args):
        original(*args)
        if point == 'publication' or args[1]['maintenance']['phase'] == 'stopped':
            die()
    host._append = interrupt
elif point in ('intent', 'blocked'):
    if point == 'blocked':
        maint._SUPERVISOR.add('dashboard', timeout=True)
    commit = maint._commit
    def after(*args, **kwargs):
        result = commit(*args, **kwargs)
        if result['maintenance']['phase'] == ('draining' if point == 'intent' else 'blocked'):
            die()
        return result
    maint._commit = after
elif point == 'waiting':
    maint._SUPERVISOR.add('paper').wait.side_effect = die
elif point == 'signal' or point in maint.ORDER:
    for role in maint.ORDER:
        maint._SUPERVISOR.add(role, on_stop=die if role == ('dashboard' if point == 'signal' else point) else None)
elif point == 'creation':
    backup.fsync_tree = die
elif point == 'verification':
    maint._verify = die
step(action)
if point in ('verified', 'protected', 'done'):
    die()
""", action, point)
    assert died.returncode == 73, died.stderr
    fresh = isolated_child("""
report = preflight()
assert not any(report[k] for k in ('activation_authorized','execution_authorized','broker_execution_allowed'))
try:
    dep.require_operation()
except dep.Refused:
    pass
else:
    raise AssertionError('operation admitted')
print(json.dumps(report['maintenance']))
""")
    assert fresh.returncode == 0, fresh.stderr
    assert json.loads(fresh.stdout)['phase'] == expected
    config = dep.configuration()
    with host._locked(config, write=True) as fd, ExitStack() as stack, maint._reserved(config):
        maint._lifecycle(stack, fd, runtime).validate(runtime)
        assert history(runtime) == before
    if point == 'verification':
        orphan, = config.backups.glob('autot-*')
        assert backup.verify_backup(orphan)
        assert step('ready')['backup']['name'] != orphan.name
        assert history(runtime) == before
    if expected == 'unverified':
        with pytest.raises((ValueError, OSError)):
            host._history()
    elif expected.startswith(('draining', 'blocked')):
        with pytest.raises(dep.Refused):
            step('ready')
        assert step('draining')['phase'] == 'stopped'


@pytest.mark.parametrize('phase', ['requested', 'released'])
def test_cross_process_contenders(runtime, owner, monkeypatch, phase):
    if phase == 'released':
        through('validation pending')
    token = authorization(phase)
    original = host._append

    def challenge(*args):
        other = isolated_child("""
host._WRITES_ENABLED = True
maint._SUPERVISOR = Supervisor(dep.configuration())
service_manager.process_candidates = lambda owned: []
for attempt in (lambda: step(*sys.argv[3:]), backup.create_backup):
    try:
        attempt()
    except BlockingIOError:
        continue
    raise AssertionError('journal not exclusive')
for command in ('start','stop','restart','backup'):
    assert service_manager.main([command]) == 1
for operation in (Ledger, ScanStore, lambda: SettingsStore()._write().__enter__(),
                  lambda: notifications.deliver(None)):
    try:
        operation()
    except dep.Refused:
        continue
    raise AssertionError('writer admitted')
""", phase, token)
        assert other.returncode == 0, other.stderr
        original(*args)

    monkeypatch.setattr(host, '_append', challenge)
    assert step(phase, token)['phase'] == phase


def test_cached_writer_reserves_original_store(stores, monkeypatch):
    ledger = Ledger()
    monkeypatch.setenv('AUTOT_DATA_DIR', str(stores.parent / 'other'))
    with ledger.connection():
        with pytest.raises(BlockingIOError):
            with runtime_lock(exclusive=True, root=stores):
                pytest.fail('cached object bypassed original reservation')


def test_replaced_monitor_at_signal(runtime, owner, monkeypatch):
    original = owner.add('paper')
    step('requested')
    inspect = maint._inspect
    replacement = Mock(pid=original.pid, poll=lambda: None)

    def swap(*args, **kwargs):
        inspect(*args, **kwargs)
        # Replace after the monitor-specific recheck, before termination.
        if inspect_count.pop(0) == 'signal':
            owner.live['paper'] = replacement

    inspect_count = [*maint.ORDER, 'signal', 'final']
    monkeypatch.setattr(maint, '_inspect', swap)
    with pytest.raises(dep.Refused):
        step('draining')
    original.terminate.assert_not_called()
    replacement.terminate.assert_not_called()


def test_interrupted_acquisition_releases_locks(runtime, owner, monkeypatch):
    through('validation pending')
    original = fcntl.flock

    def interrupted(fd, flags):
        if getattr(fd, 'mode', None) == 'a' and str(fd.name).endswith('.submission.lock'):
            raise InterruptedError
        original(fd, flags)

    with monkeypatch.context() as patch:
        patch.setattr(fcntl, 'flock', interrupted)
        with pytest.raises(InterruptedError):
            step('released')
    assert status()['phase'] == 'validation pending'
    step('released')


def test_orphan_after_fresh_capture(runtime, owner, monkeypatch):
    through('stopped')
    create = backup._create_backup
    orphan = {}

    def interrupted(**kwargs):
        orphan.update(create(**kwargs))
        raise InterruptedError

    def stale_result(**kwargs):
        fresh = create(**kwargs)
        assert fresh['path'] != orphan['path']
        return orphan

    monkeypatch.setattr(backup, '_create_backup', interrupted)
    with pytest.raises(InterruptedError):
        step('ready')
    monkeypatch.setattr(backup, '_create_backup', stale_result)
    with pytest.raises(dep.Refused):
        step('ready')
    assert status()['phase'] == 'stopped'


@pytest.mark.parametrize('role,db,kind', [('scanner', SCANS, 'scheduler'), ('paper', LEDGER, 'monitor')])
def test_live_lock_replaced_and_relocked(runtime, owner, role, db, kind):
    child = owner.add(role)
    step('requested')
    path = runtime / (db + '.' + kind + '.lock')
    path.rename(path.with_suffix('.old'))
    with database_lock(runtime / db, kind):
        with pytest.raises(dep.Refused):
            step('draining')
    child.terminate.assert_not_called()


def test_late_update_before_monitor_signal(runtime, owner, monkeypatch):
    paper = owner.add('paper')
    step('requested')
    inspect = maint._inspect
    calls = iter([*maint.ORDER, 'signal'])

    def race(*args, **kwargs):
        inspect(*args, **kwargs)
        if next(calls, None) == 'signal':
            owner.locks.enter_context(database_lock(runtime / LEDGER, 'update', blocking=False))

    monkeypatch.setattr(maint, '_inspect', race)
    with pytest.raises(dep.Refused):
        step('draining')
    paper.terminate.assert_not_called()


def test_unclassified_database_during_release(runtime, owner, monkeypatch):
    through('validation pending')
    save = host._save

    def drift(path, content):
        save(path, content)
        if path.name == '.next':
            (runtime / 'unclassified.sqlite3').write_bytes((runtime / LEDGER).read_bytes())

    monkeypatch.setattr(host, '_save', drift)
    with pytest.raises(dep.Refused):
        step('released')
    assert (host.JOURNAL / '.pending').exists()


def test_monitor_lock_transferred_on_same_inode(runtime, owner):
    child = owner.add('paper')
    step('requested')
    fcntl.flock(owner.handles[child], fcntl.LOCK_UN)
    with database_lock(runtime / LEDGER, 'monitor', blocking=False):
        with pytest.raises(dep.Refused):
            step('draining')
    child.terminate.assert_not_called()


@pytest.mark.parametrize('phase', ['ready', 'in progress', 'validation pending'])
def test_busy_repository_across_transitions(runtime, owner, phase):
    through(phase)
    action = {'ready': 'in progress', 'in progress': 'validation pending',
              'validation pending': 'released'}[phase]
    head = host._history()[1]
    with backup.repository_lock(backup.backup_directory()):
        result = isolated_child("""
report = preflight()
assert report['maintenance']['release'] == 'blocked by repository contention'
host._WRITES_ENABLED = True
maint._SUPERVISOR = Supervisor(dep.configuration())
service_manager.process_candidates = lambda owned: []
try:
    step(sys.argv[3])
except BlockingIOError:
    sys.exit(0)
raise AssertionError('busy repository admitted')
""", action)
        assert result.returncode == 0, result.stderr
    assert host._history()[1] == head
    assert step(action)['phase'] == action
