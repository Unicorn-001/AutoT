"""Separate broker journal. Intent is durable before network submission."""
import json
from autot.runtime_coordination import coordinated_context, coordinated
from contextlib import contextmanager, closing
from pathlib import Path
import sqlite3
from autot.runtime import data_dir


def encode(value):
    return json.dumps(value, default=str, allow_nan=False)


class ExecutionStore:
    @coordinated
    def __init__(self, path=None):
        from .identity import canonical
        from .etoro.client import BrokerError
        self.path = canonical(Path(path) if path else data_dir() / 'broker' / 'executions.sqlite3')
        if not self.path.is_file():
            raise BrokerError('Broker recovery quarantine: journal missing; explicit history recovery is required. No empty journal was created.')
        with closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not {'executions', 'execution_events'} <= tables:
                raise ValueError('Broker journal schema missing; recover execution history before initialization.')

    @contextmanager
    @coordinated_context
    def connect(self):
        from .identity import canonical
        canonical(self.path)
        # mode=rw never creates a missing journal, even for an existing store object.
        db = sqlite3.connect(self.path.as_uri() + '?mode=rw', uri=True, timeout=15)
        try:
            with db:
                yield db
        finally:
            db.close()

    def all(self):
        with self.connect() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT payload FROM executions ORDER BY rowid DESC')]

    def get(self, key):
        with self.connect() as db:
            row = db.execute('SELECT payload FROM executions WHERE intent_key=?', (key,)).fetchone()
        if not row:
            raise ValueError('Broker execution not found.')
        return json.loads(row[0])

    def update(self, key, changes):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT payload FROM executions WHERE intent_key=?', (key,)).fetchone()
            record = json.loads(row[0])
            record.update(changes)
            db.execute('UPDATE executions SET payload=? WHERE intent_key=?', (encode(record), key))
            db.execute('INSERT INTO execution_events(intent_key,payload) VALUES (?,?)', (key, encode(changes)))
        return record
