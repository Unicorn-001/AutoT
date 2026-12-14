"""Explicit synthetic legacy journals; never create production execution history."""
import sqlite3
from autot.runtime import data_dir
from autot.broker.execution_store import ExecutionStore


def legacy_journal(path=None):
    path = path or data_dir() / 'broker/executions.sqlite3'
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE IF NOT EXISTS executions (
                intent_key TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
                paper_trade_id TEXT NOT NULL UNIQUE, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS execution_events (
                event_id INTEGER PRIMARY KEY, intent_key TEXT NOT NULL,
                recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, payload TEXT NOT NULL);
        ''')
    return ExecutionStore(path)
