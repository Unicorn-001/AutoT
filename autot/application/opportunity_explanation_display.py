"""Deterministic explanations of saved evidence; no signal calculations."""

import streamlit as st

from autot.application.dashboard_components import mapping
from autot.application.technical_evidence_display import (
    finite_number, format_evidence_value, missing_measurement,
)
from autot.application.technical_overview_display import saved_votes


STRATEGIES = (
    ('EMA / RSI', 'ema_rsi_signal'), ('MACD', 'macd_signal'),
    ('Bollinger Bands', 'bollinger_signal'), ('Breakout', 'breakout_signal'),
    ('Supertrend', 'supertrend_signal'),
)


def explain_opportunity(saved, row):
    from autot.application.stock_analysis_display import qualification_threshold

    favourable, limitations, review = [], [], []
    side = row.get('signal')
    quality = finite_number(row.get('trade_quality_score'))
    threshold = qualification_threshold(saved)
    settings = mapping(saved.get('settings'))
    monitoring = mapping(mapping(mapping(saved.get('settings_state')).get('settings')).get('monitoring'))
    recorded = 'quality_threshold' in settings or 'daily_scan_quality_threshold' in monitoring
    source = 'recorded minimum' if recorded else 'legacy scanner minimum (no threshold saved)'
    if quality is None or threshold is None:
        review.append('Qualification comparison: Unavailable; score or saved threshold is missing or invalid.')
    elif side in ('BUY', 'SELL') and quality >= threshold:
        favourable.append(f'Saved {side} trade quality {quality:g} met the {source} of {threshold:g}. This explains the quality filter only, not every signal rule.')
    else:
        limitations.append(f'Saved signal {side if side in ("BUY", "SELL", "HOLD") else "Unavailable"}, trade quality {quality:g}, and {source} {threshold:g} do not establish a qualifying BUY or SELL opportunity.')

    votes = saved_votes(row)
    if votes is None:
        review.append('Vote distribution: Unavailable or incomplete. Missing votes are not HOLD or zero.')
    elif not sum(votes.values()):
        limitations.append('All recorded vote counts are zero; they establish no strategy agreement.')
    elif side in ('BUY', 'SELL'):
        opposite = 'SELL' if side == 'BUY' else 'BUY'
        if votes[side]:
            favourable.append(f'{votes[side]} recorded {side} votes match the saved direction.')
        if votes[opposite] or votes['HOLD']:
            limitations.append(f'Recorded disagreement: {votes[opposite]} {opposite} votes and {votes["HOLD"]} HOLD votes.')
    weights = ', '.join(f'{s} {format_evidence_value(row, s.lower() + "_score")}' for s in ('BUY', 'HOLD', 'SELL'))
    review.append(f'Consensus uses confidence-weighted scores, not a simple vote majority: {weights}. These scores are not probabilities of profit.')
    agreeing, conflicting, unavailable = [], [], []
    for name, field in STRATEGIES:
        signal = row.get(field)
        if signal not in ('BUY', 'SELL', 'HOLD'):
            unavailable.append(name)
        elif signal == side and side in ('BUY', 'SELL'):
            agreeing.append(name)
        else:
            conflicting.append(f'{name}: {signal}')
    if agreeing:
        favourable.append('Saved strategy signals matching the direction: ' + ', '.join(agreeing) + '.')
    if conflicting:
        limitations.append('Other saved strategy signals: ' + ', '.join(conflicting) + '.')
    if unavailable:
        review.append('Strategy signals unavailable: ' + ', '.join(unavailable) + '.')

    volume = format_evidence_value(row, 'volume_confirmed')
    if volume == 'Yes':
        favourable.append('Volume confirmation was recorded. This describes trading activity, not a guarantee of direction.')
    elif volume == 'No':
        limitations.append('Volume confirmation was recorded as No.')
    else:
        review.append('Volume confirmation: Unavailable.')
    review.append('Saved market regime: ' + format_evidence_value(row, 'market_regime') + '. This is not a live market assessment.')
    difference = None if missing_measurement(row, 'relative_strength_percent') else finite_number(row.get('relative_strength_percent'))
    metadata = mapping(saved.get('universe_metadata'))
    benchmark = metadata.get('benchmark_symbol') or settings.get('benchmark_symbol')
    benchmark = benchmark if isinstance(benchmark, str) and benchmark.strip() else 'Unavailable'
    if difference is None:
        review.append(f'Relative performance: Unavailable. Recorded benchmark: {benchmark}.')
    else:
        relation = 'above' if difference > 0 else 'below' if difference < 0 else 'equal to'
        detail = f'Saved stock return was {abs(difference):g} percentage points {relation} the benchmark ({benchmark}); stock return {format_evidence_value(row, "stock_return_percent")}, benchmark return {format_evidence_value(row, "benchmark_return_percent")}. This compares past returns, not the outcome of this trade.'
        target = favourable if (side == 'BUY' and difference > 0) or (side == 'SELL' and difference < 0) else limitations if difference != 0 else review
        target.append(detail)
    review.append('Saved support: ' + format_evidence_value(row, 'nearest_support') +
                  ' (distance ' + format_evidence_value(row, 'distance_to_support_percent') +
                  '); resistance: ' + format_evidence_value(row, 'nearest_resistance') +
                  ' (distance ' + format_evidence_value(row, 'distance_to_resistance_percent') +
                  '). Support is a possible buying area; resistance is a possible selling area. Levels can fail. An absent nearby level does not imply unlimited price movement.')
    review.append('Saved historical backtest: return ' + format_evidence_value(row, 'return_percent') +
                  ', win rate ' + format_evidence_value(row, 'win_rate') +
                  ', trade count ' + format_evidence_value(row, 'total_trades') + '. Historical performance is not a forecast.')
    limitations.append('Trend strength rewards upward EMA relationships and ADX strength. A low score does not automatically mean a weak downward trend.')
    limitations.append('Saved evidence does not establish live prices, current conditions, or execution availability. No new market data is fetched here.')
    return {
        'Recorded favourable evidence': favourable or ['No usable favourable evidence recorded.'],
        'Conflicting evidence and limitations': limitations,
        'Information requiring further review': review,
    }


def render_opportunity_explanation(saved, row):
    with st.expander('Beginner guide — explain this saved opportunity'):
        st.caption('Selected saved opportunity only; historical evidence, not live market conditions.')
        for heading, statements in explain_opportunity(saved, row).items():
            st.markdown('**' + heading + '**')
            for statement in statements:
                st.text('• ' + statement)
