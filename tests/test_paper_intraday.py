from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pandas as pd
import pytest
import requests

from autot.paper_trade.intraday import YahooIntradayProvider, HistoryUnavailable
from autot.paper_trade.scan_context import observe_analysis
from autot.paper_trade.sessions import BAR, SessionCalendar


@pytest.fixture
def chart(monkeypatch):
    c = SessionCalendar()
    day = c.previous_session('US', datetime.now(timezone.utc).date())
    stamp = c.bounds('US', day)[0]
    payload = {"chart": {"error": None, "result": [{
        "meta": {"currency": "USD", "symbol": "AAPL", "instrumentType": "EQUITY",
                 "exchangeName": "NYQ", "dataGranularity": "5m", "exchangeTimezoneName": "America/New_York"}, "timestamp": [int(stamp.timestamp())],
        "indicators": {"quote": [{"open": [100], "high": [105], "low": [95], "close": [103]}]},
    }]}}
    response = Mock()
    response.json.return_value = payload
    get = Mock(return_value=response)
    monkeypatch.setattr("autot.paper_trade.intraday.requests.get", get)
    return stamp, payload, get


def test_yahoo_adapter_contract_and_certificate_verification(chart):
    stamp, payload, get = chart
    result = payload['chart']['result'][0]
    result['meta'].update(symbol='AZN.L', currency='GBp', exchangeName='LSE', exchangeTimezoneName='Europe/London')
    stamp = SessionCalendar().bounds('UK', stamp.date())[0]
    result['timestamp'] = [int(stamp.timestamp())]
    batch = YahooIntradayProvider().get_intraday_bars('AZN.L', stamp, stamp + BAR,
                        market='UK', quote_currency='GBp', quote_scale='0.01')
    assert batch.quote_currency == "GBp" and batch.bars[0].open == 100
    assert batch.bars[0].timestamp.tzinfo is not None
    assert get.call_args.args[0].endswith("AZN.L")
    kwargs = get.call_args.kwargs
    assert kwargs["params"]["interval"] == "5m"
    assert kwargs["params"]["includePrePost"] == "false"
    assert kwargs.get("verify", True) is True and kwargs["timeout"] == (5, 30)


@pytest.mark.parametrize("mode", ["null", "malformed", "split", "dividend", "http", "currency", "length", "invalid_bar"])
def test_yahoo_bad_or_unsafe_data_is_unavailable(chart, mode):
    stamp, payload, get = chart
    result = payload["chart"]["result"][0]
    if mode == "null": result["indicators"]["quote"][0]["open"] = [None]
    if mode == "malformed": payload["chart"]["result"] = None
    if mode in ("split", "dividend"): result["events"] = {mode: {"test": {}}}
    if mode == "http": get.side_effect = requests.HTTPError("private-response")
    if mode == "currency": del result["meta"]["currency"]
    if mode == "length": result["timestamp"].append(int(stamp.timestamp()) + 300)
    if mode == "invalid_bar": result["indicators"]["quote"][0]["high"] = [1]
    with pytest.raises(HistoryUnavailable):
        YahooIntradayProvider().get_intraday_bars("AAPL", stamp, stamp + BAR)


def test_retention_limit_fails_before_network(chart):
    _, _, get = chart
    end = datetime.now(timezone.utc)
    with pytest.raises(HistoryUnavailable, match="window"):
        YahooIntradayProvider().get_intraday_bars("AAPL", end - timedelta(days=60), end)
    get.assert_not_called()


def test_other_intervals_rejected(chart):
    stamp, _, get = chart
    with pytest.raises(ValueError, match="5m"):
        YahooIntradayProvider().get_intraday_bars("AAPL", stamp, stamp + BAR, interval="1d")
    get.assert_not_called()


@pytest.mark.parametrize("market,symbol,closed", [
    ("US", "AAPL", "2026-10-12T20:00:00+00:00"),
    ("UK", "AZN.L", "2026-10-12T15:30:00+00:00"),
    ("IN", "M&M.NS", "2026-10-12T10:00:00+00:00"),
])
def test_observer_preserves_scanner_outputs_and_records_daily_close(market, symbol, closed):
    frame = pd.DataFrame({"Close": [100]}, index=pd.to_datetime(["2026-10-12"]))
    original = frame.copy(deep=True)
    output = ({"symbol": symbol}, object())
    analyse = Mock(return_value=output)
    context = {}
    wrapper = observe_analysis(analyse, context, interval="1d", market=market,
                               clock=lambda: datetime(2026, 10, 12, 22, tzinfo=timezone.utc))
    assert wrapper(symbol, frame, "benchmark", "tracker") is output
    pd.testing.assert_frame_equal(frame, original)
    analyse.assert_called_once_with(symbol, frame, "benchmark", "tracker")
    if market == 'IN':
        assert not context[symbol]['eligible']
    else:
        assert context[symbol]['eligible'] and context[symbol]['signal_time'] == closed


@pytest.mark.parametrize("interval,frame", [
    ("5m", pd.DataFrame({"Close": [100]}, index=pd.to_datetime(["2026-10-12"]))),
    ("1d", pd.DataFrame({"Close": [100]})),
    ("1d", pd.DataFrame({"Close": [100]}, index=pd.to_datetime(["2026-10-13"]))),
])
def test_ineligible_signal_does_not_change_scan(interval, frame):
    context, result = {}, object()
    wrapper = observe_analysis(lambda *args: result, context, interval=interval,
                               clock=lambda: datetime(2026, 10, 12, 22, tzinfo=timezone.utc))
    assert wrapper("AAPL", frame, None, None) is result
    assert not context["AAPL"]["eligible"]


@pytest.mark.parametrize('mode,code', [('http', 'PROVIDER_CONNECTION_FAILURE'),
                                     ('null', 'INCOMPLETE_HISTORICAL_COVERAGE'),
                                     ('symbol', 'SYMBOL_MISMATCH')])
def test_specific_safe_provider_diagnostics(chart, mode, code):
    stamp, payload, get = chart
    result = payload['chart']['result'][0]
    if mode == 'http': get.side_effect = requests.ConnectionError('secret-token')
    if mode == 'null': result['indicators']['quote'][0]['open'][0] = None
    if mode == 'symbol': result['meta']['symbol'] = 'WRONG'
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR)
    assert caught.value.code == code and 'secret-token' not in str(caught.value)


def test_out_of_range_provider_quote_cannot_become_historical_fill(chart):
    stamp, payload, _ = chart
    result = payload['chart']['result'][0]
    result['timestamp'].append(int((stamp + BAR).timestamp()))
    for values in result['indicators']['quote'][0].values(): values.append(None)
    batch = YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR)
    assert len(batch.bars) == 1 and batch.bars[0].timestamp == stamp
    assert batch.evidence['price_basis'] == 'quote OHLC; no adjclose applied'


@pytest.mark.parametrize('field,value,code', [
    ('exchangeName', 'PNK', 'UNSUPPORTED_PROVIDER_EXCHANGE'),
    ('exchangeName', 'LSE', 'UNSUPPORTED_PROVIDER_EXCHANGE'),
    ('dataGranularity', '1d', 'CANDLE_INTERVAL_MISMATCH'),
    ('symbol', 'MSFT', 'SYMBOL_MISMATCH'),
    ('currency', 'GBP', 'INVALID_QUOTE_UNITS'),
    ('instrumentType', 'INDEX', 'CALENDAR_UNAVAILABLE'),
    ('exchangeTimezoneName', 'Europe/London', 'MARKET_METADATA_MISMATCH'),
])
def test_provider_metadata_rejection(chart, field, value, code):
    stamp, payload, _ = chart
    payload['chart']['result'][0]['meta'][field] = value
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR)
    assert caught.value.code == code


@pytest.mark.parametrize('field', ['symbol', 'instrumentType', 'currency', 'exchangeName',
                                  'dataGranularity', 'exchangeTimezoneName'])
@pytest.mark.parametrize('value', [None, ''])
def test_every_mandatory_metadata_field_is_required(chart, field, value):
    stamp, payload, _ = chart
    meta = payload['chart']['result'][0]['meta']
    if value is None:
        del meta[field]
    else:
        meta[field] = value
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR)
    assert caught.value.code == 'PROVIDER_METADATA_MISSING'


@pytest.mark.parametrize('context', [{'quote_scale': '0.01'}, {'quote_currency': 'GBp'}])
def test_quote_units_must_match_confirmation(chart, context):
    stamp, _, _ = chart
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR, **context)
    assert caught.value.code == 'INVALID_QUOTE_UNITS'


@pytest.mark.parametrize('offset,code', [
    (1, 'BAR_TIMESTAMP_MISALIGNED'),
    (-300, 'OUTSIDE_REGULAR_SESSION'),
    (23400, 'OUTSIDE_REGULAR_SESSION'),
])
def test_in_range_execution_timestamp_must_be_on_regular_grid(chart, offset, code):
    opening, payload, _ = chart
    stamp = opening + timedelta(seconds=offset)
    payload['chart']['result'][0]['timestamp'] = [int(stamp.timestamp())]
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', min(opening, stamp), stamp + BAR)
    assert caught.value.code == code


@pytest.mark.parametrize('mode', ['fractional', 'duplicate'])
def test_ambiguous_provider_timestamps_rejected(chart, mode):
    stamp, payload, _ = chart
    result = payload['chart']['result'][0]
    if mode == 'fractional':
        result['timestamp'][0] += 0.5
    else:
        result['timestamp'] *= 2
        for values in result['indicators']['quote'][0].values():
            values *= 2
    with pytest.raises(HistoryUnavailable) as caught:
        YahooIntradayProvider().get_intraday_bars('AAPL', stamp, stamp + BAR)
    assert caught.value.code == ('INVALID_BAR_TIMESTAMP' if mode == 'fractional'
                                 else 'DUPLICATE_BAR_TIMESTAMP')
