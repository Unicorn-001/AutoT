"""Pure recovery proposals and read-only diagnostics. No production migration."""
from copy import deepcopy
import hashlib
import json
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

from autot.paper_trade.sessions import MARKETS, utc, SessionCalendar


class RecoveryRequired(ValueError):
    code = 'RECOVERY_AUTHORIZATION_REQUIRED'

    def __init__(self, message, plan=None):
        super().__init__(message)
        self.plan = plan


AUTHORIZATION_FIELDS = {'authorized_by', 'authorized_at', 'authorization_revision'}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)


def authorized_proposal(record):
    return {key: value for key, value in record.items() if key not in AUTHORIZATION_FIELDS}


class HistoricalAccountStateUnverified(ValueError):
    code = 'HISTORICAL_ACCOUNT_STATE_UNVERIFIED'


def require_historical_account_state(trade):
    """No trustworthy as-of account reconstruction exists in the current schema.

    Trade events are not a capital journal or an account-wide execution sequence.
    Never substitute present balances, future closures or realized PnL. There is
    deliberately no caller-supplied 'verified' flag that can open this gate.
    """
    if trade.get('calendar_recovery'):
        raise HistoricalAccountStateUnverified(
            'Historical account capital, reservations and execution ordering cannot be verified.')


def proposal(trade, calendar):
    """Correct only a holiday opening; retain the confirmation-time constraint."""
    original = utc(trade['eligible_at'])
    day = original.astimezone(ZoneInfo(MARKETS[trade['market']][1])).date()
    if calendar.bounds(trade['market'], day) is not None:
        return None
    if trade['status'] != 'PENDING_ENTRY' or trade.get('fill_price') or trade.get('last_checked_at'):
        raise RecoveryRequired('Historical execution exists; automatic eligibility recovery is forbidden.')
    corrected = calendar.next_open(trade['market'], max(utc(trade['signal_time']), utc(trade['created_at'])))
    if corrected <= original:
        raise RecoveryRequired('Correction would not move to the next historical session; manual investigation required.')
    from autot.paper_trade.service import STATE_FIELDS
    if type(trade.get('revision')) is not int or trade['revision'] < 0:
        raise RecoveryRequired('A reviewed ledger revision is required.')
    # Bind all immutable snapshot/confirmation fields, including settings, sizing,
    # original signal evidence and confirmation identity. Mutable state is excluded.
    intent = {key: value for key, value in trade.items()
              if key not in {*STATE_FIELDS, 'revision', 'trade_id'}}
    evidence = dict(proposal_version=2, trade_id=trade['trade_id'], reviewed_revision=trade['revision'],
                    execution_intent_sha256=hashlib.sha256(canonical(intent).encode()).hexdigest(),
                    original_eligible_at=trade['eligible_at'],
                    corrected_eligible_at=corrected.isoformat(),
                    original_calendar=deepcopy(trade.get('calendar', {'source': 'weekday-fallback', 'version': '1'})),
                    corrected_calendar=calendar.metadata(),
                    reason='EXCHANGE_HOLIDAY_SCHEDULING_MISMATCH',
                    signal_time=trade['signal_time'], created_at=trade['created_at'])
    evidence['proposal_id'] = hashlib.sha256(canonical(evidence).encode()).hexdigest()
    return evidence


def execution_eligibility(trade, calendar):
    recovery = trade.get('calendar_recovery')
    if recovery:
        reviewed_revision = recovery.get('reviewed_revision')
        if (recovery.get('proposal_version') != 2 or type(reviewed_revision) is not int
                or not recovery.get('authorized_by') or not recovery.get('authorized_at')
                or recovery.get('authorization_revision') != reviewed_revision + 1
                or trade['revision'] < recovery['authorization_revision']):
            raise RecoveryRequired('Recovery authorization is invalid; review again.')
        # Subsequent diagnostic writes may advance the revision. Validate against
        # the revision actually authorized, never reinterpret it as new approval.
        reviewed = dict(trade, revision=reviewed_revision)
        plan = proposal(reviewed, calendar)
        if canonical(authorized_proposal(recovery)) != canonical(plan):
            raise RecoveryRequired('Authorized recovery intent or calendar no longer matches.')
        return utc(recovery['corrected_eligible_at'])
    plan = proposal(trade, calendar) if trade['status'] == 'PENDING_ENTRY' else None
    if plan:
        raise RecoveryRequired('Holiday eligibility requires explicit authorization of a recovery proposal.', plan)
    return utc(trade['eligible_at'])


def diagnose(path, calendar=None):
    """Read-only URI, no Ledger construction, migration, heartbeat or provider call."""
    calendar = calendar or SessionCalendar()
    with sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        results = []
        for row in db.execute('SELECT * FROM trades'):
            trade = dict(json.loads(row['snapshot']), **json.loads(row['state']), trade_id=row['trade_id'], revision=row['revision'],
                         confirmation_key=row['confirmation_key'], opportunity_id=row['opportunity_id'],
                         intent_key=row['intent_key'])
            trade.setdefault('configuration_source', 'PRE_SETTINGS_BASELINE')
            try:
                plan = proposal(trade, calendar)
                results.append(dict(trade_id=trade['trade_id'], symbol=trade['symbol'], proposal=plan))
            except ValueError as error:
                results.append(dict(trade_id=trade['trade_id'], symbol=trade['symbol'],
                                    category=getattr(error, 'code', 'EXECUTION_UNVERIFIED')))
        return results


def require_account_frontier(trades, currency, when, *, entry=False):
    """Reject present-state substitution when a historical account view is needed.

    This is a gate, not a replay/migration of pre-existing executions. Operational
    timestamps (audit recording, review, hold authorization) are not market events.
    """
    when = utc(when)
    for trade in trades:
        if trade['currency'] != currency:
            continue
        if any(trade.get(key) and utc(trade[key]) > when for key in
               ('created_at', 'filled_at', 'closed_at', 'cancelled_at', 'last_checked_at')):
            raise HistoricalAccountStateUnverified('Account contains later events; historical reconstruction is required.')
        if entry and trade.get('closed_at') and utc(trade['closed_at']) == when:
            raise HistoricalAccountStateUnverified('Same-bar exit must not fund a historical entry.')


def require_admission_frontier(snapshot, trades, calendar):
    """New manual admissions require an up-to-date execution frontier.

    Held and calendar-gated reservations remain deliberately frozen by existing
    operator policy. They neither release capital nor realize hypothetical P&L.
    """
    from autot.paper_trade.sessions import BAR
    when = utc(snapshot['created_at'])
    require_account_frontier(trades, snapshot['currency'], when, entry=True)
    for trade in trades:
        if (trade['currency'] != snapshot['currency'] or trade['status'] not in ('PENDING_ENTRY', 'OPEN')
                or trade.get('operational_hold') or trade.get('calendar_recovery')):
            continue
        try:
            start = utc(trade['last_checked_at']) + BAR if trade['last_checked_at'] else execution_eligibility(trade, calendar)
        except RecoveryRequired:
            continue
        if next(calendar.completed_starts(trade['market'], start, when), None) is not None:
            raise HistoricalAccountStateUnverified('Update positions before admitting another trade; account execution is overdue.')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Read-only paper calendar recovery proposals')
    parser.add_argument('ledger', type=Path)
    print(json.dumps(diagnose(parser.parse_args().ledger), indent=2))
