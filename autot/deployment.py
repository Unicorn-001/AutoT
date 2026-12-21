"""Explicit deployment intent. Local defaults apply only without a server request."""
from dataclasses import dataclass
from functools import wraps
import json
import os
from pathlib import Path

from autot.runtime import PROJECT_ROOT, data_dir

SERVER = 'server-paper-only'
PROFILE = 'AUTOT_DEPLOYMENT_PROFILE'
REQUIRED = 'AUTOT_SERVER_REQUIRED'
_RESERVED = ('AUTOT_SERVER', 'AUTOT_DEPLOYMENT', 'AUTOT_ACTIVATION', 'AUTOT_PAPER_ONLY')


class Refused(ValueError):
    """Only fixed, public diagnostic messages belong here."""


@dataclass(frozen=True)
class Server:
    runtime: Path
    backups: Path


FENCE = '.server-only'
OWNERSHIP = Path('/var/lib/autot-ownership')


def overlaps_ownership(path):
    return path.is_relative_to(OWNERSHIP) or OWNERSHIP.is_relative_to(path)


def fenced(root=None):
    try:
        ((data_dir() if root is None else root) / FENCE).lstat()
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return True


def _managed_host():
    # A provisioned server journal is an independent veto on local fallback.
    # Its contents never grant permission, even when unreadable or damaged.
    try:
        OWNERSHIP.lstat()
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def local():
    """A malformed or partial server request must also close broker access."""
    return os.environ.get(PROFILE, 'local') == 'local' and not any(
        key != PROFILE and key.startswith(_RESERVED)
        for key in os.environ) and not fenced() and not _managed_host()


def _directory(key):
    raw = os.environ.get(key, '')
    path = Path(raw)
    try:
        if (not path.is_absolute() or '..' in path.parts or raw != raw.strip() or str(path.resolve(strict=True)) != raw
                or not path.is_dir() or overlaps_ownership(path) or path == PROJECT_ROOT or PROJECT_ROOT in path.parents
                or path in PROJECT_ROOT.parents):
            raise Refused(f'{key} must name an existing canonical directory outside the checkout.')
    except (OSError, RuntimeError):
        raise Refused(f'{key} cannot be verified.') from None
    return path


def configuration():
    if local():
        return None
    if (os.environ.get(PROFILE) != SERVER or os.environ.get(REQUIRED, '1') != '1'
            or any(key not in (REQUIRED, PROFILE) and key.startswith(_RESERVED)
                   for key in os.environ)):
        raise Refused('Invalid or incomplete server deployment configuration.')
    root = _directory('AUTOT_DATA_DIR')
    backups = _directory('AUTOT_BACKUP_DIR')
    if root == backups or root in backups.parents or backups in root.parents or root.samefile(backups):
        raise Refused('Runtime and backup directories must be separate.')
    return Server(root, backups)


def require_operation():
    """Gate non-CLI work even when a caller already has an object or queued job."""
    if not local():
        raise Refused('Server operation is disabled pending release approval.')


def startup_status(*, diagnostic=False):
    """Return None for the unchanged local entry path, otherwise a CLI exit code."""
    if local():
        return None
    from autot.application.server_preflight import preflight
    report = preflight()
    print(json.dumps(report, indent=2))
    return 0 if diagnostic and report['passed'] else 1


def broker_configured():
    # Inspect names only. Empty placeholders and demo-only options are still configuration.
    return any(key.startswith(('ETORO_', 'ALPACA_', 'APCA_', 'AUTOT_BROKER_')) for key in os.environ)


def require_local_broker():
    if not local():
        from autot.broker.etoro.client import BrokerError
        raise BrokerError('External broker access is prohibited by deployment policy.')


def local_broker(fn):
    """Check every invocation, including objects created before an environment change."""

    @wraps(fn)
    def guarded(*args, **kwargs):
        require_local_broker()
        return fn(*args, **kwargs)
    return guarded
