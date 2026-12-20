"""Native sidebar navigation; labels retain the original dispatch identities."""
import streamlit as st

GROUPS = {
    'WORKSPACE': ('Home', 'Paper Trading Control Centre', 'Scanner'),
    'TRADING': ('Paper Trading', 'Real Trade Journal', 'Broker / eToro Demo'),
    'INTELLIGENCE': ('Research Laboratory',),
    'SYSTEM': ('Settings', 'System Health / Status'),
}
WORKSPACES = tuple(name for group in GROUPS.values() for name in group)
SCANNER_KEYS = ('universe_mode', 'market', 'scanner_index', 'custom_benchmark',
                'scanner_period', 'scanner_interval', 'scanner_top_n')


def navigate(workspace):
    if workspace not in WORKSPACES:
        raise ValueError('Unknown workspace')
    st.session_state['workspace'] = workspace


def shortcut(workspace, *, prefix='home'):
    st.button(f'Open {workspace}', key=f'{prefix}:{workspace}',
              on_click=navigate, args=(workspace,), width='stretch')


def render_navigation():
    # Detach scanner values from widget cleanup when their workspace is absent.
    # Non-form widget edits reach the server without requiring a scan.
    # File uploads remain transient.
    for key in SCANNER_KEYS:
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    if st.session_state.get('workspace') not in WORKSPACES:
        st.session_state['workspace'] = 'Home'
    with st.sidebar:
        st.title('AutoT')
        st.caption('Research · Review · Simulated trading')
        st.caption(f"Current workspace: {st.session_state['workspace']}")
        for category, workspaces in GROUPS.items():
            st.caption(category)
            for workspace in workspaces:
                st.button(workspace, key=f'nav:{workspace}', width='stretch',
                          type='primary' if workspace == st.session_state['workspace'] else 'secondary',
                          on_click=navigate, args=(workspace,))
    return st.session_state['workspace']
