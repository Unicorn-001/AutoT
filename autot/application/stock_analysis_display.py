"""Individual saved-opportunity presentation. Never runs analysis or execution."""
from decimal import Decimal, DecimalException, localcontext
import hashlib
import json
import math

import streamlit as st

from autot.application.dashboard_components import mapping, shown, timestamp


def number(value):
    """Finite saved number, including zero; booleans are not measurements."""
    if value is None or isinstance(value, bool):
        return None
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (DecimalException, ValueError, TypeError):
        return None


def qualification_threshold(saved):
    settings = mapping(saved.get('settings'))
    if 'quality_threshold' in settings:
        return number(settings['quality_threshold'])
    monitoring = mapping(mapping(mapping(saved.get('settings_state')).get('settings')).get('monitoring'))
    if 'daily_scan_quality_threshold' in monitoring:
        return number(monitoring['daily_scan_quality_threshold'])
    # Legacy scanner qualification used this fixed minimum. No current settings read.
    return Decimal('70')


def trade_levels(row):
    """Display-only geometry in original quote units; no inferred risk/reward."""
    side = row.get('signal')
    prices = [number(row.get(key)) for key in ('entry_price', 'stop_loss', 'take_profit')]
    if side not in ('BUY', 'SELL') or any(p is None or p <= 0 for p in prices):
        return None
    entry, stop, target = prices
    if not (stop < entry < target if side == 'BUY' else target < entry < stop):
        return None
    ordered = [('Stop loss', stop), ('Reference', entry), ('Target', target)] if side == 'BUY' else [
        ('Target', target), ('Reference', entry), ('Stop loss', stop)]
    # Vega uses binary floats. Suppress geometry if conversion loses ordering,
    # underflows or overflows, while retaining the exact source in evidence.
    floats = [float(p) for _, p in ordered]
    if not all(math.isfinite(p) and p > 0 for p in floats) or not floats[0] < floats[1] < floats[2]:
        return None
    try:
        with localcontext() as context:
            context.prec = 50
            stop_change = (stop - entry) / entry * 100
            target_change = (target - entry) / entry * 100
    except DecimalException:
        return None
    return dict(levels=ordered, stop_change=stop_change, target_change=target_change)


def trade_chart(levels):
    """A shared quantitative price axis makes spacing reflect the saved levels."""
    points = [{'level': label, 'price': float(price), 'saved_price': str(price)}
              for label, price in levels['levels']]
    return {
        'height': 100,
        'data': {'values': points},
        'encoding': {'x': {'field': 'price', 'type': 'quantitative',
                           'scale': {'zero': False}, 'title': 'Historical price (scanner quote units)'},
                     'y': {'value': 45}},
        'layer': [
            {'mark': {'type': 'line', 'color': '#888888'}},
            {'mark': {'type': 'point', 'filled': True, 'size': 90},
             'encoding': {'tooltip': [{'field': 'level'}, {'field': 'saved_price', 'title': 'Saved price'}]}},
            {'mark': {'type': 'text', 'dy': -18}, 'encoding': {'text': {'field': 'level'}}},
        ],
    }


def analysis_identity(saved, rows):
    """Bind selection to its saved snapshot, including legacy scans without an ID."""
    payload = {key: saved.get(key) for key in ('scan_run_id', 'completed_at', 'settings', 'settings_state', 'universe_metadata')}
    payload['opportunities'] = rows
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def evidence(row, fields):
    values = {field: row[field] for field in fields if field in row and row[field] is not None}
    if values:
        st.json(values)
    else:
        st.caption('Unavailable — this evidence was not saved.')


def render_stock_analysis(saved, rows):
    from autot.application.scan_display import display_score, qualification_explanation, render_opportunity_card

    if not rows:
        return
    st.subheader('Individual Stock Analysis')
    identity = analysis_identity(saved, rows)
    remembered = st.session_state.get('stock_analysis_selection', {})
    index = remembered.get('index', 0) if remembered.get('identity') == identity else 0
    if type(index) is not int or not 0 <= index < len(rows):
        index = 0
    selected = st.selectbox('Inspect saved opportunity', range(len(rows)), index=index,
                            format_func=lambda i: f"{i + 1}. {shown(rows[i].get('symbol'))} · {shown(rows[i].get('signal'))}",
                            key='stock_analysis:' + identity)
    st.session_state['stock_analysis_selection'] = {'identity': identity, 'index': selected}
    row = rows[selected]
    metadata, settings = mapping(saved.get('universe_metadata')), mapping(saved.get('settings'))
    profile = mapping(mapping(saved.get('settings_state')).get('profile'))
    st.caption(f"Saved scan: {timestamp(saved.get('completed_at'))} · Market: {shown(metadata.get('country') or metadata.get('market'))} · "
               f"Universe: {shown(metadata.get('index_name') or settings.get('universe'))}")
    st.caption(f"Saved profile: {shown(profile.get('profile_name'))} · Version: {shown(profile.get('profile_version'))} · "
               f"Configuration: {shown(profile.get('configuration_hash'))}")
    render_opportunity_card(row)
    for column, (label, field) in zip(st.columns(2), [('Confidence', 'confidence'), ('Agreement', 'agreement')]):
        value = display_score(row.get(field))
        column.caption(label)
        column.text(value + '%' if value != 'Unavailable' else value)
    st.caption('Confidence and agreement are saved analysis measures, not probabilities of profit.')

    st.markdown('**Proposed trade setup**')
    levels = trade_levels(row)
    if levels is None:
        st.info('Trade-level visualisation unavailable: prices or direction are missing, invalid, inconsistent, or cannot be plotted reliably.')
    else:
        st.vega_lite_chart(trade_chart(levels), width='stretch')
        st.text('Lower to higher price: ' + ' < '.join(label for label, _ in levels['levels']))
        for label, field in [('Stop', 'stop_change'), ('Target', 'target_change')]:
            change = levels[field]
            st.text(f'{label} distance: {abs(change):.2f}% · {"below" if change < 0 else "above"} reference ({change:+.2f}%)')
    st.caption('Proposed historical price levels, not guaranteed execution or exit prices. '
               'A saved signal does not establish actionability at the current market price.')

    with st.expander('Understand this opportunity'):
        st.markdown('**Why this stock qualified**')
        st.write(qualification_explanation(row, qualification_threshold(saved)))
        st.caption('Recorded evidence only; these values do not establish a causal explanation or future performance.')
        if not row.get('decision_reason'):
            st.caption('A complete decision explanation is unavailable in this saved record.')
        else:
            st.text('Saved decision reason: ' + str(row['decision_reason']))
        st.markdown('**Technical analysis — saved strategy signals**')
        evidence(row, ('ema_rsi_signal', 'macd_signal', 'bollinger_signal', 'breakout_signal', 'supertrend_signal', 'strategy_features'))
        st.caption('Strategy signals are not raw indicator readings. Candle history and raw RSI/MACD readings are unavailable in standard saved scan rows.')
        st.markdown('**Trend and momentum**')
        evidence(row, ('market_regime', 'trend_strength_score', 'trend_strength_label', 'volume_ratio',
                       'volume_strength_score', 'volume_strength_label', 'volume_confirmed', 'nearest_support',
                       'nearest_resistance', 'distance_to_support_percent', 'distance_to_resistance_percent',
                       'support_resistance_score', 'support_resistance_label', 'breakout_confirmation_score',
                       'stock_return_percent', 'benchmark_return_percent', 'relative_strength_percent',
                       'relative_strength_score', 'relative_strength_label'))
        st.markdown('**Market, broad-market and sector context**')
        st.caption('Open “Market and sector context” below for the existing saved assessments, exports and explicit assessment controls, labelled by stock.')
        st.markdown('**Risk information and conflicting indicators**')
        evidence(row, ('risk_reward_ratio', 'quantity', 'position_value', 'max_loss', 'buy_votes', 'sell_votes',
                       'hold_votes', 'buy_score', 'sell_score', 'hold_score'))
        st.caption('Votes show recorded agreement and disagreement; missing votes are not HOLD. '
                   'Saved sizing is analysis evidence, not a current admission decision. Paper review applies its existing risk and quote-unit checks.')
        st.markdown('**Historical strategy evidence**')
        evidence(row, ('score', 'profit_loss', 'return_percent', 'max_drawdown', 'win_rate', 'total_trades'))
        st.caption('Saved backtest summary only; not a forecast or measured performance of this proposed trade. '
                   'No new stock-specific or general strategy performance is inferred.')
    with st.expander('Advanced evidence — original saved opportunity'):
        st.json(row)
        st.json({key: saved.get(key) for key in ('scan_run_id', 'completed_at', 'settings', 'universe_metadata', 'settings_state')})
    st.caption('Paper trade review remains in “Paper trade a daily opportunity” below, with its original eligibility and explicit confirmation controls.')
