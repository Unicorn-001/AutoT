"""Pure sector calculations and explicit provider collection. No trading imports."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import math
from uuid import uuid4

from autot.broad_market_context import precision
from autot.broad_market_context.service import (
    YahooBroadMarketProvider, Rules as BroadRules, component, timestamp,
)
from autot.broad_market_context.sessions import calendar_metadata
from autot.paper_trade.sessions import SessionCalendar
from autot.sector_context.mapping import classify, YahooClassificationProvider

RULE_VERSION = 'sector-context-v1-exact'


@dataclass(frozen=True)
class Rules:
    direction_percent: float = .5
    relative_percentage_points: float = .25
    max_timestamp_skew_seconds: float = 60
    max_age_seconds: float = 900
    classification_max_age_seconds: float = 30 * 86400

    def __post_init__(self):
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0
               for v in asdict(self).values()):
            raise ValueError('Sector thresholds must be positive finite numbers.')


class YahooSectorProvider(YahooBroadMarketProvider):
    def __init__(self, etf):
        self.symbols = (etf, 'SPY')


def relative_performance(sector, spy, rules):
    result = dict(sector_change_percent=sector['daily_change_percent'],
                  spy_change_percent=spy['daily_change_percent'], difference_percentage_points=None,
                  classification='UNKNOWN', reason_codes=[], difference_percentage_points_exact=None,
                  difference_percentage_points_text=None,
                  sector_change_percent_text=precision.display(sector, 'daily_change_percent'),
                  spy_change_percent_text=precision.display(spy, 'daily_change_percent'))
    if any(c['state'] == 'UNKNOWN' or c['freshness'] not in ('LIVE', 'RECENT_SESSION') for c in (sector, spy)):
        result['reason_codes'].append('RELATIVE_DATA_UNAVAILABLE')
        return result
    same = all(sector[k] is not None and sector[k] == spy[k] for k in
               ('observation_session', 'prior_close_session', 'prior_close_timestamp', 'observation_kind'))
    stamps = [timestamp(c['timestamp']) for c in (sector, spy)]
    if not same or any(t is None for t in stamps) or abs((stamps[0] - stamps[1]).total_seconds()) > rules.max_timestamp_skew_seconds:
        result['reason_codes'].append('INCOMPATIBLE_REFERENCES')
        return result
    changes = [precision.decode(c.get('daily_change_percent_exact')) for c in (sector, spy)]
    delta = changes[0] - changes[1] if all(c is not None for c in changes) else None
    if delta is None or precision.number(delta) is None:
        result['reason_codes'].append('INVALID_RELATIVE_CHANGE')
        return result
    boundary = precision.threshold(rules.relative_percentage_points)
    result.update(difference_percentage_points=precision.number(delta),
                  difference_percentage_points_exact=precision.encode(delta),
                  difference_percentage_points_text=precision.text(delta), classification=(
        'OUTPERFORMING' if delta >= boundary else
        'UNDERPERFORMING' if delta <= -boundary else 'IN_LINE'))
    return result


def trade_alignment(direction, relative, side):
    if direction == 'UNKNOWN' or relative == 'UNKNOWN' or side not in ('BUY', 'SELL'):
        return 'UNKNOWN', 'ALIGNMENT_DATA_INCOMPLETE'
    favorable = 'BULLISH' if side == 'BUY' else 'BEARISH'
    adverse_relative = 'UNDERPERFORMING' if side == 'BUY' else 'OUTPERFORMING'
    if direction == 'NEUTRAL':
        return 'MIXED', 'SECTOR_DIRECTION_NEUTRAL'
    if direction != favorable:
        return 'OPPOSED', 'ABSOLUTE_DIRECTION_OPPOSES_TRADE'
    if relative == adverse_relative:
        return 'MIXED', 'RELATIVE_STRENGTH_CONFLICTS'
    return 'SUPPORTIVE', 'DIRECTION_AND_RELATIVE_SUPPORT_TRADE'


def assess(raw, *, mapping, symbol=None, side=None, source='UNSPECIFIED', provider_metadata=None,
           rules=None, now=None, calendar=None, scanner_run_id=None, opportunity_id=None):
    rules, calendar = rules or Rules(), calendar or SessionCalendar()
    now = now or datetime.now(timezone.utc)
    if now.utcoffset() is None:
        raise ValueError('Assessment time requires a timezone.')
    mapping = classify(mapping, symbol=symbol, now=now, max_age_seconds=rules.classification_max_age_seconds)
    etf = mapping['etf']
    broad_rules = BroadRules(equity_change_percent=rules.direction_percent, max_age_seconds=rules.max_age_seconds)
    sector = component(etf or 'UNKNOWN', raw.get(etf), source, broad_rules, now, calendar)
    spy = component('SPY', raw.get('SPY'), source, broad_rules, now, calendar)
    relative = relative_performance(sector, spy, rules)
    alignment, reason = trade_alignment(sector['state'], relative['classification'], side)
    reasons = mapping['reason_codes'] + [f'{c["symbol"]}:{r}' for c in (sector, spy) for r in c['reason_codes']]
    return dict(assessment_id=str(uuid4()), scanner_run_id=scanner_run_id,
                opportunity_id=str(opportunity_id) if opportunity_id is not None else None,
                symbol=symbol, side=side, mapping=mapping, sector_observation=sector, spy_observation=spy,
                relative_performance=relative, alignment=alignment,
                reason_codes=reasons + relative['reason_codes'] + [reason], assessed_at=now.isoformat(),
                provider=source, provider_metadata=provider_metadata or {}, configuration=asdict(rules),
                calendar=calendar_metadata(calendar), rule_version=RULE_VERSION, advisory_only=True,
                evidence_timing='AT_ASSESSMENT_NOT_SIGNAL')


def collect(*, symbol, mapping=None, classification_provider=None, provider=None, rules=None, now=None, **kwargs):
    rules = rules or Rules()
    # Reuse provenance-backed metadata supplied by a caller; untrusted/missing
    # mappings never become classifications by inference.
    check_time = now or datetime.now(timezone.utc)
    known = classify(mapping, symbol=symbol, now=check_time, max_age_seconds=rules.classification_max_age_seconds)
    if known['sector'] == 'UNKNOWN':
        try:
            mapping = (classification_provider or YahooClassificationProvider()).lookup(symbol)
        except Exception:
            mapping = {}
    check_time = now or datetime.now(timezone.utc)
    known = classify(mapping, symbol=symbol, now=check_time, max_age_seconds=rules.classification_max_age_seconds)
    raw, source, metadata = {}, 'NOT_REQUESTED', {}
    if known['etf']:
        provider = provider or YahooSectorProvider(known['etf'])
        source, metadata = provider.source, provider.metadata
        try:
            raw = provider.snapshot()
            if not isinstance(raw, dict):
                raise ValueError('Invalid snapshot')
        except Exception:
            raw = {s: dict(error='PROVIDER_DATA_UNAVAILABLE') for s in (known['etf'], 'SPY')}
    return assess(raw, mapping=mapping, symbol=symbol, source=source, provider_metadata=metadata,
                  rules=rules, now=now, **kwargs)
