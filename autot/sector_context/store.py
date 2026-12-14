"""Separate append-only evidence with read-only scanner and outcome linkage."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
from autot.runtime_coordination import coordinated

from autot.runtime import data_dir
from autot.broad_market_context.store import BroadMarketStore, link_outcomes as broad_link_outcomes
from autot.sector_context.service import collect


class SectorStore(BroadMarketStore):
    @coordinated
    def __init__(self, path=None):
        super().__init__(path or data_dir() / 'sector_context' / 'assessments.sqlite3')
        with sqlite3.connect(self.path) as db:
            for action in ('UPDATE', 'DELETE'):
                db.execute(f'CREATE TRIGGER IF NOT EXISTS sector_no_{action.lower()} BEFORE {action} ON assessments '
                           "BEGIN SELECT RAISE(ABORT, 'Sector assessments are append-only'); END")


def assess_opportunity(run_id, opportunity_index, *, store=None, scanner_path=None, **kwargs):
    path = Path(scanner_path) if scanner_path else data_dir() / 'scanner' / 'scans.sqlite3'
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        row = db.execute('SELECT result FROM scan_runs WHERE scan_run_id=?', (run_id,)).fetchone()
    if row is None or row[0] is None:
        raise ValueError('Persisted scanner result is unavailable')
    saved = json.loads(row[0])
    opportunities = saved['outputs']['trade_opportunities']
    if type(opportunity_index) is not int or not 0 <= opportunity_index < len(opportunities):
        raise ValueError('Scanner opportunity is unavailable')
    opportunity = opportunities[opportunity_index]
    # Current universe providers do not populate sector provenance. Accept only
    # explicit per-record metadata if a future trusted provider supplies it.
    records = saved.get('universe_metadata', {}).get('records', [])
    matches = [r for r in records if r.get('yahoo_symbol') == opportunity.get('symbol')]
    if 'mapping' not in kwargs and len(matches) == 1:
        r = matches[0]
        kwargs['mapping'] = dict(symbol=r['yahoo_symbol'], sector=r.get('sector'),
                                 source=r.get('sector_source'), classified_at=r.get('sector_classified_at'))
    result = collect(symbol=opportunity.get('symbol'), side=opportunity.get('signal'),
                     scanner_run_id=run_id, opportunity_id=str(opportunity_index), **kwargs)
    result['original_opportunity'] = deepcopy(opportunity)
    result['signal_context'] = deepcopy(saved.get('paper_signal_context', {}).get(opportunity.get('symbol'), {}))
    return (store or SectorStore()).save(result)


def link_outcomes(assessment, trades):
    # Reuse the exact equality, signal identity and temporal safeguards. The
    # projection is temporary; no fabricated broad-market regime is persisted.
    projection = dict(assessment, market_regime=None, components={
        'sector': assessment['sector_observation'], 'SPY': assessment['spy_observation']})
    linked = broad_link_outcomes(projection, trades)
    for row in linked:
        row.pop('market_regime_at_assessment')
        row.update(sector=assessment['mapping']['sector'],
                   relative_strength=assessment['relative_performance']['classification'],
                   rule_version=assessment['rule_version'], evidence_timing=assessment['evidence_timing'])
    return linked
