"""Independent server acceptance cases. All stores, credentials and transports are synthetic."""
from contextlib import closing
import json
import sqlite3
from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from autot import backup, daily_scanner, deployment, notifications, ops, paper_monitor
from autot.application.server_preflight import preflight
from autot.broker.etoro.client import BrokerError, Client, Config
from tests.test_backup import stores
from tests.test_server_preflight import records, runtime


def test_retry_must_recheck_intent_before_transport(stores, monkeypatch):
    session = Mock()
    session.request.side_effect = [Mock(status_code=429, headers={}), Mock(status_code=200, text='{}')]
    client = Client(Config('fixture', 'fixture'), session=session,
                    sleep=lambda delay: monkeypatch.setenv(deployment.REQUIRED, '1'))
    with pytest.raises(BrokerError, match='deployment policy'):
        client.request('GET', '/api/v1/market-data/search')
    assert session.request.call_count == 1


def test_cached_scanner_cannot_recover_after_intent_change(stores, monkeypatch):
    scanner = daily_scanner.DailyScanner()
    row = scanner.store.create(dict(market='US', universe='sp500', state={'profile': {}}))
    scanner.store.save(dict(row, status='RUNNING'))
    monkeypatch.setenv(deployment.REQUIRED, '1')
    before = records(stores)
    with pytest.raises(deployment.Refused):
        scanner.recover()
    assert records(stores) == before


@pytest.mark.parametrize('operation', ['notify', 'heartbeat', 'project'])
def test_cached_worker_cannot_write_after_intent_change(stores, monkeypatch, operation):
    scanner = daily_scanner.DailyScanner()
    service = Mock()
    monitor = paper_monitor.PaperMonitor(service)
    monkeypatch.setenv(deployment.PROFILE, 'invalid')
    with pytest.raises(deployment.Refused):
        if operation == 'project':
            notifications.project(service.ledger)
        elif operation == 'heartbeat':
            monitor.heartbeat('WAITING')
        else:
            scanner.notify({'trigger_type': 'MANUAL'})
    assert not service.mock_calls


def test_wrong_unique_index_is_incompatible(runtime):
    path = runtime / 'paper_trading/ledger.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('DROP INDEX trade_intent_unique')
        db.execute('CREATE UNIQUE INDEX trade_intent_unique ON trades(trade_id)')
    assert not preflight()['passed']


@pytest.mark.parametrize('minimal', [True, False])
def test_interrupted_scan_diagnostics_are_safe(runtime, minimal):
    row = {'status': 'RUNNING'}
    if not minimal:
        row.update(trigger_type='MANUAL', universe='private-synthetic-marker', requested_at='untrusted')
    with closing(sqlite3.connect(runtime / 'scanner/scans.sqlite3')) as db, db:
        db.execute('INSERT INTO scan_runs VALUES (?,?,NULL)', ('fixture', json.dumps(row)))
    before = records(runtime)
    assert preflight()['passed']
    app = AppTest.from_file(str(deployment.PROJECT_ROOT / 'web_app.py')).run()
    assert not app.exception
    text = ' '.join(str(i.value) for group in (app.caption, app.text, app.warning) for i in group)
    assert 'Interrupted work' in text and 'private-synthetic-marker' not in text
    assert records(runtime) == before


@pytest.mark.parametrize('location', ['repository', 'traversal'])
def test_server_restore_cannot_write_inside_protected_roots(stores, monkeypatch, location):
    source = backup.create_backup()['path']
    repo = backup.backup_directory()
    monkeypatch.setenv(deployment.PROFILE, deployment.SERVER)
    target = repo / 'recovered' if location == 'repository' else stores / 'side-effect' / '..' / '..' / 'new'
    before = records(stores), records(repo)
    assert ops.main(['restore', source, '--destination', str(target)]) != 0
    assert not (stores / 'side-effect').exists()
    assert not target.resolve().exists()
    assert before == (records(stores), records(repo))


def test_server_verification_never_echoes_raw_inventory(stores, monkeypatch, capsys):
    (stores / 'private-synthetic-marker.txt').write_text('unclassified')
    source = backup.create_backup()['path']
    monkeypatch.setenv(deployment.PROFILE, deployment.SERVER)
    assert ops.main(['verify-backup', source]) == 0
    assert 'private-synthetic-marker' not in capsys.readouterr().out


def test_inactive_even_with_recoverable_paper_work(runtime):
    path = runtime / 'paper_trading/ledger.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA wal_autocheckpoint=0')
        db.execute("""INSERT INTO paper_update_runs
                   (run_id,started_at,trigger_type,provider,status,summary_json)
                   VALUES ('fixture','2026-01-01T00:00:00Z','SCHEDULED','fixture','RUNNING','{}')""")
        db.commit()
        wal = path.with_name(path.name + '-wal')
        before = records(runtime), wal.read_bytes()
        result = preflight()
        assert result['passed'] and not result['activation_authorized']
        assert any(c['id'] == 'interrupted' for c in result['checks'])
        assert paper_monitor.main(['--once']) != 0
        assert (records(runtime), wal.read_bytes()) == before
        assert db.execute("SELECT status FROM paper_update_runs").fetchall() == [('RUNNING',)]


def test_direct_supervisor_spawn_is_guarded(runtime, monkeypatch):
    from autot.service_manager import Manager
    spawn = Mock(side_effect=AssertionError('No supervisor launch'))
    monkeypatch.setattr('subprocess.Popen', spawn)
    with pytest.raises(deployment.Refused):
        Manager.spawn_supervisor(Mock())
    spawn.assert_not_called()


def test_listing_does_not_echo_backup_errors(runtime, capsys):
    directory = runtime.parent / 'backups' / 'autot-private-synthetic-marker'
    directory.mkdir()
    assert ops.main(['list-backups']) != 0
    assert json.loads(capsys.readouterr().out) == [{'verification': 'invalid'}]


def test_real_preflight_cli_is_diagnostic_only(runtime):
    import subprocess
    import sys
    before = records(runtime)
    for command, code in [('server-preflight', 0), ('validate', 1)]:
        child = subprocess.run([sys.executable, '-m', 'autot.ops', command],
                               text=True, capture_output=True, timeout=20)
        assert child.returncode == code
        result = json.loads(child.stdout)
        assert result['passed'] and not result['activation_authorized']
        assert not result['broker_execution_allowed']
    assert records(runtime) == before
