import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { existsSync, lstatSync, realpathSync, writeFileSync } from 'node:fs';
import { basename, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';
import { fixture, newState, root, seed, setupRepo } from '../test/fixture.mjs';
import { openQueue } from '../src/reconcile.mjs';
import { readEvents, runNightshift, statePaths } from '../src/runner.mjs';
import { signalGroup } from '../src/tools.mjs';
import { evaluate } from '../src/trajectory.mjs';
import { checkpoints, openStore } from '../src/workflow.mjs';

const script = fileURLToPath(import.meta.url);
const runsRoot = join(realpathSync(root), '.runs');
const getArg = (flag) => process.argv.includes(flag) ? process.argv[process.argv.indexOf(flag) + 1] : undefined;

async function runWorker() {
  const [, , , runDir, mode, runId, cycles] = process.argv;
  if (!runDir || !/^omega-[A-Za-z0-9]{6}$/.test(runDir)) throw new Error('Invalid drill run directory name');
  const stateDir = join(runsRoot, runDir);
  if (realpathSync(stateDir) !== stateDir) throw new Error('Drill state must stay inside .runs');
  const settings = {
    ...fixture(stateDir, mode), runId, cycles: Number(cycles),
    afterFixerPersist: mode === 'gap' ? async ({ issue }) => {
      if (issue !== 'crash') return;
      writeFileSync(join(stateDir, 'gap-ready.json'), JSON.stringify({ issue, pid: process.pid }), { flush: true });
      await sleep(120_000);
    } : undefined,
  };
  if (mode === 'resume') {
    console.log(JSON.stringify(await runNightshift({ ...settings, cycles: 1 })));
    await runNightshift({ ...settings, cycles: Number(cycles) - 1 });
  } else {
    console.log(JSON.stringify(await runNightshift(settings)));
  }
}

async function until(read, description) {
  const deadline = Date.now() + 25_000;
  while (Date.now() < deadline) {
    const value = read();
    if (value) return value;
    await sleep(20);
  }
  throw new Error('Timed out waiting for ' + description);
}

function launch(stateDir, mode, runId, cycles) {
  const child = spawn(process.execPath, [script, 'worker', basename(stateDir), mode, runId, String(cycles)], {
    cwd: root, shell: false, stdio: ['ignore','pipe','ignore'],
  });
  let output = '';
  child.stdout.on('data', (chunk) => { output = (output + chunk).slice(-4096); });
  const done = new Promise((resolve, reject) => {
    child.once('error', reject);
    child.once('close', (code, signal) => resolve({ code, signal, output }));
  });
  return { child, done };
}

async function runDrill() {
  const requested = getArg('--case') ?? 'fixer-in-flight';
  assert.ok(['fixer-in-flight', 'after-fixer-persist'].includes(requested));
  const gap = requested === 'after-fixer-persist';
  assert.ok(!process.argv.includes('--state-dir'), 'Drills create a fresh state directory inside .runs');
  const runsEntry = lstatSync(runsRoot, { throwIfNoEntry: false });
  assert.ok(!runsEntry || runsEntry.isDirectory(), 'Drill .runs must be a directory');
  const stateDir = newState(runsRoot);
  const runId = getArg('--run-id') ?? (gap ? 'drill-checkpoint-gap' : 'drill-sigkill');
  setupRepo(stateDir);
  seed(stateDir, ['completed','bad','crash','remaining']);
  const effects = () => readEvents(join(stateDir, 'effects.jsonl'));
  const store = openStore(statePaths(stateDir).store);
  const first = launch(stateDir, gap ? 'gap' : 'hang', runId, 4);
  let fixerPid;
  let resumed;
  try {
    const ready = await until(() => {
      if (first.child.exitCode !== null) throw new Error('Omega child exited before crash point');
      return gap ? existsSync(join(stateDir, 'gap-ready.json')) :
        effects().find((entry) => entry.event === 'in_flight' && entry.key === 'crash');
    }, 'the Fixer crash point');
    fixerPid = ready.pid ?? effects().find((entry) => entry.role === 'fixer' && entry.key === 'crash').pid;
    const records = await store.list();
    const before = records.find((record) => record.status === 'waiting');
    assert.ok(before);
    assert.deepEqual(records.filter((record) => record.status === 'succeeded').length, 2);
    const checkpoint = checkpoints(before).at(-1);
    assert.ok(checkpoint.completedNodeIds.includes('watcher'));
    assert.ok(checkpoint.nextNodeIds.includes('fixer'));
    assert.ok(!checkpoint.completedNodeIds.includes('fixer'));
    const db = openQueue(statePaths(stateDir).db, stateDir);
    const sqliteBefore = db.prepare("SELECT status FROM queue WHERE issue_key='crash'").get().status;
    db.close();
    assert.equal(sqliteBefore, gap ? 'tests_run' : 'attempted');
    const beforeEffects = effects();
    assert.ok(first.child.kill('SIGKILL'));
    const killed = await first.done;
    assert.equal(killed.signal, 'SIGKILL');
    const orphanObserved = signalGroup(fixerPid, 0);
    assert.equal(orphanObserved, !gap);
    if (orphanObserved) signalGroup(fixerPid, 'SIGKILL');
    await until(() => !signalGroup(fixerPid, 0), 'Fixer process group cleanup');

    resumed = launch(stateDir, 'resume', runId, 2);
    const exit = await resumed.done;
    assert.equal(exit.code, 0);
    const resumeResult = JSON.parse(exit.output);
    assert.equal(resumeResult.omega_run_id, before.id);
    const after = await openStore(statePaths(stateDir).store).get(before.id);
    assert.equal(after?.status, 'succeeded');
    assert.equal(after.id, before.id);
    assert.ok(checkpoints(after).at(-1).completedNodeIds.includes('reporter'));
    const afterEffects = effects();
    const extra = afterEffects.slice(beforeEffects.length);
    const count = (entries, role, key, event) => entries.filter((entry) =>
      entry.role === role && entry.key === key && entry.event === event).length;
    const repeated = (role) => extra.filter((entry) => entry.role === role && entry.event === 'invoked' &&
      count(beforeEffects, role, entry.key, 'finished') > 0).length;
    const numbers = {
      completedFixerExecutionsRepeated: repeated('fixer'),
      completedVerifierExecutionsRepeated: repeated('verifier'),
      reattemptedFailedIssues: count(extra, 'fixer', 'bad', 'invoked'),
      extraCrashFixerInvocations: count(extra, 'fixer', 'crash', 'invoked'),
      crashVerifierInvocations: count(extra, 'verifier', 'crash', 'invoked'),
      remainingVerifierInvocations: count(extra, 'verifier', 'remaining', 'invoked'),
    };
    assert.deepEqual(numbers, {
      completedFixerExecutionsRepeated: 0, completedVerifierExecutionsRepeated: 0,
      reattemptedFailedIssues: 0, extraCrashFixerInvocations: 0,
      crashVerifierInvocations: Number(gap), remainingVerifierInvocations: 1,
    });
    const evaluation = await evaluate(stateDir);
    assert.ok(evaluation.pass, JSON.stringify(evaluation.assertions));
    const afterDb = openQueue(statePaths(stateDir).db, stateDir);
    const sqliteAfter = afterDb.prepare("SELECT status FROM queue WHERE issue_key='crash'").get().status;
    afterDb.close();
    assert.equal(sqliteAfter, gap ? 'verified' : 'failed');
    const result = {
      pass: true, case: requested, stateDir: relative(root, stateDir), llmCalls: 0, fixture: 'deterministic Python CLI',
      omegaPid: first.child.pid, fixerPid, signal: killed.signal, orphanObserved, childGroupClean: true,
      originalOmegaRunId: before.id, resumedOmegaRunId: after.id,
      omegaResumeExecutionId: resumeResult.omega_resume_execution_id,
      checkpoint: { superstep: checkpoint.superstep, completed: checkpoint.completedNodeIds, next: checkpoint.nextNodeIds },
      sqliteBefore, sqliteAfter, ...numbers, trajectoryAssertionsPassed: evaluation.assertions.length,
    };
    writeFileSync(join(stateDir, 'drill-result.json'), JSON.stringify(result, null, 2) + '\n');
    console.log(JSON.stringify(result, null, 2));
  } finally {
    if (first.child.exitCode === null && first.child.signalCode === null) first.child.kill('SIGKILL');
    if (resumed?.child.exitCode === null && resumed.child.signalCode === null) resumed.child.kill('SIGKILL');
    if (fixerPid && signalGroup(fixerPid, 0)) signalGroup(fixerPid, 'SIGKILL');
  }
}

if (process.argv[2] === 'worker') await runWorker();
else await runDrill();
