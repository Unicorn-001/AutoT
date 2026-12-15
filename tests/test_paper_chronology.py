"""Account chronology fixtures: no network, settings or production ledger IO."""
from datetime import timedelta

from autot.paper_trade.intraday import IntradayBatch
from autot.paper_trade.ledger import Ledger
from autot.paper_trade.service import PaperTradingService
from autot.paper_trade.performance import journal_entry
from tests.test_prospective_paper import CREATED, OPEN, BAR, opportunity, bar


class Market:
    def __init__(self, bars):
        self.bars = bars

    def get_intraday_bars(self, symbol, start, end, interval='5m'):
        return IntradayBatch(self.bars[symbol], 'USD', 'Offline chronology')


def scenario(path, continuous, closing=None, opening=None):
    now = [CREATED]
    bars = {'AAPL': [opening or bar(), closing or bar(h=112, stamp=OPEN+BAR)]}
    for symbol in ('MSFT', 'NVDA', 'AMD', 'META'):
        bars[symbol] = [bar(101, 102, 99, 101), bar(101, 102, 99, 101, OPEN+BAR)]
    service = PaperTradingService(Ledger(path), Market(bars), clock=lambda: now[0])
    for i, symbol in enumerate(bars):
        service.confirm(symbol, opportunity('BUY' if i == 0 else 'SELL', symbol),
                        market='US', index_name='Fixture', signal_time=CREATED-timedelta(hours=1),
                        timeframe='1d', quote_currency='USD', capital=10000, risk_percent=1, metadata={})
    if continuous:
        now[0] = OPEN+BAR
        service.update_positions()
    now[0] = OPEN+2*BAR
    service.update_positions()
    return service


def outcomes(service):
    fields = ('symbol', 'status', 'quantity', 'fill_price', 'filled_at', 'closed_at',
              'realized_pnl', 'unrealized_pnl', 'exit_reason', 'last_checked_at')
    return [{k: t[k] for k in fields} for t in service.ledger.all()]


def test_earlier_entry_cannot_use_later_capital_release(tmp_path):
    timely = scenario(tmp_path/'timely.db', True)
    recovered = scenario(tmp_path/'recovered.db', False)
    assert timely.ledger.all()[1]['status'] == 'CANCELLED'
    assert outcomes(recovered) == outcomes(timely)
    assert recovered.ledger.summaries() == timely.ledger.summaries()


def performance(service):
    return [{k: v for k, v in journal_entry(t, service.ledger.events(t['trade_id'])).items()
             if k not in ('trade', 'trade_id')} for t in service.ledger.all()]


def assert_equivalent(first, second):
    assert outcomes(first) == outcomes(second)
    assert first.ledger.summaries() == second.ledger.summaries()
    assert performance(first) == performance(second)
    for a, b in zip(first.ledger.all(), second.ledger.all()):
        assert {k: v for k, v in (a['fill_time_risk_check'] or {}).items() if k != 'rechecked_at'} == {
            k: v for k, v in (b['fill_time_risk_check'] or {}).items() if k != 'rechecked_at'}
        assert a['cancelled_at'] == b['cancelled_at']


def test_later_realized_loss_and_multiple_closures(tmp_path):
    timely = scenario(tmp_path/'timely.db', True, bar(l=94, stamp=OPEN+BAR))
    recovered = scenario(tmp_path/'recovered.db', False, bar(l=94, stamp=OPEN+BAR))
    assert timely.ledger.all()[0]['realized_pnl'] == '-100'
    assert_equivalent(timely, recovered)
    # Close the surviving positions at different timestamps, then recover across
    # both timestamps in one pass. The original account now includes a real loss.
    for service in (timely, recovered):
        for i, symbol in enumerate(('MSFT', 'NVDA', 'AMD', 'META')):
            service.provider.bars[symbol] += [
                bar(101, 102 if i % 2 else 106, 99, 101, OPEN+2*BAR),
                bar(101, 106, 99, 101, OPEN+3*BAR)]
    timely.clock = lambda: OPEN+3*BAR
    timely.update_positions()
    for service in (timely, recovered):
        service.clock = lambda: OPEN+4*BAR
        service.update_positions()
    assert_equivalent(timely, recovered)
    assert len({t['closed_at'] for t in timely.ledger.all() if t['status'] == 'CLOSED'}) == 3


def test_same_timestamp_exit_cannot_fund_simultaneous_entries(tmp_path):
    # AAPL closes in the entry candle. All entry decisions precede that exit.
    other = scenario(tmp_path/'same.db', False, opening=bar(h=112))
    timely = scenario(tmp_path/'timely.db', True, opening=bar(h=112))
    assert_equivalent(timely, other)
    assert [t['status'] for t in other.ledger.all()] == ['CLOSED', 'CANCELLED', 'OPEN', 'OPEN', 'OPEN']
    assert other.ledger.all()[1]['cancelled_at'] == OPEN.isoformat()
    with other.ledger.connection() as db:
        kinds = [r[0] for r in db.execute("SELECT event_type FROM paper_trade_events ORDER BY event_id")]
    assert max(i for i, kind in enumerate(kinds) if kind == 'ENTRY_FILLED') < kinds.index('TRADE_CLOSED')


def test_restart_and_repeated_processing_preserve_audit(tmp_path):
    timely = scenario(tmp_path/'timely.db', True)
    recovered = scenario(tmp_path/'recovered.db', False)
    assert_equivalent(timely, recovered)
    before = recovered.ledger.all()
    events = [recovered.ledger.events(t['trade_id']) for t in before]
    restarted = PaperTradingService(Ledger(recovered.ledger.path), recovered.provider, clock=lambda: OPEN+2*BAR)
    restarted.update_positions()
    restarted.update_positions()
    assert restarted.ledger.all() == before
    assert [restarted.ledger.events(t['trade_id']) for t in before] == events


def test_missing_bar_blocks_later_account_events_and_can_resume(tmp_path):
    from tests.test_prospective_paper import confirm, Provider
    provider = Provider([bar(), bar(h=112, stamp=OPEN+2*BAR)])
    service = PaperTradingService(Ledger(tmp_path/'missing.db'), provider, clock=lambda: CREATED)
    confirm(service)
    confirm(service, key='second', create_another=True)
    service.clock = lambda: OPEN+3*BAR
    result = service.update_positions()
    assert all(t['last_checked_at'] == OPEN.isoformat() for t in result)
    assert all(t['review_required'] and t['status'] == 'OPEN' for t in result)
    provider.bars.append(bar(stamp=OPEN+BAR))
    service.update_positions()
    assert all(t['status'] == 'CLOSED' and not t['review_required'] for t in service.ledger.all())
    assert service.ledger.summaries()['USD']['realized_pnl'] == 400


def test_future_account_state_is_reported_without_rewriting_history(tmp_path):
    from autot.paper_trade.service import STATE_FIELDS
    from tests.test_prospective_paper import confirm, Provider
    service = PaperTradingService(Ledger(tmp_path/'legacy.db'), Provider([bar()]), clock=lambda: CREATED)
    first = confirm(service)
    confirm(service, key='second', create_another=True)
    state = {k: first.get(k) for k in STATE_FIELDS}
    state.update(status='CANCELLED', cancelled_at=(OPEN+BAR).isoformat())
    service.ledger.update(first, state)
    historical = service.ledger.get(first['trade_id'])
    service.clock = lambda: OPEN+BAR
    result = service.update_positions()[0]
    assert result['status'] == 'PENDING_ENTRY' and result['fill_price'] is None
    assert result['diagnostic']['category'] == 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'
    assert service.ledger.get(first['trade_id']) == historical


def test_interrupted_pass_rolls_back_entries_exits_and_audit(tmp_path, monkeypatch):
    import pytest
    from tests.test_prospective_paper import confirm, Provider
    service = PaperTradingService(Ledger(tmp_path/'atomic.db'), Provider([bar(h=112)]), clock=lambda: CREATED)
    confirm(service)
    before = service.ledger.all()
    events = service.ledger.events(before[0]['trade_id'])
    update = service.ledger.update
    calls = []
    def interrupted(*args, **kwargs):
        calls.append(1)
        result = update(*args, **kwargs)
        if len(calls) == 2:
            raise RuntimeError('simulated process interruption')
        return result
    monkeypatch.setattr(service.ledger, 'update', interrupted)
    service.clock = lambda: OPEN+BAR
    with pytest.raises(RuntimeError, match='interruption'):
        service.update_positions()
    assert service.ledger.all() == before
    assert service.ledger.events(before[0]['trade_id']) == events
    assert service.ledger.recent_runs()[0]['status'] == 'FAILED'
    monkeypatch.setattr(service.ledger, 'update', update)
    restarted = PaperTradingService(Ledger(service.ledger.path), service.provider, clock=service.clock)
    assert restarted.update_positions()[0]['status'] == 'CLOSED'


def test_currency_accounts_have_independent_missing_evidence_frontiers(tmp_path):
    from tests.test_prospective_paper import confirm
    from tests.calendar_fixtures import SyntheticCalendar
    class CurrencyMarket:
        def get_intraday_bars(self, symbol, start, end, interval='5m'):
            return IntradayBatch([] if symbol == 'AZN.L' else [bar(stamp=start)],
                                 'GBP' if symbol == 'AZN.L' else 'USD', 'Fixture')
    service = PaperTradingService(Ledger(tmp_path/'currency.db'), CurrencyMarket(),
                                  SyntheticCalendar(), clock=lambda: CREATED)
    uk = confirm(service, market='UK', key='uk')
    us = confirm(service, key='us')
    service.clock = lambda: OPEN+BAR
    service.update_positions()
    assert service.ledger.get(uk['trade_id'])['review_required']
    assert service.ledger.get(us['trade_id'])['status'] == 'OPEN'
    assert service.ledger.summaries()['GBP']['reserved'] == 2000
    assert service.ledger.summaries()['USD']['reserved'] == 2000


def test_new_admission_requires_processed_account_frontier(tmp_path):
    import pytest
    from tests.test_prospective_paper import confirm, Provider
    from autot.paper_trade.recovery import HistoricalAccountStateUnverified
    service = PaperTradingService(Ledger(tmp_path/'admission.db'), Provider([bar()]), clock=lambda: CREATED)
    confirm(service)
    service.clock = lambda: OPEN+BAR
    with pytest.raises(HistoricalAccountStateUnverified, match='Update positions'):
        confirm(service, key='second', create_another=True)
    assert len(service.ledger.all()) == 1
    service.update_positions()
    assert confirm(service, key='second', create_another=True)['status'] == 'PENDING_ENTRY'


def test_confirmation_cannot_use_future_realized_results(tmp_path):
    import pytest
    from tests.historical_ledger_fixtures import historical_trade
    from tests.test_prospective_paper import confirm, Provider
    from autot.paper_trade.recovery import HistoricalAccountStateUnverified
    from autot.paper_trade.service import STATE_FIELDS
    service = PaperTradingService(Ledger(tmp_path/'future.db'), Provider(), clock=lambda: CREATED)
    trade = confirm(service)
    snapshot = {k: v for k, v in trade.items() if k not in STATE_FIELDS}
    state = {k: trade.get(k) for k in STATE_FIELDS}
    state.update(status='CLOSED', fill_price='100', filled_at=OPEN.isoformat(),
                 exit_price='110', closed_at=(OPEN+BAR).isoformat(), realized_pnl='200')
    historical_trade(service.ledger, 'future', snapshot, state)
    before = service.ledger.all()
    with pytest.raises(HistoricalAccountStateUnverified, match='later events'):
        confirm(service, key='new', create_another=True)
    assert service.ledger.all() == before


def test_revision_change_during_fetch_aborts_without_execution(tmp_path):
    from tests.test_prospective_paper import confirm, Provider
    from autot.paper_trade.service import STATE_FIELDS
    provider = Provider([bar()])
    service = PaperTradingService(Ledger(tmp_path/'race.db'), provider, clock=lambda: CREATED)
    trade = confirm(service)
    original_fetch = provider.get_intraday_bars
    def fetch(*args, **kwargs):
        state = {k: trade.get(k) for k in STATE_FIELDS}
        state.update(review_required=True, review_reason='Concurrent review')
        service.ledger.update(trade, state)
        return original_fetch(*args, **kwargs)
    provider.get_intraday_bars = fetch
    service.clock = lambda: OPEN+BAR
    service.update_positions()
    result = service.ledger.get(trade['trade_id'])
    assert result['status'] == 'PENDING_ENTRY' and result['review_reason'] == 'Concurrent review'
    assert result['fill_price'] is None and result['revision'] == 1
    assert service.ledger.recent_runs()[0]['status'] == 'PARTIAL'


def test_manual_admission_cannot_use_same_timestamp_exit(tmp_path):
    import pytest
    from tests.historical_ledger_fixtures import historical_trade
    from tests.test_prospective_paper import confirm, Provider
    from autot.paper_trade.recovery import HistoricalAccountStateUnverified
    from autot.paper_trade.service import STATE_FIELDS
    service = PaperTradingService(Ledger(tmp_path/'same-time-admission.db'), Provider(), clock=lambda: CREATED)
    trade = confirm(service)
    snapshot = {k: v for k, v in trade.items() if k not in STATE_FIELDS}
    state = {k: trade.get(k) for k in STATE_FIELDS}
    state.update(status='CLOSED', fill_price='100', filled_at=CREATED.isoformat(),
                 exit_price='110', closed_at=CREATED.isoformat(), realized_pnl='200')
    historical_trade(service.ledger, 'same-time-exit', snapshot, state)
    with pytest.raises(HistoricalAccountStateUnverified, match='Same-bar'):
        confirm(service, key='same-time-new', create_another=True)
