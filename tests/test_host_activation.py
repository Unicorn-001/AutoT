"""Synthetic, offline ownership rehearsals. Never address a real host journal."""
from contextlib import closing
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from autot import backup, deployment as dep, host_activation as host, server_launch, service_manager
from autot.application.server_preflight import preflight
from autot.broker.etoro.client import BrokerError
from autot.broker.recovery import recovery_state
from autot.paper_trade.locking import database_lock
from tests.test_backup import stores
from tests.test_server_preflight import records, runtime


@pytest.fixture
def site(runtime, monkeypatch):
    def select(number, root):
        journal = runtime.parent / f'host-{number}'
        journal.mkdir(mode=0o700, exist_ok=True)
        machine = runtime.parent / f'machine-{number}'
        machine.write_text(f'{number:032x}')
        monkeypatch.setattr(host, 'JOURNAL', journal)
        monkeypatch.setattr(host, 'MACHINE', machine)
        monkeypatch.setenv('AUTOT_DATA_DIR', str(root))
        monkeypatch.setenv(dep.REQUIRED, '1')
        monkeypatch.setenv(dep.PROFILE, dep.SERVER)
    select(1, runtime)
    monkeypatch.setattr(host, '_WRITES_ENABLED', True)
    return select


def approve(state, **kwargs):
    binding = host._binding(dep.configuration().runtime)
    head = host._history()[1]
    approval = host._hash(['fixture', host._host(), state, binding, head, kwargs.get('target'), kwargs.get('receipt')])
    return host.transition(state, operator='fixture', approval=approval, **kwargs)


def test_disabled_by_default(runtime):
    assert not host._WRITES_ENABLED
    with pytest.raises(dep.Refused):
        host.transition('enrolled', operator='fixture', approval='yes')


def test_revoke_restart_and_local_fallback(runtime, site, monkeypatch):
    assert preflight()['activation_evidence'] == 'missing'
    with pytest.raises(dep.Refused):
        host.transition('enrolled', operator='fixture', approval='yes')
    approve('enrolled')
    before = records(runtime), records(host.JOURNAL)
    report = preflight()
    assert report['passed'] and report['activation_evidence'] == 'enrolled'
    assert not any(report[k] for k in ('activation_authorized', 'execution_authorized', 'broker_execution_allowed'))
    assert server_launch.main() == 1
    with pytest.raises(BrokerError, match='External broker access'):
        dep.require_local_broker()
    assert before == (records(runtime), records(host.JOURNAL))
    approve('revoked')
    for _ in range(2):
        site(1, runtime)
        assert preflight()['activation_evidence'] == 'revoked'
        with pytest.raises(dep.Refused):
            approve('enrolled')
    monkeypatch.delenv(dep.REQUIRED)
    monkeypatch.delenv(dep.PROFILE)
    assert not dep.local() and service_manager.main(['start']) == 1
    assert not preflight()['passed']


@pytest.mark.parametrize('case', ['machine', 'copy', 'file', 'runtime', 'corrupt', 'permissions',
                                  'head', 'alias', 'extra', 'missing_machine'])
def test_inconsistent(runtime, site, case, monkeypatch):
    approve('enrolled')
    journal = host.JOURNAL
    event = journal / '00000000.json'
    if case == 'machine':
        host.MACHINE.write_text('2' * 32)
    elif case == 'missing_machine':
        host.MACHINE.unlink()
    elif case == 'copy':
        monkeypatch.setattr(host, 'JOURNAL', shutil.copytree(journal, journal.parent / 'copy'))
    elif case == 'file':
        shutil.copy2(event, journal / 'copy')
        (journal / 'copy').replace(event)
    elif case == 'runtime':
        site(1, shutil.copytree(runtime, runtime.parent / 'copy'))
    elif case == 'corrupt':
        event.write_text('sensitive-marker')
    elif case == 'permissions':
        journal.chmod(0o755)
    elif case == 'alias':
        (journal.parent / 'alias').hardlink_to(event)
    elif case == 'extra':
        (journal / 'unexpected').touch()
    else:
        stale = (journal / 'HEAD').read_bytes()
        approve('revoked')
        (journal / 'HEAD').write_bytes(stale)
    report = preflight()
    assert report['activation_evidence'] == 'invalid or inconsistent'
    assert 'sensitive-marker' not in json.dumps(report)
    assert not report['execution_authorized']


def test_partial_revocation(runtime, site, monkeypatch):
    approve('enrolled')
    with monkeypatch.context() as patch:
        patch.setattr(Path, 'replace', lambda *a: (_ for _ in ()).throw(OSError()))
        with pytest.raises(OSError):
            approve('revoked')
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    with pytest.raises(ValueError):
        approve('enrolled')


def test_busy_and_interrupted_retirement(runtime, site, monkeypatch):
    approve('enrolled')
    with pytest.raises(dep.Refused):
        approve('retired')
    with database_lock(runtime / 'paper_trading/ledger.sqlite3', 'monitor'):
        with pytest.raises(dep.Refused):
            approve('retired', stopped_and_fenced=True)
    with host._locked(dep.configuration(), write=True):
        with pytest.raises(BlockingIOError):
            approve('retired', stopped_and_fenced=True)
    approve('retired', stopped_and_fenced=True)
    monkeypatch.setattr(backup, 'verify_backup', lambda *a: (_ for _ in ()).throw(backup.BackupError()))
    with pytest.raises(backup.BackupError):
        approve('sealed', target=('a' * 64, host.GENESIS), stopped_and_fenced=True)
    assert preflight()['activation_evidence'] == 'retired'
    with pytest.raises(dep.Refused):
        approve('enrolled')


def transfer(site, source, dest, src, dst):
    site(dst, dest)
    target = (host._host(), host._history()[1])
    site(src, source)
    approve('retired', stopped_and_fenced=True)
    event = approve('sealed', stopped_and_fenced=True, target=target)
    receipt = event['transfer']
    path = next(p for p in backup.backup_directory().glob('autot-*')
                if backup.digest(p / 'manifest.json') == receipt['manifest'])
    assert not (path / dep.FENCE).exists()
    assert not any(p.name in ('HEAD', '00000000.json') for p in path.rglob('*'))
    assert 'fixture' not in (path / 'manifest.json').read_text()
    with pytest.raises(dep.Refused):
        approve('enrolled')
    assert preflight()['activation_evidence'] == 'sealed'
    backup.restore_backup(path, dest)
    site(dst, dest)
    report = preflight()
    assert report['passed'], report['checks'][-1]
    assert report['migration'] == 'restored inactive'
    assert recovery_state(dest) == 'BLOCKED_RESTORED_ENVIRONMENT'
    with pytest.raises(dep.Refused):
        approve('enrolled')
    with pytest.raises(dep.Refused):
        approve('accepted', receipt=receipt, verified_set=path)
    return dict(receipt=receipt, verified_set=path, stopped_and_fenced=True)


@pytest.mark.parametrize('writes', [False, True])
def test_supervised_return_to_fresh_directory(runtime, site, writes):
    approve('enrolled')
    dest, rollback = runtime.parent / 'dest', runtime.parent / 'return'
    handover = transfer(site, runtime, dest, 1, 2)
    approve('accepted', **handover)
    assert preflight()['activation_evidence'] == 'accepted'
    with pytest.raises(dep.Refused):
        approve('accepted', **handover)
    if writes:
        with closing(sqlite3.connect(dest / 'paper_trading/ledger.sqlite3')) as db, db:
            db.execute("INSERT INTO accounts VALUES ('USD', '1000')")
    reverse = transfer(site, dest, rollback, 2, 1)
    approve('accepted', **reverse)
    assert preflight()['migration'] == 'handover recorded'
    with closing(backup.readonly(rollback / 'paper_trading/ledger.sqlite3')) as db:
        assert db.execute('SELECT * FROM accounts').fetchall() == ([('USD', '1000')] if writes else [])
    site(1, runtime)
    assert preflight()['activation_evidence'] == 'invalid or inconsistent'
    with pytest.raises(dep.Refused):
        approve('enrolled')


@pytest.mark.parametrize('case', ['target', 'backup', 'stale', 'wal'])
def test_reject_bad_handover(runtime, site, case):
    approve('enrolled')
    dest = runtime.parent / 'dest'
    handover = transfer(site, runtime, dest, 1, 2)
    with closing(sqlite3.connect(dest / 'paper_trading/ledger.sqlite3')) as db:
        if case == 'target':
            handover['receipt']['to'] = 'f' * 64
        elif case == 'stale':
            handover['receipt']['target_head'] = 'f' * 64
        elif case == 'backup':
            (handover['verified_set'] / 'manifest.sha256').write_text('broken')
        else:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute("INSERT INTO accounts VALUES ('USD', '1000')")
            db.commit()
        with pytest.raises(ValueError):
            approve('accepted', **handover)
        assert preflight()['migration'] == 'restored inactive'


@pytest.mark.parametrize('profile,required', [(None, None), ('local', None), (None, '1'),
                                              (dep.SERVER, '0'), (dep.SERVER, None), (dep.SERVER, '1')])
def test_managed_launch(runtime, monkeypatch, profile, required):
    for key, value in [(dep.PROFILE, profile), (dep.REQUIRED, required)]:
        if value is None:
            monkeypatch.delenv(key, raising=False)
        else:
            monkeypatch.setenv(key, value)
    before = records(runtime)
    assert server_launch.main() == 1
    assert records(runtime) == before
    units = list((dep.PROJECT_ROOT / 'ops/systemd').glob('*.service'))
    assert len(units) == 4
    for unit in units:
        assert [s for s in unit.read_text().splitlines() if s.startswith('Exec')] == [
            'ExecStart=/opt/autot/venv/bin/python -m autot.server_launch']


def test_fresh_process_revocation_and_marker_loss(runtime, site, monkeypatch):
    approve('enrolled')
    approve('revoked')
    child = """
import json, sys
from pathlib import Path
from autot import host_activation as host
from autot.application.server_preflight import preflight
host.JOURNAL, host.MACHINE = map(Path, sys.argv[1:])
print(json.dumps(preflight()))
"""
    result = subprocess.run([sys.executable, '-c', child, str(host.JOURNAL), str(host.MACHINE)],
                            capture_output=True, text=True, timeout=20, check=True)
    assert json.loads(result.stdout)['activation_evidence'] == 'revoked'
    monkeypatch.delenv(dep.PROFILE)
    monkeypatch.delenv(dep.REQUIRED)
    for module in ('autot.server_launch', 'autot.daily_scanner', 'autot.paper_monitor'):
        result = subprocess.run([sys.executable, '-m', module, '--status'], text=True, capture_output=True, timeout=20)
        assert result.returncode == 1 and not json.loads(result.stdout)['execution_authorized']


def test_approval_is_bound_to_runtime_and_event(runtime, site):
    approval = host._hash(['fixture', host._host(), 'enrolled', host._binding(runtime), host.GENESIS, None, None])
    ledger = runtime / 'paper_trading/ledger.sqlite3'
    shutil.copy2(ledger, runtime / 'replacement')
    (runtime / 'replacement').replace(ledger)
    with pytest.raises(dep.Refused):
        host.transition('enrolled', operator='fixture', approval=approval)
    assert not dep.fenced()
    approve('enrolled')
    with pytest.raises(dep.Refused):
        host.transition('revoked', operator='fixture', approval=approval)


def test_interrupted_work_cannot_be_retired(runtime, site):
    approve('enrolled')
    with closing(sqlite3.connect(runtime / 'scanner/scans.sqlite3')) as db, db:
        db.execute('INSERT INTO scan_runs VALUES (?,?,NULL)', ('fixture', '{"status":"RUNNING"}'))
    with pytest.raises(service_manager.Refused):
        approve('retired', stopped_and_fenced=True)
    assert preflight()['activation_evidence'] == 'enrolled'


def test_server_restore_protects_journal_and_quarantine(runtime, site, monkeypatch):
    path = backup.create_backup(quiescent=True)['path']
    monkeypatch.setattr(dep, 'OWNERSHIP', host.JOURNAL)
    with pytest.raises(backup.BackupError):
        backup.restore_backup(path, host.JOURNAL / 'copy')
    dest = runtime.parent / 'dest'
    backup.restore_backup(path, dest)
    site(2, dest)
    marker = dest / host.RECOVERY
    assert preflight()['migration'] == 'restored inactive'
    marker.write_text(json.dumps({**json.loads(marker.read_text()), 'status': 'ALLOWED'}))
    assert not preflight()['passed']
    assert recovery_state(dest) == 'BLOCKED_RESTORED_ENVIRONMENT'
    monkeypatch.delenv(dep.PROFILE)
    monkeypatch.delenv(dep.REQUIRED)
    assert not dep.local()


def test_control_centre_retirement_is_read_only(runtime, site):
    from streamlit.testing.v1 import AppTest
    approve('enrolled')
    approve('retired', stopped_and_fenced=True)
    before = records(runtime), records(host.JOURNAL)
    app = AppTest.from_file(str(dep.PROJECT_ROOT / 'web_app.py')).run()
    assert not app.exception
    text = ' '.join(i.value for i in app.text)
    assert 'source retired' in text and 'Server execution blocked' in text
    assert 'fixture' not in text and str(host.JOURNAL) not in text
    assert before == (records(runtime), records(host.JOURNAL))
