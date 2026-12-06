"""Official schedule examples and isolated holiday recovery regression tests."""
from copy import deepcopy
from datetime import date, timedelta
import hashlib
import json

import pandas as pd
import pytest

from autot.paper_trade.sessions import SessionCalendar, CalendarUnavailable, utc, BAR
from autot.paper_trade.service import PaperTradingService, build_snapshot, initial_state
from autot.paper_trade.ledger import Ledger
from autot.paper_trade.recovery import proposal, diagnose
from autot.paper_trade.scan_context import observe_analysis
from autot.broad_market_context.sessions import saved_calendar
from tests.test_prospective_paper import opportunity, Provider, bar


@pytest.mark.parametrize('day,opening,closing', [
    ('2026-11-25', '14:30', '21:00'), ('2026-11-27', '14:30', '18:00'),
    ('2026-03-06', '14:30', '21:00'), ('2026-03-09', '13:30', '20:00'),
    ('2026-10-30', '13:30', '20:00'), ('2026-11-02', '14:30', '21:00'),
    ('2026-12-24', '14:30', '18:00'),
])
def test_official_us_sessions(day, opening, closing):
    bounds = SessionCalendar().bounds('US', date.fromisoformat(day))
    assert [b.strftime('%H:%M') for b in bounds] == [opening, closing]


@pytest.mark.parametrize('day', ['2026-11-26', '2026-12-25', '2026-11-28', '2026-11-29', '2026-07-03'])
def test_closed_days(day):
    assert SessionCalendar().bounds('US', date.fromisoformat(day)) is None


def test_next_previous_and_completed_early_close():
    c = SessionCalendar()
    opening = c.next_open('US', utc('2026-11-25T21:00:00+00:00'))
    assert opening == utc('2026-11-27T14:30:00+00:00')
    assert c.previous_session('US', date(2026, 11, 27)) == date(2026, 11, 25)
    assert c.next_open('US', utc('2026-11-27T18:00:00+00:00')) == utc('2026-11-30T14:30:00+00:00')
    stamps = list(c.completed_starts('US', opening, utc('2026-11-27T22:00:00+00:00')))
    assert len(stamps) == 42 and stamps[-1].strftime('%H:%M') == '17:55'
    assert not c.completed_daily('US', date(2026, 11, 27), utc('2026-11-27T17:59:00+00:00'))
    assert c.completed_daily('US', date(2026, 11, 27), utc('2026-11-27T18:00:00+00:00'))


def test_london_not_us_and_unsupported():
    c = SessionCalendar()
    assert c.bounds('UK', date(2026, 11, 26)) is not None
    assert c.bounds('UK', date(2026, 12, 24))[1].strftime('%H:%M') == '12:30'
    assert c.bounds('UK', date(2026, 12, 28)) is None
    for market, day in [('IN', date(2026, 11, 25)), ('US', date(2029, 1, 1)), ('US', date(1999, 1, 1))]:
        with pytest.raises(CalendarUnavailable): c.bounds(market, day)
    for symbol in ['^VIX', 'ES=F', 'AAPL261218C00100000', 'INFY.NS', 'BTC-USD']:
        with pytest.raises(CalendarUnavailable): c.validate_instrument('US', symbol)


def test_daily_scan_observation_preserves_input_and_uses_real_close():
    contexts = {}
    frame = pd.DataFrame({'Close': [100]}, index=pd.to_datetime(['2026-11-27']))
    wrapper = observe_analysis(lambda *args: 'unchanged', contexts, interval='1d', market='US',
                               clock=lambda: utc('2026-11-27T18:01:00+00:00'))
    assert wrapper('PHM', frame, None, None) == 'unchanged'
    assert contexts['PHM']['signal_time'] == '2026-11-27T18:00:00+00:00'
    frame.index = pd.to_datetime(['2026-11-26'])
    wrapper('PHM', frame, None, None)
    assert not contexts['PHM']['eligible']


@pytest.fixture
def holiday_trade(tmp_path):
    ledger = Ledger(tmp_path / 'isolated.sqlite3')
    c = SessionCalendar()
    snapshot = build_snapshot(opportunity(symbol='PHM'), market='US', index_name='Test',
        signal_time=utc('2026-11-25T21:00:00+00:00'), created_at=utc('2026-11-25T21:14:00+00:00'),
        timeframe='1d', quote_currency='USD', capital=10000, risk_percent=1, metadata={}, calendar=c)
    assert snapshot['eligible_at'] == '2026-11-27T14:30:00+00:00'
    snapshot['eligible_at'] = '2026-11-26T14:30:00+00:00'
    snapshot.pop('calendar')  # Faithful pre-V2 fixture; production records never touched.
    return ledger, ledger.confirm('original-confirmation', snapshot, initial_state()), c


def test_recovery_read_only_authorization_restart_and_no_duplicate_fills(holiday_trade):
    ledger, trade, c = holiday_trade
    before = ledger.get(trade['trade_id'])
    digest = hashlib.sha256(ledger.path.read_bytes()).hexdigest()
    p = diagnose(ledger.path, c)[0]['proposal']
    assert hashlib.sha256(ledger.path.read_bytes()).hexdigest() == digest
    assert ledger.get(trade['trade_id']) == before
    assert p['original_calendar']['version'] == '1'
    assert p['corrected_calendar']['version'] == '4.13.4'
    provider = Provider([bar(stamp=utc(p['corrected_eligible_at']))])
    end = utc(p['corrected_eligible_at']) + BAR
    service = PaperTradingService(ledger, provider, c, clock=lambda: end)
    blocked = service.update_positions()[0]
    assert not provider.calls and blocked['fill_price'] is None
    assert blocked['diagnostic']['category'] == 'RECOVERY_AUTHORIZATION_REQUIRED'
    assert blocked['diagnostic']['expected_execution_session'] == '2026-11-27'
    with pytest.raises(ValueError): ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='', calendar=c)
    tampered = dict(p, corrected_eligible_at='2026-11-30T14:30:00+00:00')
    with pytest.raises(ValueError): ledger.authorize_calendar_recovery(trade['trade_id'], tampered, authorized_by='fixture user', calendar=c)
    with pytest.raises(ValueError, match='stale'):
        ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture user', calendar=c)
    p = proposal(ledger.get(trade['trade_id']), c)
    authorized = ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture user', calendar=c)
    assert authorized['eligible_at'] == trade['eligible_at']
    assert authorized['original_opportunity'] == trade['original_opportunity']
    assert authorized == ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture user', calendar=c)
    blocked = service.update_positions()[0]
    assert blocked['filled_at'] is None and blocked['status'] == 'PENDING_ENTRY'
    assert blocked['diagnostic']['category'] == 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'
    restarted = PaperTradingService(Ledger(ledger.path), provider, c, clock=lambda: end)
    assert restarted.update_positions()[0]['fill_price'] is None
    assert sum(e['event_type'] == 'ENTRY_FILLED' for e in ledger.events(trade['trade_id'])) == 0
    assert not provider.calls
    # Diagnostic revisions do not invalidate an already committed identical grant.
    assert restarted.ledger.authorize_calendar_recovery(trade['trade_id'], p,
               authorized_by='fixture user', calendar=c)['calendar_recovery'] == authorized['calendar_recovery']


def test_authorization_does_not_invent_missing_opening(holiday_trade):
    ledger, trade, c = holiday_trade
    p = proposal(trade, c)
    ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture user', calendar=c)
    opening = utc(p['corrected_eligible_at'])
    provider = Provider([bar(stamp=opening + BAR)])
    result = PaperTradingService(ledger, provider, c, clock=lambda: opening + 2 * BAR).update_positions()[0]
    assert result['status'] == 'PENDING_ENTRY' and result['filled_at'] is None
    assert result['diagnostic']['category'] == 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'
    assert not provider.calls


def test_saved_calendar_does_not_reinterpret_old_assessments():
    old = {'model': 'SessionCalendar', 'weekday_fallback': True, 'overrides': []}
    original = deepcopy(old)
    assert saved_calendar(old) is None and old == original
    assert saved_calendar(SessionCalendar().metadata()).bounds('US', date(2026, 11, 26)) is None
    assert saved_calendar(dict(SessionCalendar().metadata(), version='other')) is None


def test_monitor_stops_at_early_close(tmp_path):
    # Normal V2 entry, not a recovery: preserve normal execution coverage.
    ledger = Ledger(tmp_path / 'normal.sqlite3')
    c = SessionCalendar()
    snapshot = build_snapshot(opportunity(symbol='PHM'), market='US', index_name='Test',
        signal_time=utc('2026-11-25T21:00:00+00:00'), created_at=utc('2026-11-25T21:14:00+00:00'),
        timeframe='1d', quote_currency='USD', capital=10000, risk_percent=1, metadata={}, calendar=c)
    trade = ledger.confirm('normal', snapshot, initial_state())
    p = {'corrected_eligible_at': trade['eligible_at']}
    opening = utc(p['corrected_eligible_at'])
    end = [utc('2026-11-27T18:00:00+00:00')]
    provider = Provider([bar(stamp=opening + i * BAR) for i in range(42)])
    service = PaperTradingService(ledger, provider, c, clock=lambda: end[0])
    result = service.update_positions()[0]
    assert result['last_checked_at'] == '2026-11-27T17:55:00+00:00'
    assert not result['review_required']
    end[0] += timedelta(hours=4)
    service.update_positions()
    assert len(provider.calls) == 1


def test_calendar_unavailable_is_a_per_trade_diagnostic(holiday_trade):
    ledger, trade, c = holiday_trade
    class MissingCalendar(SessionCalendar):
        def bounds(self, *args): raise CalendarUnavailable('private implementation detail')
    provider = Provider()
    service = PaperTradingService(ledger, provider, MissingCalendar(),
                                  clock=lambda: utc('2026-11-30T20:00:00+00:00'))
    result = service.update_positions()[0]
    assert result['diagnostic']['category'] == 'CALENDAR_UNAVAILABLE'
    assert not provider.calls and result['fill_price'] is None
    assert 'private' not in json.dumps(result['diagnostic'])


def test_scheduler_uses_holiday_and_early_close():
    from autot.daily_scanner import slot
    request = dict(market='US', interval='1d', state={'settings': {'monitoring': {'daily_scan_time_local': '12:00'}}})
    assert slot(request, utc('2026-11-26T20:00:00+00:00'))[1] is None
    assert slot(request, utc('2026-11-27T20:00:00+00:00'))[1] == utc('2026-11-27T18:30:00+00:00')


def test_closed_dates_at_coverage_edges_and_unknown_custom_provenance():
    c = SessionCalendar()
    assert c.bounds('US', date(2000, 1, 1)) is None
    assert c.bounds('US', date(2028, 12, 31)) is None
    class CustomCalendar(SessionCalendar):
        pass
    assert saved_calendar(CustomCalendar().metadata()) is None
