"""Supervised ownership evidence. Nothing in this module admits execution."""
from contextlib import closing, contextmanager, ExitStack
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat

from autot import backup, deployment
from autot.broker.identity import file_identity, read_json
from autot.runtime_inventory import DATABASES, OPTIONAL_DATABASES, inventory

JOURNAL = deployment.OWNERSHIP
MACHINE = Path('/etc/machine-id')
# No configuration, caller or environment switch enables production writes.
_WRITES_ENABLED = False
GENESIS = '0' * 64
RECOVERY = 'broker/recovery.json'


def _require(condition):
    if not condition:
        raise deployment.Refused('Host ownership evidence or approval refused.')


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _host():
    machine = MACHINE.read_text().strip()
    _require(re.fullmatch('[0-9a-f]{32}', machine) and int(machine, 16))
    return _hash(['autot-host-v1', machine])


def _directory(path):
    info = path.stat()
    return [str(path), info.st_dev, info.st_ino]


def _binding(root):
    # Use the manager's root identity and the same unaliased files as V2.
    files = {}
    for row in inventory(root):
        if row['included']:
            path = root / row['path']
            files[row['path']] = [file_identity(path), backup.digest(path) if row['kind'] == 'file' else None]
    return _hash([_directory(root), files])


def _snapshot(root):
    # Hash the committed SQLite image including WAL frames, one store at a
    # time, while snapshot_barrier excludes writers. Ignore reader sidecars.
    images = {}
    for name in DATABASES | OPTIONAL_DATABASES:
        if (root / name).exists():
            with closing(backup.readonly(root / name)) as db:
                images[name] = hashlib.sha256(db.serialize()).hexdigest()
    return _hash([_binding(root), images])


def _private(path, directory=False):
    info = path.lstat()
    _require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == (0o700 if directory else 0o600))
    _require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1)


@contextmanager
def _locked(config, *, write=False):
    _private(JOURNAL, True)
    _require(JOURNAL.resolve(strict=True) == JOURNAL)
    for path in (deployment.PROJECT_ROOT, config.runtime, config.backups):
        _require(not JOURNAL.is_relative_to(path) and not path.is_relative_to(JOURNAL))
    fd = os.open(JOURNAL, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if write else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        _require(os.path.samestat(os.fstat(fd), JOURNAL.lstat()))
        yield fd
    finally:
        os.close(fd)


def maintenance_active(event):
    return bool(event and 'maintenance' in event and event['maintenance']['phase'] != 'released')


def _check_transition(last, event):
    _require(re.fullmatch('[A-Za-z0-9_-]{1,48}', event['operator'])
             and datetime.fromisoformat(event['time']).tzinfo is not None
             and re.fullmatch('[0-9a-f]{64}', event['runtime'])
             and isinstance(event['transfer'], dict))
    prior = last['state'] if last else None
    state = event['state']
    if state == 'retired':
        _require(re.fullmatch('[0-9a-f]{64}', event['snapshot']))
    else:
        _require(event['snapshot'] is None)
    if 'maintenance' in event:
        from autot.maintenance import check_event
        check_event(last, event)
        return
    _require(not maintenance_active(last) or state == 'revoked')
    if state == 'enrolled':
        _require(not last and not event['transfer'])
    elif state == 'accepted':
        receipt = event['transfer']
        _require(prior in (None, 'sealed') and receipt['to'] == event['host']
                 and receipt['from'] != event['host'] and receipt['target_head'] == event['previous'])
        if last:
            _require(receipt['from'] == last['transfer']['to']
                     and receipt['parent'] == last['transfer']['manifest']
                     and event['runtime'] != last['runtime'])
    else:
        _require(last and event['runtime'] == last['runtime'])
        if state == 'sealed':
            receipt = event['transfer']
            _require(prior == 'retired' and receipt['from'] == event['host']
                     and receipt['to'] != event['host'] and receipt['retirement'] == event['previous']
                     and receipt['parent'] == last['transfer'].get('manifest', GENESIS))
        else:
            _require(state in ('retired', 'revoked') and prior in ('enrolled', 'accepted')
                     and event['transfer'] == last['transfer'])
    if event['transfer']:
        _require(set(event['transfer']) == {'from', 'to', 'target_head', 'parent', 'manifest', 'retirement'})
        for value in event['transfer'].values():
            _require(re.fullmatch('[0-9a-f]{64}', value))


def _history(*, publishing=None):
    host = _host()
    files = sorted(JOURNAL.iterdir())
    last, head = None, GENESIS
    if publishing is not None:
        pending = JOURNAL / '.pending'
        _private(pending)
        _require(pending.read_text() == publishing)
        files.remove(pending)
    if files:
        witness = JOURNAL / 'HEAD'
        _private(witness)
        files.remove(witness)
        _require(files)
        for index, path in enumerate(files):
            _require(path.name == f'{index:08d}.json')
            _private(path)
            event = read_json(path)
            _require(set(event) - {'maintenance'} == {'state', 'host', 'runtime', 'journal', 'previous', 'operator',
                                    'time', 'transfer', 'file', 'snapshot'})
            _require(event['previous'] == head and event['host'] == host
                     and event['journal'] == _directory(JOURNAL) and event['file'] == file_identity(path))
            _check_transition(last, event)
            head, last = _hash(event), event
        _require(witness.read_text() == head)
    return last, head, len(files)


def _save(path, content):
    with path.open('x') as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(content())
        handle.flush()
        os.fsync(handle.fileno())


def _append(fd, event, index):
    # An incomplete event or stale HEAD invalidates the entire journal.
    path = JOURNAL / f'{index:08d}.json'

    def encode():
        event['file'] = file_identity(path)
        return json.dumps(event, sort_keys=True)

    _save(path, encode)
    # Keep a separate veto until the new HEAD is durably published. If a
    # crash resurrects the veto after unlink, recovery fails closed.
    pending = JOURNAL / '.pending'
    _save(pending, lambda: _hash(event))
    os.fsync(fd)
    replacement = JOURNAL / '.next'
    _save(replacement, lambda: _hash(event))
    replacement.replace(JOURNAL / 'HEAD')
    os.fsync(fd)
    _require(os.path.samestat(os.fstat(fd), JOURNAL.lstat()))
    # Maintenance revalidates held reservations and the newly persisted
    # evidence before removing this veto. Ordinary readers always reject it.
    if 'maintenance' not in event:
        pending.unlink()


def observe(config):
    """Read only. Do not return paths, raw IDs, operator labels or exception text."""
    migration = 'restored inactive' if (config.runtime / RECOVERY).exists() else 'no restore detected'
    result = dict(activation_evidence='invalid or inconsistent', migration=migration)
    try:
        try:
            JOURNAL.lstat()
        except FileNotFoundError:
            result.update(activation_evidence='missing')
            return result
        with _locked(config):
            last, _, _ = _history()
            if not last:
                result.update(activation_evidence='missing')
            elif last['runtime'] == _binding(config.runtime) and deployment.fenced():
                from autot.maintenance import describe
                result.update(describe(config, last))
                state = last['state']
                result.update(activation_evidence=state, migration={
                    'enrolled': 'original', 'accepted': 'handover recorded',
                    'retired': 'source retired', 'sealed': 'source retired, backup sealed',
                    'revoked': 'revoked',
                }[state])
    except Exception:
        pass
    return result


def _compare_restore(root, path, receipt):
    manifest = backup.verify_backup(path)
    marker = read_json(root / RECOVERY)
    _require(manifest['version'] == 2 and manifest['operational_consistency'] == 'quiescent_sqlite'
             and marker['backup_completed_at'] == manifest['completed_at']
             and marker['broker_history_included'] is manifest['broker_recovery']['history_included']
             and marker['manifest_sha256'] == receipt['manifest'] == backup.digest(path / 'manifest.json'))
    context = {key: value for key, value in receipt.items() if key != 'manifest'}
    _require(manifest.get('handover_commitment') == _hash(context))
    expected = {e['path']: e['sha256'] for e in manifest['files'] if e['path'] != RECOVERY}
    _require(set(expected) | {RECOVERY} == {row['path'] for row in inventory(root) if row['included']})
    for name, digest in expected.items():
        # A committed WAL can change records without changing the main file.
        for suffix in ('-wal', '-journal'):
            sidecar = root / (name + suffix)
            _require(not sidecar.exists() or sidecar.stat().st_size == 0)
        _require(backup.digest(root / name) == digest)


def transition(state, *, operator, approval, stopped_and_fenced=False,
               target=None, receipt=None, verified_set=None):
    """Offline rehearsal only. Approval binds action, runtime and handover evidence."""
    from autot import service_manager
    from autot.application.server_preflight import preflight
    _require(_WRITES_ENABLED and os.environ.get(deployment.REQUIRED) == '1')
    config = deployment.configuration()
    _require(config and preflight()['passed'])
    root = config.runtime
    with _locked(config, write=True) as fd, ExitStack() as reservations:
        last, head, index = _history()
        _require(not maintenance_active(last) or state == 'revoked')
        binding = _binding(root)
        if state != 'revoked':
            service_manager.require_quiet(service_manager.report())
        _require(re.fullmatch('[A-Za-z0-9_-]{1,48}', operator))
        host = _host()
        _require(approval == _hash([operator, host, state, binding, head, target, receipt]))
        transfer = last['transfer'] if last else {}
        event = dict(state=state, host=host, runtime=binding, journal=_directory(JOURNAL),
                     previous=head, operator=operator, time=backup.utcnow().isoformat(), transfer=transfer, snapshot=None)
        if state in ('accepted', 'retired'):
            # Keep the stores reserved through the journal commit.
            databases = [name for name in DATABASES | OPTIONAL_DATABASES if (root / name).exists()]
            reservations.enter_context(backup.snapshot_barrier(root, databases, backup.supplemental(root), True))
        if state == 'enrolled':
            _require(not (root / RECOVERY).exists() and not deployment.fenced() and not last)
            with (root / deployment.FENCE).open('x') as fence:
                os.fsync(fence.fileno())
            directory = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        elif state == 'accepted':
            _require(stopped_and_fenced is True and deployment.fenced() and receipt and verified_set)
            _compare_restore(root, Path(verified_set), receipt)
            event['transfer'] = dict(receipt)
        else:
            _require(last and last['runtime'] == binding and deployment.fenced())
            if state in ('retired', 'sealed'):
                _require(stopped_and_fenced is True)
            if state == 'retired':
                event['snapshot'] = _snapshot(root)
            if state == 'sealed':
                _require(last['state'] == 'retired' and isinstance(target, tuple) and len(target) == 2
                         and target[0] != host and all(re.fullmatch('[0-9a-f]{64}', v) for v in target))
                context = {'from': host, 'to': target[0], 'target_head': target[1],
                           'parent': transfer.get('manifest', GENESIS), 'retirement': head}

                def commitment(source):
                    _require(source == root and _snapshot(source) == last['snapshot'])
                    return _hash(context)

                saved = backup._create_backup(quiescent=True, _handover=commitment)
                path = Path(saved['path'])
                manifest = backup.verify_backup(path)
                _require(_hash(manifest) == _hash(saved['manifest']) and manifest['source_data_dir'] == str(root)
                         and manifest.get('handover_commitment') == _hash(context))
                event['transfer'] = dict(context, manifest=backup.digest(path / 'manifest.json'))
        _check_transition(last, event)
        _require(deployment.configuration() == config and _host() == event['host']
                 and os.environ.get(deployment.REQUIRED) == '1' and not deployment.broker_configured())
        _require(_binding(root) == binding and os.path.samestat(os.fstat(fd), JOURNAL.lstat()))
        _append(fd, event, index)
        return event
