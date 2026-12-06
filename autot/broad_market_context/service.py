"""Deterministic, independently configured broad-market observations."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import math
from uuid import uuid4

import pandas as pd

from autot.broad_market_context import precision
from autot.market_data.yfinance_download import YahooDownloadPool
from autot.paper_trade.sessions import SessionCalendar
from autot.broad_market_context.sessions import (
    US_ZONE, previous_session, session_context, calendar_metadata, freshness,
)

SYMBOLS = ('SPY', 'QQQ', '^VIX')
RULE_VERSION = 'broad-market-v1-session-daily-exact'


@dataclass(frozen=True)
class Rules:
    equity_change_percent: float = .5
    volatility_change_percent: float = 5.0
    max_age_seconds: float = 900

    def __post_init__(self):
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
               for v in asdict(self).values()):
            raise ValueError('Broad-market thresholds must be positive finite numbers.')


def positive(value):
    return precision.positive_decimal(value)


def timestamp(value):
    try:
        value = pd.Timestamp(value)
        if not pd.isna(value) and value.tzinfo is not None:
            return value.to_pydatetime().astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        pass
    return None


def frame(result):
    if result is None or result.error is not None or result.data is None:
        raise ValueError('Provider data unavailable')
    data = result.data.copy().sort_index()
    if isinstance(data.columns, pd.MultiIndex):
        data.columns = data.columns.get_level_values(0)
    if data.empty or data.index.has_duplicates or 'Close' not in data:
        raise ValueError('Empty or ambiguous bars')
    return data


class YahooBroadMarketProvider:
    symbols = SYMBOLS
    source = 'Yahoo'
    metadata = dict(intraday_period='5d', intraday_interval='1m', daily_period='1mo', daily_interval='1d',
                    auto_adjust=True, regular_session_only=True,
                    price_kind='minute observation or completed daily close outside regular hours',
                    prior_close_kind='previous completed daily session close',
                    daily_date_semantics='Yahoo session-date label; naive dates accepted as session labels')

    def snapshot(self):
        # Same historical download abstraction as autot.data.market_data, without
        # its strategy-specific 50-row minimum. Daily and minute requests fail independently.
        downloads = {}
        with YahooDownloadPool() as pool:
            for interval, period in [('1m', '5d'), ('1d', '1mo')]:
                try:
                    downloads[interval] = pool.download(list(self.symbols), period, interval)
                except Exception:
                    downloads[interval] = {}
        result = {}
        for symbol in self.symbols:
            raw = dict(daily_closes={}, daily_source='Yahoo (1d adjusted Close)',
                       intraday_source='Yahoo (1m adjusted Close)')
            try:
                data = frame(downloads['1m'].get(symbol))
                raw.update(price=positive(data['Close'].iloc[-1]), timestamp=timestamp(data.index[-1]))
            except Exception:
                raw['intraday_error'] = 'INTRADAY_DATA_UNAVAILABLE'
            try:
                data = frame(downloads['1d'].get(symbol))
                for label, row in data.iterrows():
                    # Yahoo daily indices identify trading dates, not observation times.
                    if not isinstance(label, pd.Timestamp) or pd.isna(label):
                        raise ValueError('Unknown daily session identity')
                    local = label.tz_convert(US_ZONE) if label.tzinfo else label
                    if local.time() != datetime.min.time():
                        raise ValueError('Ambiguous daily session label')
                    day = local.date().isoformat()
                    if day in raw['daily_closes']:
                        raise ValueError('Duplicate daily session')
                    raw['daily_closes'][day] = positive(row['Close'])
            except Exception:
                raw['daily_closes'] = {}
                raw['daily_error'] = 'DAILY_DATA_UNAVAILABLE'
            result[symbol] = raw
        return result


def component(symbol, raw, source, rules, now, calendar=None):
    calendar = calendar or SessionCalendar()
    raw = raw if isinstance(raw, dict) else {}
    price, stamp = positive(raw.get('price')), timestamp(raw.get('timestamp'))
    kind, price_source = 'INTRADAY', raw.get('intraday_source', source)
    prior = prior_stamp = prior_day = observation_day = None
    reasons = [raw[k] for k in ('intraday_error', 'daily_error') if raw.get(k)]
    daily = raw.get('daily_closes', {})
    try:
        if symbol == '^VIX' and not getattr(calendar, 'supports_vix', False):
            reasons.append('VIX_CALENDAR_UNAVAILABLE')
            raise ValueError('VIX calendar unverified')
        active, completed = session_context(now, calendar)
        # A completed daily close is preferred outside regular hours. Never use
        # an in-progress daily bar; never silently skip a missing expected reference.
        if not active:
            candidates = []
            for label, value in daily.items():
                day = date.fromisoformat(label)
                bounds = calendar.bounds('US', day)
                if symbol == '^VIX' and day == now.astimezone(US_ZONE).date():
                    reasons.append('VIX_SESSION_COMPLETION_UNVERIFIED')
                    continue
                if bounds and bounds[1] <= now and positive(value) is not None:
                    candidates.append((bounds[1], positive(value)))
            if candidates:
                daily_stamp, daily_price = max(candidates)
                same_vix_session = (symbol == '^VIX' and stamp is not None
                                    and daily_stamp.astimezone(US_ZONE).date() == stamp.astimezone(US_ZONE).date())
                if stamp is None or daily_stamp >= stamp or same_vix_session:
                    stamp, price = daily_stamp, daily_price
                    kind, price_source = 'DAILY_CLOSE', raw.get('daily_source', source)
        if stamp is not None:
            observation_day = stamp.astimezone(US_ZONE).date()
            prior_day = previous_session(calendar, observation_day)
            prior_stamp = calendar.bounds('US', prior_day)[1]
            if prior_stamp < stamp and prior_stamp <= now:
                prior = positive(daily.get(prior_day.isoformat()))
    except (ValueError, TypeError, AttributeError):
        reasons.append('SESSION_IDENTITY_UNKNOWN')
    age = (now - stamp).total_seconds() if stamp else None
    age = age if age is not None and age >= 0 else None
    relevance = freshness(stamp, kind, now, rules.max_age_seconds, calendar, symbol=symbol)
    if 'SESSION_IDENTITY_UNKNOWN' in reasons:
        relevance = 'UNKNOWN'
    if price is None:
        reasons.append('PRICE_UNAVAILABLE')
    if prior is None:
        reasons.append('PRIOR_CLOSE_UNAVAILABLE')
    change = precision.percentage_change(price, prior)
    if change is not None and precision.number(change) is None:
        change = None
        reasons.append('INVALID_CHANGE')
    if relevance not in ('LIVE', 'RECENT_SESSION'):
        reasons.append('STALE_DATA' if relevance == 'STALE' else 'FRESHNESS_UNKNOWN')
    if raw.get('error'):
        reasons.append('PROVIDER_DATA_UNAVAILABLE')
    state = 'UNKNOWN'
    if change is not None and relevance in ('LIVE', 'RECENT_SESSION') and not raw.get('error'):
        threshold = precision.threshold(rules.volatility_change_percent if symbol == '^VIX' else rules.equity_change_percent)
        state = ('RISING' if symbol == '^VIX' else 'BULLISH') if change >= threshold else (
            ('FALLING' if symbol == '^VIX' else 'BEARISH') if change <= -threshold else 'NEUTRAL')
    return dict(symbol=symbol, source=source, price=precision.number(price), prior_close=precision.number(prior),
                price_text=str(price) if price is not None else None,
                prior_close_text=str(prior) if prior is not None else None,
                daily_change_percent_exact=precision.encode(change),
                daily_change_percent_text=precision.text(change),
                price_source=price_source, observation_kind=kind,
                observation_session=observation_day.isoformat() if observation_day else None,
                prior_close_source=raw.get('daily_source', source),
                prior_close_session=prior_day.isoformat() if prior_day else None,
                timestamp=stamp.isoformat() if stamp else None,
                prior_close_timestamp=prior_stamp.isoformat() if prior is not None else None,
                daily_change_percent=precision.number(change), state=state, age_seconds=age, freshness=relevance,
                observation_freshness='UNKNOWN' if age is None else 'WITHIN_TOLERANCE' if age <= rules.max_age_seconds else 'AGED',
                availability='UNAVAILABLE' if price is None else 'PARTIAL' if state == 'UNKNOWN' else 'AVAILABLE',
                reason_codes=reasons)


def assess(raw, *, symbol=None, side=None, source='UNSPECIFIED', provider_metadata=None,
           rules=None, now=None, scanner_run_id=None, opportunity_id=None, calendar=None):
    rules = rules or Rules()
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError('Assessment time requires a timezone.')
    calendar = calendar or SessionCalendar()
    components = {s: component(s, raw.get(s), source, rules, now, calendar) for s in SYMBOLS}
    spy, qqq, vix = (components[s]['state'] for s in SYMBOLS)
    reasons = [f'{s}:{r}' for s in SYMBOLS for r in components[s]['reason_codes']]
    if 'UNKNOWN' in (spy, qqq):
        regime = 'UNKNOWN'
        reasons.append('EQUITY_CONTEXT_INCOMPLETE')
    elif spy == qqq == 'BULLISH' and vix != 'RISING':
        regime = 'RISK_ON'
        reasons.append('EQUITIES_BULLISH')
    elif spy == qqq == 'BEARISH' and vix != 'FALLING':
        regime = 'RISK_OFF'
        reasons.append('EQUITIES_BEARISH')
    else:
        regime = 'NEUTRAL'
        reasons.append('COMPONENTS_CONFLICT' if spy != qqq or
                       (spy == 'BULLISH' and vix == 'RISING') or
                       (spy == 'BEARISH' and vix == 'FALLING') else 'EQUITIES_NEUTRAL')
    if vix == 'UNKNOWN':
        reasons.append('VOLATILITY_CONTEXT_UNAVAILABLE')
    alignment = 'UNKNOWN' if regime == 'UNKNOWN' or side not in ('BUY', 'SELL') else (
        'MIXED' if regime == 'NEUTRAL' else 'SUPPORTIVE' if
        (side == 'BUY' and regime == 'RISK_ON') or (side == 'SELL' and regime == 'RISK_OFF') else 'OPPOSED')
    return dict(assessment_id=str(uuid4()), assessed_at=now.isoformat(), scanner_run_id=scanner_run_id,
                opportunity_id=str(opportunity_id) if opportunity_id is not None else None,
                symbol=symbol, side=side, components=components, market_regime=regime, alignment=alignment,
                reason_codes=reasons, provider=source, provider_metadata=provider_metadata or {},
                rule_version=RULE_VERSION, configuration=asdict(rules), calendar=calendar_metadata(calendar), advisory_only=True,
                evidence_timing='AT_ASSESSMENT_NOT_SIGNAL')


def collect(*, provider=None, **kwargs):
    provider = provider or YahooBroadMarketProvider()
    try:
        raw = provider.snapshot()
        if not isinstance(raw, dict):
            raise ValueError('Invalid provider snapshot')
    except Exception:
        raw = {s: dict(error='PROVIDER_DATA_UNAVAILABLE') for s in SYMBOLS}
    return assess(raw, source=provider.source, provider_metadata=provider.metadata, **kwargs)
