"""Deterministic rendering tests; fixtures never execute the research engine."""
import json
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autot.application.signal_intelligence_reader import SignalIntelligenceReader, ResearchReadError


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOT_DATA_DIR", str(tmp_path))
    return tmp_path / "signal_intelligence"


def save(root, category, name, filename, value):
    path = root / category / name / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))
    return path


def app():
    return AppTest.from_string("from autot.application.signal_intelligence_display import render_signal_intelligence\nrender_signal_intelligence()").run()


def section(at, name):
    at.radio(key="research_lab_section").set_value(name).run()
    assert not at.exception
    return at


@pytest.fixture
def populated(root):
    for name, stamp in [("a_latest", "2026-01-03T00:00:00+00:00"), ("z_old", "2026-01-01T00:00:00+00:00")]:
        save(root, "research_runs", name, "metadata.json", {
            "version": 2, "run_id": name, "status": "COMPLETE", "as_of": stamp,
            "processed_events": 3, "instruments": [["US", "AAA"]], "quality_counts": {"CALCULATED": 2, "REFERENCE_MISMATCH": 1},
            "research_only": True})
        save(root, "research_runs", name, "summary.json", {"3": {"complete": 2, "average_reference_return": "1.12345678901234567890"}, "99": {"complete": 0}})
    save(root, "research_runs", "a_latest", "instrument_0000.json", {"symbol": "AAA", "candles": [], "results": [{"original_evidence_json": "{}"}]})
    for name, stamp in [("replay_new", "2026-01-04T00:00:00+00:00"), ("replay_old", "2026-01-02T00:00:00+00:00")]:
        save(root, "simulation_runs", name, "metadata.json", {"version": 1, "run_id": name, "status": "COMPLETE", "completed_at": stamp,
            "source": {"run_id": "a_latest", "as_of": "2026-01-03T00:00:00+00:00"}, "status_counts": {"COMPLETED": 1, "PENDING": 1}})
        profiles = {"profile_" + str(i): {"completed_trades": 1, "unresolved_eligible_opportunities": 1, "mean_net_return_percent": None} for i in range(8)}
        save(root, "simulation_runs", name, "summary.json", {"by_profile": profiles, "profiles": {"profile_0": {"validation_label": {"DEVELOPMENT": profiles["profile_0"], "FORWARD_ELIGIBLE": {"completed_trades": 0}}}}})
        rows = [{"symbol": "AAA" if i < 27 else "BBB", "market": "US", "side": "BUY", "profile": "profile_0", "selected": True,
                 "status": "COMPLETED", "validation_label": "DEVELOPMENT", "configuration_hash": "scanner_hash", "simulation_config_hash": "simulation_hash"} for i in range(30)]
        for filename, value in [("outcomes.json", rows), ("matched_comparisons.json", []), ("data_quality_exclusions.json", []),
                                ("configurations.json", []), ("freeze.json", {"version": 1, "freeze_hash": "simulation_freeze"})]:
            save(root, "simulation_runs", name, filename, value)
    save(root, "freezes", "standalone", "freeze.json", {"version": 1, "freeze_hash": "standalone", "frozen_at": "2026-01-02T00:00:00+00:00"})
    return root


def test_empty_workspace(root):
    at = app()
    assert not at.exception
    assert len(at.info) >= 4
    for name in ("Signal performance", "Strategy comparison", "Trade explorer", "Risk intelligence", "Data quality", "Forward validation", "Advanced evidence & exports"):
        section(at, name)


def test_latest_timestamp_and_independent_replays(populated):
    at = app()
    assert at.selectbox(key="research_lab_research_runs").value == "a_latest"
    assert at.selectbox(key="research_lab_simulation_runs").value == "replay_new"
    at.selectbox(key="research_lab_simulation_runs").set_value("replay_old").run()
    assert at.selectbox(key="research_lab_research_runs").value == "a_latest"
    at.selectbox(key="research_lab_research_runs").set_value("z_old").run()
    assert any("Source mismatch" in x.value for x in at.warning)


def test_all_sections_and_modes(populated):
    from autot.application.signal_intelligence_display import SECTIONS
    before = {p.relative_to(populated): p.read_bytes() for p in populated.rglob("*.json")}
    at = app()
    for mode in ("Simple", "Advanced"):
        at.radio(key="research_lab_mode").set_value(mode).run()
        for name in SECTIONS:
            section(at, name)
    assert {p.relative_to(populated): p.read_bytes() for p in populated.rglob("*.json")} == before


def test_overview_never_loads_large_files(populated, monkeypatch):
    original = SignalIntelligenceReader._read
    calls = []
    def tracked(self, path, expected_type, raw=False):
        calls.append(path.name)
        assert path.name in ("metadata.json", "summary.json", "freeze.json")
        return original(self, path, expected_type, raw)
    monkeypatch.setattr(SignalIntelligenceReader, "_read", tracked)
    at = app()
    section(at, "Trade explorer")
    assert "outcomes.json" not in calls


def test_horizons_and_unavailable_values(populated):
    at = section(app(), "Signal performance")
    horizon = next(x for x in at.selectbox if x.label == "Saved horizon (sessions)")
    assert horizon.options == ["3", "99"]
    horizon.set_value("99").run()
    values = at.table[0].value.to_dict("records")
    assert values[0]["Saved value"] == "0"
    assert values[1]["Saved value"] == "Unavailable"


def test_future_profiles_are_not_ranked(populated):
    at = section(app(), "Strategy comparison")
    assert len(at.dataframe[0].value) == 8
    assert at.dataframe[0].value.iloc[0]["Profile"] == "profile_0"
    assert at.dataframe[0].value.iloc[0]["Mean net return (%)"] == "Unavailable"


def test_trade_filters_pagination_and_hashes(populated):
    at = section(app(), "Trade explorer")
    at.checkbox[0].check().run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 25
    at.number_input[0].set_value(2).run()
    assert len(at.dataframe[0].value) == 5
    rows = at.table[0].value.to_dict("records")
    assert {"Measure": "Configuration hash", "Saved value": "scanner_hash"} in rows
    assert {"Measure": "Simulation config hash", "Saved value": "simulation_hash"} in rows
    next(x for x in at.multiselect if x.label == "Symbol").set_value(["BBB"]).run()
    assert not at.exception
    assert len(at.dataframe[0].value) == 3


def test_empty_filter_result(populated):
    path = populated / "simulation_runs/replay_new/outcomes.json"
    rows = json.loads(path.read_text())
    rows[-1]["market"] = "UK"
    path.write_text(json.dumps(rows))
    at = section(app(), "Trade explorer")
    at.checkbox[0].check().run()
    next(x for x in at.multiselect if x.label == "Symbol").set_value(["AAA"]).run()
    next(x for x in at.multiselect if x.label == "Market").set_value(["UK"]).run()
    assert not at.exception
    assert any("No outcomes match" in x.value for x in at.info)


@pytest.mark.parametrize("value", [None, [], "unexpected", {"nested": [None]}])
def test_malformed_nested_summaries(populated, value):
    save(populated, "simulation_runs", "replay_new", "summary.json", {"by_profile": {"broken": value}, "profiles": value})
    at = app()
    for name in ("Strategy comparison", "Risk intelligence", "Forward validation"):
        section(at, name)


@pytest.mark.parametrize("version,status", [(99, "COMPLETE"), (None, "COMPLETE"), (2, "RUNNING"), ([2], "COMPLETE")])
def test_unsupported_and_incomplete_runs(root, version, status):
    save(root, "research_runs", "bad", "metadata.json", {"version": version, "status": status})
    at = app()
    assert not at.exception
    assert any("No completed" in x.value for x in at.warning)
    section(at, "Signal performance")


def test_corrupted_summary(populated):
    (populated / "simulation_runs/replay_new/summary.json").write_text("{broken")
    at = section(app(), "Strategy comparison")
    assert any("Unable to read" in x.value for x in at.warning)


def test_oversized_outcomes(populated, monkeypatch):
    monkeypatch.setattr(SignalIntelligenceReader, "MAX_FILE_BYTES", 4000)
    at = section(app(), "Trade explorer")
    at.checkbox[0].check().run()
    assert not at.exception
    assert any("exceeds read limit" in x.value for x in at.warning)


def test_saved_raw_exports_preserve_numeric_bytes(root):
    path = save(root, "simulation_runs", "run", "summary.json", {})
    content = b'{"number": 1.12345678901234567890123456789, "null": null}\n'
    path.write_bytes(content)
    reader = SignalIntelligenceReader(root)
    assert reader.resource("simulation_runs", "run", "summary.json", raw=True) == content


@pytest.mark.parametrize("category,filename", [("freezes", "outcomes.json"), ("research_runs", "freeze.json"),
                                                  ("simulation_runs", "../summary.json"), ("simulation_runs", "unknown.json")])
def test_resource_allowlist(root, category, filename):
    with pytest.raises(ResearchReadError):
        SignalIntelligenceReader(root).resource(category, "run", filename, raw=True)


def test_added_saved_resources(root):
    reader = SignalIntelligenceReader(root)
    for filename, value in [("assumptions.json", {"entry": "saved"}), ("limitations.json", ["saved"])]:
        save(root, "simulation_runs", "run", filename, value)
        assert reader.resource("simulation_runs", "run", filename) == value


def test_display_has_no_execution_imports():
    import ast
    path = Path(__file__).parents[1] / "autot/application/signal_intelligence_display.py"
    tree = ast.parse(path.read_text())
    modules = [node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
    assert modules == ["autot.application.signal_intelligence_reader"]


def test_decimal_numbers_preserved_in_loaded_evidence(root):
    from decimal import Decimal
    path = save(root, "simulation_runs", "run", "summary.json", {})
    path.write_text('{"number": 1.12345678901234567890123456789}')
    loaded = SignalIntelligenceReader(root).load_summary("simulation_runs", "run")
    assert loaded["number"] == Decimal("1.12345678901234567890123456789")


def test_instrument_exclusions_and_download_widgets(populated):
    at = section(app(), "Signal performance")
    at.checkbox[0].check().run()
    assert not at.exception
    assert at.table[1].value.iloc[0]["Saved value"] == "AAA"
    next(x for x in at.checkbox if x.label == "Prepare original JSON download").check().run()
    assert not at.exception
    assert len(at.get("download_button")) == 1
    section(at, "Data quality")
    next(x for x in at.checkbox if x.label == "Open simulation-profile exclusion evidence").check().run()
    assert not at.exception
    assert any("No saved records" in x.value for x in at.info)


def test_validation_cohorts_kept_separate(populated):
    at = section(app(), "Forward validation")
    cohort = next(x for x in at.selectbox if x.label == "Saved cohort")
    assert cohort.options == ["DEVELOPMENT", "FORWARD_ELIGIBLE"]
    assert at.table[0].value.iloc[2]["Saved value"] == "1"
    cohort.set_value("FORWARD_ELIGIBLE").run()
    assert at.table[0].value.iloc[2]["Saved value"] == "0"
    assert any("not been verified" in x.value for x in at.warning)


def test_missing_source_identity_warns(populated):
    path = populated / "simulation_runs/replay_new/metadata.json"
    meta = json.loads(path.read_text())
    meta["source"] = ["malformed"]
    path.write_text(json.dumps(meta))
    at = app()
    assert not at.exception
    assert any("Source relationship unavailable" in x.value for x in at.warning)
