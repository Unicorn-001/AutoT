"""Explicit allowlist of runtime stores. Discovery never authorizes copying a file."""
import json
from pathlib import Path
from autot.runtime import data_dir

DATABASES = {
    'paper_trading/ledger.sqlite3': {'trades', 'paper_trade_events', 'notification_outbox'},
    'scanner/scans.sqlite3': {'scan_runs', 'scanner_status', 'notification_outbox'},
    'market_context/market_context.sqlite3': {'assessments'},
    'real_trade_journal/real_trade_journal.sqlite3': {'real_trades'},
    'settings/settings.sqlite3': {'revisions', 'profiles', 'changes'},
}
OPTIONAL_DATABASES = {
    'broad_market_context/assessments.sqlite3': {'assessments'},
    'sector_context/assessments.sqlite3': {'assessments'},
    'broker/executions.sqlite3': {'executions', 'execution_events'},
}
BROKER = 'broker/executions.sqlite3'
EXCLUDED_DATABASES = {
    'yfinance_cache/cookies.db', 'yfinance_cache/isin-tkr.db', 'yfinance_cache/tkr-tz.db',
    'audit_checkpoint_backups/ledger-before-paper-audit.sqlite3',
}
FILES = {
    'config/app_settings.csv', 'watchlists/us_watchlist.csv', 'watchlists/uk_watchlist.csv',
    'processed/paper_portfolio_state.json', 'processed/open_journal_entries.json',
    'processed/trade_history.csv', 'processed/trade_journal.csv',
    *('manual_trading/' + name + '.csv' for name in (
        'trades', 'us_trade_journal', 'uk_trade_journal', 'trade_journal',
        'uk_portfolio', 'us_portfolio', 'watchlist', 'portfolio_tracker')),
    'broker/initialized.json', 'broker/recovery.json',
    'runtime_identity.json', 'broker/identity.json',
}


def classify(relative):
    p = Path(relative)
    lower = relative.lower()
    if relative in DATABASES:
        return 'required_critical', 'Durable runtime records; required for restoration'
    if relative in OPTIONAL_DATABASES or relative in FILES:
        return 'feature_critical', 'Preserve whenever initialized/present'
    if (p.name.startswith('.env') or p.suffix.lower() in {'.pem', '.key'} or
            any(s in lower for s in ('credential', 'secret', 'token', 'cookie'))):
        return 'credentials', 'Authentication material must not be backed up'
    if p.parts[0] == 'audit_checkpoint_backups':
        return 'historical_backup', 'Prior manual audit snapshots; preserve separately, not active runtime databases'
    if p.parts[0] in {'cache', 'yfinance_cache', 'universe_cache'}:
        return 'rebuildable', 'Provider cache; may also contain authentication material'
    if p.name == '.DS_Store' or lower.endswith(('.lock', '-wal', '-shm', '-journal', '.log')):
        return 'transient', 'Locks/logs/SQLite sidecars are not standalone recovery data'
    if p.parts[0] == 'processed' and (p.name.startswith(('backtest_results_', 'top_shortlist_', 'trade_opportunities_')) or p.name == 'trade_opportunities.csv'):
        return 'rebuildable', 'Derived legacy research export'
    return 'unclassified', 'Requires operator classification; never copied automatically'


def inventory(root=None):
    root = Path(root) if root is not None else data_dir()
    found = {p.relative_to(root).as_posix(): p for p in root.rglob('*') if p.is_symlink() or not p.is_dir()}
    rows = []
    for relative in sorted(set(found) | set(DATABASES) | set(OPTIONAL_DATABASES) | FILES):
        classification, reason = classify(relative)
        p = found.get(relative)
        state = 'present' if p is not None else 'missing'
        kind = 'sqlite' if relative in DATABASES | OPTIONAL_DATABASES or Path(relative).suffix.lower() in {'.db', '.sqlite', '.sqlite3'} else 'file'
        if p is not None and (p.is_symlink() or not p.is_file()):
            state = 'unsafe'
        if p is not None and state == 'present':
            with p.open('rb') as stream:
                if stream.read(16) == b'SQLite format 3\0':
                    kind = 'sqlite'
        # A filename/folder exclusion never authorizes silently ignoring a new DB.
        if kind == 'sqlite' and relative not in DATABASES | OPTIONAL_DATABASES and relative not in EXCLUDED_DATABASES:
            classification, reason = 'unclassified', 'Unregistered database; explicit classification required'
        if relative == BROKER and p is None:
            evidence = any((root / name).exists() or (root / name).is_symlink() for name in ('runtime_identity.json', 'broker/identity.json', 'broker/initialized.json', 'broker/recovery.json', 'broker/executions.sqlite3-wal', 'broker/executions.sqlite3-shm'))
            state = 'unexpected_loss' if evidence else 'not_initialized_or_unknown'
            recovery = root / 'broker/recovery.json'
            if recovery.is_file() and not recovery.is_symlink() and not (root / 'broker/initialized.json').exists():
                try:
                    if json.loads(recovery.read_text()).get('broker_history_included') is False:
                        state = 'restored_without_history'
                except (OSError, ValueError, AttributeError):
                    pass
        rows.append(dict(path=relative, kind=kind, classification=classification, state=state,
                         included=p is not None and state == 'present' and classification in {'required_critical', 'feature_critical'},
                         reason=reason))
    return rows
