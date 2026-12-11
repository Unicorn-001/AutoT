"""Research diagnostics, never a price conversion or relaxed acceptance gate."""
from decimal import Decimal

from autot.signal_intelligence.calculations import price

REFERENCE_TOLERANCE = Decimal("0.0001")  # percent; unchanged from V1


def diagnose_reference(entry, reference, evidence=None):
    """Evidence is optional, sourced metadata; hypotheses never authorize acceptance.

    Supported evidence: source, corporate_actions (dated provider records),
    scan_currency/history_currency and scan_unit/history_unit. Missing historical
    provenance is deliberately not inferred from today's provider configuration.
    """
    evidence = dict(evidence or {})
    result = {
        "data_quality_classification": "UNVERIFIED_PRICE_COMPATIBILITY",
        "compatibility": "UNVERIFIED",
        "compatibility_evidence": evidence,
        "reference_difference_percent": None,
        "reference_close": reference,
        "accepted": False,
        "cause": "UNVERIFIED",
    }
    entry = price(entry)
    if reference is None:
        result["data_quality_classification"] = "MISSING_REFERENCE_PRICE"
        return result
    reference = price(reference)
    difference = abs(reference - entry) / entry * 100
    result["reference_difference_percent"] = difference
    result["reference_ratio"] = reference / entry
    sourced = bool(evidence.get("source"))
    unit_conflict = sourced and any(
        evidence.get("scan_" + key) and evidence.get("history_" + key)
        and evidence["scan_" + key] != evidence["history_" + key]
        for key in ("currency", "unit")
    )
    if unit_conflict:
        classification = "POTENTIAL_CURRENCY_OR_PRICE_UNIT_MISMATCH"
    elif sourced and evidence.get("corporate_actions"):
        classification = "POTENTIAL_CORPORATE_ACTION_ADJUSTMENT"
    elif difference == 0:
        classification = "EXACT_REFERENCE_MATCH"
        result.update(accepted=True, compatibility="REFERENCE_MATCH_ONLY")
    elif difference <= REFERENCE_TOLERANCE:
        classification = "MINOR_NUMERICAL_DISCREPANCY"
        result.update(accepted=True, compatibility="REFERENCE_MATCH_ONLY")
    elif reference / entry in (Decimal("100"), Decimal("0.01")):
        classification = "POTENTIAL_CURRENCY_OR_PRICE_UNIT_MISMATCH"
        evidence["ratio_hint_only"] = True
    else:
        classification = "MATERIAL_UNEXPLAINED_DISCREPANCY"
    result["data_quality_classification"] = classification
    return result
