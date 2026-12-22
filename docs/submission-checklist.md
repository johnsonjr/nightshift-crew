# Gate 2 and submission checklist (draft skeleton)

Nothing here is submitted by a bot. JJ reviews the exact final version and
submits himself. Values marked `[PENDING RUN]` must be filled from real
run artifacts after `night-20261221-v2` finishes; never estimate them.

## Before Gate 2

- [ ] `night-20261221-v2` finished: start [PENDING RUN], end [PENDING RUN] (ET).
- [ ] `python3 -m crew.validate_run --run-dir omega/.runs/night-20261221-v2 --min-hours 6.0`
      result: [PENDING RUN] (attach full output).
- [ ] Unattended duration: [PENDING RUN] hours (must be >= 6).
- [ ] Heartbeats: count [PENDING RUN], max gap [PENDING RUN].
- [ ] Duplicate verified issue keys: [PENDING RUN] (must be zero).
- [ ] Crash-recovery evidence (drill result and/or resume events): [PENDING RUN].
- [ ] Morning report generated: `morning-report-[PENDING RUN].md`.
- [ ] Scorecard: `python3 -m crew.scorecard --run-dir omega/.runs/night-20261221-v2`: [PENDING RUN].
- [ ] Timeline: `python3 -m crew.timeline --run-dir omega/.runs/night-20261221-v2`: [PENDING RUN].
- [ ] Paid fallback spend from the spend ledger: [PENDING RUN] (cap USD 9.00 for that night).
- [ ] SonarCloud quality gate on `main`: [PENDING RUN] (must be OK).
- [ ] Open PR `sprint2/b27-b28-morning-prep` merged only after the run finished and Sonar is OK: [PENDING RUN].
- [ ] README evidence table updated with real links: [PENDING RUN].
- [ ] Demo video recorded from the real run (see `docs/demo-shotlist.md`): [PENDING RUN].
- [ ] Harness audit: `hh audit-log runs/nightshift-dec16`: [PENDING RUN].
- [ ] IP terms checked and flagged to JJ: [PENDING RUN].

## Gate 2

- [ ] JJ's explicit approval of Gate 2 in chat: [PENDING RUN].

## WeMakeDevs submission form (draft skeleton)

| Field | Draft value |
| --- | --- |
| Project name | Night Shift Crew [PENDING JJ CONFIRM] |
| Tagline | [PENDING JJ] |
| Repository URL | https://github.com/johnsonjr/nightshift-crew (visibility: [PENDING JJ]) |
| Demo video URL | [PENDING RUN] |
| Description | [PENDING JJ: short description of the Watcher / Fixer / Verifier / Reporter crew] |
| Unattended run log (6+ h) | [PENDING RUN: link] |
| Crash-recovery evidence | [PENDING RUN: link] |
| Sample morning report | [PENDING RUN: link] |
| Team members | Johnson (solo) |
| Deadline | Dec 23, 2026, 11:59 PM IST (about 1:29 PM ET); internal cutoff Dec 22, 6:00 PM ET |
