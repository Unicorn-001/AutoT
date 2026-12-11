"""Descriptive statistics for dependent candidate observations, not a portfolio."""
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import combinations
from statistics import median

ZERO = Decimal(0)


def mean(values):
    return sum(values, ZERO) / len(values) if values else None


def distribution(values):
    return {"count": len(values), "min": min(values) if values else None,
            "median": median(values) if values else None, "mean": mean(values),
            "max": max(values) if values else None}


def summarize(rows):
    completed = [r for r in rows if r["status"] == "COMPLETED"]
    eligible = [r for r in rows if r.get("eligible")]
    returns = [r["net_return_percent"] for r in completed]
    gains = sum((v for v in returns if v > 0), ZERO)
    losses = -sum((v for v in returns if v < 0), ZERO)
    unresolved = sum(r["status"] in ("PENDING", "INSUFFICIENT_OBSERVATIONS", "INVALID")
                     for r in eligible)
    dates = Counter(str(r["scan_date"]) for r in rows)
    instruments = Counter(f'{r["market"]}:{r["symbol"]}' for r in rows)
    return {
        "candidate_opportunities": len(rows), "eligible_opportunities": len(eligible),
        "completed_trades": len(completed), "status_counts": dict(Counter(r["status"] for r in rows)),
        "entry_rejections": dict(Counter(r["reason"] for r in rows if r["status"] == "ENTRY_REJECTED")),
        "mean_net_return_percent": mean(returns),
        "median_net_return_percent": median(returns) if returns else None,
        "win_rate_percent": Decimal(sum(v > 0 for v in returns)) / len(returns) * 100 if returns else None,
        "equal_notional_profit_factor": gains / losses if losses else None,
        "profit_factor_state": "DEFINED" if losses else "NO_LOSSES" if gains else "NO_NONZERO_RETURNS",
        "mean_net_r_multiple": mean([r["net_r_multiple"] for r in completed]),
        "resolved_net_return_sum_percent": sum(returns, ZERO),
        "unresolved_eligible_opportunities": unresolved,
        "return_per_eligible_opportunity_percent": (
            sum(returns, ZERO) / len(eligible) if eligible and not unresolved else None),
        "worst_trade": min(completed, key=lambda r: r["net_return_percent"])["candidate_event_id"] if completed else None,
        "best_trade": max(completed, key=lambda r: r["net_return_percent"])["candidate_event_id"] if completed else None,
        "worst_net_return_percent": min(returns) if returns else None,
        "best_net_return_percent": max(returns) if returns else None,
        "exit_reasons": dict(Counter(r["exit_reason"] for r in completed)),
        "average_holding_sessions": mean([Decimal(r["holding_sessions"]) for r in completed]),
        "ambiguous_execution_count": sum(r.get("ambiguous_session", False) for r in rows),
        "actual_stop_percent": distribution([r["risk_percent"] for r in rows if "risk_percent" in r]),
        "extreme_stop_count": sum(r.get("extreme_stop_distance", False) for r in rows),
        "unique_instruments": len(instruments),
        "unique_scan_runs": len({r["scan_run_id"] for r in rows if r.get("scan_run_id")}),
        "scan_date_counts": dict(dates),
        "largest_date_cohort_share": Decimal(max(dates.values())) / len(rows) if rows else None,
        "instrument_exposure_counts": dict(instruments),
        "repeated_instruments": sum(n > 1 for n in instruments.values()),
        "maximum_instrument_observations": max(instruments.values(), default=0),
    }


def breakdown(rows, field):
    groups = defaultdict(list)
    for row in rows:
        groups[str(row.get(field))].append(row)
    return {key: summarize(group) for key, group in sorted(groups.items())}


def matched_comparisons(rows):
    groups = defaultdict(dict)
    for row in rows:
        groups[row["profile"]][row["candidate_event_id"]] = row
    output = []
    for left, right in combinations(sorted(groups), 2):
        a, b = groups[left], groups[right]
        shared = sorted(a.keys() & b.keys())
        if not shared:
            continue
        matched = [key for key in shared if a[key]["status"] == b[key]["status"] == "COMPLETED"]
        output.append({"left": left, "right": right, "shared_candidates": len(shared),
                       "matched_completed": len(matched), "unmatched_or_unresolved": len(shared) - len(matched),
                       "candidate_event_ids": matched,
                       "left_summary": summarize([a[key] for key in matched]),
                       "right_summary": summarize([b[key] for key in matched]),
                       "mean_paired_net_return_difference_percent_right_minus_left": mean([
                           b[key]["net_return_percent"] - a[key]["net_return_percent"] for key in matched])})
    return output
