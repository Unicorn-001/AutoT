"""Defense in depth for the dedicated offline child process, not a hostile-code sandbox."""
import importlib.abc
import os
from pathlib import Path
import sys


class ForbiddenImports(importlib.abc.MetaPathFinder):
    PREFIXES = ('autot.broker', 'autot.market_data', 'autot.daily_scanner',
                'autot.paper_trade', 'autot.trading', 'autot.portfolio',
                'autot.settings.settings_loader', 'dotenv', 'main')

    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == p or fullname.startswith(p + '.') for p in self.PREFIXES):
            raise ImportError('Module forbidden in offline benchmark')
        return None


def install(temp, repository):
    """Install before importing AutoT or numerical dependencies; irreversible in child."""
    temp, repository = Path(temp).resolve(), Path(repository).resolve()
    prefixes = [Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()]

    def inside(path, parent):
        return path == parent or parent in path.parents

    def checked_path(value):
        if isinstance(value, int):
            return None
        return Path(os.fsdecode(value)).resolve()

    def writable(value):
        path = checked_path(value)
        if path is not None and not inside(path, temp):
            raise PermissionError('Offline benchmark write outside temporary directory')

    def audit(event, args):
        if event.startswith('socket.') or event in ('subprocess.Popen', 'os.system',
                                                     'os.posix_spawn', 'os.exec', 'os.fork',
                                                     'sqlite3.connect'):
            raise PermissionError('External services and databases forbidden in offline benchmark')
        if event == 'open':
            value, mode, flags = args
            path = checked_path(value)
            if path is None:
                return
            writing = flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND)
            if writing:
                writable(value)
                return
            if path.name.startswith('.env') or path.suffix in ('.sqlite', '.sqlite3', '.db') or path.name == 'secrets.toml':
                raise PermissionError('Credentials and databases forbidden in offline benchmark')
            if inside(path, temp) or any(inside(path, p) for p in prefixes):
                return
            if inside(path, repository) and path.suffix in ('.py', '.pyc'):
                return
            if str(path) in ('/dev/null', '/etc/localtime') or any(inside(path, Path(p)) for p in
                        ('/usr/share/zoneinfo', '/proc', '/sys')):
                return
            raise PermissionError('Input outside offline benchmark allowlist')
        if event in ('os.remove', 'os.rmdir', 'os.mkdir', 'os.chmod', 'os.truncate', 'os.utime'):
            writable(args[0])
        if event in ('os.rename', 'os.link', 'os.symlink'):
            writable(args[0])
            writable(args[1])

    sys.meta_path.insert(0, ForbiddenImports())
    sys.addaudithook(audit)
