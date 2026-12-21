"""Versioned local backup sets. No store constructors or trading mutations."""
from contextlib import closing, contextmanager, ExitStack
from datetime import datetime, timezone, timedelta
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import uuid

from autot.runtime import data_dir, project_path, PROJECT_ROOT

from autot.runtime_inventory import DATABASES, OPTIONAL_DATABASES, FILES, BROKER, EXCLUDED_DATABASES, inventory
from autot.runtime_coordination import runtime_lock

FORMAT = 'autot-backup'
VERSION = 2
FILE_ROOTS = {'config', 'watchlists', 'manual_trading', 'processed'}
EXCLUDED = ['cache/', 'yfinance_cache/', 'universe_cache/', 'scanner/worker.log',
            '*.lock', 'SQLite WAL/SHM/journal sidecars', 'prior backup sets', 'diagnostic reports']


class BackupError(ValueError):
    pass


def utcnow():
    return datetime.now(timezone.utc)


def backup_directory(output=None):
    return project_path(output or os.environ.get('AUTOT_BACKUP_DIR') or
                        str(data_dir().parent / (data_dir().name + '-backups'))).resolve()


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def readonly(path, *, immutable=False):
    return sqlite3.connect(path.resolve().as_uri() + '?mode=ro' +
                           ('&immutable=1' if immutable else ''), uri=True, timeout=5)


def sqlite_metadata(path, relative, *, version=1):
    with closing(readonly(path, immutable=True)) as db:
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise BackupError(f'Integrity check failed: {relative}')
        if db.execute('PRAGMA foreign_key_check').fetchone():
            raise BackupError(f'Foreign key check failed: {relative}')
        schema = db.execute('SELECT type, name, tbl_name, sql FROM sqlite_master ORDER BY type, name').fetchall()
        tables = {r[1] for r in schema if r[0] == 'table'}
        required = (DATABASES | OPTIONAL_DATABASES)[relative]
        if version == 2 and relative == 'paper_trading/ledger.sqlite3':
            required = required | {'paper_trade_holds', 'paper_hold_events', 'notification_checkpoint', 'paper_monitor_status', 'paper_update_runs'}
        if not required <= tables:
            raise BackupError(f'Missing critical tables: {relative}')
        return dict(user_version=db.execute('PRAGMA user_version').fetchone()[0],
                    schema_version=db.execute('PRAGMA schema_version').fetchone()[0],
                    schema=schema)


def supplemental(root):
    return sorted(r for r in FILES if (root / r).exists() or (root / r).is_symlink())


def reject_credentials(path):
    """Scan staged bytes only; report locations, never matched values or rows."""
    import re
    sensitive = re.compile(
        rb'(?i)(?:["\']?(?:ETORO_)?(?:api[_-]?key|user[_-]?key|token|access_token|refresh_token|password|secret|x-api-key|x-user-key)["\']?\s*[:=,]|'
        rb'authorization["\']?\s*[:=]\s*["\']?(?:Bearer|Basic) |'
        rb'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY)')
    known = [v.encode() for k, v in os.environ.items() if v and len(v) >= 8 and
             any(word in k.upper() for word in ('API_KEY', 'USER_KEY', 'TOKEN', 'PASSWORD', 'SECRET'))]
    overlap = max(1024, max(map(len, known), default=0))
    tail = b''
    with path.open('rb') as stream:
        while chunk := stream.read(1024 * 1024):
            raw = tail + chunk
            if sensitive.search(raw) or any(value in raw for value in known):
                raise BackupError('Possible credentials in critical store; backup refused (values withheld). Review source securely; no source data was changed.')
            tail = raw[-overlap:]



SERVICE_LOCKS = {
    'paper_trading/ledger.sqlite3': ('monitor', 'update', 'notifications'),
    'scanner/scans.sqlite3': ('scan', 'scheduler', 'submission', 'notifications'),
}


@contextmanager
def snapshot_barrier(source, databases, extras, quiescent):
    if not quiescent:
        yield
        return
    from autot.paper_trade.locking import database_lock, MonitorAlreadyRunning
    if any(r not in {'broker/initialized.json', 'broker/recovery.json', 'runtime_identity.json', 'broker/identity.json'} for r in extras):
        raise BackupError('Quiescent mode cannot exclude legacy CSV/JSON writers. Use online mode after stopping all legacy writers; no quiescent claim will be made.')
    try:
        with ExitStack() as stack:
            handles = {source / '.runtime-backup.lock': stack.enter_context(
                runtime_lock(exclusive=True, root=source))}
            from autot.paper_trade.locking import lock_path
            for relative, kinds in SERVICE_LOCKS.items():
                for kind in kinds:
                    handles[lock_path(source / relative, kind)] = stack.enter_context(
                        database_lock(source / relative, kind, blocking=False))
            # Also exclude non-cooperating SQLite writers without changing records.
            # Retain all reservations until every snapshot has completed.
            stack.enter_context(sqlite_reservations(source, databases))
            yield handles
    except (BlockingIOError, MonitorAlreadyRunning, sqlite3.OperationalError) as error:
        raise BackupError('Quiescent backup unavailable: a writer/service is active or a database cannot be reserved.') from error


@contextmanager
def sqlite_reservations(source, databases):
    with ExitStack() as stack:
        for relative in sorted(databases):
            db = stack.enter_context(closing(sqlite3.connect(
                (source / relative).as_uri() + '?mode=rw', uri=True, timeout=0)))
            db.execute('BEGIN IMMEDIATE')
        yield


def safe_file(root, relative):
    path = root / relative
    if any(p.is_symlink() for p in [path, *path.parents]):
        raise BackupError(f'Symlinks are not supported: {path}')
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        raise BackupError(f'Missing or unsafe file: {relative}')
    return path


def fsync_tree(root):
    for path in root.rglob('*'):
        if path.is_file():
            with path.open('rb') as stream:
                os.fsync(stream.fileno())
    for path in [p for p in root.rglob('*') if p.is_dir()] + [root]:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


@contextmanager
def repository_lock(root, *, blocking=True):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / '.operations.lock'
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'a') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        info = os.fstat(fd)
        if not path.is_file() or info.st_nlink != 1 or not os.path.samestat(info, path.lstat()):
            raise BackupError('Backup repository lock changed.')
        yield stream


def create_backup(output=None, *, quiescent=False):
    from autot import deployment, host_activation as host
    if deployment.fenced() or deployment._managed_host():
        config = deployment.configuration()
        with host._locked(config):
            last, _, _ = host._history()
            if (not last or last['state'] not in ('enrolled', 'accepted')
                    or last['runtime'] != host._binding(config.runtime) or host.maintenance_active(last)):
                raise BackupError('Ordinary backup refused by host ownership or maintenance state.')
            return _create_backup(output, quiescent=quiescent)
    return _create_backup(output, quiescent=quiescent, local=deployment.local())


def _create_backup(output=None, *, quiescent=False, _handover=None, maintenance=None, local=False):
    if _handover is not None and not quiescent:
        raise BackupError('Handover requires a quiescent backup.')
    source = data_dir().resolve()
    output = backup_directory(output)
    if output.is_relative_to(source) or source.is_relative_to(output):
        raise BackupError('Backup destination must be separate from the live data directory.')
    databases = {**DATABASES, **{r: t for r, t in OPTIONAL_DATABASES.items() if (source / r).exists() or (source / r).is_symlink()}}
    for relative in databases:
        safe_file(source, relative)
    discovered = inventory(source)
    if any(r['state'] == 'unsafe' for r in discovered):
        raise BackupError('Unsafe symlink in runtime inventory')
    if any(r['state'] == 'unexpected_loss' for r in discovered):
        raise BackupError('Missing previously initialized broker journal; restore history before backing up')
    # Unknown files are listed but never copied. Unknown databases invalidate a
    # completeness claim, including SQLite files with nonstandard extensions.
    for row in discovered:
        if row['kind'] == 'sqlite' and row['path'] not in DATABASES | OPTIONAL_DATABASES and row['path'] not in EXCLUDED_DATABASES:
            raise BackupError('Unclassified database: ' + row['path'])
    extras = supplemental(source)
    with repository_lock(output, blocking=maintenance is None), snapshot_barrier(source, databases, extras, quiescent):
        if local:
            from autot.deployment import require_operation
            require_operation()
            if data_dir().resolve() != source:
                raise BackupError('Backup source changed during admission.')
        with tempfile.TemporaryDirectory(prefix='.partial-', dir=output) as temporary:
            stage = Path(temporary)
            started = utcnow()
            files = []
            extras = supplemental(source)
            extra_hashes = {r: digest(safe_file(source, r)) for r in extras}
            for relative in [*databases, *extras]:
                original = safe_file(source, relative)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                entry = dict(path=relative, classification='critical', kind='sqlite' if relative in databases else 'file')
                if relative in databases:
                    deadline = time.monotonic() + 120
                    def progress(status, remaining, total):
                        if time.monotonic() > deadline:
                            raise BackupError(f'SQLite backup timed out: {relative}')
                    with closing(readonly(original)) as src, closing(sqlite3.connect(target)) as dst:
                        entry['source_journal_mode'] = src.execute('PRAGMA journal_mode').fetchone()[0]
                        src.backup(dst, pages=256, progress=progress, sleep=.05)
                        dst.execute('PRAGMA journal_mode=DELETE')
                    entry.update(sqlite_metadata(target, relative, version=VERSION))
                else:
                    shutil.copyfile(original, target)
                    if digest(target) != extra_hashes[relative]:
                        raise BackupError(f'File changed during backup: {relative}')
                    if target.suffix == '.json':
                        json.loads(target.read_text())
                target.chmod(0o600)
                reject_credentials(target)
                entry.update(sha256=digest(target), size=target.stat().st_size)
                files.append(entry)
            if extras != supplemental(source) or any(digest(safe_file(source, r)) != h for r, h in extra_hashes.items()):
                raise BackupError('Supplemental files changed during backup; stop legacy writers and retry.')
            try:
                commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=PROJECT_ROOT,
                                                 stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
                dirty = bool(subprocess.check_output(['git', 'status', '--porcelain'], cwd=PROJECT_ROOT,
                                                    stderr=subprocess.DEVNULL, timeout=5))
            except (OSError, subprocess.SubprocessError):
                commit, dirty = None, None
            final_inventory = inventory(source)
            # Ignore transient lock/sidecar churn; critical membership must remain stable.
            stable = lambda rows: [(r['path'], r['state'], r['kind'], r['classification']) for r in rows if r['classification'] in {'required_critical', 'feature_critical', 'unclassified'}]
            if stable(discovered) != stable(final_inventory):
                raise BackupError('Runtime inventory changed during backup')
            manifest = dict(format=FORMAT, version=VERSION, started_at=started.isoformat(),
                            completed_at=utcnow().isoformat(), source_data_dir=str(source),
                            commit=commit, working_tree_dirty=dirty, files=files,
                            required_databases=list(DATABASES), optional_databases=[r for r in databases if r in OPTIONAL_DATABASES], excluded=EXCLUDED,
                            consistency='Per-database SQLite snapshot; no cross-database transaction',
                            operational_consistency='quiescent_sqlite' if quiescent else 'online_per_database',
                            inventory=discovered,
                            broker_recovery=dict(history_included=BROKER in databases,
                                missing_state=next(r['state'] for r in discovered if r['path'] == BROKER),
                                execution_after_restore='BLOCKED; account history reconciliation and reviewed authorization required'),
                            verification=dict(integrity='passed', foreign_keys='passed', checksums='passed', schema='passed', credential_scan='passed; heuristic, not proof of absence'))
            if maintenance is not None:
                if not quiescent:
                    raise BackupError('Maintenance requires quiescent backup.')
                manifest['maintenance_commitment'] = maintenance(source)
            if _handover is not None:
                # Validate the retired snapshot while the writer reservations
                # still cover every source database. Only a digest travels.
                manifest['handover_commitment'] = _handover(source)
            (stage / 'manifest.json').write_text(json.dumps(manifest, indent=2))
            (stage / 'manifest.json').chmod(0o600)
            reject_credentials(stage / 'manifest.json')
            (stage / 'manifest.sha256').write_text(digest(stage / 'manifest.json') + '\n')
            (stage / 'manifest.sha256').chmod(0o600)
            verify_backup(stage)
            fsync_tree(stage)
            name = 'autot-' + started.strftime('%Y%m%dT%H%M%S.%fZ-') + uuid.uuid4().hex[:8]
            destination = output / name
            stage.rename(destination)
            try:
                fd = os.open(output, os.O_RDONLY)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except BaseException:
                destination.rename(stage)
                raise
    return dict(path=str(destination), manifest=manifest)


def read_manifest(path):
    def unique_fields(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise BackupError('Duplicate manifest field')
            result[key] = value
        return result
    path = Path(path)
    manifest = json.loads(safe_file(path, 'manifest.json').read_text(), object_pairs_hook=unique_fields)
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT or type(manifest.get('version')) is not int or manifest.get('version') not in (1, VERSION):
        raise BackupError('Unsupported backup manifest')
    if manifest['version'] == 2:
        if safe_file(path, 'manifest.sha256').read_text().strip() != digest(path / 'manifest.json'):
            raise BackupError('Manifest checksum mismatch')
    for field in ('started_at', 'completed_at'):
        if datetime.fromisoformat(manifest[field]).tzinfo is None:
            raise BackupError('Backup timestamps must include timezone')
    if datetime.fromisoformat(manifest['completed_at']) < datetime.fromisoformat(manifest['started_at']):
        raise BackupError('Invalid backup timestamp order')
    if not isinstance(manifest['source_data_dir'], str) or not Path(manifest['source_data_dir']).is_absolute():
        raise BackupError('Invalid source directory')
    required = manifest['required_databases']
    if not isinstance(required, list) or len(required) != len(DATABASES) or set(required) != set(DATABASES):
        raise BackupError('Invalid required database inventory')
    optional = manifest.get('optional_databases', [])
    if not isinstance(optional, list) or any(not isinstance(r, str) for r in optional) or len(set(optional)) != len(optional) or not set(optional) <= set(OPTIONAL_DATABASES):
        raise BackupError('Invalid optional database inventory')
    if manifest['version'] == 1 and BROKER in optional:
        raise BackupError('V1 cannot claim broker execution history')
    if not isinstance(manifest['files'], list):
        raise BackupError('Invalid file inventory')
    if manifest.get('working_tree_dirty') is not None and type(manifest['working_tree_dirty']) is not bool:
        raise BackupError('Invalid working-tree metadata')
    for entry in manifest['files']:
        if not isinstance(entry, dict) or type(entry.get('size')) is not int or entry['size'] < 0:
            raise BackupError('Invalid file metadata')
        checksum = entry.get('sha256')
        if not isinstance(checksum, str) or len(checksum) != 64 or any(c not in '0123456789abcdef' for c in checksum):
            raise BackupError('Invalid file checksum metadata')
    if manifest['version'] == 2:
        validate_v2(manifest)
    return manifest


def validate_v2(manifest):
    rows = manifest['inventory']
    if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) for r in rows):
        raise BackupError('Invalid V2 inventory')
    seen = set()
    included = set()
    from autot.runtime_inventory import classify
    for row in rows:
        relative = row['path']
        rel = Path(relative)
        if not rel.parts or rel.is_absolute() or '..' in rel.parts or rel.as_posix() != relative or relative in seen:
            raise BackupError('Invalid inventory path')
        seen.add(relative)
        if row['classification'] != classify(relative)[0] or not isinstance(row['reason'], str) or not row['reason']:
            raise BackupError('Invalid inventory classification')
        if relative in DATABASES | OPTIONAL_DATABASES and row['kind'] != 'sqlite':
            raise BackupError('Database inventory kind mismatch')
        if row['kind'] not in {'sqlite', 'file'}:
            raise BackupError('Invalid inventory kind')
        if row['kind'] == 'sqlite' and relative not in DATABASES | OPTIONAL_DATABASES and relative not in EXCLUDED_DATABASES:
            raise BackupError('Unclassified database in backup inventory')
        allowed_states = {'present', 'missing'} if relative != BROKER else {'present', 'not_initialized_or_unknown', 'restored_without_history'}
        if row['state'] not in allowed_states:
            raise BackupError('Unsafe inventory state')
        expected = row['state'] == 'present' and row['classification'] in {'required_critical', 'feature_critical'}
        if type(row['included']) is not bool or row['included'] != expected:
            raise BackupError('Invalid inventory inclusion')
        if row['included']:
            included.add(relative)
    if not (set(DATABASES) | set(OPTIONAL_DATABASES) | (FILES - {'runtime_identity.json', 'broker/identity.json'})) <= seen:
        raise BackupError('Incomplete runtime inventory')
    if included != {e['path'] for e in manifest['files']}:
        raise BackupError('Inventory/file mismatch')
    if set(manifest['optional_databases']) != included & set(OPTIONAL_DATABASES):
        raise BackupError('Optional inventory mismatch')
    broker = manifest['broker_recovery']
    if broker['history_included'] is not (BROKER in included) or broker['missing_state'] != next(r['state'] for r in rows if r['path'] == BROKER):
        raise BackupError('Invalid broker recovery inventory')
    if manifest['operational_consistency'] not in {'online_per_database', 'quiescent_sqlite'}:
        raise BackupError('Invalid operational consistency')
    if manifest['operational_consistency'] == 'quiescent_sqlite' and (included & FILES) - {'broker/initialized.json', 'broker/recovery.json', 'runtime_identity.json', 'broker/identity.json'}:
        raise BackupError('Unsupported quiescent supplemental inventory')
    if not isinstance(manifest['verification'], dict) or any(manifest['verification'].get(k) != 'passed' for k in ('integrity', 'foreign_keys', 'checksums', 'schema')):
        raise BackupError('Invalid verification results')


def verify_backup(path):
    """Pure read: repeated verification neither annotates nor modifies the set."""
    path = Path(path).absolute()
    try:
        manifest = read_manifest(path)
        databases = set(DATABASES) | set(manifest.get('optional_databases', []))
        expected = {'manifest.json'} | ({'manifest.sha256'} if manifest['version'] == 2 else set())
        for entry in manifest['files']:
            relative = entry['path']
            rel = Path(relative)
            if rel.is_absolute() or '..' in rel.parts or rel.as_posix() != relative or relative in expected:
                raise BackupError(f'Invalid or duplicate manifest path: {relative}')
            is_db = relative in databases
            if manifest['version'] == 2 and not is_db and relative not in FILES:
                raise BackupError('Unrecognized V2 file')
            if manifest['version'] == 1 and not is_db and (not rel.parts or rel.parts[0] not in FILE_ROOTS or rel.suffix.lower() not in {'.csv', '.json'}):
                raise BackupError(f'Unrecognized critical file: {relative}')
            if entry['kind'] != ('sqlite' if is_db else 'file') or entry['classification'] != 'critical':
                raise BackupError(f'Invalid file classification: {relative}')
            expected.add(relative)
            file = safe_file(path, relative)
            if file.stat().st_size != entry['size'] or digest(file) != entry['sha256']:
                raise BackupError(f'Checksum/size mismatch: {relative}')
            reject_credentials(file)
            if is_db:
                actual = json.loads(json.dumps(sqlite_metadata(file, relative, version=manifest['version'])))
                if any(entry[key] != value for key, value in actual.items()):
                    raise BackupError(f'Schema metadata mismatch: {relative}')
        if not databases <= expected:
            raise BackupError('Missing critical database in manifest')
        reject_credentials(path / 'manifest.json')
        all_paths = list(path.rglob('*'))
        if any(p.is_symlink() for p in all_paths):
            raise BackupError('Backup contains symlinks')
        actual_files = {p.relative_to(path).as_posix() for p in all_paths if not p.is_dir()}
        if actual_files != expected:
            raise BackupError(f'Missing/extra files: {sorted(actual_files ^ expected)}')
        return manifest
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError) as error:
        raise BackupError(f'Invalid backup {path}: {error}') from error


def list_backups(output=None, *, verify=False):
    root = backup_directory(output)
    results = []
    if not root.exists():
        return results
    for path in sorted(root.glob('autot-*'), reverse=True):
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            manifest = verify_backup(path) if verify else read_manifest(path)
            results.append(dict(path=str(path), completed_at=manifest['completed_at'],
                                version=manifest['version'], broker_history_included=BROKER in manifest.get('optional_databases', []),
                                operational_consistency=manifest.get('operational_consistency', 'online_per_database'),
                                broker_execution_after_restore='BLOCKED',
                                verification='valid' if verify else 'verified at creation; not rechecked'))
        except (OSError, ValueError, KeyError, TypeError) as error:
            results.append(dict(path=str(path), verification='invalid', error=str(error)))
    return sorted(results, key=lambda r: r.get('completed_at', ''), reverse=True)


def restore_backup(path, destination):
    """Restore only to a new directory; never replace any live data or lock inode."""
    from autot import deployment
    from autot.daily_scanner import active
    server = not deployment.local()
    if server:
        config = deployment.configuration()
        target = Path(destination)
        # mkdir(parents=True) can create ancestors before traversing '..'.
        if (not target.is_absolute() or target.resolve() != target
                or target.is_relative_to(config.backups) or target.is_relative_to(PROJECT_ROOT)):
            raise BackupError('Server restore requires a canonical destination outside backups and code.')
    destination = Path(destination).expanduser().absolute()
    if any(p.is_symlink() for p in [destination, *destination.parents]):
        raise BackupError('Unsafe symlink in restore destination')
    live = data_dir().resolve()
    backup_path = Path(path).resolve()
    if deployment.overlaps_ownership(destination.resolve()):
        raise BackupError('Restore destination overlaps host ownership storage.')
    if destination.resolve().is_relative_to(backup_path) or backup_path.is_relative_to(destination.resolve()):
        raise BackupError('Restore destination overlaps the backup; choose a separate directory.')
    if destination.resolve().is_relative_to(live) or live.is_relative_to(destination.resolve()):
        raise BackupError('Restore destination overlaps live AUTOT_DATA_DIR; choose a separate new directory.')
    for relative, kinds in {
        'paper_trading/ledger.sqlite3': ('monitor', 'update', 'notifications'),
        'scanner/scans.sqlite3': ('scan', 'scheduler', 'submission', 'notifications'),
    }.items():
        if any(active(destination / relative, kind) for kind in kinds):
            raise BackupError('Active service lock at restore destination')
    if destination.exists() or destination.is_symlink():
        raise BackupError('Restore destination already exists; in-place/force restore is not supported.')
    manifest = verify_backup(path)
    original_root = Path(manifest['source_data_dir']).resolve()
    if destination.resolve().is_relative_to(original_root) or original_root.is_relative_to(destination.resolve()):
        raise BackupError('Restore destination overlaps the recorded production source directory')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.autot-restore-', dir=destination.parent) as temporary:
        stage = Path(temporary)
        for relative in ['manifest.json', *(['manifest.sha256'] if manifest['version'] == 2 else []), *(e['path'] for e in manifest['files'])]:
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(safe_file(Path(path), relative), target)
        if verify_backup(stage) != manifest:
            raise BackupError('Backup changed during restore.')
        manifest_hash = digest(stage / 'manifest.json')
        (stage / 'manifest.json').unlink()
        (stage / 'manifest.sha256').unlink(missing_ok=True)
        from autot.broker.recovery import write_recovery_marker
        write_recovery_marker(stage, manifest, manifest_hash)
        # This is only a denial. Never restore a host journal or positive grant.
        if server or any(row['path'] == deployment.FENCE for row in manifest.get('inventory', [])):
            (stage / deployment.FENCE).touch(exist_ok=False)
        for file in stage.rglob('*'):
            if file.is_file():
                file.chmod(0o600)
        fsync_tree(stage)
        # Reserve with mkdir (exclusive); never replace an existing destination.
        destination.mkdir(mode=0o700)
        try:
            stage.rename(destination)
            fd = os.open(destination.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except BaseException:
            if not stage.exists() and destination.exists():
                destination.rename(stage)
            elif not any(destination.iterdir()):
                destination.rmdir()
            raise
    return dict(destination=str(destination), broker_execution='BLOCKED', services_started=False, restored=[e['path'] for e in manifest['files']])


def prune_backups(output=None, *, keep=14, days=30, dry_run=False):
    from autot.deployment import require_operation
    require_operation()
    if keep < 1 or days < 0:
        raise BackupError('Retention requires keep >= 1 and days >= 0')
    root = backup_directory(output)
    with repository_lock(root):
        require_operation()
        records = list_backups(root, verify=True)
        valid = [r for r in records if r['verification'] == 'valid']
        cutoff = utcnow() - timedelta(days=days)
        candidates = [r['path'] for r in valid[keep:]
                      if datetime.fromisoformat(r['completed_at']) < cutoff]
        if not dry_run:
            for candidate in candidates:
                shutil.rmtree(candidate)
    return dict(dry_run=dry_run, candidates=candidates, kept=len(records)-len(candidates))


def backup_health(*, now=None):
    now = now or utcnow()
    result = dict(destination=str(backup_directory()), last_successful_backup=None,
                  age_seconds=None, verification='unknown', warning=None)
    try:
        records = list_backups()
        usable = [r for r in records if r['verification'] != 'invalid']
        if usable:
            latest = usable[0]
            age = (now - datetime.fromisoformat(latest['completed_at'])).total_seconds()
            result.update(last_successful_backup=latest['completed_at'], age_seconds=age,
                          verification=latest['verification'])
            manifest = read_manifest(latest['path'])
            protected = set(manifest['required_databases']) | set(manifest.get('optional_databases', []))
            missing = [r for r in OPTIONAL_DATABASES if (data_dir() / r).exists() and r not in protected]
            result['advisory_databases_not_in_latest_backup'] = missing
            if missing:
                result['warning'] = 'Latest backup omits existing advisory evidence: ' + ', '.join(missing)
            if age > 48 * 3600 or age < -30:
                result['warning'] = 'Latest backup is stale (over 48 hours) or has a future timestamp.'
        else:
            result['warning'] = 'No successful backup found.'
        if any(r['verification'] == 'invalid' for r in records):
            result['warning'] = 'Invalid backup metadata found; run verify-backup.'
    except (OSError, ValueError, KeyError, TypeError) as error:
        result['warning'] = f'Backup information unavailable: {error}'
    return result
