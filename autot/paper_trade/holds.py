"""Explicit operational isolation, independent of execution state and recovery."""
import json

from autot.paper_trade import audit
from autot.paper_trade.locking import database_lock


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS paper_trade_holds (
        trade_id TEXT PRIMARY KEY REFERENCES trades(trade_id),
        active INTEGER NOT NULL CHECK(active IN (0,1)), record TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS paper_hold_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        authorization_key TEXT NOT NULL UNIQUE,
        trade_id TEXT NOT NULL REFERENCES trades(trade_id),
        action TEXT NOT NULL CHECK(action IN ('HOLD','RELEASE')),
        revision_before INTEGER NOT NULL, revision_after INTEGER NOT NULL,
        reason TEXT NOT NULL, authorized_by TEXT NOT NULL, recorded_at TEXT NOT NULL)''')
    for action in ('UPDATE', 'DELETE'):
        db.execute(f'''CREATE TRIGGER IF NOT EXISTS paper_hold_events_no_{action.lower()}
            BEFORE {action} ON paper_hold_events BEGIN
            SELECT RAISE(ABORT, 'Hold events are append-only'); END''')


def current(db, trade_id):
    row = db.execute('SELECT record FROM paper_trade_holds WHERE trade_id=? AND active=1',
                     (trade_id,)).fetchone()
    return json.loads(row[0]) if row else None


def authorize(ledger, trade_id, *, expected_revision, action, reason, authorized_by,
              authorization_key, confirmed=False):
    """Trusted local operator boundary; confirmation is never inferred by workers."""
    from autot.paper_trade.ledger import ConcurrentUpdate
    if confirmed is not True:
        raise ValueError('Explicit user confirmation is required.')
    if action not in ('HOLD', 'RELEASE'):
        raise ValueError('Unknown hold action.')
    if type(expected_revision) is not int or expected_revision < 0:
        raise ValueError('A reviewed trade revision is required.')
    if any(not isinstance(v, str) or not v.strip() or len(v) > 2000
           for v in (reason, authorized_by, authorization_key)):
        raise ValueError('Hold reason, operator and authorization key are required.')
    reason, authorized_by = reason.strip(), authorized_by.strip()
    # Serializes the full provider/execution cycle, so a completed authorization
    # cannot race a previously selected trade into a provider request.
    with database_lock(ledger.path, 'update'), ledger.connection() as db:
        db.execute('BEGIN IMMEDIATE')
        previous = db.execute('SELECT * FROM paper_hold_events WHERE authorization_key=?',
                              (authorization_key,)).fetchone()
        if previous:
            expected = (trade_id, action, expected_revision, reason, authorized_by)
            if tuple(previous[k] for k in ('trade_id', 'action', 'revision_before', 'reason', 'authorized_by')) != expected:
                raise ValueError('Authorization key is already bound to a different request.')
            return {k: previous[k] for k in previous.keys() if k != "event_id"}
        row = db.execute('SELECT * FROM trades WHERE trade_id=?', (trade_id,)).fetchone()
        if row is None:
            raise ValueError('Paper trade not found.')
        if row['revision'] != expected_revision:
            raise ConcurrentUpdate('Stale hold authorization; review the current trade revision.')
        trade = ledger.decode(row)
        if trade['status'] != 'PENDING_ENTRY' or trade.get('fill_price') is not None:
            raise ValueError('Only pending, unfilled paper trades can be held or released.')
        held = current(db, trade_id)
        if bool(held) == (action == 'HOLD'):
            raise ValueError('Trade is already held.' if held else 'Trade is not held.')
        record = dict(trade_id=trade_id, action=action, revision_before=expected_revision,
                      revision_after=expected_revision + 1, reason=reason,
                      authorized_by=authorized_by, recorded_at=audit.timestamp(),
                      authorization_key=authorization_key)
        db.execute('INSERT INTO paper_trade_holds VALUES (?, ?, ?) '
                   'ON CONFLICT(trade_id) DO UPDATE SET active=excluded.active, record=excluded.record',
                   (trade_id, int(action == 'HOLD'), json.dumps(record)))
        db.execute('UPDATE trades SET revision=revision+1 WHERE trade_id=?', (trade_id,))
        db.execute('INSERT INTO paper_hold_events (' + ','.join(record) + ') VALUES (' +
                   ','.join('?' for _ in record) + ')', tuple(record.values()))
        return record
