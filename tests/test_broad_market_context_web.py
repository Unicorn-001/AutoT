from streamlit.testing.v1 import AppTest

from autot.broad_market_context.store import BroadMarketStore
from tests.test_market_context import persisted
from tests.test_market_context_web import app_body
from tests.test_broad_market_context import Provider, NOW


def test_explicit_action_render_restart_and_no_mutation(persisted, monkeypatch):
    from autot.broad_market_context.store import assess_opportunity
    scanner, run, _ = persisted
    before = scanner.path.read_bytes()
    def offline(run_id, index, **kwargs):
        return assess_opportunity(run_id, index, provider=Provider(), now=NOW, **kwargs)
    monkeypatch.setattr('autot.application.broad_market_context_display.assess_opportunity', offline)
    app = AppTest.from_function(app_body).run()
    assert not app.exception
    assert BroadMarketStore().history(run['scan_run_id'], 0) == []
    next(b for b in app.button if b.label == 'Assess broad market').click().run()
    assert not app.exception
    assert any('RISK_ON' in m.value and 'SUPPORTIVE' in m.value for m in app.markdown)
    assert any('Advisory only' in c.value for c in app.caption)
    table = app.dataframe[0].value
    assert list(table.component) == ['SPY', 'QQQ', '^VIX']
    assert 'freshness_now' in table
    app.run()
    restarted = AppTest.from_function(app_body).run()
    assert not restarted.exception
    assert len(BroadMarketStore().history(run['scan_run_id'], 0)) == 1
    assert any('RISK_ON' in m.value for m in restarted.markdown)
    assert scanner.path.read_bytes() == before


def test_unavailable_render(persisted, monkeypatch):
    monkeypatch.setattr(Provider, 'snapshot', lambda self: {})
    from autot.broad_market_context.store import assess_opportunity
    _, run, _ = persisted
    assess_opportunity(run['scan_run_id'], 0, provider=Provider(), now=NOW)
    app = AppTest.from_function(app_body).run()
    assert not app.exception
    assert any('Market regime: UNKNOWN' in m.value for m in app.markdown)
    assert any('VOLATILITY_CONTEXT_UNAVAILABLE' in m.value for m in app.markdown)


def test_recent_session_display_survives_restart(persisted, monkeypatch):
    from datetime import datetime
    import pandas as pd
    from autot.broad_market_context.store import assess_opportunity
    from tests.test_broad_market_context import session_data
    class AfterCloseProvider(Provider):
        def snapshot(self):
            return session_data()
    now = pd.Timestamp('2026-11-24T23:00Z').to_pydatetime()
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now
    monkeypatch.setattr('autot.application.broad_market_context_display.datetime', Clock)
    _, run, _ = persisted
    assess_opportunity(run['scan_run_id'], 0, provider=AfterCloseProvider(), now=now)
    for _ in range(2):
        app = AppTest.from_function(app_body).run()
        assert not app.exception
        table = app.dataframe[0].value.set_index('component')
        assert table.loc['SPY', 'freshness_at_assessment'] == 'RECENT_SESSION'
        assert table.loc['SPY', 'freshness_now'] == 'RECENT_SESSION'
        assert table.loc['SPY', 'prior_close_session'] == '2026-11-23'
    assert len(BroadMarketStore().history(run['scan_run_id'], 0)) == 1


def test_legacy_evidence_not_relabelled_as_daily(persisted):
    from autot.broad_market_context.service import assess
    from tests.test_broad_market_context import data
    _, run, _ = persisted
    a = assess(data(), now=NOW, scanner_run_id=run['scan_run_id'], opportunity_id='0')
    a.pop('calendar')
    a['rule_version'] = 'broad-market-v1'
    BroadMarketStore().save(a)
    app = AppTest.from_function(app_body).run()
    assert not app.exception
    assert any('Legacy assessment' in c.value for c in app.caption)
    assert not any('Prior close is the completed daily close' in c.value for c in app.caption)
    assert all(v == 'UNKNOWN' for v in app.dataframe[0].value.freshness_now)
