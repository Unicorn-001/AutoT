"""Explicit metadata classification; never infer a sector from a ticker/name."""
from datetime import datetime, timezone

import yfinance as yf

from autot.broad_market_context.service import timestamp
from autot.market_data.yfinance_download import YahooDownloadPool
from autot.market_data.yfinance_cache import close_worker_cache_connections

SECTORS = {
    'Technology': 'XLK', 'Financials': 'XLF', 'Energy': 'XLE',
    'Industrials': 'XLI', 'Healthcare': 'XLV', 'Consumer Discretionary': 'XLY',
    'Consumer Staples': 'XLP', 'Utilities': 'XLU', 'Real Estate': 'XLRE',
    'Materials': 'XLB', 'Communication Services': 'XLC',
}
ALIASES = {name.casefold(): name for name in SECTORS}
ALIASES.update({'information technology': 'Technology', 'financial services': 'Financials',
                'health care': 'Healthcare', 'consumer cyclical': 'Consumer Discretionary',
                'consumer defensive': 'Consumer Staples', 'basic materials': 'Materials'})


def classify(metadata, *, symbol, now, max_age_seconds):
    metadata = metadata if isinstance(metadata, dict) else {}
    raw = metadata.get('sector')
    sector = ALIASES.get(raw.strip().casefold(), 'UNKNOWN') if isinstance(raw, str) else 'UNKNOWN'
    stamp = timestamp(metadata.get('classified_at'))
    source = metadata.get('source')
    age = (now - stamp).total_seconds() if stamp else None
    reason = None
    if metadata.get('symbol') != symbol or not isinstance(source, str) or not source.strip() or age is None or age < 0:
        reason = 'CLASSIFICATION_PROVENANCE_UNAVAILABLE'
    elif age > max_age_seconds:
        reason = 'CLASSIFICATION_STALE'
    elif sector == 'UNKNOWN':
        reason = 'SECTOR_UNRECOGNIZED'
    if reason:
        sector = 'UNKNOWN'
    return dict(sector=sector, etf=SECTORS.get(sector), raw_sector=raw, source=source,
                classified_at=stamp.isoformat() if stamp else None,
                timestamp_semantics='metadata retrieval time, not classification effective date',
                symbol=symbol, reason_codes=[reason] if reason else [])


class YahooClassificationProvider:
    def lookup(self, symbol):
        # Serialize against other Yahoo operations and own the calling thread's
        # HTTP/cache lifecycle. This path runs only on an explicit assessment.
        with YahooDownloadPool() as pool:
            try:
                info = yf.Ticker(symbol, session=pool.session).get_info()
            finally:
                close_worker_cache_connections(pool.databases)
        if not isinstance(info, dict) or info.get('quoteType') != 'EQUITY' or info.get('symbol') != symbol:
            return {}
        return dict(symbol=symbol, sector=info.get('sector'), source='Yahoo stock profile',
                    classified_at=datetime.now(timezone.utc).isoformat())
