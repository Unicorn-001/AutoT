"""Load synthetic historical records without using prospective admission APIs."""
import json
from uuid import uuid4

from autot.paper_trade import audit
from autot.paper_trade.ledger import opportunity_identity


def historical_trade(ledger, key, snapshot, state):
    trade_id = str(uuid4())
    with ledger.connection() as db:
        db.execute('INSERT OR IGNORE INTO accounts VALUES (?, ?)',
                   (snapshot['currency'], snapshot['account_capital']))
        db.execute('INSERT INTO trades (trade_id, confirmation_key, snapshot, state, revision, opportunity_id, intent_key) '
                   'VALUES (?, ?, ?, ?, 0, ?, ?)',
                   (trade_id, key, json.dumps(snapshot), json.dumps(state), opportunity_identity(snapshot), 'fixture:' + key))
        trade = ledger.decode(db.execute('SELECT * FROM trades WHERE trade_id=?', (trade_id,)).fetchone())
        audit.append(db, trade, audit.event('AUDIT_BASELINE_CREATED', state, when=snapshot['created_at']),
                     revision_before=None, revision_after=0)
    return ledger.get(trade_id)
