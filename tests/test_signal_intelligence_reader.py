import json

import pytest

from autot.application.signal_intelligence_reader import (
    SignalIntelligenceReader,
    ResearchReadError,
)


@pytest.fixture
def reader(tmp_path):
    return SignalIntelligenceReader(tmp_path)


def save(reader, category, run_id, filename, value):
    path = reader.root / category / run_id / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


def test_empty_storage(reader):
    assert reader.list_runs("research_runs") == []
    assert reader.list_runs("simulation_runs") == []
    assert reader.list_runs("freezes") == []


def test_historical_metadata(reader):
    value = {"version": 2, "status": "COMPLETE"}
    save(reader, "research_runs", "run1",
         "metadata.json", value)
    assert reader.load_metadata(
        "research_runs", "run1"
    ) == value


def test_decimal_precision_preserved(reader):
    value = {
        "by_profile": {
            "profile1": {
                "mean_net_return_percent":
                    "1.01871234567890123456789"
            }
        }
    }
    save(reader, "simulation_runs", "run1",
         "summary.json", value)
    assert reader.load_summary(
        "simulation_runs", "run1"
    ) == value


def test_unresolved_return_preserved(reader):
    value = {
        "return_per_eligible_opportunity_percent": None
    }
    save(reader, "simulation_runs", "run1",
         "summary.json", value)
    assert reader.load_summary(
        "simulation_runs", "run1"
    ) == value


@pytest.mark.parametrize(
    "identifier",
    ["../outside", "/tmp", "a/b", "..", ""]
)
def test_invalid_identifiers(reader, identifier):
    with pytest.raises(ResearchReadError):
        reader.load_metadata(
            "simulation_runs", identifier
        )


def test_invalid_category(reader):
    with pytest.raises(ResearchReadError):
        reader.list_runs("../outside")


def test_corrupt_json(reader):
    path = save(
        reader, "research_runs", "broken",
        "metadata.json", {}
    )
    path.write_text("{invalid")
    with pytest.raises(ResearchReadError):
        reader.load_metadata(
            "research_runs", "broken"
        )
    assert reader.list_runs(
        "research_runs"
    )[0]["status"] == "UNREADABLE"


def test_wrong_json_structure(reader):
    save(reader, "research_runs", "run1",
         "summary.json", [])
    with pytest.raises(ResearchReadError):
        reader.load_summary("research_runs", "run1")


def test_missing_file(reader):
    with pytest.raises(ResearchReadError):
        reader.load_outcomes("missing")


def test_simulation_outcomes(reader):
    rows = [
        {"status": "COMPLETED"},
        {"status": "INSUFFICIENT_OBSERVATIONS"}
    ]
    save(reader, "simulation_runs", "run1",
         "outcomes.json", rows)
    assert reader.load_outcomes("run1") == rows


def test_freeze(reader):
    value = {"configurations": [], "freeze_hash": "test"}
    save(reader, "freezes", "freeze1",
         "freeze.json", value)
    assert reader.load_freeze("freeze1") == value
    assert reader.list_runs("freezes")[0][
        "status"
    ] == "SAVED_FREEZE"


def test_sort_by_timestamp(reader):
    for name, timestamp in [
        ("newer", "2026-12-11T10:00:00+00:00"),
        ("older", "2026-12-09T10:00:00+00:00"),
    ]:
        save(
            reader, "research_runs", name,
            "metadata.json",
            {"as_of": timestamp, "status": "COMPLETE"}
        )
    rows = reader.list_runs("research_runs")
    assert [r["directory"] for r in rows] == [
        "newer", "older"
    ]


def test_read_only(reader):
    path = save(
        reader, "research_runs", "run1",
        "summary.json", {"1": {"complete": 10}}
    )
    before = path.read_bytes()
    reader.load_summary("research_runs", "run1")
    assert path.read_bytes() == before


def test_symlink_rejected(reader, tmp_path):
    outside = tmp_path / "outside.json"
    outside.write_text("{}")

    directory = reader.root / "research_runs" / "run1"
    directory.mkdir(parents=True)

    (directory / "metadata.json").symlink_to(outside)

    with pytest.raises(ResearchReadError):
        reader.load_metadata("research_runs", "run1")


def test_instrument_access(reader):
    value = {"symbol": "TEST", "results": []}
    save(reader, "research_runs", "run1",
         "instrument_0000.json", value)
    assert reader.list_instruments("run1") == [
        "instrument_0000.json"
    ]
    assert reader.load_instrument(
        "run1", "instrument_0000.json"
    ) == value


def test_invalid_instrument_name(reader):
    with pytest.raises(ResearchReadError):
        reader.load_instrument("run1", "../metadata.json")


def test_nonfinite_json_rejected(reader):
    path = save(
        reader, "research_runs", "run1",
        "summary.json", {}
    )
    path.write_text('{"value": NaN}')
    with pytest.raises(ResearchReadError):
        reader.load_summary("research_runs", "run1")


def test_duplicate_json_key_rejected(reader):
    path = save(
        reader, "research_runs", "run1",
        "summary.json", {}
    )
    path.write_text('{"value": 1, "value": 2}')
    with pytest.raises(ResearchReadError):
        reader.load_summary("research_runs", "run1")


def test_read_limit(reader):
    reader.MAX_FILE_BYTES = 8
    save(reader, "research_runs", "run1",
         "summary.json", {"long_value": "123456789"})
    with pytest.raises(ResearchReadError):
        reader.load_summary("research_runs", "run1")


def test_runtime_storage_override(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOT_DATA_DIR", str(tmp_path))
    reader = SignalIntelligenceReader()
    assert reader.root == tmp_path / "signal_intelligence"


@pytest.mark.parametrize(
    "filename,method",
    [
        ("configurations.json", "load_configurations"),
        ("matched_comparisons.json", "load_comparisons"),
        ("data_quality_exclusions.json", "load_exclusions"),
    ]
)
def test_saved_exports(reader, filename, method):
    rows = [{"sample": "evidence"}]
    save(reader, "simulation_runs", "run1",
         filename, rows)
    assert getattr(reader, method)("run1") == rows
