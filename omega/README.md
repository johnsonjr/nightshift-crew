# Night Shift Omega Orchestrator

Durable `@future-agi/omega@1.4.2` workflow runner for `nightshift-crew`. Coordinates the Watcher, Fixer (Tirion), Verifier, and Reporter CLI adapters with SQLite-authoritative crash recovery, nightly budget enforcement, and live JSONL heartbeats.

## Judge Rerun Instructions

Requires Node.js >= 24 (uses built-in `node:sqlite`) and Python 3.

```bash
cd omega
npm ci
npm test          # Unit + integration tests (12 tests)
npm run drill     # Real SIGKILL crash-recovery drill (0 duplicate Fixer/Verifier runs)
npm run drill:gap # After-Fixer-persist checkpoint-gap crash drill (0 repeats)
```
