
"""Read-only historical signal import into isolated storage."""

import hashlib
import json
import sqlite3
from collections import Counter
from pathlib import Path
from autot.runtime import data_dir, PROJECT_ROOT


def canonical(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False
    )


def identity(value):
    return hashlib.sha256(
        canonical(value).encode("utf-8")
    ).hexdigest()


def import_history(source):
    source = Path(source).resolve()

    expected_root = (
        Path.home() / "projects/AutoT-intelligence"
    ).resolve()

    expected_data = expected_root / "data_storage"

    if PROJECT_ROOT.resolve() != expected_root:
        raise RuntimeError("Incorrect development worktree")

    if data_dir().resolve() != expected_data:
        raise RuntimeError("Incorrect data directory")

    destination = (
        expected_data /
        "signal_intelligence/signals.sqlite3"
    ).resolve()

    if not destination.is_relative_to(expected_data):
        raise RuntimeError("Unsafe destination path")

    if source == destination:
        raise RuntimeError("Source equals destination")

    destination.parent.mkdir(
        parents=True, exist_ok=True
    )

    stats = Counter()

    src = sqlite3.connect(
        source.as_uri() + "?mode=ro",
        uri=True,
        timeout=30
    )

    dst = sqlite3.connect(
        destination,
        timeout=30
    )

    try:
        src.execute("PRAGMA query_only = ON")
        src.execute("BEGIN")

        with dst:
            dst.execute("BEGIN IMMEDIATE")

            dst.execute("""
                CREATE TABLE IF NOT EXISTS
                signal_observations (
                    observation_id TEXT PRIMARY KEY,
                    candidate_event_id TEXT,
                    scan_run_id TEXT NOT NULL,
                    market TEXT NOT NULL,
                    symbol TEXT NOT NULL,
                    side TEXT NOT NULL
                        CHECK(side IN ('BUY', 'SELL')),
                    signal_time TEXT,
                    observed_at TEXT,
                    scan_completed_at TEXT,
                    scan_status TEXT,
                    eligible_daily_candle INTEGER NOT NULL,
                    selected INTEGER NOT NULL,
                    configuration_hash TEXT,
                    evidence_json TEXT NOT NULL
                )
            """)

            dst.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_signal_candidate
                ON signal_observations(candidate_event_id)
            """)

            dst.execute("""
                CREATE INDEX IF NOT EXISTS
                idx_signal_symbol
                ON signal_observations(market, symbol)
            """)

            for scan_id, payload_json, result_json in src.execute("""
                SELECT scan_run_id, payload, result
                FROM scan_runs
                WHERE result IS NOT NULL
                ORDER BY rowid
            """):
                payload = json.loads(payload_json)
                result = json.loads(result_json)

                market = payload.get("market")
                profile = payload.get("profile") or {}
                config_hash = profile.get(
                    "configuration_hash"
                )

                outputs = result.get("outputs", {})
                contexts = result.get(
                    "paper_signal_context", {}
                )

                selected = {
                    (r.get("symbol"), r.get("signal"))
                    for r in outputs.get(
                        "trade_opportunities", []
                    )
                }

                stats["scans_read"] += 1

                for row_index, row in enumerate(
                    outputs.get("results", [])
                ):
                    side = row.get("signal")

                    if side not in ("BUY", "SELL"):
                        continue

                    symbol = row.get("symbol")

                    if not market or not symbol:
                        raise ValueError(
                            "Missing market or symbol"
                        )

                    context = contexts.get(symbol) or {}

                    signal_time = context.get(
                        "signal_time"
                    )

                    observed_at = context.get(
                        "observed_at"
                    )

                    eligible = (
                        context.get("eligible") is True
                    )

                    is_selected = (
                        (symbol, side) in selected
                    )

                    observation_id = identity([
                        scan_id,
                        row_index,
                        market,
                        symbol,
                        side
                    ])

                    candidate_event_id = None

                    if signal_time and config_hash:
                        candidate_event_id = identity([
                            market,
                            symbol,
                            side,
                            signal_time,
                            config_hash
                        ])

                    evidence = canonical({
                        "original_result": row,
                        "signal_context": context,
                        "profile": profile,
                        "universe": payload.get(
                            "universe"
                        )
                    })

                    record = (
                        observation_id,
                        candidate_event_id,
                        scan_id,
                        market,
                        symbol,
                        side,
                        signal_time,
                        observed_at,
                        payload.get("completed_at"),
                        payload.get("status"),
                        int(eligible),
                        int(is_selected),
                        config_hash,
                        evidence
                    )

                    stats["directional_records"] += 1

                    existing = dst.execute("""
                        SELECT *
                        FROM signal_observations
                        WHERE observation_id = ?
                    """, (observation_id,)).fetchone()

                    if existing is not None:
                        if existing != record:
                            raise RuntimeError(
                                "Conflicting original evidence: "
                                + observation_id
                            )

                        stats["already_imported"] += 1
                        continue

                    dst.execute("""
                        INSERT INTO signal_observations
                        VALUES (
                            ?, ?, ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?, ?, ?
                        )
                    """, record)

                    stats["inserted"] += 1

        print("\n===== IMPORT REPORT =====")

        for key, value in stats.items():
            print(f"{key}: {value}")

        print("\n===== STORED OBSERVATIONS =====")

        print("Total observations:", dst.execute("""
            SELECT COUNT(*)
            FROM signal_observations
        """).fetchone()[0])

        print("Unique candidate events:", dst.execute("""
            SELECT COUNT(DISTINCT candidate_event_id)
            FROM signal_observations
        """).fetchone()[0])

        print("Selected observations:", dst.execute("""
            SELECT COUNT(*)
            FROM signal_observations
            WHERE selected = 1
        """).fetchone()[0])

        print("Eligible observations:", dst.execute("""
            SELECT COUNT(*)
            FROM signal_observations
            WHERE eligible_daily_candle = 1
        """).fetchone()[0])

        print("Missing candidate identity:", dst.execute("""
            SELECT COUNT(*)
            FROM signal_observations
            WHERE candidate_event_id IS NULL
        """).fetchone()[0])

        print("Database integrity:", dst.execute(
            "PRAGMA integrity_check"
        ).fetchone()[0])

        print("Database:", destination)

    finally:
        src.close()
        dst.close()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--source",
        required=True,
        help="Historical scan SQLite database"
    )

    args = parser.parse_args()
    import_history(args.source)
