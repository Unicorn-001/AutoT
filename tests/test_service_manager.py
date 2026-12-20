"""Offline lifecycle contracts; never launch trading workers or market providers."""
from contextlib import contextmanager
import copy
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from unittest.mock import Mock

import pytest
from autot import service_manager as sm
from autot.runtime import data_dir
from tests.test_backup import stores


@pytest.fixture(autouse=True)
def isolated_runtime_data(monkeypatch):
    # Resolve the POSIX short temp root before comparing child and parent identities.
    directory = Path(tempfile.mkdtemp(prefix='asm-', dir=Path('/tmp').resolve()))
    root = directory / 'runtime'
    monkeypatch.setenv('AUTOT_DATA_DIR', str(root))
    try:
        yield
    finally:
        require_released_runtime(root)
        shutil.rmtree(directory)


def require_released_runtime(root):
    # A failed stop must leave the original inode and stores available for recovery.
    home = root / '.service-manager'
    if home.is_dir():
        try:
            with sm.exclusive(home / 'manager.lock'), sm.exclusive(home / 'supervisor.lock'):
                pass
        except sm.Refused as error:
            raise RuntimeError(f'Lifecycle still owned. Preserved test runtime {root}') from error


def require_clean_host():
    # A detached supervisor would refuse both launch and shutdown on this host.
    if sm.process_candidates():
        raise sm.Refused('External AutoT service detected before test supervisor launch.')


def finish_supervisor(manager, proc):
    # A direct child may still be binding its socket or completing an earlier stop.
    deadline = time.monotonic() + 15
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            raise TimeoutError(f'Test supervisor still running at {manager.root}')
        if manager.rpc('status') is not None:
            manager.timeout = 5
            with manager.lifecycle():
                manager.stop()
            break
        time.sleep(.05)
    proc.wait(timeout=5)


@pytest.fixture
def manager(stores):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return sm.Manager(sm.resolve_runtime(), port=probe.getsockname()[1], timeout=.05)


@pytest.fixture
def healthy():
    return dict(settings_warning=None, paper=dict(configured=False, health='IDLE', pending=0, open=0,
        held=0, outstanding_reviews=0), scanner=dict(configured=False, health='IDLE', worker_active=False),
        recovery=dict(errors=[], recovery_required=False, locks={}, databases={k: dict(state='OK', interrupted_runs=0)
            for k in ('paper', 'scanner', 'settings', 'market_context', 'real_journal')}))


@pytest.fixture
def quiet(monkeypatch, healthy):
    monkeypatch.setattr(sm, 'report', lambda **kw: copy.deepcopy(healthy))
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [])
    monkeypatch.setattr(sm, 'available', lambda port: False)
    return healthy


def test_short_private_paths(manager):
    assert manager.root.is_absolute() and manager.root == manager.root.resolve()
    assert manager.root.parent.stat().st_mode & 0o777 == 0o700
    assert manager.socket.parent.stat().st_mode & 0o777 == 0o700
    assert len(os.fsencode(manager.socket)) < 104  # Darwin's smaller sun_path


def test_runtime_resolution(manager, stores):
    assert manager.root == stores.resolve()
    assert Path(os.environ['AUTOT_BACKUP_DIR']).is_absolute()
    assert manager.home.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize('value', ['', 'relative', '/nonexistent-autot-runtime'])
def test_missing_runtime(monkeypatch, value):
    monkeypatch.setenv('AUTOT_DATA_DIR', value)
    with pytest.raises((sm.Refused, FileNotFoundError)):
        sm.resolve_runtime()


def test_uninitialized_runtime(tmp_path, monkeypatch):
    monkeypatch.setenv('AUTOT_DATA_DIR', str(tmp_path))
    with pytest.raises(sm.Refused):
        sm.resolve_runtime()
    assert not list(tmp_path.glob('**/*.sqlite3'))


def test_invalid_runtime(manager):
    (manager.root / 'scanner/scans.sqlite3').write_bytes(b'broken')
    with pytest.raises(sm.Refused):
        sm.require_valid(sm.report())


def test_alias_database(manager):
    p = manager.root / 'scanner/scans.sqlite3'
    target = p.with_suffix('.other')
    p.rename(target)
    p.symlink_to(target)
    with pytest.raises(sm.Refused):
        sm.resolve_runtime()


def test_lifecycle_lock_serializes_processes(manager):
    path = manager.home / 'manager.lock'
    with sm.exclusive(path):
        result = subprocess.run([sys.executable, '-c',
            'from autot.service_manager import exclusive; import sys\nwith exclusive(__import__("pathlib").Path(sys.argv[1])): pass', str(path)],
            capture_output=True)
        assert result.returncode != 0
    with sm.exclusive(path):
        pass


def test_disabled_services_and_successful_start(manager, quiet, monkeypatch):
    child = Mock(pid=123)
    child.poll.return_value = None
    spawn = Mock(return_value=child)
    monkeypatch.setattr(sm.subprocess, 'Popen', spawn)
    monkeypatch.setattr(sm, 'available', lambda port: True)
    monkeypatch.setattr(sm, 'owns_listener', lambda child, port: True)
    monkeypatch.setattr(manager, 'validate', Mock())
    manager.launch()
    assert list(manager.children) == ['dashboard']
    assert spawn.call_count == 1
    command = spawn.call_args.args[0]
    assert '--server.address=127.0.0.1' in command
    assert not any('broker' in x for x in command)


def test_enabled_service_health_required(manager, quiet, monkeypatch):
    quiet['paper'].update(configured=True, health='ATTENTION', pid=123, process_status='ACTIVE')
    child = Mock(pid=123)
    child.poll.return_value = None
    monkeypatch.setattr(sm.subprocess, 'Popen', Mock(return_value=child))
    monkeypatch.setattr(sm, 'available', lambda port: True)
    monkeypatch.setattr(sm, 'owns_listener', lambda child, port: True)
    monkeypatch.setattr(manager, 'validate', Mock())
    with pytest.raises(sm.Refused, match='readiness'):
        manager.launch()
    assert set(manager.children) == {'dashboard', 'paper'}


def test_duplicate_start(manager, monkeypatch):
    monkeypatch.setattr(manager, 'rpc', lambda command: {})
    with pytest.raises(sm.Refused, match='already exists'):
        manager.start()


def test_stale_metadata_never_signalled(manager, quiet, monkeypatch):
    (manager.home / 'ownership.json').write_text(json.dumps({'pid': os.getpid()}))
    monkeypatch.setattr(manager, 'rpc', lambda command: None)
    backup = Mock()
    monkeypatch.setattr(manager, 'backup', backup)
    kill = Mock(side_effect=AssertionError('Must not signal metadata PID'))
    monkeypatch.setattr(os, 'kill', kill)
    manager.stop()
    backup.assert_called_once()
    kill.assert_not_called()


def test_replaced_runtime_identity(manager):
    manager.root_identity = (0, 0)
    with pytest.raises(sm.Refused, match='identity changed'):
        manager.identity()


def test_external_service_refused(manager, quiet, monkeypatch):
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [999])
    with pytest.raises(sm.Refused, match='External'):
        manager.launch()
    with pytest.raises(sm.Refused, match='External'):
        manager.stop_children()


def test_authoritative_lock_refused(manager, quiet):
    quiet['recovery']['locks']['monitor'] = {'held': True}
    with pytest.raises(sm.Refused, match='External'):
        manager.launch()


def test_occupied_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        with pytest.raises(sm.Refused, match='occupied'):
            sm.free_port(sock.getsockname()[1])


def test_partial_start_keeps_children_owned(manager, quiet, monkeypatch):
    child = Mock(pid=123)
    child.poll.return_value = 1
    monkeypatch.setattr(sm.subprocess, 'Popen', Mock(return_value=child))
    monkeypatch.setattr(manager, 'validate', Mock())
    with pytest.raises(sm.Refused, match='Partial startup'):
        manager.launch()
    assert manager.children['dashboard'] is child
    child.terminate.assert_not_called()


@pytest.mark.parametrize('key', ['pending', 'open', 'held', 'outstanding_reviews'])
def test_trade_shutdown_refusal(manager, quiet, key):
    quiet['paper'][key] = 1
    with pytest.raises(sm.Refused, match='trades|reviews'):
        manager.stop_children()


@pytest.mark.parametrize('kind', ['scan', 'update', 'queued', 'recovery', 'detached'])
def test_work_shutdown_refusal(manager, quiet, kind):
    if kind in ('scan', 'update'):
        quiet['recovery']['locks'][kind] = {'held': True}
    elif kind == 'queued':
        quiet['recovery']['databases']['scanner']['interrupted_runs'] = 1
    elif kind == 'recovery':
        quiet['recovery']['recovery_required'] = True
    else:
        quiet['scanner']['worker_active'] = True
    with pytest.raises(sm.Refused):
        manager.stop_children()


def test_graceful_real_child_and_backup_order(manager, quiet, monkeypatch):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    manager.children['dashboard'] = child
    manager.timeout = 3
    def backup():
        assert child.poll() is not None
    monkeypatch.setattr(manager, 'backup', backup)
    try:
        manager.stop_children()
        assert child.returncode is not None
    finally:
        if child.poll() is None:
            child.terminate()
            child.wait()


def test_exited_child_pid_not_signalled(manager, quiet, monkeypatch):
    child = Mock(pid=os.getpid())
    child.poll.return_value = 0
    manager.children['paper'] = child
    monkeypatch.setattr(manager, 'backup', Mock())
    manager.stop_children()
    child.terminate.assert_not_called()


def test_stop_timeout_no_kill_or_backup(manager, quiet, monkeypatch):
    child = Mock(pid=123)
    child.poll.return_value = None
    child.wait.side_effect = subprocess.TimeoutExpired('fixture', .05)
    manager.children['dashboard'] = child
    backup = Mock()
    monkeypatch.setattr(manager, 'backup', backup)
    with pytest.raises(sm.Incomplete, match='timeout'):
        manager.stop_children()
    child.kill.assert_not_called()
    backup.assert_not_called()


def test_verified_backup(manager, monkeypatch):
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [])
    monkeypatch.setattr(sm, 'available', lambda port: False)
    result = manager.backup()
    from autot.backup import verify_backup
    assert verify_backup(result['backup'])['operational_consistency'] == 'quiescent_sqlite'


def test_backup_failure(manager, quiet, monkeypatch):
    monkeypatch.setattr('autot.backup.create_backup', Mock(side_effect=ValueError('SECRET')))
    with pytest.raises(sm.Refused, match='outstanding') as error:
        manager.backup()
    assert 'SECRET' not in str(error.value)
    assert 'SECRET' not in (manager.home / 'manager.log').read_text()


def test_restart_failure_never_starts(manager, monkeypatch):
    monkeypatch.setattr(sm.Manager, 'stop', Mock(side_effect=sm.Refused('backup outstanding')))
    start = Mock()
    monkeypatch.setattr(sm.Manager, 'start', start)
    assert sm.main(['restart']) == 1
    start.assert_not_called()


def test_readonly_status_and_broker_protection(manager, monkeypatch, capsys):
    before = {p: p.read_bytes() for p in manager.root.rglob('*.sqlite3')}
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [])
    manager.status()
    assert {p: p.read_bytes() for p in before} == before
    assert 'Broker execution: BLOCKED' in capsys.readouterr().out


def test_private_files_refuse_symlinks(manager, tmp_path):
    target = tmp_path / 'outside'
    target.write_text('unchanged')
    (manager.home / 'paper.log').symlink_to(target)
    with pytest.raises(OSError):
        manager.event('paper', 'message')
    assert target.read_text() == 'unchanged'


def test_controlled_supervisor_roundtrip(manager, tmp_path, monkeypatch):
    """Real socket, child ownership, HTTP readiness, stop and verified backup together."""
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        manager.port = probe.getsockname()[1]
    manager.timeout = 15
    server = tmp_path / 'http_fixture.py'
    server.write_text('''import http.server, sys
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'ok')
    def log_message(self, *args): pass
http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), Handler).serve_forever()
''')
    supervisor = tmp_path / 'supervisor_fixture.py'
    supervisor.write_text('''import sys
from autot import service_manager as sm
original = sm.subprocess.Popen
def spawn(command, **kwargs):
    if 'streamlit' in command:
        return original([sys.executable, sys.argv[1], sys.argv[2]], **kwargs)
    return original(command, **kwargs)
sm.subprocess.Popen = spawn
sm.Manager(sm.resolve_runtime(), int(sys.argv[2]), timeout=15).serve()
''')
    environment = {**os.environ, 'PYTHONPATH': str(sm.PROJECT_ROOT)}
    require_clean_host()
    child = subprocess.Popen([sys.executable, str(supervisor), str(server), str(manager.port)], env=environment, start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        state = None
        while state is None and time.monotonic() < deadline:
            state = manager.rpc('status')
            if state is None:
                time.sleep(.05)
        assert state and state['failure'] is None, (state, sm.available(manager.port))
        assert state['services']['dashboard']['active']
        assert sm.available(manager.port)
        with pytest.raises(sm.Refused, match='already exists'):
            manager.start()
        other = sm.Manager(manager.root, manager.port + 1)
        with pytest.raises(sm.Refused, match='different checkout'):
            other.rpc('status')
        manager.stop()
        child.wait(timeout=5)
        assert not sm.available(manager.port)
        from autot.backup import list_backups
        assert len(list_backups(verify=True)) == 1
        assert (manager.home / 'supervisor.lock').exists()
    finally:
        finish_supervisor(manager, child)


def test_enabled_services_success(manager, quiet, monkeypatch):
    children = {}
    def spawn(command, **kwargs):
        child = Mock(pid=100 + len(children))
        child.poll.return_value = None
        name = 'paper' if 'autot.paper_monitor' in command else 'scanner' if 'autot.daily_scanner' in command else 'dashboard'
        children[name] = child
        if name != 'dashboard':
            quiet[name].update(health='HEALTHY', pid=child.pid, process_status='ACTIVE')
        return child
    quiet['paper']['configured'] = quiet['scanner']['configured'] = True
    monkeypatch.setattr(sm.subprocess, 'Popen', spawn)
    monkeypatch.setattr(manager, 'validate', Mock())
    monkeypatch.setattr(sm, 'available', lambda port: True)
    monkeypatch.setattr(sm, 'owns_listener', lambda child, port: True)
    manager.launch()
    assert set(children) == {'dashboard', 'paper', 'scanner'}
    assert manager.validate.call_count == 3


def test_backup_never_stops_services(manager, quiet, monkeypatch):
    quiet['recovery']['locks']['scheduler'] = {'held': True}
    stop = Mock()
    monkeypatch.setattr(manager, 'stop_children', stop)
    with pytest.raises(sm.Refused, match='remain active'):
        manager.backup()
    stop.assert_not_called()


def test_restart_success_order_and_configuration(manager, monkeypatch):
    calls = []
    monkeypatch.setattr(sm.Manager, 'stop', lambda self: calls.append(('stop', self.identity())))
    monkeypatch.setattr(sm.Manager, 'start', lambda self: calls.append(('start', self.identity())))
    assert sm.main(['restart', '--port', '8508']) == 0
    assert [c[0] for c in calls] == ['stop', 'start']
    assert calls[0][1] == calls[1][1]


def test_listener_identity_mismatch(monkeypatch):
    child = Mock(pid=123)
    child.poll.return_value = None
    monkeypatch.setattr(sm.subprocess, 'run', lambda *a, **kw: Mock(returncode=0, stdout='p456\nn*:8507\n'))
    assert not sm.owns_listener(child, 8507)


def test_repository_runtime_refused(monkeypatch):
    monkeypatch.setenv('AUTOT_DATA_DIR', str(sm.PROJECT_ROOT / 'data_storage'))
    with pytest.raises(sm.Refused, match='Repository'):
        sm.resolve_runtime()


@pytest.mark.parametrize('admitting_service', ['dashboard', 'scanner'])
def test_trade_during_shutdown_preserves_monitor(manager, admitting_service, monkeypatch):
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [])
    manager.timeout = 10
    admitting = subprocess.Popen([sys.executable, '-c', '''
import signal
from tests.test_prospective_paper import CREATED, Ledger, PaperTradingService, Provider, confirm
service = PaperTradingService(Ledger(), Provider(), clock=lambda: CREATED)
def admit(*args):
    confirm(service)
    raise SystemExit(0)
signal.signal(signal.SIGTERM, admit)
print('ready', flush=True)
signal.pause()
'''], stdout=subprocess.PIPE)
    manager.children[admitting_service] = admitting
    try:
        paper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(40)'])
        manager.children['paper'] = paper
        assert admitting.stdout.readline() == b'ready\n'
        with pytest.raises(sm.Refused, match='trades') as error:
            manager.stop_children()
        assert admitting.returncode == 0
        assert sm.report()['paper']['pending'] == 1
        assert paper.poll() is None
        assert admitting_service in str(error.value) and 'paper' in str(error.value)
        assert not Path(os.environ['AUTOT_BACKUP_DIR']).exists()
    finally:
        for child in manager.children.values():
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)


@pytest.mark.parametrize('evidence', [None, 'SECRET', 'BLOCKED_RESTORED_ENVIRONMENT'])
def test_broker_evidence(manager, quiet, capsys, evidence):
    quiet['backup'] = {}
    quiet['recovery']['broker_recovery'] = evidence
    manager.status()
    out = capsys.readouterr().out
    assert 'Broker execution: ' + (evidence if evidence and evidence.startswith('BLOCKED_') else 'UNKNOWN') in out
    assert 'manager grants no execution authority' in out
    assert 'SECRET' not in out


def test_verification_rejects_corrupt_published_set(manager, monkeypatch):
    from autot import backup
    create = backup.create_backup
    monkeypatch.setattr(sm, 'process_candidates', lambda owned=(): [])

    def corrupt(**kwargs):
        result = create(**kwargs)
        (Path(result['path']) / 'scanner/scans.sqlite3').write_bytes(b'fixture corruption')
        with pytest.raises(backup.BackupError, match='Checksum/size mismatch'):
            backup.verify_backup(result['path'])
        return result

    monkeypatch.setattr(backup, 'create_backup', corrupt)
    with pytest.raises(sm.Refused, match='outstanding'):
        manager.backup()
    assert 'verification failed' in (manager.home / 'manager.log').read_text()


def test_writer_barrier_preserves_paper(manager, quiet):
    paper = Mock(pid=123)
    paper.poll.return_value = None
    manager.children['paper'] = paper
    with sm.runtime_lock():
        with pytest.raises(sm.Refused, match='writer'):
            manager.stop_children()
    paper.terminate.assert_not_called()


def test_delayed_backup_outlives_client(manager, tmp_path, monkeypatch, capsys):
    from autot.backup import repository_lock, list_backups
    # A real supervisor with no workers, blocked by another backup repository user.
    require_clean_host()
    proc = subprocess.Popen([sys.executable, '-c', '''
import sys
from autot import service_manager as sm
manager = sm.Manager(sm.resolve_runtime(), int(sys.argv[1]))
manager.launch = lambda: None
manager.serve()
''', str(manager.port)], start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while manager.rpc('status') is None:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.05)
        with repository_lock(Path(os.environ['AUTOT_BACKUP_DIR'])):
            monkeypatch.setattr(sm, 'RPC_MARGIN', .3)
            monkeypatch.setattr(sm, 'STATUS_WAIT', .2)
            args = ['--port', str(manager.port), '--timeout', '.05']
            assert sm.main(['restart', *args]) == 2
            assert 'Incomplete' in capsys.readouterr().err
            for command in ('start', 'stop', 'restart', 'backup'):
                assert sm.main([command, *args]) == 1
                assert 'owns the lock' in capsys.readouterr().err
            manager.status()
            out = capsys.readouterr().out
            assert 'Supervisor: UNKNOWN' in out and 'ownership unknown' in out
            assert 'Supervisor: absent' not in out
        assert proc.wait(timeout=10) == 0
        assert [r['verification'] for r in list_backups(verify=True)] == ['valid']
        assert manager.rpc('status') is None
        with manager.lifecycle():
            pass
    finally:
        finish_supervisor(manager, proc)


def test_three_independent_shutdown_waits(manager, tmp_path):
    script = tmp_path / 'wait.py'
    script.write_text('''import signal, time
def finish(*args):
    time.sleep(.24)
    raise SystemExit(0)
signal.signal(signal.SIGTERM, finish)
print("ready", flush=True)
signal.pause()
''')
    require_clean_host()
    proc = subprocess.Popen([sys.executable, '-c', '''
import subprocess, sys
from autot import service_manager as sm
manager = sm.Manager(sm.resolve_runtime(), int(sys.argv[1]), timeout=.01)
def launch():
    for name in sm.SERVICES:
        child = subprocess.Popen([sys.executable, sys.argv[2]], stdout=subprocess.PIPE)
        manager.children[name] = child
        assert child.stdout.readline() == b"ready\\n"
manager.launch = launch
manager.serve()
''', str(manager.port), str(script)], start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while manager.rpc('status') is None:
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.05)
        manager.timeout = .6
        start = time.monotonic()
        with manager.lifecycle():
            state = manager.rpc('stop')
        assert time.monotonic() - start > manager.timeout
        assert [row['exit_code'] for row in state['services'].values()] == [0, 0, 0]
        assert proc.wait(timeout=5) == 0
    finally:
        finish_supervisor(manager, proc)


@contextmanager
def running_launcher(manager, tmp_path):
    require_clean_host()
    launcher = sm.PROJECT_ROOT / 'bin/autot-service'
    env = dict(os.environ, AUTOT_DASHBOARD_PORT=str(manager.port), HOME=str(tmp_path))

    def run(command):
        # Let an interrupted client finish handing off the lifecycle lock before teardown.
        with subprocess.Popen([str(launcher), command, '--timeout', '15'], env=env,
                              cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, start_new_session=True) as client:
            try:
                stdout, stderr = client.communicate(timeout=90)
            except BaseException:
                client.communicate()
                raise
            assert client.returncode == 0, stderr
            return stdout

    try:
        run('start')
        yield run
    finally:
        if manager.rpc('status') is not None:
            run('stop')


def test_launcher_streamlit_roundtrip(manager, tmp_path, monkeypatch):
    # Exercise the real launcher and listener with an inert script, never the dashboard.
    require_clean_host()  # Check the original checkout before changing fixture identity.
    checkout = tmp_path / 'fixture-checkout'
    (checkout / 'bin').mkdir(parents=True)
    shutil.copy2(sm.PROJECT_ROOT / 'bin/autot-service', checkout / 'bin')
    for source in (sm.PROJECT_ROOT / 'autot').rglob('*.py'):
        target = checkout / source.relative_to(sm.PROJECT_ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    (checkout / 'venv').symlink_to(sys.prefix, target_is_directory=True)
    (checkout / 'web_app.py').write_text('# Offline listener fixture only\n')
    monkeypatch.setattr(sm, 'PROJECT_ROOT', checkout.resolve())
    from autot.backup import list_backups, verify_backup
    with running_launcher(manager, tmp_path) as run:
        state = manager.rpc('status')
        assert list(state['services']) == ['dashboard']
        assert state['services']['dashboard']['active']
        assert sm.available(manager.port)
        assert 'dashboard: managed active' in run('status')
    assert not sm.available(manager.port)
    records = list_backups(verify=True)
    assert len(records) == 1 and records[0]['verification'] == 'valid'
    manifest = verify_backup(records[0]['path'])
    inventory = {r['path'] for r in manifest['inventory']}
    assert {'.service-manager/ownership.json', '.service-manager/dashboard.log',
            '.service-manager/manager.lock', '.service-manager/supervisor.lock'} <= inventory
    assert not any(row['path'].startswith('.service-manager/') for row in manifest['files'])


@pytest.mark.parametrize('lock', ['manager.lock', 'supervisor.lock'])
def test_cleanup_preserves_owned_runtime(manager, lock):
    with sm.exclusive(manager.home / lock):
        with pytest.raises(RuntimeError, match='Preserved test runtime'):
            require_released_runtime(manager.root)
        assert sm.resolve_runtime() == manager.root
        assert manager.identity()['runtime_device_inode'] == list(manager.root_identity)


def test_launcher_refuses_external_service_before_spawning(manager, tmp_path, monkeypatch):
    monkeypatch.setattr(sm, 'process_candidates', lambda: [999])
    spawn = Mock(side_effect=AssertionError('Unexpected launcher'))
    monkeypatch.setattr(subprocess, 'Popen', spawn)
    with pytest.raises(sm.Refused, match='External'), running_launcher(manager, tmp_path):
        pytest.fail('Unexpected startup')
    spawn.assert_not_called()


@pytest.mark.parametrize('failure', [AssertionError, KeyboardInterrupt])
def test_launcher_unwinds_owned_supervisor(manager, tmp_path, failure):
    with pytest.raises(failure, match='test interrupted'), running_launcher(manager, tmp_path):
        assert manager.rpc('status')['services']['dashboard']['active']
        raise failure('test interrupted')
    assert manager.rpc('status') is None
    assert not sm.available(manager.port)
    with sm.exclusive(manager.home / 'supervisor.lock'):
        pass


def test_unavailable_diagnostics(manager, monkeypatch, capsys):
    monkeypatch.setattr(sm, 'report', Mock(side_effect=ValueError('SECRET')))
    with pytest.raises(sm.Incomplete, match='diagnostics unavailable'):
        manager.status()
    out = capsys.readouterr().out
    assert 'Broker execution: UNKNOWN' in out
    assert 'SECRET' not in out


def test_startup_client_disconnect(manager, tmp_path):
    # The launch descriptor stays locked even after the initiating process closes it.
    release = tmp_path / 'release'
    require_clean_host()
    with manager.lifecycle():
        proc = subprocess.Popen([sys.executable, '-c', '''
import sys, time
from pathlib import Path
from autot import service_manager as sm
manager = sm.Manager(sm.resolve_runtime(), int(sys.argv[1]))
def launch():
    while not Path(sys.argv[3]).exists():
        time.sleep(.02)
manager.launch = launch
manager.serve(int(sys.argv[2]))
''', str(manager.port), str(manager.lifecycle_fd), str(release)], pass_fds=(manager.lifecycle_fd,),
                            start_new_session=True)
    try:
        deadline = time.monotonic() + 10
        while not manager.socket.exists():
            assert proc.poll() is None and time.monotonic() < deadline
            time.sleep(.05)
        with pytest.raises(sm.Refused, match='owns the lock'), manager.lifecycle():
            pytest.fail('startup lock lost')
        release.touch()
        assert manager.rpc('status')['failure'] is None
        with manager.lifecycle():
            manager.stop()
        assert proc.wait(timeout=5) == 0
    finally:
        release.touch()
        finish_supervisor(manager, proc)


def test_late_admission_prevents_completion_despite_valid_backup(manager, monkeypatch):
    from autot import backup
    from tests.test_prospective_paper import CREATED, Ledger, PaperTradingService, Provider, confirm
    create = backup.create_backup

    def admit_then_capture(**kwargs):
        service = PaperTradingService(Ledger(), Provider(), clock=lambda: CREATED)
        confirm(service)
        return create(**kwargs)

    monkeypatch.setattr(backup, 'create_backup', admit_then_capture)
    with pytest.raises(sm.Refused, match='trades'):
        manager.stop_children()
    assert [r['verification'] for r in backup.list_backups(verify=True)] == ['valid']
