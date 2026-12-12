"""Regression tests for Dashboard V2 presentation."""

import pytest
from streamlit.testing.v1 import AppTest

from autot.application.dashboard_components import display_price
from autot.application import home_display
from autot.application.scan_store import ScanStore
from pathlib import Path

APP = str(Path(__file__).resolve().parents[1] / "web_app.py")


@pytest.mark.parametrize("value, expected", [
    (438.3699951171875, "438.37"),
    (429.60259521484, "429.60"),
    (25.0, "25.00"),
    (0.00025, "0.00025"),
    (None, "Unavailable"),
    (float("nan"), "Unavailable"),
    (float("inf"), "Unavailable"),
    (-10, "Unavailable"),
    (True, "Unavailable"),
    (0, "Unavailable"),
    ("invalid", "Unavailable"),
    ("123.456", "123.46"),
    (1234.567, "1,234.57"),
    ("", "Unavailable"),
])
def test_display_price(value, expected):
    assert display_price(value) == expected


@pytest.mark.parametrize("opportunities", [
    None,
    "invalid",
    [None],
])
def test_missing_opportunities_are_not_zero(monkeypatch, opportunities):
    monkeypatch.setattr(
        ScanStore, "latest",
        lambda self: {
            "outputs": {
                "trade_opportunities": opportunities
            }
        }
    )

    app = AppTest.from_file(APP).run()

    assert not app.exception

    values = {m.label: m.value for m in app.metric}

    assert values["Trade opportunities"] == "Unavailable"

    assert any(
        "Saved opportunity data unavailable" in w.value
        for w in app.warning
    )


def test_valid_empty_opportunities(monkeypatch):
    monkeypatch.setattr(
        ScanStore, "latest",
        lambda self: {
            "outputs": {"trade_opportunities": []}
        }
    )

    app = AppTest.from_file(APP).run()

    assert not app.exception

    values = {m.label: m.value for m in app.metric}

    assert values["Trade opportunities"] == "0"

    assert not any(
        "Saved opportunity data unavailable" in w.value
        for w in app.warning
    )


@pytest.mark.parametrize("configured, expected_warning", [
    (False, False),
    (True, True),
])
def test_stopped_scanner_warning(
    monkeypatch, configured, expected_warning
):
    monkeypatch.setattr(
        home_display, "snapshot",
        lambda: {
            "scanner": {
                "configured": configured,
                "health": "STOPPED",
                "process_status": "NOT DETECTED",
            }
        }
    )

    app = AppTest.from_file(APP).run()

    assert not app.exception

    warning_found = any(
        "Automatic scanner needs review" in w.value
        for w in app.warning
    )

    assert warning_found == expected_warning
