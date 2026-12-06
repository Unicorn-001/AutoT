"""Operational hold safety, using isolated databases and offline providers only."""
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3

import pytest

from autot.paper_trade.ledger import Ledger, ConcurrentUpdate
from autot.paper_trade.service import PaperTradingService, STATE_FIELDS
from autot.paper_monitor import read_status
from autot.settings.models import Monitoring, SettingsState
from tests.test_prospective_paper import setup, confirm, bar, OPEN, BAR
from tests.test_backup import stores


def authorize(ledger, trade, **overrides):
    args = dict(expected_revision=trade['revision'], action='HOLD', reason='Historical execution needs review',
                authorized_by='test-operator', authorization_key='hold-1', confirmed=True)
    args.update(overrides)
    return ledger.authorize_hold(trade['trade_id'], **args)


def raw(ledger):
    with ledger.connection() as db:
        return [tuple(r) for r in db.execute('SELECT trade_id,snapshot,state FROM trades')]


def test_authorized_hold_preserves_evidence_reservations_and_restart(setup):
    service, provider, now = setup
    trade = confirm(service)
    ledger = service.ledger
    before, capital = raw(ledger), ledger.summaries()
    risk = ledger.portfolio_exposures(SettingsState(), when=now[0])
    record = authorize(ledger, trade)
    held = ledger.get(trade['trade_id'])
    assert held['status'] == 'PENDING_ENTRY' and held['revision'] == trade['revision'] + 1
    assert held['operational_hold'] == record
    assert raw(ledger) == before
    assert ledger.summaries() == capital
    assert ledger.portfolio_exposures(SettingsState(), when=now[0]) == risk
    assert Ledger(ledger.path).get(trade['trade_id']) == held
    now[0] = OPEN + BAR
    provider.bars = [bar()]
    service.update_positions(source='SCHEDULED')
    service.update_positions(source='SCHEDULED')
    assert not provider.calls
    assert ledger.get(trade['trade_id']) == held
    run = ledger.recent_runs()[0]
    assert run['status'] == 'SUCCESS' and run['errors_count'] == run['warnings_count'] == 0
    assert json.loads(run['summary_json'])['operational_status'] == 'HEALTHY_WITH_HOLDS'
    status = read_status(ledger.path, settings=Monitoring())
    assert (status['held'], status['active_monitoring'], status['pending']) == (1, 0, 1)
    from autot.notifications import project
    project(ledger)
    with ledger.connection() as db:
        count = db.execute('SELECT count(*) FROM notification_outbox').fetchone()[0]
    service.update_positions(source='SCHEDULED')
    project(ledger)
    with ledger.connection() as db:
        assert db.execute('SELECT count(*) FROM notification_outbox').fetchone()[0] == count
    assert len(ledger.hold_history(trade['trade_id'])) == 1


@pytest.mark.parametrize('override', [dict(confirmed=False), dict(confirmed='yes'), dict(reason=' '),
                                      dict(authorized_by=''), dict(expected_revision=100)])
def test_invalid_authorization_has_no_side_effects(setup, override):
    service, _, _ = setup
    trade = confirm(service)
    with pytest.raises(ValueError):
        authorize(service.ledger, trade, **override)
    assert service.ledger.get(trade['trade_id']) == trade
    assert not service.ledger.hold_history(trade['trade_id'])


def test_duplicate_concurrent_authorization_and_key_binding(setup):
    service, _, _ = setup
    trade = confirm(service)
    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(lambda _: authorize(service.ledger, trade), range(4)))
    assert all(r['revision_after'] == 1 for r in records)
    assert len(service.ledger.hold_history(trade['trade_id'])) == 1
    with pytest.raises(ValueError, match='different request'):
        authorize(service.ledger, trade, reason='Different')
    with pytest.raises(ConcurrentUpdate):
        authorize(service.ledger, trade, authorization_key='different-key')


def test_open_position_rejected(setup):
    service, provider, now = setup
    trade = confirm(service)
    provider.bars = [bar()]
    now[0] = OPEN + BAR
    service.update_positions()
    with pytest.raises(ValueError, match='pending'):
        authorize(service.ledger, service.ledger.get(trade['trade_id']))


def test_persistence_boundary_and_safe_release(setup):
    service, provider, now = setup
    trade = confirm(service)
    authorize(service.ledger, trade)
    held = service.ledger.get(trade['trade_id'])
    state = {k: held.get(k) for k in STATE_FIELDS}
    state.update(status='OPEN', fill_price='100', filled_at=OPEN.isoformat())
    with pytest.raises(ConcurrentUpdate, match='hold'):
        service.ledger.update(held, state)
    with pytest.raises(ConcurrentUpdate):
        service.ledger.update(trade, state)
    with pytest.raises(ValueError):
        authorize(service.ledger, held, action='RELEASE', authorization_key='release', confirmed=False)
    before = raw(service.ledger)
    release = authorize(service.ledger, held, action='RELEASE', authorization_key='release')
    assert raw(service.ledger) == before
    assert not service.ledger.get(trade['trade_id'])['operational_hold']
    assert authorize(service.ledger, held, action='RELEASE', authorization_key='release')['revision_after'] == release['revision_after']
    provider.bars = [bar()]
    now[0] = OPEN + BAR
    service.update_positions()
    assert service.ledger.get(trade['trade_id'])['status'] == 'OPEN'


def test_other_trades_continue_and_failures_remain_visible(setup):
    service, provider, now = setup
    held = confirm(service)
    other = confirm(service, key='other', create_another=True)
    authorize(service.ledger, held)
    now[0] = OPEN + BAR
    provider.bars = [bar()]
    service.update_positions()
    assert len(provider.calls) == 1
    assert service.ledger.get(other['trade_id'])['status'] == 'OPEN'
    now[0] += BAR
    from autot.paper_trade.intraday import HistoryUnavailable
    def fail(*a, **k):
        raise HistoryUnavailable('offline failure')
    provider.get_intraday_bars = fail
    service.update_positions(source='SCHEDULED')
    run = service.ledger.recent_runs()[0]
    assert run['status'] == 'FAILED' and run['errors_count'] == 1
    assert json.loads(run['summary_json'])['held_count'] == 1
    assert service.ledger.get(held['trade_id'])['revision'] == 1


def test_atomic_rollback_and_append_only_history(setup):
    service, _, _ = setup
    trade = confirm(service)
    with service.ledger.connection() as db:
        db.execute("CREATE TRIGGER reject_hold BEFORE INSERT ON paper_hold_events BEGIN SELECT RAISE(ABORT, 'test failure'); END")
    with pytest.raises(sqlite3.IntegrityError):
        authorize(service.ledger, trade)
    assert service.ledger.get(trade['trade_id']) == trade
    with service.ledger.connection() as db:
        db.execute('DROP TRIGGER reject_hold')
    authorize(service.ledger, trade)
    for statement in ('DELETE FROM paper_hold_events', "UPDATE paper_hold_events SET reason='changed'"):
        with service.ledger.connection() as db, pytest.raises(sqlite3.IntegrityError):
            db.execute(statement)


def test_backup_restore_holds_and_audit(stores, tmp_path):
    from autot import backup
    from tests.test_prospective_paper import CREATED
    ledger = Ledger()
    service = PaperTradingService(ledger, clock=lambda: CREATED)
    trade = confirm(service)
    authorize(ledger, trade)
    saved = backup.create_backup()['path']
    backup.verify_backup(saved)
    destination = tmp_path / 'restored'
    backup.restore_backup(saved, destination)
    restored = Ledger(destination / 'paper_trading/ledger.sqlite3')
    assert restored.get(trade['trade_id']) == ledger.get(trade['trade_id'])
    assert restored.hold_history(trade['trade_id']) == ledger.hold_history(trade['trade_id'])
    assert restored.summaries() == ledger.summaries()


from tests.test_exchange_calendar import holiday_trade


@pytest.mark.parametrize('recovery_authorized', [False, True])
def test_release_preserves_calendar_and_historical_recovery_gates(holiday_trade, recovery_authorized):
    from autot.paper_trade.recovery import proposal
    from autot.paper_trade.sessions import utc
    from tests.test_prospective_paper import Provider
    ledger, trade, calendar = holiday_trade
    if recovery_authorized:
        trade = ledger.authorize_calendar_recovery(trade['trade_id'], proposal(trade, calendar),
                                                   authorized_by='fixture-only', calendar=calendar)
    before = raw(ledger)
    authorize(ledger, trade)
    held = ledger.get(trade['trade_id'])
    authorize(ledger, held, action='RELEASE', authorization_key='release')
    assert raw(ledger) == before
    provider = Provider()
    service = PaperTradingService(ledger, provider, calendar, clock=lambda: utc('2026-12-01T15:00:00+00:00'))
    service.update_positions()
    saved = ledger.get(trade['trade_id'])
    assert saved['status'] == 'PENDING_ENTRY' and saved['fill_price'] is None
    assert not provider.calls
    assert saved['diagnostic']['category'] == ('HISTORICAL_ACCOUNT_STATE_UNVERIFIED' if recovery_authorized
                                               else 'RECOVERY_AUTHORIZATION_REQUIRED')


def test_hold_serializes_with_provider_cycle(setup):
    import threading
    service, provider, now = setup
    trade = confirm(service)
    entered, release, attempted = threading.Event(), threading.Event(), threading.Event()
    now[0] = OPEN + BAR
    original = provider.get_intraday_bars
    def fetch(*a, **k):
        entered.set()
        assert release.wait(5)
        return original(*a, **k)
    provider.get_intraday_bars = fetch
    def hold():
        attempted.set()
        return authorize(service.ledger, trade)
    with ThreadPoolExecutor(max_workers=2) as pool:
        updating = pool.submit(service.update_positions)
        try:
            assert entered.wait(5)
            holding = pool.submit(hold)
            assert attempted.wait(5)
            assert not holding.done()
        finally:
            release.set()
        updating.result()
        with pytest.raises(ConcurrentUpdate):
            holding.result()
    assert not service.ledger.get(trade['trade_id'])['operational_hold']


def test_health_with_holds_does_not_mask_failure():
    from datetime import datetime, timezone
    from autot.application.system_health import classify
    now = datetime.now(timezone.utc)
    status = dict(configured=True, process_status='ACTIVE', heartbeat=now.isoformat(), phase='WAITING',
                  held=1, last_run=dict(status='SUCCESS'))
    assert classify(status, now, service='paper')[0] == 'HEALTHY_WITH_HOLDS'
    status['last_run'] = dict(status='FAILED', errors_count=1)
    assert classify(status, now, service='paper')[0] == 'ATTENTION'


@pytest.mark.parametrize('source', ['MANUAL', 'SCHEDULED'])
def test_restarted_worker_skips_hold_before_calendar_or_provider(setup, source):
    from autot.paper_monitor import PaperMonitor
    service, _, now = setup
    trade = confirm(service)
    authorize(service.ledger, trade)
    interrupted = service.ledger.start_run('fixture', OPEN.isoformat(), 'SCHEDULED')
    class ForbiddenIO:
        def validate_instrument(self, *a, **k):
            pytest.fail('Held trade reached calendar')
        def get_intraday_bars(self, *a, **k):
            pytest.fail('Held trade reached provider')
    restarted = PaperTradingService(Ledger(service.ledger.path), ForbiddenIO(), ForbiddenIO(),
                                    clock=lambda: OPEN + BAR)
    before = restarted.ledger.get(trade['trade_id'])
    if source == 'SCHEDULED':
        PaperMonitor(restarted, settings=lambda: Monitoring(paper_monitor_enabled=True)).run(once=True)
        assert restarted.ledger.get_run(interrupted)['status'] == 'FAILED'
    else:
        restarted.update_positions()
    assert restarted.ledger.get(trade['trade_id']) == before
    assert restarted.ledger.recent_runs()[0]['trades_opened'] == 0


def test_direct_evaluator_cannot_run_and_service_actions_cannot_remove_hold(setup):
    service, _, _ = setup
    trade = confirm(service)
    authorize(service.ledger, trade)
    held = service.ledger.get(trade['trade_id'])
    def forbidden(_):
        pytest.fail('Evaluator ran for held trade')
    with pytest.raises(ConcurrentUpdate, match='hold'):
        service.ledger.update(dict(held, operational_hold=None), None, evaluator=forbidden)
    with pytest.raises(ConcurrentUpdate, match='hold'):
        service.cancel(trade['trade_id'])
    with pytest.raises(ValueError, match='open positions'):
        service.request_manual_close(trade['trade_id'])
    assert confirm(service) == held
    assert service.ledger.get(trade['trade_id']) == held


def test_hold_is_pending_in_performance_and_retains_position_slot(setup):
    from autot.paper_trade.performance import PerformanceService
    service, _, now = setup
    trade = confirm(service)
    before = PerformanceService(service.ledger).report()
    exposure_before = service.ledger.portfolio_exposures(SettingsState(), when=now[0])[0]
    authorize(service.ledger, trade)
    report = PerformanceService(service.ledger).report()
    assert report['performance'] == before['performance']
    entry = report['journal'][0]
    assert entry['outcome'] == 'PENDING_ENTRY'
    assert entry['pnl'] is entry['actual_rr'] is entry['return_percent'] is None
    metrics = report['performance']['USD']
    assert all(metrics[k] == 0 for k in ('completed_trades', 'winners', 'losers', 'breakeven'))
    exposure = service.ledger.portfolio_exposures(SettingsState(), when=now[0])[0]
    assert exposure == exposure_before
    assert exposure.pending_positions == exposure.current_open_positions == 1
    # Baseline slot-limit enforcement is disabled; occupancy still includes the hold.
    assert exposure.remaining_position_slots == exposure_before.remaining_position_slots
    assert exposure.maximum_positions - exposure.current_open_positions == exposure.maximum_positions - 1
    assert exposure.current_open_risk > 0 and exposure.existing_reserved_notional > 0


def test_old_database_migration_preserves_existing_rows(setup):
    service, _, _ = setup
    trade = confirm(service)
    ledger = service.ledger
    with ledger.connection() as db:
        db.execute('DROP TABLE paper_hold_events')
        db.execute('DROP TABLE paper_trade_holds')
        before = {table: [tuple(r) for r in db.execute('SELECT * FROM ' + table)]
                  for table in ('trades', 'accounts', 'paper_trade_events', 'paper_update_runs')}
    status = read_status(ledger.path, settings=Monitoring())
    assert status['held'] == 0 and status['active_monitoring'] == 1
    migrated = Ledger(ledger.path)
    with migrated.connection() as db:
        for table, rows in before.items():
            assert [tuple(r) for r in db.execute('SELECT * FROM ' + table)] == rows
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        assert not db.execute('PRAGMA foreign_key_check').fetchall()
    assert migrated.get(trade['trade_id']) == trade
    authorize(migrated, trade)
    assert Ledger(ledger.path).get(trade['trade_id'])['operational_hold']


def test_old_authorization_replay_cannot_reactivate_released_hold(setup):
    service, _, _ = setup
    trade = confirm(service)
    receipt = authorize(service.ledger, trade)
    held = service.ledger.get(trade['trade_id'])
    authorize(service.ledger, held, action='RELEASE', authorization_key='release')
    released = service.ledger.get(trade['trade_id'])
    assert authorize(service.ledger, trade) == receipt
    assert service.ledger.get(trade['trade_id']) == released
    assert released['operational_hold'] is None
    assert len(service.ledger.hold_history(trade['trade_id'])) == 2


def test_direct_ledger_execution_wins_transaction_then_hold_is_stale(setup):
    import threading
    service, _, _ = setup
    trade = confirm(service)
    entered, release, attempted = threading.Event(), threading.Event(), threading.Event()
    def evaluate(check):
        entered.set()
        assert release.wait(5)
        state = {k: trade.get(k) for k in STATE_FIELDS}
        state.update(status='OPEN', fill_price='100', filled_at=OPEN.isoformat())
        state['fill_time_risk_check'] = check('100', OPEN.isoformat())
        return state
    def hold():
        attempted.set()
        return authorize(service.ledger, trade)
    with ThreadPoolExecutor(max_workers=2) as pool:
        execution = pool.submit(service.ledger.update, trade, None, evaluator=evaluate)
        try:
            assert entered.wait(5)
            authorization = pool.submit(hold)
            assert attempted.wait(5)
            assert not authorization.done()
        finally:
            release.set()
        assert execution.result()['status'] == 'OPEN'
        with pytest.raises(ConcurrentUpdate):
            authorization.result()
    assert not service.ledger.hold_history(trade['trade_id'])
