"""Prospective confirmation and deterministic bar execution. No broker calls."""

from copy import deepcopy
from datetime import datetime, timezone
from decimal import Decimal
import json
import logging

from autot.paper_trade import audit
from autot.paper_trade.intraday import HistoryUnavailable, IntradayBatch
from autot.paper_trade.ledger import ConcurrentUpdate
from autot.paper_trade.sessions import BAR, MARKETS, SessionCalendar, utc
from autot.paper_trade.recovery import execution_eligibility, require_historical_account_state
from autot.portfolio.pnl import calculate_pnl
from autot.position.position_size_calculator import PositionSizeCalculator
from autot.risk.risk_reward import calculate_risk_reward_ratio
from autot.utils.financial_validation import decimal_value as D


LOGGER = logging.getLogger(__name__)
STATE_FIELDS = ("status", "fill_price", "filled_at", "last_checked_at", "exit_price", "closed_at",
                "realized_pnl", "unrealized_pnl", "current_price", "pnl_percent", "exit_reason",
                "intrabar_sequence_ambiguous", "ambiguity_reason", "review_required", "review_reason",
                "manual_close_requested_at", "cancelled_at", "data_source", "fill_time_risk_check",
                "calendar_recovery", "diagnostic", "execution_evidence")


def now_utc():
    return datetime.now(timezone.utc)


def _json_scalar(value):
    # Scanner rows can contain numpy scalars; preserve their values, not reprs.
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, datetime):
        return utc(value).isoformat()
    if isinstance(value, Decimal):
        return str(value)
    raise ValueError("Signal snapshot contains an unsupported value.")


def quote_scale(market, quote_currency):
    if quote_currency == MARKETS[market][0]:
        return D(1)
    if market == "UK" and quote_currency in ("GBp", "GBX"):
        return D("0.01")
    raise HistoryUnavailable("Quote currency does not match the selected market account.", "INVALID_QUOTE_UNITS")


def size_position(capital, risk_percent, signal_price, stop_loss):
    values = [D(v, positive=True) for v in (capital, risk_percent, signal_price, stop_loss)]
    if values[1] > 100:
        raise ValueError("Risk percent must be at most 100.")
    # Existing formula accepts Decimal arithmetic without changing scanner sizing.
    result = PositionSizeCalculator.calculate(*values)
    if result.quantity <= 0:
        raise ValueError("Calculated quantity is zero; review capital, risk and stop distance.")
    return result


def build_snapshot(opportunity, *, market, index_name, signal_time, timeframe,
                   quote_currency, capital, risk_percent, metadata, created_at, calendar):
    if market not in MARKETS or timeframe != "1d":
        raise ValueError("Paper trading requires a supported market and daily signal.")
    signal_time, created_at = utc(signal_time), utc(created_at)
    if signal_time > created_at:
        raise ValueError("The signal candle has not completed yet.")
    side = opportunity["signal"]
    if side not in ("BUY", "SELL") or D(opportunity["trade_quality_score"]) < 70:
        raise ValueError("Select a qualified BUY or SELL opportunity.")
    from autot.market_data.symbols import normalize_index_symbol
    exchange = {"US": "US", "UK": "LSE", "IN": "NSE"}[market]
    symbol = normalize_index_symbol(opportunity["symbol"], exchange)
    if symbol != opportunity["symbol"]:
        raise ValueError("Use the scanner's normalized Yahoo symbol.")
    calendar.validate_instrument(market, symbol, metadata.get("instrument_type", "EQUITY"))
    scale = quote_scale(market, quote_currency)
    prices = [D(opportunity[k], positive=True) * scale for k in ("entry_price", "stop_loss", "take_profit")]
    # Reuse validation, but preserve the original reported ratio, never overwrite it.
    calculate_risk_reward_ratio(*prices, side)
    sizing = size_position(capital, risk_percent, prices[0], prices[1])
    snapshot = {
        "created_at": created_at.isoformat(), "symbol": symbol, "market": market,
        "index_name": index_name, "currency": MARKETS[market][0], "quote_currency": quote_currency,
        "quote_scale": str(scale), "side": side, "signal_time": signal_time.isoformat(),
        "signal_timeframe": timeframe, "signal_price": str(prices[0]),
        "stop_loss": str(prices[1]), "take_profit": str(prices[2]),
        "risk_reward_ratio": str(D(opportunity["risk_reward_ratio"], positive=True)),
        "confidence": str(D(opportunity["confidence"])), "agreement": str(D(opportunity["agreement"])),
        "market_regime": opportunity["market_regime"], "historical_score": str(D(opportunity["score"])),
        "trade_quality": str(D(opportunity["trade_quality_score"])),
        "benchmark_symbol": metadata.get("benchmark_symbol"), "universe_metadata": deepcopy(metadata),
        "original_opportunity": deepcopy(opportunity),
        "account_capital": str(D(capital)), "risk_percent": str(D(risk_percent)),
        "risk_amount": str(sizing.risk_amount), "risk_per_share": str(sizing.risk_per_share),
        "quantity": sizing.quantity, "intended_position_value": str(prices[0] * sizing.quantity),
        "calendar": calendar.metadata(),
        "eligible_at": calendar.next_open(market, max(signal_time, created_at)).isoformat(),
    }
    if opportunity.get("strategy_features") is not None:
        from autot.strategy_analysis.models import TradeFeatureSnapshot
        snapshot["strategy_features"] = TradeFeatureSnapshot.model_validate(
            opportunity["strategy_features"]).model_dump(mode='json')
    # Copy and check persistence compatibility now, before a confirmation transaction.
    return json.loads(json.dumps(snapshot, allow_nan=False, default=_json_scalar))


def initial_state():
    state = dict.fromkeys(STATE_FIELDS)
    state.update(status="PENDING_ENTRY", realized_pnl="0", unrealized_pnl="0", pnl_percent="0",
                 intrabar_sequence_ambiguous=False, review_required=False)
    return state


def close_at(trade, state, price, stamp, reason):
    pnl = calculate_pnl(D(state["fill_price"]), price, trade["quantity"], trade["side"])
    state.update(status="CLOSED", exit_price=str(price), closed_at=stamp.isoformat(),
                 current_price=str(price), realized_pnl=str(pnl), unrealized_pnl="0",
                 pnl_percent=str(pnl / (D(state["fill_price"]) * trade["quantity"]) * 100), exit_reason=reason)


def evaluate_bars(trade, batch, *, end, calendar, events=None, fill_recheck=None, entry_only=False):
    """Consume only a contiguous prefix of completed regular-session bars.

    Opening gaps execute at OPEN (including targets). Otherwise stop takes
    precedence over target. entry_only persists the opening admission without
    consuming the candle; the account coordinator executes exits in phase two.
    A manual close executes at the first bar OPEN at or
    after the request, never at a stale last price or before historical events.
    """
    events = events if events is not None else []
    state = {key: trade.get(key) for key in STATE_FIELDS}
    if state["status"] not in ("PENDING_ENTRY", "OPEN"):
        return state
    require_historical_account_state(trade)
    trade = dict(trade)
    end = utc(end)
    if quote_scale(trade["market"], batch.quote_currency) != D(trade["quote_scale"]):
        raise HistoryUnavailable("Quote unit changed; review required.", "INVALID_QUOTE_UNITS")
    start = utc(state["last_checked_at"]) + BAR if state["last_checked_at"] else execution_eligibility(trade, calendar)
    bars = {}
    for bar in batch.bars:
        if bar.timestamp in bars:
            raise HistoryUnavailable("Duplicate intraday timestamps; review required.")
        bars[bar.timestamp] = bar
    state.update(review_required=False, review_reason=None, diagnostic=None, data_source=batch.source,
                 execution_evidence=batch.evidence)
    scale = D(trade["quote_scale"])
    for stamp in calendar.completed_starts(trade["market"], start, end):
        if state['status'] == 'PENDING_ENTRY':
            events.append(audit.event('ENTRY_ELIGIBLE', state, when=execution_eligibility(trade, calendar).isoformat(),
                                      before=state['status'], identity=execution_eligibility(trade, calendar).isoformat()))
        if stamp not in bars:
            state.update(review_required=True, review_reason="MISSING_EXECUTION_BAR: Missing expected 5m bar; obtain historical evidence, never skip forward.")
            state['diagnostic'] = diagnostic(trade, stamp, end, batch.source, 'MISSING_EXECUTION_BAR')
            events.append(audit.event('MISSING_EXPECTED_BAR', state, when=stamp.isoformat(),
                                      before=state['status'], reason=state['review_reason'],
                                      identity=stamp.isoformat()))
            events[-1]['bar_time'] = stamp.isoformat()
            break
        before = state['status']
        bar = bars[stamp]
        opening, high, low, closing = (getattr(bar, k) * scale for k in ("open", "high", "low", "close"))
        if state["status"] == "PENDING_ENTRY":
            events.append(audit.event('ENTRY_BAR_PROCESSED', state, when=stamp.isoformat(),
                                      before=before, bar=bar, scale=scale))
            if fill_recheck is not None:
                check = fill_recheck(opening, stamp.isoformat())
                state['fill_time_risk_check'] = check
                if check['decision'] == 'REJECT':
                    state.update(status='CANCELLED', cancelled_at=stamp.isoformat(),
                                 exit_reason='FILL_TIME_REJECTED: ' + check['reason'],
                                 last_checked_at=stamp.isoformat())
                    break
                trade['quantity'] = check['approved_quantity']
            state.update(status="OPEN", fill_price=str(opening), filled_at=stamp.isoformat())
            entry_event = audit.event('ENTRY_FILLED', state, when=stamp.isoformat(),
                                     before=before, bar=bar, scale=scale)
            entry_event['price'] = str(opening)
            events.append(entry_event)
        if entry_only:
            return state
        stop, target = D(trade["stop_loss"]), D(trade["take_profit"])
        buy = trade["side"] == "BUY"
        gap_stop = opening <= stop if buy else opening >= stop
        gap_target = opening >= target if buy else opening <= target
        hit_stop = low <= stop if buy else high >= stop
        hit_target = high >= target if buy else low <= target
        # Gaps are observable at open, so their order is known.
        if gap_stop or gap_target:
            close_at(trade, state, opening, stamp, "GAP_STOP" if gap_stop else "GAP_TARGET")
        elif state["manual_close_requested_at"] and stamp >= utc(state["manual_close_requested_at"]):
            close_at(trade, state, opening, stamp, "MANUAL_CLOSE")
        elif hit_stop or hit_target:
            if hit_stop and hit_target:
                state.update(intrabar_sequence_ambiguous=True,
                             ambiguity_reason="Both stop and target touched in one 5m bar; stop assumed first.")
            close_at(trade, state, stop if hit_stop else target, stamp, "STOP" if hit_stop else "TARGET")
        else:
            pnl = calculate_pnl(D(state["fill_price"]), closing, trade["quantity"], trade["side"])
            state.update(current_price=str(closing), unrealized_pnl=str(pnl),
                         pnl_percent=str(pnl / (D(state["fill_price"]) * trade["quantity"]) * 100))
        state["last_checked_at"] = stamp.isoformat()
        events.append(audit.event('POSITION_CHECKED', state, when=stamp.isoformat(),
                                  before='OPEN', bar=bar, scale=scale))
        if state['status'] == 'CLOSED':
            reason = state['exit_reason']
            kind = ('STOP_HIT' if reason in ('STOP', 'GAP_STOP') else
                    'TARGET_HIT' if reason in ('TARGET', 'GAP_TARGET') else 'MANUAL_CLOSE_EXECUTED')
            for event_type in (kind, 'TRADE_CLOSED'):
                events.append(audit.event(event_type, state, when=stamp.isoformat(), before='OPEN',
                                          bar=bar, scale=scale, reason=reason))
        else:
            events.append(audit.event('POSITION_UPDATED', state, when=stamp.isoformat(),
                                      before='OPEN', bar=bar, scale=scale))
        if state["status"] == "CLOSED":
            break
    return state


class PaperTradingService:
    def __init__(self, ledger, provider=None, calendar=None, clock=None):
        self.ledger, self.provider = ledger, provider
        self.calendar, self.clock = calendar or SessionCalendar(), clock or now_utc

    def existing_opportunity(self, opportunity, *, market, index_name, signal_time, timeframe, mode=None, **_):
        return self.ledger.by_opportunity(dict(symbol=opportunity["symbol"], side=opportunity["signal"],
                                              market=market, index_name=index_name, signal_time=signal_time,
                                              signal_timeframe=timeframe, mode=mode))

    @staticmethod
    def _resolve_settings(settings_state):
        from autot.settings.models import SettingsState
        from autot.settings.store import SettingsStore
        if settings_state is None:
            store = SettingsStore()
            settings_state = store.load()
            if store.warning:
                raise ValueError('Resolve the settings storage warning before creating a new paper trade.')
        return SettingsState.model_validate(settings_state.model_dump(mode='json'))

    def _admission_snapshot(self, opportunity, settings_state, **context):
        from autot.settings.models import TradeSettingsSnapshot
        snapshot = build_snapshot(opportunity, created_at=self.clock(), calendar=self.calendar, **context)
        snapshot.update(TradeSettingsSnapshot.from_state(settings_state, context['risk_percent']).model_dump(mode='json'))
        return snapshot

    def preview_admission(self, opportunity, *, settings_state=None, **context):
        """Evaluate a NEW proposed exposure without reserving capital or creating trades."""
        snapshot = self._admission_snapshot(opportunity, self._resolve_settings(settings_state), **context)
        return self.ledger.preview_admission(snapshot, calendar=self.calendar)

    def confirm(self, confirmation_key, opportunity, *, create_another=False, settings_state=None, **context):
        existing = self.ledger.by_confirmation(confirmation_key)
        if existing:
            return existing
        settings_state = self._resolve_settings(settings_state)
        if not create_another:
            existing = self.existing_opportunity(opportunity, mode=settings_state.settings.general.mode, **context)
            if existing:
                return existing
        snapshot = self._admission_snapshot(opportunity, settings_state, **context)
        return self.ledger.confirm(confirmation_key, snapshot, initial_state(), create_another=create_another, calendar=self.calendar)

    def cancel(self, trade_id):
        trade = self.ledger.get(trade_id)
        if trade["status"] == "CANCELLED":
            return trade
        if trade["status"] != "PENDING_ENTRY" or utc(self.clock()) >= utc(trade["eligible_at"]):
            raise ValueError("Cancellation requires a pending trade before its eligible session. Update positions first.")
        state = {key: trade.get(key) for key in STATE_FIELDS}
        state.update(status="CANCELLED", cancelled_at=utc(self.clock()).isoformat())
        return self.ledger.update(trade, state)

    def request_manual_close(self, trade_id):
        trade = self.ledger.get(trade_id)
        if trade["status"] != "OPEN":
            raise ValueError("Only open positions can request manual close.")
        if trade["manual_close_requested_at"]:
            return trade
        state = {key: trade.get(key) for key in STATE_FIELDS}
        state["manual_close_requested_at"] = utc(self.clock()).isoformat()
        return self.ledger.update(trade, state)

    def update_positions(self, *, source='MANUAL'):
        """One bounded pass shared by UI and CLI, serialized across processes."""
        if source not in ('MANUAL', 'SCHEDULED'):
            raise ValueError('Unsupported paper update source.')
        from autot.paper_trade.locking import database_lock
        with database_lock(self.ledger.path, 'update'):
            return self._update_positions(source)

    def _update_positions(self, source):
        run_id = self.ledger.start_run(type(self.provider).__name__, utc(self.clock()).isoformat(), source)
        self.last_update_run_id = run_id
        counts = dict.fromkeys(('trades_considered', 'trades_updated', 'trades_opened', 'trades_closed',
                               'bars_processed', 'warnings_count', 'errors_count'), 0)
        end = utc(self.clock())
        original, active, held = [], [], []
        diagnostics, plans = [], []
        fatal = False
        conflicts = 0
        try:
            original = self.ledger.active_trades()
            all_before = self.ledger.all()
            held = [t['trade_id'] for t in original if t.get('operational_hold')]
            active = [t for t in original if not t.get('operational_hold')]
            order = {t['trade_id']: i for i, t in enumerate(original)}
            counts['trades_considered'] = len(active)
            # Fetch evidence before taking the account write transaction. No state
            # changes occur until every revision has been checked under that lock.
            for trade in active:
                start = utc(trade['last_checked_at']) + BAR if trade['last_checked_at'] else utc(trade['eligible_at'])
                try:
                    if hasattr(self.calendar, 'validate_instrument'):
                        self.calendar.validate_instrument(trade['market'], trade['symbol'])
                    eligible = execution_eligibility(trade, self.calendar)
                    start = utc(trade['last_checked_at']) + BAR if trade['last_checked_at'] else eligible
                    require_historical_account_state(trade)
                    stamps = list(self.calendar.completed_starts(trade['market'], start, end))
                    batch = None
                    if stamps:
                        from autot.paper_trade.intraday import YahooIntradayProvider
                        context = (dict(market=trade['market'], quote_currency=trade['quote_currency'],
                                        quote_scale=trade['quote_scale'], calendar=self.calendar)
                                   if isinstance(self.provider, YahooIntradayProvider) else {})
                        batch = self.provider.get_intraday_bars(trade['symbol'], start, end, interval='5m', **context)
                        if quote_scale(trade['market'], batch.quote_currency) != D(trade['quote_scale']):
                            raise HistoryUnavailable('Quote unit changed.', 'INVALID_QUOTE_UNITS')
                        if len({b.timestamp for b in batch.bars}) != len(batch.bars):
                            raise HistoryUnavailable('Duplicate intraday timestamps.')
                    plans.append((trade, stamps, batch, None, start))
                except ValueError as error:
                    plans.append((trade, [], None, error, start))

            with self.ledger.execution_transaction():
                current = self.ledger.active_trades()
                if ([(t['trade_id'], t['revision']) for t in current] != [(t['trade_id'], t['revision']) for t in original]
                        or [(t['trade_id'], t['revision']) for t in self.ledger.all()] !=
                        [(t['trade_id'], t['revision']) for t in all_before]):
                    raise ConcurrentUpdate('Account changed while fetching execution evidence; retry.')
                blocked = {}

                def review(trade, stamp, category, error=None):
                    detail = diagnostic(trade, stamp, end, type(self.provider).__name__, category)
                    if getattr(error, 'plan', None):
                        detail.update(original_eligible_at=trade['eligible_at'],
                                      expected_execution_session=error.plan['corrected_eligible_at'][:10],
                                      corrected_eligible_at=error.plan['corrected_eligible_at'])
                    diagnostics.append(detail)
                    state = {k: trade.get(k) for k in STATE_FIELDS}
                    state.update(review_required=True, diagnostic=detail,
                                 review_reason=category + ': ' + detail['next_action'])
                    event = audit.event('MISSING_EXPECTED_BAR' if category == 'MISSING_EXECUTION_BAR' else 'DATA_UNAVAILABLE',
                                        state, when=stamp.isoformat(),
                                        before=trade['status'], reason=state['review_reason'], identity=stamp.isoformat())
                    if category == 'MISSING_EXECUTION_BAR':
                        event['bar_time'] = stamp.isoformat()
                    self.ledger.update(trade, state, events=[event], run_id=run_id)

                jobs = {}
                bar_indexes = {}
                for trade, stamps, batch, error, start in plans:
                    if error:
                        category = getattr(error, 'code', 'EXECUTION_UNVERIFIED')
                        review(trade, start, category, error)
                        counts['errors_count'] += 1
                        if category not in ('RECOVERY_AUTHORIZATION_REQUIRED', 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'):
                            frontier = (start, order[trade['trade_id']] if trade['status'] == 'PENDING_ENTRY' else -1)
                            blocked[trade['currency']] = min(frontier, blocked.get(trade['currency'], frontier))
                    if batch is not None:
                        bar_indexes[trade['trade_id']] = {b.timestamp: b for b in batch.bars}
                    for stamp in stamps:
                        jobs.setdefault(stamp, []).append((trade['trade_id'], batch))
                for stamp, candidates in sorted(jobs.items()):
                    live = [(self.ledger.get(key), batch) for key, batch in candidates]
                    live = [(t, batch) for t, batch in live if t['status'] in ('PENDING_ENTRY', 'OPEN')]
                    # Validate the complete timestamp before any entry can use it.
                    for trade, batch in live:
                        if stamp not in bar_indexes[trade['trade_id']]:
                            frontier = (stamp, order[trade['trade_id']] if trade['status'] == 'PENDING_ENTRY' else -1)
                            blocked[trade['currency']] = min(frontier, blocked.get(trade['currency'], frontier))
                    from autot.paper_trade.recovery import require_account_frontier
                    for trade, batch in live:
                        if trade['status'] == 'PENDING_ENTRY':
                            try:
                                require_account_frontier(all_before, trade['currency'], stamp, entry=True)
                            except ValueError:
                                frontier = (stamp, -1)
                                blocked[trade['currency']] = min(frontier, blocked.get(trade['currency'], frontier))
                    ready = []
                    for trade, batch in live:
                        if (stamp, order[trade['trade_id']]) >= blocked.get(trade['currency'], (end, -1)):
                            category = ('MISSING_EXECUTION_BAR' if stamp not in bar_indexes[trade['trade_id']]
                                        else 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED')
                            if not trade['review_required']:
                                review(trade, stamp, category)
                            continue
                        ready.append((trade, IntradayBatch([bar_indexes[trade['trade_id']][stamp]],
                                                           batch.quote_currency, batch.source, batch.evidence)))
                    # Stable ledger admission order breaks ties. All entries use
                    # pre-exit capital; no exit in this candle funds another entry.
                    for entry_only in (True, False):
                        for previous, batch in ready:
                            trade = self.ledger.get(previous['trade_id'])
                            if trade['status'] not in ('PENDING_ENTRY', 'OPEN'):
                                continue
                            if entry_only and trade['status'] != 'PENDING_ENTRY':
                                continue
                            events = []
                            def evaluate(fill_recheck):
                                return evaluate_bars(trade, batch, end=stamp + BAR, calendar=self.calendar,
                                                     events=events, fill_recheck=fill_recheck, entry_only=entry_only)
                            self.ledger.update(trade, None, events=events, run_id=run_id, evaluator=evaluate)
                            counts['bars_processed'] += sum(e['event_type'] == 'POSITION_CHECKED' for e in events)
                updated = [self.ledger.get(t['trade_id']) for t in active]
                for before, after in zip(active, updated):
                    counts['trades_opened'] += int(not before['fill_price'] and bool(after['fill_price']))
                    counts['trades_closed'] += int(after['status'] == 'CLOSED')
                    counts['trades_updated'] += int(any(before.get(k) != after.get(k) for k in STATE_FIELDS))
                    counts['warnings_count'] += int(after['review_required'])
                    if after['review_required'] and after.get('diagnostic') and after['diagnostic'] not in diagnostics:
                        diagnostics.append(after['diagnostic'])
                    check = after.get('fill_time_risk_check')
                    if check and check['decision'] == 'REJECT':
                        diagnostics.append(diagnostic(after, utc(check['fill_time']), end,
                                                      type(self.provider).__name__, check['reason']))
        except ConcurrentUpdate:
            conflicts += 1
            counts.update(trades_updated=0, trades_opened=0, trades_closed=0, bars_processed=0)
            counts['warnings_count'] += 1
            updated = self.ledger.active_trades()
        except BaseException:
            fatal = True
            counts['errors_count'] += 1
            counts.update(trades_updated=0, trades_opened=0, trades_closed=0, bars_processed=0)
            raise
        finally:
            if fatal or counts['errors_count']:
                status = 'PARTIAL' if counts['bars_processed'] and not fatal else 'FAILED'
            elif counts['warnings_count']:
                status = 'PARTIAL'
            elif not active and not held:
                status = 'NO_WORK'
            else:
                status = 'SUCCESS'
            self.ledger.finish_run(run_id, counts, status, dict(
                concurrent_conflicts=conflicts, aborted=fatal, held_trade_ids=held, held_count=len(held),
                operational_status=status if status not in ('SUCCESS', 'NO_WORK') else
                'HEALTHY_WITH_HOLDS' if held else 'CLEAR',
                error_category='ABORTED' if fatal else 'CONCURRENT_UPDATE' if conflicts else
                diagnostics[0]['category'] if diagnostics else None,
                diagnostics=diagnostics))
        return updated


def diagnostic(trade, start, end, provider, category):
    actions = {
        'RECOVERY_AUTHORIZATION_REQUIRED': 'Review holiday correction proposal and obtain explicit user authorization.',
        'HISTORICAL_ACCOUNT_STATE_UNVERIFIED': 'Keep the affected state unchanged; obtain missing account evidence or a reviewed historical reconstruction before execution.',
        'CALENDAR_UNAVAILABLE': 'Verify instrument mapping and install the reviewed calendar coverage.',
        'PROVIDER_CONNECTION_FAILURE': 'Retry the provider connection; retain the historical requested range.',
        'INVALID_QUOTE_UNITS': 'Verify currency and quote units before execution.',
        'INVALID_STOP_RELATIVE_TO_FILL': 'Keep the recorded fill-time rejection; do not alter the original stop.',
    }
    return dict(symbol=trade['symbol'], trade_id=trade['trade_id'],
                expected_execution_session=start.date().isoformat(), requested_start=start.isoformat(),
                requested_end=end.isoformat(), provider=provider, category=category,
                failure_reason=('EXCHANGE_HOLIDAY_SCHEDULING_MISMATCH' if category == 'RECOVERY_AUTHORIZATION_REQUIRED' else category),
                next_action=actions.get(category, 'Obtain complete historical opening candles; do not substitute a later session.'))
