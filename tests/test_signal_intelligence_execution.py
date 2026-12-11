from datetime import date
from decimal import Decimal

import pytest

from autot.signal_intelligence.calculations import DailyCandle
from autot.signal_intelligence.execution_simulator import (
    simulate_trade,
)


def candle(day, o, h, l, c):
    return DailyCandle(
        date(2026, 11, day), o, h, l, c
    )


def run(bars, **kwargs):
    return simulate_trade(
        "BUY", 100, 98, 104,
        bars,
        horizon=len(bars),
        **kwargs,
    )


def test_buy_target():
    result = run([
        candle(16, 100, 105, 99, 104)
    ])

    assert result["status"] == "COMPLETED"
    assert result["exit_reason"] == "TARGET"
    assert result["net_return_percent"] == 4


def test_buy_stop():
    result = run([
        candle(16, 100, 101, 97, 99)
    ])

    assert result["exit_reason"] == "STOP"
    assert result["net_return_percent"] == -2


def test_ambiguous_session():
    result = run([
        candle(16, 100, 105, 97, 101)
    ])

    assert result["exit_reason"] == "STOP_AMBIGUOUS"
    assert result["ambiguous_session"] is True
    assert result["net_return_percent"] == -2


def test_stop_gap():
    result = run([
        candle(16, 100, 101, 99, 100),
        candle(17, 95, 97, 94, 96),
    ])

    assert result["exit_reason"] == "STOP_GAP"
    assert result["net_return_percent"] == -5


def test_target_gap():
    result = run([
        candle(16, 100, 101, 99, 100),
        candle(17, 106, 108, 105, 107),
    ])

    assert result["exit_reason"] == "TARGET_GAP"
    assert result["exit_price"] == 104


@pytest.mark.parametrize("opening", [97, 98, 104, 105])
def test_entry_outside_levels(opening):
    result = run([
        candle(
            16, opening, opening + 1,
            opening - 1, opening
        )
    ])

    assert result["status"] == "ENTRY_REJECTED"


def test_risk_reward_recalculation():
    result = run([
        candle(16, 101, 103, 100, 102)
    ])

    assert result["risk_reward"] == 1


def test_risk_reward_rejection():
    result = run([
        candle(16, 101, 103, 100, 102)
    ], minimum_risk_reward=2)

    assert result["status"] == "ENTRY_REJECTED"
    assert result["reason"] == "INSUFFICIENT_RISK_REWARD"


def test_time_exit():
    result = run([
        candle(16, 100, 103, 99, 102)
    ])

    assert result["exit_reason"] == "TIME_EXIT"
    assert result["net_return_percent"] == 2


def test_sell_target():
    result = simulate_trade(
        "SELL", 100, 102, 96,
        [candle(16, 100, 101, 95, 97)],
        horizon=1,
    )

    assert result["exit_reason"] == "TARGET"
    assert result["net_return_percent"] == 4


def test_sell_stop_gap():
    result = simulate_trade(
        "SELL", 100, 102, 96,
        [
            candle(16, 100, 101, 98, 99),
            candle(17, 105, 106, 104, 105),
        ],
        horizon=2,
    )

    assert result["exit_reason"] == "STOP_GAP"
    assert result["net_return_percent"] == -5


def test_trading_costs():
    result = run([
        candle(16, 100, 105, 99, 104)
    ], cost_bps=10)

    assert result["net_return_percent"] == Decimal(
        "3.796"
    )


def test_adverse_buy_slippage():
    result = run([
        candle(16, 100, 101, 97, 99)
    ], slippage_bps=10)

    assert result["entry_price"] == Decimal("100.100")
    assert result["exit_price"] == Decimal("97.902")
    assert result["net_return_percent"] < -2


def test_insufficient_observations():
    result = simulate_trade(
        "BUY", 100, 98, 104,
        [candle(16, 100, 101, 99, 100)],
        horizon=5,
    )

    assert result["status"] == (
        "INSUFFICIENT_OBSERVATIONS"
    )


def test_trade_does_not_reopen_after_stop():
    result = run([
        candle(16, 100, 101, 97, 99),
        candle(17, 103, 106, 102, 105),
    ])

    assert result["exit_reason"] == "STOP"
    assert result["holding_sessions"] == 1


def test_invalid_price_geometry():
    with pytest.raises(ValueError):
        simulate_trade(
            "BUY", 100, 102, 104,
            [candle(16, 100, 101, 99, 100)],
            horizon=1,
        )


def test_duplicate_sessions():
    bar = candle(16, 100, 101, 99, 100)

    with pytest.raises(ValueError):
        run([bar, bar])


@pytest.mark.parametrize(
    "parameter",
    [
        {"cost_bps": -1},
        {"slippage_bps": -1},
        {"minimum_risk_reward": -1},
    ],
)
def test_invalid_parameters(parameter):
    with pytest.raises(ValueError):
        run([
            candle(16, 100, 101, 99, 100)
        ], **parameter)
