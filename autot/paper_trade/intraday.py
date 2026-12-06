"""Provider boundary; bars are raw quote units, timestamps denote bar START."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Protocol
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests

from autot.runtime import configure_certificates
from autot.utils.financial_validation import decimal_value
from autot.paper_trade.sessions import utc, BAR, MARKETS, SessionCalendar


class HistoryUnavailable(ValueError):
    """Safe category; never include raw provider errors or credentials."""
    def __init__(self, message, code='INCOMPLETE_HISTORICAL_COVERAGE'):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Bar:
    timestamp: datetime
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal

    def __post_init__(self):
        object.__setattr__(self, "timestamp", utc(self.timestamp))
        for name in ("open", "high", "low", "close"):
            object.__setattr__(self, name, decimal_value(getattr(self, name), positive=True))
        if not self.low <= min(self.open, self.close) <= max(self.open, self.close) <= self.high:
            raise ValueError("Invalid OHLC bar.")


@dataclass(frozen=True)
class IntradayBatch:
    bars: list[Bar]
    quote_currency: str
    source: str
    evidence: dict | None = None


class IntradayProvider(Protocol):
    def get_intraday_bars(self, symbol, start, end, interval="5m") -> IntradayBatch: ...


# Yahoo venue identifiers, restricted to reviewed regular listed-equity schedules.
# Unknown/OTC venues are not inferred from symbol spelling or currency.
YAHOO_EQUITY_VENUES = {'US': frozenset({'NYQ', 'NMS', 'NGM', 'NCM', 'ASE', 'PCX', 'BTS'}),
                       'UK': frozenset({'LSE'})}


class YahooIntradayProvider:
    """Independent public Yahoo chart adapter; no scanner workers/global yf state.

    Use a conservative 59-day request horizon, never assume it guarantees data.
    The engine separately checks every expected completed five-minute slot.
    """

    def get_intraday_bars(self, symbol, start, end, interval="5m", *, market=None,
                          quote_currency=None, quote_scale=None, calendar=None):
        start, end = utc(start), utc(end)
        if interval != "5m":
            raise ValueError("Paper execution requires 5m bars.")
        if start < datetime.now(timezone.utc) - timedelta(days=59):
            raise HistoryUnavailable("Required intraday history is outside the supported window; review required.")
        market = market or ('UK' if symbol.endswith('.L') else 'US')
        calendar = calendar or SessionCalendar()
        calendar.validate_instrument(market, symbol)
        if end <= start:
            raise HistoryUnavailable('Invalid historical range.', 'INVALID_DATA_RANGE')
        configure_certificates()
        try:
            response = requests.get(
                "https://query1.finance.yahoo.com/v8/finance/chart/" + quote(symbol, safe=""),
                params={"period1": int(start.timestamp()), "period2": int(end.timestamp()),
                        "interval": interval, "includePrePost": "false", "events": "splits,div"},
                headers={"User-Agent": "Mozilla/5.0 AutoT paper research"}, timeout=(5, 30),
            )
            response.raise_for_status()
            chart = response.json()["chart"]
            if chart.get("error"):
                raise ValueError("Yahoo chart error")
            result = chart["result"][0]
            if result.get("events"):
                raise HistoryUnavailable("Corporate action in the monitoring window; review required.")
            meta = result.get('meta')
            required = ('symbol', 'instrumentType', 'currency', 'exchangeName',
                        'dataGranularity', 'exchangeTimezoneName')
            if not isinstance(meta, dict) or any(not meta.get(key) for key in required):
                raise HistoryUnavailable('Required provider metadata missing.', 'PROVIDER_METADATA_MISSING')
            if meta.get('symbol') != symbol:
                raise HistoryUnavailable('Provider symbol does not match request.', 'SYMBOL_MISMATCH')
            if meta.get('instrumentType') not in ('EQUITY', 'ETF'):
                raise HistoryUnavailable('Instrument calendar unverified.', 'CALENDAR_UNAVAILABLE')
            if meta['exchangeName'] not in YAHOO_EQUITY_VENUES[market]:
                raise HistoryUnavailable('Provider venue is unsupported for this market.', 'UNSUPPORTED_PROVIDER_EXCHANGE')
            if meta['dataGranularity'] != interval:
                raise HistoryUnavailable('Returned interval differs from the five-minute request.', 'CANDLE_INTERVAL_MISMATCH')
            if meta['exchangeTimezoneName'] != MARKETS[market][1]:
                raise HistoryUnavailable('Provider timezone differs from the selected market.', 'MARKET_METADATA_MISMATCH')
            currency = meta['currency']
            from autot.paper_trade.service import quote_scale as scale_for
            scale = scale_for(market, currency)
            if ((quote_currency is not None and currency != quote_currency)
                    or (quote_scale is not None and scale != decimal_value(quote_scale, positive=True))):
                raise HistoryUnavailable('Quote units differ from the confirmed trade.', 'INVALID_QUOTE_UNITS')
            stamps = result.get("timestamp", [])
            prices = result["indicators"]["quote"][0]
            if any(len(prices[field]) != len(stamps) for field in ('open', 'high', 'low', 'close')):
                raise HistoryUnavailable('Mismatched OHLC and timestamp lengths.')
            bars = []
            seen = set()
            for i, t in enumerate(stamps):
                if type(t) is not int:
                    raise HistoryUnavailable('Provider timestamp is not an integer UTC epoch.', 'INVALID_BAR_TIMESTAMP')
                stamp = datetime.fromtimestamp(t, timezone.utc)
                # Yahoo can append a current quote outside the historical request.
                # Never let it become historical execution evidence.
                if not start <= stamp or stamp + timedelta(minutes=5) > end:
                    continue
                day = stamp.astimezone(ZoneInfo(MARKETS[market][1])).date()
                bounds = calendar.bounds(market, day)
                if not bounds or not bounds[0] <= stamp < bounds[1] or stamp + BAR > bounds[1]:
                    raise HistoryUnavailable('Bar is outside the regular session.', 'OUTSIDE_REGULAR_SESSION')
                if (stamp - bounds[0]) % BAR:
                    raise HistoryUnavailable('Bar start is not aligned to the five-minute session grid.', 'BAR_TIMESTAMP_MISALIGNED')
                if stamp in seen:
                    raise HistoryUnavailable('Duplicate historical timestamp.', 'DUPLICATE_BAR_TIMESTAMP')
                seen.add(stamp)
                values = [prices[field][i] for field in ('open', 'high', 'low', 'close')]
                if any(value is None for value in values):
                    raise HistoryUnavailable('Null OHLC in requested historical coverage.')
                bars.append(Bar(stamp, *values))
            expected = set(calendar.completed_starts(market, start, end))
            missing = sorted(expected - seen)
            evidence = dict(symbol=meta['symbol'], market=market, currency=currency, quote_scale=str(scale),
                            interval=interval, calendar=calendar.metadata(),
                            coverage_status='INCOMPLETE' if missing else 'COMPLETE',
                            missing_bar_count=len(missing), first_missing_bar=missing[0].isoformat() if missing else None,
                            exchange=meta.get('exchangeName'), instrument_type=meta.get('instrumentType'),
                            provider_timezone=meta.get('exchangeTimezoneName'),
                            requested_start=start.isoformat(), requested_end=end.isoformat(),
                            timestamp_semantics='UTC bar start', price_basis='quote OHLC; no adjclose applied',
                            corporate_actions='none reported in request',
                            price_basis_verification='QUOTE_OHLC_ONLY; earlier adjustments and signal-basis equivalence unverified')
            return IntradayBatch(bars, currency, 'Yahoo chart (unadjusted 5m)', evidence)
        except HistoryUnavailable:
            raise
        except requests.RequestException as error:
            raise HistoryUnavailable('Provider connection failed.', 'PROVIDER_CONNECTION_FAILURE') from error
        except (ValueError, TypeError, KeyError, IndexError, OverflowError) as error:
            raise HistoryUnavailable("Intraday data unavailable or invalid; retry or review required.") from error
