"""Real identity guards; isolated files and strict mock transports, no grants."""
from dataclasses import replace
import json
from pathlib import Path
import shutil
import sqlite3
from unittest.mock import Mock

import pytest

from autot import backup
from autot.broker.identity import ExecutionBinding, adopt_legacy, validate_binding, IDENTITY_FILES
from autot.broker.execution_store import ExecutionStore
from autot.broker.etoro.client import Client, Config, BrokerError
from autot.broker.etoro.broker import EtoroDemoBroker, ORDERS
from autot.broker.demo_service import DemoService
from autot.broker.recovery import require_execution_allowed
from autot.runtime_inventory import inventory
from autot.runtime import data_dir
from tests.test_backup import stores
from tests.broker_fixtures import legacy_journal


@pytest.fixture
def adopted(stores):
    journal = legacy_journal()
    with journal.connect() as db:
        db.execute('INSERT INTO executions VALUES (?,?,?,?)', ('intent', 'request', 'paper', '{"broker_status":"UNKNOWN"}'))
        db.execute('INSERT INTO execution_events(intent_key,payload) VALUES (?,?)', ('intent', '{"status":"INTENDED"}'))
    binding = ExecutionBinding.capture()
    result = adopt_legacy(binding, operator='test operator', confirmed=True)
    assert result['execution_authorized'] is False
    return binding


def blocked_client(binding=None):
    session = Mock()
    session.request.side_effect = AssertionError('No network allowed')
    return Client(Config('synthetic-api-key', 'synthetic-user-key'),
                  execution_binding=binding, session=session)


def test_adoption_preserves_history_and_never_grants(adopted):
    record = validate_binding(adopted)
    assert record['state'] == 'ADOPTION_REQUIRED' and record['account_verified'] is False
    store = ExecutionStore()
    assert store.get('intent') == {'broker_status': 'UNKNOWN'}
    with store.connect() as db:
        assert db.execute('SELECT count(*) FROM execution_events').fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError, match='immutable'):
            db.execute('DELETE FROM broker_runtime_identity')
    for name in IDENTITY_FILES:
        assert (adopted.root / name).stat().st_mode & 0o777 == 0o600
    with pytest.raises(BrokerError, match='adoption remains blocked'):
        require_execution_allowed(adopted)


@pytest.mark.parametrize('boundary', ['service_open', 'service_close', 'adapter_open', 'adapter_close', 'direct_open', 'direct_close'])
def test_all_execution_boundaries_block_adopted_runtime(adopted, boundary):
    client = blocked_client(adopted)
    broker = Mock()
    service = DemoService(client=client, broker=broker)
    adapter = EtoroDemoBroker(client)
    actions = {
        'service_open': lambda: service.submit('paper', confirmed=True),
        'service_close': lambda: service.close('intent', confirmed=True),
        'adapter_open': lambda: adapter.submit({}, request_id='r', confirmed=True),
        'adapter_close': lambda: adapter.close_position(1, 2, request_id='r', confirmed=True),
        'direct_open': lambda: client.request('POST', ORDERS, payload={}),
        'direct_close': lambda: client.request('POST', '/api/v1/trading/execution/demo/market-close-orders/positions/1', payload={}),
    }
    with pytest.raises(BrokerError, match='quarantine'):
        actions[boundary]()
    assert not client.session.request.called and not broker.mock_calls


@pytest.mark.parametrize('missing', list(IDENTITY_FILES) + ['broker/executions.sqlite3', 'paper_trading/ledger.sqlite3'])
def test_missing_evidence_denies_without_repair(adopted, missing):
    (adopted.root / missing).unlink()
    client = blocked_client(adopted)
    with pytest.raises(BrokerError):
        client.request('POST', ORDERS)
    assert not (adopted.root / missing).exists()
    assert not client.session.request.called


@pytest.mark.parametrize('content', ['[]', '{', '{"version":1,"version":1}', '{"state":"AUTHORIZED"}'])
def test_malformed_or_forged_identity_denies(adopted, content):
    (adopted.root / IDENTITY_FILES[0]).write_text(content)
    with pytest.raises(BrokerError):
        require_execution_allowed(adopted)


def test_environment_drift_and_restart_deny(adopted, tmp_path, monkeypatch):
    client = blocked_client(adopted)
    other = tmp_path / 'different-root'
    monkeypatch.setenv('AUTOT_DATA_DIR', str(other))
    with pytest.raises(BrokerError):
        client.request('POST', ORDERS)
    with pytest.raises(BrokerError):
        blocked_client().request('POST', ORDERS)
    assert not other.exists()  # denial occurs before opening a new runtime lock
    monkeypatch.setenv('AUTOT_DATA_DIR', str(adopted.root))
    with pytest.raises(BrokerError):
        blocked_client().request('POST', ORDERS)


@pytest.mark.parametrize('version', [1, 2])
def test_restore_marker_deletion_never_unlocks(stores, tmp_path, monkeypatch, version):
    if version == 2:
        legacy_journal()
        adopt_legacy(ExecutionBinding.capture(), operator='test operator', confirmed=True)
    saved = Path(backup.create_backup()['path'])
    if version == 1:
        manifest = json.loads((saved / 'manifest.json').read_text())
        manifest['version'] = 1
        for key in ('inventory', 'broker_recovery', 'operational_consistency'):
            manifest.pop(key)
        (saved / 'manifest.json').write_text(json.dumps(manifest))
        (saved / 'manifest.sha256').unlink()
    restored = tmp_path / 'restored'
    backup.restore_backup(saved, restored)
    (restored / 'broker/recovery.json').unlink()
    monkeypatch.setenv('AUTOT_DATA_DIR', str(restored))
    for name in IDENTITY_FILES:
        # Intact copied evidence has old canonical/file identity. Missing evidence
        # cannot fall back to first-use permission either.
        with pytest.raises(BrokerError):
            blocked_client().request('POST', ORDERS)
        (restored / name).unlink(missing_ok=True)
    with pytest.raises(BrokerError):
        blocked_client().request('POST', ORDERS)
    if version == 1:
        with pytest.raises(BrokerError):
            ExecutionStore()
        assert not (restored / 'broker/executions.sqlite3').exists()


def test_explicit_alternate_path_adoption_uses_root_not_parent_guess(stores):
    custom = stores / 'custom/orders.sqlite3'
    legacy_journal(custom)
    binding = ExecutionBinding.capture(journal=custom)
    adopt_legacy(binding, operator='test operator', confirmed=True)
    assert validate_binding(binding)['journal'] == str(custom)
    assert not (custom.parent / 'initialized.json').exists()
    with pytest.raises(BrokerError):
        blocked_client(binding).request('POST', ORDERS)
    custom.unlink()
    with pytest.raises(BrokerError):
        blocked_client(binding).request('POST', ORDERS)
    with pytest.raises(BrokerError):
        ExecutionStore(custom)
    assert not custom.exists()


@pytest.mark.parametrize('which', ['journal', 'paper', 'root'])
def test_symlink_aliases_deny(adopted, tmp_path, which):
    target = getattr(adopted, which)
    alias = tmp_path / ('alias-' + which)
    alias.symlink_to(target, target_is_directory=which == 'root')
    with pytest.raises(BrokerError):
        require_execution_allowed(replace(adopted, **{which: alias}))
    if which == 'journal':
        with pytest.raises(ValueError, match='canonical'):
            ExecutionStore(alias)


@pytest.mark.parametrize('which', ['journal', 'paper'])
def test_same_path_replacement_invalidates_file_identity(adopted, tmp_path, which):
    path = getattr(adopted, which)
    replacement = tmp_path / 'replacement'
    shutil.copyfile(path, replacement)
    replacement.replace(path)
    with pytest.raises(ValueError, match='replaced'):
        validate_binding(adopted)
    with pytest.raises(BrokerError):
        blocked_client(adopted).request('POST', ORDERS)


def test_restored_paper_paired_with_other_journal_denies(adopted, tmp_path):
    client = blocked_client(adopted)
    other = legacy_journal(tmp_path / 'other/executions.sqlite3')
    service = DemoService(client=client, store=other, paper_path=adopted.paper)
    with pytest.raises(BrokerError, match='mismatched'):
        service.submit('paper', confirmed=True)
    assert not client.session.request.called


def test_account_mode_and_configuration_changes_deny(adopted):
    for changes in ({'account_id': 'different-account'}, {'mode': 'real'}):
        with pytest.raises(BrokerError):
            blocked_client(replace(adopted, **changes)).request('POST', ORDERS)
    client = blocked_client(adopted)
    client.config = Config('different-api-key', 'different-user-key')
    with pytest.raises(BrokerError, match='binding changed'):
        client.request('POST', ORDERS)


def test_legacy_inspection_does_not_silently_adopt(stores):
    journal = legacy_journal()
    before = backup.digest(journal.path)
    ExecutionStore()
    assert backup.digest(journal.path) == before
    assert all(not (stores / name).exists() for name in IDENTITY_FILES)
    assert not (stores / 'broker/initialized.json').exists()
    with pytest.raises(BrokerError):
        blocked_client().request('POST', ORDERS)


def test_adoption_requires_confirmation_and_does_not_create_history(stores):
    binding = ExecutionBinding.capture()
    for kwargs in ({'operator': 'test'}, {'operator': '', 'confirmed': True}, {'operator': 'test', 'confirmed': True}):
        with pytest.raises((ValueError, OSError)):
            adopt_legacy(binding, **kwargs)
    assert not binding.journal.exists()


def test_adoption_preserves_paper_bytes_and_refuses_overwrite(stores):
    legacy_journal()
    binding = ExecutionBinding.capture()
    before = backup.digest(binding.paper)
    adopt_legacy(binding, operator='test operator', confirmed=True)
    assert backup.digest(binding.paper) == before
    with pytest.raises(ValueError, match='already exists'):
        adopt_legacy(binding, operator='test operator', confirmed=True)


@pytest.mark.parametrize('relative', [
    'processed/backtest_results_hidden.sqlite3', 'processed/history/top_shortlist_hidden.csv',
    'cache/critical.sqlite3', 'universe_cache/hidden.json', 'audit_checkpoint_backups/new.sqlite3',
    'config/.env', 'scanner/hidden.log', 'broker/private_credentials.sqlite3',
])
def test_unknown_databases_cannot_hide_in_excluded_categories(stores, relative):
    path = stores / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE history(value)')
    row = next(r for r in inventory() if r['path'] == relative)
    assert row['classification'] == 'unclassified' and row['kind'] == 'sqlite'
    with pytest.raises(backup.BackupError, match='Unclassified database'):
        backup.create_backup()


def test_adoption_cli_and_unknown_account_remain_blocked(stores, capsys):
    from autot.ops import main
    legacy_journal()
    assert main(['adopt-broker-identity', '--operator', 'test operator']) == 1
    assert main(['adopt-broker-identity', '--operator', 'test operator', '--confirm-adoption']) == 0
    assert '"execution_authorized": false' in capsys.readouterr().out
    with pytest.raises(BrokerError):
        blocked_client().request('POST', ORDERS)


def test_adoption_partial_evidence_is_fail_closed(stores, monkeypatch):
    legacy_journal()
    binding = ExecutionBinding.capture()
    real_open = __import__('os').open
    def fail_sidecar(path, flags, *args, **kwargs):
        if str(path).endswith('runtime_identity.json'):
            raise OSError('synthetic publication failure')
        return real_open(path, flags, *args, **kwargs)
    monkeypatch.setattr('autot.broker.identity.os.open', fail_sidecar)
    with pytest.raises(OSError):
        adopt_legacy(binding, operator='test operator', confirmed=True)
    with pytest.raises(BrokerError):
        require_execution_allowed(binding)
    with pytest.raises(ValueError, match='identity must not already exist'):
        adopt_legacy(binding, operator='test operator', confirmed=True)


def test_identity_files_are_in_backup_but_not_rebound_on_restore(adopted, tmp_path):
    path = Path(backup.create_backup()['path'])
    for relative in IDENTITY_FILES:
        assert (path / relative).read_bytes() == (adopted.root / relative).read_bytes()
    destination = tmp_path / 'restore'
    backup.restore_backup(path, destination)
    assert backup.digest(path / 'broker/executions.sqlite3') == backup.digest(destination / 'broker/executions.sqlite3')
    (destination / 'broker/recovery.json').unlink()
    with pytest.raises(BrokerError):
        require_execution_allowed(ExecutionBinding.capture(root=destination))


def test_known_cache_and_archive_databases_still_explicitly_excluded(stores):
    for relative in ('yfinance_cache/cookies.db', 'yfinance_cache/tkr-tz.db',
                     'yfinance_cache/isin-tkr.db', 'audit_checkpoint_backups/ledger-before-paper-audit.sqlite3'):
        path = stores / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path) as db:
            db.execute('CREATE TABLE example(value)')
    saved = Path(backup.create_backup()['path'])
    assert not (saved / 'yfinance_cache').exists()
    assert not (saved / 'audit_checkpoint_backups').exists()
