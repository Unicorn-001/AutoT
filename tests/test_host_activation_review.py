"""Independent M7.2C fault injection with synthetic committed history only."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sqlite3
from threading import Barrier
from unittest.mock import Mock

import pytest

from autot import backup, deployment, host_activation as host, server_launch
from autot.application.server_preflight import preflight
from autot.broker.etoro.client import BrokerError, Client
from autot.broker.identity import ExecutionBinding, adopt_legacy
from autot.broker.recovery import recovery_state, require_execution_allowed
from tests.test_backup import stores
from tests.test_host_activation import approve, site, transfer
from tests.test_server_preflight import records, runtime

LEDGER = 'paper_trading/ledger.sqlite3'
FENCED = dict(stopped_and_fenced=True)


def commit_fixture(root, label, capital):
    # Persist historical rows directly. No order, scan or trading service.
    with closing(sqlite3.connect(root / LEDGER)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("INSERT OR REPLACE INTO accounts VALUES ('USD',?)", (capital,))
        db.execute("""INSERT INTO trades VALUES (?, ?, '{}', '{"status":"CLOSED"}', 1, ?, 'default')""",
                   (label, label, label))
        db.execute("""INSERT INTO paper_trade_events
            (trade_id,event_type,event_time,recorded_at,symbol,market,currency,status_after,
             revision_after,quantity,idempotency_key,payload_json)
            VALUES (?, 'TRADE_CLOSED', '2026-01-02T20:00:00Z', '2026-01-02T20:00:01Z',
                    'SYN','US','USD','CLOSED',1,1,?,'{}')""", (label, label))


def history(root):
    with closing(backup.readonly(root / LEDGER)) as db:
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
        return [db.execute('SELECT * FROM ' + table + ' ORDER BY rowid').fetchall()
                for table in ('trades', 'paper_trade_events', 'accounts')]


@pytest.mark.parametrize('field', ['from', 'retirement', 'parent', 'manifest'])
def test_mixed_receipt(runtime, site, field):
    approve('enrolled')
    stale = Path(backup.create_backup(quiescent=True)['path'])
    commit_fixture(runtime, 'after-stale', '1050')
    dest = runtime.parent / 'dest'
    args = transfer(site, runtime, dest, 1, 2)
    if field == 'manifest':
        other = runtime.parent / 'old'
        backup.restore_backup(stale, other)
        site(2, other)
        args['verified_set'] = stale
        args['receipt']['manifest'] = backup.digest(stale / 'manifest.json')
    else:
        args['receipt'][field] = 'b' * 64
    with pytest.raises(ValueError):
        approve('accepted', **args)
    assert host._history()[0] is None


def test_retired_source_cannot_silently_change(runtime, site):
    approve('enrolled')
    approve('retired', **FENCED)
    commit_fixture(runtime, 'unexpected-late-write', '1010')
    with pytest.raises(ValueError):
        approve('sealed', target=('a' * 64, host.GENESIS), **FENCED)
    assert host._history()[0]['state'] == 'retired'


def test_retired_fallback_without_runtime_marker(runtime, site, monkeypatch):
    monkeypatch.setattr(deployment, 'OWNERSHIP', host.JOURNAL)
    approve('enrolled')
    approve('retired', **FENCED)
    (runtime / deployment.FENCE).unlink()
    monkeypatch.delenv(deployment.PROFILE)
    monkeypatch.delenv(deployment.REQUIRED)
    assert not deployment.local()
    with pytest.raises(deployment.Refused):
        deployment.require_operation()


def test_reverse_after_commits_and_failed_restore(runtime, site, monkeypatch):
    commit_fixture(runtime, 'original', '1000')
    original = history(runtime)
    approve('enrolled')
    dest, restored = runtime.parent / 'dest', runtime.parent / 'return'
    forward = transfer(site, runtime, dest, 1, 2)
    approve('accepted', **forward)
    assert history(dest) == original
    commit_fixture(dest, 'destination', '1125')
    latest = history(dest)
    assert [len(rows) for rows in latest] == [2, 2, 1]
    with monkeypatch.context() as patch:
        patch.setattr('autot.broker.recovery.write_recovery_marker', Mock(side_effect=OSError('interrupted')))
        with pytest.raises(OSError):
            transfer(site, dest, restored, 2, 1)
    assert not restored.exists() and not list(restored.parent.glob('.autot-restore-*'))
    assert preflight()['activation_evidence'] == 'sealed'
    receipt = host._history()[0]['transfer']
    path = next(p for p in backup.backup_directory().glob('autot-*')
                if backup.digest(p / 'manifest.json') == receipt['manifest'])
    backup.restore_backup(path, restored)
    site(1, restored)
    assert preflight()['migration'] == 'restored inactive'
    with pytest.raises(ValueError):
        approve('accepted', **forward)
    approve('accepted', receipt=receipt, verified_set=path, **FENCED)
    for _ in range(2):
        assert server_launch.main() == 1
        assert history(restored) == latest
    site(1, runtime)
    assert history(runtime) == original and not preflight()['execution_authorized']
    with pytest.raises(ValueError):
        approve('enrolled')


def test_restore_without_broker_history_stays_quarantined(runtime, site, monkeypatch):
    approve('enrolled')
    dest = runtime.parent / 'dest'
    args = transfer(site, runtime, dest, 1, 2)
    approve('accepted', **args)
    before = records(dest), records(host.JOURNAL)
    guard = Mock(side_effect=AssertionError('External transport attempted'))
    monkeypatch.setattr('requests.Session.request', guard)
    assert preflight()['passed'] and recovery_state(dest) == 'BLOCKED_RESTORED_ENVIRONMENT'
    for action in (Client, lambda: adopt_legacy(ExecutionBinding.capture(), operator='probe', confirmed=True),
                   require_execution_allowed):
        with pytest.raises(BrokerError):
            action()
    guard.assert_not_called()
    assert before == (records(dest), records(host.JOURNAL))


@pytest.mark.parametrize('state', ['retired', 'accepted'])
def test_incomplete_journal_publication(runtime, site, monkeypatch, state):
    approve('enrolled')
    dest = runtime.parent / 'dest'
    args = transfer(site, runtime, dest, 1, 2) if state == 'accepted' else FENCED
    real_save = host._save

    def stop_before_head(path, content):
        if path.name == '.pending':
            raise OSError('interrupted')
        real_save(path, content)

    monkeypatch.setattr(host, '_save', stop_before_head)
    with pytest.raises(OSError):
        approve(state, **args)
    report = preflight()
    assert report['activation_evidence'] == 'invalid or inconsistent'
    assert not report['execution_authorized']
    with pytest.raises((ValueError, OSError)):
        approve(state, **args)


def test_journal_directory_replaced(runtime, site):
    approve('enrolled')
    journal = host.JOURNAL
    original = journal.with_name('original')
    journal.rename(original)
    journal.mkdir(mode=0o700)
    for item in original.iterdir():
        item.rename(journal / item.name)
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    with pytest.raises(ValueError):
        approve('retired', **FENCED)


@pytest.mark.parametrize('which', ['head', 'event', 'directory'])
def test_journal_symlinks(runtime, site, which):
    approve('enrolled')
    path = {'head': host.JOURNAL / 'HEAD', 'event': host.JOURNAL / '00000000.json',
            'directory': host.JOURNAL}[which]
    real = path.with_name('alternate') if which == 'directory' else runtime.parent / 'alternate'
    path.rename(real)
    path.symlink_to(real)
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    assert not preflight()['execution_authorized']


def test_simultaneous_retirement_and_revocation(runtime, site):
    approve('enrolled')
    gate = Barrier(2)
    head = host._history()[1]
    binding = host._binding(runtime)

    def race(action):
        approval = host._hash(['probe', host._host(), action, binding, head, None, None])
        gate.wait(timeout=10)
        try:
            return host.transition(action, operator='probe', approval=approval, **FENCED)['state']
        except (deployment.Refused, BlockingIOError):
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(race, ('retired', 'revoked')))
    assert outcomes.count(None) == 1
    last, _, count = host._history()
    assert count == 2 and last['state'] in outcomes and not preflight()['execution_authorized']


def test_post_retirement_wal_only_change(runtime, site):
    approve('enrolled')
    with closing(sqlite3.connect(runtime / LEDGER)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA wal_autocheckpoint=0')
        approve('retired', **FENCED)
        before = backup.digest(runtime / LEDGER)
        db.execute("INSERT INTO accounts VALUES ('USD', '550')")
        db.commit()
        assert before == backup.digest(runtime / LEDGER)
        with pytest.raises(ValueError):
            approve('sealed', target=('a' * 64, host.GENESIS), **FENCED)


def test_interrupted_after_final_verification(runtime, site, monkeypatch):
    approve('enrolled')
    approve('retired', **FENCED)
    original = backup.verify_backup

    def fail_after_verification(path):
        result = original(path)
        if Path(path).name.startswith('autot-'):
            raise backup.BackupError('interrupted after publication')
        return result

    monkeypatch.setattr(backup, 'verify_backup', fail_after_verification)
    with pytest.raises(backup.BackupError):
        approve('sealed', target=('a' * 64, host.GENESIS), **FENCED)
    assert host._history()[0]['state'] == 'retired'
    assert not preflight()['execution_authorized']


def test_durability_error_after_head_publication(runtime, site, monkeypatch):
    import os
    original = os.fsync

    def final_sync(fd):
        if (host.JOURNAL / 'HEAD').exists() and os.path.samestat(os.fstat(fd), host.JOURNAL.stat()):
            raise OSError('journal sync failed')
        original(fd)

    monkeypatch.setattr(os, 'fsync', final_sync)
    with pytest.raises(OSError):
        approve('enrolled')
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    assert not preflight()['execution_authorized']


def test_malformed_recovery_provenance(runtime, site):
    import json
    approve('enrolled')
    dest = runtime.parent / 'dest'
    args = transfer(site, runtime, dest, 1, 2)
    marker = dest / host.RECOVERY
    marker.write_text(json.dumps({**json.loads(marker.read_text()),
                                  'backup_completed_at': '2000-01-01T00:00:00+00:00'}))
    with pytest.raises(ValueError):
        approve('accepted', **args)
    assert host._history()[0] is None


def test_protected_runtime_replacement(runtime, site):
    approve('enrolled')
    original = runtime.with_name('renamed')
    runtime.rename(original)
    runtime.mkdir()
    for entry in original.iterdir():
        entry.rename(runtime / entry.name)
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    with pytest.raises(ValueError):
        approve('retired', **FENCED)
