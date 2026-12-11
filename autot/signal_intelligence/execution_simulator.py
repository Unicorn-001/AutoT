"""Research-only trade execution simulation.

Daily candle simulation, not actual broker execution.
The caller must establish price compatibility and
consecutive completed exchange sessions.
"""

from decimal import Decimal

from autot.signal_intelligence.calculations import (
    DailyCandle,
    price,
    signed_return,
)
from autot.utils.financial_validation import decimal_value

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def nonnegative(value):
    result = decimal_value(value)

    if not result.is_finite() or result < ZERO:
        raise ValueError("Invalid nonnegative parameter")

    return result


def simulate_trade(
    side,
    entry,
    stop,
    target,
    candles,
    *,
    horizon=10,
    cost_bps=0,
    slippage_bps=0,
    minimum_risk_reward=0,
    maximum_stop_percent=None,
):
    """Simulate one independent hypothetical trade.

    Entry occurs at the first eligible session open.
    Original protective levels are preserved.

    Ambiguous same-session touches use stop-first.
    Stop gaps execute at the opening price.
    Targets model limit fills at the target price.
    Costs are applied to both entry and exit notionals.
    Slippage is adverse on market and stop executions.
    """

    entry, stop, target = map(
        price, (entry, stop, target)
    )

    costs = nonnegative(cost_bps) / Decimal("10000")
    slip = nonnegative(slippage_bps) / Decimal("10000")
    minimum_rr = nonnegative(minimum_risk_reward)
    maximum_stop = (nonnegative(maximum_stop_percent)
                    if maximum_stop_percent is not None else None)

    if costs >= 1 or slip >= 1:
        raise ValueError("Invalid cost or slippage")

    if type(horizon) is not int or horizon <= 0:
        raise ValueError("Invalid horizon")

    if side not in ("BUY", "SELL"):
        raise ValueError("Invalid trade direction")

    long = side == "BUY"
    direction = Decimal("1") if long else Decimal("-1")

    def inside_levels(value):
        if long:
            return stop < value < target

        return target < value < stop

    if not inside_levels(entry):
        raise ValueError("Invalid original trade geometry")

    bars = tuple(candles)

    if any(not isinstance(bar, DailyCandle) for bar in bars):
        raise ValueError("Invalid candle type")

    if any(
        a.session >= b.session
        for a, b in zip(bars, bars[1:])
    ):
        raise ValueError("Duplicate or unordered sessions")

    if not bars:
        return {
            "status": "INSUFFICIENT_OBSERVATIONS",
            "horizon": horizon,
        }

    bars = bars[:horizon]

    market_open = bars[0].open

    fill = market_open * (
        Decimal("1") + direction * slip
    )

    result = {
        "side": side,
        "horizon": horizon,
        "original_entry": entry,
        "original_stop": stop,
        "original_target": target,
        "market_open": market_open,
        "proposed_fill": fill,
        "cost_bps": Decimal(str(cost_bps)),
        "slippage_bps": Decimal(str(slippage_bps)),
    }

    if not inside_levels(market_open):
        return {
            **result,
            "status": "ENTRY_REJECTED",
            "reason": "OPEN_OUTSIDE_TRADE_LEVELS",
        }

    if not inside_levels(fill):
        return {
            **result,
            "status": "ENTRY_REJECTED",
            "reason": "FILL_OUTSIDE_TRADE_LEVELS",
        }

    risk = abs(fill - stop)
    reward = abs(target - fill)
    rr = reward / risk

    result.update({
        "risk_reward": rr,
        "risk_percent": risk / fill * HUNDRED,
        "reward_percent": reward / fill * HUNDRED,
        "entry_gap_percent": signed_return(
            side, entry, fill
        ),
    })

    if rr < minimum_rr:
        return {
            **result,
            "status": "ENTRY_REJECTED",
            "reason": "INSUFFICIENT_RISK_REWARD",
        }

    if maximum_stop is not None and result["risk_percent"] > maximum_stop:
        return {**result, "status": "ENTRY_REJECTED",
                "reason": "MAXIMUM_STOP_DISTANCE"}

    exit_price = None
    exit_reason = None
    ambiguous = False
    exit_bar = None

    def market_exit(value):
        return value * (
            Decimal("1") - direction * slip
        )

    for index, bar in enumerate(bars, start=1):

        if long:
            gap_stop = bar.open <= stop
            gap_target = bar.open >= target
            hit_stop = bar.low <= stop
            hit_target = bar.high >= target

        else:
            gap_stop = bar.open >= stop
            gap_target = bar.open <= target
            hit_stop = bar.high >= stop
            hit_target = bar.low <= target

        if index > 1 and gap_stop:
            exit_price = market_exit(bar.open)
            exit_reason = "STOP_GAP"

        elif index > 1 and gap_target:
            exit_price = target
            exit_reason = "TARGET_GAP"

        elif hit_stop and hit_target:
            exit_price = market_exit(stop)
            exit_reason = "STOP_AMBIGUOUS"
            ambiguous = True

        elif hit_stop:
            exit_price = market_exit(stop)
            exit_reason = "STOP"

        elif hit_target:
            exit_price = target
            exit_reason = "TARGET"

        elif index == horizon:
            exit_price = market_exit(bar.close)
            exit_reason = "TIME_EXIT"

        if exit_price is not None:
            exit_bar = bar
            break

    if exit_price is None:
        return {**result, "status": "INSUFFICIENT_OBSERVATIONS",
                "entry_price": fill, "entry_date": bars[0].session,
                "observed_sessions": len(bars)}

    gross = signed_return(
        side, fill, exit_price
    )

    total_cost = (fill + exit_price) * costs

    net = gross - (
        total_cost / fill * HUNDRED
    )

    return {
        **result,
        "status": "COMPLETED",
        "entry_price": fill,
        "entry_date": bars[0].session,
        "exit_price": exit_price,
        "exit_date": exit_bar.session,
        "exit_reason": exit_reason,
        "holding_sessions": index,
        "ambiguous_session": ambiguous,
        "gross_return_percent": gross,
        "net_return_percent": net,
        "net_r_multiple": net / (
            risk / fill * HUNDRED
        ),
    }
