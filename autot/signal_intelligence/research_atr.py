"""Strict, Decimal exploratory ATR; intentionally distinct from Wilder ATR."""
from decimal import Decimal
from autot.signal_intelligence.session_validation import consecutive_candles


def arithmetic_atr14(market, entry_day, candles, invalid_candles, calendar):
    days = []
    day = entry_day
    for _ in range(15):
        day = calendar.previous_session(market, day)
        days.append(day)
    days.reverse()
    validated = consecutive_candles(days, candles, invalid_candles)
    if validated["status"] != "COMPLETE":
        raise ValueError("ATR_REQUIRES_15_CONSECUTIVE_PRIOR_SESSIONS")
    bars = validated["candles"]
    entry_open = calendar.bounds(market, entry_day)[0]
    if any(calendar.bounds(market, bar.session)[1] >= entry_open for bar in bars):
        raise ValueError("ATR_HISTORY_NOT_COMPLETED_BEFORE_ENTRY")
    ranges = [max(bar.high - bar.low, abs(bar.high - previous.close),
                  abs(bar.low - previous.close)) for previous, bar in zip(bars, bars[1:])]
    return {"atr": sum(ranges, Decimal(0)) / 14, "atr_method": "SMA_TR_14",
            "atr_history_dates": days, "atr_true_ranges": ranges}
