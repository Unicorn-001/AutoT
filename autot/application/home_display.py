"""Read-only overview of saved evidence. Never construct trading services."""
import logging
import sqlite3

import streamlit as st

from autot.application.dashboard_components import (
    advanced_information, count, empty_state, heading, mapping, metrics,
    opportunity_summary, shown, status_indicator, timestamp,
)
from autot.application.dashboard_navigation import shortcut
from autot.application.scan_store import ScanStore
from autot.application.signal_intelligence_reader import SignalIntelligenceReader, ResearchReadError
from autot.application.system_health import snapshot

LOGGER = logging.getLogger(__name__)
READ_ERRORS = (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError, ResearchReadError)


def read_saved(call, label):
    try:
        return call()
    except READ_ERRORS:
        LOGGER.exception('Unable to read Home %s', label)
        st.warning(f'{label} unavailable. Check System Health or server logs.')
        return None


def saved_scan_summary(saved):
    saved = mapping(saved)
    outputs = mapping(saved.get('outputs'))
    symbols, results, opportunities = (outputs.get(key) for key in ('symbols', 'results', 'trade_opportunities'))
    loaded = len(symbols) if isinstance(symbols, list) else None
    analysed = len(results) if isinstance(results, list) and all(isinstance(r, dict) for r in results) else None
    skipped = loaded - analysed if loaded is not None and analysed is not None and loaded >= analysed else None
    valid = isinstance(opportunities, list) and all(isinstance(r, dict) for r in opportunities)
    sides_valid = valid and all(r.get('signal') in ('BUY', 'SELL') for r in opportunities)
    return [('Symbols loaded', loaded), ('Successfully analysed', analysed), ('Skipped / failed', skipped),
            ('Trade opportunities', len(opportunities) if valid else None),
            ('BUY opportunities', sum(r['signal'] == 'BUY' for r in opportunities) if sides_valid else None),
            ('SELL opportunities', sum(r['signal'] == 'SELL' for r in opportunities) if sides_valid else None)]


def render_research():
    st.subheader('Research overview')
    reader = SignalIntelligenceReader()
    summary = None
    for category, label, versions in [('research_runs', 'Historical research', (1, 2)),
                                       ('simulation_runs', 'Simulation research', (1,))]:
        runs = read_saved(lambda: reader.list_runs(category), label)
        supported = [r for r in (runs or []) if r.get('status') == 'COMPLETE'
                     and type(r.get('version')) is int and r['version'] in versions]
        status_indicator(label, 'Saved data available' if supported else 'Unavailable')
        if runs and len(supported) != len(runs):
            st.warning(f'{label} includes incomplete, unsupported or unreadable runs. Inspect Research Laboratory.')
        if supported:
            latest = supported[0]
            st.caption(f"{label} run: {latest['directory']} · {timestamp(latest.get('created_at'))}")
            if category == 'simulation_runs':
                summary = read_saved(lambda: reader.load_summary(category, latest['directory']), 'Research summary')
    by_profile = mapping(summary).get('by_profile')
    profiles = mapping(mapping(summary).get('profiles'))
    names = set(mapping(by_profile)) | set(profiles)
    metrics([('Saved research profiles', len(names) if isinstance(by_profile, dict) or profiles else None)])
    labels = sorted({label for profile in profiles.values()
                     for label in mapping(mapping(profile).get('validation_label'))})
    status_indicator('Forward validation', ', '.join(labels) if labels else None)
    st.caption('Saved cohort labels only; freeze integrity and forward eligibility are not independently verified here. '
               'Historical research does not establish profitability or trading readiness.')
    shortcut('Research Laboratory')


def render_home():
    heading('Trading Overview', 'Your saved opportunities, paper activity and research.')
    st.button('Refresh dashboard', key='home_refresh')
    health = mapping(read_saved(snapshot, 'System health'))
    scanner, paper = mapping(health.get('scanner')), mapping(health.get('paper'))
    latest = mapping(scanner.get('last_run'))
    # Global fragment owns live progress. This timestamped snapshot is read once per app run.
    status_indicator('Latest recorded scan', latest.get('status'))
    st.caption(f"Latest run completed: {timestamp(latest.get('completed_at'))}")
    persisted = read_saved(lambda: ScanStore().latest(), 'Saved scan results')
    saved = mapping(persisted)
    st.subheader('Latest saved results')
    st.caption('Saved results can predate the latest run. This summary refreshes when you refresh or return Home.')
    metrics(saved_scan_summary(saved))
    if not saved:
        empty_state('No saved scan results available.', 'Open Scanner to choose a universe and run a scan.')
    else:
        metadata, settings = mapping(saved.get('universe_metadata')), mapping(saved.get('settings'))
        st.text(f"Saved market: {shown(metadata.get('country') or metadata.get('market') or settings.get('market'))}")
        st.text(f"Saved universe: {shown(metadata.get('index_name') or settings.get('universe'))}")
        st.caption(f"Saved results completed: {timestamp(saved.get('completed_at'))}")
        with st.expander("Saved configuration details"):
            st.text(f"Saved configuration: period {shown(settings.get('period'))} · interval {shown(settings.get('interval'))} · top {shown(settings.get('top_n'))}")
            profile = mapping(mapping(saved.get('settings_state')).get('profile'))
            st.text(f"Saved profile: {shown(profile.get('profile_name'))} · version {shown(profile.get('profile_version'))}")
            st.caption(f"Saved configuration hash: {shown(profile.get('configuration_hash'))}")
        for warning in metadata.get('warnings', []) if isinstance(metadata.get('warnings'), list) else []:
            st.warning(shown(warning))
        if metadata.get('stale'):
            st.warning('Saved universe used stale constituent data.')
        advanced_information('Saved scanner configuration and source metadata',
                             {'settings': settings, 'universe_metadata': metadata, 'profile': profile})
    st.subheader('Latest opportunities')
    opportunities = mapping(saved.get('outputs')).get('trade_opportunities')
    if not isinstance(opportunities, list) or not all(
        isinstance(row, dict) for row in opportunities
    ):
        st.warning('Saved opportunity data unavailable.')
        st.caption('Unavailable does not mean zero trading opportunities.')
    else:
        opportunity_summary(opportunities)
    shortcut('Scanner')

    st.subheader('Paper activity and automation')
    paper_storage = mapping(mapping(mapping(health.get('recovery')).get('databases')).get('paper'))
    paper_unavailable = paper.get('unavailable') or paper_storage.get('state') in ('MISSING', 'ERROR')
    metrics([('Open paper trades', None if paper_unavailable else count(paper.get('open'))),
             ('Pending paper entries', None if paper_unavailable else count(paper.get('pending')))])
    for label, service in [('Automatic scanner', scanner), ('Paper monitor', paper)]:
        configured = service.get('configured')
        status_indicator(label, 'Unavailable' if service.get('unavailable') else service.get('health'), service.get('reason'))
        st.caption(f"Configured: {'Enabled' if configured is True else 'Disabled' if configured is False else 'Unavailable'} · Process: {shown(service.get('process_status'))}")
        needs_review = service.get('health') in (
            'ATTENTION', 'STOPPED', 'HEALTHY_WITH_HOLDS'
        )
        intentionally_disabled = (
            configured is False
            and service.get('health') == 'STOPPED'
        )
        if needs_review and not intentionally_disabled:
            st.warning(f'{label} needs review. Open System Health / Status for details.')
    st.caption(f"Health observed: {timestamp(health.get('checked_at'))}. Enabled settings do not prove a service is running.")
    if health.get('settings_warning'):
        st.warning('Monitoring configuration is unverified. Review the settings warning.')
    recovery = mapping(health.get('recovery'))
    if recovery.get('recovery_required') or recovery.get('errors'):
        st.warning('Operational diagnostics require attention. Open System Health / Status.')
    if mapping(health.get('backup')).get('warning'):
        st.warning('Backup status needs attention. Open System Health / Status.')
    if count(paper.get('outstanding_reviews')):
        st.warning('Paper trades have outstanding review warnings.')
    shortcut('Paper Trading')
    shortcut('System Health / Status')
    shortcut('Settings')
    render_research()
