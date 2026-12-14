"""Append-only evidence; scanner reads cannot modify historical results."""
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from autot.runtime_coordination import coordinated

from autot.runtime import data_dir
from autot.broad_market_context.service import collect, timestamp


class BroadMarketStore:
    @coordinated
    def __init__(self, path=None):
        self.path = Path(path) if path else data_dir() / 'broad_market_context' / 'assessments.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS assessments (assessment_id TEXT PRIMARY KEY, '
                       'scanner_run_id TEXT, opportunity_id TEXT, assessed_at TEXT NOT NULL, payload TEXT NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS broad_opportunity ON assessments(scanner_run_id, opportunity_id)')

    @coordinated
    def save(self, assessment):
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO assessments VALUES (?,?,?,?,?)',
                (assessment['assessment_id'], assessment['scanner_run_id'], assessment['opportunity_id'],
                 assessment['assessed_at'], json.dumps(assessment, allow_nan=False)))
        return assessment

    @coordinated
    def history(self, run_id, opportunity_id):
        with sqlite3.connect(self.path) as db:
            return [json.loads(r[0]) for r in db.execute(
                'SELECT payload FROM assessments WHERE scanner_run_id=? AND opportunity_id=? ORDER BY rowid DESC',
                (run_id, str(opportunity_id)))]


def assess_opportunity(run_id, opportunity_index, *, store=None, scanner_path=None, **kwargs):
    path = Path(scanner_path) if scanner_path else data_dir() / 'scanner' / 'scans.sqlite3'
    with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
        row = db.execute('SELECT result FROM scan_runs WHERE scan_run_id=?', (run_id,)).fetchone()
    if row is None or row[0] is None:
        raise ValueError('Persisted scanner result is unavailable')
    saved = json.loads(row[0])
    opportunities = saved['outputs']['trade_opportunities']
    if type(opportunity_index) is not int or not 0 <= opportunity_index < len(opportunities):
        raise ValueError('Scanner opportunity is unavailable')
    opportunity = opportunities[opportunity_index]
    result = collect(symbol=opportunity.get('symbol'), side=opportunity.get('signal'), scanner_run_id=run_id,
                     opportunity_id=str(opportunity_index), **kwargs)
    result['original_opportunity'] = deepcopy(opportunity)
    result['signal_context'] = deepcopy(saved.get('paper_signal_context', {}).get(opportunity.get('symbol'), {}))
    return (store or BroadMarketStore()).save(result)


def link_outcomes(assessment, trades):
    """Pure join over existing analytics trade snapshots, never a ledger write.

    Require exact original evidence and signal identity. Keep every matching intent
    (including research), with timing and profile labels; never pool outcomes here.
    """
    context = assessment.get('signal_context', {})
    signal = timestamp(context.get('signal_time'))
    assessed = timestamp(assessment.get('assessed_at'))
    if signal is None or assessed is None or not assessment.get('original_opportunity'):
        return []
    matches = []
    for trade in trades:
        if (trade.get('original_opportunity') != assessment['original_opportunity'] or
                timestamp(trade.get('signal_time')) != signal or trade.get('market') != context.get('market') or
                trade.get('symbol') != assessment['symbol'] or trade.get('side') != assessment['side']):
            continue
        created = timestamp(trade.get('created_at'))
        matches.append(dict(assessment_id=assessment['assessment_id'],
            **{k: trade.get(k) for k in ('trade_id', 'status', 'mode', 'currency', 'realized_pnl', 'closed_at',
                                       'strategy_profile_id', 'strategy_profile_version', 'strategy_config_hash')},
            timing='PRE_CONFIRMATION' if created and signal <= assessed <= created else 'POST_CONFIRMATION_OR_UNKNOWN',
            market_regime_at_assessment=assessment['market_regime'], alignment=assessment['alignment'],
            component_states={s: c['state'] for s, c in assessment['components'].items()}))
    return matches
