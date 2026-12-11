"""Offline shell contracts and read-only Home projections."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autot.application import home_display
from autot.application.dashboard_navigation import WORKSPACES
from autot.application.scan_store import ScanStore
from tests.test_scan_status_web import create_run
from autot.paper_trade.locking import database_lock

APP = str(Path(__file__).resolve().parents[1] / 'web_app.py')


def go(app, workspace, prefix='nav'):
    app.button(key=f'{prefix}:{workspace}').click().run()
    assert not app.exception
    return app


def test_default_navigation_and_shortcuts():
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert app.session_state['workspace'] == 'Home'
    assert tuple(b.label for b in app.sidebar.button) == WORKSPACES
    for workspace in WORKSPACES:
        go(app, workspace)
        app.run()
        assert app.session_state['workspace'] == workspace
        assert sum(c.value == 'Scan status: Idle' for c in app.caption) == 1
    for workspace in ('Scanner', 'Paper Trading', 'Settings', 'System Health / Status', 'Research Laboratory'):
        go(app, 'Home')
        go(app, workspace, 'home')
        assert app.session_state['workspace'] == workspace
    assert AppTest.from_file(APP).run().session_state['workspace'] == 'Home'


@pytest.mark.parametrize('status', ['RUNNING', 'SUCCESS', 'PARTIAL'])
def test_status_once_every_workspace_and_saved_session(status):
    store, run = create_run(status=status, phase='analysing', symbols_total=10,
                            symbols_analyzed=3, symbols_failed=1)
    saved = {'settings': {'universe': 'fixture', 'period': '1y', 'interval': '1d', 'top_n': 5},
             'outputs': {'symbols': [], 'results': [], 'ranked_results': [], 'top_results': [], 'trade_opportunities': []}}
    with database_lock(store.path, 'scan', blocking=False):
        app = AppTest.from_file(APP).run()
        app.session_state['scan'] = saved
        for workspace in WORKSPACES:
            go(app, workspace)
            assert len(app.status) == 1
            assert app.get('progress')[0].proto.value == 40
            assert app.session_state['scan'] == saved
        fresh = AppTest.from_file(APP).run()
        assert len(fresh.status) == 1
        assert fresh.get('progress')[0].proto.value == 40
        assert len(store.runs()) == 1


@pytest.mark.parametrize('saved', [None, {}, [], {'outputs': None},
    {'outputs': {'symbols': ['A'], 'results': [None], 'trade_opportunities': [None]}},
    {'outputs': {'symbols': None, 'results': {}, 'trade_opportunities': 'bad'},
     'settings': [], 'universe_metadata': {'warnings': None}}])
def test_missing_and_malformed_home_data(monkeypatch, saved):
    monkeypatch.setattr(ScanStore, 'latest', lambda self: saved)
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert any(m.value == 'Unavailable' for m in app.metric)
    assert 'scan' not in app.session_state


def test_historical_values_and_order(monkeypatch):
    saved = {'completed_at': '2026-01-01T10:00:00+00:00',
             'settings': {'universe': 'old-universe', 'period': '2y', 'interval': '1wk', 'top_n': 3},
             'universe_metadata': {'country': 'Saved market', 'index_name': 'Saved index'},
             'settings_state': {'profile': {'profile_name': 'Old profile', 'profile_version': 7, 'configuration_hash': 'old-hash'}},
             'outputs': {'symbols': ['Z', 'A', 'B'], 'results': [{}, {}],
                         'trade_opportunities': [{'symbol': 'Z', 'signal': 'SELL', 'entry_price': 12.5},
                                                 {'symbol': 'A', 'signal': 'BUY', 'entry_price': 45}]}}
    monkeypatch.setattr(ScanStore, 'latest', lambda self: saved)
    app = AppTest.from_file(APP).run()
    assert not app.exception
    values = {m.label: m.value for m in app.metric}
    assert {k: values[k] for k in ('Symbols loaded', 'Successfully analysed', 'Skipped / failed', 'Trade opportunities', 'BUY opportunities', 'SELL opportunities')} == dict(zip(('Symbols loaded', 'Successfully analysed', 'Skipped / failed', 'Trade opportunities', 'BUY opportunities', 'SELL opportunities'), ('3', '2', '1', '2', '1', '1')))
    assert app.dataframe[0].value['Symbol'].tolist() == ['Z', 'A']
    assert app.dataframe[0].value['Historical reference price'].tolist() == ['12.5', '45']
    assert any('period 2y · interval 1wk' in t.value for t in app.text)
    assert any('Saved market: Saved market' == t.value for t in app.text)
    assert any('Old profile' in t.value for t in app.text)
    assert any('not live quotes' in c.value for c in app.caption)
    assert any('not a probability' in c.value for c in app.caption)


def test_health_unavailable_is_private(monkeypatch):
    def fail():
        raise OSError('private-path-marker')
    monkeypatch.setattr(home_display, 'snapshot', fail)
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert any('System health unavailable' in w.value for w in app.warning)
    assert not any('private-path-marker' in w.value for w in app.warning)
    values = {m.label: m.value for m in app.metric}
    assert values['Open paper trades'] == values['Pending paper entries'] == 'Unavailable'


def test_home_reads_only_small_research_and_no_actions(monkeypatch, tmp_path):
    from autot import daily_scanner
    from autot.market_data.market_data_manager import MarketDataManager
    from autot.paper_trade.service import PaperTradingService
    from autot.broker.demo_service import DemoService
    from autot.settings.store import SettingsStore
    from autot.application.signal_intelligence_reader import SignalIntelligenceReader
    def forbidden(*args, **kwargs):
        pytest.fail('Home must not execute or download')
    for cls, names in [(daily_scanner, ('launch', 'execute_scan')),
                       (MarketDataManager, ('get_stock_data', 'get_batch_stock_data')),
                       (PaperTradingService, ('confirm', 'update_positions')),
                       (DemoService, ('__init__',)), (SettingsStore, ('save', 'activate'))]:
        for name in names:
            monkeypatch.setattr(cls, name, forbidden)
    root = SignalIntelligenceReader().root
    run = root / 'simulation_runs' / 'fixture'
    run.mkdir(parents=True)
    (run / 'metadata.json').write_text(json.dumps({'version': 1, 'status': 'COMPLETE', 'completed_at': '2026-01-01T00:00:00Z'}))
    (run / 'summary.json').write_text(json.dumps({'by_profile': {'one': {}, 'two': {}}, 'profiles': {'one': {'validation_label': {'FORWARD_ELIGIBLE': {}}}}}))
    (run / 'outcomes.json').write_text('must not read')
    before = {p: p.read_bytes() for p in root.rglob('*.json')}
    original = SignalIntelligenceReader._read
    def read(self, path, *args, **kwargs):
        assert path.name in ('metadata.json', 'summary.json')
        return original(self, path, *args, **kwargs)
    monkeypatch.setattr(SignalIntelligenceReader, '_read', read)
    app = AppTest.from_file(APP).run()
    app.run()
    assert not app.exception
    assert next(m.value for m in app.metric if m.label == 'Saved research profiles') == '2'
    assert any('Forward validation: FORWARD_ELIGIBLE' == t.value for t in app.text)
    assert {p: p.read_bytes() for p in root.rglob('*.json')} == before
    assert not ScanStore().runs()


def test_scanner_values_and_settings_draft_survive_navigation(monkeypatch):
    from autot import daily_scanner
    monkeypatch.setattr(daily_scanner, 'launch', lambda request: None)
    app = go(AppTest.from_file(APP).run(), 'Scanner')
    app.selectbox(key='market').set_value('India').run()
    app.selectbox(key='scanner_index').set_value('nifty100').run()
    app.text_input(key='scanner_period').set_value('2y')
    app.number_input(key='scanner_top_n').set_value(7)
    next(b for b in app.button if b.label == 'Run Scan').click().run()
    go(app, 'Home')
    go(app, 'Scanner')
    assert app.selectbox(key='scanner_index').value == 'nifty100'
    assert app.text_input(key='scanner_period').value == '2y'
    assert app.number_input(key='scanner_top_n').value == 7
    go(app, 'Settings')
    key = next(w.key for w in app.number_input if w.key and w.key.endswith('.risk.risk_per_trade_percent'))
    app.number_input(key=key).set_value(1.7).run()
    draft = app.session_state['settings_draft']
    go(app, 'Home')
    go(app, 'Settings')
    assert app.session_state['settings_draft'] == draft
    assert app.number_input(key=key).value == 1.7


def test_missing_research_storage_stays_missing():
    from autot.application.signal_intelligence_reader import SignalIntelligenceReader
    root = SignalIntelligenceReader().root
    assert not root.exists()
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert not root.exists()
    assert next(m.value for m in app.metric if m.label == 'Saved research profiles') == 'Unavailable'
    assert any(t.value == 'Forward validation: Unavailable' for t in app.text)
    assert next(m.value for m in app.metric if m.label == 'Open paper trades') == 'Unavailable'


def test_partial_health_and_operational_warnings(monkeypatch):
    monkeypatch.setattr(home_display, 'snapshot', lambda: {
        'scanner': {'unavailable': True, 'health': 'ATTENTION'},
        'paper': {'open': 2, 'pending': 0, 'health': 'STOPPED', 'configured': True,
                  'process_status': 'NOT DETECTED', 'outstanding_reviews': 1},
        'settings_warning': 'unverified', 'recovery': {'recovery_required': True},
        'backup': {'warning': 'private backup details'}})
    app = AppTest.from_file(APP).run()
    assert not app.exception
    metrics = {m.label: m.value for m in app.metric}
    assert metrics['Open paper trades'] == '2'
    assert metrics['Pending paper entries'] == '0'
    assert any('configuration is unverified' in w.value for w in app.warning)
    assert any('Operational diagnostics' in w.value for w in app.warning)
    assert any('Backup status' in w.value for w in app.warning)
    assert any('outstanding review' in w.value for w in app.warning)


def test_home_storage_errors_leave_navigation_available(monkeypatch):
    from autot import daily_scanner
    def fail(*args):
        raise OSError('private storage marker')
    monkeypatch.setattr(ScanStore, 'latest', fail)
    monkeypatch.setattr(daily_scanner, 'read_status', fail)
    app = AppTest.from_file(APP).run()
    assert not app.exception
    assert any('Scan status unavailable' in w.value for w in app.warning)
    assert any('Saved scan results unavailable' in w.value for w in app.warning)
    assert not any('private storage marker' in w.value for w in app.warning)
    go(app, 'Settings', 'home')
