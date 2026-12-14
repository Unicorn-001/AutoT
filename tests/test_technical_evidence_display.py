"""Regression contracts for saved technical evidence presentation."""

from copy import deepcopy

import pytest

from autot.application.technical_evidence_display import (
    format_evidence_value,
    evidence_rows,
)


@pytest.mark.parametrize("field,value,expected", [
    ("trend_strength_score", 85, "85.00 / 100"),
    ("volume_strength_score", 70, "70.00 / 100"),
    ("relative_strength_score", 55, "55.00 / 100"),
    ("support_resistance_score", 100, "100.00 / 100"),
    ("trend_strength_score", 0, "0.00 / 100"),
    ("trend_strength_score", 101, "Unavailable"),
    ("trend_strength_score", -1, "Unavailable"),
    ("volume_ratio", 1.5, "1.50x"),
    ("volume_ratio", -1, "Unavailable"),
    ("volume_confirmed", True, "Yes"),
    ("volume_confirmed", False, "No"),
    ("volume_confirmed", 1, "Unavailable"),
    ("stock_return_percent", -5.25, "-5.25%"),
    ("benchmark_return_percent", 2.5, "2.50%"),
    ("relative_strength_percent", -7.75, "-7.75 pp"),
    ("buy_votes", 3, "3"),
    ("sell_votes", 0, "0"),
    ("hold_votes", 1.5, "Unavailable"),
    ("buy_votes", -1, "Unavailable"),
    ("buy_score", 1.75, "1.75"),
    ("macd_signal", "BUY", "BUY"),
    ("macd_signal", "SELL", "SELL"),
    ("macd_signal", "HOLD", "HOLD"),
    ("macd_signal", "INVALID", "Unavailable"),
    ("macd_signal", None, "Unavailable"),
    ("win_rate", 60, "60.00%"),
    ("win_rate", 101, "Unavailable"),
    ("win_rate", -1, "Unavailable"),
    ("nearest_support", 125.5, "125.50"),
    ("nearest_support", 0, "Unavailable"),
    ("nearest_resistance", -5, "Unavailable"),
    ("trend_strength_score", True, "Unavailable"),
    ("trend_strength_score", float("nan"), "Unavailable"),
    ("trend_strength_score", float("inf"), "Unavailable"),
    ("trend_strength_score", "bad", "Unavailable"),
    ("total_trades", 0, "0"),
    ("profit_loss", -150.25, "-150.25"),
])
def test_evidence_value_formatting(field, value, expected):
    assert format_evidence_value(
        {field: value}, field
    ) == expected


@pytest.mark.parametrize("label", [
    "INSUFFICIENT_DATA",
    "NO_VOLUME_DATA",
])
def test_unavailable_volume_not_presented_as_zero(label):
    row = {
        "volume_ratio": 0,
        "volume_strength_score": 0,
        "volume_confirmed": False,
        "volume_strength_label": label,
    }

    for field in (
        "volume_ratio",
        "volume_strength_score",
        "volume_confirmed",
    ):
        assert format_evidence_value(row, field) == "Unavailable"


@pytest.mark.parametrize("label", [
    "INSUFFICIENT_DATA",
    "NO_CLOSE_DATA",
    "INVALID_START_PRICE",
])
def test_missing_relative_strength_not_presented_as_zero(label):
    row = {
        "stock_return_percent": 0,
        "benchmark_return_percent": 0,
        "relative_strength_percent": 0,
        "relative_strength_score": 0,
        "relative_strength_label": label,
    }

    for field in (
        "stock_return_percent",
        "benchmark_return_percent",
        "relative_strength_percent",
        "relative_strength_score",
    ):
        assert format_evidence_value(row, field) == "Unavailable"


def test_no_support_level_has_no_distance():
    row = {
        "nearest_support": 0,
        "distance_to_support_percent": 0,
    }

    assert format_evidence_value(
        row, "nearest_support"
    ) == "Unavailable"

    assert format_evidence_value(
        row, "distance_to_support_percent"
    ) == "Unavailable"


def test_actual_zero_relative_performance_preserved():
    row = {
        "relative_strength_percent": 0,
        "relative_strength_label": "SLIGHTLY_OUTPERFORMING",
    }

    assert format_evidence_value(
        row, "relative_strength_percent"
    ) == "0.00 pp"


def test_evidence_preserves_source_and_field_order():
    row = {
        "trend_strength_score": 80,
        "volume_ratio": 1.23456789,
        "stock_return_percent": -2.12345678,
        "strategy_features": {"version": 1},
    }

    before = deepcopy(row)

    fields = (
        "volume_ratio",
        "trend_strength_score",
        "stock_return_percent",
        "strategy_features",
        "nearest_support",
    )

    results = evidence_rows(row, fields)

    assert row == before

    assert [r["Indicator"] for r in results] == [
        "Volume ratio",
        "Trend strength",
        "Stock return",
        "Detailed strategy features",
        "Nearest support",
    ]

    assert results[-1]["Saved value"] == "Unavailable"
