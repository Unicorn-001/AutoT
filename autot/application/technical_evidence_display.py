"""Read-only human-readable projections of saved technical evidence."""

from decimal import Decimal, DecimalException

import streamlit as st

from autot.application.dashboard_components import display_price


UNAVAILABLE = "Unavailable"

FIELD_LABELS = {
    "ema_rsi_signal": "EMA / RSI signal",
    "macd_signal": "MACD signal",
    "bollinger_signal": "Bollinger Bands signal",
    "breakout_signal": "Breakout signal",
    "supertrend_signal": "Supertrend signal",
    "strategy_features": "Detailed strategy features",
    "market_regime": "Market regime",
    "trend_strength_score": "Trend strength",
    "trend_strength_label": "Trend classification",
    "volume_ratio": "Volume ratio",
    "volume_strength_score": "Volume strength",
    "volume_strength_label": "Volume classification",
    "volume_confirmed": "Volume confirmation",
    "nearest_support": "Nearest support",
    "nearest_resistance": "Nearest resistance",
    "distance_to_support_percent": "Distance to support",
    "distance_to_resistance_percent": "Distance to resistance",
    "support_resistance_score": "Support / resistance score",
    "support_resistance_label": "Support / resistance classification",
    "breakout_confirmation_score": "Breakout confirmation score",
    "stock_return_percent": "Stock return",
    "benchmark_return_percent": "Benchmark return",
    "relative_strength_percent": "Relative performance difference",
    "relative_strength_score": "Relative strength score",
    "relative_strength_label": "Relative strength classification",
    "risk_reward_ratio": "Saved risk/reward ratio",
    "quantity": "Saved quantity",
    "position_value": "Saved position value",
    "max_loss": "Saved maximum loss",
    "buy_votes": "BUY votes",
    "sell_votes": "SELL votes",
    "hold_votes": "HOLD votes",
    "buy_score": "BUY weighted score",
    "sell_score": "SELL weighted score",
    "hold_score": "HOLD weighted score",
    "score": "Historical score",
    "profit_loss": "Historical profit / loss",
    "return_percent": "Historical return",
    "max_drawdown": "Saved maximum drawdown",
    "win_rate": "Historical win rate",
    "total_trades": "Historical trade count",
}

BOUNDED_SCORES = {
    "trend_strength_score",
    "volume_strength_score",
    "relative_strength_score",
    "support_resistance_score",
}

VOLUME_FIELDS = {
    "volume_ratio",
    "volume_strength_score",
    "volume_confirmed",
}

RELATIVE_FIELDS = {
    "stock_return_percent",
    "benchmark_return_percent",
    "relative_strength_percent",
    "relative_strength_score",
}

SUPPORT_FIELDS = {
    "nearest_support",
    "nearest_resistance",
    "distance_to_support_percent",
    "distance_to_resistance_percent",
    "support_resistance_score",
}

PERCENT_FIELDS = {
    "stock_return_percent",
    "benchmark_return_percent",
    "distance_to_support_percent",
    "distance_to_resistance_percent",
    "return_percent",
    "win_rate",
}

COUNT_FIELDS = {
    "buy_votes",
    "sell_votes",
    "hold_votes",
    "total_trades",
}

MISSING_DATA_LABELS = {
    "INSUFFICIENT_DATA",
    "NO_VOLUME_DATA",
    "NO_CLOSE_DATA",
    "NO_HIGH_DATA",
    "NO_LOW_DATA",
    "INVALID_START_PRICE",
    "INVALID_CLOSE_PRICE",
}


def finite_number(value):
    if value is None or isinstance(value, bool):
        return None

    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (DecimalException, ValueError, TypeError):
        return None


def decimal_text(value):
    if value == 0:
        return "0.00"

    if value.copy_abs() < Decimal("0.01"):
        return format(value, ".3g")

    return format(value, ",.2f")


def missing_measurement(row, field):
    groups = (
        ({"trend_strength_score"}, "trend_strength_label"),
        (VOLUME_FIELDS, "volume_strength_label"),
        (RELATIVE_FIELDS, "relative_strength_label"),
        (SUPPORT_FIELDS, "support_resistance_label"),
    )

    for fields, label_field in groups:
        label = row.get(label_field)

        if (
            field in fields
            and isinstance(label, str)
            and label in MISSING_DATA_LABELS
        ):
            return True

    distance_levels = {
        "distance_to_support_percent": "nearest_support",
        "distance_to_resistance_percent": "nearest_resistance",
    }

    if field in distance_levels:
        level = finite_number(row.get(distance_levels[field]))

        if level is None or level <= 0:
            return True

    return False


def format_evidence_value(row, field):
    value = row.get(field)

    if value is None or missing_measurement(row, field):
        return UNAVAILABLE

    if field == "strategy_features":
        return "See complete original evidence"

    if field == "volume_confirmed":
        if type(value) is not bool:
            return UNAVAILABLE
        return "Yes" if value else "No"

    if field.endswith("_signal"):
        return value if value in ("BUY", "SELL", "HOLD") else UNAVAILABLE

    if field.endswith("_label") or field == "market_regime":
        if not isinstance(value, str) or not value.strip():
            return UNAVAILABLE
        return value.replace("_", " ").capitalize()

    number = finite_number(value)

    if number is None:
        return UNAVAILABLE

    if field in BOUNDED_SCORES:
        if not Decimal("0") <= number <= Decimal("100"):
            return UNAVAILABLE
        return decimal_text(number) + " / 100"

    if field in COUNT_FIELDS:
        if number < 0 or number != number.to_integral_value():
            return UNAVAILABLE
        return format(number, ",.0f")

    if field in ("nearest_support", "nearest_resistance"):
        return display_price(number) if number > 0 else UNAVAILABLE

    if field == "volume_ratio":
        return decimal_text(number) + "x" if number >= 0 else UNAVAILABLE

    if field == "relative_strength_percent":
        return decimal_text(number) + " pp"

    if field in PERCENT_FIELDS:
        if field.startswith("distance_to_") and number < 0:
            return UNAVAILABLE

        if field == "win_rate" and not 0 <= number <= 100:
            return UNAVAILABLE

        return decimal_text(number) + "%"

    if field in {
        "risk_reward_ratio", "quantity", "position_value",
        "max_loss", "buy_score", "sell_score", "hold_score",
    } and number < 0:
        return UNAVAILABLE

    # No currency or percentage units inferred for unverified fields.
    return decimal_text(number)


def evidence_rows(row, fields):
    return [
        {
            "Indicator": FIELD_LABELS.get(
                field, field.replace("_", " ").capitalize()
            ),
            "Saved value": format_evidence_value(row, field),
        }
        for field in fields
    ]


def render_technical_evidence(row, fields):
    """Present existing evidence without modifying the saved record."""
    st.table(evidence_rows(row, fields))

    if "trend_strength_score" in fields:
        st.caption(
            "The trend-strength score rewards upward moving-average "
            "relationships and ADX strength. A low score does not "
            "necessarily imply a weak downward trend."
        )

    if "buy_votes" in fields:
        st.caption(
            "Vote counts and confidence-weighted scores are different. "
            "The consensus is based on weighted scores, not a simple "
            "majority of votes."
        )

    if "relative_strength_percent" in fields:
        st.caption(
            "Relative performance difference is measured in percentage "
            "points (pp), not a probability or a price ratio."
        )

    if "nearest_support" in fields:
        st.caption(
            "An unavailable support or resistance level means that no "
            "usable level is recorded. It is not a price of zero."
        )

    if "max_drawdown" in fields:
        st.caption(
            "Maximum drawdown is shown as the original saved measure. "
            "Its unit is not inferred."
        )
