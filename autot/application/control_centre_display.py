"""Read-only operational overview. Render only known, safe diagnostic fields."""
from pathlib import Path

import streamlit as st

from autot import deployment
from autot.application import control_centre as reader
from autot.application.dashboard_components import count, mapping, shown, timestamp

DATABASES = ('paper', 'scanner', 'settings', 'broker', 'market_context', 'real_journal',
             'broad_market_context', 'sector_context')
SERVICES = {'paper': 'Paper monitor', 'scanner': 'Automatic scanner'}
CATCH_UP = ('Paper catch-up needs provider history; offline diagnostics cannot verify available bars. '
            'Scanner does not backfill earlier sessions.')
ADVISORIES = {f'{name} database missing: verify data root or first startup.' for name in DATABASES}
ADVISORIES.update('Broker execution disabled: ' + reason for reason in reader.BROKER_REASONS)
ADVISORIES.add(CATCH_UP)


def enum(value, allowed):
    return value if isinstance(value, str) and value in allowed else 'Unavailable'


def configured(value):
    return 'Enabled' if value is True else 'Disabled' if value is False else 'Unavailable'


def duration(seconds):
    if seconds is None:
        return 'Unavailable'
    parts = []
    for size, unit in ((86400, 'day'), (3600, 'hour'), (60, 'minute'), (1, 'second')):
        amount, seconds = divmod(seconds, size)
        if amount or (size == 1 and not parts):
            parts.append(f"{amount} {unit}{'' if amount == 1 else 's'}")
    return ' '.join(parts)


def advisory(value):
    if isinstance(value, str):
        if value in ADVISORIES:
            return value
        if value.startswith('Unclassified runtime files: '):
            return 'Unclassified runtime files need operator review before backup. File names are private.'
    return 'Unrecognized advisory. Ask the operator to inspect recovery diagnostics privately.'


def backup_warning(backup):
    warning = backup.get('warning')
    if warning in ('Latest backup is stale (over 48 hours) or has a future timestamp.',
                   'No successful backup found.', 'Invalid backup metadata found; run verify-backup.'):
        return warning
    if isinstance(warning, str) and warning.startswith('Latest backup omits existing advisory evidence: '):
        return 'Latest backup omits existing advisory evidence.'
    if warning or backup.get('verification') == 'invalid':
        return 'Backup may be missing, stale, incomplete or invalid. Inspect backup status and verification.'
    if timestamp(backup.get('last_successful_backup')) == 'Unavailable':
        return 'Successful backup evidence unavailable.'
    if backup.get('verification') not in ('verified at creation; not rechecked', 'valid'):
        return 'Backup verification evidence unavailable.'


def run_warning(service):
    run = mapping(service.get('last_run'))
    return run.get('status') in ('PARTIAL', 'FAILED') or any(
        count(run.get(key)) for key in ('errors_count', 'warnings_count', 'symbols_failed'))


def summary(status, counts, restrictions, advisories):
    recovery = mapping(status.get('recovery'))
    broker = enum(recovery.get('broker_recovery'), reader.BROKER_REASONS)
    notifications = mapping(status.get('notifications'))
    issues = []
    missing = ['supervisor ownership', 'dispatcher liveness', 'market-bar freshness']
    if timestamp(status.get('checked_at')) == 'Unavailable':
        issues.append('Runtime diagnostics unavailable. Verify the active directory and storage.')
    if status.get('settings_warning'):
        issues.append('Settings could not be verified. Service configuration is unavailable.')
    warning = backup_warning(mapping(status.get('backup')))
    if warning:
        issues.append('Backup · ' + warning)
    if broker == 'Unavailable':
        missing.append('broker restrictions')
    if recovery.get('recovery_required') is True:
        issues.append('Interrupted work requires operator recovery review before normal operation can be trusted.')
    elif recovery.get('recovery_required') is not False:
        missing.append('recovery requirement')
    if recovery.get('errors'):
        issues.append('Runtime validation failed. Inspect database, schema and identity diagnostics privately.')
    if not isinstance(recovery.get('errors'), list) or advisories is None:
        missing.append('complete recovery diagnostics')
    if None in counts.values():
        missing.append('complete paper counts')
    if counts['held'] or counts['outstanding_reviews']:
        issues.append('Review held trades and outstanding warnings in Paper Trading. Holds isolate affected trades.')
    for key, label in SERVICES.items():
        service = mapping(status.get(key))
        state, _ = reader.service_state(service)
        if state == 'Unavailable':
            missing.append(label)
        elif state in ('Stopped', 'Stale', 'Degraded'):
            issues.append(label + ' · ' + state)
        elif run_warning(service):
            issues.append(label + ' · incomplete results or warnings')
        if key == 'scanner' and isinstance(service.get('recent_issues'), list) and service['recent_issues']:
            issues.append('Recent scanner history includes failed or partial runs.')
        if service.get('health') == 'RUNNING':
            missing.append(label + ' progress confirmation')
        delivery = mapping(notifications.get(key))
        if delivery.get('last_failed'):
            issues.append(key.title() + ' notification delivery failure recorded.')
        if count(delivery.get('pending')) is None:
            missing.append(key + ' outbox')
    if configured(notifications.get('configured')) == 'Unavailable':
        missing.append('notification configuration')

    st.subheader('Operational summary')
    if issues:
        st.warning('  \n'.join(dict.fromkeys(issues)))
    lines = []
    if broker != 'Unavailable':
        lines.append(':red-badge[Broker blocked] ' + reader.BROKER_REASONS[broker])
    for label, reason in restrictions:
        if reason.startswith('No restriction reported'):
            continue
        if reason.startswith('Unavailable'):
            missing.append(label)
        elif not any(reason in line for line in lines):
            lines.append(f':orange-badge[{label}] {reason}')
    if advisories:
        explanations = [item for item in dict.fromkeys(advisories) if item != 'Broker execution disabled: ' + broker]
        lines.append(f':orange-badge[Recovery advisories · {len(advisories)}] ' +
                     (' '.join(explanations) or 'See broker restriction above.'))
    lines.append(':gray-badge[Unavailable] ' + ', '.join(missing))
    st.markdown('  \n'.join(lines))
    st.info('The Control Centre grants no execution authority. Trading readiness is not assessed. Broker safeguards remain in force.')


def service_metric(label, state):
    icon = {'Running': '🟢', 'Idle': '🟢', 'Stopped': '🔴', 'Stale': '🟠', 'Degraded': '🟠'}.get(state, '⚪')
    st.metric(label, state, icon=icon)


def metrics(values):
    for column, (label, value) in zip(st.columns(len(values)), values):
        column.metric(label, shown(value))


def notification_card(notifications):
    service_metric('Notification service', 'Unavailable')
    st.text('Notifications configured: ' + configured(notifications.get('configured')))
    st.caption('Independent dispatcher liveness is unavailable. Monitor or scanner work can also deliver notifications. Delivery history cannot confirm a running dispatcher.')
    with st.expander('Notification delivery evidence'):
        for scope in ('paper', 'scanner'):
            delivery = mapping(notifications.get(scope))
            metrics([(scope.title() + ' notifications pending', count(delivery.get('pending')))])
            st.text(scope.title() + ' last delivered: ' + timestamp(mapping(delivery.get('last_delivered')).get('delivered_at')))
            failure = mapping(delivery.get('last_failed'))
            st.text(scope.title() + ' last delivery failure: ' + timestamp(failure.get('last_failure_at')))
            if failure:
                st.warning(scope.title() + ' notification history records a delivery failure. Ask the operator to review channel delivery; raw messages remain private.')


def worker_card(key, service, checked_at):
    label = SERVICES[key]
    state, explanation = reader.service_state(service)
    service_metric(label, state)
    st.caption(explanation)
    st.text('Configured: ' + configured(service.get('configured')))
    age = reader.age_seconds(service.get('heartbeat'), checked_at)
    st.text('Heartbeat age: ' + duration(age))
    st.caption('Next expected run: ' + timestamp(service.get('next_expected_run')))
    with st.expander(label + ' technical evidence'):
        run = mapping(service.get('last_run'))
        success = mapping(service.get('last_success'))
        if key == 'scanner' and run.get('status') == 'SUCCESS':
            success = run
        st.text('Last monitoring cycle' + (' / scan: ' if key == 'scanner' else ': ') + timestamp(run.get('completed_at') or run.get('started_at') or run.get('requested_at')))
        st.text('Last successful execution: ' + timestamp(success.get('completed_at')))
        metrics([('Latest ' + label.lower() + ' errors', count(run.get('errors_count') if key == 'paper' else run.get('symbols_failed'))),
                 ('Latest ' + label.lower() + ' warnings', count(run.get('warnings_count')))])
        failure = mapping(service.get('last_failure'))
        if failure:
            st.caption('Previous failed / partial cycle: ' + timestamp(failure.get('completed_at')))
            metrics([('Previous ' + label.lower() + ' errors', count(failure.get('errors_count'))),
                     ('Previous ' + label.lower() + ' warnings', count(failure.get('warnings_count')))])
        recent = service.get('recent_issues')
        if key == 'scanner' and isinstance(recent, list) and recent:
            st.warning('Recent scanner history contains failed or partial runs. Ask the operator to review provider and scan diagnostics.')
        # Explicit allowlist: never render free-form provider errors, payloads, logs or account IDs.
        st.json(dict(process=enum(service.get('process_status'), ('ACTIVE', 'NOT DETECTED')),
                     classification=enum(service.get('health'), ('HEALTHY', 'HEALTHY_WITH_HOLDS', 'RUNNING', 'IDLE', 'STOPPED', 'ATTENTION')),
                     heartbeat_age_seconds=age if age is not None else 'Unavailable',
                     heartbeat=timestamp(service.get('heartbeat')),
                     last_result=enum(run.get('status'), ('SUCCESS', 'PARTIAL', 'FAILED', 'RUNNING', 'QUEUED', 'NO_WORK')),
                     last_failure=timestamp(mapping(service.get('last_failure')).get('completed_at'))))
        if run_warning(service):
            st.warning(label + ' recorded incomplete results or warnings. Inspect provider availability and monitoring diagnostics.')


def deployment_evidence():
    """Only preflight-approved paths may reach the existing diagnostic readers."""
    if deployment.local():
        st.caption('Local operation · Server preflight not requested · Broker execution blocked')
        return True

    from autot.application.server_preflight import preflight
    evidence = preflight()
    profile = ('Server paper-only operation' if evidence['profile'] == deployment.SERVER
               else 'Invalid or unavailable deployment configuration')
    st.text(profile)
    st.warning('Broker execution blocked. Server activation not yet authorised. Diagnostics only.')
    st.text('Preflight passed' if evidence['passed'] else 'Preflight failed')
    st.text(f"Activation evidence · {evidence['activation_evidence']} · Migration · {evidence['migration']}")
    maintenance = evidence['maintenance']
    st.text(f"Maintenance · {maintenance['phase']} · Release · {maintenance['release']}")
    st.text('Worker evidence · ' + maintenance['workers'])
    if maintenance.get('restriction'):
        st.text('Maintenance restriction · ' + maintenance['restriction'])
    st.text('Server execution blocked')
    for check in evidence['checks']:
        if check['status'] != 'passed':
            st.text(f"{check['id']} · {check['reason']} {check['guidance']}")
    return evidence['passed']


def render_control_centre():
    st.header('Paper Trading Control Centre')
    with st.container(horizontal=True, vertical_alignment='center'):
        st.button('Refresh Control Centre', key='control_refresh')
    if not deployment_evidence():
        return
    with st.container():
        status = reader.observe()
        if not deployment.local():
            # Reuse the verified snapshot. The operational progress fragment
            # polls independently and interpolates arbitrary stored values.
            scanner = mapping(status.get('scanner'))
            last = scanner.get('last_run')
            scan = enum(mapping(last).get('status'), ('RUNNING', 'QUEUED', 'FAILED', 'SUCCESS', 'PARTIAL', 'NO_WORK'))
            if scanner.get('unavailable'):
                scan = 'Unavailable'
            elif 'last_run' in scanner and last is None:
                scan = 'Idle'
            st.caption('Scan status: ' + scan)
        identity = reader.identity()
        runtime = Path(identity['runtime'])
        st.text(f"Runtime: {runtime.name or runtime.anchor} · Observed: {timestamp(status.get('checked_at'))}")
    st.caption('Read-only snapshot. Refresh or return to update.')
    with st.expander('Technical information'):
        st.text('Active runtime directory: ' + identity['runtime'])
        st.text('Checkout: ' + identity['checkout'])
        st.text('Application version (Git commit): ' + identity['version'])
        st.text('Branch: ' + identity['branch'])
        st.caption('The commit identifies the checkout baseline; local uncommitted changes may be present.')
        st.text('Runtime environment: ' + identity['environment'])
        st.caption('Deployment role (forward testing, historical or production): unavailable; directory names do not establish role.')

    recovery = mapping(status.get('recovery'))
    warnings = recovery.get('warnings')
    advisories = [advisory(item) for item in warnings] if isinstance(warnings, list) else None
    counts = reader.trade_counts(status)
    restrictions = reader.restrictions(status)
    summary(status, counts, restrictions, advisories)

    st.subheader('Paper trades')
    metrics([(label, counts[key]) for key, label in [('pending', 'Pending trades'), ('open', 'Open trades'), ('held', 'Held trades'), ('outstanding_reviews', 'Outstanding reviews')]])
    st.caption('Unavailable is not zero. Counts require readable paper-ledger evidence.')

    st.subheader('Services')
    dashboard, notifications = st.columns(2)
    with dashboard.container(border=True):
        service_metric('Dashboard', 'Running')
        st.caption('This request is executing. Supervisor ownership and continued availability are unavailable.')
    with notifications.container(border=True):
        notification_card(mapping(status.get('notifications')))
    for column, key in zip(st.columns(2), SERVICES):
        with column.container(border=True):
            worker_card(key, mapping(status.get(key)), status.get('checked_at'))
    st.caption('Provider errors are represented by recorded failures/counts. Raw provider messages are private. Market-bar freshness is unavailable: this page does not fetch or validate prices. Scanner history may not expose an earlier successful run.')

    st.subheader('Recovery and operational restrictions')
    required = recovery.get('recovery_required')
    st.text('Recovery required: ' + ('Yes' if required is True else 'No' if required is False else 'Unavailable'))
    errors = recovery.get('errors')
    metrics([('Validation errors', len(errors) if isinstance(errors, list) else None),
             ('Recovery advisories', len(warnings) if isinstance(warnings, list) else None)])
    for label, reason in restrictions:
        st.text(label + ': ' + reason)
    with st.expander('Recovery technical evidence'):
        for index, item in enumerate(advisories or [], 1):
            st.text(f'Advisory {index}: {item}')
        if CATCH_UP not in (advisories or []):
            st.caption(CATCH_UP)
        databases = mapping(recovery.get('databases'))
        st.json({key: dict(state=enum(mapping(databases.get(key)).get('state'),
                                     ('OK', 'ERROR', 'MISSING', 'MISSING_HISTORY', 'NOT_CREATED')),
                           interrupted_runs=shown(count(mapping(databases.get(key)).get('interrupted_runs'))))
                 for key in DATABASES})
        locks = mapping(recovery.get('locks'))
        st.json({key: held if type(held := mapping(locks.get(key)).get('held')) is bool else 'Unavailable'
                 for key in ('monitor', 'update', 'scheduler', 'scan')})
        st.text('Paper catch-up: ' + enum(recovery.get('paper_catch_up'), ('UNKNOWN', 'CHECK_REQUIRED', 'NO_ACTIVE_TRADES')))
        st.text('Scanner catch-up: ' + enum(recovery.get('scanner_catch_up'), ('UNKNOWN', 'DISABLED', 'CURRENT_SLOT_DUE', 'NO_CURRENT_SLOT_DUE')))

    st.subheader('Backups')
    backup = mapping(status.get('backup'))
    st.text('Latest backup: ' + timestamp(backup.get('last_successful_backup')))
    verification = enum(backup.get('verification'), ('verified at creation; not rechecked', 'valid', 'invalid', 'unknown'))
    st.text('Recorded verification: ' + verification)
    if backup_warning(backup):
        st.caption(backup_warning(backup))
    st.caption('Fresh integrity check: not performed. Verification at creation does not establish current backup integrity. Ask the operator to run verify-backup separately when needed.')

    st.subheader('Broker execution restrictions')
    broker = enum(recovery.get('broker_recovery'), reader.BROKER_REASONS)
    st.text('Broker restriction: ' + broker)
    st.caption(reader.BROKER_REASONS.get(broker, 'Authorization state is unknown. Missing evidence never authorizes an order.'))
