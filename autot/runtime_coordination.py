"""Cooperative backup barrier for this version's SQLite stores and broker actions.

Legacy CSV/JSON writers and older binaries do not participate. Quiescent backup
therefore refuses legacy supplemental stores and requires stopped old processes.
"""
from contextlib import contextmanager
from functools import wraps
import fcntl
import os
from pathlib import Path
import stat
from autot.runtime import data_dir


@contextmanager
def runtime_lock(*, exclusive=False, root=None, store=None):
    selected = data_dir().resolve()
    root = root if root is not None else selected
    if not exclusive:
        from autot import deployment
        deployment.require_operation()
        if store is not None:
            root = _store_root(store, selected)
    root.mkdir(parents=True, exist_ok=True)
    path = root / '.runtime-backup.lock'
    fd = os.open(path, os.O_CREAT | os.O_APPEND | os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'a') as handle:
        fcntl.flock(handle, (fcntl.LOCK_EX | fcntl.LOCK_NB) if exclusive else fcntl.LOCK_SH)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not os.path.samestat(info, path.lstat()):
                raise OSError('Runtime reservation identity changed.')
            if not exclusive:
                # The server freeze is unconditional in this release. Recheck
                # after admission, including writers queued before fencing.
                deployment.require_operation()
                if (selected != data_dir().resolve()
                        or root.resolve() != _store_root(store, selected)):
                    raise deployment.Refused('Runtime changed during writer admission.')
            yield handle
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _store_root(store, selected):
    # An explicit or cached V2 store can belong to a different runtime.
    # Reserve that runtime directly, including for local isolated restores.
    if store is None:
        return selected
    from autot import deployment
    from autot.runtime_inventory import DATABASES, OPTIONAL_DATABASES
    path = Path(store).resolve()
    root = path.parent.parent
    if deployment.fenced(root):
        raise deployment.Refused('Server store is fenced.')
    if path.relative_to(root).as_posix() in DATABASES | OPTIONAL_DATABASES:
        return root
    return selected


def _store_path(args, kwargs):
    path = getattr(args[0], 'path', None) if args else None
    if path is None:
        path = kwargs.get('path') or (args[1] if len(args) > 1 else None)
    return path if isinstance(path, (str, os.PathLike)) else None


def coordinated(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with runtime_lock(store=_store_path(args, kwargs)):
            return fn(*args, **kwargs)
    return wrapped


def coordinated_context(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with runtime_lock(store=_store_path(args, kwargs)):
            yield from fn(*args, **kwargs)
    return wrapped


def coordinated_execution(fn):
    """Validate before even opening a lock; never follow a changed environment root."""
    @wraps(fn)
    def wrapped(self, *args, **kwargs):
        client = self.client
        store = getattr(self, 'store', None)
        client.require_execution(journal=store.path if store is not None else None,
                                 paper=getattr(self, 'paper_path', None))
        with runtime_lock(root=client.execution_binding.root):
            return fn(self, *args, **kwargs)
    return wrapped


def coordinated_request(fn):
    @wraps(fn)
    def wrapped(self, method, path, **kwargs):
        if '/execution/' in path:
            self.require_execution()
        with runtime_lock(root=self.execution_binding.root):
            return fn(self, method, path, **kwargs)
    return wrapped
