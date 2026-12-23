# nightshift-crew

A solo Apache-2.0 entry for the **WeMakeDevs Night Shift Hackathon** (WeMakeDevs × Sonar × Future AGI). The crew polls SonarQube Cloud for open findings, prepares local fixes, verifies them, and writes a morning report for [johnsonjr/click](https://github.com/johnsonjr/click) (upstream [pallets/click](https://github.com/pallets/click)) and [johnsonjr/requests](https://github.com/johnsonjr/requests) (upstream [psf/requests](https://github.com/psf/requests)).

## Architecture

```mermaid
flowchart LR
    subgraph Omega["@future-agi/omega@1.4.2"]
        W["Watcher"] --> F["Fixer (OpenCode, then Codex)"] --> V["Verifier"] --> R["Reporter"]
    end
    SQ["SonarQube Cloud"] --> W
    DB[("SQLite-authoritative crash recovery")] <-->|"Queue, attempts, verdict reservations"| Omega
    B["B21 nightly budget<br/>12 admissions, 12 attempts<br/>paidFallback: false"] --> Omega
    Omega --> H["Live JSONL heartbeats<br/>events.jsonl"]
    R --> M["Morning report"]
```

- **Watcher** polls unresolved findings for the two forks and filters them through [the safety config](config/safety.json). The policy rejects blocker issues and allows all rule prefixes with the current empty prefix list. Unique issue keys deduplicate admissions.
- **Fixer** runs a headless coding agent on a per-issue branch in an isolated clone from local `main`. It tries OpenCode first, then Codex, then a paid DeepSeek model through OpenRouter, moving on only when the previous agent leaves no diff. Setting `NIGHTSHIFT_FIXER_BACKEND=tirion` uses Tirion instead. A nonempty, in-scope diff advances to `tests_run`, the queue state that makes a candidate eligible for verification.
- **Verifier** checks the single-file diff for suppression markers and runs the target's pytest suite. It writes a JSON verdict and records `verified` or `failed`. The runner produces local candidates for human review. PR publication and merging are manual.
- **Reporter** writes or refreshes one Markdown report per UTC day with queue counts, items needing human attention, and verdict evidence.

The runner persists B21 admission and attempt counts across restarts. Both caps reset at noon UTC. Provider errors can trigger persisted backoff. The runner's own budget allows no paid fallback. The Fixer's paid step has a separate hard cap, `NIGHTSHIFT_PAID_CAP_USD`, which defaults to $9.00; set it to `0` to turn paid calls off. JSONL heartbeats include the active role, queue counts, and a checkpoint reference when available.

## Crash-recovery guarantees

- **SQLite is authoritative.** Omega resumes the unfinished workflow from its stored checkpoint. If that checkpoint lags SQLite, the runner reconciles from the queue and the saved attempt. A valid preserved diff can go straight to verification. An interrupted attempt without a valid candidate is marked `failed`. If verification was already reserved, the runner recovers a matching saved verdict or marks the item `failed`.
- **SIGKILL and orphan cleanup.** The in-flight drill kills Omega, detects the surviving Fixer process group, and kills that group before restarting. The runner checks recorded child groups and defers work while a group remains alive.
- **Zero duplicate Fixer or Verifier runs and zero failed-item reattempts in both drills.** The checkpoint-gap drill kills Omega after the Fixer result is persisted in SQLite and before Omega checkpoints it. On resume, the saved candidate goes through Verifier once. The in-flight fixture has no valid candidate and ends as `failed`.

## Judge rerun instructions

### Python suite

From the repo root, with Python 3 and pytest installed. This checkout has **237 tests**.

```bash
pytest -q
```

### Omega suite and crash drills

Use Node.js 24 or newer with built-in `node:sqlite`, plus Python 3 and Git on a POSIX host. Run these commands from the repo root.

```bash
cd omega && npm ci && npm test
npm run drill
npm run drill:gap
```

The Omega suite has **12 tests**. `npm run drill` exercises the Fixer-in-flight SIGKILL. `npm run drill:gap` exercises the after-Fixer-persist checkpoint gap. Both drills use deterministic Python CLI fixtures with zero model calls and write `drill-result.json` in their generated state directories under `omega/.runs/`.

### Overnight orchestrator

The commands below assume clean local forks named `click` and `requests` under `$HOME/nightshift/repos`, each with a local `main` branch. Put their test environments under `$HOME/nightshift/venvs` so the runner can link them into its private home. The Verifier uses each target's `bin/python -m pytest -q` and requires a zero exit code and at least **2,681** passing tests for Click or **619** for Requests. The test environments should import the code from the candidate checkout when pytest runs there.

Supply credentials through environment variables. The runner passes `SONAR_TOKEN` to Watcher when set. For live fixing, the default Fixer expects `opencode` and `codex` in `/opt/homebrew/bin`, already logged in under your own `HOME`. To use Tirion instead, set `NIGHTSHIFT_FIXER_BACKEND=tirion`, put `tirion` on `PATH` and set up its `nvidia-free` profile. The runner doesn't pass provider API keys such as `NVIDIA_API_KEY` to the Fixer, so each agent needs its own stored login. The suites and crash drills require no credentials.

Run this command from `omega/` after `npm ci`.

```bash
npm start -- \
  --crew-dir .. \
  --config ../config/safety.json \
  --repos-root "$HOME/nightshift/repos" \
  --venvs-root "$HOME/nightshift/venvs" \
  --state-dir state \
  --poll-ms 300000 \
  --heartbeat-ms 60000 \
  --allow-free-fixer
```

`--allow-free-fixer` enables live Fixer calls once provider authentication is available. Omit it to run without live fixes. Omit `--cycles` for continuous polling, or use `--cycles 1` for one cycle. `--run-id` is optional and defaults to a generated UUID. The state directory must stay inside `omega/`. To resume, rerun with the same state directory after any surviving child group has exited.

From `omega/`, follow live events with `tail -f state/events.jsonl` once the file exists. Reports land in `state/home/nightshift/evidence/morning-report-<YYYY-MM-DD>.md` with the UTC date in the filename.

## Build and verification disclosure

- **Tirion** wrote the core of the crew: the queue, Watcher, first Fixer, Verifier and Reporter. Those commits carry a `Tirion-Session` trailer. Tirion also authored Chunk 2B (S8706/S8707) using `nvidia/nemotron-3.5-lightning-30b-a3b` on NVIDIA's free tier. It was the original live Fixer and is still available as an [optional backend](crew/fixer.py), using the `nvidia-free` profile with `z-ai/glm-5.3-flash`.
- **Codex** (`gpt-6.2-sol`) accelerated build chunks 2C–2E, 3D, and Omega 4C–5C. It is also the live Fixer's second choice.
- **OpenCode** (`opencode/deepseek-v4.1-flash-free`) served as the independent, read-only build verifier. The builder never verifies its own work. Since [PR #16](https://github.com/johnsonjr/nightshift-crew/pull/16), it is also the live Fixer's first choice. It made all 21 Fixer attempts in `night-20261221-v2`; the morning report lists the backend as `not recorded`, but all 21 saved agent logs name this model. During orchestration, the [Python Verifier](crew/verifier.py) handles diff and test checks.
- **Claude** (Anthropic) co-authored some later commits, marked with a `Co-Authored-By` trailer, and helped with the docs and demo video. **Grok** (xAI) prepared the evidence cleanup in [PR #21](https://github.com/johnsonjr/nightshift-crew/pull/21).
- **SonarQube Cloud** gates `main`. As of `7785242` (Dec 22, 2026), it reports **Quality Gate OK**, **0 open issues**, and **0 security hotspots**. The Omega integration PR also passed SonarCloud Code Analysis. [Main dashboard](https://sonarqube.us/dashboard?id=johnsonjr_nightshift-crew&branch=main) · [Omega integration PR analysis](https://sonarqube.us/dashboard?id=johnsonjr_nightshift-crew&pullRequest=13)
- **Target projects on SonarQube Cloud:** the Watcher polls open findings from [johnsonjr/click](https://sonarqube.us/dashboard?id=johnsonjr_click) and [johnsonjr/requests](https://sonarqube.us/dashboard?id=johnsonjr_requests).

## Evidence and demo

| Artifact | Status |
| --- | --- |
| [6+ hour unattended run log](evidence/night-20261221-v2/night-timeline-2026-12-22.md) | `night-20261221-v2` ran unattended for about **7.24 hours** (Dec 22, 2026, 12:42 AM to 7:57 AM ET). It completed **84/84 cycles** with **425 heartbeats** and **$0 in recorded paid fallback spend**. |
| [Morning report and Verifier scorecard](evidence/night-20261221-v2/morning-report-2026-12-22.md) | **20 issues verified** and **1 honest failure**. The Requests candidate missed its pytest baseline. |
| Run validation | Passed. [JSON checks](evidence/night-20261221-v2/validation.json) · [Text result](evidence/night-20261221-v2/validation-result.txt) |
| SIGKILL crash drills | **2 passed**. [Fixer in flight](evidence/night-20261221-v2/drill-fixer-in-flight.json) · [After Fixer persist](evidence/night-20261221-v2/drill-after-fixer-persist.json) |
| [Raw run log](evidence/night-20261221-v2/events.jsonl) | The unedited `events.jsonl` from `night-20261221-v2`: **3,198 timestamped events**, 1.66 MB, secret-scanned before check-in. Also in [`runs/`](runs/README.md). |
| [SHA-256 checksums](evidence/night-20261221-v2/SHA256SUMS.txt) | `SHA256SUMS.txt` covers every file in `evidence/night-20261221-v2/`; verify with `cd evidence/night-20261221-v2 && shasum -a 256 -c SHA256SUMS.txt`. |
| [Demo video](https://youtu.be/Ip0VMxahe84) | 2:50. Shows Tirion's saved session log, the overnight run and the pull-the-plug test. Terminal scenes are screen recordings; the crash tests use test fixtures. |

## License

[Apache-2.0](LICENSE)
