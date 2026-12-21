"""Conservative local lifecycle management; no persistent OS service installation."""
import argparse
from contextlib import ExitStack, contextmanager, redirect_stdout, redirect_stderr
from collections import deque
import fcntl
import io
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import time
from urllib.request import ProxyHandler, build_opener
import webbrowser

from autot.deployment import require_operation, startup_status
from autot.runtime import PROJECT_ROOT
from autot.runtime_coordination import runtime_lock

DEFAULT_PORT = 8501
STATUS_WAIT = 2
# Verification and repository contention have no hard upper bound.
RPC_MARGIN = 60
SERVICES = ('dashboard', 'scanner', 'paper')


class Incomplete(RuntimeError):
    """The client cannot confirm the outcome. Never infer supervisor absence."""


class Refused(RuntimeError):
    pass


def resolve_runtime():
    value = os.environ.get('AUTOT_DATA_DIR', '')
    path = Path(value).expanduser()
    if not value or not path.is_absolute():
        raise Refused('Set AUTOT_DATA_DIR to an explicit absolute persistent directory.')
    root = path.resolve()
    if root == (PROJECT_ROOT / 'data_storage').resolve() or not root.is_dir():
        raise Refused('Repository data_storage and non-directory runtimes are refused.')
    from autot.runtime_inventory import DATABASES
    for relative in DATABASES:
        file = root / relative
        if not file.is_file() or file.resolve() != file or file.stat().st_nlink != 1:
            raise Refused('Required runtime stores are missing or aliased; no initialization performed.')
    os.environ['AUTOT_DATA_DIR'] = str(root)
    from autot.backup import backup_directory
    output = backup_directory().resolve()
    if output == root or output.is_relative_to(root) or root.is_relative_to(output):
        raise Refused('Backup repository must be separate from runtime.')
    os.environ['AUTOT_BACKUP_DIR'] = str(output)
    return root


def private_directory(path):
    path.mkdir(mode=0o700, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Refused('Manager directory must be owned by this user with mode 0700.')


def private_file(path):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
        os.close(fd)
        raise Refused('Unsafe manager file permissions or identity.')
    return os.fdopen(fd, 'r+')


@contextmanager
def exclusive(path):
    with private_file(path) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused('Another lifecycle operation or supervisor owns the lock.') from None
        yield handle


def report(*, integrity=True):
    from autot.application.system_health import snapshot
    # Diagnostics may log persisted arbitrary text on failure. Never echo it.
    with redirect_stderr(io.StringIO()):
        return snapshot(integrity=integrity)


def require_valid(r):
    if r['recovery']['errors'] or r.get('settings_warning') or any(r[k].get('unavailable') for k in ('paper', 'scanner')):
        raise Refused('Runtime validation failed; inspect autot.ops check privately.')
    if r['recovery']['recovery_required']:
        raise Refused('Interrupted work requires operator recovery review.')
    if any(r['recovery']['databases'][k]['state'] != 'OK' for k in ('paper', 'scanner', 'settings', 'market_context', 'real_journal')):
        raise Refused('Runtime is not fully initialized.')


def require_quiet_records(r):
    require_valid(r)
    p = r['paper']
    if any(p.get(k) for k in ('pending', 'open', 'held', 'outstanding_reviews')):
        raise Refused('Pending/open/held trades or outstanding reviews prevent safe shutdown/backup.')
    if any(d.get('interrupted_runs') for d in r['recovery']['databases'].values()):
        raise Refused('Queued/running work requires completion or recovery review.')


def require_quiet(r):
    require_quiet_records(r)
    locks = r['recovery']['locks']
    if any(locks.get(k, {}).get('held') for k in ('scan', 'update')) or r['scanner'].get('worker_active'):
        raise Refused('Active scan/update or detached worker prevents safe shutdown/backup.')


def process_candidates(owned=()):
    """Conservatively refuse ambiguous same-user AutoT processes across runtimes."""
    result = subprocess.run(['ps', '-ww', '-axo', 'uid=,pid=,command='], capture_output=True,
                            text=True, check=True, timeout=5)
    if not result.stdout.strip():
        raise Refused('Process inventory unavailable.')
    found = []
    for line in result.stdout.splitlines():
        fields = line.strip().split(None, 2)
        if len(fields) != 3 or not fields[0].isdecimal() or not fields[1].isdecimal():
            raise Refused('Process inventory unavailable.')
        uid, pid, command = fields
        if int(uid) != os.getuid() or int(pid) in owned:
            continue
        if any(marker in command for marker in ('-m autot.paper_monitor', '-m autot.daily_scanner', '-m autot.notifications', 'streamlit run web_app.py', 'streamlit run ' + str(PROJECT_ROOT / 'web_app.py'))):
            found.append(int(pid))
    return found


def available(port):
    try:
        with build_opener(ProxyHandler({})).open(f'http://127.0.0.1:{port}/_stcore/health', timeout=1) as response:
            return response.status == 200 and response.read(16).strip() == b'ok'
    except (OSError, ValueError):
        return False


def free_port(port):
    try:
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(('127.0.0.1', port))
            sock.listen(1)
    except OSError:
        raise Refused('Dashboard port is occupied; no process will be adopted or stopped.') from None


def owns_listener(child, port):
    """macOS lsof ties readiness to the owned child and loopback-only binding."""
    if child.poll() is not None:
        return False
    result = subprocess.run(['lsof', '-nP', '-a', '-p', str(child.pid),
                             '-iTCP:' + str(port), '-sTCP:LISTEN', '-Fn'],
                            capture_output=True, text=True, timeout=5)
    names = [line[1:] for line in result.stdout.splitlines() if line.startswith('n')]
    return (result.returncode == 0 and names == [f'127.0.0.1:{port}']
            and child.poll() is None)


class Manager:
    def __init__(self, root, port=DEFAULT_PORT, timeout=60):
        require_operation()
        self.root, self.port, self.timeout = root, port, timeout
        self.home = root / '.service-manager'
        private_directory(self.home)
        # Sockets are not runtime records: inventory correctly rejects special files.
        # A short private host-local path also respects Darwin's Unix socket limit.
        socket_root = Path('/tmp').resolve() / f'autot-manager-{os.getuid()}'
        private_directory(socket_root)
        socket_home = socket_root / hashlib.sha256(os.fsencode(root)).hexdigest()[:20]
        private_directory(socket_home)
        self.socket = socket_home / 'control.sock'
        self.root_identity = (root.stat().st_dev, root.stat().st_ino)
        self.children = {}
        self.failure = None
        self.lifecycle_fd = None
        self.exits = {}
        self.commit = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=PROJECT_ROOT,
                                     capture_output=True, text=True).stdout.strip()

    def require_current_runtime(self):
        from autot.runtime import data_dir
        require_operation()
        if data_dir().resolve() != self.root:
            raise Refused('Runtime changed during lifecycle operation.')
        self.identity()

    def identity(self):
        if (self.root.stat().st_dev, self.root.stat().st_ino) != self.root_identity:
            raise Refused('Runtime directory identity changed; lifecycle refused.')
        return {'checkout': str(PROJECT_ROOT), 'runtime': str(self.root), 'port': self.port,
                'backup_directory': os.environ['AUTOT_BACKUP_DIR'],
                'runtime_device_inode': list(self.root_identity)}

    def event(self, name, message):
        with private_file(self.home / (name + '.log')) as log:
            log.seek(0, 2)
            log.write(time.strftime('%Y-%m-%dT%H:%M:%S') + ' ' + message + '\n')

    def services(self):
        rows = {}
        for name, child in self.children.items():
            code = child.poll()
            if code is not None and name not in self.exits:
                self.exits[name] = code
                self.event(name, f'{name} exited, code={code}.')
            rows[name] = dict(pid=child.pid, active=code is None, exit_code=code)
        return rows

    def state(self):
        return {**self.identity(), 'commit': self.commit, 'failure': self.failure,
                'services': self.services()}

    @contextmanager
    def lifecycle(self, inherited=None):
        # flock belongs to the open file description. Close only our copy, never
        # LOCK_UN, so either side can outlive the other (including during restart).
        path = self.home / 'manager.lock'
        if inherited is None:
            with exclusive(path) as handle:
                self.require_current_runtime()
                self.lifecycle_fd = handle.fileno()
                try:
                    yield
                finally:
                    self.lifecycle_fd = None
        else:
            if not os.path.samestat(os.fstat(inherited), path.lstat()):
                raise Refused('Lifecycle lock identity mismatch.')
            fcntl.flock(inherited, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.require_current_runtime()
            yield

    def rpc(self, command, *, wait=None):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(STATUS_WAIT)
            try:
                client.connect(str(self.socket))
            except (FileNotFoundError, ConnectionRefusedError):
                return None
            except OSError:
                raise Incomplete('Supervisor connection unavailable. Inspect status.') from None
            try:
                request = {'command': command, 'timeout': self.timeout, **self.identity()}
                payload = (json.dumps(request) + '\n').encode()
                if command == 'stop' and self.lifecycle_fd is not None:
                    # The queued request itself retains a reference until recv_fds.
                    socket.send_fds(client, [payload[:1]], [self.lifecycle_fd])
                    payload = payload[1:]
                client.sendall(payload)
                if command == 'stop':
                    wait = len(SERVICES) * self.timeout + RPC_MARGIN
                client.settimeout(wait if wait is not None else STATUS_WAIT)
                with client.makefile('rb') as stream:
                    result = json.loads(stream.readline(65536))
                if result.get('incomplete'):
                    raise Incomplete(result['incomplete'])
                if result.get('error'):
                    raise Refused(result['error'])
                return result
            except (OSError, ValueError):
                raise Incomplete('Supervisor response unconfirmed. Work may continue. Inspect status and logs.') from None

    def validate(self, service):
        from autot.ops import main
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = main(['validate', '--service', service])
        if code:
            raise Refused('Service validation failed: ' + service)

    def launch(self):
        require_operation()
        r = report()
        require_valid(r)
        if process_candidates() or any(v['held'] for v in r['recovery']['locks'].values()):
            raise Refused('External or ambiguous AutoT service detected; stop it through its original operator.')
        free_port(self.port)
        commands = {'dashboard': [sys.executable, '-m', 'streamlit', 'run', str(PROJECT_ROOT / 'web_app.py'),
                    '--server.address=127.0.0.1', f'--server.port={self.port}', '--server.headless=true',
                    '--browser.gatherUsageStats=false']}
        for name, module in [('paper', 'autot.paper_monitor'), ('scanner', 'autot.daily_scanner')]:
            if r[name]['configured']:
                commands[name] = [sys.executable, '-m', module]
        for name in commands:
            self.validate('web' if name == 'dashboard' else name)
        for name, command in commands.items():
            # Only fixed lifecycle messages are logged. Raw provider output can contain secrets.
            try:
                self.children[name] = subprocess.Popen(command, cwd=PROJECT_ROOT, env=dict(os.environ),
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    start_new_session=True, umask=0o077)
            except OSError:
                raise Refused(f'Partial startup: {name} process creation failed.') from None
            self.event(name, 'Started owned child; awaiting readiness.')
        waiting = list(self.children)
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            for name, row in self.services().items():
                if not row['active']:
                    raise Refused(f"Partial startup: {name} exited, code={row['exit_code']}. Inspect status.")
            r = report()
            waiting = [n for n in self.children if n != 'dashboard' and (
                r[n]['health'] not in {'HEALTHY', 'HEALTHY_WITH_HOLDS', 'IDLE'}
                or r[n].get('pid') != self.children[n].pid or r[n]['process_status'] != 'ACTIVE')]
            try:
                if not available(self.port) or not owns_listener(self.children['dashboard'], self.port):
                    waiting.append('dashboard')
            except (OSError, subprocess.TimeoutExpired):
                raise Refused('Partial startup: dashboard listener verification unavailable.') from None
            if not waiting:
                for name in self.children:
                    self.event(name, 'Readiness confirmed.')
                return
            time.sleep(.25)
        raise Refused('Partial startup: readiness timed out for ' + ', '.join(waiting) + '. Inspect status.')

    def check_shutdown(self):
        self.require_current_runtime()
        owned = [c.pid for c in self.children.values() if c.poll() is None]
        if process_candidates(owned):
            raise Refused('External or detached AutoT process detected; shutdown refused.')
        require_quiet(report())

    def stop_children(self, timeout=None):
        try:
            self.check_shutdown()
            for name in SERVICES:
                child = self.children.get(name)
                if child is None or child.poll() is not None:
                    continue
                if name == 'paper':
                    # Block coordinated ledger admissions through the signal only.
                    # STOPPED heartbeat needs shared access before wait can finish.
                    try:
                        with runtime_lock(exclusive=True, root=self.root):
                            self.check_shutdown()
                            child.terminate()
                    except BlockingIOError:
                        raise Refused('Active runtime writer prevents paper shutdown.') from None
                else:
                    child.terminate()
                self.event(name, f'{name} SIGTERM requested through owned child handle.')
                try:
                    child.wait(timeout=self.timeout if timeout is None else timeout)
                except subprocess.TimeoutExpired:
                    raise Incomplete(f'Shutdown timeout for {name}. No force kill performed.') from None
                self.services()
                if name == 'dashboard':
                    self.check_shutdown()
            self.backup()
        except Exception as error:
            reason = str(error) if isinstance(error, (Refused, Incomplete)) else 'Shutdown operation failed.'
            rows = self.services()
            stopped = ', '.join(f"{k} (code={v['exit_code']})" for k, v in rows.items() if not v['active'])
            active = ', '.join(k for k, v in rows.items() if v['active'])
            self.failure = f"{reason} Stopped: {stopped or 'none'}. Still active: {active or 'none'}."
            self.event('manager', self.failure)
            category = Incomplete if isinstance(error, Incomplete) else Refused
            raise category(self.failure) from None

    def check_backup(self):
        r = report()
        require_quiet(r)
        if process_candidates() or any(v['held'] for v in r['recovery']['locks'].values()):
            raise Refused('Writers/services remain active; backup outstanding.')
        free_port(self.port)

    def backup(self):
        self.require_current_runtime()
        self.check_backup()
        from autot.backup import create_backup, verify_backup
        phase = 'creation'
        try:
            result = create_backup(quiescent=True)
            phase = 'verification'
            manifest = verify_backup(result['path'])
            # verify_backup raises BackupError or returns the verified manifest.
            if (manifest.get('operational_consistency') != 'quiescent_sqlite'
                    or manifest != json.loads(json.dumps(result['manifest']))):
                raise Refused('Unexpected verification result.')
        except Exception:
            self.event('manager', f'Backup {phase} failed. Verified quiescent backup remains outstanding.')
            raise Refused('Verified quiescent backup failed and remains outstanding. Inspect autot.ops backup --quiescent privately.') from None
        # Repository contention can separate the first check from capture by
        # an arbitrary interval. A valid set alone cannot certify quiet shutdown.
        self.event('manager', 'Quiescent backup completed and verified.')
        self.check_backup()
        return {'backup': result['path']}

    def serve(self, launch_fd=None):
        require_operation()
        with exclusive(self.home / 'supervisor.lock'):
            self.require_current_runtime()
            # Only the lifetime lock owner may replace a stale socket (never service locks).
            if self.socket.exists():
                if not stat.S_ISSOCK(self.socket.lstat().st_mode):
                    raise Refused('Unsafe control socket path.')
                self.socket.unlink()
            with private_file(self.home / 'ownership.json') as metadata:
                metadata.seek(0)
                json.dump({**self.identity(), 'commit': self.commit}, metadata)
                metadata.truncate()
                metadata.flush()
                os.fsync(metadata.fileno())
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(str(self.socket))
                os.chmod(self.socket, 0o600)
                server.listen(4)
                try:
                    with ExitStack() as stack:
                        if launch_fd is not None:
                            stack.callback(os.close, launch_fd)
                        with self.lifecycle(launch_fd):
                            self.launch()
                except Refused as error:
                    self.failure = str(error)
                    self.event('manager', self.failure)
                except Exception:
                    self.failure = 'Startup incomplete; inspect configured/actual health. Active children remain supervised.'
                    self.event('manager', self.failure)
                while True:
                    connection, _ = server.accept()
                    done = False
                    with connection, ExitStack() as stack:
                        connection.settimeout(5)
                        try:
                            first, fds, _, _ = socket.recv_fds(connection, 1, 1)
                            for fd in fds:
                                stack.callback(os.close, fd)
                            with connection.makefile('rb') as stream:
                                request = json.loads(first + stream.readline(65536))
                            if any(request.get(k) != v for k, v in self.identity().items()):
                                raise Refused('Supervisor belongs to a different checkout, runtime, port or backup configuration.')
                            if request['command'] == 'stop':
                                timeout = request.get('timeout', self.timeout)
                                if not isinstance(timeout, (float, int)) or not 0 < timeout <= 600:
                                    raise Refused('Invalid shutdown timeout.')
                                stack.enter_context(self.lifecycle(fds[0] if fds else None))
                                self.stop_children(timeout)
                                done = True
                            elif request['command'] != 'status':
                                raise Refused('Unsupported supervisor request.')
                            result = self.state()
                        except Incomplete as error:
                            result = {'incomplete': str(error)}
                        except Refused as error:
                            result = {'error': str(error)}
                        except Exception:
                            result = {'error': 'Operation failed; owned services may remain active. Inspect status.'}
                        try:
                            connection.sendall(json.dumps(result).encode() + b'\n')
                        except OSError:
                            pass
                    if done:
                        return

    def start(self):
        require_operation()
        if self.rpc('status') is not None:
            raise Refused('Supervisor already exists; inspect status or use safe restart.')
        require_valid(report())
        # Check lifetime ownership before spawning; never adopt orphaned processes.
        with exclusive(self.home / 'supervisor.lock'):
            pass
        if self.lifecycle_fd is None:
            with self.lifecycle():
                return self.spawn_supervisor()
        return self.spawn_supervisor()

    def spawn_supervisor(self):
        require_operation()
        supervisor = subprocess.Popen([sys.executable, '-m', 'autot.service_manager', '_supervise',
                          '--launch-fd', str(self.lifecycle_fd),
                          '--port', str(self.port), '--timeout', str(self.timeout)],
                         pass_fds=(self.lifecycle_fd,), cwd=PROJECT_ROOT, env=dict(os.environ), stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, umask=0o077)
        deadline = time.monotonic() + self.timeout + RPC_MARGIN
        while time.monotonic() < deadline:
            if supervisor.poll() is not None:
                raise Refused(f'Supervisor exited during startup, code={supervisor.returncode}.')
            result = self.rpc('status', wait=max(.01, deadline - time.monotonic()))
            if result is not None:
                if result['failure']:
                    active = ', '.join(k for k, v in result['services'].items() if v['active']) or 'none'
                    raise Refused(result['failure'] + ' Remaining managed services: ' + active)
                return result
            time.sleep(.1)
        raise Incomplete('Supervisor readiness unconfirmed. Inspect status before retrying.')

    def stop(self):
        self.require_current_runtime()
        result = self.rpc('stop')
        if result is None:
            with exclusive(self.home / 'supervisor.lock'):
                self.backup()  # Never signal any stored PID, including stale metadata.
        else:
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                try:
                    with exclusive(self.home / 'supervisor.lock'):
                        return
                except Refused:
                    time.sleep(.1)
            raise Incomplete('Supervisor exit unconfirmed. Restart refused.')

    def status(self):
        uncertain = False
        try:
            state = self.rpc('status')
        except Incomplete:
            uncertain, state = True, None
        if state is None and not uncertain:
            # A new supervisor may still be starting, or a local backup running.
            try:
                with (self.home / 'manager.lock').open('r') as handle:
                    fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except FileNotFoundError:
                pass
            except OSError:
                uncertain = True
        print(f'Runtime: {self.root}\nCheckout: {PROJECT_ROOT}\nCommit: {self.commit}')
        print(f'Dashboard: http://127.0.0.1:{self.port} — {"available" if available(self.port) else "unavailable"}')
        if uncertain:
            print('Supervisor: UNKNOWN (busy or unreachable). Lifecycle outcome unconfirmed.')
        else:
            print('Supervisor: ' + ('managed' if state else 'absent; stale metadata is never ownership'))
        if state and state['failure']:
            print(state['failure'])
        services = state['services'] if state else {}
        try:
            r = report(integrity=False)
        except Exception:
            r = None
        for name in SERVICES:
            row = services.get(name, {})
            actual = 'managed active' if row.get('active') else 'not managed active'
            if uncertain:
                actual = 'ownership unknown'
            elif row.get('exit_code') is not None:
                actual = f"exited, code={row['exit_code']}"
            if r and name != 'dashboard':
                actual += f"; configured={r[name]['configured']}; health={r[name]['health']}"
            print(name + ': ' + actual)
        evidence = r['recovery'].get('broker_recovery') if r else None
        if evidence not in ('BLOCKED_RESTORED_ENVIRONMENT', 'BLOCKED_MISSING_HISTORY',
                            'BLOCKED_UNVERIFIED_IDENTITY', 'BLOCKED_ADOPTION_REQUIRED'):
            evidence = 'UNKNOWN'
        print('Broker execution: ' + evidence)
        print('Service manager grants no execution authority.')
        if not r:
            raise Incomplete('Runtime diagnostics unavailable. Trading and recovery state unknown.')
        owned = [v['pid'] for v in services.values() if v['active']]
        if not uncertain:
            print(f'External/ambiguous AutoT processes: {len(process_candidates(owned))}')
        print('Trades: ' + ', '.join(f'{k}={r["paper"].get(k)}' for k in ('pending', 'open', 'held', 'outstanding_reviews')))
        print(f'Recovery required: {r["recovery"]["recovery_required"]}; validation errors: {len(r["recovery"]["errors"])}')
        b = r['backup']
        print(f'Backup: latest={b.get("last_successful_backup")}; verification={b.get("verification")}; attention={bool(b.get("warning"))}')
        print('Held service locks: ' + ', '.join(k for k, v in r['recovery']['locks'].items() if v['held']))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('start', 'stop', 'status', 'restart', 'backup', 'logs', 'dashboard', '_supervise'))
    parser.add_argument('--port', type=int, default=os.environ.get('AUTOT_DASHBOARD_PORT', DEFAULT_PORT))
    parser.add_argument('--launch-fd', type=int, help=argparse.SUPPRESS)
    parser.add_argument('--timeout', type=float, default=60)
    parser.add_argument('--service', choices=('manager', 'dashboard', 'paper', 'scanner'), default='manager')
    parser.add_argument('--lines', type=int, default=50)
    args = parser.parse_args(argv)
    blocked = startup_status()
    if blocked is not None:
        return blocked
    try:
        if not 1024 <= args.port <= 65535 or not 0 < args.timeout <= 600 or not 1 <= args.lines <= 1000:
            raise Refused('Invalid port, timeout or log line limit.')
        manager = Manager(resolve_runtime(), args.port, args.timeout)
        if args.command == '_supervise':
            manager.serve(args.launch_fd)
        elif args.command == 'status':
            manager.status()
        elif args.command == 'logs':
            path = manager.home / (args.service + '.log')
            if path.exists():
                with private_file(path) as log:
                    print(''.join(deque(log, maxlen=args.lines)), end='')
        elif args.command == 'dashboard':
            webbrowser.open(f'http://127.0.0.1:{args.port}')
        else:
            with manager.lifecycle():
                if args.command in ('stop', 'restart'):
                    manager.stop()
                if args.command in ('start', 'restart'):
                    manager.start()
                if args.command == 'backup':
                    with exclusive(manager.home / 'supervisor.lock'):
                        print(json.dumps(manager.backup()))
            print(args.command + ' completed; required checks passed.')
        return 0
    except Incomplete as error:
        print('Incomplete: ' + str(error), file=sys.stderr)
        return 2
    except Refused as error:
        print('Refused: ' + str(error), file=sys.stderr)
    except Exception:
        print('Operation failed; inspect runtime configuration and status. No force kill or repair performed.', file=sys.stderr)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
