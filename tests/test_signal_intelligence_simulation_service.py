"""Offline research regressions: timing, censored outcomes, persistence and freezes."""
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

import pytest

from autot.paper_trade.sessions import SessionCalendar
from autot.signal_intelligence.calculations import DailyCandle
from autot.signal_intelligence.execution_simulator import simulate_trade
from autot.signal_intelligence.research_atr import arithmetic_atr14
from autot.signal_intelligence.simulation_profiles import SimulationConfig, canonical_hash, profiles_v1
from autot.signal_intelligence.simulation_service import (
    entry_schedule, evaluate, freeze_configurations, load_source, parse_candles,
    read_freeze, run_simulations, validation_label,
)
from autot.signal_intelligence.simulation_statistics import matched_comparisons, summarize

CALENDAR = SessionCalendar()
ENTRY = date(2026, 11, 16)
AS_OF = '2026-12-01T22:00:00+00:00'


def bar(day, opening=100, high=101, low=99, close=100):
    return DailyCandle(day, opening, high, low, close)


def event(**changes):
    return {"candidate_event_id": "candidate-1", "observation_id": "observation-1",
            "symbol": "AAPL", "market": "US", "side": "BUY", "selected": 0,
            "scan_run_id": "scan-1", "configuration_hash": "scanner-1",
            "signal_time": "2026-11-13T21:00:00+00:00", "observed_at": "2026-11-13T21:01:00+00:00",
            "scan_completed_at": "2026-11-13T21:02:00+00:00", "entry": "100",
            "stop": "98", "target": "104", "status": "CALCULATED", "accepted": True, **changes}


def instrument(bars, events=None, invalid=None):
    return {"market": "US", "symbol": "AAPL", "results": events or [event()],
            "candles": [{"date": b.session.isoformat(), **{k: str(getattr(b, k)) for k in ("open", "high", "low", "close")}} for b in bars],
            "invalid_candles": invalid or []}


def config(**changes):
    return replace(profiles_v1()[0], **changes)


def outcome(bars, cfg=None, ev=None, as_of=AS_OF, invalid=None):
    return evaluate(ev or event(), instrument(bars, invalid=invalid), cfg or config(), as_of, CALENDAR)


def history():
    days = []
    day = ENTRY
    for _ in range(15):
        day = CALENDAR.previous_session("US", day)
        days.append(day)
    return [bar(d) for d in reversed(days)]


def source(tmp_path, bars=None):
    root = tmp_path / "source"
    root.mkdir()
    (root / "metadata.json").write_text(json.dumps({"version": 2, "run_id": "source-1", "status": "COMPLETE",
                                                   "as_of": AS_OF, "processed_events": 1}))
    (root / "instrument_0000.json").write_text(json.dumps(instrument(bars or [bar(ENTRY, high=105)])))
    return root


def test_seven_versioned_profiles_and_hashes():
    profiles = profiles_v1()
    assert len(profiles) == len({c.config_hash for c in profiles}) == 7
    assert all(c.cost_bps == 10 and c.slippage_bps == 5 and c.holding_sessions == 10 for c in profiles)
    assert replace(profiles[0], cost_bps="10.00").config_hash == profiles[0].config_hash
    assert replace(profiles[0], cost_bps="11").config_hash != profiles[0].config_hash
    assert all(c.maximum_stop_percent is None for c in profiles)


@pytest.mark.parametrize("changes", [dict(side="HOLD"), dict(delay_sessions=True), dict(delay_sessions=3),
    dict(holding_sessions=0), dict(holding_sessions=253), dict(cost_bps="NaN"), dict(slippage_bps=10000),
    dict(selected=1), dict(mode="ATR"), dict(atr_method="WILDER"), dict(maximum_stop_percent=-1),
    dict(cost_bps=True), dict(version=2)])
def test_invalid_configs(changes):
    with pytest.raises(ValueError):
        config(**changes)


def test_early_exit_with_short_horizon_evidence():
    result = outcome([bar(ENTRY, high=105)])
    assert result["status"] == "COMPLETED"
    assert result["holding_sessions"] == 1


def test_incomplete_is_not_zero_return():
    result = outcome([bar(ENTRY)], as_of="2026-11-16T22:00:00+00:00")
    assert result["status"] == "INSUFFICIENT_OBSERVATIONS"
    assert "net_return_percent" not in result
    summary = summarize([result])
    assert summary["completed_trades"] == 0
    assert summary["return_per_eligible_opportunity_percent"] is None


def test_pending_entry_and_uncompleted_bar_ignored():
    result = outcome([bar(ENTRY, high=105)], as_of="2026-11-16T18:00:00+00:00")
    assert result["status"] == "PENDING"
    assert "net_return_percent" not in result


def test_no_skipping_missing_holding_session():
    result = outcome([bar(ENTRY), bar(date(2026, 11, 18), high=105)])
    assert result["status"] == "INVALID"
    assert result["reason"] == "MISSING_OR_INVALID_HOLDING_SESSION"
    assert "net_return_percent" not in result


def test_invalid_after_exit_does_not_censor_observed_exit():
    result = outcome([bar(ENTRY, high=105)], invalid=[{"date": "2026-11-17", "reason": "bad"}])
    assert result["status"] == "COMPLETED"


def test_missing_entry_is_invalid():
    assert outcome([bar(date(2026, 11, 17))])["reason"] == "ENTRY_PRICE_MISSING_OR_INVALID"


def test_duplicate_candle_is_quarantined():
    bars, invalid = parse_candles(instrument([bar(ENTRY), bar(ENTRY)]))
    assert not bars
    assert invalid[0]["reason"] == "DUPLICATE_SESSION"


def test_bad_ohlc_is_quarantined():
    data = instrument([bar(ENTRY)])
    data["candles"][0]["low"] = "999"
    bars, invalid = parse_candles(data)
    assert not bars and invalid


def test_delay_is_sessions_and_availability_uses_scan_completion():
    assert entry_schedule(event(), config(delay_sessions=2), CALENDAR)[0] == date(2026, 11, 18)
    late = event(observed_at="2026-11-16T15:00:00+00:00", scan_completed_at="2026-11-16T15:01:00+00:00")
    assert entry_schedule(late, config(), CALENDAR)[0] == date(2026, 11, 17)
    at_open = event(scan_completed_at="2026-11-16T14:30:00+00:00")
    assert entry_schedule(at_open, config(), CALENDAR)[0] == date(2026, 11, 17)


def test_delay_crosses_exchange_holiday():
    e = event(signal_time="2026-11-25T21:00:00+00:00", observed_at="2026-11-25T21:01:00+00:00",
              scan_completed_at="2026-11-25T21:02:00+00:00")
    assert entry_schedule(e, config(delay_sessions=1), CALENDAR)[0] == date(2026, 11, 30)


@pytest.mark.parametrize("changes", [dict(observed_at="2026-11-13T20:00:00+00:00"),
    dict(signal_time="2026-11-13T20:00:00+00:00"), dict(scan_completed_at="2026-11-13T21:02:00")])
def test_bad_timestamps_fail_closed(changes):
    assert outcome([bar(ENTRY)], ev=event(**changes))["status"] == "INVALID"


def test_reference_mismatch_excluded_even_for_generated_levels():
    cfg = replace(profiles_v1()[1], delay_sessions=0)
    result = outcome([bar(ENTRY, high=110)], cfg, event(status="REFERENCE_MISMATCH", accepted=False))
    assert result["status"] == "INVALID" and not result["eligible"]


def test_atr_matches_explicit_true_ranges_and_excludes_entry_and_future():
    bars = history()
    bars[-1] = bar(bars[-1].session, opening=110, high=112, low=109, close=110)
    result = arithmetic_atr14("US", ENTRY, bars + [bar(ENTRY, 100, 999, 1, 100)], [], CALENDAR)
    assert result["atr"] == Decimal(38) / 14  # 13 * 2 + max(3, 12, 9)
    assert len(result["atr_true_ranges"]) == 14
    assert max(result["atr_history_dates"]) < ENTRY


@pytest.mark.parametrize("bad", ["missing", "invalid", "nonconsecutive"])
def test_atr_requires_exact_fifteen_prior_sessions(bad):
    bars = history()
    invalid = []
    if bad == "missing":
        bars.pop(5)
    elif bad == "invalid":
        invalid = [{"date": bars[5].session, "reason": "bad"}]
    else:
        bars.pop(0)
        bars.insert(0, bar(CALENDAR.previous_session("US", bars[0].session - timedelta(days=7))))
    with pytest.raises(ValueError, match="15_CONSECUTIVE"):
        arithmetic_atr14("US", ENTRY, bars, invalid, CALENDAR)


@pytest.mark.parametrize("side", ["BUY", "SELL"])
def test_open_and_fill_anchored_distances_differ(side):
    cfg = SimulationConfig("fixed", side, mode="FIXED_PERCENT", level_anchor="MARKET_OPEN",
                           stop_distance=3, target_distance=6, holding_sessions=1)
    e = event(side=side)
    open_result = outcome([bar(ENTRY)], cfg, e)
    fill_result = outcome([bar(ENTRY)], replace(cfg, level_anchor="FILL"), e)
    assert fill_result["risk_percent"] == 3
    assert open_result["risk_percent"] != 3
    assert open_result["generated_stop"] != fill_result["generated_stop"]


def test_atr_distances_recorded_without_clamp_and_optional_rejection():
    bars = [bar(b.session, 100, 110, 90, 100) for b in history()] + [bar(ENTRY)]
    cfg = replace(profiles_v1()[2], delay_sessions=0, holding_sessions=1)
    result = outcome(bars, cfg)
    assert result["status"] == "COMPLETED"
    assert result["generated_stop"] == 70 and result["extreme_stop_distance"]
    rejected = outcome(bars, replace(cfg, maximum_stop_percent=10))
    assert rejected["status"] == "ENTRY_REJECTED"
    assert rejected["reason"] == "MAXIMUM_STOP_DISTANCE"
    assert rejected["generated_stop"] == 70


def test_entry_slippage_cannot_cross_target():
    result = simulate_trade("BUY", 100, 98, "100.01", [bar(ENTRY)], horizon=10, slippage_bps=5)
    assert result["reason"] == "FILL_OUTSIDE_TRADE_LEVELS"


def test_rr_filter_uses_fill_without_rounding():
    result = outcome([bar(ENTRY)], config(minimum_risk_reward=2))
    assert result["status"] == "ENTRY_REJECTED"
    assert result["risk_reward"] < 2


def test_sell_gap_costs_and_slippage():
    result = simulate_trade("SELL", 100, 102, 96, [bar(ENTRY), bar(date(2026, 11, 17), 105, 106, 104, 105)],
                            horizon=10, cost_bps=10, slippage_bps=5)
    assert result["exit_reason"] == "STOP_GAP"
    assert result["entry_price"] == Decimal("99.95")
    assert result["exit_price"] == Decimal("105.0525")
    expected = (Decimal("99.95") - Decimal("105.0525") - Decimal("205.0025") * Decimal(".001")) / Decimal("99.95") * 100
    assert abs(result["net_return_percent"] - expected) < Decimal("1e-24")


def test_statistics_denominators_profit_factor_and_repeated_exposure():
    win = outcome([bar(ENTRY, high=105)])
    loss = outcome([bar(ENTRY, low=97)], ev=event(candidate_event_id="candidate-2"))
    rejected = outcome([bar(ENTRY)], config(minimum_risk_reward=3), event(candidate_event_id="candidate-3"))
    summary = summarize([win, loss, rejected])
    total = win["net_return_percent"] + loss["net_return_percent"]
    assert summary["eligible_opportunities"] == 3
    assert summary["completed_trades"] == 2
    assert summary["mean_net_return_percent"] == total / 2
    assert summary["return_per_eligible_opportunity_percent"] == total / 3
    assert summary["equal_notional_profit_factor"] == win["net_return_percent"] / -loss["net_return_percent"]
    assert summary["win_rate_percent"] == 50
    assert summary["unique_instruments"] == summary["repeated_instruments"] == 1
    assert summary["largest_date_cohort_share"] == 1


def test_matched_comparisons_use_same_event_ids():
    first = outcome([bar(ENTRY, high=105)])
    second = outcome([bar(ENTRY, high=105)], config(name="other", cost_bps=0))
    extra = outcome([bar(ENTRY, high=105)], ev=event(candidate_event_id="extra"))
    comparison = matched_comparisons([first, second, extra])[0]
    assert comparison["matched_completed"] == comparison["shared_candidates"] == 1
    assert comparison["candidate_event_ids"] == ["candidate-1"]


def test_persistent_exports_are_reproducible_and_preserve_source(tmp_path):
    src = source(tmp_path)
    original = load_source(src)[2]
    a = run_simulations(src, tmp_path / "runs")
    b = run_simulations(src, tmp_path / "runs")
    assert a != b
    for name in ("outcomes.json", "outcomes.csv", "summary.json", "matched_comparisons.json", "configurations.json"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    assert load_source(src)[2] == original
    meta = json.loads((a / "metadata.json").read_text())
    assert meta["status"] == "COMPLETE" and meta["source_events"] == 1
    rows = json.loads((a / "outcomes.json").read_text())
    assert len(rows) == 4 and all(r["validation_label"] == "RETROSPECTIVE" for r in rows)
    with pytest.raises(ValueError, match="separate"):
        run_simulations(src, src / "nested")


def test_selected_filter_and_market_breakdowns(tmp_path):
    src = source(tmp_path)
    result = run_simulations(src, tmp_path / "runs", [config(selected=False)])
    summary = json.loads((result / "summary.json").read_text())
    assert summary["profiles"][config().name]["market"]["US"]["completed_trades"] == 1
    result = run_simulations(src, tmp_path / "runs", [config(selected=True)])
    assert json.loads((result / "outcomes.json").read_text()) == []


def test_duplicate_source_events_rejected(tmp_path):
    src = source(tmp_path)
    p = src / "instrument_0000.json"
    data = json.loads(p.read_text())
    data["results"] *= 2
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="duplicate"):
        load_source(src)


def test_freeze_preserves_development_identity_and_prevents_config_changes(tmp_path):
    src = source(tmp_path)
    path = freeze_configurations(tmp_path / "freeze", [src])
    frozen = read_freeze(path, profiles_v1())
    assert validation_label(event(), load_source(src)[2], frozen) == "DEVELOPMENT"
    assert utc_timestamp(frozen["frozen_at"]) <= datetime.now(timezone.utc)
    with pytest.raises(ValueError, match="differ"):
        read_freeze(path, [config(cost_bps=0)])
    with pytest.raises(FileExistsError):
        freeze_configurations(tmp_path / "freeze", [src])
    frozen["frozen_at"] = "2000-01-01T00:00:00+00:00"
    path.write_text(json.dumps(frozen))
    with pytest.raises(ValueError, match="integrity"):
        read_freeze(path, profiles_v1())


def utc_timestamp(value):
    return datetime.fromisoformat(value)


def test_retrospective_observations_cannot_be_labelled_forward(tmp_path):
    src = source(tmp_path)
    frozen = read_freeze(freeze_configurations(tmp_path / "freeze", [src]), profiles_v1())
    identity = {"run_id": "new", "as_of": "2099-01-01T00:00:00+00:00"}
    assert validation_label(event(candidate_event_id="new"), identity, frozen) == "RETROSPECTIVE"
    later = (utc_timestamp(frozen["frozen_at"]) + timedelta(days=2)).isoformat()
    future = event(candidate_event_id="new", signal_time=later, observed_at=later, scan_completed_at=later)
    assert validation_label(future, identity, frozen) == "FORWARD_ELIGIBLE"
    future["signal_time"] = event()["signal_time"]
    assert validation_label(future, identity, frozen) == "RETROSPECTIVE"


def test_availability_after_source_cutoff_is_invalid():
    result = outcome([bar(ENTRY)], as_of="2026-11-13T21:01:30+00:00")
    assert result["reason"] == "SIGNAL_AVAILABILITY_AFTER_SOURCE_CUTOFF"


def test_nonpositive_generated_levels_are_rejected_and_risk_recorded():
    cfg = replace(profiles_v1()[1], delay_sessions=0, stop_distance="150")
    result = outcome([bar(ENTRY)], cfg)
    assert result["reason"] == "NONPOSITIVE_OR_ZERO_DISTANCE_LEVEL"
    assert result["generated_stop"] == -50
    assert result["risk_percent"] > 100 and result["extreme_stop_distance"]


def test_run_is_offline_and_decimal_context_independent(tmp_path, monkeypatch):
    import socket
    from decimal import localcontext, ROUND_DOWN

    def deny_network(*args, **kwargs):
        raise AssertionError("Offline replay attempted network access")

    monkeypatch.setattr(socket.socket, "connect", deny_network)
    monkeypatch.setattr(socket, "create_connection", deny_network)
    src = source(tmp_path)
    first = run_simulations(src, tmp_path / "runs")
    with localcontext() as context:
        context.prec = 6
        context.rounding = ROUND_DOWN
        second = run_simulations(src, tmp_path / "runs")
    for name in ("configurations.json", "outcomes.json", "summary.json"):
        assert (first / name).read_bytes() == (second / name).read_bytes()


def test_zero_opportunity_profile_has_explicit_summary(tmp_path):
    src = source(tmp_path)
    output = run_simulations(src, tmp_path / "runs", [config(selected=True)])
    summary = json.loads((output / "summary.json").read_text())["by_profile"][config().name]
    assert summary["eligible_opportunities"] == summary["completed_trades"] == 0
    assert summary["mean_net_return_percent"] is None


def test_invalid_timestamp_cohort_is_persisted_alongside_valid_cohort(tmp_path):
    src = source(tmp_path)
    p = src / "instrument_0000.json"
    data = json.loads(p.read_text())
    data["results"].append(event(candidate_event_id="bad", scan_completed_at="invalid"))
    p.write_text(json.dumps(data))
    p = src / "metadata.json"
    meta = json.loads(p.read_text())
    meta["processed_events"] = 2
    p.write_text(json.dumps(meta))
    output = run_simulations(src, tmp_path / "runs", [config()])
    summary = json.loads((output / "summary.json").read_text())["by_profile"][config().name]
    assert summary["status_counts"] == {"COMPLETED": 1, "INVALID": 1}


def test_changed_engine_cannot_reuse_freeze(tmp_path, monkeypatch):
    from autot.signal_intelligence import simulation_service
    src = source(tmp_path)
    path = freeze_configurations(tmp_path / "freeze", [src])
    monkeypatch.setattr(simulation_service, "engine_identity", lambda: {"version": "changed"})
    with pytest.raises(ValueError, match="engine differs"):
        read_freeze(path, profiles_v1())


def test_frozen_replay_labels_development_and_preserves_freeze(tmp_path):
    src = source(tmp_path)
    freeze = freeze_configurations(tmp_path / "freeze", [src])
    output = run_simulations(src, tmp_path / "runs", freeze_path=freeze)
    assert all(r["validation_label"] == "DEVELOPMENT" for r in json.loads((output / "outcomes.json").read_text()))
    assert (output / "freeze.json").read_bytes() == freeze.read_bytes()


@pytest.mark.parametrize("configs", [[], [config(), config()]])
def test_empty_or_duplicate_profile_set_is_rejected(tmp_path, configs):
    with pytest.raises(ValueError, match="unique profile"):
        run_simulations(source(tmp_path), tmp_path / "runs", configs)
