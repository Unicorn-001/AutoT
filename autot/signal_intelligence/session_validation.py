
"""Validate consecutive, observable daily research sessions."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from autot.paper_trade.sessions import (
    MARKETS,
    SessionCalendar,
    utc,
)
from autot.signal_intelligence.calculations import (
    DailyCandle,
)


def expected_sessions(
    market,
    symbol,
    signal_time,
    observed_at,
    completed_at,
    as_of,
    *,
    limit=30,
    calendar=None
):
    calendar = calendar or SessionCalendar()

    if type(limit) is not int or not 1 <= limit <= 30:
        raise ValueError("Invalid observation limit")

    calendar.validate_instrument(market, symbol)

    signal_time = utc(signal_time)
    observed_at = utc(observed_at)
    completed_at = utc(completed_at)
    as_of = utc(as_of)

    if not signal_time <= observed_at <= completed_at:
        raise ValueError("Invalid timestamp sequence")

    zone = ZoneInfo(MARKETS[market][1])

    signal_day = signal_time.astimezone(zone).date()

    if calendar.signal_close(
        market, signal_day
    ) != signal_time:
        raise ValueError("Signal is not a completed daily close")

    if as_of <= completed_at:
        return ()

    first_open = calendar.next_open(
        market, completed_at
    )

    day = first_open.astimezone(zone).date()
    last_day = as_of.astimezone(zone).date()

    sessions = []

    while day <= last_day and len(sessions) < limit:
        bounds = calendar.bounds(market, day)

        if bounds:
            opening, closing = bounds

            if closing > as_of:
                break

            if opening >= first_open:
                sessions.append(day)

        day += timedelta(days=1)

    return tuple(sessions)


def consecutive_candles(sessions, candles, invalid_candles=()):
    sessions = tuple(sessions)

    if any(
        a >= b for a, b in zip(sessions, sessions[1:])
    ):
        raise ValueError("Invalid expected sessions")

    lookup = {}

    for candle in candles:
        if not isinstance(candle, DailyCandle):
            raise ValueError("Invalid candle type")

        if candle.session in lookup:
            raise ValueError("Duplicate candle session")

        lookup[candle.session] = candle

    invalid = {item["date"]: item for item in invalid_candles}
    affected = tuple(invalid[day] for day in sessions if day in invalid)
    accepted = []
    missing = []

    for session in sessions:
        if session not in lookup and session not in invalid:
            missing.append(session)

    # Never skip a missing session and silently
    # count a later candle as an earlier horizon.
    for session in sessions:
        if session not in lookup or session in invalid:
            break

        accepted.append(lookup[session])

    return {
        "candles": tuple(accepted),
        "expected_count": len(sessions),
        "usable_count": len(accepted),
        "missing_sessions": tuple(missing),
        "invalid_sessions": affected,
        "status": (
            "INVALID_PRICE_DATA" if affected
            else "MISSING_PRICE_DATA" if missing
            else "COMPLETE" if sessions
            else "NO_COMPLETED_SESSIONS"
        )
    }
