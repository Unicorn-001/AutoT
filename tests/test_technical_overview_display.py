"""Regression contracts for the visual technical overview."""

from copy import deepcopy
from decimal import Decimal

import pytest

from streamlit.testing.v1 import AppTest

from autot.application.technical_overview_display import (
    saved_score,
    saved_votes,
)


@pytest.mark.parametrize("value,expected", [
    (0, Decimal("0")),
    (50, Decimal("50")),
    (81.92, Decimal("81.92")),
    (100, Decimal("100")),
    (-1, None),
    (101, None),
    (None, None),
    (True, None),
    ("invalid", None),
    (float("nan"), None),
    (float("inf"), None),
])
def test_saved_score_validation(value, expected):
    row = {"trend_strength_score": value}

    assert saved_score(
        row, "trend_strength_score"
    ) == expected


@pytest.mark.parametrize("field,label_field,label", [
    (
        "volume_strength_score",
        "volume_strength_label",
        "INSUFFICIENT_DATA",
    ),
    (
        "volume_strength_score",
        "volume_strength_label",
        "NO_VOLUME_DATA",
    ),
    (
        "relative_strength_score",
        "relative_strength_label",
        "INVALID_START_PRICE",
    ),
    (
        "relative_strength_score",
        "relative_strength_label",
        "NO_CLOSE_DATA",
    ),
    (
        "support_resistance_score",
        "support_resistance_label",
        "INSUFFICIENT_DATA",
    ),
])
def test_missing_score_is_not_zero(
    field, label_field, label
):
    row = {
        field: 0,
        label_field: label,
    }

    assert saved_score(row, field) is None


def test_valid_votes():
    row = {
        "buy_votes": 6,
        "hold_votes": 4,
        "sell_votes": 0,
    }

    assert saved_votes(row) == {
        "BUY": 6,
        "HOLD": 4,
        "SELL": 0,
    }


def test_zero_votes_are_preserved():
    assert saved_votes({
        "buy_votes": 0,
        "hold_votes": 0,
        "sell_votes": 0,
    }) == {
        "BUY": 0,
        "HOLD": 0,
        "SELL": 0,
    }


@pytest.mark.parametrize("value", [
    None, -1, 1.5, True, "invalid",
    float("nan"), float("inf"),
])
def test_invalid_votes(value):
    assert saved_votes({
        "buy_votes": value,
        "hold_votes": 4,
        "sell_votes": 0,
    }) is None


def test_missing_votes_not_assumed_zero():
    assert saved_votes({
        "buy_votes": 6,
        "hold_votes": 4,
    }) is None


def overview_app(row):
    from autot.application.technical_overview_display import (
        render_technical_overview,
    )

    render_technical_overview(row)


def test_overview_renders_saved_evidence():
    row = {
        "trend_strength_score": 100,
        "volume_strength_score": 50,
        "relative_strength_score": 100,
        "support_resistance_score": 85,
        "buy_votes": 6,
        "hold_votes": 4,
        "sell_votes": 0,
        "buy_score": 4.9,
        "hold_score": 1.95,
        "sell_score": 0,
        "return_percent": 25.33,
        "win_rate": 16.67,
        "total_trades": 6,
    }

    before = deepcopy(row)

    app = AppTest.from_function(
        overview_app, args=(row,)
    ).run()

    assert not app.exception

    metrics = {
        metric.label: metric.value
        for metric in app.metric
    }

    assert metrics["BUY votes"] == "6"
    assert metrics["HOLD votes"] == "4"
    assert metrics["SELL votes"] == "0"
    assert metrics["BUY"] == "4.90"
    assert metrics["Historical return"] == "25.33%"
    assert metrics["Win rate"] == "16.67%"

    assert len(app.get("progress")) == 4

    assert row == before


def test_empty_overview_renders_safely():
    app = AppTest.from_function(
        overview_app, args=({},)
    ).run()

    assert not app.exception
    assert len(app.get("progress")) == 0

    assert all(
        metric.value == "Unavailable"
        for metric in app.metric
    )


def test_missing_volume_score_has_no_progress_bar():
    row = {
        "trend_strength_score": 100,
        "volume_strength_score": 0,
        "volume_strength_label": "INSUFFICIENT_DATA",
    }

    app = AppTest.from_function(
        overview_app, args=(row,)
    ).run()

    assert not app.exception
    assert len(app.get("progress")) == 1

    assert "Volume strength: Unavailable" in [
        item.value for item in app.text
    ]


@pytest.mark.parametrize('votes', [
    {'buy_votes': 6, 'hold_votes': 4, 'sell_votes': 0},
    {'buy_votes': 0, 'hold_votes': 1, 'sell_votes': 9},
])
def test_vote_chart_exact_labels_and_distribution(votes):
    from autot.application.technical_overview_display import vote_chart
    before = deepcopy(votes)
    spec = vote_chart(votes)
    points = spec['data']['values']
    assert [p['side'] for p in points] == ['BUY', 'HOLD', 'SELL']
    for point in points:
        count = votes[point['side'].lower() + '_votes']
        assert point['count'] == str(count)
        assert point['share'] == count / sum(votes.values())
    assert spec['layer'][1]['encoding']['text']['field'] == 'count'
    assert votes == before
    app = AppTest.from_function(overview_app, args=(votes,)).run()
    assert not app.exception
    assert len(app.get('vega_lite_chart')) == 1


@pytest.mark.parametrize('votes,message', [
    ({'buy_votes': 0, 'hold_votes': 0, 'sell_votes': 0}, 'All recorded votes are zero'),
    ({'buy_votes': 4, 'hold_votes': 0}, 'counts are incomplete or invalid'),
    ({'buy_votes': -1, 'hold_votes': 0, 'sell_votes': 1}, 'counts are incomplete or invalid'),
])
def test_no_misleading_vote_distribution(votes, message):
    from autot.application.technical_overview_display import vote_chart
    assert vote_chart(votes) is None
    app = AppTest.from_function(overview_app, args=(votes,)).run()
    assert not app.exception and not app.get('vega_lite_chart')
    assert any(message in c.value for c in app.caption)


def test_trend_sentinel_and_unbounded_history():
    row = dict(trend_strength_score=0, trend_strength_label='INSUFFICIENT_DATA',
               score=250, return_percent=150, win_rate=0, total_trades=0)
    app = AppTest.from_function(overview_app, args=(row,)).run()
    assert not app.exception and not app.get('progress')
    assert {m.label: m.value for m in app.metric}['Historical return'] == '150.00%'
    assert {m.label: m.value for m in app.metric}['Win rate'] == '0.00%'
    assert 'Historical trade count: 0' in [t.value for t in app.text]
