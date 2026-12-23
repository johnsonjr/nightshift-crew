# Demo video: plan and script

**Final video:** https://youtu.be/Ip0VMxahe84 (2:50). The scene times below are the original plan, so they
differ slightly from the final cut.

Target length was 2:45. The hard limit is 3:00. Everything on screen is real:
no slides, no mock output, and any sped-up footage is labelled.

If a command's output doesn't match the narration, change the narration.

## What the video has to show

From the [hackathon page and rules](https://www.wemakedevs.org/hackathons/nightshift):
Tirion building the project, the agents running, and the pull-the-plug test.
Staged demos and faked logs mean disqualification.

| Criterion | Points | Scenes | What the viewer sees |
| --- | ---: | --- | --- |
| Tirion and SonarQube | 25 | 2, 3 | Tirion's saved session fixing a Sonar finding; the commits that followed; green gate on `main` |
| Omega | 25 | 4, 5, 6 | One full four-role cycle; 7.24-hour log; SIGKILL and resume |
| Both tools working together | 20 (tie-break) | 2, 3, 4 | Sonar finds a problem in the crew, Tirion fixes it; Sonar issues feed the Omega crew |
| Would a real team leave this running? | 20 | 1, 4, 7 | Morning report, nightly cap, a failure reported plainly, human review |
| Demo video | 10 | All | Under 3 minutes, both tools, pull-the-plug test |

## Schedule

Submissions close Dec 23 at 11:59 PM IST, which is 1:29 PM ET. The internal
cutoff is Dec 22 at 6:00 PM ET.

| Step | Allow | Done when |
| --- | --- | --- |
| 1. Pre-flight checks | 20 min | Every box below is ticked |
| 2. Read-through with a timer | 10 min | Narration lands between 2:30 and 2:50 |
| 3. Record the screen, scene by scene | 40 min | Seven clips, no secrets visible |
| 4. Record the voice, then cut the clips to it | 40 min | One export, under 3:00 |
| 5. Upload and check in a private window | 15 min | The link plays while signed out |

If time runs short, shorten the Tirion log in scene 2 to 5 seconds and cut
scene 5. Don't cut scene 6; the pull-the-plug test is required.

## Pre-flight checks

Run these on the Mac that holds the run state.

```bash
cd ~/nightshift/repos/nightshift-crew && git checkout main && git pull
```

```bash
export RUN=omega/.runs/night-20261221-v2 E=evidence/night-20261221-v2
```

- [x] **Confirm which Fixer ran overnight.** OpenCode made all 21 attempts. The
      morning report says `not recorded`, but every saved agent log names
      `deepseek-v4.1-flash-free`, and none mentions Codex or Tirion. To check:

  ```bash
  grep -lF 'deepseek-v4.1-flash-free' "$RUN"/workspaces/*/evidence/*-stderr.log | wc -l
  ```

- [x] **Merge the corrected README to `main`.** PR #21 updated the test count to
      237, so scene 2 no longer uses that edit.
- [ ] `python3 -m pytest -q` ends with `237 passed`.
- [ ] The validator command in scene 5 ends with `RESULT: PASS`.
- [ ] `node --version` is 24 or newer, and `npm ci` has run in `omega/`.
- [ ] `jq` is installed.
- [ ] Terminal is at 18 pt or larger and about 110 columns wide. Notifications
      are off. No tokens appear in the prompt, scrollback or browser tabs.
- [ ] Browser tabs are open and signed out where possible:
      [morning report](https://github.com/johnsonjr/nightshift-crew/blob/main/evidence/night-20261221-v2/morning-report-2026-12-22.md),
      [Sonar dashboard](https://sonarqube.us/dashboard?id=johnsonjr_nightshift-crew&branch=main),
      [repository](https://github.com/johnsonjr/nightshift-crew).
      The project is on `sonarqube.us`; the API on `sonarcloud.io` has no such
      project branch.

## Script

### Scene 1 · 0:00–0:15 · The morning report

**Screen:** the morning report on GitHub, Counts table in view.

> Fixing SonarQube findings is a chore, so I built four agents to do it overnight.
> This is last night's report, from my forks of Click and Requests. Twenty fixes
> verified, one failed, three still queued. Nothing merged. That decision is mine.

### Scene 2 · 0:15–0:45 · Tirion builds the crew

**Screen:** Tirion's saved session log from Dec 18, then the two commits. Caption
the log `saved session log, Dec 18`. Its session ID matches commit `e20bcd9`.

```bash
cat ~/nightshift/evidence/sprint1-fixer-gate-fix2-session.stderr
```

```bash
git log --grep=Tirion-Session --oneline | wc -l
```

```bash
git show -s --format='%h %s%n   %(trailers:key=Tirion-Session)' e20bcd9 94fb5bf
```

> I built the core of this crew with Tirion, running headless: the queue, the
> Watcher, the first Fixer, the Verifier and the Reporter. Eighteen commits carry
> a Tirion session ID. SonarQube checked that work too. It flagged unsafe file
> paths in the Fixer. This is Tirion's saved log from one of those fixes, and the
> commit that followed. Codex helped with later pieces, including the Omega
> integration.

### Scene 3 · 0:45–0:57 · Green gate

**Screen:** the Sonar dashboard for `main`, then the test run.

```bash
python3 -m pytest -q
```

> On main today, the quality gate passes, with zero open issues and zero
> security hotspots. All 237 Python tests pass.

### Scene 4 · 0:57–1:35 · Omega runs the night

**Screen:** the first cycle, role by role, then the run summary.

```bash
grep '| 1 |' $E/night-timeline-2026-12-22.md | grep -E 'cycle_start|tool_finish|cycle_finish'
```

```bash
sed -n '/^## Summary/,/^## Timeline/p' $E/night-timeline-2026-12-22.md
```

> Omega runs the four roles. The Watcher polls SonarQube. The Fixer edits an
> isolated clone; overnight, that was OpenCode on a free model. The Verifier
> is plain Python, not a model. It checks the diff and reruns the tests. Then the
> Reporter updates the report. This first cycle took 37 seconds.
>
> The run lasted 7.24 hours, with 425 heartbeats. It verified twelve fixes in the
> first hour, hit its nightly cap, and kept polling. At seven a.m. the cap reset
> and it went back to work.

**Optional, stronger:** open the scene with 5 seconds of a fresh live cycle, using
the overnight command in the README with `--cycles 1` and a new `--state-dir`
under `.runs/`. Caption it `live cycle, recorded today`. Never point it at the
overnight state directory.

### Scene 5 · 1:35–1:47 · Check the log

**Screen:** the validator output.

```bash
python3 -m crew.validate_run --run-dir "$RUN" --min-hours 6.0 \
  --crash-evidence $E/drill-fixer-in-flight.json \
  --crash-evidence $E/drill-after-fixer-persist.json
```

> A separate validator reads the log and checks duration, heartbeats, duplicates,
> crash recovery and the report. All five pass.

### Scene 6 · 1:47–2:20 · Pull the plug

**Screen:** three panes: the crew, a second terminal, and the live event log. Kill
the crew by hand halfway through the third job, then restart it. Then run the
second drill. Caption: `test fixtures`.

Run these from `omega/`. First, create a fresh set of four test jobs:

```bash
S=$(node --input-type=module -e "import {newState,setupRepo,seed} from './test/fixture.mjs'; import {basename} from 'node:path'; const d=newState(); setupRepo(d); seed(d,['job-1','bad','crash','job-4']); console.log(basename(d))")
```

In the first terminal, start the crew. It stops responding on the third job, `crash`:

```bash
node scripts/drill.mjs worker $S hang plug-test 4 2>/dev/null
```

In a second terminal with the same `$S`, pull the plug:

```bash
pkill -9 -f $S
```

Restart it in the first terminal, then count how often each job ran:

```bash
node scripts/drill.mjs worker $S resume plug-test 2 2>/dev/null | jq -c '{issue_key,outcome}'
jq -r 'select(.event=="invoked") | .role+" "+.key' .runs/$S/effects.jsonl | sort | uniq -c
```

Then run the second drill:

```bash
npm run -s drill:gap 2>/dev/null | jq '{case, signal, sqliteBefore, sqliteAfter, completedFixerExecutionsRepeated, completedVerifierExecutionsRepeated, pass}'
```

> Nothing crashed overnight, so I'll crash it on purpose, using test fixtures. The
> crew gets through two jobs, and the Fixer starts a third. Now I kill it.
> Everything stops, halfway through a job. I start it again. Omega resumes the same
> run, and marks the half-done fix as failed. Then it takes the last job. Every job
> ran once. No finished work was repeated. In a second drill, the fix is saved just
> before the kill. You can run it yourself, from the README. This time Omega sends
> it to the Verifier once, and it passes.

### Scene 7 · 2:20–2:45 · The failure, and the close

**Screen:** the failed row under "Needs a human", then the `pyproject.toml` fix,
then the repository page. Stay at the top of the README.

```bash
git -C "$RUN/workspaces/7b147bbf-9308-4940-923c-18c9ebddf06f/requests" diff -- pyproject.toml
```

> Back to the report. After one change in Requests, 603 tests passed instead of
> 619. The Verifier failed it, and it's the first item I see. Verified has limits
> too. This fix pins every dependency in Requests to an exact version. The tests
> pass, but I wouldn't ship that in a library. So a person reviews every fix. The
> code and last night's evidence are on GitHub. Thanks for watching.

## Where each number comes from

| Claim | Source |
| --- | --- |
| 20 verified, 1 failed, 3 queued, 0 merged | Morning report, Counts |
| 603 against a baseline of 619 | Morning report, Verifier evidence |
| OpenCode made every overnight attempt | 21 `*-stderr.log` files under the run's `workspaces/` folder, all naming its model |
| One verified fix pins every Requests dependency | Saved diff for `AaKEAEwlt2AyMdm2-5Qz` |
| 7.24 hours, 84 cycles, 425 heartbeats, 0 resumes | Night timeline, Summary |
| First cycle took 37 seconds | Night timeline, cycle 1: 05:42:53 to 05:43:30 UTC |
| 12 fixes in the first hour, reset at 7 AM ET | Night timeline, cycles 1–12 and 76; `max_issues_per_night` in `config/safety.json` |
| 18 Tirion commits | `git log --grep=Tirion-Session` |
| Gate OK, 0 issues, 0 hotspots | Sonar dashboard for `main` at `252361c` |
| Same run resumed, 0 repeats | Both `drill-*.json` files |

## Wording to avoid

| Don't say | Why |
| --- | --- |
| "Tirion fixed 20 issues overnight" | OpenCode made all 21 overnight attempts |
| "20 issues fixed" or "resolved" | They're verified local changes; the forks' Sonar issues are still open |
| "The overnight run survived a crash" | It had 0 resumes; the drills are separate and use fixtures |
| "The Fixer runs the tests" | Only the Verifier runs them |
| "The Verifier confirms Sonar is happy" | It checks the diff and the tests; it doesn't rescan |
| "The night cost $0" | Say "no paid model calls recorded" |

## Before submitting

- [ ] The video is under 3:00 and plays while signed out.
- [x] Tirion, the agents and the pull-the-plug test are all visible.
- [x] The video link is in the README evidence table.
- [ ] The Sonar link and the Tirion and Omega feedback form are submitted too.
