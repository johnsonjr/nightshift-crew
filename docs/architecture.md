# nightshift-crew architecture

nightshift-crew is the Omega multi-agent crew that fixes real SonarQube issues
overnight on the `johnsonjr/click` and `johnsonjr/requests` forks of
[pallets/click](https://github.com/pallets/click) and
[psf/requests](https://github.com/psf/requests). Tirion is the main code writer,
an independent Verifier reviews every change, and a SonarQube PR quality gate
must pass before any fix is merged.

## Roles

- **Watcher** — polls SonarQube for open issues on the click and requests
  forks. It triages findings against the safety policy
  (`config/safety.json`: allowed repos, rule prefixes, per-night issue cap) and
  enqueues only issues deemed safe to attempt. Enqueueing is idempotent: the
  same SonarQube issue key never enters the queue twice, so repeated polling
  cycles cannot duplicate work.
- **Fixer** — takes one queued issue at a time and invokes Tirion headless on a
  fresh branch cut from the fork's base. Tirion writes the code change; the
  Fixer then runs the project's test suite and only proceeds when tests are
  green. On success it opens a pull request with the fix.
- **Verifier** — independently re-runs the test suite from a clean checkout of
  the PR branch and reviews the diff against the reported issue. It does not
  trust the Fixer's output: it confirms the findings actually cleared and the
  change is minimal and in scope. It also confirms the SonarQube PR quality
  gate result. Only a Verifier approval allows a merge.
- **Reporter** — collects the outcome of every item processed overnight (fixed,
  failed, skipped, merged, rejected) and writes the morning report summarizing
  what the crew accomplished and what still needs attention.

## Data flow

1. Watcher polls SonarQube issues for both forks and applies the safety
   policy from `config/safety.json` (allowed repos, allowed rule prefixes,
   `max_issues_per_night` cap).
2. Safe issues are enqueued into a persisted work queue, one item per
   SonarQube issue, with the issue key as the idempotency identity.
3. Fixer dequeues an item, runs Tirion headless on a dedicated branch, and
   runs the tests. A green run leads to an opened PR; a red run marks the item
   failed and moves on.
4. Verifier re-runs tests, reviews the diff, and checks the SonarQube PR gate.
   On approval the PR merges; on rejection the item is recorded as rejected.
5. Reporter reads the persisted checkpoints and queue state and emits the
   morning report.

Each step writes its outcome before moving on, so the queue, checkpoints, and
reports stay consistent with what actually happened even if the crew is
interrupted mid-run.

## Crash recovery

All crew state is persisted, not kept in memory:

- **Persisted queue** — the work queue of enqueued issues lives on disk, so a
  crash loses nothing that the Watcher already accepted. Items carry their
  SonarQube issue key, which is what makes enqueueing idempotent: a restart
  that re-polls SonarQube will not re-add issues already queued or processed.
- **Checkpoints** — every role records a checkpoint when it finishes an item
  (queued, attempted, tests-run, PR-opened, verified, merged, failed,
  rejected). Checkpoints are append-only and keyed by issue key plus stage.
- **Zero repeated finished items** — on restart, each role reads the
  checkpoints first and skips any item whose pipeline already reached a
  terminal or completed stage. An item that finished before the crash is never
  re-fixed, re-verified, re-merged, or double-counted in the report; at worst
  an item whose crash happened mid-stage resumes from its last completed
  checkpoint.

## Quality gates

Two gates stand between a fix and its merge:

- **SonarQube gate** — the SonarQube PR quality gate must pass on every pull
  request, and the gate is also monitored on `main` so a regression that slips
  through is visible immediately. `require_sonarqube_gate` in
  `config/safety.json` makes the PR gate mandatory for the crew.
- **Tests green before merge** — the Fixer runs the test suite before opening
  a PR, and the Verifier independently re-runs the same suite before
  approving. `require_tests_pass` in `config/safety.json` enforces this: no PR
  is merged with failing tests, even if the SonarQube gate is satisfied.

A fix merges only when both gates pass and the Verifier has approved; anything
else stays open, unmerged, and is reported on.
