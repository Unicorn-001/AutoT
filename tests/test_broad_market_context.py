from copy import deepcopy
from datetime import date, datetime, time, timedelta, timezone
import sqlite3

import pandas as pd
import pytest

from autot.broad_market_context.service import (
    Rules, SYMBOLS, YahooBroadMarketProvider, assess, collect, component,
)
from autot.broad_market_context.store import BroadMarketStore, assess_opportunity, link_outcomes
from autot.market_data.yfinance_download import DownloadResult
from autot.paper_trade.ledger import Ledger
from autot.paper_trade.sessions import SessionCalendar
from tests.test_market_context import persisted

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)


def data(spy=1, qqq=1, vix=-6):
    return {s: dict(price=100 + change, timestamp=NOW - timedelta(seconds=60),
                   daily_closes={'2026-11-23': 100})
            for s, change in zip(SYMBOLS, (spy, qqq, vix))}


class Provider:
    source = 'Offline fixture'
    metadata = {'interval': '1m'}

    def snapshot(self):
        return data()


@pytest.mark.parametrize('spy,qqq,vix,regime', [
    (1, 1, -6, 'RISK_ON'), (-1, -1, 6, 'RISK_OFF'), (1, -1, 0, 'NEUTRAL'),
    (1, 1, 6, 'NEUTRAL'), (-1, -1, -6, 'NEUTRAL'), (0, 0, 0, 'NEUTRAL'),
    (.5, .5, -5, 'RISK_ON'), (-.5, -.5, 5, 'RISK_OFF'), (.49, .49, 0, 'NEUTRAL'),
])
def test_regimes(spy, qqq, vix, regime):
    class VerifiedFixtureCalendar(SessionCalendar):
        supports_vix = True  # Synthetic evidence exercises unchanged regime thresholds.
    result = assess(data(spy, qqq, vix), now=NOW, side='BUY', calendar=VerifiedFixtureCalendar())
    assert result['market_regime'] == regime
    assert result['alignment'] == ('MIXED' if regime == 'NEUTRAL' else 'SUPPORTIVE' if regime == 'RISK_ON' else 'OPPOSED')


@pytest.mark.parametrize('side,change,expected', [('BUY', 1, 'SUPPORTIVE'), ('BUY', -1, 'OPPOSED'),
                                               ('SELL', -1, 'SUPPORTIVE'), ('SELL', 1, 'OPPOSED')])
def test_alignment(side, change, expected):
    assert assess(data(change, change, 0), now=NOW, side=side)['alignment'] == expected


def test_missing_vix_and_equities_and_all_unavailable():
    raw = data()
    del raw['^VIX']
    a = assess(raw, now=NOW, side='BUY')
    assert a['market_regime'] == 'RISK_ON'
    assert a['components']['^VIX']['state'] == 'UNKNOWN'
    assert 'VOLATILITY_CONTEXT_UNAVAILABLE' in a['reason_codes']
    del raw['SPY']
    assert assess(raw, now=NOW)['market_regime'] == 'UNKNOWN'
    a = assess({}, now=NOW, side='SELL')
    assert a['alignment'] == a['market_regime'] == 'UNKNOWN'
    assert all(c['availability'] == 'UNAVAILABLE' for c in a['components'].values())


@pytest.mark.parametrize('seconds,freshness', [(900, 'LIVE'), (901, 'STALE'), (-1, 'UNKNOWN')])
def test_freshness(seconds, freshness):
    raw = data()
    raw['SPY']['timestamp'] = NOW - timedelta(seconds=seconds)
    a = assess(raw, now=NOW)
    assert a['components']['SPY']['freshness'] == freshness
    assert a['market_regime'] == ('RISK_ON' if freshness == 'LIVE' else 'UNKNOWN')


@pytest.mark.parametrize('field,value', [('price', float('nan')), ('price', True), ('price', 0),
    ('daily_closes', {}), ('timestamp', None), ('timestamp', datetime(2026, 11, 24)),
    ('daily_closes', {'ambiguous': 100})])
def test_invalid_component(field, value):
    raw = data()['SPY']
    raw[field] = value
    assert component('SPY', raw, 'test', Rules(), NOW)['state'] == 'UNKNOWN'


def test_rules_isolated_and_validated():
    assert assess(data(), now=NOW, rules=Rules(equity_change_percent=2))['market_regime'] == 'NEUTRAL'
    for value in (0, -1, float('inf'), True):
        with pytest.raises(ValueError):
            Rules(max_age_seconds=value)


def test_provider_failure():
    class Broken(Provider):
        def snapshot(self):
            raise RuntimeError('offline')
    a = collect(provider=Broken(), now=NOW, side='BUY')
    assert a['market_regime'] == a['alignment'] == 'UNKNOWN'
    assert a['provider'] == 'Offline fixture'


def test_yahoo_adapter_preserves_missing_vix_and_prior_close(monkeypatch):
    idx = pd.to_datetime(['2026-11-23T20:59Z', '2026-11-24T14:58Z', '2026-11-24T14:59Z'])
    frame = pd.DataFrame({'Close': [87, 100.5, 101]}, index=idx)
    daily = pd.DataFrame({'Close': [100, 999]}, index=pd.to_datetime(['2026-11-23', '2026-11-24']))
    original = frame.copy()
    class Pool:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def download(self, symbols, period, interval):
            assert symbols == list(SYMBOLS)
            assert (period, interval) in [('5d', '1m'), ('1mo', '1d')]
            chosen = frame if interval == '1m' else daily
            return {'SPY': DownloadResult(data=chosen), 'QQQ': DownloadResult(data=chosen),
                    '^VIX': DownloadResult(error=ValueError('unsupported'))}
    monkeypatch.setattr('autot.broad_market_context.service.YahooDownloadPool', Pool)
    a = collect(now=NOW)
    assert a['components']['SPY']['prior_close'] == 100
    assert a['components']['SPY']['price'] == 101
    assert a['components']['SPY']['daily_change_percent'] == 1
    assert a['components']['^VIX']['state'] == 'UNKNOWN'
    assert a['provider'] == 'Yahoo'
    pd.testing.assert_frame_equal(original, frame)


def test_persistence_restart_and_frozen_decisions(persisted):
    from autot.market_context.assessment import assess as assess_price
    from tests.test_market_context import setup
    scanner, run, saved = persisted
    original = deepcopy(saved)
    ledger = Ledger()
    before = (scanner.path.read_bytes(), ledger.path.read_bytes(), assess_price(**setup(), assessed_at=NOW.isoformat()))
    a = assess_opportunity(run['scan_run_id'], 0, provider=Provider(), now=NOW)
    assert BroadMarketStore().history(run['scan_run_id'], 0) == [a]
    b = assess_opportunity(run['scan_run_id'], 0, provider=Provider(), now=NOW)
    assert BroadMarketStore().history(run['scan_run_id'], 0) == [b, a]
    with pytest.raises(sqlite3.IntegrityError):
        BroadMarketStore().save(a)
    assert scanner.path.read_bytes() == before[0] and ledger.path.read_bytes() == before[1]
    assert saved == original == scanner.latest()
    after = assess_price(**setup(), assessed_at=NOW.isoformat())
    assert {k: v for k, v in after.items() if k != 'assessment_id'} == {
        k: v for k, v in before[2].items() if k != 'assessment_id'}
    for index in (-1, 1, True):
        with pytest.raises(ValueError):
            assess_opportunity(run['scan_run_id'], index, provider=Provider())


def test_outcome_linkage_no_lookahead_or_mutation(persisted):
    scanner, run, saved = persisted
    signal = (NOW - timedelta(days=1)).isoformat()
    saved['paper_signal_context'] = {'TEST': dict(signal_time=signal, market='US')}
    scanner.save(run, saved)
    a = assess_opportunity(run['scan_run_id'], 0, provider=Provider(), now=NOW)
    trade = dict(original_opportunity=saved['outputs']['trade_opportunities'][0], signal_time=signal,
                 symbol='TEST', side='BUY', market='US', trade_id='one', status='CLOSED', realized_pnl='12',
                 currency='USD', mode='FORWARD_TEST', created_at=(NOW + timedelta(minutes=1)).isoformat())
    original = deepcopy(trade)
    result = link_outcomes(a, [trade])
    assert result[0]['timing'] == 'PRE_CONFIRMATION' and result[0]['realized_pnl'] == '12'
    assert trade == original
    trade['created_at'] = (NOW - timedelta(minutes=1)).isoformat()
    assert link_outcomes(a, [trade])[0]['timing'] == 'POST_CONFIRMATION_OR_UNKNOWN'
    trade['signal_time'] = NOW.isoformat()
    assert link_outcomes(a, [trade]) == []
    assert link_outcomes(dict(a, signal_context={}), [original]) == []


def session_data():
    return {s: dict(price=101, timestamp='2026-11-24T20:59:00Z',
                   daily_closes={'2026-11-20': 98, '2026-11-23': 100, '2026-11-24': 102})
            for s in SYMBOLS}


@pytest.mark.parametrize('now,expected,price,prior,kind', [
    ('2026-11-24T13:00:00Z', 'RECENT_SESSION', 100, 98, 'DAILY_CLOSE'),
    ('2026-11-24T21:00:00Z', 'RECENT_SESSION', 102, 100, 'DAILY_CLOSE'),
    ('2026-11-24T23:00:00Z', 'RECENT_SESSION', 102, 100, 'DAILY_CLOSE'),
    ('2026-11-25T13:00:00Z', 'RECENT_SESSION', 102, 100, 'DAILY_CLOSE'),
    ('2026-11-25T14:30:00Z', 'STALE', 101, 100, 'INTRADAY'),
])
def test_session_reference_selection(now, expected, price, prior, kind):
    raw = session_data()
    if now == '2026-11-24T13:00:00Z':
        for v in raw.values():
            v['timestamp'] = '2026-11-23T20:59:00Z'
            v['price'] = 99  # daily close wins; future daily row is never used
    a = assess(raw, now=pd.Timestamp(now).to_pydatetime())
    c = a['components']['SPY']
    assert (c['freshness'], c['price'], c['prior_close'], c['observation_kind']) == (expected, price, prior, kind)
    assert c['daily_change_percent'] == pytest.approx((price - prior) / prior * 100)
    assert c['state'] != 'UNKNOWN' if expected == 'RECENT_SESSION' else c['state'] == 'UNKNOWN'


def test_weekend_and_next_open_and_missing_expected_session():
    raw = {s: dict(daily_closes={'2026-11-19': 100, '2026-11-20': 101}) for s in SYMBOLS}
    for now in ['2026-11-21T17:00Z', '2026-11-22T17:00Z', '2026-11-23T13:00Z']:
        a = assess(raw, now=pd.Timestamp(now).to_pydatetime())
        assert a['components']['SPY']['freshness'] == 'RECENT_SESSION'
        assert a['components']['SPY']['state'] == 'BULLISH'
    a = assess(raw, now=pd.Timestamp('2026-11-23T22:00Z').to_pydatetime())
    assert a['components']['SPY']['freshness'] == 'STALE'
    assert a['market_regime'] == 'UNKNOWN'


def test_explicit_holiday_and_early_close_overrides():
    calendar = SessionCalendar({('US', date(2026, 11, 26)): None,
                                ('US', date(2026, 11, 27)): (time(9, 30), time(13))})
    raw = {s: dict(daily_closes={'2026-11-24': 100, '2026-11-25': 101, '2026-11-27': 102}) for s in SYMBOLS}
    for now in ['2026-11-26T17:00Z', '2026-11-27T13:00Z', '2026-11-27T18:01Z']:
        a = assess(raw, now=pd.Timestamp(now).to_pydatetime(), calendar=calendar)
        c = a['components']['SPY']
        assert c['freshness'] == 'RECENT_SESSION'
        assert c['prior_close'] == (101 if now.endswith('18:01Z') else 100)
        assert len(a['calendar']['overrides']) == 2
    # The default now knows Thanksgiving without an override.
    a = assess(raw, now=pd.Timestamp('2026-11-27T13:00Z').to_pydatetime())
    assert a['components']['SPY']['freshness'] == 'RECENT_SESSION'


def test_terminal_minute_carry_forward_requires_completed_session_reference():
    raw = session_data()
    for v in raw.values():
        del v['daily_closes']['2026-11-24']  # current daily close not published yet
    a = assess(raw, now=pd.Timestamp('2026-11-24T22:00Z').to_pydatetime())
    assert a['components']['SPY']['freshness'] == 'RECENT_SESSION'
    assert a['components']['SPY']['prior_close'] == 100
    for v in raw.values():
        v['timestamp'] = '2026-11-24T20:50Z'  # incomplete session observation
    a = assess(raw, now=pd.Timestamp('2026-11-24T22:00Z').to_pydatetime())
    assert a['components']['SPY']['freshness'] == 'STALE'


@pytest.mark.parametrize('stamp', ['2026-11-24T13:00Z', '2026-11-22T15:00Z', None, '2026-11-24T15:01Z'])
def test_ambiguous_or_invalid_session_timestamp(stamp):
    raw = data()
    raw['SPY']['timestamp'] = stamp
    c = assess(raw, now=NOW)['components']['SPY']
    assert c['freshness'] == c['state'] == 'UNKNOWN'


def test_missing_exact_daily_reference_does_not_skip_to_older_session():
    raw = data()
    raw['SPY']['daily_closes'] = {'2026-11-20': 99, '2026-11-24': 999}
    c = assess(raw, now=NOW)['components']['SPY']
    assert c['prior_close'] is None and c['state'] == 'UNKNOWN'
    assert 'PRIOR_CLOSE_UNAVAILABLE' in c['reason_codes']


def test_collection_never_calls_trading_mutators(persisted, monkeypatch):
    from autot.paper_trade.service import PaperTradingService
    from autot.broker.etoro.client import Client
    def forbidden(*args, **kwargs):
        pytest.fail('Advisory collection called a trading mutation/provider')
    monkeypatch.setattr(PaperTradingService, 'confirm', forbidden)
    monkeypatch.setattr(Client, 'request', forbidden)
    monkeypatch.setattr(Ledger, 'all', forbidden)
    _, run, _ = persisted
    a = assess_opportunity(run['scan_run_id'], 0, provider=Provider(), now=NOW)
    assert a['advisory_only'] is True


def test_vix_same_day_daily_completion_not_assumed_from_equity_close():
    a = assess(session_data(), now=pd.Timestamp('2026-11-24T22:00Z').to_pydatetime())
    c = a['components']['^VIX']
    assert c['state'] == 'UNKNOWN'
    assert c['price'] == 101  # no substitution with potentially unfinished daily value
    assert 'VIX_CALENDAR_UNAVAILABLE' in c['reason_codes']
    raw = session_data()
    raw['^VIX']['timestamp'] = '2026-11-24T21:15Z'
    a = assess(raw, now=pd.Timestamp('2026-11-25T13:00Z').to_pydatetime())
    assert a['components']['^VIX']['freshness'] == 'UNKNOWN'
    assert a['components']['^VIX']['price'] == 101
    assert a['components']['^VIX']['observation_kind'] == 'INTRADAY'


def test_calendar_roundtrip_and_saved_freshness():
    from autot.broad_market_context.sessions import calendar_metadata, saved_calendar, freshness
    calendar = SessionCalendar({('US', date(2026, 11, 26)): None})
    saved = saved_calendar(calendar_metadata(calendar))
    assert saved.overrides == calendar.overrides
    stamp = pd.Timestamp('2026-11-25T21:00Z').to_pydatetime()
    now = pd.Timestamp('2026-11-26T16:00Z').to_pydatetime()
    assert freshness(stamp, 'DAILY_CLOSE', now, 900, saved) == 'RECENT_SESSION'
    assert saved_calendar(None) is None
