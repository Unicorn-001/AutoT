from tests.calendar_fixtures import SyntheticCalendar
"""Offline exact-boundary regressions for both advisory context services."""
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction
import json

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from autot.broad_market_context import precision
from autot.broad_market_context.service import assess as broad_assess, component, Rules, YahooBroadMarketProvider
from autot.broad_market_context.store import BroadMarketStore
from autot.market_data.yfinance_download import DownloadResult
from autot.sector_context.service import assess as sector_assess
from autot.sector_context.store import SectorStore
from tests.test_broad_market_context import NOW
from tests.test_market_context import persisted
from tests.test_market_context_web import app_body
from tests.test_sector_context import mapping


def bar(prior, price):
    return dict(price=price, timestamp=NOW, daily_closes={'2026-11-23': prior})


def sector(prior, price, spy_prior='100', spy_price='100', side='BUY', **kwargs):
    return sector_assess({'XLK':bar(prior,price), 'SPY':bar(spy_prior,spy_price)},
                        mapping=mapping(), symbol='TEST', side=side, now=NOW, **kwargs)


@pytest.mark.parametrize('price,state', [
    ('70.35','BULLISH'), ('70.349999999999999999999999999999','NEUTRAL'),
    ('70.350000000000000000000000000001','BULLISH'),
    ('69.65','BEARISH'), ('69.650000000000000000000000000001','NEUTRAL'),
    ('69.649999999999999999999999999999','BEARISH'),
])
def test_exact_absolute_boundaries_and_neighbours(price,state):
    a=sector('70',price)
    assert a['sector_observation']['state']==state
    b=broad_assess({s:bar('70',price) for s in ('SPY','QQQ')},now=NOW,side='BUY')
    assert b['components']['SPY']['state']==state
    assert b['market_regime']=={'BULLISH':'RISK_ON','BEARISH':'RISK_OFF','NEUTRAL':'NEUTRAL'}[state]
    exact=(Fraction(Decimal(price))-70)/70*100
    assert precision.decode(a['sector_observation']['daily_change_percent_exact'])==exact
    if price in ('70.35','69.65'):
        assert a['sector_observation']['daily_change_percent_text']==('0.5' if state=='BULLISH' else '-0.5')


@pytest.mark.parametrize('price,spy_price,side,strength,alignment', [
    ('99.5','79.4','SELL','OUTPERFORMING','MIXED'),
    ('99.5','79.4','BUY','OUTPERFORMING','OPPOSED'),
    ('100.5','80.2','BUY','OUTPERFORMING','SUPPORTIVE'),
    ('100.5','80.2','SELL','OUTPERFORMING','OPPOSED'),
    ('100.5','80.6','BUY','UNDERPERFORMING','MIXED'),
    ('100.5','80.6','SELL','UNDERPERFORMING','OPPOSED'),
    ('99.5','79.8','SELL','UNDERPERFORMING','SUPPORTIVE'),
    ('99.5','79.8','BUY','UNDERPERFORMING','OPPOSED'),
])
def test_relative_boundaries_buy_sell(price,spy_price,side,strength,alignment):
    a=sector('100',price,'80',spy_price,side)
    r=a['relative_performance']
    assert r['classification']==strength and a['alignment']==alignment
    expected='0.25' if strength=='OUTPERFORMING' else '-0.25'
    assert r['difference_percentage_points_text']==expected
    assert precision.decode(r['difference_percentage_points_exact'])==Fraction(Decimal(expected))


@pytest.mark.parametrize('spy_price,strength', [
    ('79.399999999999999999999999999999','OUTPERFORMING'),
    ('79.400000000000000000000000000001','IN_LINE'),
    ('79.799999999999999999999999999999','IN_LINE'),
    ('79.800000000000000000000000000001','UNDERPERFORMING'),
])
def test_relative_neighbours_not_rounded_into_boundary(spy_price,strength):
    a=sector('100','99.5','80',spy_price,'SELL')
    assert a['relative_performance']['classification']==strength
    # Compatibility floats can lose digits; exact evidence/display must not.
    exact=precision.decode(a['relative_performance']['difference_percentage_points_exact'])
    assert exact not in (Fraction(1,4),Fraction(-1,4))
    assert a['relative_performance']['difference_percentage_points_text'] not in ('0.25','-0.25')


@pytest.mark.parametrize('price,state', [
    ('73.5','RISING'),('73.499999999999999999999999999999','NEUTRAL'),
    ('73.500000000000000000000000000001','RISING'),
    ('66.5','FALLING'),('66.500000000000000000000000000001','NEUTRAL'),
    ('66.499999999999999999999999999999','FALLING'),
])
def test_vix_threshold_preserved(price,state):
    c=component('^VIX',bar('70',price),'offline',Rules(),NOW,calendar=SyntheticCalendar())
    assert c['state']==state


def test_repeating_ratios_remain_exact_and_context_independent():
    with localcontext() as context:
        context.prec=2
        a=sector('3','4','1200','1597')
        b=sector('70','70.35')
    r=a['relative_performance']
    assert r['sector_change_percent_text']=='100/3'
    assert r['spy_change_percent_text']=='397/12'
    assert r['difference_percentage_points_text']=='0.25'
    assert r['classification']=='OUTPERFORMING'
    assert b['sector_observation']['state']=='BULLISH'


@pytest.mark.parametrize('value', [None,True,False,'bad','NaN','Infinity','-Infinity',0,-1,
    Decimal('NaN'),Decimal('sNaN'),float('nan'),float('inf'),'1e999','1e-999'])
@pytest.mark.parametrize('field', ['price','prior'])
def test_missing_invalid_inputs(value,field):
    a=sector(value if field=='prior' else '70',value if field=='price' else '70.35')
    assert a['alignment']=='UNKNOWN'
    assert a['sector_observation']['daily_change_percent_exact'] is None
    assert a['relative_performance']['difference_percentage_points_exact'] is None
    json.dumps(a,allow_nan=False)


def test_float_and_decimal_provider_values_use_string_representation():
    for prior,price in [(70,70.35),('70','70.35'),(Decimal('70'),Decimal('70.35'))]:
        a=sector(prior,price)
        assert a['sector_observation']['daily_change_percent_text']=='0.5'
        assert a['sector_observation']['state']=='BULLISH'


def test_yahoo_extraction_does_not_coerce_decimal_strings_to_float(monkeypatch):
    price='70.349999999999999999999999999999'
    class Pool:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def download(self,symbols,period,interval):
            values=[price] if interval=='1m' else ['70']
            index=pd.DatetimeIndex([NOW]) if interval=='1m' else pd.DatetimeIndex(['2026-11-23'])
            return {s:DownloadResult(data=pd.DataFrame({'Close':values},index=index)) for s in symbols}
    monkeypatch.setattr('autot.broad_market_context.service.YahooDownloadPool',Pool)
    raw=YahooBroadMarketProvider().snapshot()
    assert raw['SPY']['price']==Decimal(price)
    a=broad_assess(raw,now=NOW)
    assert a['components']['SPY']['state']=='NEUTRAL'
    assert a['components']['SPY']['price_text']==price


def test_json_persistence_versions_and_legacy_evidence(persisted):
    _,run,_=persisted
    a=sector('100','99.5','80','79.4','SELL',scanner_run_id=run['scan_run_id'],opportunity_id='0')
    b=broad_assess({'SPY':bar('70','70.35')},now=NOW,scanner_run_id=run['scan_run_id'],opportunity_id='0')
    for store,new,legacy_version in [(SectorStore(),a,'sector-context-v1'),
                                     (BroadMarketStore(),b,'broad-market-v1-session-daily')]:
        old=deepcopy(new)
        old['assessment_id']+='-legacy'
        old['rule_version']=legacy_version
        old['alignment']='UNKNOWN'
        store.save(old)
        store.save(new)
        restarted=type(store)()
        assert restarted.history(run['scan_run_id'],'0')==[new,old]
        assert json.loads(json.dumps(new,allow_nan=False))==new
        assert new['rule_version']==legacy_version+'-exact'


def test_ui_exact_display_and_legacy_not_reclassified(persisted):
    _,run,_=persisted
    a=sector('100','99.5','80','79.4','SELL',scanner_run_id=run['scan_run_id'],opportunity_id='0')
    SectorStore().save(a)
    broad=broad_assess({'SPY':bar('70','70.35')},now=NOW,scanner_run_id=run['scan_run_id'],opportunity_id='0')
    BroadMarketStore().save(broad)
    app=AppTest.from_function(app_body).run()
    assert not app.exception
    assert app.dataframe[0].value.iloc[0].daily_change_percent=='0.5'
    assert any('Difference: 0.25 percentage points' in m.value for m in app.markdown)
    assert any('OUTPERFORMING' in m.value and 'MIXED' in m.value for m in app.markdown)
    # Actual legacy shape: no exact fields. Preserve even an old boundary error.
    old=deepcopy(a)
    old['assessment_id']+='-old'
    old['rule_version']='sector-context-v1'
    old['alignment']='SUPPORTIVE'
    old['relative_performance']['classification']='IN_LINE'
    old['relative_performance']['difference_percentage_points']=.2499999999999929
    for record in (old['relative_performance'],old['sector_observation'],old['spy_observation']):
        for k in list(record):
            if k.endswith(('_text','_exact')): record.pop(k)
    SectorStore().save(old)
    app=AppTest.from_function(app_body).run()
    assert not app.exception
    assert any('IN_LINE' in m.value and 'SUPPORTIVE' in m.value for m in app.markdown)
    assert SectorStore().history(run['scan_run_id'],'0')==[old,a]
