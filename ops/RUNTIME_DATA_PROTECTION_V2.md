# Runtime data protection V2

This release protects runtime records without changing strategies or trading history.
Use the updated application for restoration and keep broker execution quarantined.
After corrective development, all application broker execution is denied pending the
separate reconciliation and audited authorization milestone, including adopted legacy
environments. There is no automatic or manual unlock command in this release.
Backup and restore never start services, send notifications, reconcile with eToro, or
submit orders. Real-money execution remains disabled by the existing adapter.

## Runtime inventory and backup requirements

`autot/runtime_inventory.py` is the central allowlist. `status` and `check` expose its
full inventory; `check` fails on unknown databases, unsafe files and evidence of lost
broker history. Backup fails on unknown databases, including files detected by their
SQLite header despite a nonstandard extension. Unknown ordinary files are listed,
excluded, and require operator review. SQLite header detection applies before generic
folder/filename exclusions. Only the four exact registered cache/archive database paths
are exempt from unknown-database rejection; a database hidden under a cache, report,
credential, log or archive name is otherwise rejected. Presence beneath the data root alone never
authorizes inclusion.

| Store | Classification | Contents and recovery requirement |
| --- | --- | --- |
| `paper_trading/ledger.sqlite3` | Required critical | Accounts, every historical trade/snapshot, audit events, operational holds and hold authorization history, monitor runs/status, notification outbox/checkpoints/health |
| `scanner/scans.sqlite3` | Required critical | Scan requests/results/history, schedule consumption keys, worker status and notification outbox |
| `settings/settings.sqlite3` | Required critical | Immutable strategy revisions, profiles, changes and saved operational settings |
| `market_context/market_context.sqlite3` | Required critical | Assessments and quote provenance |
| `real_trade_journal/real_trade_journal.sqlite3` | Required critical | Historical real-trade journal snapshots and execution annotations |
| `broad_market_context/assessments.sqlite3` | Feature-dependent critical | Preserve all existing broad-market evidence |
| `sector_context/assessments.sqlite3` | Feature-dependent critical | Preserve all existing sector evidence |
| `broker/executions.sqlite3` | Feature-dependent critical | Entire `executions` and `execution_events` tables, including unique intent/request/paper identifiers, JSON payloads and audit history |
| `broker/initialized.json`, `broker/recovery.json` | Feature-dependent critical | Historical initialization evidence and restore quarantine; preserve when present |
| `runtime_identity.json`, `broker/identity.json` | Feature-dependent critical | Matching local identity witnesses; preserve when present, never rebind during restore |
| Explicit legacy CSV/JSON paths in `FILES` | Feature-dependent critical | App settings CSV, US/UK watchlists, legacy portfolio/open journal/trade history, named manual trading journals and portfolios |
| `cache/`, `universe_cache/`, provider timezone/ISIN caches | Rebuildable | Excluded; identical historic provider responses are not guaranteed |
| Cookie databases, environment/credential/secret files, private keys | Credentials | Excluded; provision credentials separately |
| Locks, SQLite WAL/SHM/journal sidecars, logs, OS metadata | Transient | Excluded; committed SQLite state is captured through the backup API |
| Known derived legacy backtest/shortlist/opportunity exports | Rebuildable | Excluded from V2; source evidence remains in runtime databases where implemented |
| `audit_checkpoint_backups/` | Historical backup | Old manual audit snapshots, excluded; preserve/archive independently |
| Everything else | Unclassified | Listed and excluded; unknown databases block backup |

The inventory covers the selected `AUTOT_DATA_DIR`. Custom store paths, custom universe
files and legacy helpers targeting another checkout-relative `data_storage/processed`
require a separate inventory. No files outside the selected root are swept into backup.
Future persistent stores must be added to the allowlist with tests and recovery rules.

A missing broker journal with no reliable initialization evidence is reported as
`not_initialized_or_unknown`: absence alone cannot establish that execution never occurred.
An initialization marker or orphan broker sidecars indicates `unexpected_loss`, which
blocks backup and new journal initialization. A restore explicitly lacking broker
history is `restored_without_history`; it can be backed up but remains quarantined.
Existing empty/truncated broker databases are rejected rather than initialized.
Journal inspection no longer creates initialization evidence or missing journals. A
legacy deployment without identity evidence remains unverified and blocked. No absence
is treated as permission for first use. Explicit adoption can record existing history
for inspection, but cannot authorize execution or replace missing history.

## Manifest and verification

New sets use `format: autot-backup`, `version: 2`, plus `manifest.sha256` for accidental
manifest damage detection. The manifest includes:

- Start/completion times with timezones, source directory, Git commit and dirty state.
- Required/optional database lists and a complete inventory with path, kind,
  classification, presence/missing state, inclusion decision and explanation.
- Included file byte sizes and SHA-256 hashes; SQLite user/schema versions, complete
  schema definitions and source journal mode.
- Operational consistency, broker-history coverage and restore recovery implications.
- Creation-time integrity, foreign-key, checksum, schema and heuristic credential checks.

Verification rechecks actual files without writing to the set. It rejects unsupported
versions, malformed inventories, duplicate/traversing paths, symlinks, unexpected or
missing files, checksum differences, damaged databases and schema mismatches. V2 also
requires the existing operational-hold/checkpoint tables. V1 retains its historical
schema requirements and supplemental file policy, and can still be verified/restored.
V1 cannot claim broker coverage. Restoring either version creates a new quarantine.
Checksums are not signatures: an attacker able to rewrite all files and checksums can
forge a set. Keep the backup repository outside untrusted write access.

Creation uses SQLite's online backup API, including committed WAL records, then checks
the independent snapshots. It never migrates or rewrites source records. Private staging,
verification, file/directory flushing and atomic rename prevent partial sets from being
listed as successful. Errors before publication clean staging; directory-flush failures
attempt to withdraw publication. Abrupt process/power loss can leave hidden staging;
inspect it manually after confirming no operation is running. Filesystem/OS durability
still depends on local storage honoring flush/rename semantics.

## Online and quiescent semantics

Default `backup` reports `online_per_database`: each SQLite database is internally
consistent, but snapshots can represent different times. There is no cross-database
transaction. Legacy supplemental files must have their writers stopped; pre/post hashes
and inventory comparisons detect changes but cannot prove application-level coherence.

`backup --quiescent` reports `quiescent_sqlite` only after acquiring:

1. An exclusive runtime barrier held against all updated SQLite store contexts and
   broker submission operations, including initialization.
2. Existing monitor/update/notification and scanner/scheduler/submission/notification
   service locks, nonblocking.
3. SQLite `BEGIN IMMEDIATE` reservations on every included database, held until capture
   and verification finish, to exclude even uncoordinated SQLite transactions.

It never terminates a process. An active writer/service or unavailable reservation
causes failure. SQLite read connections perform the actual backup; reservation
connections close without committing any changes. Normal app operations hold the shared
barrier only for their existing database contexts; broker actions hold it through network
submission and persistence. Do not unlink lock files.

Legacy supplemental CSV/JSON writers do not participate in a trustworthy barrier.
Quiescent mode therefore refuses those files; broker initialization/recovery markers
and the two immutable identity witnesses are the only supported supplemental files in this mode. The current production layout
contains legacy files, so use a manually stopped-writer online backup for migration.
Do not remove critical legacy files just to obtain a quiescent label.

This is a database writer exclusion mechanism, not a distributed or cross-database
transaction. Stop older binaries, external scripts and manual file editors before a
migration-quality backup; they may create/remove databases or write arbitrary files
without participating. Also stop service managers/timers from restarting writers.
Neither the label nor a backup proves external broker state at any instant.

## Restoration and broker recovery

Restore only to a new, nonexistent directory outside both the live root and backup set.
Existing empty destinations are refused. Symlink destinations/ancestors are refused.
Both source and staged copy are verified before publication; failures never intentionally
publish a ready destination. The restore copies database history byte-for-byte and adds
only a fresh `broker/recovery.json` with a unique recovery generation, source-manifest
hash, backup time and broker-history availability. It replaces any old recovery marker;
old reconciliation/authorization claims cannot enable a newly restored environment.

Every execution client pins an explicit `ExecutionBinding` at construction: the runtime
root, execution-journal path, paper-ledger path, demo mode, optional public account ID,
and original environment root. Guards reject root drift, changed client configuration,
symlink/hard-link aliases, alternate service paths, missing/malformed identity evidence,
and replaced files. The journal and paper ledger must be distinct canonical files within
the explicit root; custom journal locations are supported only through explicit binding,
never by guessing a parent directory.

Local identity is witnessed in `runtime_identity.json`, `broker/identity.json`, and the
journal's immutable `broker_runtime_identity` table. Each contains matching runtime,
journal and adoption UUIDs, canonical paths, filesystem device/inode identities, mode,
optional account ID, adoption operator/time, `account_verified: false`, and
`state: ADOPTION_REQUIRED`. Existing execution/event rows are unchanged. Paper-ledger
bytes are not modified. Device/inode changes after a move, replacement or filesystem
migration intentionally require review; they never silently rebind an identity.

The service, adapter and execution-route transport validate before opening execution
coordination locks or reaching network code. Missing `recovery.json` is no longer an
allow condition. A restored database still has copied source identity/path/file evidence,
or (for V1/legacy backups) no valid identity; either condition denies execution even if
all sidecar markers are lost. Restoring never rewrites journal identity or repairs evidence.
Read-only account/market operations remain separate; restoration calls neither.

Account ID is only a public label where available, not inferred from credentials. No
external account has been verified by adoption. Matching mode/account labels and local
identity therefore still cannot authorize a request. There is no accepted `AUTHORIZED`
state, and changing a JSON status field cannot grant permission. Explicit per-order
reconciliation may inspect/update existing journals, but cannot unlock execution.

**There is deliberately no broker unlock command in this milestone.** Existing per-order
lookup cannot prove complete account history, orders after the backup, uncertain requests
without broker IDs, or activity from another application. Before any future reviewed
recovery authorization procedure can permit execution, the operator must reconcile:

- All account positions, open/close orders, fills and transactions since before the
  backup through the current time, including orders submitted after capture.
- Every intent/request/order/position identity and uncertain opening or closing submission.
- Any missing history, external/manual activity, duplicate intent and partial fill.
- Fresh evidence tied to this restore generation and the current journal, with explicit
  operator authorization and invalidation if that evidence changes or becomes stale.

Unresolved or missing evidence means execution remains disabled. Do not delete the marker,
replay uncertain submissions, reuse old authorizations, or start a second broker writer
as a recovery shortcut. New authorization functionality needs its own reviewed design;
this release supports safe data recovery and inspection, not resumed broker execution.
Older application versions and arbitrary privileged code can bypass these new safeguards.
Local checks cannot defend against intentional raw network calls, complete forgery or
wholesale deletion of all evidence; nevertheless a completely empty/unverifiable root
remains denied by this version. Never run an old binary against a restored root.

Restoration itself never delivers notifications or starts workers. Outbox status and
attempt/checkpoint fields are preserved exactly. If an operator later starts notification
workers, old pending entries can duplicate messages previously accepted remotely;
review delivery evidence before enabling them. The same explicit review applies to
paper catch-up and scanner schedules. Do not rewrite historical trades to make them
match current external state.

## Credential and storage protection

No secret environment file or provider cookie cache is copied. Existing settings models
contain no credential fields; eToro transport redacts configured keys and sensitive
response fields before persistence. Critical stores can still contain arbitrary legacy
JSON/free text or old provider responses. Staged data is scanned for common credential
keys/private-key markers and currently configured secret values (minimum eight bytes),
without printing matches. Suspected credentials abort backup/verification; source
records are never silently sanitized. Review and rotate exposed credentials separately.

This is heuristic detection, not proof that all credentials are absent: unknown, encoded,
fragmented, short, or nonstandard secrets may evade it. The scan does not load `.env`
or print secret values. File names, schema definitions and trading records are private
metadata too. Treat all backup sets as sensitive regardless of the scan result.

New set/restore roots are private (0700), copied files are 0600, and the backup repository
should be owned by the service account with 0700 permissions. Existing repository
permissions are not changed automatically. Use local SQLite-capable disk and enough
free space for all snapshots and staging. Keep encrypted off-device copies, separate
retention, secured transfer and independent encryption-key recovery. Verify after transfer
and rehearse isolated restoration. Persistent credential management is outside this work.

## Manual commands and migration order

From this checkout, after manually confirming all relevant production writers are stopped:

```sh
venv/bin/python -m autot.ops status
venv/bin/python -m autot.ops check
venv/bin/python -m autot.ops backup --output "$HOME/AutoT-backups"
venv/bin/python -m autot.ops list-backups --output "$HOME/AutoT-backups"
```

Set `AUTOT_BACKUP_SET` to the exact path returned by backup, then:

```sh
AUTOT_BACKUP_SET="$HOME/AutoT-backups/autot-<timestamp>-<id>"
venv/bin/python -m autot.ops verify-backup "$AUTOT_BACKUP_SET"
venv/bin/python -m autot.ops restore "$AUTOT_BACKUP_SET" --destination /private/tmp/AutoT-restored-v2
AUTOT_DATA_DIR=/private/tmp/AutoT-restored-v2 venv/bin/python -m autot.ops check
```

The destination must not already exist; choose a new name for each rehearsal. The
supplied historical V1 set can be checked with:

```sh
venv/bin/python -m autot.ops verify-backup "$HOME/AutoT-backups/autot-20261209T083254.125839Z-0a282c62"
```

For a SQLite-only deployment with no legacy supplemental files, stopped old processes
and updated binaries, the additional supported command is:

```sh
venv/bin/python -m autot.ops backup --quiescent --output "$HOME/AutoT-backups"
```

For server migration, preserve the original data root; copy a completed verified backup,
compatible reviewed code (including uncommitted changes if applicable) and separately
provisioned credentials to the new host. Restore into isolation, run offline checks,
review historical trades/holds/settings/outboxes and reconcile external broker evidence.
Do not start services automatically. Broker execution remains quarantined. Start any
paper/scanner/notification services only after separate operator review of their recovery
and notification implications. Retain the old root and off-device backups.

## Explicit conservative legacy adoption

Adoption is optional, offline, and **does not authorize any opening or closing order**.
Keep all writers stopped and retain a verified backup first. Review the selected runtime
root and its existing journal/paper-ledger paths; missing history must be recovered from
verified evidence, never fabricated as an empty database. Do not adopt a restored root.
The command rejects existing identity evidence rather than overwriting or repairing it.

For a future explicitly approved local operation (not performed during development):

```sh
AUTOT_DATA_DIR=/absolute/canonical/runtime venv/bin/python -m autot.ops adopt-broker-identity \
  --journal /absolute/canonical/runtime/broker/executions.sqlite3 \
  --paper-ledger /absolute/canonical/runtime/paper_trading/ledger.sqlite3 \
  --operator 'responsible operator' --confirm-adoption
```

`--broker-account-id` may record a known public identifier; it remains unverified. Never
supply API keys or tokens as operator/account labels. The operation reserves the journal,
checks integrity, adds immutable identity/audit metadata, then writes the two private
identity witnesses. A partial failure leaves untrusted evidence and blocks execution;
there is no automatic retry/repair or permission fallback. Preserve the failed evidence
for review. Reopening a legacy journal alone creates no identity and no empty history.

Full broker reconciliation and audited recovery authorization are explicitly a separate
milestone. This release supplies no production execution grant, including for fresh or
legacy installations. Existing transport/idempotency contract tests use a narrowly scoped
mock authorization boundary; dedicated identity/recovery tests always exercise the real
guard and assert zero external side effects.
