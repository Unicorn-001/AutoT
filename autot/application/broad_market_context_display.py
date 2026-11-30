"""Explicit observation action; no execution or admission controls."""
import json
import sqlite3
from datetime import datetime, timezone

import streamlit as st

from autot.broad_market_context.precision import display

from autot.broad_market_context.store import BroadMarketStore, assess_opportunity
from autot.broad_market_context.service import timestamp
from autot.broad_market_context.sessions import freshness, saved_calendar


def render_broad_market_context(run_id, index):
    st.markdown('**Broad Market Context · SPY / QQQ / VIX**')
    st.caption('Advisory only. Does not approve, reject, resize, cancel or submit trades. '
               'US broad-market context; Yahoo minute/daily closes, not executable quotes.')
    key = f'broad_market_{run_id}_{index}'
    try:
        store = BroadMarketStore()
        if st.button('Assess broad market', key=key + '_assess'):
            with st.spinner('Collecting broad-market observations…'):
                assess_opportunity(run_id, index, store=store)
        history = store.history(run_id, str(index))
    except (ValueError, OSError, sqlite3.Error, KeyError):
        st.error('Broad-market evidence could not be loaded or saved. Other AutoT workflows remain available.')
        return
    if not history:
        st.caption('No broad-market assessment yet. Assess explicitly to collect forward evidence.')
        return
    a = history[0]
    st.write(f"Market regime: {a['market_regime']} · Trade alignment: {a['alignment']}")
    st.caption(f"Saved assessment: {a['assessed_at']} · Provider: {a['provider']} · Rules: {a['rule_version']}")
    rows = []
    now = datetime.now(timezone.utc)
    for symbol, c in a['components'].items():
        stamp = timestamp(c['timestamp'])
        age = (now - stamp).total_seconds() if stamp else None
        calendar = saved_calendar(a.get('calendar'))
        current_freshness = freshness(stamp, c.get('observation_kind'), now,
                                      a['configuration']['max_age_seconds'], calendar, symbol=symbol) if calendar else 'UNKNOWN'
        rows.append(dict(component=symbol, state=c['state'], price=display(c, 'price'), prior_close=display(c, 'prior_close'),
                         daily_change_percent=display(c, 'daily_change_percent'), availability=c['availability'],
                         freshness_at_assessment=c['freshness'], freshness_now=current_freshness,
                         timestamp=c['timestamp'], observation_age_seconds=age, source=c['source'],
                         observation_kind=c.get('observation_kind', 'legacy'),
                         price_source=c.get('price_source'), prior_close_source=c.get('prior_close_source'),
                         prior_close_session=c.get('prior_close_session')))
    st.dataframe(rows, hide_index=True)
    st.caption('Exact decimal values are shown where available; fractions denote exact repeating ratios. '
               'Legacy assessments retain their saved values and classifications.')
    st.caption('States above are saved observations, not a refreshed market view. '
               'VIX RISING means rising volatility; FALLING means falling volatility.')
    if a.get('calendar'):
        st.caption('Prior close is the completed daily close preceding the observation’s session. '
                   'RECENT_SESSION can participate outside regular hours until the next expected session opens.')
        st.caption('Session relevance uses the recorded calendar. Default SessionCalendar is a weekday '
                   'fallback with overrides, without an authoritative holiday feed. Missing expected sessions are not skipped.')
    else:
        st.caption('Legacy assessment: prior reference/freshness retain their original saved meaning. '
                   'No session calendar was recorded; current session relevance is UNKNOWN.')
    for reason in a['reason_codes']:
        st.write(reason)
    st.download_button('Download broad-market evidence', json.dumps(a, indent=2),
                       file_name=f"broad-market-{a['assessment_id']}.json", mime='application/json', key=key + '_download')
