
from datetime import date

import pytest

from autot.signal_intelligence.calculations import (
    DailyCandle,
)
from autot.signal_intelligence.session_validation import (
    expected_sessions,
    consecutive_candles,
)


def sessions(as_of, **overrides):
    values = dict(
        market="US",
        symbol="AAPL",
        signal_time="2026-12-04T21:00:00+00:00",
        observed_at="2026-12-04T22:00:00+00:00",
        completed_at="2026-12-04T22:05:00+00:00",
        as_of=as_of
    )

    values.update(overrides)

    return expected_sessions(**values)


def test_weekend_excluded():
    assert sessions(
        "2026-12-07T22:00:00+00:00"
    ) == (date(2026, 12, 7),)


def test_incomplete_session_excluded():
    assert sessions(
        "2026-12-07T17:00:00+00:00"
    ) == ()


def test_two_completed_sessions():
    assert sessions(
        "2026-12-08T22:00:00+00:00"
    ) == (
        date(2026, 12, 7),
        date(2026, 12, 8)
    )


def test_delayed_observation():
    result = sessions(
        "2026-12-08T22:00:00+00:00",
        observed_at="2026-12-07T17:00:00+00:00",
        completed_at="2026-12-07T17:05:00+00:00"
    )

    assert result == (date(2026, 12, 8),)


def test_invalid_timestamp_order():
    with pytest.raises(ValueError):
        sessions(
            "2026-12-08T22:00:00+00:00",
            observed_at="2026-12-04T20:00:00+00:00"
        )


def test_invalid_signal_close():
    with pytest.raises(ValueError):
        sessions(
            "2026-12-08T22:00:00+00:00",
            signal_time="2026-12-04T20:00:00+00:00"
        )


def test_unsupported_market():
    with pytest.raises(ValueError):
        sessions(
            "2026-12-08T22:00:00+00:00",
            market="IN",
            symbol="RELIANCE.NS"
        )


def test_exchange_holiday():
    result = sessions(
        "2026-12-28T22:00:00+00:00",
        signal_time="2026-12-23T21:00:00+00:00",
        observed_at="2026-12-23T22:00:00+00:00",
        completed_at="2026-12-23T22:05:00+00:00"
    )

    assert result == (
        date(2026, 12, 24),
        date(2026, 12, 28)
    )


def test_missing_candle_not_skipped():
    days = (
        date(2026, 12, 7),
        date(2026, 12, 8),
        date(2026, 12, 9)
    )

    bars = [
        DailyCandle(days[0], 100, 105, 98, 104),
        DailyCandle(days[2], 104, 110, 102, 108)
    ]

    result = consecutive_candles(days, bars)

    assert result["usable_count"] == 1
    assert result["missing_sessions"] == (days[1],)
    assert result["status"] == "MISSING_PRICE_DATA"


def test_complete_candles():
    day = date(2026, 12, 7)

    bar = DailyCandle(
        day, 100, 105, 98, 104
    )

    result = consecutive_candles([day], [bar])

    assert result["status"] == "COMPLETE"
    assert result["usable_count"] == 1


def test_duplicate_candles():
    day = date(2026, 12, 7)

    bar = DailyCandle(
        day, 100, 105, 98, 104
    )

    with pytest.raises(ValueError):
        consecutive_candles([day], [bar, bar])


def test_no_completed_sessions():
    result = consecutive_candles([], [])

    assert result["usable_count"] == 0
    assert result["status"] == "NO_COMPLETED_SESSIONS"
