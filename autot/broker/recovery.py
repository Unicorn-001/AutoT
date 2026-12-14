"""Fail-closed restore quarantine. No restore can authorize external execution.

This milestone deliberately offers no automatic unlock: existing per-order
reconciliation cannot prove complete account history since a backup timestamp.
"""
import json
import sqlite3
from pathlib import Path
from autot.runtime import data_dir


def recovery_state(root=None):
    root = Path(root) if root is not None else data_dir()
    marker = root / 'broker/recovery.json'
    if marker.exists() or marker.is_symlink():
        return 'BLOCKED_RESTORED_ENVIRONMENT'
    journal = root / 'broker/executions.sqlite3'
    evidence = [root / 'runtime_identity.json', root / 'broker/identity.json', root / 'broker/initialized.json', Path(str(journal) + '-wal'), Path(str(journal) + '-shm')]
    if not journal.exists() and any(p.exists() or p.is_symlink() for p in evidence):
        return 'BLOCKED_MISSING_HISTORY'
    from .identity import ExecutionBinding, validate_binding, read_json
    try:
        account_id = read_json(root / 'runtime_identity.json').get('account_id')
        validate_binding(ExecutionBinding.capture(root=root, account_id=account_id))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        return 'BLOCKED_UNVERIFIED_IDENTITY'
    return 'BLOCKED_ADOPTION_REQUIRED'


def require_execution_allowed(binding=None):
    from .etoro.client import BrokerError
    from .identity import validate_binding
    try:
        validate_binding(binding)
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error):
        raise BrokerError('Broker recovery quarantine: missing, inconsistent or unverifiable execution identity. No order sent.') from None
    # Adoption only establishes local provenance. There is deliberately no supported
    # execution authorization or unlock state until account reconciliation is designed.
    raise BrokerError('Broker recovery quarantine: legacy adoption remains blocked pending account reconciliation and audited authorization.')


def write_recovery_marker(root, manifest, manifest_sha256):
    from uuid import uuid4
    path = Path(root) / 'broker/recovery.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(dict(version=1, recovery_id=str(uuid4()), status='BLOCKED',
        backup_completed_at=manifest['completed_at'], manifest_sha256=manifest_sha256,
        broker_history_included=any(e['path'] == 'broker/executions.sqlite3' for e in manifest['files']),
        reason='External broker state may include post-backup or uncertain executions. Prior authorizations are invalid.'), indent=2))
    path.chmod(0o600)
