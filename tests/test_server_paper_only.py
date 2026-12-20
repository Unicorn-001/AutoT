"""Exercise the real policy with synthetic configuration and a transport spy."""
import json
from unittest.mock import Mock

import pytest

from autot import deployment, ops
from autot.application.server_preflight import preflight
from autot.broker.demo_service import DemoService
from autot.broker.etoro.broker import EtoroDemoBroker
from autot.broker.etoro.client import BrokerError, Client, Config
from autot.broker.etoro.market import EtoroQuoteProvider
from autot.broker.identity import ExecutionBinding, adopt_legacy
from autot.broker.recovery import require_execution_allowed
from tests.broker_fixtures import legacy_journal
from tests.test_backup import stores
from tests.test_server_preflight import runtime, records


@pytest.mark.parametrize('name', ['ETORO_API_KEY', 'ETORO_USER_KEY', 'ETORO_TRADING_MODE',
                                  'ETORO_TIMEOUT_SECONDS', 'ETORO_MAX_RETRIES', 'ALPACA_API_KEY',
                                  'ALPACA_SECRET_KEY', 'ALPACA_BASE_URL', 'APCA_API_KEY_ID'])
def test_no_configuration_or_leak(runtime, monkeypatch, capsys, name):
    monkeypatch.setenv(name, 'synthetic-sensitive-string')
    assert ops.main(['server-preflight']) != 0
    output = capsys.readouterr().out
    assert 'synthetic-sensitive-string' not in output
    assert json.loads(output)['checks'][-1]['id'] == 'broker_policy'


@pytest.mark.parametrize('profile', [deployment.SERVER, 'malformed', 'local'])
def test_no_broker_calls_after_profile_change(stores, monkeypatch, profile):
    session = Mock()
    session.request.side_effect = AssertionError('Network forbidden')
    config = Config('synthetic-api', 'synthetic-user')
    client = Client(config, session=session)
    broker = EtoroDemoBroker(client)
    quote = EtoroQuoteProvider(client)
    binding = ExecutionBinding.capture()
    before = records(stores)
    monkeypatch.setenv(deployment.PROFILE, profile)
    monkeypatch.setenv(deployment.REQUIRED, '1')
    constructor = Mock(side_effect=AssertionError('No session allowed'))
    monkeypatch.setattr('requests.Session', constructor)
    for action in (Config.from_env, Client, lambda: Client(config, session=session),
                   lambda: DemoService(client=client), broker.account, broker.positions,
                   lambda: quote.quote('AAPL'), lambda: broker.lookup(order_id=1),
                   lambda: client.request('GET', '/api/v1/market-data/search'),
                   lambda: client.request('POST', '/api/v1/trading/execution/live/orders'),
                   lambda: broker.submit({}, request_id='fixture', confirmed=True),
                   lambda: broker.close_position(1, 2, request_id='fixture', confirmed=True),
                   lambda: adopt_legacy(binding, operator='fixture', confirmed=True)):
        with pytest.raises(BrokerError, match='deployment policy'):
            action()
    with pytest.raises(BrokerError, match='quarantine'):
        require_execution_allowed(binding)
    session.request.assert_not_called()
    constructor.assert_not_called()
    assert records(stores) == before


def test_adopted_history_stays_blocked(stores, monkeypatch):
    journal = legacy_journal()
    with journal.connect() as db:
        db.execute('INSERT INTO executions VALUES (?,?,?,?)', ('intent', 'request', 'paper', '{}'))
    binding = ExecutionBinding.capture()
    adopt_legacy(binding, operator='fixture', confirmed=True)
    (stores.parent / 'backups').mkdir()
    monkeypatch.setenv(deployment.PROFILE, deployment.SERVER)
    before = records(stores)
    assert preflight()['passed']
    with pytest.raises(BrokerError, match='quarantine'):
        require_execution_allowed(binding)
    assert records(stores) == before
    (stores / 'broker/identity.json').unlink()
    assert not preflight()['passed']


def test_legacy_loader_refused_before_dotenv(runtime, monkeypatch):
    import runpy
    import sys
    loader = Mock()
    monkeypatch.setitem(sys.modules, 'dotenv', loader)
    with pytest.raises(BrokerError, match='deployment policy'):
        runpy.run_module('autot.config.broker_settings')
    loader.load_dotenv.assert_not_called()
