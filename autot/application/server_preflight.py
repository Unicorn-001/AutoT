"""Offline evidence only. No constructors that initialise stores or acquire writer locks."""
from contextlib import closing
from datetime import datetime
import fcntl
import os
from pathlib import Path
import re
import stat
from uuid import UUID

from autot import deployment
from autot.application import recovery
from autot.backup import readonly
from autot.broker.identity import IDENTITY_FILES, TABLE, ExecutionBinding, read_json, validate_binding
from autot.runtime_inventory import BROKER, DATABASES, OPTIONAL_DATABASES, inventory
from autot.settings.models import StrategyProfile
from autot.settings.store import validate_revision


def _access(path, mode):
    bits = path.stat().st_mode
    return (os.access(path, mode) and (not mode & os.W_OK or bits & 0o222)
            and bits & 0o444 and (not mode & os.X_OK or bits & 0o111))


def _paths(config):
    for directory in (config.runtime, config.backups):
        if not _access(directory, os.R_OK | os.W_OK | os.X_OK):
            return False

    def inaccessible(error):
        raise error

    # Check ancestors before inventory opens any file, including nested symlinks.
    for base, dirs, files in os.walk(config.runtime, onerror=inaccessible):
        for name in dirs + files:
            if name.lower().startswith('.env') or name.lower() == 'secrets.toml':
                return False
            path = Path(base) / name
            info = path.lstat()
            if stat.S_ISDIR(info.st_mode):
                if not _access(path, os.R_OK | os.X_OK):
                    return False
            elif not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return False
    return True


def _inventory(root):
    for row in inventory(root):
        if row['state'] in ('unsafe', 'unexpected_loss'):
            return False
        if row['classification'] == 'required_critical' and row['state'] != 'present':
            return False
        if row['kind'] == 'sqlite' and row['classification'] == 'unclassified':
            return False
    for name in OPTIONAL_DATABASES:
        path = root / name
        if not path.exists() and any(Path(str(path) + ext).exists() for ext in ('-wal', '-shm', '-journal')):
            return False
    return True


# Column contracts supplement the authoritative inventory's minimum table sets.
_COLUMNS = {
    'accounts': 'currency capital',
    'trades': 'trade_id confirmation_key snapshot state revision opportunity_id intent_key',
    'paper_trade_events': ('event_id trade_id event_type event_time recorded_at symbol market currency '
                           'status_before status_after revision_before revision_after bar_time bar_open '
                           'bar_high bar_low bar_close price quantity realized_pnl unrealized_pnl reason '
                           'data_source update_run_id idempotency_key payload_json'),
    'paper_trade_rejections': 'decision_id recorded_at confirmation_key proposal_json decision_json',
    'paper_trade_holds': 'trade_id active record',
    'paper_hold_events': ('event_id authorization_key trade_id action revision_before revision_after '
                          'reason authorized_by recorded_at'),
    'paper_update_runs': ('run_id started_at completed_at trigger_type trades_considered trades_updated '
                          'trades_opened trades_closed bars_processed warnings_count errors_count provider '
                          'status summary_json'),
    'paper_monitor_status': 'singleton payload',
    'notification_checkpoint': 'singleton event_id run_floor',
    'notification_runs': 'run_id',
    'notification_health': 'scope failed',
    'notification_outbox': ('notification_id event_type created_at trade_id symbol currency payload_json '
                            'delivery_status attempt_count last_attempt_at delivered_at error_category '
                            'next_attempt_at last_failure_at'),
    'scan_runs': 'scan_run_id payload result',
    'scanner_status': 'name payload',
    'revisions': 'version payload hash',
    'profiles': 'id version payload',
    'changes': 'change_id changed_at old_hash new_hash profile_id profile_version reason',
    'assessments': 'assessment_id scanner_run_id opportunity_id payload',
    'real_trades': 'journal_trade_id symbol side broker created_at updated_at snapshot execution',
    'executions': 'intent_key request_id paper_trade_id payload',
    'execution_events': 'event_id intent_key payload',
}


def _database(path, required, *, optional):
    if not (_access(path, os.R_OK | os.W_OK) and _access(path.parent, os.R_OK | os.W_OK | os.X_OK)):
        return False
    # mode=ro includes committed WAL frames. Immutable backup reads do not.
    with closing(readonly(path)) as db:
        db.execute('BEGIN')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            return False
        if db.execute('PRAGMA foreign_key_check').fetchone():
            return False
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if version != (2 if 'real_trades' in required else 0):
            return False
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if 'trades' in required:
            runs = db.execute("SELECT sql FROM sqlite_master WHERE name='paper_update_runs'").fetchone()
            if not runs or 'SCHEDULED' not in runs[0] or 'NO_WORK' not in runs[0]:
                return False
            # A namesake unique index on different columns or a partial index
            # does not enforce the ledger's duplicate-intent constraint.
            intent = [r[2] for r in db.execute('PRAGMA index_info(trade_intent_unique)')]
            if intent != ['opportunity_id', 'intent_key'] or not any(
                    row[1] == 'trade_intent_unique' and row[2] and not row[4]
                    for row in db.execute('PRAGMA index_list(trades)')):
                return False
            required = required | {'accounts', 'paper_trade_holds', 'paper_hold_events',
                                   'paper_update_runs', 'paper_monitor_status', 'notification_checkpoint',
                                   'notification_runs', 'notification_health', 'paper_trade_rejections'}
        if not required <= tables:
            return False
        for table in required:
            columns = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
            if table == 'assessments' and optional:
                if 'assessed_at' not in columns:
                    return False
            if not set(_COLUMNS[table].split()) <= columns:
                return False
        if 'revisions' in required:
            row = db.execute('SELECT version,payload,hash FROM revisions ORDER BY version DESC LIMIT 1').fetchone()
            # No-op saves provision the baseline schema without creating a revision.
            if row is not None:
                validate_revision(*row)
            elif db.execute('SELECT 1 FROM changes LIMIT 1').fetchone():
                return False
            for key, version, payload in db.execute('SELECT id, version, payload FROM profiles'):
                profile = StrategyProfile.model_validate_json(payload)
                if (profile.profile_id, profile.profile_version) != (key, version):
                    return False
    return True


def _identity(root):
    journal = root / BROKER
    initialized = root / 'broker/initialized.json'
    if initialized.exists() and read_json(initialized).get('initialized') is not True:
        return False
    marker = root / 'broker/recovery.json'
    if marker.exists():
        record = read_json(marker)
        if (record.get('status') != 'BLOCKED' or record.get('state', 'BLOCKED') != 'BLOCKED'
                or type(record.get('version')) is not int or record['version'] != 1
                or datetime.fromisoformat(record['backup_completed_at']).tzinfo is None
                or str(UUID(record['recovery_id'])) != record['recovery_id']
                or not re.fullmatch('[0-9a-f]{64}', record['manifest_sha256'])
                or record.get('broker_history_included') is not journal.exists()):
            return False
    witnesses = any((root / name).exists() for name in IDENTITY_FILES)
    if journal.exists():
        with closing(readonly(journal)) as db:
            witnesses |= bool(db.execute('SELECT 1 FROM sqlite_master WHERE name=?', (TABLE,)).fetchone())
    if witnesses:
        account = read_json(root / IDENTITY_FILES[0]).get('account_id')
        validate_binding(ExecutionBinding.capture(root=root, account_id=account))
    return True


def _ownership(root, evidence, *, reserved=False, workers=(), lifecycle=None):
    expected = {kind for role, kind in (('scanner', 'scheduler'), ('paper', 'monitor')) if role in workers}
    if {kind for kind, row in evidence['locks'].items() if row['held']} != expected:
        return False
    for name in ('.service-manager/manager.lock', '.service-manager/supervisor.lock',
                 '.runtime-backup.lock', 'paper_trading/ledger.sqlite3.notifications.lock',
                 'scanner/scans.sqlite3.submission.lock', 'scanner/scans.sqlite3.notifications.lock'):
        if lifecycle and name in lifecycle:
            if not os.path.samestat(os.fstat(lifecycle[name].fileno()), (root / name).lstat()):
                return False
            continue
        if reserved and name == '.runtime-backup.lock':
            continue
        try:
            with (root / name).open('rb') as handle:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except FileNotFoundError:
            continue
    return True


def preflight():
    result = _inspect(public=True)
    status = result['maintenance']
    if not result['passed']:
        status['release'] = 'blocked by preflight'
    if result['passed'] and result['activation_evidence'] in ('accepted', 'enrolled'):
        from autot.maintenance import restriction
        status['restriction'] = restriction()
        if status['restriction']:
            status['release'] = 'blocked by runtime evidence'
    return result


def _inspect(*, reserved=False, workers=(), lifecycle=None, public=False):
    """Stop at the first unsafe prerequisite. Never serialize exceptions or raw evidence."""
    checks = []
    result = dict(profile='invalid', passed=False, activation_authorized=False,
                  broker_execution_allowed=False, execution_authorized=False,
                  maintenance=dict(phase='unverified', workers='unknown', release='blocked'),
                  activation_evidence='unavailable', migration='unverified', checks=checks)

    def check(key, reason, guidance):
        checks.append(dict(id=key, status='failed', reason=reason, guidance=guidance))

    def passed():
        checks[-1].update(status='passed', reason='', guidance='')

    try:
        check('configuration', 'Missing or invalid server profile or paths.',
              'Set the server profile and provision distinct canonical external directories.')
        config = deployment.configuration()
        if config is None:
            result['profile'] = 'local'
            return result
        result['profile'] = deployment.SERVER
        passed()
        root = config.runtime
        check('broker_policy', 'Prohibited broker configuration detected.',
              'Remove all broker settings and credentials from the server environment.')
        if deployment.broker_configured():
            return result
        passed()
        check('paths', 'Unsafe runtime entries or insufficient permissions.',
              'Check directory access, links and special files before retrying.')
        if not _paths(config):
            return result
        passed()
        from autot.host_activation import observe
        if public:
            result.update(observe(config))
        check('inventory', 'Required storage missing or unexpected database detected.',
              'Compare the runtime inventory against the verified backup. Do not initialize replacements.')
        if not _inventory(root):
            return result
        passed()
        for name, required in (DATABASES | OPTIONAL_DATABASES).items():
            path = root / name
            if name in OPTIONAL_DATABASES and not path.exists():
                continue
            check('database.' + name, 'Store, schema, settings or permission validation failed.',
                  'Inspect this store offline for corruption, version mismatch and access rights.')
            if not _database(path, required, optional=name in OPTIONAL_DATABASES):
                return result
            passed()
        check('identity', 'Inconsistent identity or recovery witnesses.',
              'Keep broker quarantine in place and review the original host and restore evidence.')
        if not _identity(root):
            return result
        passed()
        check('recovery', 'Recovery diagnostics failed.',
              'Review saved settings, schedule and persisted work offline.')
        evidence = recovery.diagnostics()
        # Generic recovery conservatively flags any quarantined missing journal.
        # Only the validated restore marker plus V2 inventory can distinguish
        # a paper-only set with no broker history from unexpected loss.
        no_history = any(row['path'] == BROKER and row['state'] == 'restored_without_history'
                         for row in evidence['runtime_inventory'])
        if evidence['errors'] or any(
                row['state'] not in ('OK', 'NOT_CREATED')
                and not (name == 'broker' and no_history and row['state'] == 'MISSING_HISTORY')
                for name, row in evidence['databases'].items()):
            return result
        passed()
        if evidence['recovery_required']:
            checks.append(dict(id='interrupted', status='advisory', reason='Interrupted work exists.',
                               guidance='Preserve records for normal recovery by the legitimate owner.'))
        check('ownership', 'Conflicting or unverifiable local ownership.',
              'Wait for existing work or stop it through its owner. Never delete lock files.')
        if not _ownership(root, evidence, reserved=reserved, workers=workers, lifecycle=lifecycle):
            return result
        passed()
        check('configuration.stable', 'Configuration changed during validation.',
              'Review the launch environment and repeat the offline check.')
        if deployment.configuration() != config or deployment.broker_configured():
            return result
        passed()
        result['passed'] = True
        result['maintenance']['workers'] = 'local locks clear, supervisor ownership unverified'
    except Exception:
        # Exception strings can contain paths, persisted values or credentials.
        if not checks or checks[-1]['status'] != 'failed':
            check('unexpected', 'Validation unavailable.', 'Investigate offline before retrying.')
    return result
