"""Synthetic calendars for currency/risk tests; never a production NSE schedule."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from autot.paper_trade.sessions import SessionCalendar, MARKETS


class SyntheticCalendar(SessionCalendar):
    supports_vix = True

    def validate_instrument(self, market, symbol, instrument_type='EQUITY'):
        if market != 'IN':
            super().validate_instrument(market, symbol, instrument_type)

    def bounds(self, market, day):
        if market != 'IN':
            return super().bounds(market, day)
        if day.weekday() >= 5:
            return None
        _, zone, opening, closing = MARKETS[market]
        return tuple(datetime.combine(day, t, ZoneInfo(zone)).astimezone(timezone.utc)
                     for t in (opening, closing))

    def metadata(self):
        return dict(super().metadata(), model='SyntheticCalendar', source='test fixture')
