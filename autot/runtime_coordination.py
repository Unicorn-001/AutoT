"""Cooperative backup barrier for this version's SQLite stores and broker actions.

Legacy CSV/JSON writers and older binaries do not participate. Quiescent backup
therefore refuses legacy supplemental stores and requires stopped old processes.
"""
from contextlib import contextmanager
from functools import wraps
import fcntl
from autot.runtime import data_dir


@contextmanager
def runtime_lock(*, exclusive=False, root=None):
    root = root if root is not None else data_dir()
    root.mkdir(parents=True, exist_ok=True)
    with (root / '.runtime-backup.lock').open('a') as handle:
        fcntl.flock(handle, (fcntl.LOCK_EX | fcntl.LOCK_NB) if exclusive else fcntl.LOCK_SH)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def coordinated(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with runtime_lock():
            return fn(*args, **kwargs)
    return wrapped


def coordinated_context(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        with runtime_lock():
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
