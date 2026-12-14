"""Offline contracts for deterministic saved-opportunity explanations."""
from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from autot.application.opportunity_explanation_display import explain_opportunity
from tests.test_stock_analysis_display import snapshot, selector, analysis_card, APP


def combined(saved, row):
    return '\n'.join(text for group in explain_opportunity(saved, row).values() for text in group)


@pytest.mark.parametrize('side,difference', [('BUY', 3), ('SELL', -3)])
def test_saved_direction_qualification_and_conflicts(side, difference):
    opposite = 'SELL' if side == 'BUY' else 'BUY'
    saved = {'settings': {'quality_threshold': 72, 'benchmark_symbol': 'TEST'}}
    row = dict(signal=side, trade_quality_score=72, buy_votes=2, sell_votes=3,
               hold_votes=1, buy_score=0.1, sell_score=0.9, hold_score=0,
               ema_rsi_signal=side, macd_signal=opposite, bollinger_signal='HOLD',
               volume_confirmed=True, market_regime='RANGING',
               relative_strength_percent=difference, stock_return_percent=4,
               benchmark_return_percent=1, nearest_support=90, nearest_resistance=110,
               distance_to_support_percent=10, distance_to_resistance_percent=10,
               return_percent=-5, win_rate=0, total_trades=3)
    before = deepcopy((saved, row))
    groups = explain_opportunity(saved, row)
    text = combined(saved, row)
    assert f'Saved {side} trade quality 72 met the recorded minimum of 72' in text
    assert f'MACD: {opposite}' in text and 'Bollinger Bands: HOLD' in text
    assert 'Volume confirmation was recorded.' in text
    assert 'Saved market regime: Ranging' in text
    assert f'3 percentage points {"above" if side == "BUY" else "below"}' in text
    assert '(TEST)' in text and '90.00' in text and '110.00' in text
    assert 'return -5.00%, win rate 0.00%, trade count 3' in text
    assert 'confidence-weighted scores, not a simple vote majority' in text
    assert 'Historical performance is not a forecast' in text
    assert 'weak downward trend' in text and 'unlimited price movement' in text
    assert len(groups) == 3 and (saved, row) == before


@pytest.mark.parametrize('row', [{}, dict(volume_strength_label='NO_VOLUME_DATA',
    volume_confirmed=False, relative_strength_label='INVALID_START_PRICE',
    relative_strength_percent=0, nearest_support=0, nearest_resistance=0,
    return_percent='invalid', win_rate=float('inf'), total_trades=-1)])
def test_unavailable_evidence_is_explicit(row):
    text = combined({'settings': {'quality_threshold': None}}, row)
    for phrase in ('Qualification comparison: Unavailable', 'Volume confirmation: Unavailable',
                   'Relative performance: Unavailable', 'Saved market regime: Unavailable',
                   'Saved support: Unavailable', 'return Unavailable, win rate Unavailable, trade count Unavailable',
                   'Missing votes are not HOLD or zero'):
        assert phrase in text
    assert 'met the' not in text


@pytest.mark.parametrize('quality,threshold,phrase', [
    (69, 70, 'do not establish a qualifying'), (70, 70, 'met the recorded minimum'),
    (float('nan'), 70, 'Qualification comparison: Unavailable'),
    (80, 'invalid', 'Qualification comparison: Unavailable'),
])
def test_threshold_comparison(quality, threshold, phrase):
    assert phrase in combined({'settings': {'quality_threshold': threshold}},
                              {'signal': 'BUY', 'trade_quality_score': quality})


def test_zero_and_missing_are_distinct():
    row = dict(signal='SELL', trade_quality_score=80, buy_votes=0, hold_votes=0,
               sell_votes=0, volume_confirmed=False, relative_strength_percent=0,
               return_percent=0, win_rate=0, total_trades=0)
    text = combined({}, row)
    assert 'legacy scanner minimum (no threshold saved)' in text
    assert 'All recorded vote counts are zero' in text
    assert 'Volume confirmation was recorded as No' in text
    assert '0 percentage points equal to' in text
    assert 'return 0.00%, win rate 0.00%, trade count 0' in text


def test_explanations_follow_cards_navigation_and_snapshot(monkeypatch):
    from autot.application.scan_store import ScanStore
    saved = snapshot()
    rows = saved['outputs']['trade_opportunities']
    rows[0].update(volume_confirmed=True, trend_strength_score=10)
    rows[1].update(volume_confirmed=False, trend_strength_score=90)
    before = deepcopy(saved)
    monkeypatch.setattr(ScanStore, 'latest', lambda self: saved)
    app = AppTest.from_file(APP).run().button(key='nav:Scanner').click().run()
    assert any('Volume confirmation was recorded.' in t.value for t in app.text)
    analysis_card(app, 1).click().run()
    for workspace in ('Home', 'Settings', 'Scanner'):
        app.button(key='nav:' + workspace).click().run()
        assert not app.exception
    assert selector(app).value == 1
    assert any('Volume confirmation was recorded as No' in t.value for t in app.text)
    assert app.get('progress')[-1].proto.value == 90
    assert saved == before
    assert all(not e.proto.expanded for e in app.expander if e.label in (
        'Beginner guide — explain this saved opportunity',
        'Technical overview — scores, votes and history', 'Understand this opportunity'))
    old_key = selector(app).key
    saved['scan_run_id'] = 'replacement'
    app.run()
    assert not app.exception and selector(app).key != old_key and selector(app).value == 0
    assert any('Volume confirmation was recorded.' in t.value for t in app.text)
