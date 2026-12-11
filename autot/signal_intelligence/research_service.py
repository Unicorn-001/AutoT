
"""Persistent historical signal research, independent of execution."""

import argparse
import json
import sqlite3
import uuid

from collections import defaultdict, Counter
from datetime import datetime, timezone
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from zoneinfo import ZoneInfo

from autot.runtime import data_dir, initialize_runtime
from autot.market_data.market_data_manager import MarketDataManager
from autot.paper_trade.sessions import MARKETS, utc

from autot.signal_intelligence.calculations import (
    DailyCandle,
    analyse_signal,
    HORIZONS,
)

from autot.signal_intelligence.session_validation import (
    expected_sessions,
    consecutive_candles,
)


from autot.signal_intelligence.price_compatibility import (
    REFERENCE_TOLERANCE, diagnose_reference,
)

VERSION = 2


def atomic_json(path, value):
    temporary = path.with_suffix(".tmp")

    with temporary.open("w") as file:
        json.dump(
            value,
            file,
            indent=2,
            default=str,
            allow_nan=False
        )

    temporary.replace(path)


def load_events(path):
    db = sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro",
        uri=True
    )

    db.row_factory = sqlite3.Row
    groups = defaultdict(list)

    try:
        db.execute("PRAGMA query_only = ON")

        for record in db.execute("""
            SELECT *
            FROM signal_observations
            WHERE eligible_daily_candle = 1
              AND candidate_event_id IS NOT NULL
        """):
            row = dict(record)

            try:
                if not (
                    utc(row["signal_time"])
                    <= utc(row["observed_at"])
                    <= utc(row["scan_completed_at"])
                ):
                    continue

            except (TypeError, ValueError):
                continue

            groups[row["candidate_event_id"]].append(row)

    finally:
        db.close()

    return [
        min(
            records,
            key=lambda r: (
                utc(r["scan_completed_at"]),
                utc(r["observed_at"]),
                r["observation_id"]
            )
        )
        for records in groups.values()
    ]


def extract_candles(symbol, frame):
    """Quarantine dated bad rows; never repair or fill them."""
    bars, invalid, seen = {}, {}, set()
    for stamp, row in frame.iterrows():
        day = stamp.date()
        if day in seen:
            bars.pop(day, None)
            invalid[day] = {"date": day, "reason": "Duplicate price sessions"}
            continue
        seen.add(day)
        raw = {field: row.get((field.title(), symbol))
               for field in ("open", "high", "low", "close")}
        try:
            bars[day] = DailyCandle(day, **raw)
        except (ValueError, TypeError, KeyError) as error:
            invalid[day] = {"date": day, "reason": str(error),
                            "raw_ohlc": {k: str(v) for k, v in raw.items()}}
    return sorted(bars.values(), key=lambda bar: bar.session), list(invalid.values())


def event_metadata(event):
    """Keep available evidence even when parsing or price retrieval fails."""
    output = {key: event.get(key) for key in (
        "candidate_event_id", "observation_id", "symbol", "market", "side",
        "signal_time", "observed_at", "scan_completed_at", "configuration_hash",
        "scan_run_id", "selected",
    )}
    output.update(
        original_evidence_json=event.get("evidence_json"),
        price_basis="YAHOO_AUTO_ADJUSTED", scan_price_basis="UNVERIFIED",
        reference_difference_percent=None, compatibility="UNVERIFIED",
        data_quality_classification="UNVERIFIED_PRICE_COMPATIBILITY",
        compatibility_evidence={}, missing_sessions=None, invalid_sessions=None,
    )
    try:
        original = json.loads(event["evidence_json"])["original_result"]
        output["original_features"] = original
        for dest, source in (("entry", "entry_price"), ("stop", "stop_loss"),
                             ("target", "take_profit")):
            output[dest] = original.get(source)
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return output


def failed_event(event, status, error):
    output = event_metadata(event)
    output.update(status=status, error=str(error), price_quality=status)
    return output


def evaluate_event(event, bars, as_of, invalid_candles=(), compatibility_evidence=None):
    output = event_metadata(event)
    original = output["original_features"]
    from autot.signal_intelligence.calculations import price
    entry, stop, target = (price(original[key]) for key in
                           ("entry_price", "stop_loss", "take_profit"))
    market, symbol, side = event["market"], event["symbol"], event["side"]
    signal_day = utc(event["signal_time"]).astimezone(
        ZoneInfo(MARKETS[market][1])).date()
    sessions = expected_sessions(
        market, symbol, event["signal_time"], event["observed_at"],
        event["scan_completed_at"], as_of,
    )
    validated = consecutive_candles(sessions, bars, invalid_candles)
    output.update(
        missing_sessions=validated["missing_sessions"],
        invalid_sessions=validated["invalid_sessions"],
        expected_sessions=len(sessions), expected_session_dates=sessions,
        usable_sessions=validated["usable_count"], price_quality=validated["status"],
    )
    reference_invalid = [item for item in invalid_candles if item["date"] == signal_day]
    reference = next((bar for bar in bars if bar.session == signal_day), None)
    output["invalid_reference"] = reference_invalid
    output.update(diagnose_reference(
        entry, reference.close if reference and not reference_invalid else None,
        compatibility_evidence,
    ))
    if reference_invalid:
        output.update(status="INVALID_REFERENCE", price_quality="INVALID_PRICE_DATA")
        return output
    if reference is None:
        output.update(status="MISSING_REFERENCE", price_quality="MISSING_REFERENCE")
        return output
    if not output["accepted"]:
        output["status"] = "REFERENCE_MISMATCH"
        return output
    output["reports"] = analyse_signal(side, entry, stop, target, validated["candles"])
    output["status"] = "CALCULATED"
    return output


def summarize(results):
    summary = {}

    for horizon in HORIZONS:
        rows = []

        for result in results:
            report = result.get("reports", {}).get(horizon)

            if report and report["status"] == "COMPLETE":
                rows.append(report)

        count = len(rows)

        if not count:
            summary[horizon] = {
                "complete": 0
            }
            continue

        positive = sum(
            r["reference_return_percent"] > 0
            for r in rows
        )

        stopped = [
            r for r in rows
            if r["first_touch_sequence"]
            in ("STOP_FIRST", "STOP_ONLY")
        ]

        recovered = sum(
            r["recovery_session"] is not None
            for r in stopped
        )

        target_after_stop = sum(
            r["post_stop_target_session"] is not None
            for r in stopped
        )

        summary[horizon] = {
            "complete": count,
            "positive": positive,
            "directional_accuracy_percent":
                Decimal(positive) / count * 100,
            "average_reference_return":
                sum(r["reference_return_percent"]
                    for r in rows) / count,
            "average_next_open_return":
                sum(r["next_open_return_percent"]
                    for r in rows) / count,
            "average_mfe":
                sum(r["mfe_percent"]
                    for r in rows) / count,
            "average_mae":
                sum(r["mae_percent"]
                    for r in rows) / count,
            "stop_first_or_only": len(stopped),
            "recovered": recovered,
            "target_after_stop": target_after_stop,
            "recovery_rate_percent": (
                Decimal(recovered) / len(stopped) * 100
                if stopped else None
            ),
        }

    return summary


def run_research(limit=None):

    expected = (
        Path.home() /
        "projects/AutoT-intelligence/data_storage"
    ).resolve()

    if data_dir().resolve() != expected:
        raise RuntimeError("Incorrect data directory")

    initialize_runtime()

    root = data_dir() / "signal_intelligence"
    events = load_events(root / "signals.sqlite3")

    groups = defaultdict(list)

    for event in events:
        groups[(event["market"], event["symbol"])].append(event)

    instruments = sorted(groups)

    if limit is not None:
        instruments = instruments[:limit]

    as_of = datetime.now(timezone.utc)

    run_id = uuid.uuid4().hex

    directory = root / "research_runs" / run_id
    directory.mkdir(parents=True, exist_ok=False)

    metadata = {
        "version": VERSION,
        "run_id": run_id,
        "as_of": as_of.isoformat(),
        "status": "RUNNING",
        "instruments": instruments,
        "reference_tolerance_percent":
            str(REFERENCE_TOLERANCE),
        "price_basis": "YAHOO_AUTO_ADJUSTED",
        "research_only": True,
        "provider_configuration": {
            "provider": "yfinance", "version": version("yfinance"),
            "period": "6mo", "interval": "1d", "auto_adjust": True,
            "actions": False, "repair": False, "rounding": False,
            "provenance": "Current adapter configuration; original scan settings unverified",
            "missing_row_policy": "Production batch loader drops NA rows; gaps remain missing",
        },
    }

    atomic_json(directory / "metadata.json", metadata)

    results = []
    stats = Counter()

    total = len(instruments)

    try:
        for start in range(0, total, 20):

            batch = instruments[start:start + 20]
            symbols = [symbol for market, symbol in batch]

            print(
                f"Retrieving instruments "
                f"{start + 1}-{start + len(batch)} "
                f"of {total}",
                flush=True
            )

            batch_error = None
            try:
                data = MarketDataManager.get_batch_stock_data(
                    symbols=symbols, period="6mo", interval="1d"
                )
            except (ValueError, RuntimeError) as error:
                # Persist attempted events before stopping; do not retry/fan out.
                batch_error = error
                data = getattr(error, "partial_data", {})


            for offset, (market, symbol) in enumerate(batch):

                instrument_events = groups[(market, symbol)]
                instrument_results = []
                bars = []
                invalid_candles = []

                try:
                    if symbol not in data:
                        raise ValueError(str(batch_error) if batch_error else "Missing price data")

                    bars, invalid_candles = extract_candles(
                        symbol, data[symbol]
                    )

                    for event in instrument_events:
                        try:
                            result = evaluate_event(
                                event, bars, as_of, invalid_candles
                            )

                        except (ValueError, TypeError, KeyError) as error:
                            result = failed_event(event, "VALIDATION_ERROR", error)

                        instrument_results.append(result)

                except (ValueError, TypeError, KeyError) as error:

                    for event in instrument_events:
                        instrument_results.append(
                            failed_event(event, "PRICE_DATA_UNAVAILABLE", error)
                        )

                for result in instrument_results:
                    stats[result["status"]] += 1

                results.extend(instrument_results)

                atomic_json(
                    directory / f"instrument_{start + offset:04d}.json",
                    {
                        "market": market,
                        "symbol": symbol,
                        "retrieved_at":
                            datetime.now(timezone.utc).isoformat(),
                        "candles": [
                            {
                                "date": b.session,
                                "open": b.open,
                                "high": b.high,
                                "low": b.low,
                                "close": b.close,
                            }
                            for b in bars
                        ],
                        "invalid_candles": invalid_candles,
                        "results": instrument_results,
                    }
                )

            if batch_error is not None:
                raise batch_error

            print(
                "Processed events:", len(results),
                "Quality:", dict(stats),
                flush=True
            )

    except BaseException as error:

        metadata["status"] = "INTERRUPTED"
        metadata["error"] = str(error)

        atomic_json(directory / "metadata.json", metadata)
        raise

    summary = summarize(results)

    metadata["status"] = "COMPLETE"
    metadata["quality_counts"] = dict(stats)
    metadata["processed_events"] = len(results)
    metadata["diagnostic_counts"] = dict(Counter(
        result["data_quality_classification"] for result in results
    ))

    atomic_json(directory / "summary.json", summary)
    atomic_json(directory / "metadata.json", metadata)

    print("\n===== DATA QUALITY =====")
    print(dict(stats))

    print("\n===== PERFORMANCE SUMMARY =====")
    print(json.dumps(summary, indent=2, default=str))

    print("\nResearch directory:", directory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--limit",
        type=int,
        default=None
    )

    args = parser.parse_args()

    if args.limit is not None and args.limit <= 0:
        parser.error("--limit must be positive")

    run_research(args.limit)
