> Historical initial implementation report. The subsequent safety review and corrective
> development supersede its marker-only quarantine and unknown-database claims. Current
> behavior is documented in [the operating guide](RUNTIME_DATA_PROTECTION_V2.md). A
> corrective-development results section is appended below; original results remain as
> historical evidence.

# Runtime Data Protection V2 implementation report

Implemented on `feature/paper-monitor-scheduler-v1`, based on `3a7b1d0`.
Stopped for review without committing, pushing, merging, starting production services,
enabling broker execution, restoring over production, or changing strategies.

Two deliberate operational limits: quiescent mode refuses uncoordinated legacy CSV/JSON
stores, and restored broker execution remains quarantined with no unlock command.
See the [operating guide](RUNTIME_DATA_PROTECTION_V2.md) for recovery requirements.

## 1. Existing architecture findings

V1 already used SQLite's supported backup API, integrity/foreign-key/schema/hash checks,
private staging and atomic publication, isolated restoration and retention. It required
five databases, optionally covered broad/sector evidence, and broadly copied CSV/JSON
under four folders. It omitted `broker/executions.sqlite3`.

The eToro journal has `executions` (unique intent, request and paper trade IDs plus JSON
state) and `execution_events` (durable event history). Payloads contain order/position
IDs, confirmations, statuses, reconciliation data and uncertain opening/closing state.
The service persists intent before submission and already prevents duplicate/uncertain
replays. Actual external execution paths are `DemoService.submit/close`,
`EtoroDemoBroker.submit/close_position`, and `Client.request` execution routes. All now
check restore quarantine. Real-money execution remains rejected.

Worker locks alone do not cover UI settings, assessment or journal writers. The new
coordination module covers SQLite contexts and broker actions; quiescent capture also
holds existing service locks and SQLite write reservations. It does not alter monitor
calendar, scheduling or evaluation rules.

## 2. Runtime inventory before and after

| Store/group | Before | After |
| --- | --- | --- |
| Paper ledger, scanner, settings, market context, real journal | Five required databases | Same five required; explicit central classification, V2 hold/checkpoint schema checks |
| Broad and sector context | Optional when present | Feature-dependent critical; explicit missing/present entries |
| Broker execution journal | Omitted | Feature-dependent critical; full snapshot when present, explicit absence/loss reporting |
| Broker initialization/recovery evidence | None | Durable markers, included when present; fresh quarantine on every restore |
| Supplemental CSV/JSON | Broad folder/suffix inclusion | Named allowlist; unknown files excluded and listed |
| Unknown databases | Could be ignored | Detected by suffix or SQLite header; backup/check fail |
| Caches, secrets, transients, old audit backup | General exclusions | Per-file classification and exclusion reason |

The current root has all eight runtime databases and 12 selected legacy files: 20
currently includable critical files. Five known optional file paths are missing.
The supplied V1 backup contains 56 files and no broker journal. V2 intentionally excludes
rebuildable research exports that V1 copied.

The audit also found one historical audit database with sidecars, provider caches
(including `yfinance_cache/cookies.db`), and six unclassified reports/evidence files:
`analysis_focused_tests.txt`, `analysis_full_tests.txt`, `analysis_initial_tests.txt`,
`portfolio_validation.txt`, `settings_task_ledger_hashes.json`, and
`strategy_analysis_preservation.json`. These files are listed and not copied; no unknown
active database was found. Historical audit snapshots require separate archival retention.

## 3. Files modified and reasons

| Files | Reason |
| --- | --- |
| `autot/runtime_inventory.py` (new) | Central classifications, allowlist, discovery and missing-history evidence |
| `autot/runtime_coordination.py` (new) | Shared application barrier and exclusive quiescent capture support |
| `autot/backup.py` | V2 manifest/checksum, explicit inventory, broker snapshot, credentials scan, V1 compatibility, quiescence, restore hardening and publication failure handling |
| `autot/broker/recovery.py` (new) | Durable fail-closed restore quarantine and recovery-state reporting |
| `autot/broker/execution_store.py` | Initialization evidence, rejection of missing/truncated history, coordinated connections |
| `autot/broker/demo_service.py`, `autot/broker/etoro/broker.py`, `autot/broker/etoro/client.py` | Guard open/close/transport boundaries and coordinate in-flight execution |
| `autot/paper_trade/ledger.py`, `autot/application/scan_store.py`, `autot/settings/store.py`, `autot/real_trade_journal/service.py` | Coordinate existing SQLite write contexts without changing stored records or trading rules |
| `autot/market_context/store.py`, `autot/broad_market_context/store.py`, `autot/sector_context/store.py` | Coordinate direct SQLite initialization/save paths |
| `autot/application/recovery.py`, `autot/ops.py` | Inventory/recovery diagnostics and `backup --quiescent` |
| `tests/test_runtime_protection_v2.py` (new) | 38 new isolated protection tests |
| `tests/test_recovery.py`, `tests/test_sector_context_backup.py` | Update optional-store expectations and construct genuine V1 compatibility data; preserve original assertions |
| `ops/README.md`, `DEPLOYMENT.md`, `ETORO_INTEGRATION.md` | Update operational and broker recovery guidance |
| `ops/RUNTIME_DATA_PROTECTION_V2.md` (new), this report (new) | Detailed procedures, limitations and implementation evidence |

## 4. Manifest V2 design

V2 retains the familiar required/optional lists and file entries. It adds the complete
inventory (kind, classification, presence, inclusion, reason), operational consistency,
broker coverage/recovery implications, structured verification results, and a separate
`manifest.sha256`. Every included file has its byte size and SHA-256; SQLite entries
retain full schema, schema/user versions and original journal mode. Capture times and
Git commit/dirty status remain recorded.

Verification rejects malformed types, duplicate JSON fields/paths, unsafe paths/symlinks,
missing/extra files, unsupported versions, inconsistent inventories, corruption and
schema differences. Checksums detect accidental damage; they are not authentication.

## 5. Broker journal protection

The whole SQLite database is captured through the backup API, preserving all tables,
rows, indexes, uniqueness constraints and historical JSON/event payloads. Tests verify
uncertain/open/close metadata and audit history survive unchanged.

Missing history is not replaced during restore. New initialization markers distinguish
subsequent loss from absence without evidence. Truncated existing journals fail schema
validation. Older unmarked installations still have an unavoidable first-use-versus-loss
ambiguity, explicitly reported rather than guessed.

## 6. Recovery and reconciliation behavior

Every restore gets a fresh recovery ID and source-manifest hash in `broker/recovery.json`.
Any old marker/authorization is superseded. Presence of the marker blocks execution even
if malformed or claiming authorization. Service guards cover injected broker clients;
adapter/transport guards cover direct eToro entry points. No requests or notifications
are sent by restore. Missing journals cannot be initialized as substitutes.

There is no broker unlock command. Existing per-order lookup does not establish complete
external account history, especially post-backup orders and uncertain submissions without
IDs. Account-wide evidence reconciliation and a separately reviewed authorization
procedure are required before future re-enablement can be supported. No automatic replay
is introduced. This limitation is deliberate and documented; recovery of data does not
mean broker execution readiness.

## 7. V1 backward compatibility

V1 retains its historical inventory/schema/supplemental-file rules. It cannot declare
broker history. Both V1 and V2 restore to new destinations with fresh quarantine.
The actual supplied set was independently verified twice:
`~/AutoT-backups/autot-20261209T083254.125839Z-0a282c62` — version 1, 56 files, valid,
broker history absent. The source backup was not modified.

## 8. Credential findings

The allowlist excludes environment files, cookie caches, keys and credential files.
Staged critical data is scanned for common credential keys/private-key markers and
configured secret values, with no matched values printed. Suspected credentials abort
backup/verification without sanitizing production records.

A read-only scan of 20 selected production critical files plus one WAL found no matches.
No environment file was opened and no secret value was printed. This is heuristic:
unknown, encoded, short, fragmented or nonstandard credentials can evade detection.
Settings models have no credential fields; eToro already redacts configured keys before
persisting responses. Secure private trading data regardless of scan results. New set
and restore roots are 0700 and copied files 0600; secure existing repositories manually.
Use encrypted off-device storage, independent retention and restore rehearsals.

## 9. Validation results and investigated failures

Final focused command:

```sh
venv/bin/python -m pytest tests/test_runtime_protection_v2.py tests/test_backup.py tests/test_sector_context_backup.py tests/test_recovery.py tests/test_etoro.py tests/test_paper_holds.py -q
```

**213 passed in 6.47 seconds.** Includes inventory/unknown databases, broker inclusion
and loss, WAL snapshots, V1/V2 validation, corrupt/missing data, interrupts/disk/permission
failures, unsafe restores, quiescent exclusion, journal/hold preservation, duplicate and
uncertain order protection, credentials, notification preservation and no restore network
side effects.

Complete offline regression: `venv/bin/python -m pytest -q` — **1,776 passed in 38.93
seconds**, versus the supplied 1,738 baseline (38 added tests). `git diff --check` passed.

During development, an insertion error caused a collection SyntaxError and was corrected.
Two focused tests and one full-suite test assumed the V1 optional-store/manifest shape;
they were adapted to include the broker and explicitly construct V1 data. Existing
assertions were retained; no tests were skipped or weakened to obtain a pass. No final
failures remain.

Tests used temporary roots and mocked services. No actual broker orders or provider calls
were made as part of this implementation. Production database and sidecar SHA-256 hashes
captured during the audit remained identical through final verification. No production
record writes or store constructors were used; APP's completed trade and PHM's hold were
not edited. No services were started, and no production V2 backup or restore was performed.

## 10. Remaining risks and limitations

- Quiescent mode excludes supported SQLite writers; it refuses legacy supplemental files.
  The current production layout requires manual shutdown of all writers followed by the
  default backup command. Its manifest conservatively remains `online_per_database`.
- No cross-database transaction or external broker consistency is claimed.
- Restored broker execution remains blocked; complete-account reconciliation and a safe
  unlock/authorization workflow are not automated in this milestone.
- Older binaries do not honor new barriers/quarantine. Privileged manual marker deletion,
  direct network code and arbitrary external file replacement are outside these controls.
- Loss before creation of the initialization marker may be indistinguishable from first use.
- Files outside the selected runtime root need separate inventory. Historical audit backups
  and unclassified evidence need operator retention decisions.
- Later manual service startup may resend restored pending notifications; restore itself
  has no side effects. Inspect outboxes and recovery state before starting workers.
- Checksums are not signatures; credential scanning is heuristic; off-device storage,
  encryption and real target-host/filesystem qualification remain operational tasks.

## 11. Exact manual commands

Keep production writers stopped. From `/Users/sreedevpv/projects/AutoT`:

```sh
venv/bin/python -m autot.ops status
venv/bin/python -m autot.ops check
venv/bin/python -m autot.ops backup --output "$HOME/AutoT-backups"
venv/bin/python -m autot.ops list-backups --output "$HOME/AutoT-backups"
```

Use the exact new path printed by backup:

```sh
AUTOT_BACKUP_SET="$HOME/AutoT-backups/autot-<timestamp>-<id>"
venv/bin/python -m autot.ops verify-backup "$AUTOT_BACKUP_SET"
venv/bin/python -m autot.ops restore "$AUTOT_BACKUP_SET" --destination /private/tmp/AutoT-restored-v2
AUTOT_DATA_DIR=/private/tmp/AutoT-restored-v2 venv/bin/python -m autot.ops check
```

Choose a fresh nonexistent destination for each rehearsal. These commands do not start
services. To verify the supplied V1 set directly:

```sh
venv/bin/python -m autot.ops verify-backup "$HOME/AutoT-backups/autot-20261209T083254.125839Z-0a282c62"
```

`backup --quiescent` is available for deployments without legacy supplemental files;
it intentionally refuses the current production layout. Do not remove legacy critical
files to force that label. See the operating guide for the full migration sequence.

## 12. Final Git status

Branch remains `feature/paper-monitor-scheduler-v1`; HEAD remains `3a7b1d0`.
19 tracked files modified and 6 new files untracked, all belonging to this milestone.
No staged changes, commits, pushes, merges or destructive Git operations.

```text
 M DEPLOYMENT.md
 M ETORO_INTEGRATION.md
 M autot/application/recovery.py
 M autot/application/scan_store.py
 M autot/backup.py
 M autot/broad_market_context/store.py
 M autot/broker/demo_service.py
 M autot/broker/etoro/broker.py
 M autot/broker/etoro/client.py
 M autot/broker/execution_store.py
 M autot/market_context/store.py
 M autot/ops.py
 M autot/paper_trade/ledger.py
 M autot/real_trade_journal/service.py
 M autot/sector_context/store.py
 M autot/settings/store.py
 M ops/README.md
 M tests/test_recovery.py
 M tests/test_sector_context_backup.py
?? autot/broker/recovery.py
?? autot/runtime_coordination.py
?? autot/runtime_inventory.py
?? ops/RUNTIME_DATA_PROTECTION_V2.md
?? ops/RUNTIME_DATA_PROTECTION_V2_REPORT.md
?? tests/test_runtime_protection_v2.py
```

## 13. Suggested commit message

`feat(ops): add V2 runtime inventory, broker-safe backups and restore quarantine`

## Corrective development results

This section supersedes the initial marker-only enforcement findings above. Work continued
from the uncommitted V2 implementation; existing SQLite snapshot/verification/restore
work was retained. The corrective request supplied section 1 and ended at the section 2
inventory heading. The implemented inventory correction addresses the confirmed review
defect; no additional unseen requirements were assumed.

### Execution identity and default denial

- Each client pins an explicit `ExecutionBinding` to runtime, journal and paper-ledger
  paths, original environment root, mode and optional public account ID. The service
  checks its actual store and paper paths against that binding; adapter and direct
  execution-route requests enforce the same guard.
- Validation requires canonical paths without symlink or hard-link aliases, unchanged
  client configuration, consistent identity witnesses and unchanged filesystem identities.
  An environment change is denied before creating a lock under the changed root.
- Identity witnesses are `runtime_identity.json`, `broker/identity.json` and the immutable
  `broker_runtime_identity` journal table. They contain matching runtime/journal/adoption
  UUIDs, operator/timestamp, paths, file identities, mode and optional account label.
- All production opening and closing requests remain denied, including fully consistent
  adopted legacy runtimes. There is no supported authorization state or unlock procedure.
  Account labels are not treated as proof of authenticated broker account ownership.
- Deleting a restore marker does not grant execution. Copied identity evidence retains
  source paths/file identities; missing evidence, including V1 absence, is denied.
- Existing legacy journals can be inspected without silent identity creation. Missing
  journals are never created by `ExecutionStore`; its connections use SQLite `mode=rw`
  so an existing object cannot silently recreate a subsequently lost database.

### Conservative adoption and explicit scope decision

`autot.ops adopt-broker-identity --operator ... --confirm-adoption` records an existing
legacy journal's local provenance in a blocked inspection state. It requires intact,
canonical existing journal/paper files; no empty history is invented. It preserves
execution/event rows and paper bytes. It refuses existing identity evidence or a restore
marker. Partial publication remains blocked and is not repaired automatically.

Adoption was tested only in synthetic temporary directories, never in production.
Full account reconciliation and audited recovery authorization are explicitly deferred
to a separate milestone, as requested. This implementation does not provide an execution
grant even for a fresh installation. Arbitrary privileged code, intentional raw network
bypasses and wholesale forgery/deletion of all evidence remain outside local application
safeguards; an empty/unverifiable root still defaults to denial in this version.

### Inventory correction

Database recognition now checks suffix/header independently of generic folder and filename
exclusions. Only the exact registered Yahoo cookie/ISIN/timezone databases and the known
historical audit database can be excluded as known databases. New databases hidden under
cache, archive, generated-report, credential, environment or log names are unclassified
and block backup/check. The two new identity sidecars are feature-critical and preserved.
Existing V1 verification still passes; older V2 manifests are not required to invent
entries for identity sidecars introduced by this correction.

### Tests and preservation evidence

Final focused command:

```sh
venv/bin/python -m pytest tests/test_broker_identity.py tests/test_runtime_protection_v2.py tests/test_backup.py tests/test_sector_context_backup.py tests/test_recovery.py tests/test_etoro.py tests/test_paper_holds.py -q
```

Result: **254 passed in 6.73 seconds**.

Full offline regression: `venv/bin/python -m pytest -q` — **1,817 passed in 39.15 seconds**,
41 more cases than the 1,776 corrective baseline. `git diff --check` passed.

The added real-guard tests cover all six service/adapter/direct open/close boundaries,
missing/malformed evidence, marker deletion after V1/V2 restore, root drift and restart,
alternate journal paths, symlinks, same-path file replacement, mismatched paper/journal
pairing, account/mode/configuration mismatch, blocked legacy adoption, partial adoption,
identity backup preservation and databases hidden under exclusion names.

Pre-existing broker transport/idempotency tests now explicitly mock only the authorization
boundary because this milestone intentionally offers no production authorization grant.
Their original transport, concurrency, duplicate, uncertain-submission and other contract
assertions remain. New identity tests and V2 restore tests exercise real guards without
that mock. Synthetic legacy journals are explicitly provisioned by a test-only helper;
production code no longer creates them implicitly. One intermediate UI contract test
needed that explicit legacy-journal fixture; its assertions were retained and the final
focused/full suites passed.

Read-only production evidence checks after corrective testing:

- All 16 database/sidecar audit hashes unchanged.
- All 49 supplemental source files covered by the supplied V1 backup still match.
- Supplied V1 backup independently verifies: version 1, 56 files.
- No new identity sidecars created in production.
- No unclassified database found in the current production inventory.

No production services, broker requests, production adoption, V2 production backup or
production restoration were run. No strategy, paper trade or hold records were changed.
The preservation evidence has the same baseline limits identified in the safety review;
it is not a replacement for an authorized production-derived restore rehearsal.

### Files, Git state and remaining limitations

Additional corrective files are `autot/broker/identity.py`, `tests/broker_fixtures.py` and
`tests/test_broker_identity.py`. The existing V2 modules, documentation and fixtures were
updated in place. `tests/test_etoro.py` is additionally modified for the explicit legacy
fixture and isolated contract authorization boundary.

Git remains on `feature/paper-monitor-scheduler-v1`, HEAD `3a7b1d0`, with **20 modified
tracked files and 9 untracked files**, all unstaged. Tracked diff statistics at completion:
20 files changed, 374 insertions, 69 deletions. No commit, push or merge was performed.

The current production legacy CSV/JSON layout still cannot use `--quiescent`; its writers
must remain manually stopped for an ordinary migration backup. This correction does not
claim cross-database transactional consistency or verified external account state.
Filesystem identity changes intentionally block rather than automatically rebind after
migration. Credential scanning remains heuristic, checksums are not signatures, older
binaries lack these protections, and custom external stores still require explicit inventory.

Suggested eventual commit message:
`feat(ops): harden V2 backup inventory and fail-closed broker runtime identity`
