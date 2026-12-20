from unittest.mock import Mock

import pytest
from streamlit.testing.v1 import AppTest

from autot import deployment
from tests.test_backup import stores
from tests.test_server_preflight import runtime, records

APP = str(deployment.PROJECT_ROOT / 'web_app.py')


def content(app):
    assert not app.exception
    return ' '.join(str(item.value) for group in (app.text, app.caption, app.warning) for item in group)


def test_local_control_centre():
    app = AppTest.from_file(APP).run()
    app.button(key='nav:Paper Trading Control Centre').click().run()
    assert 'Local operation' in content(app)
    assert app.button(key='nav:Broker / eToro Demo')


@pytest.mark.parametrize('case', ['valid', 'invalid', 'missing', 'credential'])
def test_restricted_workspace(runtime, monkeypatch, case):
    if case == 'invalid':
        monkeypatch.setenv(deployment.PROFILE, 'sensitive-marker')
    if case == 'missing':
        (runtime / 'scanner/scans.sqlite3').unlink()
    if case == 'credential':
        monkeypatch.setenv('ETORO_USER_KEY', 'sensitive-marker')
    forbidden = Mock(side_effect=AssertionError('No operational side effects'))
    for target in ('autot.runtime.initialize_runtime', 'autot.broker.etoro.client.Client.__init__',
                   'requests.Session.request', 'autot.daily_scanner.launch', 'autot.settings.store.SettingsStore.save',
                   'autot.paper_trade.ledger.Ledger.__init__', 'autot.application.broker_display.render_broker'):
        monkeypatch.setattr(target, forbidden)
    if case != 'valid':
        monkeypatch.setattr('autot.application.control_centre.observe', forbidden)
    before = records(runtime)
    app = AppTest.from_file(APP)
    app.session_state['workspace'] = 'Broker / eToro Demo'
    app.run()
    for _ in range(2):
        text = content(app)
        assert 'sensitive-marker' not in text
        assert 'Server activation not yet authorised' in text and 'Broker execution blocked' in text
        assert ('Preflight passed' if case == 'valid' else 'Preflight failed') in text
        assert ('Invalid or unavailable' if case == 'invalid' else 'Server paper-only') in text
        assert not any(b.key == 'nav:Broker / eToro Demo' for b in app.button)
        if case == 'valid':
            assert 'Scan status: Idle' in text
        app.button(key='control_refresh').click().run()
    forbidden.assert_not_called()
    assert records(runtime) == before
