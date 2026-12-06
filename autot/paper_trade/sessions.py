"""Versioned offline exchange sessions shared by execution and advisory consumers."""

from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
import re

import exchange_calendars as xcals
from zoneinfo import ZoneInfo


MARKETS = {
    "US": ("USD", "America/New_York", time(9, 30), time(16)),
    "UK": ("GBP", "Europe/London", time(8), time(16, 30)),
    "IN": ("INR", "Asia/Kolkata", time(9, 15), time(15, 30)),
}
BAR = timedelta(minutes=5)


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("A timezone-aware timestamp is required.")
    return value.astimezone(timezone.utc)


class CalendarUnavailable(ValueError):
    code = "CALENDAR_UNAVAILABLE"


CALENDAR_VERSION = "4.13.4"
COVERAGE = (date(2000, 1, 1), date(2028, 12, 31))
EXCHANGES = {"US": "XNYS", "UK": "XLON"}


@lru_cache(maxsize=2)
def _exchange(name):
    if xcals.__version__ != CALENDAR_VERSION:
        raise CalendarUnavailable("Installed calendar version differs from the reviewed pin.")
    return xcals.get_calendar(name, start=COVERAGE[0].isoformat(), end=COVERAGE[1].isoformat())


class SessionCalendar:
    """Offline regular equity sessions; explicit overrides remain injectable.

    IN/NSE is deliberately unavailable until its schedule is verified. XNYS
    represents the shared NYSE/Nasdaq regular equity session, not derivatives.
    """
    def __init__(self, overrides=None):
        self.overrides = dict(overrides or {})

    def metadata(self):
        return dict(model=type(self).__name__, source="exchange_calendars", version=CALENDAR_VERSION,
                    coverage=[d.isoformat() for d in COVERAGE], exchanges=EXCHANGES.copy(),
                    weekday_fallback=False,
                    overrides=[dict(market=m, date=d.isoformat(),
                                    hours=[t.isoformat() for t in h] if h else None)
                               for (m, d), h in sorted(self.overrides.items())])

    def validate_instrument(self, market, symbol, instrument_type="EQUITY"):
        if symbol.endswith(("-USD", "-GBP", "-EUR")):
            raise CalendarUnavailable("Currency pairs have no verified equity calendar.")
        if re.fullmatch(r"[A-Z]{1,6}[0-9]{6}[CP][0-9]{8}", symbol):
            raise CalendarUnavailable("Options require a separately verified calendar.")
        if instrument_type not in ("EQUITY", "ETF") or not re.fullmatch(r"[A-Z][A-Z0-9.-]*", symbol):
            raise CalendarUnavailable("Instrument has no verified regular equity calendar.")
        if market not in EXCHANGES or (market == "UK") != symbol.endswith(".L") or (market == "US" and "." in symbol):
            raise CalendarUnavailable("Market/symbol has no verified exchange mapping.")

    def bounds(self, market, day):
        if (market, day) in self.overrides:
            hours = self.overrides[market, day]
            if hours is None:
                return None
            zone = MARKETS[market][1]
            return tuple(datetime.combine(day, t, ZoneInfo(zone)).astimezone(timezone.utc) for t in hours)
        if market not in EXCHANGES or not COVERAGE[0] <= day <= COVERAGE[1]:
            raise CalendarUnavailable("Exchange calendar unavailable for market/date.")
        calendar = _exchange(EXCHANGES[market])
        label = day.isoformat()
        if label not in calendar.schedule.index:
            return None
        return (calendar.session_open(label).to_pydatetime(), calendar.session_close(label).to_pydatetime())

    def previous_session(self, market, day):
        for _ in range(370):
            day -= timedelta(days=1)
            if self.bounds(market, day):
                return day
        raise CalendarUnavailable("No previous session in calendar.")

    def completed_daily(self, market, day, observed_at):
        bounds = self.bounds(market, day)
        return bounds is not None and bounds[1] <= utc(observed_at)

    def next_open(self, market, after):
        after = utc(after)
        day = after.astimezone(ZoneInfo(MARKETS[market][1])).date()
        for _ in range(370):
            bounds = self.bounds(market, day)
            if bounds and bounds[0] > after:
                return bounds[0]
            day += timedelta(days=1)
        raise ValueError("No eligible session in calendar.")

    def completed_starts(self, market, start, end):
        start, end = utc(start), utc(end)
        day = start.astimezone(ZoneInfo(MARKETS[market][1])).date()
        last = end.astimezone(ZoneInfo(MARKETS[market][1])).date()
        while day <= last:
            bounds = self.bounds(market, day)
            if bounds:
                stamp, close = bounds
                while stamp + BAR <= close and stamp + BAR <= end:
                    if stamp >= start:
                        yield stamp
                    stamp += BAR
            day += timedelta(days=1)

    def signal_close(self, market, day):
        bounds = self.bounds(market, day)
        if bounds is None:
            raise ValueError("Signal date is not a known session.")
        return bounds[1]
