"""Visual overview of saved evidence. No trading calculations."""

import streamlit as st

from autot.application.technical_evidence_display import (
    finite_number,
    missing_measurement,
    format_evidence_value,
)


SCORE_FIELDS = (
    ("Trend strength", "trend_strength_score"),
    ("Volume strength", "volume_strength_score"),
    ("Relative strength", "relative_strength_score"),
    ("Support / resistance", "support_resistance_score"),
)


def saved_score(row, field):
    if missing_measurement(row, field):
        return None

    value = finite_number(row.get(field))

    if value is None or not 0 <= value <= 100:
        return None

    return value


def saved_votes(row):
    votes = {}

    for side in ("BUY", "HOLD", "SELL"):
        value = finite_number(
            row.get(side.lower() + "_votes")
        )

        if (
            value is None
            or value < 0
            or value != value.to_integral_value()
        ):
            return None

        votes[side] = int(value)

    return votes


def vote_chart(row):
    """Plot complete, positive vote totals only; preserve exact counts as labels."""
    votes = saved_votes(row)
    if votes is None or not sum(votes.values()):
        return None
    total = sum(votes.values())
    points = [dict(side=side, share=count / total, count=str(count))
              for side, count in votes.items()]
    return {
        "height": 90,
        "data": {"values": points},
        "encoding": {
            "y": {"field": "side", "type": "nominal", "sort": ["BUY", "HOLD", "SELL"], "title": None},
            "x": {"field": "share", "type": "quantitative", "scale": {"domain": [0, 1]},
                  "axis": {"format": "%", "title": "Share of recorded votes"}},
        },
        "layer": [
            {"mark": {"type": "bar", "color": "#4477AA"}},
            {"mark": {"type": "text", "align": "left", "dx": 5},
             "encoding": {"text": {"field": "count"}}},
        ],
        "config": {"view": {"stroke": None}},
    }


def render_technical_overview(row):
    st.markdown("**Technical overview**")

    with st.container(border=True):
        for label, field in SCORE_FIELDS:
            value = saved_score(row, field)

            if value is None:
                st.text(f"{label}: Unavailable")
            else:
                st.progress(
                    float(value / 100),
                    text=f"{label}: {value:.2f} / 100",
                )

        st.caption(
            "Saved engine scores, not probabilities of profit. "
            "Trend strength rewards upward moving-average relationships."
        )

    with st.container(border=True):
        st.markdown("**Strategy consensus**")

        votes = saved_votes(row)

        for column, side in zip(
            st.columns(3), ("BUY", "HOLD", "SELL")
        ):
            field = side.lower() + "_votes"

            column.metric(
                side + " votes",
                format_evidence_value(row, field),
            )

        if votes is not None:
            total = sum(votes.values())
            st.caption(f"Total recorded votes: {total}")
            if total:
                st.vega_lite_chart(vote_chart(row), width="stretch")
            else:
                st.caption("All recorded votes are zero; no vote distribution is established.")
        else:
            st.caption("Vote distribution unavailable: counts are incomplete or invalid. Missing votes are not HOLD or zero.")

        st.caption("Confidence-weighted scores")

        for column, side in zip(
            st.columns(3), ("BUY", "HOLD", "SELL")
        ):
            column.metric(
                side,
                format_evidence_value(
                    row, side.lower() + "_score"
                ),
            )

        st.caption(
            "The consensus engine uses weighted scores, "
            "not vote counts alone."
        )

    with st.container(border=True):
        st.markdown("**Historical performance**")

        for column, (label, field) in zip(
            st.columns(2),
            (
                ("Historical return", "return_percent"),
                ("Win rate", "win_rate"),
            ),
        ):
            column.metric(
                label,
                format_evidence_value(row, field),
            )

        count = format_evidence_value(row, "total_trades")

        st.text(f"Historical trade count: {count}")

        st.caption(
            "Recorded backtest evidence only. "
            "Not expected returns or future win probabilities."
        )

    st.caption(
        "Open Understand this opportunity below "
        "for complete technical tables and explanations."
    )
