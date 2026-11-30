"""Advisory US session relevance using AutoT's injectable calendar."""
from datetime import date, time, timedelta
from zoneinfo import ZoneInfo

from autot.paper_trade.sessions import MARKETS, SessionCalendar, utc

US_ZONE = ZoneInfo(MARKETS['US'][1])


def previous_session(calendar, day):
    for _ in range(370):
        day -= timedelta(days=1)
        if calendar.bounds('US', day):
            return day
    raise ValueError('No previous US session in calendar.')


def session_context(now, calendar):
    now = utc(now)
    day = now.astimezone(US_ZONE).date()
    bounds = calendar.bounds('US', day)
    active = bool(bounds and bounds[0] <= now < bounds[1])
    completed = day if bounds and bounds[1] <= now else previous_session(calendar, day)
    return active, completed


def calendar_metadata(calendar):
    return dict(model=type(calendar).__name__, weekday_fallback=type(calendar) is SessionCalendar,
                overrides=[dict(market=market, date=day.isoformat(),
                                hours=[t.isoformat() for t in hours] if hours else None)
                           for (market, day), hours in sorted(calendar.overrides.items())])


def saved_calendar(metadata):
    # Do not reinterpret custom calendar evidence using today's default calendar.
    if not metadata or metadata.get('model') != 'SessionCalendar':
        return None
    return SessionCalendar({(v['market'], date.fromisoformat(v['date'])):
                            tuple(time.fromisoformat(t) for t in v['hours']) if v['hours'] else None
                            for v in metadata['overrides']})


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
