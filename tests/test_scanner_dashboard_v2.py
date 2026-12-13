"""Scanner V2 configuration and navigation contracts."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from autot import daily_scanner
from autot.application.scan_store import ScanStore


APP = str(Path(__file__).resolve().parents[1] / "web_app.py")


def test_unsubmitted_scanner_inputs_survive_navigation(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Editing or navigating must not launch a scan")

    monkeypatch.setattr(daily_scanner, "launch", forbidden)

    app = AppTest.from_file(APP).run()
    app.button(key="nav:Scanner").click().run()

    assert not app.exception

    app.selectbox(key="market").set_value("India").run()
    app.selectbox(key="scanner_index").set_value("nifty100").run()
    app.text_input(key="scanner_period").set_value("2y").run()
    app.text_input(key="scanner_interval").set_value("1wk").run()
    app.number_input(key="scanner_top_n").set_value(12).run()

    for workspace in ("Home", "Settings", "Paper Trading", "Scanner"):
        app.button(key="nav:" + workspace).click().run()
        assert not app.exception

    assert app.selectbox(key="market").value == "India"
    assert app.selectbox(key="scanner_index").value == "nifty100"
    assert app.text_input(key="scanner_period").value == "2y"
    assert app.text_input(key="scanner_interval").value == "1wk"
    assert app.number_input(key="scanner_top_n").value == 12

    assert not ScanStore().runs()


@pytest.mark.parametrize("value, expected", [
    (83.33333, "83.33"),
    (70.65, "70.65"),
    (2, "2.00"),
    (0, "0.00"),
    (None, "Unavailable"),
    (float("nan"), "Unavailable"),
    (float("inf"), "Unavailable"),
    (-1, "Unavailable"),
    (True, "Unavailable"),
    ("invalid", "Unavailable"),
])
def test_display_score(value, expected):
    from autot.application.scan_display import display_score

    assert display_score(value) == expected
