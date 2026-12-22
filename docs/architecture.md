# nightshift-crew architecture

nightshift-crew is a four-role crew that works on real SonarQube issues
overnight, in the `johnsonjr/click` and `johnsonjr/requests` forks of
[pallets/click](https://github.com/pallets/click) and
[psf/requests](https://github.com/psf/requests). Omega runs the roles in order
and keeps the checkpoints. The crew produces verified local changes for a
person to review. It never commits, pushes, opens pull requests or merges.

## Roles

- **Watcher** polls SonarQube Cloud for unresolved issues in both forks. It
  applies the safety policy in `config/safety.json`: only the listed repos, no
  blocker issues, and only the listed rule prefixes (an empty list allows every
  rule). The issue key is the primary key of the queue, so polling again never
  adds the same issue twice.
- **Fixer** takes one queued issue at a time. It works on a new
  `crew/<issue-key>` branch in an isolated clone of the fork's local `main`. It
  tries OpenCode first, then Codex, then a paid DeepSeek model with a hard
  spending cap, moving on only when the previous agent leaves no diff. Setting
  `NIGHTSHIFT_FIXER_BACKEND=tirion` uses Tirion instead. The change must touch
  only the file named in the issue. The Fixer does not run the tests.
- **Verifier** is plain Python and calls no model. It runs as a separate process
  on the Fixer's working copy, and checks that the diff is not empty, touches
  only the expected file and adds no suppression comments. It then runs the
  project's full test suite, which must exit cleanly with at least the baseline
  number of passing tests: 2,681 for Click and 619 for Requests.
- **Reporter** writes the morning report: counts, items that need a person,
  what is still queued, and the Verifier's evidence for each item.

## Data flow

1. The Watcher writes safe issues to an inbox database.
2. The runner admits up to 12 new issues a night to the work queue. The nightly
   window resets at noon UTC.
3. The Fixer attempts one issue per cycle, up to 12 a night. A change confined
   to the right file moves the issue to `tests_run`, which means "ready for the
   Verifier". Anything else is marked `failed`.
4. The Verifier writes a verdict file and marks the issue `verified` or
   `failed`. Failed issues are not retried automatically.
5. The Reporter refreshes the report at the end of the cycle.
6. A person reviews each change and decides whether to open a pull request.

The queue also has `pr_opened`, `merged` and `rejected` statuses. The crew never
sets them; they are there for the manual steps after the run.

## Crash recovery

State is kept on disk in two places. SQLite holds the queue, attempts, results
and verification reservations. Omega's run store holds a checkpoint for each
workflow step. If they disagree after a crash, SQLite wins.

On restart, the runner resumes the unfinished Omega run from its last checkpoint
and settles the interrupted issue:

| State when the crew stopped | What happens on restart |
| --- | --- |
| Finished (`verified` or `failed`) | Skipped |
| Fixer process still running | Work waits until that process has gone |
| Fix started, valid change on disk | The change goes to the Verifier |
| Fix started, no valid change | Marked `failed`, not retried |
| Change saved, not yet verified | Verified once |
| Verification started, matching verdict saved | The verdict is used |
| Verification started, no usable verdict | Marked `failed` |

A valid change is the same single-file diff, on the expected branch and base
commit. If a digest was recorded before the crash, it has to match.

Two drills test this by killing Omega with SIGKILL: `npm run drill` stops it
during a fix, and `npm run drill:gap` stops it after the change is saved but
before Omega's checkpoint. Both use test fixtures and make no model calls.

## Quality gates

- **Tests** are enforced in code. The Verifier cannot mark an issue `verified`
  unless the test suite passes at or above the baseline.
- **SonarQube** checks this repository's own code. For fixes to Click and
  Requests, the Verifier does not rescan with SonarQube, so the reviewer needs
  to confirm that the issue has cleared.
- `require_tests_pass` and `require_sonarqube_gate` in `config/safety.json`
  state the policy for merging. No code reads them; the person merging applies
  them.

## Limits

A `verified` change is small, in the right file and breaks no tests. That does
not prove it is correct. Many of the issues are in workflow, shell and packaging
files that the test suites do not exercise, so human review matters most there.
