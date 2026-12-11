import json
from datetime import date
from decimal import Decimal

import pandas as pd
import pytest

from autot.signal_intelligence.calculations import DailyCandle
from autot.signal_intelligence.price_compatibility import diagnose_reference
from autot.signal_intelligence import research_service as service


def event():
    return dict(candidate_event_id="candidate", observation_id="observation",
                market="US", symbol="AAPL", side="BUY", selected=1,
                signal_time="2026-12-04T21:00:00+00:00",
                observed_at="2026-12-04T22:00:00+00:00",
                scan_completed_at="2026-12-04T22:05:00+00:00",
                configuration_hash="config",
                evidence_json=json.dumps({"original_result": {
                    "entry_price": 100, "stop_loss": 95, "take_profit": 110}}))


def bar(day, close=100):
    return DailyCandle(date(2026, 12, day), close, close + 2, close - 2, close)


@pytest.mark.parametrize("reference,classification,accepted", [
    (100, "EXACT_REFERENCE_MATCH", True),
    ("100.00005", "MINOR_NUMERICAL_DISCREPANCY", True),
    ("100.001", "MATERIAL_UNEXPLAINED_DISCREPANCY", False),
    (102, "MATERIAL_UNEXPLAINED_DISCREPANCY", False),
    (10000, "POTENTIAL_CURRENCY_OR_PRICE_UNIT_MISMATCH", False),
    (None, "MISSING_REFERENCE_PRICE", False),
])
def test_diagnostics(reference, classification, accepted):
    result = diagnose_reference(100, reference)
    assert result["data_quality_classification"] == classification
    assert result["accepted"] is accepted
    assert result["cause"] == "UNVERIFIED"


@pytest.mark.parametrize("evidence,classification", [
    ({"source": "provider fixture", "corporate_actions": [
        {"date": "2026-12-07", "split": 2}]}, "POTENTIAL_CORPORATE_ACTION_ADJUSTMENT"),
    ({"source": "provider fixture", "scan_unit": "GBp", "history_unit": "GBP"},
     "POTENTIAL_CURRENCY_OR_PRICE_UNIT_MISMATCH"),
])
def test_evidence_blocks_even_matching_reference(evidence, classification):
    result = diagnose_reference(100, 100, evidence)
    assert not result["accepted"]
    assert result["data_quality_classification"] == classification
    assert result["compatibility_evidence"] == evidence


def test_unsupported_split_guess_is_unverified():
    result = diagnose_reference(100, 50)
    assert result["data_quality_classification"] == "MATERIAL_UNEXPLAINED_DISCREPANCY"
    assert result["compatibility"] == "UNVERIFIED"


def test_isolation_and_consecutive_horizons():
    frame = pd.DataFrame([[100, 102, 98, 100], [100, 102, 98, 100],
                          [100, 90, 95, 100], [100, 102, 98, 100]],
                         index=pd.to_datetime(["2026-12-04", "2026-12-07",
                                               "2026-12-08", "2026-12-09"]),
                         columns=pd.MultiIndex.from_product(
                             [["Open", "High", "Low", "Close"], ["AAPL"]]))
    bars, invalid = service.extract_candles("AAPL", frame)
    assert len(bars) == 3
    assert invalid[0]["date"] == date(2026, 12, 8)
    assert invalid[0]["reason"] == "Invalid OHLC geometry"
    result = service.evaluate_event(event(), bars, "2026-12-09T22:00:00Z", invalid)
    assert result["reports"][1]["status"] == "COMPLETE"
    assert result["reports"][3]["status"] == "INSUFFICIENT_OBSERVATIONS"
    assert result["invalid_sessions"] == tuple(invalid)
    assert result["missing_sessions"] == ()
    unaffected = event()
    unaffected.update(signal_time="2026-12-09T21:00:00Z",
                      observed_at="2026-12-09T22:00:00Z",
                      scan_completed_at="2026-12-09T22:05:00Z")
    result = service.evaluate_event(unaffected, bars + [bar(10)],
                                    "2026-12-10T22:00:00Z", invalid)
    assert result["reports"][1]["status"] == "COMPLETE"
    assert result["invalid_sessions"] == ()


def test_missing_consecutive_session_and_original_levels():
    source = event()
    result = service.evaluate_event(source, [bar(4), bar(7), bar(9)],
                                    "2026-12-09T22:00:00Z")
    assert result["missing_sessions"] == (date(2026, 12, 8),)
    assert result["reports"][3]["status"] != "COMPLETE"
    assert [result[k] for k in ("entry", "stop", "target")] == [100, 95, 110]
    assert source == event()


@pytest.mark.parametrize("bars,status", [([], "MISSING_REFERENCE"), ([bar(4, 101)], "REFERENCE_MISMATCH")])
def test_failed_evaluation_metadata(bars, status):
    result = service.evaluate_event(event(), bars, "2026-12-09T22:00:00Z")
    assert result["status"] == status
    for key in ("candidate_event_id", "observation_id", "symbol", "market", "side", "selected"):
        assert result[key] == event()[key]
    assert result["entry"] == 100
    assert result["price_basis"] == "YAHOO_AUTO_ADJUSTED"
    assert len(result["missing_sessions"]) == 3


def test_unavailable_and_malformed_evidence_retained():
    for status in ("VALIDATION_ERROR", "PRICE_DATA_UNAVAILABLE"):
        result = service.failed_event(event(), status, ValueError("fixture"))
        assert result["observation_id"] == "observation"
        assert result["entry"] == 100
        assert result["compatibility"] == "UNVERIFIED"
    malformed = event()
    malformed["evidence_json"] = "broken"
    assert service.failed_event(malformed, "VALIDATION_ERROR", "bad")["original_evidence_json"] == "broken"


def test_invalid_reference_and_duplicate_quarantine():
    frame = pd.DataFrame([[100, 102, 98, 100]] * 2,
                         index=pd.to_datetime(["2026-12-04"] * 2),
                         columns=pd.MultiIndex.from_product(
                             [["Open", "High", "Low", "Close"], ["AAPL"]]))
    bars, invalid = service.extract_candles("AAPL", frame)
    assert bars == []
    assert invalid[0]["reason"] == "Duplicate price sessions"
    result = service.evaluate_event(event(), bars, "2026-12-09T22:00:00Z", invalid)
    assert result["status"] == "INVALID_REFERENCE"
    assert "reports" not in result


def test_nonfinite_row_quarantined_and_serializable():
    frame = pd.DataFrame([[100, float("nan"), 98, 100]],
                         index=pd.to_datetime(["2026-12-04"]),
                         columns=pd.MultiIndex.from_product(
                             [["Open", "High", "Low", "Close"], ["AAPL"]]))
    bars, invalid = service.extract_candles("AAPL", frame)
    assert not bars
    json.dumps(invalid, default=str, allow_nan=False)


@pytest.mark.parametrize("download_failure", [False, True])
def test_run_preserves_prior_outputs_and_persists_failures(tmp_path, monkeypatch, download_failure):
    monkeypatch.setattr(service.Path, "home", lambda: tmp_path)
    root = tmp_path / "projects/AutoT-intelligence/data_storage"
    old = root / "signal_intelligence/research_runs/original"
    old.mkdir(parents=True)
    prior = old / "metadata.json"
    prior.write_bytes(b'{"original":true}')
    monkeypatch.setattr(service, "data_dir", lambda: root)
    monkeypatch.setattr(service, "initialize_runtime", lambda: None)
    monkeypatch.setattr(service, "load_events", lambda path: [event()])
    def download(**kwargs):
        assert kwargs["symbols"] == ["AAPL"]
        if download_failure:
            raise RuntimeError("offline fixture failure")
        return {}
    monkeypatch.setattr(service.MarketDataManager, "get_batch_stock_data", download)
    if download_failure:
        with pytest.raises(RuntimeError, match="offline fixture"):
            service.run_research(limit=1)
    else:
        service.run_research(limit=1)
    assert prior.read_bytes() == b'{"original":true}'
    run = next(p for p in old.parent.iterdir() if p != old)
    result = json.loads((run / "instrument_0000.json").read_text())["results"][0]
    assert result["observation_id"] == "observation"
    assert result["status"] == "PRICE_DATA_UNAVAILABLE"
    assert result["stop"] == 95
    metadata = json.loads((run / "metadata.json").read_text())
    assert metadata["version"] == 2
    assert metadata["status"] == ("INTERRUPTED" if download_failure else "COMPLETE")
