"""Read-only presentation of saved research. No research engine imports or execution."""
import json
import math

import streamlit as st

from autot.application.signal_intelligence_reader import ResearchReadError, SignalIntelligenceReader

PREFIX = "research_lab_"
UNAVAILABLE = "Unavailable"
SECTIONS = ["Overview", "Signal performance", "Strategy comparison", "Trade explorer",
            "Risk intelligence", "Data quality", "Forward validation", "Advanced evidence & exports"]
HORIZON_FIELDS = {
    "complete": "Completed observations", "directional_accuracy_percent": "Directional accuracy (%)",
    "average_reference_return": "Mean reference return (%)", "average_next_open_return": "Mean next-open return (%)",
    "average_mfe": "Mean favourable excursion / MFE (%)", "average_mae": "Mean adverse excursion / MAE (%)",
    "stop_first_or_only": "Stop-first or stop-only observations", "recovered": "Recovered after stop",
    "target_after_stop": "Target reached after stop", "recovery_rate_percent": "Recovery rate among stopped observations (%)",
}
PROFILE_FIELDS = {
    "candidate_opportunities": "Candidate opportunities", "eligible_opportunities": "Eligible opportunities",
    "completed_trades": "Completed trades", "unresolved_eligible_opportunities": "Unresolved eligible opportunities",
    "entry_rejections": "Entry rejection reasons and counts", "win_rate_percent": "Win rate (%)",
    "mean_net_return_percent": "Mean net return (%)", "median_net_return_percent": "Median net return (%)",
    "equal_notional_profit_factor": "Equal-notional profit factor", "profit_factor_state": "Profit factor availability",
    "mean_net_r_multiple": "Mean net R-multiple", "return_per_eligible_opportunity_percent": "Return per eligible opportunity (%)",
    "actual_stop_percent": "Actual stop-distance distribution (%)", "average_holding_sessions": "Mean holding sessions",
    "exit_reasons": "Exit reasons and counts", "status_counts": "Outcome status counts",
}
RISK_FIELDS = {key: label for key, label in PROFILE_FIELDS.items() if key in (
    "actual_stop_percent", "mean_net_r_multiple", "average_holding_sessions", "exit_reasons")}
RISK_FIELDS.update(extreme_stop_count="Extreme stop count", ambiguous_execution_count="Ambiguous execution count")
TRADE_FIELDS = {key: key.replace("_", " ").capitalize() for key in (
    "symbol", "market", "side", "profile", "selected", "status", "reason", "validation_label",
    "entry_date", "exit_date", "entry_price", "exit_price", "net_return_percent", "net_r_multiple",
    "signal_entry", "signal_stop", "signal_target", "original_entry", "original_stop", "original_target",
    "generated_stop", "generated_target", "market_open", "proposed_fill", "entry_gap_percent",
    "risk_percent", "risk_reward", "extreme_stop_distance", "exit_reason", "ambiguous_session",
    "holding_sessions", "configuration_hash", "simulation_config_hash")}


def mapping(value):
    return value if isinstance(value, dict) else {}


def shown(value):
    if value is None:
        return UNAVAILABLE
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def fields(value, labels):
    value = mapping(value)
    st.table([{"Measure": label, "Saved value": shown(value.get(key))} for key, label in labels.items()])


def read(call):
    try:
        return call()
    except ResearchReadError as error:
        st.warning(str(error))
        return None


def evidence(value, key, depth=0):
    """Bounded tree browser: every field/list element remains reachable."""
    if depth >= 12:
        st.caption("Nested evidence preview limit reached. Download the original JSON for this subtree and all remaining evidence.")
        st.code(json.dumps(value, ensure_ascii=False, default=str)[:12000], language="json")
        return
    if isinstance(value, dict):
        if not value:
            st.info("Empty object.")
            return
        name = st.selectbox("Evidence field", list(value), key=key + "_field")
        evidence(value[name], key + "_" + str(list(value).index(name)), depth + 1)
    elif isinstance(value, list):
        if not value:
            st.info("No saved records.")
            return
        page = st.number_input("Evidence page (25 records)", 1, math.ceil(len(value) / 25), 1,
                               key=key + "_page")
        start = (page - 1) * 25
        st.caption(f"{len(value)} saved records; showing {start + 1}–{min(start + 25, len(value))}.")
        index = st.selectbox("Record index (zero-based)", list(range(start, min(start + 25, len(value)))),
                             key=key + "_record")
        evidence(value[index], key + "_record_" + str(index), depth + 1)
    else:
        # Large strings (including embedded original JSON) remain downloadable in full.
        text = json.dumps(value, ensure_ascii=False, default=str)
        st.code(text[:12000], language="json")
        if len(text) > 12000:
            st.caption("Preview limited to 12,000 characters; download the full saved resource below.")


def resource(reader, category, run_id, filename, key, value=None):
    if value is None:
        value = read(lambda: reader.resource(category, run_id, filename))
    if value is None:
        return
    evidence(value, key)
    if st.checkbox("Prepare original JSON download", key=key + "_prepare"):
        raw = read(lambda: reader.resource(category, run_id, filename, raw=True))
        if raw is not None:
            st.download_button("Download saved JSON", raw, file_name=f"{run_id}_{filename}",
                               mime="application/json", key=key + "_download")
    st.caption("Raw downloads preserve saved bytes and financial precision; null means unavailable, not zero.")


def select_run(reader, category, label):
    rows = read(lambda: reader.list_runs(category)) or []
    if not rows:
        st.info(f"No saved {label.lower()} available.")
        return None
    versions = (1, 2) if category == "research_runs" else (1,)
    suitable = [r for r in rows if r.get("status") == ("SAVED_FREEZE" if category == "freezes" else "COMPLETE")
                and type(r.get("version")) is int and r["version"] in versions]
    if not suitable:
        st.warning(f"No completed, supported {label.lower()}. Select a saved entry to inspect its metadata.")
    ids = [r["directory"] for r in rows]
    selected = st.selectbox(label, ids, index=ids.index(suitable[0]["directory"]) if suitable else 0,
                            key=PREFIX + category)
    row = next(r for r in rows if r["directory"] == selected)
    meta = mapping(row.get("metadata"))
    st.caption(f"{label}: {selected} · Run identity: {shown(meta.get('run_id'))} · "
               f"Schema V{shown(meta.get('version'))} · Status: {shown(row.get('status'))} · "
               f"Data as of: {shown(meta.get('as_of'))} · Completed: {shown(meta.get('completed_at'))} · "
               f"Frozen: {shown(meta.get('frozen_at'))}")
    supported = type(meta.get("version")) is int and meta["version"] in versions
    if not supported:
        st.warning("Unsupported or missing schema version. Interpretation disabled; raw evidence remains available.")
    return {**row, "metadata": meta, "supported": supported,
            "ready": supported and row.get("status") in ("COMPLETE", "SAVED_FREEZE")}


def source_message(historical, simulation):
    if not historical or not simulation:
        return
    source = mapping(simulation["metadata"].get("source"))
    identity = historical["metadata"].get("run_id")
    if not isinstance(identity, str) or not identity or not isinstance(source.get("run_id"), str):
        st.warning("Source relationship unavailable: saved run identities are missing or malformed. Results are separate.")
    elif source["run_id"] != identity:
        st.warning("Source mismatch: this simulation uses a different historical run. Results are separate; do not combine them.")
    elif source.get("as_of") != historical["metadata"].get("as_of"):
        st.warning("Source run identity matches but data as-of timestamps differ. Results are separate.")
    else:
        st.caption("Source run identity and saved as-of timestamp match. Source content hashes have not been re-verified.")


def summary(reader, row):
    if not row or not row["ready"]:
        return {}
    return mapping(read(lambda: reader.load_summary(row["category"], row["directory"])))


def instrument_evidence(reader, historical, key):
    if not historical:
        st.info("Select a historical run for instrument evidence.")
        return
    if st.checkbox("Open instrument evidence: candles, observations, reports and original signals", key=key + "_open"):
        names = read(lambda: reader.list_instruments(historical["directory"])) or []
        if not names:
            st.info("No saved instrument files.")
            return
        filename = st.selectbox("Instrument file", names, key=key + "_instrument")
        instrument = read(lambda: reader.load_instrument(historical["directory"], filename))
        if instrument is not None:
            fields(instrument, {"symbol": "Instrument symbol", "market": "Market", "retrieved_at": "Prices retrieved at"})
        resource(reader, "research_runs", historical["directory"], filename,
                 key + historical["directory"] + filename, value=instrument)


def profile_names(saved):
    return sorted(set(mapping(saved.get("by_profile"))) | set(mapping(saved.get("profiles"))))


def profile_breakdown(saved, key, validation_only=False):
    names = profile_names(saved)
    if not names:
        st.info("No saved profiles.")
        return
    profile = st.selectbox("Research profile", names, key=key + "_profile")
    groups = mapping(mapping(saved.get("profiles")).get(profile))
    choices = ["validation_label"] if validation_only else list(groups)
    if not choices:
        st.info("No saved breakdowns.")
        return
    field = st.selectbox("Breakdown", choices, key=key + "_breakdown")
    cohorts = mapping(groups.get(field))
    if not cohorts:
        st.info("No saved cohort evidence.")
        return
    cohort = st.selectbox("Saved cohort", list(cohorts), key=key + "_" + field)
    fields(cohorts[cohort], PROFILE_FIELDS)
    evidence(cohorts[cohort], key + "_cohort_evidence")


def trade_explorer(reader, simulation, key):
    if not simulation or not simulation["ready"]:
        st.info("Select a completed, supported simulation run.")
        return
    st.caption("Each row is one candidate/profile outcome. Scanner configuration_hash and simulation_config_hash are separate identities.")
    if not st.checkbox("Load detailed outcomes", key=key + "_open"):
        return
    rows = read(lambda: reader.load_outcomes(simulation["directory"]))
    if rows is None:
        return
    valid = [r for r in rows if isinstance(r, dict)]
    if len(valid) != len(rows):
        st.warning("Some saved outcomes are not objects. They remain accessible in Advanced evidence & exports.")
    filtered = valid
    for field, label in (("symbol", "Symbol"), ("market", "Market"), ("side", "BUY or SELL"),
                         ("profile", "Research profile"), ("selected", "Selected status"),
                         ("status", "Outcome status"), ("validation_label", "Validation label")):
        options = sorted({shown(r.get(field)) for r in valid})
        values = st.multiselect(label, options, key=key + "_filter_" + field)
        if values:
            filtered = [r for r in filtered if shown(r.get(field)) in values]
    st.caption(f"{len(filtered)} matching outcomes of {len(rows)} saved records. Replays are never pooled.")
    if not filtered:
        st.info("No outcomes match these filters.")
        return
    page = st.number_input("Trade page (25 outcomes)", 1, math.ceil(len(filtered) / 25), 1,
                           key=key + "_page_" + str(len(filtered)))
    start = (page - 1) * 25
    subset = filtered[start:start + 25]
    st.dataframe([{field: shown(r.get(field)) for field in (
        "symbol", "market", "side", "profile", "status", "validation_label", "net_return_percent")}
        for r in subset], hide_index=True)
    index = st.selectbox("Outcome on this page", list(range(len(subset))), key=key + "_trade_" + str(page))
    row = subset[index]
    fields(row, TRADE_FIELDS)
    st.caption("Stop-gap evidence: compare saved original stop, exit price and exit reason. No new loss estimate is calculated.")
    if st.checkbox("Show raw outcome JSON", key=key + "_raw_outcome"):
        raw_preview = json.dumps(row, ensure_ascii=False, indent=2, default=str)
        st.code(raw_preview[:12000], language="json")
        st.caption("Preview limited to 12,000 characters; decimal numbers are represented as exact strings. Original bytes are available in the complete outcomes download.")
    evidence(row, key + "_raw_" + str(start + index))
    if st.checkbox("Prepare complete outcomes JSON download", key=key + "_export"):
        raw = read(lambda: reader.resource("simulation_runs", simulation["directory"], "outcomes.json", raw=True))
        if raw is not None:
            st.download_button("Download all saved outcomes (unfiltered)", raw,
                               file_name=simulation["directory"] + "_outcomes.json", mime="application/json",
                               key=key + "_download")


def render_signal_intelligence(reader=None):
    """Render saved evidence only; importing this module does not initialize research."""
    reader = reader if reader is not None else SignalIntelligenceReader()
    st.header("Research Laboratory")
    st.info("Research only. These saved observations do not establish profitability or trading readiness. "
            "Completed-only returns omit unresolved outcomes and are not a portfolio return.")
    mode = st.radio("Presentation", ["Simple", "Advanced"], horizontal=True, key=PREFIX + "mode")
    historical = select_run(reader, "research_runs", "Historical research run")
    simulation = select_run(reader, "simulation_runs", "Simulation run")
    freeze = select_run(reader, "freezes", "Standalone configuration freeze")
    source_message(historical, simulation)
    section = st.radio("Research section", SECTIONS, key=PREFIX + "section")
    # Scope detail widget state to selected runs, avoiding stale selections across replays.
    key = PREFIX + "_".join(r["directory"] if r else "none" for r in (historical, simulation, freeze))
    hmeta = historical["metadata"] if historical and historical["ready"] else {}
    smeta = simulation["metadata"] if simulation and simulation["ready"] else {}

    if section == "Overview":
        quality = mapping(hmeta.get("quality_counts"))
        count, calculated = hmeta.get("processed_events"), quality.get("CALCULATED")
        instruments = hmeta.get("instruments")
        coverage = f"{calculated} of {count}" if isinstance(count, int) and isinstance(calculated, int) else None
        saved = summary(reader, simulation)
        fields({"candidates": count, "instruments": len(instruments) if isinstance(instruments, list) else None,
                "coverage": coverage, "profiles": len(profile_names(saved)) if saved else None,
                "quality": quality or None, "outcomes": smeta.get("status_counts"),
                "profile_events": smeta.get("simulated_profile_events"),
                "historical_research_only": hmeta.get("research_only"), "simulation_research_only": smeta.get("research_only")},
               {"candidates": "Original historical candidates", "instruments": "Instruments", "coverage": "Calculated observations / original candidates",
                "profiles": "Research profiles", "quality": "Historical quality counts", "profile_events": "Simulation profile-event outcomes",
                "outcomes": "Completed and unresolved outcome statuses", "historical_research_only": "Historical research-only flag",
                "simulation_research_only": "Simulation research-only flag"})
        st.write("One original candidate can appear under several profiles. Profile-event outcomes are not additional independent candidates. "
                 "PENDING, INSUFFICIENT_OBSERVATIONS and eligible INVALID outcomes remain unresolved; entry rejections are separate.")
        if saved:
            st.caption("Per-profile counts: these overlapping samples must not be summed as independent candidates.")
            st.dataframe([{"Profile": name,
                           "Completed": shown(mapping(mapping(saved.get("by_profile")).get(name)).get("completed_trades")),
                           "Unresolved eligible": shown(mapping(mapping(saved.get("by_profile")).get(name)).get("unresolved_eligible_opportunities")),
                           "Saved validation labels": ", ".join(mapping(mapping(mapping(saved.get("profiles")).get(name)).get("validation_label"))) or UNAVAILABLE}
                          for name in profile_names(saved)], hide_index=True)
        st.write("Forward-validation status: saved labels only; not independently verified. Historical observations remain development research. "
                 "Inspect Forward validation for separate label cohorts and freeze metadata.")
    elif section == "Signal performance":
        st.write("Directional analysis asks how price moved after a signal. Execution simulation models entry, stops, targets and costs. "
                 "MFE/MAE describe favourable/adverse price excursions. Recovery after a stop does not undo a simulated stop loss.")
        saved = summary(reader, historical)
        if saved:
            horizon = st.selectbox("Saved horizon (sessions)", list(saved), key=key + "_horizon")
            fields(saved[horizon], HORIZON_FIELDS)
            if mode == "Advanced":
                evidence(saved[horizon], key + "_horizon_evidence")
        else:
            st.info("No readable historical summary.")
        instrument_evidence(reader, historical, key)
    elif section == "Strategy comparison":
        saved = summary(reader, simulation)
        names = profile_names(saved)
        st.write("Profiles are shown by name, without a performance ranking. Returns and win rates describe completed trades. "
                 "Compare sample sizes and unresolved opportunities before interpreting differences. Null values are unavailable, never zero.")
        if names:
            measures = PROFILE_FIELDS if mode == "Advanced" else {k: PROFILE_FIELDS[k] for k in (
                "candidate_opportunities", "eligible_opportunities", "completed_trades", "unresolved_eligible_opportunities",
                "win_rate_percent", "mean_net_return_percent", "return_per_eligible_opportunity_percent")}
            st.dataframe([{"Profile": name, **{label: shown(mapping(mapping(saved.get("by_profile")).get(name)).get(field))
                                               for field, label in measures.items()}} for name in names], hide_index=True)
            if mode == "Advanced" or st.checkbox("Open profile details and breakdowns", key=key + "_profile_details"):
                profile = st.selectbox("Profile details", names, key=key + "_detail_profile")
                fields(mapping(saved.get("by_profile")).get(profile), PROFILE_FIELDS)
                profile_breakdown(saved, key)
        else:
            st.info("No saved simulation summary profiles.")
        if simulation and st.checkbox("Open matched-event comparisons", key=key + "_matched"):
            st.write("Shared candidates, matched completed pairs and unmatched/unresolved counts are reported separately. "
                     "Completed pairs can be a biased subset.")
            resource(reader, "simulation_runs", simulation["directory"], "matched_comparisons.json", key + "_comparisons")
    elif section == "Trade explorer":
        trade_explorer(reader, simulation, key)
    elif section == "Risk intelligence":
        saved = summary(reader, simulation)
        names = profile_names(saved)
        st.write("Stop distances measure proposed fill-to-stop risk. Extreme thresholds come from saved configurations. "
                 "Daily candles can leave execution order ambiguous. R-multiples express returns relative to initial risk.")
        if names:
            profile = st.selectbox("Risk profile", names, key=key + "_risk_profile")
            fields(mapping(saved.get("by_profile")).get(profile), RISK_FIELDS)
        trade_explorer(reader, simulation, key + "_risk")
        st.caption("Historical reports contain stop recovery and post-stop target evidence.")
        instrument_evidence(reader, historical, key + "_risk_instrument")
    elif section == "Data quality":
        fields(hmeta, {"quality_counts": "Historical calculation and failure counts",
                       "diagnostic_counts": "Compatibility diagnostic counts", "price_basis": "Saved price basis",
                       "provider_configuration": "Saved provider configuration"})
        st.write("Calculated observations, reference mismatches, missing prices and invalid candles are different outcomes. "
                 "Simulation-profile exclusions are separate from historical quality failures. "
                 "Exact reference matching does not verify full price-basis or point-in-time adjustment compatibility.")
        instrument_evidence(reader, historical, key + "_quality")
        if simulation and st.checkbox("Open simulation-profile exclusion evidence", key=key + "_exclusions"):
            resource(reader, "simulation_runs", simulation["directory"], "data_quality_exclusions.json", key + "_excluded")
    elif section == "Forward validation":
        st.warning("Freeze integrity has not been verified by this dashboard. Loading JSON is not integrity verification. "
                   "A saved FORWARD_ELIGIBLE label is not certification of out-of-sample validity. No freezes are created here.")
        profile_breakdown(summary(reader, simulation), key + "_validation", validation_only=True)
        if simulation:
            if st.checkbox("Open saved simulation configurations", key=key + "_configs"):
                resource(reader, "simulation_runs", simulation["directory"], "configurations.json", key + "_config_data")
            if st.checkbox("Open simulation freeze", key=key + "_sim_freeze"):
                resource(reader, "simulation_runs", simulation["directory"], "freeze.json", key + "_sim_freeze_data")
        if freeze:
            resource(reader, "freezes", freeze["directory"], "freeze.json", key + "_freeze_data")
    else:
        st.write("Inspect every saved JSON field and download original bytes. Large resources are loaded only after explicit selection. "
                 "CSV companions contain projections of the JSON evidence; original JSON exports retain full evidence.")
        available = {r["category"]: r for r in (historical, simulation, freeze) if r}
        if not available:
            st.info("No saved evidence available.")
            return
        category = st.selectbox("Evidence source", list(available), key=key + "_source")
        row = available[category]
        filenames = {"research_runs": ["metadata.json", "summary.json"],
                     "simulation_runs": list(reader.FILE_TYPES), "freezes": ["freeze.json"]}[category]
        if category == "research_runs":
            filenames += read(lambda: reader.list_instruments(row["directory"])) or []
        filename = st.selectbox("Saved resource", filenames, key=key + "_resource_" + category)
        if st.checkbox("Open selected evidence", key=key + category + filename + "_open"):
            resource(reader, category, row["directory"], filename, key + category + filename)
