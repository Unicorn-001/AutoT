"""Authorization, historical-account isolation and restore safety: fixture ledgers only."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
import sqlite3

import pytest

from autot import backup
from autot.paper_trade import audit
from autot.paper_trade.ledger import Ledger
from autot.paper_trade.recovery import (proposal, canonical, HistoricalAccountStateUnverified)
from autot.paper_trade.service import (STATE_FIELDS, PaperTradingService, build_snapshot,
                                       initial_state, evaluate_bars)
from autot.paper_trade.sessions import utc, BAR
from autot.paper_trade.intraday import IntradayBatch
from tests.test_exchange_calendar import holiday_trade
from tests.test_prospective_paper import opportunity, Provider, bar
from tests.test_backup import stores


def state_of(trade):
    return {key: trade.get(key) for key in STATE_FIELDS}


def grant(ledger, trade, calendar):
    p = proposal(trade, calendar)
    return p, ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture user', calendar=calendar)


def test_stale_revision_cannot_be_authorized(holiday_trade):
    ledger, trade, c = holiday_trade
    p = proposal(trade, c)
    changed = ledger.update(trade, dict(state_of(trade), review_required=True, review_reason='New evidence'))
    with pytest.raises(ValueError, match='stale'):
        ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture', calendar=c)
    assert ledger.get(trade['trade_id']) == changed
    assert p['reviewed_revision'] == 0 and changed['revision'] == 1


@pytest.mark.parametrize('change', ['trade_id', 'revision', 'original', 'corrected', 'calendar', 'intent', 'extra'])
def test_modified_or_wrong_identity_proposal_rejected(holiday_trade, change):
    ledger, trade, c = holiday_trade
    p = proposal(trade, c)
    if change == 'trade_id': p['trade_id'] = 'another-trade'
    if change == 'revision': p['reviewed_revision'] += 1
    if change == 'original': p['original_eligible_at'] = '2026-11-25T14:30:00+00:00'
    if change == 'corrected': p['corrected_eligible_at'] = '2026-11-30T14:30:00+00:00'
    if change == 'calendar': p['corrected_calendar']['version'] = 'unreviewed'
    if change == 'intent': p = proposal(dict(trade, stop_loss='99', quantity=999), c)
    if change == 'extra': p['approved'] = True
    # Recomputing a digest cannot make changed content into the reviewed intent.
    p.pop('proposal_id')
    p['proposal_id'] = hashlib.sha256(canonical(p).encode()).hexdigest()
    with pytest.raises(ValueError):
        ledger.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='fixture', calendar=c)
    assert ledger.get(trade['trade_id']) == trade


def test_concurrent_identical_authorization_is_one_atomic_grant(holiday_trade):
    ledger, trade, c = holiday_trade
    p = proposal(trade, c)
    def authorize(n):
        return Ledger(ledger.path).authorize_calendar_recovery(trade['trade_id'], p,
                          authorized_by=f'fixture {n}', calendar=c)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(authorize, range(2)))
    assert results[0] == results[1]
    assert results[0]['revision'] == trade['revision'] + 1
    assert results[0]['eligible_at'] == trade['eligible_at']
    events = [e for e in ledger.events(trade['trade_id']) if e['event_type'] == 'REVIEW_REQUIRED']
    assert len(events) == 1
    restored = Ledger(ledger.path)
    assert restored.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='retry', calendar=c) == results[0]
    tampered = dict(p, corrected_eligible_at='2026-11-30T14:30:00+00:00')
    with pytest.raises(ValueError):
        restored.authorize_calendar_recovery(trade['trade_id'], tampered, authorized_by='retry', calendar=c)


def test_authorization_audit_failure_rolls_back_both_writes(holiday_trade, monkeypatch):
    ledger, trade, c = holiday_trade
    old_events = ledger.events(trade['trade_id'])
    def fail(*args, **kwargs): raise sqlite3.IntegrityError('fixture failure')
    monkeypatch.setattr(audit, 'append', fail)
    with pytest.raises(sqlite3.IntegrityError): grant(ledger, trade, c)
    assert ledger.get(trade['trade_id']) == trade
    assert ledger.events(trade['trade_id']) == old_events


@pytest.mark.parametrize('future', ['none', 'capital', 'release', 'profit', 'loss'])
def test_future_account_changes_never_make_historical_recovery_executable(holiday_trade, future):
    ledger, trade, c = holiday_trade
    p, authorized = grant(ledger, trade, c)
    if future == 'capital':
        with ledger.connection() as db: db.execute("UPDATE accounts SET capital='20000' WHERE currency='USD'")
    if future in ('release', 'profit', 'loss'):
        snap = build_snapshot(opportunity(symbol='AAPL'), market='US', index_name='Test',
            signal_time=utc(trade['signal_time']), created_at=utc(trade['created_at']), timeframe='1d',
            quote_currency='USD', capital=10000, risk_percent=4, metadata={}, calendar=c)
        opening = utc(p['corrected_eligible_at'])
        other_state = dict(initial_state(), status='OPEN', fill_price='100', current_price='100',
                           filled_at=opening.isoformat(), last_checked_at=opening.isoformat())
        other = ledger.confirm('other', snap, other_state)
        other_state.update(status='CLOSED', exit_price='100', closed_at='2026-11-30T15:00:00+00:00',
                           realized_pnl={'release':'0', 'profit':'1000', 'loss':'-1000'}[future], exit_reason='MANUAL_CLOSE')
        ledger.update(other, other_state)
    provider = Provider([bar(stamp=utc(p['corrected_eligible_at']))])
    service = PaperTradingService(ledger, provider, c, clock=lambda:utc('2026-12-01T15:00:00+00:00'))
    result = next(t for t in service.update_positions() if t['trade_id'] == trade['trade_id'])
    assert result['status'] == 'PENDING_ENTRY' and result['fill_time_risk_check'] is None
    assert result['diagnostic']['category'] == 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'
    assert result['fill_price'] is None and result['last_checked_at'] is None
    assert not provider.calls
    assert not any(e['event_type'] in ('ENTRY_FILLED','ENTRY_BAR_PROCESSED') for e in ledger.events(trade['trade_id']))
    service = PaperTradingService(Ledger(ledger.path), provider, c, clock=service.clock)
    assert service.update_positions()[0]['fill_price'] is None


def test_persistence_boundary_cannot_bypass_historical_gate(holiday_trade):
    ledger, trade, c = holiday_trade
    p, authorized = grant(ledger, trade, c)
    opening = utc(p['corrected_eligible_at'])
    filled = dict(state_of(authorized), status='OPEN', fill_price='100', filled_at=opening.isoformat())
    # Even a caller removing the record from its trade argument cannot bypass the DB record.
    with pytest.raises(HistoricalAccountStateUnverified):
        ledger.update(dict(authorized, calendar_recovery=None), filled)
    with pytest.raises(HistoricalAccountStateUnverified):
        ledger.update(authorized, None, evaluator=lambda check: filled)
    with pytest.raises(ValueError, match='Recovery records'):
        ledger.update(authorized, dict(state_of(authorized), calendar_recovery=None))
    assert ledger.get(trade['trade_id']) == authorized


def test_recovery_record_cannot_be_injected_via_general_update(holiday_trade):
    ledger, trade, c = holiday_trade
    state = dict(state_of(trade), calendar_recovery=dict(proposal(trade, c), authorized_by='forged'))
    with pytest.raises(ValueError, match='Recovery records'):
        ledger.update(trade, state)
    assert ledger.get(trade['trade_id']) == trade


def test_original_future_release_adversarial_probe(tmp_path):
    decisions = []
    for later_closed in (False, True):
        ledger, trade, c = holiday_trade.__wrapped__(tmp_path / str(later_closed))
        # Use the exact original probe's short setup and current-capital release.
        with ledger.connection() as db:
            row = db.execute('SELECT snapshot FROM trades WHERE trade_id=?', (trade['trade_id'],)).fetchone()
            snap = json.loads(row[0]); snap.update(side='SELL', stop_loss='105', take_profit='90')
            db.execute('UPDATE trades SET snapshot=? WHERE trade_id=?', (json.dumps(snap), trade['trade_id']))
        trade = ledger.get(trade['trade_id']); opening = utc('2026-11-27T14:30:00+00:00')
        other_snap = build_snapshot(opportunity(symbol='AAPL'), market='US', index_name='Test',
            signal_time=utc(trade['signal_time']), created_at=utc(trade['created_at']), timeframe='1d',
            quote_currency='USD', capital=10000, risk_percent=4, metadata={}, calendar=c)
        other_state = dict(initial_state(), status='OPEN', fill_price='100', filled_at=opening.isoformat(),
                           last_checked_at=opening.isoformat(), current_price='100')
        other = ledger.confirm('other', other_snap, other_state)
        if later_closed:
            other_state.update(status='CLOSED', exit_price='100', closed_at='2026-11-30T15:00:00+00:00', exit_reason='MANUAL_CLOSE')
            ledger.update(other, other_state)
        p, authorized = grant(ledger, trade, c)
        batch = IntradayBatch([bar(o=104,h=104,l=102,c=103,stamp=opening)],'USD','fixture')
        events = []
        with pytest.raises(HistoricalAccountStateUnverified) as error:
            ledger.update(authorized, None, events=events, evaluator=lambda check:
                evaluate_bars(authorized,batch,end=opening+BAR,calendar=c,events=events,fill_recheck=check))
        decisions.append(error.value.code)
        assert ledger.get(trade['trade_id']) == authorized and events == []
    assert decisions == ['HISTORICAL_ACCOUNT_STATE_UNVERIFIED'] * 2


def test_authorization_backup_restore_and_replay(stores, tmp_path):
    # Create only an isolated fixture and copy it into the isolated backup inventory.
    ledger, trade, c = holiday_trade.__wrapped__(tmp_path / 'fixture')
    p, authorized = grant(ledger, trade, c)
    with sqlite3.connect(ledger.path) as src, sqlite3.connect(stores/'paper_trading/ledger.sqlite3') as dst:
        src.backup(dst)
    saved = backup.create_backup()['path']
    destination = tmp_path / 'restored'
    backup.restore_backup(saved, destination)
    restored = Ledger(destination/'paper_trading/ledger.sqlite3')
    assert restored.events(trade['trade_id']) == ledger.events(trade['trade_id'])
    assert restored.authorize_calendar_recovery(trade['trade_id'], p, authorized_by='retry', calendar=c) == authorized
    provider = Provider()
    result = PaperTradingService(restored, provider, c, clock=lambda:utc('2026-12-01T15:00:00+00:00')).update_positions()[0]
    assert result['diagnostic']['category'] == 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'
    assert result['fill_price'] is None and not provider.calls


def test_concurrent_different_proposals_cannot_replace_grant(holiday_trade):
    ledger, trade, c = holiday_trade
    reviewed = proposal(trade, c)
    altered = proposal(dict(trade, quantity=trade['quantity'] + 1), c)
    def authorize(plan):
        try:
            return Ledger(ledger.path).authorize_calendar_recovery(
                trade['trade_id'], plan, authorized_by='fixture', calendar=c)
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        valid, invalid = list(pool.map(authorize, [reviewed, altered]))
    assert valid is not None and invalid is None
    assert ledger.get(trade['trade_id']) == valid
    assert valid['revision'] == trade['revision'] + 1


def test_changed_execution_intent_invalidates_authorized_eligibility(holiday_trade):
    from autot.paper_trade.recovery import execution_eligibility, RecoveryRequired
    ledger, trade, c = holiday_trade
    _, authorized = grant(ledger, trade, c)
    with pytest.raises(RecoveryRequired, match='no longer matches'):
        execution_eligibility(dict(authorized, quantity=trade['quantity'] + 1), c)


def test_review_gate_does_not_stop_other_trades_but_run_remains_partial(holiday_trade):
    ledger, trade, c = holiday_trade
    opening = utc('2026-11-27T14:30:00+00:00')
    snapshot = build_snapshot(opportunity(symbol='AAPL'), market='US', index_name='Test',
        signal_time=utc(trade['signal_time']), created_at=utc(trade['created_at']),
        timeframe='1d', quote_currency='USD', capital=10000, risk_percent=1,
        metadata={}, calendar=c)
    normal = ledger.confirm('normal', snapshot, initial_state())
    provider = Provider([bar(stamp=opening)])
    service = PaperTradingService(ledger, provider, c, clock=lambda: opening + BAR)
    result = {t['trade_id']: t for t in service.update_positions()}
    assert result[trade['trade_id']]['fill_price'] is None
    assert result[normal['trade_id']]['fill_price'] is not None
    assert len(provider.calls) == 1
    assert ledger.get_run(service.last_update_run_id)['status'] == 'PARTIAL'
    service.update_positions()
    # The only remaining work is the persistent review gate, currently an error.
    assert ledger.get_run(service.last_update_run_id)['status'] == 'FAILED'
    assert len(provider.calls) == 1
