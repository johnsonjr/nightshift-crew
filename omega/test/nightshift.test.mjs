import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { candidateIdentity, decide, openQueue, prepareWorkspace } from '../src/reconcile.mjs';
import { readEvents, runNightshift, statePaths } from '../src/runner.mjs';
import { fixerTool, gitExecutable, pythonExecutable, reporterTool, watcherTool, verifierTool, spawnCommand } from '../src/tools.mjs';
import { evaluate } from '../src/trajectory.mjs';
import { checkpoints, openStore } from '../src/workflow.mjs';
import { fixture, newState, root, seed, setupRepo } from './fixture.mjs';

const row = (status, { rescued = false, reason = 'success' } = {}) => ({
  claimed: 1, tests_run: Number(status === 'tests_run'), failed: Number(status === 'failed'),
  items: [{ issue_key: 'issue-A', branch: 'crew/issue-A', status, rescued, reason }],
});
const output = (value) => ({ code: 0, stdout: JSON.stringify(value), stderrBytes: 12 });
const fixer = (result) => fixerTool({
  cwd: root, db: '/tmp/db name; literal', reposRoot: '/tmp/repos name',
  runner: async ({ command, args, cwd }) => {
    assert.deepEqual([command, cwd], [pythonExecutable, root]);
    assert.deepEqual(args, ['crew/fixer.py','--db','/tmp/db name; literal','--repos-root','/tmp/repos name','--max-items','1']);
    return result;
  },
});

test('Fixer adapter parses success, empty, failed, rescued and malformed responses', async () => {
  assert.equal((await fixer(output(row('tests_run')))).outcome, 'tests_run');
  assert.equal((await fixer(output({ claimed: 0, tests_run: 0, failed: 0, items: [] }))).outcome, 'no_work');
  assert.equal((await fixer(output(row('failed', { reason: 'out_of_scope' })))).reason, 'out_of_scope');
  assert.equal((await fixer(output(row('tests_run', { rescued: true, reason: 'runner_timeout' })))).rescued, true);
  for (const result of [output({ ...row('failed'), tests_run: 1 }), output(null), { code: 0, stdout: 'secret raw output' }]) {
    const parsed = await fixer(result);
    assert.equal(parsed.reason, 'malformed_output');
    assert.ok(!JSON.stringify(parsed).includes('secret raw output'));
  }
  assert.equal((await fixer({ code: 0, stdout: 'a'.repeat(80_000) })).reason, 'output_limit');
  assert.equal((await fixer({ timedOut: true })).reason, 'timeout');
});

test('remaining adapters use exact Python argv and validate handoff identity', async () => {
  const options = { cwd: root, config: 'config', db: 'db', reposRoot: 'repos', issueKey: 'issue-A', evidenceDir: 'evidence' };
  const cases = [
    [watcherTool, ['crew/watcher.py','--config','config','--db','db'], { enqueued: 0 }, 'polled'],
    [verifierTool, ['crew/verifier.py','--db','db','--repos-root','repos','--issue-key','issue-A'],
      { found: 1, verified: 1, issue_key: 'wrong' }, 'tool_error'],
    [reporterTool, ['crew/reporter.py','--db','db','--evidence-dir','evidence'],
      { report_name: 'morning-report-2000-01-01.md', counts: { failed: 3 }, raw: 'secret fixture' }, 'reported'],
  ];
  for (const [adapter, expected, response, outcome] of cases) {
    const result = await adapter({ ...options, runner: async ({ command, args, cwd }) => {
      assert.deepEqual([command, cwd, args], [pythonExecutable, root, expected]);
      return output(response);
    } });
    assert.equal(result.outcome, outcome);
    assert.ok(!JSON.stringify(result).includes('secret fixture'));
  }
});

test('real child timeout and bounded stderr', async () => {
  const result = await spawnCommand({
    command: pythonExecutable, args: ['-c', 'import sys,time;sys.stderr.write("a"*90000);sys.stderr.flush();time.sleep(10)'],
    cwd: root, timeoutMs: 300,
  });
  assert.equal(result.timedOut, true);
  assert.equal(result.stderrBytes, 65_537);
  assert.equal((await spawnCommand({ command: 'no-nightshift-fixture-bin', args: [], cwd: root, timeoutMs: 300 })).spawnFailed, true);
});

test('SQLite recovery decision table', () => {
  const cases = [
    [{status:'queued',clean:true},'eligible'],
    [{status:'queued',clean:false},'block_workspace'],
    [{status:'queued',clean:true,reserved:true},'quarantine'],
    [{status:'attempted',active:true,candidate:true},'wait_active'],
    [{status:'attempted',candidate:true},'evaluate_preserved'],
    [{status:'attempted'},'quarantine'],
    [{status:'tests_run',candidate:true},'verify_only'],
    [{status:'tests_run'},'quarantine'],
    ...['verified','pr_opened','failed','rejected','merged'].map((status) => [{status},'skip_terminal']),
  ];
  for (const [input, expected] of cases) assert.equal(decide(input), expected);
});

test('queue validates paths before creating databases', (t) => {
  const allowed = mkdtempSync(join(tmpdir(), 'omega-queue-'));
  const outside = mkdtempSync(allowed + '-outside-');
  t.after(() => {
    rmSync(allowed, { recursive: true });
    rmSync(outside, { recursive: true });
  });
  const valid = join(allowed, 'nested', 'queue.sqlite');
  openQueue(valid, allowed).close();
  assert.ok(existsSync(valid));

  for (const path of [
    null, '', valid + '\0', allowed + '/nested/../queue.sqlite', valid + '?mode=memory',
    join(allowed, 'file:queue.sqlite'), join(allowed, 'unsafe#dir', 'queue.sqlite'),
    join(allowed, 'unsafe dir', 'queue.sqlite'), join(allowed, 'queue.txt'),
  ]) {
    assert.throws(() => openQueue(path, allowed), /invalid_queue_path/);
  }
  assert.deepEqual(readdirSync(allowed), ['nested']);
  const escaped = join(outside, 'queue.sqlite');
  symlinkSync(outside, join(allowed, 'linked'));
  symlinkSync(escaped, join(allowed, 'linked.sqlite'));
  assert.throws(() => openQueue(escaped, allowed), /queue_path_outside_root/);
  assert.throws(() => openQueue(join(allowed, 'linked', 'new', 'queue.sqlite'), allowed), /queue_path_outside_root/);
  assert.throws(() => openQueue(join(allowed, 'linked.sqlite'), allowed), /invalid_queue_path/);
  assert.deepEqual(readdirSync(outside), []);
});

const effects = (dir) => readEvents(join(dir, 'effects.jsonl'));
const events = (dir) => readEvents(statePaths(dir).events);
const invocations = (dir, role) => effects(dir).filter((e) => e.role === role && e.event === 'invoked').map((e) => e.key);

test('genuine Omega checkpoints, consecutive candidates and failed Fixer bypass', async () => {
  const dir = newState();
  setupRepo(dir);
  seed(dir, ['rescued','bad','third'], { inbox: true });
  const state = fixture(dir);
  assert.equal((await runNightshift({ ...state, cycles: 4 })).outcome, 'no_work');
  assert.deepEqual(invocations(dir, 'fixer'), ['rescued','bad','third']);
  assert.deepEqual(invocations(dir, 'verifier'), ['rescued','third']);
  assert.equal(effects(dir).filter((e) => e.role === 'reporter').length, 4);
  const records = await openStore(statePaths(dir).store).list();
  assert.equal(records.length, 4);
  for (const record of records) {
    assert.equal(record.status, 'succeeded');
    assert.deepEqual(checkpoints(record).at(-1).completedNodeIds, ['input','watcher','fixer','verifier','reporter','final']);
  }
  assert.equal(readdirSync(join(dir, 'workspaces')).length, 3);
  assert.equal(readFileSync(join(dir,'repos','click','fixture.txt'), 'utf8'), 'baseline\n');
  const result = await evaluate(dir);
  assert.ok(result.pass, JSON.stringify(result));
  assert.deepEqual(await evaluate(dir), result);
  const db = openQueue(statePaths(dir).db, dir);
  db.exec("UPDATE queue SET status='merged' WHERE issue_key='third'");
  db.close();
  assert.equal((await evaluate(dir)).assertions.find((x) => x.name === 'zero_unverified_merges').pass, false);
});

test('nightly admission and attempt ceilings survive restart', async () => {
  const dir = newState();
  setupRepo(dir);
  seed(dir, Array.from({ length: 14 }, (_, n) => 'budget-' + n), { inbox: true });
  const options = fixture(dir);
  await runNightshift({ ...options, cycles: 7, runId: 'first' });
  await runNightshift({ ...options, cycles: 7, runId: 'second' });
  assert.equal(invocations(dir, 'fixer').length, 12);
  const budget = JSON.parse(readFileSync(statePaths(dir).budget));
  assert.equal(budget.admissions, 12);
  assert.equal(budget.attempts, 12);
  assert.equal(budget.paidFallback, false);
  seed(dir, ['already-queued']);
  await runNightshift(options);
  assert.equal(invocations(dir, 'fixer').length, 12);
});

test('provider backoff persists, Reporter runs and claimed failures are never retried', async () => {
  const dir = newState();
  setupRepo(dir);
  seed(dir, ['bad','next']);
  const options = { ...fixture(dir, 'provider'), pollMs: 5000 };
  await runNightshift(options);
  assert.ok(JSON.parse(readFileSync(statePaths(dir).budget)).backoffUntil > Date.now());
  await runNightshift(options);
  assert.deepEqual(invocations(dir, 'fixer'), ['bad']);
  assert.ok(events(dir).some((event) => event.reason_code === 'backoff_active'));
  assert.equal(effects(dir).filter((entry) => entry.role === 'reporter').length, 2);
  const db = openQueue(statePaths(dir).db, dir);
  db.exec('UPDATE backoff SET until_ms=0');
  db.close();
  await runNightshift(options);
  assert.deepEqual(invocations(dir, 'fixer'), ['bad','next']);
  assert.deepEqual(invocations(dir, 'verifier'), ['next']);
});

test('live heartbeats during a Python call and JSONL field contract', async () => {
  const dir = newState();
  await runNightshift(fixture(dir, 'slow'));
  const all = events(dir);
  const start = all.findIndex((e) => e.role === 'watcher' && e.event === 'tool_start');
  const finish = all.findIndex((e) => e.role === 'watcher' && e.event === 'tool_finish');
  const heartbeats = all.slice(start + 1, finish).filter((e) => e.role === 'watcher' && e.event === 'heartbeat');
  assert.ok(heartbeats.length >= 2);
  assert.ok(heartbeats.at(-1).elapsed_seconds > heartbeats[0].elapsed_seconds);
  for (const event of all) {
    assert.deepEqual(Object.keys(event), ['timestamp_utc','elapsed_seconds','run_id','cycle_id','omega_run_id',
      'role','event','issue_key','queue_counts','outcome','reason_code','checkpoint_reference']);
    assert.ok(Number.isFinite(Date.parse(event.timestamp_utc)));
  }
});

test('candidate integrity and recovery of a preserved attempted diff', async () => {
  const dir = newState();
  setupRepo(dir);
  const options = fixture(dir);
  await runNightshift(options);
  seed(dir, ['save']);
  const paths = statePaths(dir);
  const db = openQueue(paths.db, dir);
  db.exec("UPDATE queue SET status='attempted' WHERE issue_key='save'");
  const item = db.prepare("SELECT * FROM queue WHERE issue_key='save'").get();
  const workspace = prepareWorkspace({ ...options, item });
  execFileSync(gitExecutable, ['checkout','-b','crew/save'], { cwd: workspace.checkout, stdio: 'ignore' });
  const file = join(workspace.checkout, 'fixture.txt');
  writeFileSync(file, 'candidate save\n');
  const digest = candidateIdentity(item, workspace);
  assert.match(digest, /^[a-f0-9]{64}$/);
  const attempt = { ...workspace, digest };
  db.prepare('INSERT INTO attempts VALUES(?,?,?,?,?,?,?)')
    .run('save', 'interrupted', '2000-01-01', attempt.root, attempt.checkout, attempt.base, digest);
  db.close();
  writeFileSync(file, 'wrong candidate\n');
  assert.equal(candidateIdentity(item, attempt), null);
  writeFileSync(file, 'candidate save\n');
  await runNightshift(options);
  assert.deepEqual(invocations(dir, 'fixer'), []);
  assert.deepEqual(invocations(dir, 'verifier'), ['save']);
  assert.ok(events(dir).some((event) => event.reason_code === 'evaluate_preserved'));
  assert.equal((await evaluate(dir)).assertions.find((x) => x.name === 'real_repair_provenance').pass, false);
});

test('dirty source checkout blocks without spending an attempt', async () => {
  const dir = newState();
  setupRepo(dir);
  seed(dir, ['dirty']);
  writeFileSync(join(dir, 'repos','click','fixture.txt'), 'dirty\n');
  await runNightshift(fixture(dir));
  assert.deepEqual(invocations(dir, 'fixer'), []);
  assert.equal(JSON.parse(readFileSync(statePaths(dir).budget)).attempts, 0);
  assert.ok(events(dir).some((event) => event.event === 'workspace_blocked'));
});

test('installed interpreter and workspace repository are usable', () => {
  assert.match(execFileSync(pythonExecutable, ['--version'], { encoding: 'utf8' }), /^Python 3\./);
});
