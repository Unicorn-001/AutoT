"""Offline, persistent research simulations over immutable historical run files."""
import argparse
import csv
import hashlib
import json
import platform
import uuid
from collections import Counter
from datetime import date, datetime, timezone
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from autot.paper_trade.sessions import MARKETS, SessionCalendar, utc
from autot.signal_intelligence.calculations import DailyCandle, price
from autot.signal_intelligence.execution_simulator import simulate_trade
from autot.signal_intelligence.research_atr import arithmetic_atr14
from autot.signal_intelligence.session_validation import consecutive_candles
from autot.signal_intelligence.simulation_profiles import SimulationConfig, canonical_hash, profiles_v1
from autot.signal_intelligence.simulation_statistics import breakdown, matched_comparisons, summarize

VERSION = 1
ASSUMPTIONS = {
    "research_only": True,
    "entry": "First exchange open strictly after scan completion, plus configured session delay.",
    "levels": "Original levels remain fixed; generated levels explicitly anchor to MARKET_OPEN or FILL.",
    "atr": "SMA of 14 true ranges from 15 consecutive completed pre-entry sessions; never Wilder.",
    "costs": "Fees on entry and exit notionals; adverse slippage on entry, stops and time exits; targets are limit fills.",
    "ambiguity": "Daily stop/target double touch uses stop-first. Stop gaps fill at adverse-slipped open; target gaps at limit.",
    "holding": "Entry session counts as session one; exit at final session close unless stop/target exits earlier.",
    "eligible_denominator": "Compatible candidates matching side/selection with valid timestamps and usable entry/ATR inputs; includes entry rejections and unresolved post-entry observations.",
    "opportunity_return": "Sum of completed net percentage returns / eligible opportunities, only when all eligible outcomes resolve. Rejections have no trade. Unresolved trades never receive zero returns.",
    "statistics": "Equal initial notional per independent hypothetical trade; percentages, no compounding or portfolio capital constraints.",
    "extreme_stop": "Configured diagnostic threshold (V1: 10 percent); no automatic rejection or stop clamping.",
    "risk_distribution": "Absolute fill-to-stop distance / proposed entry fill; includes rejected proposals where geometry permits measurement. No rounding to ticks.",
}
LIMITATIONS = [
    "Observations share date cohorts, instruments and overlapping holding periods; they are not statistically independent.",
    "Matched completed-only comparisons may have outcome-dependent censoring; shared and excluded counts are reported.",
    "Current adjusted prices can reflect later corporate actions. Reference equality alone does not prove point-in-time adjustment compatibility.",
    "Daily bars cannot establish intraday order, executable liquidity, spread, tick sizes or actual fills.",
    "No borrow availability, borrow fees, financing, taxes, FX conversion, dividends or market impact model.",
    "No portfolio allocation, ranking, production decision changes, execution or scheduling.",
    "Forward eligibility is a timestamp/identity gate, not certification of out-of-sample validity; freezes need external archival for tamper evidence.",
]


def write_json(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True, default=str, allow_nan=False) + "\n")
    temporary.replace(path)


def write_csv(path, rows):
    keys = sorted({key for row in rows for key in row})
    with path.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v, default=str, sort_keys=True) if isinstance(v, (dict, list, tuple)) else v
                             for k, v in row.items()})


def load_source(directory):
    directory = Path(directory).resolve()
    paths = [directory / "metadata.json", *sorted(directory.glob("instrument_*.json"))]
    raw = {path.name: path.read_bytes() for path in paths}
    metadata = json.loads(raw["metadata.json"])
    if metadata.get("version") != 2 or metadata.get("status") != "COMPLETE":
        raise ValueError("A completed V2 historical research run is required")
    instruments = [json.loads(raw[p.name]) for p in paths[1:]]
    ids = [e["candidate_event_id"] for i in instruments for e in i["results"]]
    if any(not key for key in ids) or len(ids) != len(set(ids)):
        raise ValueError("Missing or duplicate candidate event identity")
    if len(ids) != metadata["processed_events"]:
        raise ValueError("Source event count differs from manifest")
    hashes = {name: hashlib.sha256(content).hexdigest() for name, content in raw.items()}
    return metadata, instruments, {"run_id": metadata["run_id"], "content_hash": canonical_hash(hashes),
                                   "file_hashes": hashes, "as_of": metadata["as_of"]}


def parse_candles(instrument):
    bars, invalid, seen = {}, {}, set()
    for row in instrument.get("invalid_candles", []):
        day = date.fromisoformat(row["date"])
        invalid[day] = {**row, "date": day}
    for row in instrument.get("candles", []):
        day = date.fromisoformat(row["date"])
        if day in seen:
            bars.pop(day, None)
            invalid[day] = {"date": day, "reason": "DUPLICATE_SESSION"}
            continue
        seen.add(day)
        try:
            bars[day] = DailyCandle(day, **{key: row[key] for key in ("open", "high", "low", "close")})
        except (ValueError, TypeError, KeyError) as error:
            invalid[day] = {"date": day, "reason": str(error)}
    return tuple(bars[key] for key in sorted(bars) if key not in invalid), tuple(invalid.values())


def entry_schedule(event, config, calendar):
    market = event["market"]
    calendar.validate_instrument(market, event["symbol"])
    signal, observed, available = (utc(event[key]) for key in ("signal_time", "observed_at", "scan_completed_at"))
    if not signal <= observed <= available:
        raise ValueError("INVALID_TIMESTAMP_SEQUENCE")
    signal_day = signal.astimezone(ZoneInfo(MARKETS[market][1])).date()
    if calendar.signal_close(market, signal_day) != signal:
        raise ValueError("SIGNAL_NOT_COMPLETED_DAILY_CLOSE")
    opening = calendar.next_open(market, available)
    for _ in range(config.delay_sessions):
        opening = calendar.next_open(market, opening)
    schedule = []
    for index in range(config.holding_sessions):
        day = opening.astimezone(ZoneInfo(MARKETS[market][1])).date()
        schedule.append(day)
        if index + 1 < config.holding_sessions:
            opening = calendar.next_open(market, opening)
    return schedule


def evaluate(event, instrument, config, as_of, calendar):
    result = {key: event.get(key) for key in ("candidate_event_id", "observation_id", "symbol", "market", "side",
              "scan_run_id", "configuration_hash", "signal_time", "observed_at", "scan_completed_at", "selected",
              "price_basis", "compatibility", "data_quality_classification", "reference_difference_percent")}
    result.update(profile=config.name, simulation_config_hash=config.config_hash, eligible=False,
                  source_status=event.get("status"), level_anchor=config.level_anchor,
                  signal_entry=event.get("entry"), signal_stop=event.get("stop"), signal_target=event.get("target"),
                  scan_date=None, status="INVALID")
    try:
        if event["side"] != config.side:
            raise ValueError("PROFILE_SIDE_MISMATCH")
        result["scan_date"] = utc(event["scan_completed_at"]).astimezone(ZoneInfo(MARKETS[event["market"]][1])).date().isoformat()
        if utc(event["scan_completed_at"]) > utc(as_of):
            raise ValueError("SIGNAL_AVAILABILITY_AFTER_SOURCE_CUTOFF")
        if event["selected"] not in (0, 1, False, True):
            raise ValueError("INVALID_SELECTION_FLAG")
        if (event["market"], event["symbol"]) != (instrument["market"], instrument["symbol"]):
            raise ValueError("INSTRUMENT_IDENTITY_MISMATCH")
        if event.get("status") != "CALCULATED" or event.get("accepted") is not True:
            result["reason"] = event.get("status", "UNVERIFIED_PRICE_COMPATIBILITY")
            return result
        schedule = entry_schedule(event, config, calendar)
        bars, invalid = parse_candles(instrument)
        result.update(planned_entry_date=schedule[0], planned_final_date=schedule[-1],
                      availability_time=event["scan_completed_at"])
        completed = [day for day in schedule if calendar.bounds(event["market"], day)[1] <= utc(as_of)]
        if not completed:
            return {**result, "status": "PENDING", "reason": "ENTRY_SESSION_NOT_COMPLETED"}
        validated = consecutive_candles(completed, bars, invalid)
        usable = validated["candles"]
        result.update(missing_sessions=validated["missing_sessions"], invalid_sessions=validated["invalid_sessions"])
        if not usable:
            return {**result, "reason": "ENTRY_PRICE_MISSING_OR_INVALID"}
        market_open = usable[0].open
        direction = Decimal(1) if config.side == "BUY" else Decimal(-1)
        fill = market_open * (1 + direction * config.slippage_bps / 10000)
        if config.mode == "ORIGINAL":
            entry, stop, target = (price(event[key]) for key in ("entry", "stop", "target"))
        else:
            entry = market_open if config.level_anchor == "MARKET_OPEN" else fill
            if config.mode == "ATR":
                atr = arithmetic_atr14(event["market"], schedule[0], bars, invalid, calendar)
                result.update(atr)
                unit = atr["atr"]
            else:
                unit = entry / 100
            stop = entry - direction * config.stop_distance * unit
            target = entry + direction * config.target_distance * unit
            result.update(level_anchor_price=entry, generated_stop=stop, generated_target=target)
            if min(stop, target) <= 0 or stop == entry or target == entry:
                distance = abs(fill - stop) / fill * 100
                return {**result, "eligible": True, "status": "ENTRY_REJECTED",
                        "risk_percent": distance, "extreme_stop_distance": distance > config.extreme_stop_percent,
                        "reason": "NONPOSITIVE_OR_ZERO_DISTANCE_LEVEL"}
        result["eligible"] = True
        trade = simulate_trade(config.side, entry, stop, target, usable, horizon=config.holding_sessions,
                               cost_bps=config.cost_bps, slippage_bps=config.slippage_bps,
                               minimum_risk_reward=config.minimum_risk_reward,
                               maximum_stop_percent=config.maximum_stop_percent)
        result.update(trade)
        if "risk_percent" in result:
            result["extreme_stop_distance"] = result["risk_percent"] > config.extreme_stop_percent
        if trade["status"] == "INSUFFICIENT_OBSERVATIONS":
            if validated["status"] != "COMPLETE":
                result.update(status="INVALID", reason="MISSING_OR_INVALID_HOLDING_SESSION")
            else:
                result["reason"] = "HOLDING_HORIZON_NOT_COMPLETED"
        return result
    except (ValueError, TypeError, KeyError) as error:
        return {**result, "status": "INVALID", "reason": str(error)}


def engine_identity():
    """Bind a freeze to the execution and validation semantics, not just knobs."""
    root = Path(__file__).parents[2]
    paths = [Path(__file__).parent / name for name in (
        "simulation_service.py", "simulation_profiles.py", "simulation_statistics.py",
        "research_atr.py", "execution_simulator.py", "calculations.py", "session_validation.py")]
    paths += [root / "autot/paper_trade/sessions.py", root / "autot/utils/financial_validation.py"]
    return {"version": VERSION, "calendar": SessionCalendar().metadata(),
            "decimal_precision": 28, "decimal_rounding": ROUND_HALF_EVEN,
            "code_hashes": {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}


def checked_configs(configs):
    configs = tuple(profiles_v1() if configs is None else configs)
    if not configs or len({c.name for c in configs}) != len(configs):
        raise ValueError("Nonempty configurations with unique profile names required")
    return configs


def freeze_configurations(directory, development_sources, configs=None):
    """Create an exclusive, current-time freeze. No caller-supplied backdating."""
    configs = checked_configs(configs)
    sources = [load_source(path) for path in development_sources]
    if not sources:
        raise ValueError("Development source inventory required")
    now = datetime.now(timezone.utc)
    if any(utc(meta["as_of"]) > now for meta, _, _ in sources):
        raise ValueError("Development evidence is dated after freeze creation")
    payload = {"version": VERSION, "research_only": True, "frozen_at": now.isoformat(),
               "engine": engine_identity(),
               "configurations": [{"definition": c.definition(), "hash": c.config_hash} for c in configs],
               "development_sources": [identity for _, _, identity in sources],
               "development_candidate_ids": sorted({e["candidate_event_id"] for _, instruments, _ in sources
                                                     for i in instruments for e in i["results"]}),
               "label_policy": "FORWARD_ELIGIBLE only; never automatically OUT_OF_SAMPLE"}
    payload["freeze_hash"] = canonical_hash(payload)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "freeze.json", payload)
    return directory / "freeze.json"


def read_freeze(path, configs):
    freeze = json.loads(Path(path).read_text())
    body = {k: v for k, v in freeze.items() if k != "freeze_hash"}
    if freeze["freeze_hash"] != canonical_hash(body):
        raise ValueError("Freeze integrity check failed")
    if utc(freeze["frozen_at"]) > datetime.now(timezone.utc):
        raise ValueError("Freeze timestamp is in the future")
    if freeze["version"] != VERSION or freeze.get("engine") != engine_identity():
        raise ValueError("Research engine differs from frozen experiment")
    definitions = freeze["configurations"]
    if any(SimulationConfig(**c["definition"]).config_hash != c["hash"] for c in definitions):
        raise ValueError("Frozen definition hash mismatch")
    if {c.config_hash for c in configs} != {c["hash"] for c in definitions}:
        raise ValueError("Configurations differ from frozen experiments")
    return freeze


def validation_label(event, identity, freeze):
    if freeze is None:
        return "RETROSPECTIVE"
    if (event["candidate_event_id"] in freeze["development_candidate_ids"] or
            identity["run_id"] in {s["run_id"] for s in freeze["development_sources"]}):
        return "DEVELOPMENT"
    try:
        boundary = utc(freeze["frozen_at"])
        if all(utc(event[key]) > boundary for key in ("signal_time", "observed_at", "scan_completed_at")) and utc(identity["as_of"]) > boundary:
            return "FORWARD_ELIGIBLE"
    except (ValueError, TypeError, KeyError):
        pass
    return "RETROSPECTIVE"


def run_simulations(source, output_root=None, configs=None, freeze_path=None):
    configs = checked_configs(configs)
    metadata, instruments, identity = load_source(source)
    calendar = SessionCalendar()
    freeze = read_freeze(freeze_path, configs) if freeze_path else None
    output_root = Path(output_root) if output_root else Path(source).resolve().parent.parent / "simulation_runs"
    source_path = Path(source).resolve()
    if output_root.resolve() == source_path or source_path in output_root.resolve().parents:
        raise ValueError("Simulation outputs must be separate from the source research run")
    run_id = uuid.uuid4().hex
    directory = output_root / f"v{VERSION}_{run_id}"
    directory.mkdir(parents=True, exist_ok=False)
    run = {"version": VERSION, "run_id": run_id, "status": "RUNNING", "research_only": True,
           "created_at": datetime.now(timezone.utc), "source": identity, "as_of": metadata["as_of"],
           **engine_identity(), "python": platform.python_version(),
           "freeze_hash": freeze["freeze_hash"] if freeze else None}
    write_json(directory / "metadata.json", run)
    try:
        write_json(directory / "configurations.json", [{"definition": c.definition(), "hash": c.config_hash} for c in configs])
        write_json(directory / "assumptions.json", ASSUMPTIONS)
        write_json(directory / "limitations.json", LIMITATIONS)
        if freeze:
            write_json(directory / "freeze.json", freeze)
        rows = []
        with localcontext(Context(prec=28, rounding=ROUND_HALF_EVEN)):
            for instrument in instruments:
                for event in instrument["results"]:
                    for config in configs:
                        if event["side"] != config.side or (config.selected is not None and event["selected"] != config.selected):
                            continue
                        row = evaluate(event, instrument, config, metadata["as_of"], calendar)
                        row["validation_label"] = validation_label(event, identity, freeze)
                        rows.append(row)
            summaries = {"by_profile": {}, "profiles": {}}
            for config in configs:
                group = [r for r in rows if r["profile"] == config.name]
                summaries["by_profile"][config.name] = summarize(group)
                summaries["profiles"][config.name] = {field: breakdown(group, field) for field in
                    ("market", "selected", "scan_date", "configuration_hash", "validation_label")}
            matched = matched_comparisons(rows)
        exclusions = [r for r in rows if r["status"] == "INVALID"]
        write_json(directory / "outcomes.json", rows)
        write_csv(directory / "outcomes.csv", rows)
        write_json(directory / "summary.json", summaries)
        write_csv(directory / "summary.csv", [{"profile": k, **v} for k, v in summaries["by_profile"].items()])
        write_json(directory / "matched_comparisons.json", matched)
        write_csv(directory / "matched_comparisons.csv", matched)
        write_json(directory / "data_quality_exclusions.json", exclusions)
        write_csv(directory / "data_quality_exclusions.csv", exclusions)
        run.update(status="COMPLETE", source_events=sum(len(i["results"]) for i in instruments),
                   simulated_profile_events=len(rows), status_counts=dict(Counter(r["status"] for r in rows)),
                   completed_at=datetime.now(timezone.utc))
    except BaseException as error:
        run.update(status="FAILED", error=str(error))
        write_json(directory / "metadata.json", run)
        raise
    write_json(directory / "metadata.json", run)
    return directory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run")
    run.add_argument("source", type=Path)
    run.add_argument("--output-root", type=Path)
    run.add_argument("--freeze", type=Path)
    run.add_argument("--configurations", type=Path, help="JSON array of SimulationConfig definitions")
    freeze = commands.add_parser("freeze")
    freeze.add_argument("directory", type=Path)
    freeze.add_argument("development_sources", type=Path, nargs="+")
    freeze.add_argument("--configurations", type=Path)
    args = parser.parse_args()
    configs = [SimulationConfig(**c) for c in json.loads(args.configurations.read_text())] if args.configurations else None
    if args.command == "run":
        print(run_simulations(args.source, args.output_root, configs, args.freeze))
    else:
        print(freeze_configurations(args.directory, args.development_sources, configs))


if __name__ == "__main__":
    main()
