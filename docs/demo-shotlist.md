# Demo shot-list (target: 3 minutes or less, real run only, no slides)

Every shot is a terminal showing real artifacts from the unattended run
`night-20261221-v2`. Fill nothing in by hand: if a command's output is not
what the narration says, re-record or change the narration.

Paths assume the crew checkout on JJ's Mac. The run state lives in
`omega/.runs/night-20261221-v2/`; its evidence (queue, verdicts, morning
report) is in `omega/.runs/night-20261221-v2/home/nightshift/evidence/`.

All commands below are read-only except where noted.

## 0:00-0:20 - What this is

- Terminal, repo root: `git log --oneline -5` and `cat README.md | head -20`.
- Narration: one chore (SonarQube issue fixes) handled overnight by a
  Watcher, Fixer, independent Verifier and Reporter, orchestrated by Omega.

## 0:20-1:00 - The real unattended run log

```bash
cd ~/nightshift/repos/nightshift-crew
RUN=omega/.runs/night-20261221-v2
wc -l "$RUN/events.jsonl"
head -n 2 "$RUN/events.jsonl"
tail -n 5 "$RUN/events.jsonl"
grep -c '"event":"heartbeat"' "$RUN/events.jsonl"
python3 -m crew.timeline --run-dir "$RUN" | head -n 20
```

- Narration: first and last timestamps, heartbeat count, elapsed time.

## 1:00-1:30 - Post-run validation

```bash
python3 -m crew.validate_run --run-dir "$RUN" --min-hours 6.0
echo "exit=$?"
```

- If crash-recovery evidence lives outside the run dir (a separate drill),
  add `--crash-evidence <path-to-drill-result.json or its directory>`.
- Show the PASS/FAIL line for each check exactly as printed.

## 1:30-2:05 - Crash-recovery drill (pull the plug)

Show the recorded drill evidence rather than re-running it, unless a fresh
drill is wanted (the drill uses a deterministic fixture and makes no LLM
calls, but it does start and kill processes; never point it at the live run).

```bash
# recorded drill result (adjust the path to where the drill evidence was saved)
find ~/nightshift -name drill-result.json -not -path '*/node_modules/*' -exec ls -l {} \;
cat <path-to-drill-result.json>
grep -n '"event":"resume"\|verdict_recovered\|verification_interrupted\|evaluate_preserved' "$RUN/events.jsonl" | head
```

- Optional fresh drill, from `omega/`: `npm run drill` (writes its own
  state directory and `drill-result.json`).
- Narration: killed mid-cycle, resumed the same Omega run, no repeated work.

## 2:05-2:35 - Morning report and Verifier scorecard

```bash
ls "$RUN/home/nightshift/evidence/"
cat "$RUN/home/nightshift/evidence/"morning-report-*.md
python3 -m crew.scorecard --run-dir "$RUN"
```

- Narration: what was verified, what failed and why, what needs a human.

## 2:35-2:55 - SonarCloud green gate on main

```bash
curl -s 'https://sonarqube.us/api/qualitygates/project_status?projectKey=johnsonjr_nightshift-crew&branch=main'
git rev-parse --short origin/main
```

- Narration: quality gate status for the commit on `main`.

## 2:55-3:00 - Close

- Repo URL and license (Apache-2.0).
