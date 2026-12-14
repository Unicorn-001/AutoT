"""Synthetic stores only; all broker transports fail the test if contacted."""
from contextlib import closing
import errno
import json
from pathlib import Path
import sqlite3
from unittest.mock import Mock

import pytest

from autot import backup
from autot.broker.execution_store import ExecutionStore
from autot.broker.recovery import require_execution_allowed, recovery_state
from autot.broker.etoro.client import BrokerError, Client, Config
from autot.broker.etoro.broker import EtoroDemoBroker
from autot.broker.demo_service import DemoService
from autot.runtime_inventory import inventory, BROKER, FILES
from autot.runtime_coordination import runtime_lock
from autot.paper_trade.locking import database_lock
from tests.test_backup import stores
from tests.broker_fixtures import legacy_journal


def rewrite(path, manifest):
    (path / 'manifest.json').write_text(json.dumps(manifest))
    (path / 'manifest.sha256').write_text(backup.digest(path / 'manifest.json'))


def saved():
    return Path(backup.create_backup()['path'])


def test_inventory_explicit_missing_and_unknown(stores):
    (stores / 'notes.json').write_text('{}')
    (stores / '.env').write_text('SECRET=synthetic')
    rows = {r['path']: r for r in inventory()}
    assert set(backup.DATABASES) | set(backup.OPTIONAL_DATABASES) | FILES <= set(rows)
    assert rows[BROKER]['state'] == 'not_initialized_or_unknown'
    assert rows['notes.json']['classification'] == 'unclassified'
    assert rows['.env']['classification'] == 'credentials'
    path = saved()
    assert not (path / 'notes.json').exists() and not (path / '.env').exists()
    assert not backup.verify_backup(path)['broker_recovery']['history_included']


@pytest.mark.parametrize('name', ['surprise.db', 'surprise.sqlite3', 'unusual.binary'])
def test_unknown_database_blocks_backup(stores, name):
    with sqlite3.connect(stores / name) as db:
        db.execute('CREATE TABLE evidence(value)')
    with pytest.raises(backup.BackupError, match='Unclassified database'):
        saved()
    assert backup.list_backups() == []


def test_broker_snapshot_all_records_and_restore_quarantine(stores, tmp_path, monkeypatch):
    store = legacy_journal()
    payload = dict(request_id='request', broker_order_id=52, position_ids=[73], broker_status='UNKNOWN',
                   close_status='UNKNOWN', confirmation=True, reconciled_at='old', authorization='old')
    # Use real audit-shaped JSON; no credentials stored in these synthetic records.
    payload.pop('authorization')
    with store.connect() as db:
        db.execute('INSERT INTO executions VALUES (?,?,?,?)', ('intent', 'request', 'paper', json.dumps(payload)))
        db.execute('INSERT INTO execution_events(intent_key,payload) VALUES (?,?)', ('intent', '{"status":"INTENDED"}'))
    path = saved()
    assert backup.verify_backup(path)['broker_recovery']['history_included']
    destination = tmp_path / 'restore'
    monkeypatch.setattr('requests.Session.request', Mock(side_effect=AssertionError('No network')))
    backup.restore_backup(path, destination)
    assert backup.digest(path / BROKER) == backup.digest(destination / BROKER)
    with closing(backup.readonly(destination / BROKER, immutable=True)) as db:
        assert json.loads(db.execute('SELECT payload FROM executions').fetchone()[0]) == payload
        assert db.execute('SELECT count(*) FROM execution_events').fetchone()[0] == 1
    monkeypatch.setenv('AUTOT_DATA_DIR', str(destination))
    assert recovery_state() == 'BLOCKED_RESTORED_ENVIRONMENT'
    client = Client(Config('synthetic-api-key', 'synthetic-user-key'))
    service = DemoService(client=client)
    for action in (lambda: service.submit('paper', confirmed=True), lambda: service.close('intent', confirmed=True),
                   lambda: EtoroDemoBroker(client).submit({}, request_id='x', confirmed=True),
                   lambda: EtoroDemoBroker(client).close_position(73, 1, request_id='x', confirmed=True),
                   lambda: client.request('POST', '/api/v2/trading/execution/demo/orders')):
        with pytest.raises(BrokerError, match='quarantine'):
            action()
    assert client.session.request.call_count == 0


def test_missing_initialized_broker_never_recreated(stores):
    store = legacy_journal()
    (store.path.parent / 'initialized.json').write_text('{"initialized":true}')
    store.path.unlink()
    assert next(r for r in inventory() if r['path'] == BROKER)['state'] == 'unexpected_loss'
    with pytest.raises(backup.BackupError, match='previously initialized'):
        saved()
    with pytest.raises(BrokerError):
        ExecutionStore()
    with pytest.raises((BrokerError, sqlite3.OperationalError)):
        with store.connect():
            pass
    assert not store.path.exists()


def test_v1_restore_missing_broker_and_rebackup_stays_blocked(stores, tmp_path, monkeypatch):
    path = saved()
    manifest = backup.read_manifest(path)
    manifest['version'] = 1
    for key in ('inventory', 'broker_recovery', 'operational_consistency', 'optional_databases'):
        manifest.pop(key)
    (path / 'manifest.sha256').unlink()
    (path / 'manifest.json').write_text(json.dumps(manifest))
    assert backup.verify_backup(path)['version'] == 1
    destination = tmp_path / 'v1-restored'
    backup.restore_backup(path, destination)
    monkeypatch.setenv('AUTOT_DATA_DIR', str(destination))
    with pytest.raises(BrokerError):
        ExecutionStore()
    assert not (destination / BROKER).exists()
    with pytest.raises(BrokerError):
        require_execution_allowed()


@pytest.mark.parametrize('change', ['version', 'inventory', 'optional', 'state', 'timestamp', 'kind', 'duplicate', 'traversal'])
def test_v2_manifest_validation_even_with_recomputed_checksum(stores, change):
    path = saved()
    manifest = backup.read_manifest(path)
    if change == 'version': manifest['version'] = 999
    elif change == 'inventory': manifest['inventory'].pop()
    elif change == 'optional': manifest['optional_databases'] = [BROKER]
    elif change == 'state': manifest['inventory'][0]['included'] = 'yes'
    elif change == 'timestamp': manifest['completed_at'] = '1999-01-01T00:00:00+00:00'
    elif change == 'kind': manifest['files'][0]['kind'] = 'file'
    elif change == 'duplicate': manifest['files'].append(manifest['files'][0])
    elif change == 'traversal': manifest['files'][0]['path'] = '../outside'
    rewrite(path, manifest)
    with pytest.raises(backup.BackupError):
        backup.verify_backup(path)


@pytest.mark.parametrize('failure', [InterruptedError(), OSError(errno.ENOSPC, 'disk full'), PermissionError('denied')])
def test_interrupted_backup_never_published(stores, monkeypatch, failure):
    monkeypatch.setattr(backup, 'fsync_tree', Mock(side_effect=failure))
    with pytest.raises(type(failure)):
        saved()
    assert backup.list_backups() == []
    assert not list(backup.backup_directory().glob('.partial-*'))


def test_failed_restore_and_symlink_parent(stores, tmp_path, monkeypatch):
    path = saved()
    parent = tmp_path / 'alias'
    parent.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(backup.BackupError, match='symlink'):
        backup.restore_backup(path, parent / 'restore')
    monkeypatch.setattr(backup, 'fsync_tree', Mock(side_effect=OSError('disk full')))
    with pytest.raises(OSError):
        backup.restore_backup(path, tmp_path / 'restore')
    assert not (tmp_path / 'restore').exists()


def test_quiescent_classification_and_writer_exclusion(stores, monkeypatch):
    real_metadata = backup.sqlite_metadata
    attempted = []
    def metadata(path, relative, **kwargs):
        if str(path).startswith(str(backup.backup_directory())):
            with closing(sqlite3.connect(stores / relative, timeout=0)) as writer:
                with pytest.raises(sqlite3.OperationalError, match='locked'):
                    writer.execute('BEGIN IMMEDIATE')
            attempted.append(relative)
        return real_metadata(path, relative, **kwargs)
    monkeypatch.setattr(backup, 'sqlite_metadata', metadata)
    result = backup.create_backup(quiescent=True)
    assert result['manifest']['operational_consistency'] == 'quiescent_sqlite'
    assert set(attempted) == set(backup.DATABASES)


def test_quiescent_refuses_active_services_and_uncoordinated_files(stores):
    with database_lock(stores / 'scanner/scans.sqlite3', 'scheduler'):
        with pytest.raises(backup.BackupError, match='Quiescent'):
            backup.create_backup(quiescent=True)
    with runtime_lock():
        with pytest.raises(backup.BackupError, match='Quiescent'):
            backup.create_backup(quiescent=True)
    extra = stores / 'processed/paper_portfolio_state.json'
    extra.parent.mkdir()
    extra.write_text('{}')
    with pytest.raises(backup.BackupError, match='legacy'):
        backup.create_backup(quiescent=True)


@pytest.mark.parametrize('secret', ['{"api_key":"synthetic"}', '-----BEGIN PRIVATE KEY-----', 'configured-secret-value'])
def test_credential_scan_aborts_without_mutating_source(stores, monkeypatch, secret):
    monkeypatch.setenv('ETORO_API_KEY', 'configured-secret-value')
    extra = stores / 'processed/paper_portfolio_state.json'
    extra.parent.mkdir()
    extra.write_text(json.dumps({'note': secret}) if not secret.startswith('{') else secret)
    original = extra.read_bytes()
    with pytest.raises(backup.BackupError, match='credentials') as error:
        saved()
    assert 'configured-secret-value' not in str(error.value)
    assert extra.read_bytes() == original
    assert backup.list_backups() == []


def test_unknown_file_in_legacy_allowed_folder_not_copied(stores):
    extra = stores / 'config/private_settings.json'
    extra.parent.mkdir()
    extra.write_text('{"password":"synthetic"}')
    path = saved()
    assert not (path / extra.relative_to(stores)).exists()
    row = next(r for r in backup.verify_backup(path)['inventory'] if r['path'] == 'config/private_settings.json')
    assert row['classification'] == 'unclassified' and not row['included']


def test_restore_generation_invalidates_old_recovery_authorization(stores, tmp_path):
    legacy_journal()
    marker = stores / 'broker/recovery.json'
    marker.write_text('{"status":"AUTHORIZED", "recovery_id":"old", "reconciled_at":"2099-01-01"}')
    path = saved()
    destination = tmp_path / 'restore'
    backup.restore_backup(path, destination)
    state = json.loads((destination / 'broker/recovery.json').read_text())
    assert state['status'] == 'BLOCKED' and state['recovery_id'] != 'old'
    with pytest.raises(BrokerError):
        require_execution_allowed(destination)


def test_truncated_journal_not_initialized(stores):
    path = stores / BROKER
    path.parent.mkdir()
    path.touch()
    with pytest.raises(ValueError, match='schema missing'):
        ExecutionStore()
    assert path.stat().st_size == 0


def test_restored_without_broker_history_can_be_backed_up_safely(stores, tmp_path, monkeypatch):
    first = saved()
    destination = tmp_path / 'restored'
    backup.restore_backup(first, destination)
    monkeypatch.setenv('AUTOT_DATA_DIR', str(destination))
    second = saved()
    manifest = backup.verify_backup(second)
    assert manifest['broker_recovery']['missing_state'] == 'restored_without_history'
    assert not manifest['broker_recovery']['history_included']
    with pytest.raises(BrokerError):
        require_execution_allowed()


def test_notification_state_preserved_without_delivery(stores, tmp_path, monkeypatch):
    from autot import notifications
    from autot.paper_trade.ledger import Ledger
    ledger = Ledger()
    with ledger.connection() as db:
        notifications.enqueue(db, 'pending', 'ENTRY_FILLED', {'symbol': 'SYNTHETIC'}, '2026-12-09')
        db.execute("UPDATE notification_outbox SET attempt_count=2, next_attempt_at='2026-12-10'")
        db.execute('UPDATE notification_checkpoint SET event_id=19, run_floor=3')
    monkeypatch.setattr(notifications, 'deliver', Mock(side_effect=AssertionError('No delivery')))
    monkeypatch.setattr(notifications.ConsoleChannel, 'send', Mock(side_effect=AssertionError('No delivery')))
    path = saved()
    destination = tmp_path / 'restore'
    backup.restore_backup(path, destination)
    with closing(backup.readonly(destination / 'paper_trading/ledger.sqlite3', immutable=True)) as db:
        assert db.execute('SELECT delivery_status, attempt_count, next_attempt_at FROM notification_outbox').fetchall() == [('PENDING', 2, '2026-12-10')]
        assert db.execute('SELECT event_id, run_floor FROM notification_checkpoint').fetchall() == [(19, 3)]
    assert not notifications.deliver.called and not notifications.ConsoleChannel.send.called


def test_sqlite_credentials_refuse_backup_without_changing_records(stores):
    store = legacy_journal()
    with store.connect() as db:
        db.execute('INSERT INTO executions VALUES (?,?,?,?)', ('i', 'r', 'p', '{"token":"synthetic-sensitive"}'))
    before = backup.digest(store.path)
    with pytest.raises(backup.BackupError, match='credentials'):
        saved()
    assert backup.digest(store.path) == before


@pytest.mark.parametrize('operation', ['backup', 'restore'])
def test_publication_fsync_failure_rolls_back_destination(stores, tmp_path, monkeypatch, operation):
    source = saved() if operation == 'restore' else None
    monkeypatch.setattr(backup, 'fsync_tree', lambda root: None)
    monkeypatch.setattr(backup.os, 'fsync', Mock(side_effect=OSError('flush failed')))
    with pytest.raises(OSError):
        if operation == 'backup':
            saved()
        else:
            backup.restore_backup(source, tmp_path / 'restore')
    if operation == 'backup':
        assert backup.list_backups() == []
    else:
        assert not (tmp_path / 'restore').exists()


def test_unknown_database_is_reported_by_check(stores):
    from autot.ops import main
    with sqlite3.connect(stores / 'unknown.db') as db:
        db.execute('CREATE TABLE history(value)')
    assert main(['check']) == 1


@pytest.mark.parametrize('field,value', [('size', True), ('size', -1), ('sha256', 'bad'), ('sha256', None)])
def test_malformed_file_metadata_rejected(stores, field, value):
    path = saved()
    manifest = backup.read_manifest(path)
    manifest['files'][0][field] = value
    rewrite(path, manifest)
    with pytest.raises(backup.BackupError):
        backup.verify_backup(path)


def test_duplicate_json_fields_rejected(stores):
    path = saved()
    raw = (path / 'manifest.json').read_text().replace('"version": 2', '"version": 2, "version": 2', 1)
    (path / 'manifest.json').write_text(raw)
    (path / 'manifest.sha256').write_text(backup.digest(path / 'manifest.json'))
    with pytest.raises(backup.BackupError, match='Duplicate manifest field'):
        backup.verify_backup(path)
