from contextlib import closing
import json
import sqlite3
import pytest

from autot import deployment as dep
from autot.application.server_preflight import preflight
from autot.paper_trade.locking import database_lock
from autot.runtime_inventory import DATABASES
from tests.test_backup import stores


@pytest.fixture
def runtime(stores, monkeypatch):
    root = stores.resolve()
    (root.parent / 'backups').mkdir()
    monkeypatch.setenv('AUTOT_DATA_DIR', str(root))
    monkeypatch.setenv('AUTOT_BACKUP_DIR', str(root.parent / 'backups'))
    monkeypatch.setenv(dep.PROFILE, dep.SERVER)
    return root


def records(root):
    return {p.relative_to(root): p.read_bytes() for p in root.rglob('*')
            if p.is_file() and not p.name.endswith(('-shm', '-wal'))}


def test_zero_trades_no_changes(runtime):
    before = records(runtime)
    for _ in range(2):
        result = preflight()
        assert result['passed'], result['checks'][-1]
        assert not result['activation_authorized']
    assert records(runtime) == before


@pytest.mark.parametrize('name', DATABASES)
def test_missing(runtime, name):
    path = runtime / name
    path.unlink()
    assert not preflight()['passed']
    assert not path.exists()


@pytest.mark.parametrize('case', ['empty', 'corrupt', 'version', 'schema', 'hardlink', 'symlink',
                                  'unknown', 'optional', 'identity', 'settings', 'permissions'])
def test_bad_runtime(runtime, case):
    path = runtime / 'settings/settings.sqlite3'
    if case in ('empty', 'corrupt'):
        path.write_bytes(b'' if case == 'empty' else b'invalid')
    elif case == 'hardlink':
        (runtime.parent / 'alias').hardlink_to(path)
    elif case == 'symlink':
        (runtime / 'alias').symlink_to(runtime.parent)
    elif case == 'unknown':
        (runtime / 'unexpected.bin').write_bytes(path.read_bytes())
    elif case == 'optional':
        (runtime / 'sector_context').mkdir()
        (runtime / 'sector_context/assessments.sqlite3').touch()
    elif case == 'identity':
        (runtime / 'runtime_identity.json').write_text('{}')
    elif case == 'permissions':
        path.chmod(0o400)
    else:
        with closing(sqlite3.connect(path)) as db, db:
            db.execute({'schema': 'DROP TABLE changes', 'version': 'PRAGMA user_version=99',
                        'settings': "INSERT INTO revisions VALUES (2,'sensitive-marker','invalid')"}[case])
    result = preflight()
    assert not result['passed']
    assert result['checks'][-1]['guidance']
    assert 'sensitive-marker' not in json.dumps(result)


def test_committed_wal_and_interrupted(runtime):
    path = runtime / 'scanner/scans.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA wal_autocheckpoint=0')
        db.execute('INSERT INTO scan_runs VALUES (?,?,NULL)', ('fixture', '{"status":"RUNNING"}'))
        db.commit()
        assert (path.parent / 'scans.sqlite3-wal').stat().st_size > 0
        result = preflight()
        assert result['passed'] and any(x['id'] == 'interrupted' for x in result['checks'])
        assert db.execute('SELECT payload FROM scan_runs').fetchone()[0] == '{"status":"RUNNING"}'


def test_conflict(runtime):
    with database_lock(runtime / 'paper_trading/ledger.sqlite3', 'monitor'):
        assert preflight()['checks'][-1]['id'] == 'ownership'
        assert not preflight()['passed']
    assert preflight()['passed']


def test_unexpected_exception(runtime, monkeypatch):
    def fail(*args):
        raise RuntimeError('private-secret')
    monkeypatch.setattr('autot.application.server_preflight.inventory', fail)
    result = preflight()
    assert not result['passed'] and 'private-secret' not in json.dumps(result)


@pytest.mark.parametrize('case', ['no_schema', 'alias_parent', 'orphan_wal', 'missing_history',
                                  'invalid_marker', 'wrong_index', 'invalid_profile'])
def test_uninitialized_and_lost_evidence(runtime, case):
    path = runtime / 'paper_trading/ledger.sqlite3'
    if case == 'no_schema':
        path.unlink()
        with closing(sqlite3.connect(path)) as db:
            db.execute('VACUUM')
    elif case == 'alias_parent':
        target = runtime.parent / 'paper-outside'
        path.parent.rename(target)
        path.parent.symlink_to(target)
    elif case == 'orphan_wal':
        (runtime / 'sector_context').mkdir()
        (runtime / 'sector_context/assessments.sqlite3-wal').touch()
    elif case in ('missing_history', 'invalid_marker'):
        (runtime / 'broker').mkdir()
        name = 'initialized' if case == 'missing_history' else 'recovery'
        (runtime / f'broker/{name}.json').write_text('{"initialized":true}')
    elif case == 'wrong_index':
        with closing(sqlite3.connect(path)) as db:
            db.execute('DROP INDEX trade_intent_unique')
    else:
        with closing(sqlite3.connect(runtime / 'settings/settings.sqlite3')) as db, db:
            db.execute("INSERT INTO profiles VALUES ('profile', 1, '{}')")
    before = records(runtime)
    assert not preflight()['passed']
    assert records(runtime) == before


def test_initialized_account_and_advisory_stores(stores, monkeypatch):
    from autot.broad_market_context.store import BroadMarketStore
    from autot.sector_context.store import SectorStore
    BroadMarketStore()
    SectorStore()
    (stores.parent / 'backups').mkdir()
    with closing(sqlite3.connect(stores / 'paper_trading/ledger.sqlite3')) as db, db:
        db.execute("INSERT INTO accounts VALUES ('USD', '1000')")
    monkeypatch.setenv(dep.PROFILE, dep.SERVER)
    result = preflight()
    assert result['passed'], result['checks'][-1]


def test_wal_only_settings_corruption_is_seen(runtime):
    path = runtime / 'settings/settings.sqlite3'
    with closing(sqlite3.connect(path)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA wal_autocheckpoint=0')
        before = path.read_bytes()
        db.execute("INSERT INTO revisions VALUES (1, '{}', 'invalid')")
        db.commit()
        assert path.read_bytes() == before
        assert not preflight()['passed']
        assert path.read_bytes() == before
