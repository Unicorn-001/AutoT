"""Small presentation helpers; no service calls or trading calculations."""
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import math

import streamlit as st

UNAVAILABLE = 'Unavailable'


def mapping(value):
    return value if isinstance(value, dict) else {}


def shown(value):
    if value is None or isinstance(value, (dict, list, bool)):
        return UNAVAILABLE
    if isinstance(value, float) and not math.isfinite(value):
        return UNAVAILABLE
    return str(value) if str(value).strip() else UNAVAILABLE


def count(value):
    return value if type(value) is int and value >= 0 else None


def timestamp(value):
    try:
        date = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if date.tzinfo is None:
            return UNAVAILABLE
        return date.astimezone(timezone.utc).strftime('%d %b %Y, %H:%M UTC')
    except (ValueError, TypeError, OverflowError):
        return UNAVAILABLE


def heading(title, description):
    st.header(title)
    st.caption(description)


def metrics(values):
    # Small rows allow Streamlit to stack columns on narrow screens.
    for start in range(0, len(values), 3):
        for column, (label, value) in zip(st.columns(3), values[start:start + 3]):
            column.metric(label, shown(value))


def status_indicator(label, value, description=None):
    st.text(f'{label}: {shown(value)}')
    if description:
        st.caption(description)


def empty_state(message, guidance):
    st.info(message)
    st.caption(guidance)


def advanced_information(label, value):
    with st.expander(label):
        st.json(value)


def display_price(value):
    """Format summary prices without modifying saved values."""
    if value is None or isinstance(value, bool):
        return UNAVAILABLE

    try:
        price = Decimal(str(value))

        if not price.is_finite() or price <= 0:
            return UNAVAILABLE

        if price < Decimal("0.01"):
            return format(price.normalize(), "f")

        return f"{price:,.2f}"

    except (InvalidOperation, ValueError, TypeError):
        return UNAVAILABLE


def opportunity_summary(rows, limit=5):
    st.caption('Historical saved reference prices in scanner quote units, not live quotes. '
               'Original saved ordering; trade quality is a score, not a probability of success.')
    if not rows:
        empty_state('No saved opportunities to preview.', 'Open Scanner for full results and evidence.')
        return
    for row in rows[:limit]:
        row = mapping(row)

        with st.container(border=True):
            left, right = st.columns(2)

            left.markdown(
                f"**{shown(row.get('symbol'))}**"
                if isinstance(row.get('symbol'), str)
                and row['symbol'].replace('.', '').replace('-', '').isalnum()
                else "Unavailable symbol"
            )

            side = row.get('signal')

            right.text(
                side if side in ('BUY', 'SELL')
                else 'Unavailable signal'
            )

            metrics([
                ('Reference', display_price(row.get('entry_price'))),
                ('Stop loss', display_price(row.get('stop_loss'))),
                ('Target', display_price(row.get('take_profit'))),
            ])

            st.caption(
                "Trade quality score: "
                + shown(row.get('trade_quality_score'))
            )

    with st.expander('Opportunity details table'):
        st.dataframe([{
            'Symbol': shown(mapping(row).get('symbol')),
            'Signal': shown(mapping(row).get('signal')),
            'Historical reference price': shown(mapping(row).get('entry_price')),
            'Saved stop': shown(mapping(row).get('stop_loss')),
            'Saved target': shown(mapping(row).get('take_profit')),
            'Trade quality score': shown(mapping(row).get('trade_quality_score')),
        } for row in rows[:limit]], hide_index=True, width='stretch')
    st.caption(f'Showing {min(limit, len(rows))} of {len(rows)} saved opportunities.')
