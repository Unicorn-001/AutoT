from streamlit.testing.v1 import AppTest

from autot.sector_context.store import SectorStore, assess_opportunity
from tests.test_market_context import persisted
from tests.test_market_context_web import app_body
from tests.test_sector_context import Provider, mapping, NOW


def test_explicit_action_rerender_restart(persisted, monkeypatch):
    scanner, run, _ = persisted
    before = scanner.path.read_bytes()
    calls = []
    def offline(run_id, index, **kwargs):
        calls.append(run_id)
        return assess_opportunity(run_id,index,mapping=mapping(),provider=Provider(),now=NOW,**kwargs)
    monkeypatch.setattr('autot.application.sector_context_display.assess_opportunity',offline)
    app = AppTest.from_function(app_body).run()
    assert not app.exception and calls == []
    next(b for b in app.button if b.label=='Assess sector context').click().run()
    assert not app.exception
    assert any('Technology' in m.value and 'XLK' in m.value for m in app.markdown)
    assert any('SUPPORTIVE' in m.value and 'OUTPERFORMING' in m.value for m in app.markdown)
    assert 'freshness_now' in app.dataframe[0].value
    app.run()
    app = AppTest.from_function(app_body).run()
    assert not app.exception and len(calls)==1
    assert len(SectorStore().history(run['scan_run_id'],0))==1
    assert scanner.path.read_bytes()==before


def test_unknown_and_storage_failure(persisted,monkeypatch):
    _, run, _ = persisted
    class Empty:
        def lookup(self, symbol): return {}
    assess_opportunity(run['scan_run_id'],0,classification_provider=Empty(),now=NOW)
    app = AppTest.from_function(app_body).run()
    assert not app.exception
    assert any('Stock sector: UNKNOWN' in m.value for m in app.markdown)
    def broken(*args, **kwargs): raise OSError('unavailable')
    monkeypatch.setattr('autot.application.sector_context_display.SectorStore',broken)
    app = AppTest.from_function(app_body).run()
    assert not app.exception and any('Sector evidence could not' in e.value for e in app.error)
