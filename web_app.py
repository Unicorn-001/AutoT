"""Streamlit entry point for the AutoT scanner."""

import logging

import streamlit as st

# Apply before application imports as well as runtime initialization failures.
st.set_option("client.showErrorDetails", "none")

from autot.application.dashboard_navigation import render_navigation
from autot.application.home_display import render_home
from autot.application.scan_display import render_scan_results, render_scan_status
from autot.application.real_trade_journal_display import render_real_trade_journal
from autot.application.paper_display import render_paper_dashboard, render_opportunity_actions
from autot.settings.configuration_manager import ConfigurationManager
from autot.settings.store import SettingsStore
from autot.application.settings_display import render_settings
from autot.runtime import initialize_runtime
from autot.universe.index_definitions import COUNTRIES, INDICES, indices_for_country, normalize_country_index_selection
from autot.universe.providers import UploadedCSVProvider


LOGGER = logging.getLogger(__name__)


def main():
    st.set_page_config(page_title="AutoT", layout="wide")

    from autot.deployment import local
    if not local():
        # Diagnostic-only surface. Never dispatch a saved workspace or initialize stores.
        from autot.application.control_centre_display import render_control_centre
        render_control_centre()
        return

    workspace = render_navigation()
    if workspace == 'Paper Trading Control Centre':
        from autot.application.control_centre_display import render_control_centre
        render_scan_status()
        render_control_centre()
        return

    try:
        initialize_runtime()
        config = ConfigurationManager()
    except (OSError, ValueError, KeyError):
        LOGGER.exception("Unable to initialize AutoT runtime/configuration")
        st.error("Unable to initialize AutoT. Ask the operator to check configuration and AUTOT_DATA_DIR permissions; details are in the server logs.")
        return

    store = SettingsStore()
    active = store.load()
    if store.warning:
        st.warning(store.warning)
    render_scan_status()
    if workspace == "Home":
        render_home()
        return
    if workspace == 'Broker / eToro Demo':
        from autot.application.broker_display import render_broker
        render_broker()
        return
    if workspace == "System Health / Status":
        from autot.application.system_health_display import render_system_health
        render_system_health()
        return
    if workspace == "Research Laboratory":
        from autot.application.signal_intelligence_display import render_signal_intelligence
        render_signal_intelligence()
        return
    if workspace == "Real Trade Journal":
        render_real_trade_journal()
        return
    if workspace == 'Settings':
        render_settings()
        return
    if workspace == "Paper Trading":
        render_paper_dashboard()
        return

    st.header("Market Scanner")
    st.caption("Discover trading opportunities across your selected market.")
    st.caption("Committed field edits are retained across workspace navigation. Reattach CSV uploads when returning.")
    source = st.selectbox("Universe mode", ["Market Index", "Upload CSV"], key="universe_mode")
    definition = None
    benchmark_symbol = "SPY"
    if source == "Market Index":
        market_column, index_column = st.columns(2)
        country = market_column.selectbox("Market", COUNTRIES, index=list(COUNTRIES).index(active.settings.scanner.country), key="market")
        choices = [d.index_id for d in indices_for_country(country)]
        selected_index = normalize_country_index_selection(
            country, st.session_state.get('scanner_index', active.settings.scanner.index))
        if 'scanner_index' in st.session_state and st.session_state['scanner_index'] != selected_index:
            st.session_state['scanner_index'] = selected_index
        index_id = index_column.selectbox(
            "Index", choices, index=choices.index(selected_index),
            format_func=lambda value: INDICES[value].index_name, key="scanner_index",
        )
        definition = INDICES[index_id]
        benchmark_symbol = definition.benchmark_symbol
    else:
        benchmark_symbol = st.selectbox(
            "Benchmark", ["SPY", "^FTSE", "^NSEI"], key="custom_benchmark",
            help="Choose the benchmark for your custom universe. Supply Yahoo-compatible tickers in the CSV.",
        )
    uploaded = None
    if source == "Upload CSV":
        uploaded = st.file_uploader(
            "Universe CSV", type=["csv"], max_upload_size=1,
            help="UTF-8 CSV with a symbol column; up to 1 MB and 10,000 symbols. Processed in memory.",
        )

    with st.expander("Advanced scan settings"):
        first, second, third = st.columns(3)

        period = first.text_input(
            "Backtest period",
            value=active.settings.scanner.history_period,
            key="scanner_period",
            help="Amount of historical data requested, for example 1y or 2y.",
        )

        interval = second.text_input(
            "Interval",
            value=active.settings.scanner.interval,
            key="scanner_interval",
            help="Time represented by each price bar, for example 1d or 1wk.",
        )

        top_n = third.number_input(
            "Number of top stocks",
            min_value=1,
            value=active.settings.scanner.top_ranked_count,
            step=1,
            key="scanner_top_n",
        )

    st.caption(
        f"Scan configuration: {period} history · "
        f"{interval} interval · Top {top_n} stocks"
    )

    submitted = st.button(
        "Run Scan",
        key="scanner_run",
        type="primary",
        width="stretch",
    )

    if submitted:
        if store.warning:
            st.error("Resolve the settings warning in Settings before starting a new scan.")
            return
        settings = {
            "universe": definition.index_id if definition else source, "period": period.strip(),
            "interval": interval.strip(), "top_n": int(top_n), "benchmark_symbol": benchmark_symbol,
        }
        if not all(settings[key] for key in ("period", "interval")):
            st.error("Enter a backtest period and interval.")
            return

        if source == "Upload CSV":
            if uploaded is None:
                st.error("Upload a CSV with a symbol column before running the scan.")
                return
            try:
                # Validate before submitting; only safe,
                # fixed validation messages from this provider reach the browser.
                UploadedCSVProvider(uploaded.getvalue()).load()
            except ValueError as error:
                st.error(str(error))
                return

        from autot.daily_scanner import launch, request_from_state
        request = request_from_state(active)
        request.update(settings)
        request['market'] = definition.market if definition else {'SPY': 'US', '^FTSE': 'UK', '^NSEI': 'IN'}[benchmark_symbol]
        if uploaded is not None:
            request['csv'] = uploaded.getvalue().decode('utf-8-sig')
        try:
            launch(request)
        except Exception:
            LOGGER.exception('Unable to launch scan')
            st.error('Unable to start scan. A scan may already be running; check scanner status.')
        else:
            st.rerun()

    from autot.application.scan_store import ScanStore
    st.button('Refresh scan status/results')
    persisted = ScanStore().latest()
    if persisted is not None:
        st.session_state['scan'] = persisted
        st.caption(f"Displayed results completed: {persisted.get('completed_at', 'Unknown')}")

    saved = st.session_state.get("scan")
    if saved is None:
        return
    render_scan_results(saved)
    render_opportunity_actions(saved)


if __name__ == "__main__":
    main()
