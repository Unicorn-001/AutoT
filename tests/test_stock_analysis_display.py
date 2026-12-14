"""Offline Phase 2C contracts; all runtime storage is isolated by conftest."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autot.application.stock_analysis_display import (
    analysis_identity, qualification_threshold, trade_chart, trade_levels,
)
from autot.application.scan_display import qualification_explanation
from tests.test_paper_web import saved_scan, ui, button

APP = str(Path(__file__).resolve().parents[1] / 'web_app.py')


def row(side='BUY'):
    return dict(symbol='Z', signal=side, entry_price='125.123456789123456789',
                stop_loss='120.11851851755851851744' if side == 'BUY' else '130.12839506068839506056',
                take_profit='140.13827160381827160368' if side == 'BUY' else '110.10864197442864197432',
                risk_reward_ratio='3.00000000000000000001', trade_quality_score=83.33333,
                confidence=0, agreement=72.12345, market_regime='RANGING', score=12.3456789)


def snapshot():
    saved = saved_scan()
    rows = [row(), dict(row('SELL'), symbol='A'), dict(row(), symbol='LAST')]
    saved['outputs'] = dict(symbols=['Z', 'A', 'LAST'], results=rows, ranked_results=rows,
                            top_results=rows, trade_opportunities=rows)
    saved['completed_at'] = '2026-12-01T12:00:00+00:00'
    return saved


def body(saved):
    from autot.application.scan_display import render_scan_results
    render_scan_results(saved)


def selector(app):
    return next(s for s in app.selectbox if s.label == 'Inspect saved opportunity')


@pytest.mark.parametrize('side,labels,stop,target', [
    ('BUY', ['Stop loss', 'Reference', 'Target'], '-4', '12'),
    ('SELL', ['Target', 'Reference', 'Stop loss'], '4', '-12'),
])
def test_directional_geometry_and_percentage_presentation(side, labels, stop, target):
    saved = snapshot()
    saved['outputs']['trade_opportunities'] = [row(side)]
    levels = trade_levels(row(side))
    assert [label for label, _ in levels['levels']] == labels
    assert [p for _, p in levels['levels']] == sorted(p for _, p in levels['levels'])
    assert levels['stop_change'] == Decimal(stop)
    assert levels['target_change'] == Decimal(target)
    spec = trade_chart(levels)
    assert spec['encoding']['x']['scale']['zero'] is False
    assert [p['saved_price'] for p in spec['data']['values']] == [str(p) for _, p in levels['levels']]
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception
    texts = [t.value for t in app.text]
    assert f'Stop distance: 4.00% · {"below" if side == "BUY" else "above"} reference ({Decimal(stop):+.2f}%)' in texts
    assert f'Target distance: 12.00% · {"above" if side == "BUY" else "below"} reference ({Decimal(target):+.2f}%)' in texts
    assert 'Risk/reward ratio: 3.00 | Historical saved prices, not live quotes.' in [c.value for c in app.caption]
    assert len(app.get('vega_lite_chart')) == 1


INVALID_LEVELS = [
    {'entry_price': None}, {'stop_loss': None}, {'take_profit': None},
    {'entry_price': 0}, {'entry_price': -1}, {'stop_loss': -1}, {'take_profit': -1},
    {'entry_price': float('nan')}, {'stop_loss': float('inf')}, {'take_profit': float('-inf')},
    {'entry_price': True}, {'stop_loss': False}, {'take_profit': True},
    {'entry_price': 'bad'}, {'stop_loss': []}, {'take_profit': {}},
    {'stop_loss': '125.123456789123456789'}, {'take_profit': '125.123456789123456789'},
    {'stop_loss': 130}, {'take_profit': 120}, {'signal': 'SELL'}, {'signal': None}, {'signal': 'HOLD'},
    {'entry_price': '1e400', 'stop_loss': '9e399', 'take_profit': '2e400'},
    {'entry_price': '1e-400', 'stop_loss': '9e-401', 'take_profit': '2e-400'},
    {'entry_price': '100.00000000000000000001', 'stop_loss': '100', 'take_profit': '101'},
]


@pytest.mark.parametrize('changes', INVALID_LEVELS)
def test_invalid_levels_have_no_chart_or_distances(changes):
    invalid = dict(row(), **changes)
    assert trade_levels(invalid) is None
    saved = snapshot()
    saved['outputs']['trade_opportunities'] = [invalid]
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception
    assert not app.get('vega_lite_chart')
    assert any('Trade-level visualisation unavailable' in i.value for i in app.info)
    assert not any('distance:' in t.value for t in app.text)


def test_missing_direction_does_not_crash():
    saved = snapshot()
    del saved['outputs']['trade_opportunities'][0]['signal']
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception and not app.get('vega_lite_chart')


@pytest.mark.parametrize('side,stop,target', [('SELL', 120, 110), ('SELL', 130, 140)])
def test_inconsistent_sell_geometry(side, stop, target):
    assert trade_levels(dict(row(side), stop_loss=stop, take_profit=target)) is None


def test_rendering_preserves_all_source_precision_order_and_rr():
    saved = snapshot()
    before = deepcopy(saved)
    app = AppTest.from_function(body, args=(saved,)).run()
    selector(app).set_value(1).run()
    app.run()
    assert not app.exception and saved == before
    raw = [json.loads(j.value) for j in app.json]
    assert before['outputs']['trade_opportunities'][1] in raw
    table = app.dataframe[0].value
    assert table.symbol.tolist() == ['Z', 'A', 'LAST']
    assert table.entry_price.tolist() == [r['entry_price'] for r in before['outputs']['trade_opportunities']]
    assert table.risk_reward_ratio.tolist() == [r['risk_reward_ratio'] for r in before['outputs']['trade_opportunities']]
    assert '125.12' in [t.value for t in app.text]
    assert '0.00%' in [t.value for t in app.text]


def test_saved_limit_order_counts_and_existing_evidence():
    from autot.settings.store import SettingsStore
    saved = snapshot()
    state = SettingsStore().load().model_dump(mode='json')
    state['settings']['scanner']['top_trade_opportunity_count'] = 2
    saved['settings_state'] = state
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception
    assert selector(app).options == ['1. Z · BUY', '2. A · SELL']
    assert app.dataframe[0].value.symbol.tolist() == ['Z', 'A']
    assert any(c.value == 'Showing 2 of 3 qualified opportunities.' for c in app.caption)
    labels = [e.label for e in app.expander]
    assert {'Detailed opportunity table', 'Why this qualified', 'Market and sector context',
            'Top 10 by historical score', 'Full Ranked Results'} <= set(labels)
    assert app.dataframe[-1].value.symbol.tolist() == ['Z', 'A', 'LAST']


@pytest.mark.parametrize('settings,state,expected', [
    ({'quality_threshold': 82.5}, {}, Decimal('82.5')),
    ({}, {'settings': {'monitoring': {'daily_scan_quality_threshold': 91}}}, Decimal('91')),
    ({'quality_threshold': 85}, {'settings': {'monitoring': {'daily_scan_quality_threshold': 91}}}, Decimal('85')),
    ({'quality_threshold': 'bad'}, {}, None),
    ({}, {}, Decimal('70')),
])
def test_saved_qualification_threshold_precedence(settings, state, expected):
    threshold = qualification_threshold({'settings': settings, 'settings_state': state})
    assert threshold == expected
    explanation = qualification_explanation(row(), threshold)
    assert f'(minimum {expected if expected is not None else "unavailable"})' in explanation
    assert '0.00% confidence' in explanation and '72.12% agreement' in explanation
    assert 'probability' not in explanation and 'bullish' not in explanation


def test_incomplete_and_malformed_qualification_and_scores():
    incomplete = {'symbol': 'Z', 'signal': 'BUY', 'confidence': True, 'agreement': 'bad',
                  'trade_quality_score': float('nan'), 'risk_reward_ratio': float('inf')}
    assert qualification_explanation(incomplete) == 'Z — BUY: No additional calculated details available.'
    saved = snapshot()
    saved['outputs']['trade_opportunities'] = [dict(incomplete, confidence=0, trade_quality_score=0)]
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception
    assert '0.00' in [t.value for t in app.text]
    assert 'Unavailable' in [t.value for t in app.text]
    assert any('complete decision explanation is unavailable' in c.value for c in app.caption)


def test_supporting_evidence_is_saved_not_inferred():
    saved = snapshot()
    selected = saved['outputs']['trade_opportunities'][0]
    selected.update(ema_rsi_signal='SELL', macd_signal='HOLD', trend_strength_score=41.123456789,
                    buy_votes=2, sell_votes=3, decision_reason='Stored reason',
                    profit_loss=123.456789, total_trades=4, custom_evidence={'raw': '0.00000123456789'})
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception
    records = [json.loads(j.value) for j in app.json]
    assert {'ema_rsi_signal': 'SELL', 'macd_signal': 'HOLD'} in records
    assert any(r.get('trend_strength_score') == 41.123456789 for r in records)
    assert any(r.get('profit_loss') == 123.456789 for r in records)
    assert selected in records
    assert 'Saved decision reason: Stored reason' in [t.value for t in app.text]
    assert any('not raw indicator readings' in c.value for c in app.caption)


def test_selection_navigation_refresh_and_saved_scan_identity(monkeypatch):
    from autot.application.scan_store import ScanStore
    saved = snapshot()
    monkeypatch.setattr(ScanStore, 'latest', lambda self: saved)
    app = AppTest.from_file(APP).run().button(key='nav:Scanner').click().run()
    selector(app).set_value(1).run()
    app.run()
    assert selector(app).value == 1 and 'A' in [t.value for t in app.text]
    original = deepcopy(saved)
    for workspace in ('Home', 'Settings', 'Scanner'):
        app.button(key='nav:' + workspace).click().run()
        assert not app.exception
    assert selector(app).value == 1
    assert app.session_state['scan'] == original
    old_key = selector(app).key
    # Legacy results without run IDs must also invalidate a selection when replaced.
    saved['outputs']['trade_opportunities'].reverse()
    app.run()
    assert selector(app).key != old_key and selector(app).value == 0
    assert 'LAST' in [t.value for t in app.text]
    saved['scan_run_id'] = 'new-run'
    assert analysis_identity(saved, saved['outputs']['trade_opportunities']) not in old_key


def test_duplicate_symbols_have_unique_analysis_and_context_widgets():
    saved = snapshot()
    saved['scan_run_id'] = 'saved-run'
    saved['outputs']['trade_opportunities'][1]['symbol'] = 'Z'
    app = AppTest.from_function(body, args=(saved,)).run()
    for index in (1, 2, 0):
        selector(app).set_value(index).run()
        assert not app.exception
        keys = [b.key for b in app.button if b.key]
        assert len(keys) == len(set(keys))
        assert {f'market_context_saved-run_{i}_assess' for i in range(3)} <= set(keys)
        assert {f'broad_market_saved-run_{i}_assess' for i in range(3)} <= set(keys)
        assert {f'sector_context_saved-run_{i}_assess' for i in range(3)} <= set(keys)


def test_selection_preserves_pending_paper_draft_and_preview(ui):
    service, _, _ = ui
    saved = saved_scan()
    other = dict(saved['outputs']['trade_opportunities'][0], symbol='OTHER')
    saved['outputs']['trade_opportunities'].append(other)
    app = AppTest.from_file(APP).run().button(key='nav:Scanner').click().run()
    app.session_state['scan'] = saved
    app.run()
    button(app, 'Paper Trade · AAPL').click().run()
    app.checkbox[0].check()
    button(app, 'Calculate quantity').click().run()
    draft, preview = deepcopy(app.session_state['paper_draft']), deepcopy(app.session_state['paper_preview'])
    selector(app).set_value(1).run()
    app.run()
    assert not app.exception and not service.ledger.all()
    assert app.session_state['paper_draft'] == draft
    assert app.session_state['paper_preview'] == preview
    assert button(app, 'Paper Trade · OTHER').disabled
    button(app, 'Confirm Paper Trade').click().run()
    assert not app.exception and len(service.ledger.all()) == 1
    assert service.ledger.all()[0]['symbol'] == 'AAPL'
    app.run()
    assert len(service.ledger.all()) == 1


def test_viewing_selection_navigation_read_only_and_one_global_status(monkeypatch):
    from autot import daily_scanner
    from autot.application.scan_store import ScanStore
    from autot.application import broad_market_context_display, sector_context_display, market_context_display
    from autot.market_data.market_data_manager import MarketDataManager
    from autot.broker.etoro.client import Client
    from autot.paper_trade.service import PaperTradingService
    from autot.signal_intelligence import research_service, simulation_service
    from autot.settings.store import SettingsStore
    calls = []

    def forbidden(*args, **kwargs):
        calls.append(True)
        raise AssertionError('Viewing analysis must not execute actions')

    for target, names in [
        (daily_scanner, ['launch']),
        (MarketDataManager, ['get_stock_data', 'get_batch_stock_data', 'get_latest_quote']),
        (Client, ['request']), (PaperTradingService, ['confirm', 'update_positions', 'cancel', 'request_manual_close']),
        (research_service, ['run_research']), (simulation_service, ['run_simulations']),
        (SettingsStore, ['save', 'activate']),
        (broad_market_context_display, ['assess_opportunity']),
        (sector_context_display, ['assess_opportunity']), (market_context_display, ['assess_opportunity']),
    ]:
        for name in names:
            monkeypatch.setattr(target, name, forbidden)
    saved = snapshot()
    saved['scan_run_id'] = 'read-only-run'
    before = deepcopy(saved)
    monkeypatch.setattr(ScanStore, 'latest', lambda self: saved)
    monkeypatch.setattr(daily_scanner, 'read_status', lambda: {'last_run': dict(status='RUNNING', phase='analysing',
                        trigger_type='MANUAL', universe='sp500', requested_at='2026-12-01',
                        symbols_total=10, symbols_analyzed=4, symbols_failed=1)})
    app = AppTest.from_file(APP).run().button(key='nav:Scanner').click().run()
    app.text_input(key='scanner_period').set_value('2y').run()
    selector(app).set_value(2).run()
    app.run()
    for workspace in ('Home', 'Settings', 'Scanner'):
        app.button(key='nav:' + workspace).click().run()
        assert not app.exception and not app.error
        assert len(app.status) == 1
        assert app.get('progress')[0].proto.value == 50
        assert app.session_state['scan'] == before
    assert selector(app).value == 2
    assert app.text_input(key='scanner_period').value == '2y'
    assert not calls and saved == before


# Use the original persisted-context fixture and offline observation providers.
from tests.test_market_context import persisted


def test_existing_context_evidence_and_exports_survive_analysis_selection(persisted):
    from autot.broad_market_context.store import assess_opportunity as assess_broad
    from autot.sector_context.store import assess_opportunity as assess_sector
    from autot.market_context.store import assess_opportunity as assess_price
    from tests.test_broad_market_context import Provider as BroadProvider, NOW
    from tests.test_sector_context import Provider as SectorProvider, mapping
    scanner, run, saved = persisted
    original = saved['outputs']['trade_opportunities'][0]
    rows = [original, dict(original, symbol='SECOND')]
    saved['outputs'].update(symbols=['TEST', 'SECOND'], results=rows, ranked_results=rows,
                            top_results=rows, trade_opportunities=rows)
    saved['settings'] = dict(universe='test', period='1y', interval='1d', top_n=10)
    scanner.save(run, saved)
    assess_broad(run['scan_run_id'], 0, provider=BroadProvider(), now=NOW)
    assess_sector(run['scan_run_id'], 0, mapping=mapping(), provider=SectorProvider(), now=NOW)
    assess_price(run['scan_run_id'], 0, '100.6')
    before = scanner.path.read_bytes()
    app = AppTest.from_function(body, args=(saved,)).run()
    for selected in (0, 1):
        selector(app).set_value(selected).run()
        assert not app.exception
        downloads = [b.label for b in app.get('download_button')]
        assert 'Download broad-market evidence' in downloads
        assert 'Download sector evidence' in downloads
        assert any('RISK_ON' in m.value for m in app.markdown)
        assert any('Technology' in m.value for m in app.markdown)
        assert any('RISK_REWARD_DETERIORATED' in m.value for m in app.markdown)
        assert {'Pre-Trade Market Context · TEST · BUY', 'Pre-Trade Market Context · SECOND · BUY'} <= {e.label for e in app.expander}
        assert len(app.dataframe) == 5  # opportunity, broad, sector, top, full
    assert scanner.path.read_bytes() == before


def test_no_opportunities_retains_ranked_evidence_without_selector():
    saved = snapshot()
    saved['outputs']['trade_opportunities'] = []
    app = AppTest.from_function(body, args=(saved,)).run()
    assert not app.exception and not app.selectbox
    assert len(app.dataframe) == 2
    assert any('No actionable BUY or SELL' in i.value for i in app.info)


# Phase 2D.1 — Presentation regression contracts.

@pytest.mark.parametrize("value,signed,expected", [
    ("2", False, "2.00%"),
    ("4", True, "+4.00%"),
    ("-2", True, "-2.00%"),
    ("0", False, "0.00%"),
    ("0.01", False, "0.01%"),
    ("0.001", False, "0.001%"),
    ("-0.001", True, "-0.001%"),
    ("0.0001", True, "+0.0001%"),
    ("0.000001", False, "0.000001%"),
    ("0.00000001", True, "+1.00E-8%"),
    ("-0.00000001", True, "-1.00E-8%"),
])
def test_adaptive_distance_formatting(value, signed, expected):
    from autot.application.stock_analysis_display import format_distance

    assert format_distance(
        Decimal(value), signed=signed
    ) == expected


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_trade_chart_semantic_colours_and_geometry(side):
    original = row(side)
    before = deepcopy(original)

    levels = trade_levels(original)
    spec = trade_chart(levels)

    assert original == before

    points = spec["data"]["values"]

    assert [p["price"] for p in points] == sorted(
        p["price"] for p in points
    )

    assert spec["encoding"]["x"]["axis"] is None

    assert spec["encoding"]["x"]["scale"]["zero"] is False

    colour = spec["layer"][1]["encoding"]["color"]

    palette = dict(zip(
        colour["scale"]["domain"],
        colour["scale"]["range"],
    ))

    assert palette == {
        "Stop loss": "#C74A58",
        "Reference": "#78889D",
        "Target": "#218763",
    }

    assert colour["legend"] is None

    assert len(set(palette.values())) == 3

    reference = float(Decimal(original["entry_price"]))

    assert all(
        point["reference"] == reference
        for point in points
    )

    assert [p["saved_price"] for p in points] == [
        str(price) for _, price in levels["levels"]
    ]

    labels = spec["layer"][2:]

    assert len(labels) == 3

    assert len({
        layer["encoding"]["y"]["value"]
        for layer in labels
    }) == 3


def test_configuration_hash_retained_in_advanced_evidence():
    saved = snapshot()

    saved["settings_state"] = {
        "profile": {
            "profile_name": "Test profile",
            "profile_version": 1,
            "configuration_hash": "test-config-hash-123",
        }
    }

    # Test the presentation independently of scanner
    # settings validation.
    def render(saved):
        from autot.application.stock_analysis_display import (
            render_stock_analysis,
        )
        render_stock_analysis(
            saved, saved["outputs"]["trade_opportunities"]
        )

    app = AppTest.from_function(
        render, args=(saved,)
    ).run()

    assert not app.exception

    assert not any(
        "test-config-hash-123" in c.value
        for c in app.caption
    )

    assert any(
        "test-config-hash-123" in j.value
        for j in app.json
    )


# Phase 2D.2A — Stock selection card contracts.

def analysis_card(app, index):
    return next(
        b for b in app.button
        if b.key
        and b.key.startswith("stock_analysis_card:")
        and b.key.endswith(f":{index}")
    )


@pytest.mark.parametrize("index", [1, 2])
def test_stock_selection_cards(index):
    saved = snapshot()
    before = deepcopy(saved)

    app = AppTest.from_function(
        body, args=(saved,)
    ).run()

    assert not app.exception
    assert analysis_card(app, 0).disabled

    analysis_card(app, index).click().run()

    assert not app.exception
    assert selector(app).value == index
    assert analysis_card(app, index).disabled
    assert not analysis_card(app, 0).disabled

    symbol = saved["outputs"]["trade_opportunities"][index]["symbol"]

    assert symbol in [t.value for t in app.text]

    app.run()

    assert selector(app).value == index
    assert saved == before


def test_dropdown_and_cards_stay_synchronised():
    saved = snapshot()

    app = AppTest.from_function(
        body, args=(saved,)
    ).run()

    selector(app).set_value(2).run()

    assert not app.exception
    assert analysis_card(app, 2).disabled

    analysis_card(app, 1).click().run()

    assert not app.exception
    assert selector(app).value == 1
    assert analysis_card(app, 1).disabled
    assert not analysis_card(app, 2).disabled


def test_cards_preserve_navigation_selection(monkeypatch):
    from autot.application.scan_store import ScanStore

    saved = snapshot()

    monkeypatch.setattr(
        ScanStore, "latest", lambda self: saved
    )

    app = AppTest.from_file(APP).run()
    app.button(key="nav:Scanner").click().run()

    analysis_card(app, 2).click().run()

    for workspace in ("Home", "Settings", "Scanner"):
        app.button(key="nav:" + workspace).click().run()
        assert not app.exception

    assert selector(app).value == 2
    assert analysis_card(app, 2).disabled


def test_cards_respect_saved_display_limit():
    from autot.settings.store import SettingsStore

    saved = snapshot()

    state = SettingsStore().load().model_dump(mode="json")
    state["settings"]["scanner"]["top_trade_opportunity_count"] = 2

    saved["settings_state"] = state

    app = AppTest.from_function(
        body, args=(saved,)
    ).run()

    cards = [
        b for b in app.button
        if b.key and b.key.startswith("stock_analysis_card:")
    ]

    assert not app.exception
    assert len(cards) == 2

    assert selector(app).options == [
        "1. Z · BUY", "2. A · SELL"
    ]


def test_card_selection_resets_for_changed_snapshot():
    saved = snapshot()

    app = AppTest.from_function(
        body, args=(saved,)
    ).run()

    analysis_card(app, 2).click().run()

    previous_key = selector(app).key

    saved["outputs"]["trade_opportunities"].reverse()

    app.run()

    assert not app.exception
    assert selector(app).key != previous_key
    assert selector(app).value == 0
    assert analysis_card(app, 0).disabled
