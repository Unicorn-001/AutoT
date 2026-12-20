"""No live worker, listener, provider or supervisor is needed for admission tests."""
import json
from unittest.mock import Mock

import pytest

from autot import daily_scanner, deployment, notifications, ops, paper_monitor, service_manager
from autot.application.server_preflight import preflight
from tests.test_backup import stores
from tests.test_server_preflight import runtime, records


@pytest.fixture
def forbidden(monkeypatch):
    spy = Mock(side_effect=AssertionError('No operational effects allowed'))
    for target in ('requests.Session.request', 'subprocess.Popen', 'autot.runtime.initialize_runtime',
                   'autot.daily_scanner.ScanStore', 'autot.paper_monitor.Ledger',
                   'autot.notifications.process', 'autot.service_manager.Manager',
                   'autot.application.scanner_service.run_scan'):
        monkeypatch.setattr(target, spy)
    yield spy
    spy.assert_not_called()


@pytest.mark.parametrize('entry,args', [
    (daily_scanner.main, []), (daily_scanner.main, ['--once']),
    (daily_scanner.main, ['--job', 'fixture']), (paper_monitor.main, []),
    (paper_monitor.main, ['--once']), (notifications.main, []),
    (notifications.main, ['--once']), (service_manager.main, ['start']),
    (ops.main, ['validate']), (ops.main, ['backup']), (ops.main, ['adopt-broker-identity']),
])
@pytest.mark.parametrize('valid', [True, False])
def test_closed_even_after_success(runtime, forbidden, entry, args, valid, monkeypatch, capsys):
    before = records(runtime)
    if not valid:
        monkeypatch.setenv(deployment.REQUIRED, '1')
        monkeypatch.delenv(deployment.PROFILE)
    assert entry(args) != 0
    report = json.loads(capsys.readouterr().out)
    assert report['passed'] is valid
    assert report['activation_authorized'] is False
    assert records(runtime) == before


def test_read_only_commands(runtime, forbidden, capsys):
    for main, args in [(ops.main, ['server-preflight']), (ops.main, ['check']),
                       (paper_monitor.main, ['--status']), (daily_scanner.main, ['--status'])]:
        assert main(args) == 0
        assert json.loads(capsys.readouterr().out)['passed']
    (runtime / 'settings/settings.sqlite3').unlink()
    assert ops.main(['server-preflight']) != 0
    assert not json.loads(capsys.readouterr().out)['passed']


def test_preflight_never_uses_local_default(capsys):
    assert ops.main(['server-preflight']) != 0
    assert json.loads(capsys.readouterr().out)['profile'] == 'local'


def test_direct_worker_paths(runtime, forbidden):
    assert preflight()['passed']
    for operation in (lambda: daily_scanner.launch({}), daily_scanner.DailyScanner,
                      lambda: daily_scanner.execute_scan({}, {}, None),
                      lambda: notifications.deliver(None), lambda: paper_monitor.PaperMonitor(None).run()):
        with pytest.raises(deployment.Refused):
            operation()


def test_offline_recovery_remains_separate(stores, monkeypatch, capsys):
    from autot import backup
    path = backup.create_backup()['path']
    monkeypatch.setenv(deployment.PROFILE, deployment.SERVER)
    (stores / 'scanner/scans.sqlite3').unlink()
    assert not preflight()['passed']
    destination = stores.parent / 'separate'
    assert ops.main(['verify-backup', path]) == 0
    capsys.readouterr()
    assert ops.main(['restore', path, '--destination', str(destination)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert not report['services_started'] and report['broker_execution'] == 'BLOCKED'
    assert (destination / 'broker/recovery.json').is_file()
    assert not (stores / 'scanner/scans.sqlite3').exists()
    monkeypatch.setenv('AUTOT_DATA_DIR', str(destination))
    assert ops.main(['validate']) != 0
