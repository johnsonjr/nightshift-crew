# Gate 2 and submission checklist

Nothing here is submitted by a bot. JJ reviews the exact final version and
submits himself. Every value below comes from the real `night-20261221-v2`
run artifacts in [`evidence/night-20261221-v2/`](../evidence/night-20261221-v2/).

## Before Gate 2

- [x] `night-20261221-v2` finished: start 12:42 AM ET, end 7:57 AM ET (Dec 22, 2026; `2026-12-22T05:42:53.987000+00:00` to `2026-12-22T12:57:02.330000+00:00` UTC).
- [x] `python3 -m crew.validate_run --run-dir omega/.runs/night-20261221-v2 --min-hours 6.0`
      result: **PASS**, 5/5 checks ([validation-result.txt](../evidence/night-20261221-v2/validation-result.txt), [validation.json](../evidence/night-20261221-v2/validation.json)); 3198 events read, 0 skipped.
- [x] Unattended duration: **7.24 hours** (must be >= 6).
- [x] Heartbeats: count **425**, max gap **109 s** (allowed <= 180 s).
- [x] Duplicate verified issue keys: **0** (20 verified outcomes for 20 issue keys; must be zero).
- [x] Crash-recovery evidence: **2 SIGKILL drills passed**. [Fixer in flight](../evidence/night-20261221-v2/drill-fixer-in-flight.json) (`attempted` -> `failed`, orphan Fixer group observed and cleaned) and [after Fixer persist](../evidence/night-20261221-v2/drill-after-fixer-persist.json) (`tests_run` -> `verified`). Both: 0 repeated Fixer executions, 0 repeated Verifier executions, 0 failed-item reattempts, 7/7 trajectory assertions passed.
- [x] Morning report generated: [`morning-report-2026-12-22.md`](../evidence/night-20261221-v2/morning-report-2026-12-22.md) (20 verified, 1 honest failure left for a human, 3 still queued).
- [x] Scorecard: Verifier accepted **20**, not accepted **1**, acceptance rate **95%**, verdict files **21** (see the Trust ledger and Verifier scorecard section of the morning report).
- [x] Timeline: [`night-timeline-2026-12-22.md`](../evidence/night-20261221-v2/night-timeline-2026-12-22.md). Raw log: [`events.jsonl`](../evidence/night-20261221-v2/events.jsonl) (3,198 events). Checksums: [`SHA256SUMS.txt`](../evidence/night-20261221-v2/SHA256SUMS.txt).
- [x] Paid fallback spend from the spend ledger: **$0** (timeline: paid-fallback spend ledger not present, no paid fallback recorded); cap was USD 9.00 for that night.
- [x] SonarCloud quality gate on `main`: **OK** at `7785242`, 0 open issues, 0 security hotspots (must be OK).
- [x] PR `sprint2/b27-b28-morning-prep` ([PR #17](https://github.com/johnsonjr/nightshift-crew/pull/17)) merged after the run finished and Sonar was OK; evidence published in [PR #18](https://github.com/johnsonjr/nightshift-crew/pull/18) and [PR #19](https://github.com/johnsonjr/nightshift-crew/pull/19).
- [x] README evidence table updated with real links: [README evidence and demo](../README.md#evidence-and-demo). Repo tests: 237 pytest passed, ruff clean.
- [x] Demo video recorded (see `docs/demo-shotlist.md`): https://youtu.be/Ip0VMxahe84, 2:50.
- [ ] Harness audit: `hh audit-log runs/nightshift-dec16`: pending.
- [x] IP terms checked and flagged to JJ: the event page does not state IP terms; flagged to JJ. The repo is public under [Apache-2.0](../LICENSE), as JJ approved.

## Gate 2

- [ ] JJ's explicit approval of Gate 2 in chat: pending.

## WeMakeDevs submission form (draft; JJ confirms and submits)

| Field | Draft value |
| --- | --- |
| Project name | Night Shift Crew |
| Tagline | Four agents that work through SonarQube findings overnight and leave the merge decision to you |
| Repository URL | https://github.com/johnsonjr/nightshift-crew (public, Apache-2.0) |
| Demo video URL | https://youtu.be/Ip0VMxahe84 |
| Description | Night Shift Crew works through SonarQube findings while you sleep. A Watcher picks up open findings, a Fixer edits an isolated clone, a Verifier checks the diff and reruns the tests, and a Reporter writes the morning report. The core was built with Tirion, and the agents run on Omega. |
| Unattended run log (6+ h) | https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/night-timeline-2026-12-22.md and https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/events.jsonl (7.24 h unattended); same log in https://github.com/johnsonjr/nightshift-crew/tree/main/runs |
| Crash-recovery evidence | https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/drill-fixer-in-flight.json and https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/drill-after-fixer-persist.json |
| Sample morning report | https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/morning-report-2026-12-22.md |
| Team members | Johnson (solo) |
| Deadline | Dec 23, 2026, 11:59 PM IST (about 1:29 PM ET) |
| Final WeMakeDevs submission | [ ] JJ submits himself |
