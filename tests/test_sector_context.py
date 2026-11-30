from copy import deepcopy
from datetime import timedelta
import sqlite3

import pytest

from autot.sector_context.mapping import SECTORS, ALIASES, classify, YahooClassificationProvider
from autot.sector_context.service import Rules, assess, collect, relative_performance, YahooSectorProvider
from autot.sector_context.store import SectorStore, assess_opportunity, link_outcomes
from autot.paper_trade.ledger import Ledger
from tests.test_market_context import persisted, setup
from tests.test_broad_market_context import NOW


def mapping(sector='Technology', **kwargs):
    return dict(symbol='TEST', sector=sector, source='Yahoo stock profile', classified_at=NOW.isoformat(), **kwargs)


def data(sector=1, spy=.5):
    return {s: dict(price=100 + change, timestamp=NOW - timedelta(seconds=60),
                   daily_closes={'2026-11-23': 100}) for s, change in [('XLK', sector), ('SPY', spy)]}


class Provider:
    source = 'Offline fixture'
    metadata = {'interval': '1m'}
    def snapshot(self):
        return data()


def observation(sector=1, spy=.5, side='BUY', **kwargs):
    return assess(data(sector, spy), mapping=mapping(), symbol='TEST', side=side, now=NOW, **kwargs)


@pytest.mark.parametrize('sector,etf', list(SECTORS.items()))
def test_all_mappings(sector, etf):
    m = classify(mapping(sector), symbol='TEST', now=NOW, max_age_seconds=3600)
    assert (m['sector'], m['etf'], m['source'], m['classified_at']) == (sector, etf, 'Yahoo stock profile', NOW.isoformat())


@pytest.mark.parametrize('alias,sector', list(ALIASES.items()))
def test_explicit_aliases(alias, sector):
    assert classify(mapping(' ' + alias.upper() + ' '), symbol='TEST', now=NOW, max_age_seconds=3600)['sector'] == sector


@pytest.mark.parametrize('changes', [dict(sector='software'), dict(sector=None), dict(source=None),
    dict(symbol='OTHER'), dict(classified_at=None), dict(classified_at=(NOW + timedelta(seconds=1)).isoformat()),
    dict(classified_at=(NOW - timedelta(days=31)).isoformat())])
def test_unknown_or_untrusted_mapping(changes):
    result = assess(data(), mapping=mapping() | changes, symbol='TEST', side='BUY', now=NOW)
    assert result['mapping']['sector'] == result['alignment'] == 'UNKNOWN'
    assert result['mapping']['etf'] is None


@pytest.mark.parametrize('sector,spy,side,direction,relative,alignment', [
    (1,.5,'BUY','BULLISH','OUTPERFORMING','SUPPORTIVE'),
    (1,2,'BUY','BULLISH','UNDERPERFORMING','MIXED'),
    (1,1,'BUY','BULLISH','IN_LINE','SUPPORTIVE'),
    (-1,-2,'BUY','BEARISH','OUTPERFORMING','OPPOSED'),
    (-1,-2,'SELL','BEARISH','OUTPERFORMING','MIXED'),
    (-2,-1,'SELL','BEARISH','UNDERPERFORMING','SUPPORTIVE'),
    (-1,-1,'SELL','BEARISH','IN_LINE','SUPPORTIVE'),
    (1,2,'SELL','BULLISH','UNDERPERFORMING','OPPOSED'),
    (0,1,'BUY','NEUTRAL','UNDERPERFORMING','MIXED'),
    (0,-1,'SELL','NEUTRAL','OUTPERFORMING','MIXED'),
    (1,.5,'HOLD','BULLISH','OUTPERFORMING','UNKNOWN'),
    (.5,.25,'BUY','BULLISH','OUTPERFORMING','SUPPORTIVE'),
    (-.5,-.25,'SELL','BEARISH','UNDERPERFORMING','SUPPORTIVE'),
])
def test_rules(sector, spy, side, direction, relative, alignment):
    a = observation(sector, spy, side)
    assert a['sector_observation']['state'] == direction
    assert a['relative_performance']['classification'] == relative
    assert a['relative_performance']['difference_percentage_points'] == pytest.approx(sector-spy)
    assert a['alignment'] == alignment and a['advisory_only']


@pytest.mark.parametrize('field,value', [('timestamp',(NOW-timedelta(seconds=121)).isoformat()),
    ('prior_close_timestamp','2026-11-20T21:00:00+00:00'), ('prior_close_session','2026-11-20'),
    ('observation_session','2026-11-23'), ('observation_kind','DAILY_CLOSE')])
def test_incompatible_references(field, value):
    a = observation()
    spy = a['spy_observation'] | {field:value}
    r = relative_performance(a['sector_observation'], spy, Rules())
    assert r['classification'] == 'UNKNOWN' and r['difference_percentage_points'] is None
    assert r['reason_codes'] == ['INCOMPATIBLE_REFERENCES']


@pytest.mark.parametrize('changes', [dict(timestamp=NOW-timedelta(seconds=901)), dict(timestamp=NOW+timedelta(seconds=1)),
    dict(price=None), dict(daily_closes={}), dict(error='failed')])
def test_missing_stale_data(changes):
    raw = data()
    raw['XLK'].update(changes)
    a = assess(raw, mapping=mapping(), symbol='TEST', side='BUY', now=NOW)
    assert a['alignment'] == a['relative_performance']['classification'] == 'UNKNOWN'
    assert a['relative_performance']['difference_percentage_points'] is None


def test_configurable_thresholds_and_skew():
    assert observation(rules=Rules(direction_percent=2))['alignment'] == 'MIXED'
    assert observation(rules=Rules(relative_percentage_points=1))['relative_performance']['classification'] == 'IN_LINE'
    for value in (0, -1, True, float('nan'), float('inf')):
        with pytest.raises(ValueError):
            Rules(max_timestamp_skew_seconds=value)
    raw = data()
    raw['SPY']['timestamp'] -= timedelta(seconds=60)
    assert assess(raw, mapping=mapping(), symbol='TEST', now=NOW)['relative_performance']['classification'] == 'OUTPERFORMING'


def test_collection_failures_and_no_unnecessary_requests():
    class NoMapping:
        def lookup(self, symbol):
            return {}
    class Failing:
        source, metadata = 'failed', {}
        def snapshot(self):
            raise RuntimeError('offline')
    class Unexpected:
        def lookup(self, symbol):
            pytest.fail('Unnecessary classification request')
        def snapshot(self):
            pytest.fail('Unknown sector should not request prices')
    assert collect(symbol='TEST', classification_provider=NoMapping(), provider=Unexpected(), now=NOW)['alignment'] == 'UNKNOWN'
    a = collect(symbol='TEST', mapping=mapping(), classification_provider=Unexpected(), provider=Failing(), now=NOW)
    assert a['alignment'] == 'UNKNOWN'
    assert 'XLK:PROVIDER_DATA_UNAVAILABLE' in a['reason_codes']


def test_yahoo_provider_reuses_batches(monkeypatch):
    calls = []
    class Pool:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def download(self, symbols, period, interval):
            calls.append((symbols, period, interval))
            return {}
    monkeypatch.setattr('autot.broad_market_context.service.YahooDownloadPool', Pool)
    assert set(YahooSectorProvider('XLV').snapshot()) == {'XLV', 'SPY'}
    assert calls == [(['XLV','SPY'],'5d','1m'), (['XLV','SPY'],'1mo','1d')]


def test_yahoo_classification_identity_and_cleanup(monkeypatch):
    closed = []
    class Pool:
        session, databases = object(), ('cache',)
        def __enter__(self): return self
        def __exit__(self, *args): closed.append('session')
    class Ticker:
        def __init__(self, symbol, session): assert symbol == 'TEST' and session is Pool.session
        def get_info(self): return dict(symbol='TEST', quoteType='EQUITY', sector='Technology')
    monkeypatch.setattr('autot.sector_context.mapping.YahooDownloadPool', Pool)
    monkeypatch.setattr('autot.sector_context.mapping.yf.Ticker', Ticker)
    monkeypatch.setattr('autot.sector_context.mapping.close_worker_cache_connections', lambda db: closed.append(db))
    assert YahooClassificationProvider().lookup('TEST')['sector'] == 'Technology'
    assert closed == [('cache',), 'session']
    monkeypatch.setattr(Ticker, 'get_info', lambda self: dict(symbol='OTHER',quoteType='EQUITY',sector='Technology'))
    assert YahooClassificationProvider().lookup('TEST') == {}


def test_persistence_isolation_restart_and_decisions(persisted):
    from autot.market_context.assessment import assess as price_assess
    scanner, run, saved = persisted
    ledger = Ledger()
    before = scanner.path.read_bytes(), ledger.path.read_bytes(), deepcopy(saved)
    decision = price_assess(**setup(), assessed_at=NOW.isoformat())
    a = assess_opportunity(run['scan_run_id'], 0, mapping=mapping(), provider=Provider(), now=NOW)
    b = assess_opportunity(run['scan_run_id'], 0, mapping=mapping(), provider=Provider(), now=NOW)
    store = SectorStore()
    assert store.history(run['scan_run_id'], 0) == [b,a]
    with pytest.raises(sqlite3.IntegrityError): store.save(a)
    for action in ('DELETE FROM assessments', 'UPDATE assessments SET assessed_at="changed"'):
        with sqlite3.connect(store.path) as db, pytest.raises(sqlite3.IntegrityError): db.execute(action)
    assert (scanner.path.read_bytes(), ledger.path.read_bytes(), scanner.latest()) == before
    after = price_assess(**setup(), assessed_at=NOW.isoformat())
    assert {k:v for k,v in decision.items() if k!='assessment_id'} == {k:v for k,v in after.items() if k!='assessment_id'}
    for index in (-1, 1, True):
        with pytest.raises(ValueError): assess_opportunity(run['scan_run_id'], index)


def test_outcome_identity_timing_and_immutability(persisted):
    scanner, run, saved = persisted
    signal = (NOW-timedelta(days=1)).isoformat()
    saved['paper_signal_context'] = {'TEST':dict(signal_time=signal,market='US')}
    scanner.save(run,saved)
    a = assess_opportunity(run['scan_run_id'],0,mapping=mapping(),provider=Provider(),now=NOW)
    trade = dict(original_opportunity=saved['outputs']['trade_opportunities'][0], signal_time=signal,
                 symbol='TEST',side='BUY',market='US',trade_id='one',status='CLOSED',realized_pnl='12',
                 created_at=(NOW+timedelta(minutes=1)).isoformat())
    original = deepcopy((a,trade))
    assert link_outcomes(a,[trade])[0]['timing'] == 'PRE_CONFIRMATION'
    assert link_outcomes(a,[trade | dict(created_at=signal)])[0]['timing'] == 'POST_CONFIRMATION_OR_UNKNOWN'
    for changes in (dict(signal_time=NOW.isoformat()), dict(symbol='OTHER'), dict(side='SELL'),dict(market='UK'),dict(original_opportunity={})):
        assert link_outcomes(a,[trade | changes]) == []
    assert link_outcomes(a | dict(signal_context={}),[trade]) == []
    assert (a,trade) == original


def test_completed_daily_sessions_and_next_open():
    from datetime import datetime
    raw = {s:dict(daily_closes={'2026-11-23':100,'2026-11-24':p}) for s,p in [('XLK',102),('SPY',101)]}
    for text in ('2026-11-24T23:00:00+00:00','2026-11-25T13:00:00+00:00'):
        a = assess(raw,mapping=mapping(),symbol='TEST',side='BUY',now=datetime.fromisoformat(text))
        assert a['alignment']=='SUPPORTIVE'
        assert a['sector_observation']['freshness']=='RECENT_SESSION'
        assert a['sector_observation']['prior_close_session']=='2026-11-23'
        assert a['relative_performance']['difference_percentage_points']==pytest.approx(1)
    a = assess(raw,mapping=mapping(),symbol='TEST',side='BUY',now=datetime.fromisoformat('2026-11-25T14:30:00+00:00'))
    assert a['alignment']=='UNKNOWN'


def test_persisted_provenance_is_reused(persisted):
    scanner,run,saved = persisted
    saved['universe_metadata'] = dict(records=[dict(yahoo_symbol='TEST',sector='Information Technology',
        sector_source='Verified fixture',sector_classified_at=NOW.isoformat())])
    scanner.save(run,saved)
    class Unexpected:
        def lookup(self,symbol): pytest.fail('Existing valid classification must be reused')
    a = assess_opportunity(run['scan_run_id'],0,provider=Provider(),classification_provider=Unexpected(),now=NOW)
    assert a['mapping']['source']=='Verified fixture'
    assert a['mapping']['sector']=='Technology'
