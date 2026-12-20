"""Read-only presentation adapter. All operational decisions belong to diagnostics."""
from contextlib import closing
from datetime import datetime
import platform
import re
import sqlite3

from autot.application.dashboard_components import count, mapping
from autot.application.system_health import snapshot
from autot.runtime import PROJECT_ROOT, data_dir
from autot.service_manager import Refused, require_quiet, require_valid

READ_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, OverflowError)
BROKER_REASONS = {
    'BLOCKED_RESTORED_ENVIRONMENT': 'Restored history cannot establish current broker positions. Operator reconciliation is required.',
    'BLOCKED_MISSING_HISTORY': 'Broker history is missing. Preserve the runtime and ask the operator to investigate.',
    'BLOCKED_UNVERIFIED_IDENTITY': 'Execution identity is missing or inconsistent. Ask the operator to verify the runtime identity.',
    'BLOCKED_ADOPTION_REQUIRED': 'Local provenance does not authorize orders. Account reconciliation and audited authorization remain required.',
}
STALE_REASONS = {
    'Waiting service has missed its periodic heartbeats.',
    'Paper update has exceeded its configured cadence plus heartbeat grace.',
    'Heartbeat is stale for this service phase.',
}


def identity():
    """Read Git metadata without launching subprocesses or accessing account identity."""
    result = dict(runtime=str(data_dir().resolve()), checkout=str(PROJECT_ROOT.resolve()),
                  version='Unavailable', branch='Unavailable',
                  environment=f'{platform.system()} · Python {platform.python_version()} · local host observations')
    try:
        git = PROJECT_ROOT / '.git'
        if git.is_file():
            git = (PROJECT_ROOT / git.read_text().strip().removeprefix('gitdir: ')).resolve()
        head = (git / 'HEAD').read_text().strip()
        if head.startswith('ref: '):
            ref = head[5:]
            result['branch'] = ref.removeprefix('refs/heads/')
            common = (git / (git / 'commondir').read_text().strip()).resolve() if (git / 'commondir').exists() else git
            if (common / ref).is_file():
                head = (common / ref).read_text().strip()
            else:
                head = next(line.split()[0] for line in (common / 'packed-refs').read_text().splitlines()
                            if line.endswith(' ' + ref))
        else:
            result['branch'] = 'Detached HEAD'
        if re.fullmatch('[0-9a-f]{40,64}', head):
            result['version'] = head
    except (*READ_ERRORS, StopIteration):
        pass
    return result


def observe():
    try:
        result = mapping(snapshot(integrity=False))
    except READ_ERRORS:
        # Do not expose exception messages, persisted error text or raw logs.
        result = {}
    result['notifications'] = notification_evidence()
    return result


def service_state(value):
    service = mapping(value)
    if service.get('unavailable') or type(service.get('configured')) is not bool:
        return 'Unavailable', 'Evidence could not be verified. Ask the operator to inspect runtime diagnostics.'
    health = service.get('health')
    process = service.get('process_status')
    if process == 'NOT DETECTED' and health in ('STOPPED', 'IDLE'):
        if service['configured'] is False:
            return 'Disabled', 'Automation is switched off and no service lock is held.'
        return 'Stopped', 'Automation is enabled but no service lock is held. Ask the operator to investigate.'
    if process != 'ACTIVE':
        return 'Unavailable', 'Live service ownership is unavailable; a saved PID is not proof of operation.'
    if health == 'ATTENTION':
        if isinstance(service.get('reason'), str) and service['reason'] in STALE_REASONS:
            return 'Stale', 'Expected heartbeat or cycle evidence is overdue. Ask the operator to inspect the service.'
        return 'Degraded', 'Diagnostics detected timing conflicts, incomplete work or warnings. Review the evidence below.'
    if health == 'IDLE':
        return 'Idle', 'A live lock and fresh heartbeat confirm the service is waiting for its next cycle.'
    if health in ('HEALTHY', 'HEALTHY_WITH_HOLDS', 'RUNNING'):
        explanation = ('Worker ownership is confirmed, but provider work has no completion deadline; progress is unverified.'
                       if health == 'RUNNING' else 'Live ownership and timing are confirmed by runtime diagnostics.')
        if health == 'HEALTHY_WITH_HOLDS':
            explanation += ' Held trades remain isolated and need review.'
        return 'Running', explanation
    return 'Unavailable', 'No recognized service classification is available.'


def age_seconds(value, checked_at):
    try:
        age = (datetime.fromisoformat(checked_at) - datetime.fromisoformat(value)).total_seconds()
        return int(age) if age >= 0 else None
    except READ_ERRORS:
        return None


def trade_counts(status):
    paper = mapping(status.get('paper'))
    storage = mapping(mapping(mapping(status.get('recovery')).get('databases')).get('paper'))
    available = storage.get('state') == 'OK' and not paper.get('unavailable')
    return {key: count(paper.get(key)) if available else None
            for key in ('pending', 'open', 'held', 'outstanding_reviews')}


def restrictions(status):
    """Reuse manager guards as pure validators; never instantiate its Manager."""
    result = []
    for label, validator in [('Runtime validation', require_valid), ('Safe shutdown / backup prerequisites', require_quiet)]:
        try:
            validator(status)
        except Refused as error:
            # These guard messages are static source text, never stored error text.
            result.append((label, str(error)))
        except READ_ERRORS:
            result.append((label, 'Unavailable: incomplete diagnostics. Ask the operator to inspect the runtime.'))
        else:
            result.append((label, 'No restriction reported by this guard; this is not execution authorization.'))
    return result


def notification_evidence():
    """Reuse outbox diagnostics; schema presence only distinguishes missing from zero."""
    from autot.notifications import read_status
    from autot.settings.store import SettingsStore
    result = {}
    try:
        store = SettingsStore()
        settings = store.load()
        result['configured'] = settings.settings.notifications.notifications_enabled if not store.warning else None
    except READ_ERRORS:
        result['configured'] = None
    for name, relative in [('paper', 'paper_trading/ledger.sqlite3'), ('scanner', 'scanner/scans.sqlite3')]:
        path = data_dir() / relative
        result[name] = {}
        try:
            if not path.is_file():
                continue
            with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='notification_outbox'").fetchone():
                    continue
            result[name] = mapping(read_status(path))
        except READ_ERRORS:
            pass
    return result
