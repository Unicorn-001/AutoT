"""Advisory US session relevance using AutoT's injectable calendar."""
from datetime import date, time, timedelta
from zoneinfo import ZoneInfo

from autot.paper_trade.sessions import MARKETS, SessionCalendar, utc

US_ZONE = ZoneInfo(MARKETS['US'][1])


def previous_session(calendar, day):
    return calendar.previous_session('US', day)


def session_context(now, calendar):
    now = utc(now)
    day = now.astimezone(US_ZONE).date()
    bounds = calendar.bounds('US', day)
    active = bool(bounds and bounds[0] <= now < bounds[1])
    completed = day if bounds and bounds[1] <= now else previous_session(calendar, day)
    return active, completed


def calendar_metadata(calendar):
    return calendar.metadata() if hasattr(calendar, 'metadata') else dict(model=type(calendar).__name__)


def saved_calendar(metadata):
    # Legacy weekday evidence cannot be reinterpreted using V2 holiday rules.
    from autot.paper_trade.sessions import CALENDAR_VERSION
    if (not metadata or metadata.get('model') != 'SessionCalendar'
            or metadata.get('source') != 'exchange_calendars'
            or metadata.get('version') != CALENDAR_VERSION):
        return None
    return SessionCalendar({(v['market'], date.fromisoformat(v['date'])):
                            tuple(time.fromisoformat(t) for t in v['hours']) if v['hours'] else None
                            for v in metadata.get('overrides', [])})


def freshness(stamp, kind, now, tolerance, calendar, *, symbol=None):
    """Age is separate from relevance. Only terminal/session-close data carries forward."""
    if stamp is None or stamp > now:
        return 'UNKNOWN'
    try:
        day = stamp.astimezone(US_ZONE).date()
        bounds = calendar.bounds('US', day)
        if bounds is None:
            return 'UNKNOWN'
        opening, close = bounds
        if kind == 'DAILY_CLOSE':
            if stamp != close:
                return 'UNKNOWN'
        elif kind == 'INTRADAY':
            if not opening <= stamp < close:
                return 'UNKNOWN'
        else:
            return 'UNKNOWN'
        active, completed = session_context(now, calendar)
        if (kind == 'INTRADAY' and (now - stamp).total_seconds() <= tolerance
                and (active or day == completed)):
            return 'LIVE'
        terminal = kind == 'DAILY_CLOSE' or stamp + timedelta(minutes=1) >= close
        if not active and day == completed and terminal:
            if symbol == '^VIX' and (kind != 'DAILY_CLOSE' or day == now.astimezone(US_ZONE).date()):
                return 'UNKNOWN'  # Equity close does not establish VIX session completion.
            return 'RECENT_SESSION'
        return 'STALE'
    except (ValueError, TypeError, OverflowError):
        return 'UNKNOWN'
