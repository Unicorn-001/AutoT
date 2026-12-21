"""Pinned local broker identity. Adoption records evidence but never authorizes orders.

Account verification and audited authorization belong to a later milestone. No state
accepted here can unlock execution. File identity detects accidental copying/replacement;
it is not a security boundary against privileged code forging all evidence.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

from autot.deployment import local_broker
from autot.runtime import data_dir

IDENTITY_FILES = ('runtime_identity.json', 'broker/identity.json')
TABLE = 'broker_runtime_identity'


def canonical(path):
    path = Path(path).absolute()
    if any(p.is_symlink() for p in (path, *path.parents)) or path.resolve() != path:
        raise ValueError('Broker identity requires canonical paths without symlinks')
    return path


def file_identity(path):
    path = canonical(path)
    info = path.stat()
    if not path.is_file() or info.st_nlink != 1:
        raise ValueError('Broker identity requires a regular, unaliased file')
    return {'device': info.st_dev, 'inode': info.st_ino}


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('Duplicate identity field')
            result[key] = value
        return result
    file_identity(path)
    value = json.loads(Path(path).read_text(), object_pairs_hook=unique)
    if not isinstance(value, dict):
        raise ValueError('Malformed broker identity')
    return value


@dataclass(frozen=True)
class ExecutionBinding:
    root: Path
    journal: Path
    paper: Path
    mode: str
    account_id: str | None
    environment_root: Path

    @classmethod
    def capture(cls, *, root=None, journal=None, paper=None, mode='demo', account_id=None):
        # Pin lexical absolute paths before any environment change. Validation must
        # reject aliases, rather than silently resolving them to a different root.
        root = Path(root if root is not None else data_dir()).absolute()
        return cls(root, Path(journal or root / 'broker/executions.sqlite3').absolute(),
                   Path(paper or root / 'paper_trading/ledger.sqlite3').absolute(),
                   mode, account_id, data_dir().absolute())


def validate_binding(binding):
    if not isinstance(binding, ExecutionBinding):
        raise ValueError('Explicit broker execution identity is required')
    if data_dir().absolute() != binding.environment_root:
        raise ValueError('Runtime environment changed after broker binding')
    for path in (binding.root, binding.journal, binding.paper):
        canonical(path)
    if not all(p.is_relative_to(binding.root) for p in (binding.journal, binding.paper)) or binding.journal == binding.paper:
        raise ValueError('Journal and paper ledger must be distinct files within the bound root')
    # Marker content is never an authorization. Its existence always blocks.
    marker = binding.root / 'broker/recovery.json'
    try:
        marker.lstat()
    except FileNotFoundError:
        pass
    else:
        raise ValueError('Restored environment remains quarantined')
    records = [read_json(binding.root / name) for name in IDENTITY_FILES]
    with closing(sqlite3.connect(binding.journal.as_uri() + '?mode=ro', uri=True)) as db:
        rows = db.execute('SELECT payload FROM broker_runtime_identity').fetchall()
    if len(rows) != 1:
        raise ValueError('Missing or ambiguous journal identity')
    records.append(json.loads(rows[0][0]))
    record = records[0]
    if any(r != record for r in records[1:]):
        raise ValueError('Runtime and journal identity evidence disagree')
    expected = dict(version=1, root=str(binding.root), journal=str(binding.journal),
                    paper=str(binding.paper), journal_file=file_identity(binding.journal),
                    paper_file=file_identity(binding.paper), mode=binding.mode,
                    account_id=binding.account_id, state='ADOPTION_REQUIRED', account_verified=False)
    if any(type(record.get(k)) is not type(v) or record[k] != v for k, v in expected.items()):
        raise ValueError('Broker identity is malformed, replaced, moved or inconsistent')
    for key in ('runtime_id', 'journal_id', 'adoption_id', 'operator', 'recorded_at'):
        if not isinstance(record.get(key), str) or not record[key]:
            raise ValueError('Incomplete broker identity evidence')
    for key in ('runtime_id', 'journal_id', 'adoption_id'):
        if str(UUID(record[key])) != record[key]:
            raise ValueError('Noncanonical broker identity identifier')
    if datetime.fromisoformat(record['recorded_at']).tzinfo is None:
        raise ValueError('Identity timestamp must include timezone')
    return record


@local_broker
def adopt_legacy(binding, *, operator, confirmed=False):
    """Explicit local adoption into BLOCKED inspection state; never invent history.

    No broker network access, no journal creation, no paper writes. Failure during
    multi-file publication leaves incomplete evidence, which always denies execution.
    """
    from autot.runtime_coordination import runtime_lock
    if confirmed is not True or not isinstance(operator, str) or not operator.strip():
        raise ValueError('Explicit adoption confirmation and operator are required')
    for path in (binding.root, binding.journal, binding.paper):
        canonical(path)
    if binding.account_id is not None and (not isinstance(binding.account_id, str) or not binding.account_id.strip()):
        raise ValueError('Account identity must be a nonempty public identifier or unknown')
    if binding.mode != 'demo' or binding.journal == binding.paper or not all(
            p.is_relative_to(binding.root) for p in (binding.journal, binding.paper)):
        raise ValueError('Invalid adoption binding')
    if binding.environment_root != data_dir().absolute() or binding.root != data_dir().absolute():
        raise ValueError('Adoption must use the explicitly selected runtime root')
    marker = binding.root / 'broker/recovery.json'
    if marker.exists() or marker.is_symlink():
        raise ValueError('Restored environments cannot be adopted as legacy installations')
    journal_file, paper_file = file_identity(binding.journal), file_identity(binding.paper)
    destinations = [binding.root / name for name in IDENTITY_FILES]
    if any(p.exists() or p.is_symlink() for p in destinations):
        raise ValueError('Identity evidence already exists; do not overwrite or repair automatically')
    with runtime_lock(exclusive=True), closing(sqlite3.connect(
            binding.journal.as_uri() + '?mode=rw', uri=True, timeout=0)) as db:
        from autot.deployment import require_local_broker
        require_local_broker()
        if data_dir().absolute() != binding.root:
            raise ValueError('Runtime changed before adoption.')
        db.execute('BEGIN IMMEDIATE')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'executions', 'execution_events'} <= tables or TABLE in tables:
            raise ValueError('Existing intact legacy journal required; identity must not already exist')
        if db.execute('PRAGMA integrity_check').fetchall() != [('ok',)]:
            raise ValueError('Journal integrity check failed')
        record = dict(version=1, runtime_id=str(uuid4()), journal_id=str(uuid4()),
                      adoption_id=str(uuid4()), root=str(binding.root), journal=str(binding.journal),
                      paper=str(binding.paper), journal_file=journal_file, paper_file=paper_file,
                      mode=binding.mode, account_id=binding.account_id, account_verified=False,
                      state='ADOPTION_REQUIRED', operator=operator.strip(),
                      recorded_at=datetime.now(timezone.utc).isoformat())
        raw = json.dumps(record, sort_keys=True)
        db.execute('CREATE TABLE broker_runtime_identity (singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT NOT NULL)')
        db.execute('INSERT INTO broker_runtime_identity VALUES (1,?)', (raw,))
        for action in ('UPDATE', 'DELETE'):
            db.execute(f"CREATE TRIGGER broker_identity_no_{action.lower()} BEFORE {action} ON broker_runtime_identity BEGIN SELECT RAISE(ABORT, 'Broker identity is immutable'); END")
        db.commit()
        for path in destinations:
            canonical(path.parent)
            path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'w') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    return dict(state='BLOCKED_ADOPTION_REQUIRED', runtime_id=record['runtime_id'],
                journal_id=record['journal_id'], execution_authorized=False)
