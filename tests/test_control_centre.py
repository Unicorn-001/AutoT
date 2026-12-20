"""Offline Control Centre contracts; no operator runtime or provider access."""
from copy import deepcopy

import pytest
from streamlit.testing.v1 import AppTest

from autot.application import control_centre as reader
from autot.runtime import data_dir
from tests.test_dashboard_v2 import APP, go


def evidence():
    service = dict(configured=True, health='HEALTHY', process_status='ACTIVE',
                   heartbeat='2026-12-19T10:00:00+00:00', pending=0, open=2, held=1,
                   outstanding_reviews=3, last_run={'status': 'SUCCESS', 'errors_count': 0, 'warnings_count': 0},
                   last_success={'completed_at': '2026-12-19T09:59:00+00:00'})
    return dict(checked_at='2026-12-19T10:00:15+00:00', paper=service, scanner=deepcopy(service),
                recovery=dict(recovery_required=False, errors=[], locks={},
                              databases={k: {'state': 'OK', 'interrupted_runs': 0} for k in ('paper', 'scanner', 'settings', 'market_context', 'real_journal')},
                              broker_recovery='BLOCKED_ADOPTION_REQUIRED'),
                backup=dict(last_successful_backup='2026-12-18T12:00:00+00:00', verification='verified at creation; not rechecked'))


def render(monkeypatch, status):
    monkeypatch.setattr(reader, 'observe', lambda: status)
    app = AppTest.from_string('from autot.application.control_centre_display import render_control_centre\nrender_control_centre()').run()
    assert not app.exception
    return app


@pytest.mark.parametrize('changes,expected', [
    ({}, 'Running'), ({'health': 'IDLE'}, 'Idle'),
    ({'health': 'ATTENTION'}, 'Degraded'),
    ({'health': 'ATTENTION', 'reason': 'Waiting service has missed its periodic heartbeats.'}, 'Stale'),
    ({'process_status': 'NOT DETECTED', 'health': 'STOPPED'}, 'Stopped'),
    ({'process_status': 'NOT DETECTED', 'health': 'STOPPED', 'configured': False}, 'Disabled'),
    ({'configured': None}, 'Unavailable'), ({'unavailable': True}, 'Unavailable'),
    ({'process_status': 'UNKNOWN', 'pid': 123}, 'Unavailable'),
    ({'health': 'garbage'}, 'Unavailable'),
])
def test_service_states(monkeypatch, changes, expected):
    status = evidence()
    status['paper'].update(changes)
    app = render(monkeypatch, status)
    assert next(m.value for m in app.metric if m.label == 'Paper monitor') == expected


def test_counts_recovery_backup_broker_and_privacy(monkeypatch):
    status = evidence()
    status['recovery'].update(recovery_required=True, errors=['secret-marker'])
    status['paper']['last_run'].update(errors_count=1, error='secret-marker')
    status['backup']['warning'] = 'secret-marker'
    app = render(monkeypatch, status)
    values = {m.label: m.value for m in app.metric}
    assert [values[k] for k in ('Pending trades', 'Open trades', 'Held trades', 'Outstanding reviews')] == ['0', '2', '1', '3']
    assert values['Validation errors'] == '1'
    assert any(t.value == 'Recovery required: Yes' for t in app.text)
    assert any('Interrupted work requires operator recovery review' in w.value for w in app.warning)
    assert any('verified at creation; not rechecked' in t.value for t in app.text)
    assert any('Fresh integrity check: not performed' in c.value for c in app.caption)
    assert any('BLOCKED_ADOPTION_REQUIRED' in t.value for t in app.text)
    assert any('Heartbeat age: 15 seconds' == t.value for t in app.text)
    assert 'secret-marker' not in str(app)


@pytest.mark.parametrize('storage', [None, {}, {'state': 'MISSING'}, {'state': 'ERROR'}])
def test_missing_trade_evidence_is_not_zero(monkeypatch, storage):
    status = evidence()
    status['recovery']['databases']['paper'] = storage
    app = render(monkeypatch, status)
    assert next(m.value for m in app.metric if m.label == 'Pending trades') == 'Unavailable'


@pytest.mark.parametrize('broker', [*reader.BROKER_REASONS, None, 'AUTHORIZED', [], {}])
def test_broker_restrictions_never_authorize(monkeypatch, broker):
    status = evidence()
    status['recovery']['broker_recovery'] = broker
    app = render(monkeypatch, status)
    expected = broker if isinstance(broker, str) and broker in reader.BROKER_REASONS else 'Unavailable'
    assert any(t.value == 'Broker restriction: ' + expected for t in app.text)
    assert any('grants no execution authority' in i.value for i in app.info)


@pytest.mark.parametrize('value', [None, [], 'bad', True, {'last_run': [], 'configured': [], 'health': [], 'process_status': []}])
def test_malformed_sections(monkeypatch, value):
    render(monkeypatch, dict(paper=value, scanner=value, recovery=value, backup=value, checked_at=value))


def test_unavailable_snapshot_and_timestamp(monkeypatch):
    def fail(**kwargs):
        raise ValueError('secret-marker')
    monkeypatch.setattr(reader, 'snapshot', fail)
    assert 'checked_at' not in reader.observe()
    for value in (None, {}, [], 'bad', '2026-12-19T00:00:00', '2030-01-01T00:00:00+00:00'):
        assert reader.age_seconds(value, '2026-12-19T10:00:00+00:00') is None


def test_identity_follows_runtime_and_checkout(monkeypatch, tmp_path):
    checkout = tmp_path / 'checkout'
    (checkout / '.git' / 'refs' / 'heads').mkdir(parents=True)
    (checkout / '.git' / 'HEAD').write_text('ref: refs/heads/example\n')
    (checkout / '.git' / 'refs' / 'heads' / 'example').write_text('a' * 40)
    monkeypatch.setattr(reader, 'PROJECT_ROOT', checkout)
    for name in ('first', 'second'):
        monkeypatch.setenv('AUTOT_DATA_DIR', str(tmp_path / name))
        result = reader.identity()
        assert result['runtime'] == str(tmp_path / name)
        assert result['checkout'] == str(checkout)
        assert result['version'] == 'a' * 40
        assert result['branch'] == 'example'
        assert not (tmp_path / name).exists()


def test_navigation_preserves_confirmation_and_global_progress():
    from tests.test_scan_status_web import create_run
    from autot.paper_trade.locking import database_lock
    store, run = create_run(status='RUNNING', phase='analysing', symbols_total=10, symbols_analyzed=3, symbols_failed=1)
    with database_lock(store.path, 'scan', blocking=False):
        app = AppTest.from_file(APP).run()
        saved = {'paper_draft': {'key': 'fixture', 'opportunity': {}},
                 'paper_preview': ('fixture', {'quantity': 1}), 'paper_rejected_draft': 'another'}
        for key, value in saved.items():
            app.session_state[key] = value
        for workspace in ('Paper Trading Control Centre', 'Scanner', 'Paper Trading Control Centre', 'Home'):
            go(app, workspace)
            assert len(app.status) == 1
            assert app.get('progress')[0].proto.value == 40
            for key, value in saved.items():
                assert app.session_state[key] == value
        assert len(store.runs()) == 1


def test_render_has_no_side_effects(monkeypatch, tmp_path):
    from autot import backup, daily_scanner, notifications, runtime, runtime_coordination, service_manager
    from autot.signal_intelligence import simulation_service
    from autot.market_data.market_data_manager import MarketDataManager
    from autot.paper_trade.service import PaperTradingService
    from autot.paper_trade.ledger import Ledger
    from autot.broker.demo_service import DemoService
    from autot.settings.store import SettingsStore
    import subprocess

    def forbidden(*args, **kwargs):
        pytest.fail('Control Centre attempted a forbidden side effect')
    for owner, names in [(backup, ('create_backup', 'verify_backup', 'restore_backup')),
                         (daily_scanner, ('launch', 'execute_scan')),
                         (notifications, ('process', 'deliver')),
                         (simulation_service, ('run_simulations',)),
                         (runtime, ('initialize_runtime',)),
                         (runtime_coordination, ('runtime_lock',)),
                         (service_manager.Manager, ('__init__', 'start', 'stop', 'backup')),
                         (PaperTradingService, ('__init__', 'confirm', 'update_positions')),
                         (Ledger, ('__init__',)), (DemoService, ('__init__',)),
                         (MarketDataManager, ('get_stock_data', 'get_batch_stock_data')),
                         (SettingsStore, ('save', 'activate')),
                         (subprocess, ('Popen',))]:
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)
    monkeypatch.setenv('AUTOT_BACKUP_DIR', str(tmp_path / 'backups'))
    root = data_dir()
    assert not root.exists()
    app = AppTest.from_file(APP)
    app.session_state['workspace'] = 'Paper Trading Control Centre'
    app.run()
    assert not app.exception
    app.button(key='control_refresh').click().run()
    assert not app.exception
    assert not root.exists()
    assert not (tmp_path / 'backups').exists()
    assert next(m.value for m in app.metric if m.label == 'Pending trades') == 'Unavailable'
    assert not any(b.label in ('Start', 'Stop', 'Restart', 'Recover', 'Confirm Paper Trade') for b in app.button)


def test_existing_runtime_is_read_only(monkeypatch):
    from datetime import datetime, timezone
    from autot.paper_trade.ledger import Ledger
    from autot.paper_trade.locking import database_lock
    ledger = Ledger()
    ledger.monitor_heartbeat({'heartbeat': datetime.now(timezone.utc).isoformat(), 'phase': 'WAITING'})
    with database_lock(ledger.path, 'monitor'):
        before = {str(p): p.read_bytes() for p in data_dir().rglob('*') if p.is_file()}
        app = AppTest.from_file(APP)
        app.session_state['workspace'] = 'Paper Trading Control Centre'
        app.run()
        assert not app.exception
        assert next(m.value for m in app.metric if m.label == 'Paper monitor') == 'Idle'
        assert next(m.value for m in app.metric if m.label == 'Pending trades') == '0'
        app.button(key='control_refresh').click().run()
        assert not app.exception
        after = {str(p): p.read_bytes() for p in data_dir().rglob('*') if p.is_file()}
        assert {path: after[path] for path in before} == before
        # SQLite mode=ro may create empty WAL/shared-memory read-lock sidecars.
        # Durable database bytes and all pre-existing files must remain identical.
        assert set(after) - set(before) <= {str(ledger.path) + '-wal', str(ledger.path) + '-shm'}
        assert after.get(str(ledger.path) + '-wal', b'') == b''


@pytest.mark.parametrize('verification', ['valid', 'invalid', 'unknown', None, []])
def test_backup_never_claims_fresh_check(monkeypatch, verification):
    status = evidence()
    status['backup']['verification'] = verification
    app = render(monkeypatch, status)
    assert any('Fresh integrity check: not performed' in c.value for c in app.caption)


@pytest.mark.parametrize('field,value', [('reason', []), ('last_run', {'status': [], 'errors_count': True}),
                                        ('heartbeat', {}), ('health', {}), ('configured', 'yes')])
def test_malformed_service_fields(monkeypatch, field, value):
    status = evidence()
    status['paper']['health'] = 'ATTENTION'
    status['paper'][field] = value
    render(monkeypatch, status)


def test_notification_evidence_missing_zero_and_failure(monkeypatch):
    from autot.paper_trade.ledger import Ledger
    from autot.notifications import enqueue
    assert reader.notification_evidence()['paper'] == {}
    ledger = Ledger()
    assert reader.notification_evidence()['paper']['pending'] == 0
    with ledger.connection() as db:
        enqueue(db, 'fixture', 'test', '{}', '2026-12-19T10:00:00+00:00')
        db.execute("UPDATE notification_outbox SET delivery_status='FAILED_RETRYABLE', last_failure_at='2026-12-19T10:01:00+00:00', payload_json='secret-marker'")
    status = evidence()
    status['notifications'] = reader.notification_evidence()
    app = render(monkeypatch, status)
    assert next(m.value for m in app.metric if m.label == 'Paper notifications pending') == '1'
    assert next(m.value for m in app.metric if m.label == 'Notification service') == 'Unavailable'
    assert any('notification history records a delivery failure' in w.value for w in app.warning)
    assert 'secret-marker' not in str(app)


def test_compact_layout_and_identity(monkeypatch):
    monkeypatch.setattr(reader, 'identity', lambda: dict(
        runtime='/private/operator/example', checkout='/private/checkout', version='a' * 40,
        branch='feature/example', environment='Python example'))
    app = render(monkeypatch, evidence())
    rows = [list(block.children.values()) for block in app.main.children.values()
            if block.type == 'flex_container' and block.children[0].type == 'column']
    assert [[column.metric[0].label for column in row] for row in rows[:3]] == [
        ['Pending trades', 'Open trades', 'Held trades', 'Outstanding reviews'],
        ['Dashboard', 'Notification service'], ['Paper monitor', 'Automatic scanner']]
    assert [item.label for item in app.expander] == [
        'Technical information', 'Notification delivery evidence', 'Paper monitor technical evidence',
        'Automatic scanner technical evidence', 'Recovery technical evidence']
    assert not app.expander[0].proto.expanded
    assert app.text[0].value.startswith('Runtime: example · Observed:')
    for value in reader.identity().values():
        assert [t.value for t in app.text if value in t.value] == [
            next(t.value for t in app.expander[0].text if value in t.value)]
    assert [button.label for button in app.button] == ['Refresh Control Centre']


@pytest.mark.parametrize('seconds,expected', [
    (0, '0 seconds'), (60, '1 minute'), (3601, '1 hour 1 second'),
    (183845, '2 days 3 hours 4 minutes 5 seconds'), (-1, 'Unavailable')])
def test_readable_heartbeat_and_exact_evidence(monkeypatch, seconds, expected):
    from datetime import datetime, timedelta
    import json
    status = evidence()
    status['paper']['heartbeat'] = (datetime.fromisoformat(status['checked_at']) -
                                    timedelta(seconds=seconds)).isoformat()
    app = render(monkeypatch, status)
    assert any(t.value == 'Heartbeat age: ' + expected for t in app.text)
    details = next(e for e in app.expander if e.label == 'Paper monitor technical evidence')
    assert json.loads(details.json[0].value)['heartbeat_age_seconds'] == (seconds if seconds >= 0 else 'Unavailable')


def test_summary_advisories_restrictions_and_private_evidence(monkeypatch):
    status = evidence()
    status['backup']['warning'] = 'No successful backup found.'
    status['recovery']['warnings'] = [
        'paper database missing: verify data root or first startup.',
        'Unclassified runtime files: secret-marker', 'secret-marker',
        'Broker execution disabled: BLOCKED_ADOPTION_REQUIRED']
    status['scanner']['recent_issues'] = ['secret-marker']
    app = render(monkeypatch, status)
    assert app.subheader[0].value == 'Operational summary'
    assert 'No successful backup found.' in app.warning[0].value
    assert 'failed or partial runs' in app.warning[0].value
    for phrase in ('Broker blocked', 'prevent safe shutdown/backup', 'Recovery advisories · 4',
                   'paper database missing', 'Unclassified runtime files', 'Unrecognized advisory'):
        assert phrase in app.markdown[0].value
    assert len([t for t in app.expander[-1].text if t.value.startswith('Advisory ')]) == 4
    assert 'secret-marker' not in str(app)


def test_disabled_delivery_is_independent_of_liveness_and_refresh(monkeypatch):
    status = dict(notifications={'configured': False})
    app = render(monkeypatch, status)
    assert 'dispatcher liveness' in app.markdown[0].value
    assert 'supervisor ownership' in app.markdown[0].value
    assert 'broker restrictions' in app.markdown[0].value
    assert 'Trading readiness is not assessed' in app.info[0].value
    for label in ('Disabled', 'Enabled'):
        assert any(t.value == 'Notifications configured: ' + label for t in app.text)
        metric = next(m for m in app.metric if m.label == 'Notification service')
        assert metric.value == 'Unavailable' and metric.proto.icon == '⚪'
        assert 'Stopped' not in str(app)
        if label == 'Disabled':
            status['notifications']['configured'] = True
            app.button[0].click().run()
            assert not app.exception
