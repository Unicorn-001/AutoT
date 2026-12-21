# AutoT development protocol

Apply these instructions throughout this repository. They govern development
process only. They grant no product, release or operational authority.

## Establish scope before editing

Read the relevant sections of the approved documents before implementation
or review. Use each for its stated purpose.

- [Product vision](AUTOT_PRODUCT_VISION.md) defines scope and release boundaries.
- [Master roadmap](AUTOT_MASTER_ROADMAP.md) controls milestone order, ownership and change approval.
- [V1 acceptance](AUTOT_V1_ACCEPTANCE.md) defines minimum release gates and evidence.
- [Development backlog](AUTOT_DEVELOPMENT_BACKLOG.md) records defects, priorities and deferred work.
- [Server readiness](SERVER_READINESS_V1.md) documents operational restrictions, isolation, recovery and platform evidence.

Check `git rev-parse --show-toplevel`, `git branch --show-current`,
`git rev-parse HEAD` and `git status --short --branch --untracked-files=all`.
Inspect existing staged, unstaged and untracked work. Compare the checkout
with the requested baseline and latest accepted evidence. Historical test
revisions can differ from HEAD. Resolve unexplained discrepancies before
dependent edits. For M7 use `feature/server-readiness-v1` unless the owner
approves another branch or worktree.

Identify the authorized milestone, task, applicable gates, allowed changes,
non-goals, validation plan and rollback. Work on one approved package at a
time. A queued or next milestone does not authorize starting it. Preserve
scope, order and acceptance criteria. Never silently skip or lower a gate.
If instructions conflict, pause affected work for owner resolution. Record
unrelated defects and ideas through the backlog and roadmap change process.
Obtain explicit owner approval before expanding scope.

## Milestone workflow

1. Verify the baseline and approved scope.
2. Establish numbered requirements traceability before implementation.
3. Implement and test only the authorized changes.
4. Report implementation results, evidence, omissions and residual risks.
5. Conduct a separate adversarial acceptance review against the original requirements. Challenge failure, interruption and ownership assumptions where applicable.
6. Correct confirmed defects within scope, add permanent regression coverage and revalidate affected evidence.
7. Reconcile every requirement with the final implementation and evidence. Passing tests alone cannot complete a milestone.
8. Obtain explicit owner acceptance. Agents cannot approve their own work on the owner's behalf.
9. Update the relevant planning evidence with the decision, date, scope and remaining restrictions.
10. Commit and push only when the owner authorizes those actions.

## Traceability and continuation

For every development and acceptance task, maintain a numbered checklist.
Keep stable unique IDs and the original wording or a precise source reference.
Include owner instructions that exist only in the conversation in the saved
requirements. Use one row per requirement.

| ID | Original requirement and source | Implementation status | Files and functions | Regression tests | Actual verification evidence | Gaps, limitations or approved deferral |
|---|---|---|---|---|---|---|
| 01 | Task ID and source clause | NOT STARTED | Pending | Pending | None yet | Next check |

Use only `NOT STARTED`, `IN PROGRESS`, `IMPLEMENTED BUT UNVERIFIED`,
`VERIFIED`, `BLOCKED` or `DEFERRED BY APPROVED ROADMAP` for these rows.
Require observed evidence for VERIFIED and cite the approved roadmap
disposition for deferral. Keep the separate V1 release-gate vocabulary.

For active development, keep one rolling Markdown file at the repository
root, `AUTOT_CHECKPOINT.md`. Read it on resume. Create it when work starts
and update it in place after each significant implementation or validation
stage and before handoff. Use these headings.

- **Baseline and scope** — update time, branch, HEAD, accepted baseline, milestone, task and boundaries.
- **Requirements** — original requirements, sources and the checklist above.
- **Progress** — completed work, exact changed-file inventory, pre-existing changes, reproduced defects and corrections.
- **Verification** — commands, environment, actual outcomes and durable evidence references.
- **Continuation** — outstanding IDs, blockers, remaining validation and exact next actions in order.
- **Decisions** — acceptance and authorization status, owner decisions and actions still prohibited.

Persist enough detail on disk to resume without chat history or temporary
logs. Exclude credentials, tokens, private account details and sensitive
runtime records. Reconcile the file with Git and actual evidence after an
interruption. Preserve unfinished changes and identify unverified work
explicitly. Reuse the file after accepted evidence is recorded in the
planning documents. Avoid per-session archives.

When remaining allowance is visible, use these approximate reminders.
They are advisory. If usage is unavailable, use stage boundaries and
context pressure. Never infer a percentage or claim unperformed validation.

| Remaining | Action |
|---|---|
| 50% | Assess coverage against the checklist. |
| 25% | Prioritize outstanding requirements and safety checks. |
| 10% | Save detailed continuation evidence and incomplete work. |
| 5% | Avoid substantial new work unless the owner explicitly agrees. |

## Protect sources, data and ownership

Preserve strategies, indicators, signals, ranking, sizing, risk controls,
chronological execution, historical trades and frozen research. Protect
operational and forward-test runtimes, user backups, unrelated worktrees
and uncommitted owner changes.

Require explicit authorization for the specific milestone and action before
activating services, executing trades, contacting brokers, migrating or
restoring real data, modifying production databases or deploying. Verify
runtime identity, service state and ownership before authorized maintenance.
Fail closed on uncertainty. Never bypass ownership or safety controls,
remove locks or force-stop processes to make a check pass.

A7 remains BLOCKED pending release evidence and owner authorization.
Development acceptance, passing tests and successful preflight grant no
activation, migration, deployment or external broker execution permission.

## Verification and Git handoff

- Reproduce defects before correction where practical. Preserve existing assertions and retain adversarial tests.
- Use synthetic fixtures and isolated offline environments. Before process startup set disposable home and temporary directories and separate absolute `AUTOT_DATA_DIR` and `AUTOT_BACKUP_DIR` outside the checkout. Follow the server-readiness isolation instructions. Keep credentials and external network calls out of regressions.
- Run relevant focused tests, then the complete offline suite for implementation changes. Reuse valid evidence when source, tests and relevant conditions are unchanged and repetition is unnecessary. Cite the prior run and explain applicability.
- Record exact commands, revision and local changes, platform, fixture, results including failures and skips, and limitations. Distinguish simulation from target-platform or manual checks, and isolation from directly verified preservation.
- Check for unintended source or data changes, external calls, leftover test processes and artifacts. Clean up only owned disposable resources after verifying release. Preserve evidence if ownership is uncertain.
- Review all diffs and untracked files. Run `git diff --check` and `git diff --cached --check`. Check new untracked files separately. Report exact final Git status and changed paths, distinguishing prior work from this task.
- Stage only explicitly scoped paths. Preserve unrelated changes. Require owner authorization before committing, pushing, merging, deploying or running destructive Git commands. Use meaningful commit messages and verify the resulting state.
