
from datetime import date
from decimal import Decimal

import pytest

from autot.signal_intelligence.calculations import (
    DailyCandle,
    analyse_signal,
    signed_return,
)


def candle(day, o, h, l, c):
    return DailyCandle(
        date(2026, 12, day), o, h, l, c
    )


def test_buy_return():
    assert signed_return(
        "BUY", 100, 110
    ) == Decimal("10")


def test_sell_return():
    assert signed_return(
        "SELL", 100, 90
    ) == Decimal("10")


def test_buy_loss():
    assert signed_return(
        "BUY", 100, 95
    ) == Decimal("-5")


def test_sell_loss():
    assert signed_return(
        "SELL", 100, 105
    ) == Decimal("-5")


def test_stop_loss_recovery():
    bars = [
        candle(1, 100, 102, 94, 96),
        candle(2, 96, 101, 93, 100),
        candle(3, 100, 112, 99, 110),
    ]

    result = analyse_signal(
        "BUY", 100, 95, 110, bars,
        horizons=(3,)
    )[3]

    assert result["reference_return_percent"] == 10
    assert result["mfe_percent"] == 12
    assert result["mae_percent"] == -7
    assert result["stop_session"] == 1
    assert result["target_session"] == 3
    assert result["recovery_session"] == 2
    assert result["sessions_to_recovery"] == 1
    assert result["post_stop_target_session"] == 3
    assert result["first_touch_sequence"] == "STOP_FIRST"


def test_sell_stop_loss_recovery():
    bars = [
        candle(1, 100, 106, 98, 104),
        candle(2, 104, 107, 99, 100),
        candle(3, 100, 101, 88, 90),
    ]

    result = analyse_signal(
        "SELL", 100, 105, 90, bars,
        horizons=(3,)
    )[3]

    assert result["reference_return_percent"] == 10
    assert result["mfe_percent"] == 12
    assert result["mae_percent"] == -7
    assert result["stop_session"] == 1
    assert result["recovery_session"] == 2
    assert result["post_stop_target_session"] == 3


def test_ambiguous_same_session():
    bars = [candle(1, 100, 112, 94, 105)]

    result = analyse_signal(
        "BUY", 100, 95, 110, bars,
        horizons=(1,)
    )[1]

    assert result["first_touch_sequence"] == (
        "AMBIGUOUS_SAME_SESSION"
    )
    assert result["recovery_session"] is None
    assert result["post_stop_target_session"] is None


def test_gap_through_stop():
    bars = [candle(1, 92, 96, 90, 94)]

    result = analyse_signal(
        "BUY", 100, 95, 110, bars,
        horizons=(1,)
    )[1]

    assert result["stop_at_or_beyond_open"] is True
    assert result["entry_gap_percent"] == -8


def test_incomplete_horizon():
    bars = [candle(1, 100, 105, 99, 104)]

    result = analyse_signal(
        "BUY", 100, 95, 110, bars,
        horizons=(1, 3)
    )

    assert result[1]["status"] == "COMPLETE"
    assert result[3]["status"] == (
        "INSUFFICIENT_OBSERVATIONS"
    )


def test_invalid_price_geometry():
    with pytest.raises(ValueError):
        analyse_signal(
            "BUY", 100, 105, 110, []
        )


def test_invalid_ohlc():
    with pytest.raises(ValueError):
        candle(1, 100, 90, 95, 100)


def test_duplicate_sessions():
    bar = candle(1, 100, 105, 99, 104)

    with pytest.raises(ValueError):
        analyse_signal(
            "BUY", 100, 95, 110, [bar, bar]
        )


@pytest.mark.parametrize("value", [
    0, -1, "NaN", "Infinity", True
])
def test_invalid_prices(value):
    with pytest.raises(ValueError):
        signed_return("BUY", value, 100)


def test_no_favourable_movement():
    bars = [candle(1, 98, 99, 90, 92)]

    result = analyse_signal(
        "BUY", 100, 85, 110, bars,
        horizons=(1,)
    )[1]

    assert result["mfe_percent"] == 0
    assert result["mfe_session"] is None


def test_next_open_return():
    bars = [candle(1, 110, 125, 109, 121)]

    result = analyse_signal(
        "BUY", 100, 95, 130, bars,
        horizons=(1,)
    )[1]

    assert result["reference_return_percent"] == 21
    assert result["next_open_return_percent"] == 10
    assert result["entry_gap_percent"] == 10
