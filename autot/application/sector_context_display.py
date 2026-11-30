"""Explicit assessment action; rerenders only read saved evidence."""
from datetime import datetime, timezone
import json
import sqlite3

import streamlit as st

from autot.broad_market_context.precision import display

from autot.broad_market_context.service import timestamp
from autot.broad_market_context.sessions import freshness, saved_calendar
from autot.sector_context.store import SectorStore, assess_opportunity


def render_sector_context(run_id, index):
    st.markdown('**Sector Context**')
    st.caption('Advisory only. Does not approve, reject, resize, cancel or submit trades. '
               'US sector ETF proxies; Yahoo observations are not executable quotes.')
    key = f'sector_context_{run_id}_{index}'
    try:
        store = SectorStore()
        if st.button('Assess sector context', key=key + '_assess'):
            with st.spinner('Collecting sector observations…'):
                assess_opportunity(run_id, index, store=store)
        history = store.history(run_id, str(index))
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        st.error('Sector evidence could not be loaded or saved. Other AutoT workflows remain available.')
        return
    if not history:
        st.caption('No sector assessment yet. Assess explicitly to collect forward evidence.')
        return
    a = history[0]
    mapping, relative = a['mapping'], a['relative_performance']
    st.write(f"Stock sector: {mapping['sector']} · Reference ETF: {mapping['etf'] or 'UNKNOWN'}")
    st.write(f"Absolute sector direction: {a['sector_observation']['state']} · "
             f"Relative to SPY: {relative['classification']} · Trade alignment: {a['alignment']}")
    st.caption(f"Classification source: {mapping['source']} · Retrieved: {mapping['classified_at']}")
    st.caption(f"Assessment: {a['assessed_at']} · Provider: {a['provider']} · Rules: {a['rule_version']}")
    st.write(f"Sector daily change: {display(relative, 'sector_change_percent')}% · "
             f"SPY daily change: {display(relative, 'spy_change_percent')}% · "
             f"Difference: {display(relative, 'difference_percentage_points')} percentage points")
    now, calendar = datetime.now(timezone.utc), saved_calendar(a.get('calendar'))
    rows = []
    for c in (a['sector_observation'], a['spy_observation']):
        current = freshness(timestamp(c['timestamp']), c['observation_kind'], now,
                            a['configuration']['max_age_seconds'], calendar, symbol=c['symbol']) if calendar else 'UNKNOWN'
        rows.append(dict(component=c['symbol'], state=c['state'], price=display(c, 'price'), prior_close=display(c, 'prior_close'),
                         daily_change_percent=display(c, 'daily_change_percent'), timestamp=c['timestamp'],
                         observation_session=c['observation_session'], prior_close_session=c['prior_close_session'],
                         observation_kind=c['observation_kind'], source=c['source'], availability=c['availability'],
                         freshness_at_assessment=c['freshness'], freshness_now=current))
    st.dataframe(rows, hide_index=True)
    st.caption('Exact decimal values are shown where available; fractions denote exact repeating ratios. '
               'Legacy assessments retain their saved values and classifications.')
    st.caption('Saved states describe assessment time, not signal time or the current market. '
               'Outperformance can still mean a falling sector. Opposite absolute direction opposes the trade; '
               'neutral direction or conflicting relative strength is mixed. Missing or incompatible evidence is unknown. '
               'The default session calendar is weekday-only; holidays require overrides.')
    for reason in a['reason_codes']:
        st.write(reason)
    st.download_button('Download sector evidence', json.dumps(a, indent=2),
                       file_name=f"sector-{a['assessment_id']}.json", mime='application/json', key=key + '_download')
