import { randomUUID } from 'node:crypto';
import { appendFileSync, closeSync, constants, existsSync, mkdirSync, openSync, readFileSync, readSync, realpathSync, renameSync, symlinkSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { setTimeout as sleep } from 'node:timers/promises';
import { candidateIdentity, inside, openQueue, prepareWorkspace, queueCounts, reconcile, statuses, transaction } from './reconcile.mjs';
import { fixerTool, reporterTool, signalGroup, validKey, verifierTool, watcherTool } from './tools.mjs';
import { checkpoints, openStore, runWorkflow } from './workflow.mjs';

const root = realpathSync(fileURLToPath(new URL('..', import.meta.url)));
const LIMIT = 12;
const now = () => new Date().toISOString();
export const statePaths = (stateDir) => {
  const home = join(stateDir, 'home');
  const evidenceDir = join(home, 'nightshift', 'evidence');
  return { home, evidenceDir, db: join(evidenceDir, 'queue.sqlite'),
    inbox: join(evidenceDir, 'inbox.sqlite'), store: join(stateDir, 'workflow-runs.json'),
    events: join(stateDir, 'events.jsonl'), budget: join(stateDir, 'budget.json') };
};

function pidAlive(pid) {
  if (!pid) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (error) {
    return error.code !== 'ESRCH';
  }
}

function atomicJSON(path, data) {
  const temp = path + '.' + process.pid + '.tmp';
  writeFileSync(temp, JSON.stringify(data, null, 2) + '\n', { mode: 0o600, flush: true });
  renameSync(temp, path);
}

function initialize(db) {
  db.exec(`
    CREATE TABLE IF NOT EXISTS owner (id INTEGER PRIMARY KEY, pid INTEGER);
    INSERT OR IGNORE INTO owner VALUES(1, NULL);
    CREATE TABLE IF NOT EXISTS cycles (id TEXT PRIMARY KEY, run_id TEXT NOT NULL,
      started INTEGER NOT NULL, issue_key TEXT, finished INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE IF NOT EXISTS receipts (cycle_id TEXT, role TEXT, result TEXT,
      PRIMARY KEY(cycle_id, role));
    CREATE TABLE IF NOT EXISTS children (cycle_id TEXT, role TEXT, pid INTEGER,
      PRIMARY KEY(cycle_id, role));
    CREATE TABLE IF NOT EXISTS admissions (issue_key TEXT PRIMARY KEY, night TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS attempts (issue_key TEXT PRIMARY KEY, cycle_id TEXT NOT NULL,
      night TEXT NOT NULL, root TEXT NOT NULL, checkout TEXT NOT NULL, base TEXT NOT NULL, digest TEXT);
    CREATE TABLE IF NOT EXISTS verification (issue_key TEXT PRIMARY KEY, digest TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS backoff (id INTEGER PRIMARY KEY, failures INTEGER NOT NULL, until_ms INTEGER NOT NULL);
    INSERT OR IGNORE INTO backoff VALUES(1, 0, 0);
  `);
}

function nightKey() {
  // The nightly window rolls over at noon UTC, outside Toronto's overnight hours.
  return new Date(Date.now() - 12 * 3600_000).toISOString().slice(0, 10);
}

function readBounded(path, limit) {
  let fd;
  try {
    fd = openSync(path, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
    const bytes = Buffer.alloc(limit + 1);
    const length = readSync(fd, bytes);
    return length <= limit ? bytes.subarray(0, length).toString('utf8') : null;
  } catch (error) {
    if (['ENOENT', 'ELOOP', 'EAGAIN', 'EISDIR'].includes(error.code)) return null;
    throw error;
  } finally {
    if (fd !== undefined) closeSync(fd);
  }
}

function providerReason(space, issue) {
  for (const stream of ['stderr', 'stdout']) {
    const text = readBounded(join(space.root, 'evidence', issue + '-' + stream + '.log'), 256 * 1024);
    if (!text) continue;
    // Bound the whitespace around status codes while preserving literal spaces in phrases.
    const statusText = text.replaceAll(/\s+/g, (space) => space === ' ' ? ' ' : '\t');
    if (/rate.limit|too many requests/i.test(text) || /\b(?:HTTP|status(?: code)?)\s?:?\s?429\b/i.test(statusText)) {
      return 'provider_rate_limit';
    }
    if (/provider (?:unavailable|error|failure)/i.test(text) || /(?:HTTP|status(?: code)?)\s?:?\s?50[234]\b/i.test(statusText)) {
      return 'provider_failure';
    }
  }
  return null;
}

function loadVerdict(path, item) {
  let verdict;
  try {
    verdict = JSON.parse(readBounded(path, 64 * 1024));
  } catch (error) {
    if (error instanceof SyntaxError) return null;
    throw error;
  }
  if (verdict?.issue_key !== item.issue_key || verdict.repo !== item.repo || verdict.file !== item.file) return null;
  const checks = verdict.checks;
  const required = ['single_file_changed', 'no_suppression', 'diff_nonempty', 'tests_pass'];
  if (!required.every((name) => typeof checks?.[name] === 'boolean')) return null;
  return Object.values(checks).every((value) => value === true) ? 'verified' : 'failed';
}

function budget(db) {
  const night = nightKey();
  return {
    night,
    admissions: db.prepare('SELECT count(*) AS n FROM admissions WHERE night = ?').get(night).n,
    attempts: db.prepare('SELECT count(*) AS n FROM attempts WHERE night = ?').get(night).n,
    ...db.prepare('SELECT failures AS providerFailures, until_ms AS backoffUntil FROM backoff WHERE id=1').get(),
    maxAdmissions: LIMIT, maxAttempts: LIMIT, paidFallback: false,
  };
}

function admit(db, inbox) {
  return transaction(db, () => {
    const current = budget(db);
    let remaining = LIMIT - current.admissions;
    let admitted = 0;
    const items = inbox.prepare("SELECT * FROM queue WHERE status='queued' ORDER BY created_at,rowid").iterate();
    for (const item of items) {
      if (remaining === 0) break;
      if (!validKey(item.issue_key)) continue;
      const inserted = db.prepare(`INSERT OR IGNORE INTO queue
        (issue_key,repo,rule,file,line,severity,message,status,created_at,updated_at)
        VALUES(?,?,?,?,?,?,?,'queued',?,?)`).run(item.issue_key, item.repo, item.rule, item.file,
        item.line, item.severity, item.message, now(), now());
      if (!inserted.changes) continue;
      db.prepare('INSERT INTO admissions VALUES(?,?)').run(item.issue_key, current.night);
      remaining--;
      admitted++;
    }
    return admitted;
  });
}

export function readEvents(path) {
  if (!existsSync(path)) return [];
  const lines = readFileSync(path, 'utf8').split('\n');
  // An unterminated tail may have been interrupted before the write completed.
  lines.pop();
  return lines.filter(Boolean).map((line) => JSON.parse(line));
}

export async function runNightshift(options) {
  const stateDir = inside(root, options.stateDir);
  mkdirSync(stateDir, { recursive: true, mode: 0o700 });
  const paths = statePaths(stateDir);
  for (const path of Object.values(paths)) inside(root, path);
  const { pollMs = 300_000, heartbeatMs = 60_000, cycles = Infinity } = options;
  if (![pollMs, heartbeatMs].every((ms) => Number.isInteger(ms) && ms > 0 && ms <= 2 ** 31 - 1) ||
      !(cycles === Infinity || Number.isSafeInteger(cycles) && cycles > 0)) throw new Error('invalid_cadence');
  const db = openQueue(paths.db, stateDir);
  const inbox = openQueue(paths.inbox, stateDir);
  const store = openStore(paths.store);
  const runId = options.runId ?? randomUUID();
  if (!validKey(runId)) throw new Error('invalid_run_id');
  let owns = false;
  const persistBudget = () => atomicJSON(paths.budget, budget(db));
  try {
    initialize(db);
    transaction(db, () => {
      if (pidAlive(db.prepare('SELECT pid FROM owner WHERE id=1').get().pid)) throw new Error('runner_active');
      db.prepare('UPDATE owner SET pid=? WHERE id=1').run(process.pid);
    });
    owns = true;
    persistBudget();
    if (options.venvsRoot) {
      const link = join(paths.home, 'nightshift', 'venvs');
      if (!existsSync(link)) symlinkSync(realpathSync(options.venvsRoot), link, 'dir');
    }
    let summary;
    for (let index = 0; index < cycles; index++) {
      const cycle = db.prepare('SELECT * FROM cycles WHERE finished=0 ORDER BY started LIMIT 1').get() ??
        { id: randomUUID(), run_id: runId, started: Date.now() };
      db.prepare('INSERT OR IGNORE INTO cycles(id,run_id,started) VALUES(?,?,?)').run(cycle.id, cycle.run_id, cycle.started);
      const input = { run_id: cycle.run_id, cycle_id: cycle.id };
      const existing = (await store.list()).find((record) => record.input.input.cycle_id === cycle.id);
      let omegaId = existing?.id ?? null;
      let checkpoint = checkpoints(existing).at(-1);
      let issue = cycle.issue_key ?? null;
      let activeRole = 'runner';
      const getItem = () => db.prepare('SELECT * FROM queue WHERE issue_key=?').get(issue);
      const attemptFor = () => db.prepare(`SELECT a.*, c.pid FROM attempts a LEFT JOIN children c
        ON c.cycle_id=a.cycle_id AND c.role='fixer' WHERE a.issue_key=?`).get(issue);
      const event = (role, name, outcome, reason = null, key = issue) => appendFileSync(paths.events,
        JSON.stringify({
          timestamp_utc: now(), elapsed_seconds: Math.max(0, (Date.now() - cycle.started) / 1000),
          run_id: cycle.run_id, cycle_id: cycle.id, omega_run_id: omegaId, role, event: name,
          issue_key: validKey(key) ? key : null, queue_counts: queueCounts(db), outcome,
          reason_code: reason, checkpoint_reference: checkpoint ? omegaId + ':' + checkpoint.superstep : null,
        }) + '\n', { mode: 0o600, flush: true });
      const heartbeat = setInterval(() => event(activeRole, 'heartbeat', 'alive'), heartbeatMs);
      let resumeExecutionId = null;
      const activeChildren = () => db.prepare('SELECT pid FROM children').all().some(({ pid }) => signalGroup(pid, 0));
      const assign = (item) => {
        issue = item?.issue_key ?? null;
        db.prepare('UPDATE cycles SET issue_key=? WHERE id=?').run(issue, cycle.id);
      };
      async function call(role, adapter, extra = {}) {
        const owner = db.prepare('SELECT pid FROM children WHERE cycle_id=? AND role=?').get(cycle.id, role);
        if (owner && signalGroup(owner.pid, 0)) return { outcome: 'wait_active' };
        event(role, 'tool_start', 'running', role === 'fixer' ? 'eligible' : null);
        let childPid;
        const result = await adapter({
          cwd: options.crewDir, config: options.config, db: paths.db, evidenceDir: paths.evidenceDir,
          env: {
            PATH: process.env.PATH, HOME: paths.home,
            ...(role === 'fixer' && process.env.HOME ? { NIGHTSHIFT_HOST_HOME: process.env.HOME } : {}),
            ...Object.fromEntries(['NIGHTSHIFT_OPENROUTER_MODEL', 'NIGHTSHIFT_PAID_CAP_USD',
              'NIGHTSHIFT_PAID_RESERVE_USD', 'NIGHTSHIFT_PAID_LEDGER', 'NIGHTSHIFT_FIXER_BACKEND']
              .filter((key) => role === 'fixer' && process.env[key])
              .map((key) => [key, process.env[key]])), PYTHONDONTWRITEBYTECODE: '1',
            PYTEST_ADDOPTS: '-p no:cacheprovider',
            ...(role === 'watcher' && process.env.SONAR_TOKEN ? { SONAR_TOKEN: process.env.SONAR_TOKEN } : {}),
          },
          commandOverride: options.commandOverride, runner: options.commandRunner,
          onSpawn: (pid) => {
            childPid = pid;
            db.prepare('INSERT OR REPLACE INTO children VALUES(?,?,?)').run(cycle.id, role, pid);
            options.onSpawn?.(role, pid);
          },
          ...extra,
        });
        if (!signalGroup(childPid, 0)) {
          db.prepare('DELETE FROM children WHERE cycle_id=? AND role=?').run(cycle.id, role);
        }
        return result;
      }
      const finished = (role, result, reason = result.reason ?? null) =>
        event(role, 'tool_finish', result.outcome, reason);
      const saveReceipt = (role, result) => db.prepare('INSERT OR REPLACE INTO receipts VALUES(?,?,?)')
        .run(cycle.id, role, JSON.stringify(result));
      const accountReport = (result) => {
        if (result.outcome !== 'reported') return;
        const counts = queueCounts(db);
        const report = readBounded(join(paths.evidenceDir, result.reportName), 4 * 1024 * 1024);
        const rows = new Set(report?.split('\n').map((line) =>
          line.replace(/ \|$/, '').split(' | ').slice(0, 2).join(' | ')));
        if (!report || !statuses.every((status) => (result.counts[status] ?? 0) === counts[status])) return;
        for (const { issue_key, status, repo } of db.prepare("SELECT issue_key,status,repo FROM queue WHERE status!='queued'").iterate()) {
          if (rows.has('| ' + status + ' | ' + issue_key) ||
              (['merged','rejected'].includes(status) && rows.has('| ' + issue_key + ' | ' + repo))) {
            event('reporter', 'accounted', status, 'report_row_matched', issue_key);
          }
        }
      };
      const record = (role, handler) => async () => {
        activeRole = role;
        try {
          const receipt = db.prepare('SELECT result FROM receipts WHERE cycle_id=? AND role=?').get(cycle.id, role);
          if (receipt && ['watcher', 'reporter'].includes(role)) {
            event(role, 'receipt_reused', 'completed');
            const result = JSON.parse(receipt.result);
            if (role === 'reporter') accountReport(result);
            return { outcome: result.outcome };
          }
          const result = await handler();
          if (!['watcher', 'reporter'].includes(role)) saveReceipt(role, result);
          const nextRole = { watcher: 'fixer', fixer: 'verifier', verifier: 'reporter', reporter: 'cycle_complete' };
          const disposition = role === 'fixer' &&
            !['tests_run', 'verify_only', 'evaluate_preserved'].includes(result.outcome) ? 'reporter' : nextRole[role];
          event(role, 'disposition', result.outcome, disposition);
          return result;
        } finally {
          activeRole = 'runner';
        }
      };

      const inspect = (item, attempt) => {
        const { action, digest } = reconcile(db, item, attempt);
        if (digest) db.prepare('UPDATE attempts SET digest=? WHERE issue_key=?').run(digest, item.issue_key);
        if (action === 'quarantine' || action === 'evaluate_preserved') {
          event('reconcile', 'sqlite_disposition', getItem().status, action);
        }
        return action;
      };

      const handlers = {
        watcher: record('watcher', async () => {
          event('watcher', 'poll', 'checking_inbox');
          if (activeChildren()) return { outcome: 'wait_active' };
          const result = await call('watcher', watcherTool, { db: paths.inbox });
          const admitted = admit(db, inbox);
          persistBudget();
          if (result.outcome === 'polled') saveReceipt('watcher', { outcome: result.outcome });
          finished('watcher', result);
          if (admitted) event('watcher', 'admission', 'admitted');
          return { outcome: result.outcome };
        }),
        fixer: record('fixer', async () => {
          if (activeChildren()) return { outcome: 'wait_active' };
          if (!issue) {
            const next = db.prepare(`SELECT q.* FROM queue q
              WHERE q.status IN ('attempted','tests_run','queued')
              ORDER BY CASE q.status WHEN 'attempted' THEN 0 WHEN 'tests_run' THEN 1 ELSE 2 END,
                q.created_at,q.rowid LIMIT 1`).get();
            assign(next);
          }
          const item = getItem();
          if (!item) {
            event('fixer', 'queue_exhaustion', 'no_work');
            return { outcome: 'no_work' };
          }
          const attempt = attemptFor();
          if (item.status !== 'queued' || attempt) {
            if (existing) event('reconcile', 'checkpoint_disagreement', item.status, 'sqlite_authority');
            return { outcome: inspect(item, attempt), issue_key: issue };
          }
          const current = budget(db);
          if (current.backoffUntil > Date.now()) {
            event('fixer', 'provider_backoff', 'blocked', 'backoff_active');
            return { outcome: 'backoff' };
          }
          if (current.attempts >= LIMIT) return { outcome: 'budget_exhausted' };
          if (options.allowFreeFixer !== true && !options.commandOverride && !options.commandRunner) {
            return { outcome: 'free_provider_disabled' };
          }
          const space = prepareWorkspace({ stateDir, reposRoot: options.reposRoot, item });
          if (!space) {
            event('fixer', 'workspace_blocked', 'blocked', 'workspace_preflight');
            return { outcome: 'block_workspace' };
          }
          db.prepare(`INSERT INTO attempts(issue_key,cycle_id,night,root,checkout,base) VALUES(?,?,?,?,?,?)`)
            .run(issue, cycle.id, current.night, space.root, space.checkout, space.base);
          persistBudget();
          const result = await call('fixer', fixerTool, { reposRoot: space.root });
          const actual = getItem();
          const digest = candidateIdentity(actual, attemptFor());
          if (digest) db.prepare('UPDATE attempts SET digest=? WHERE issue_key=?').run(digest, issue);
          const handoff = result.outcome === 'tests_run' && result.issue_key === issue &&
            actual.status === 'tests_run' && digest;
          const backoffReason = providerReason(space, issue) ??
            (['provider_failure', 'provider_rate_limit', 'runner_exit_nonzero', 'runner_timeout',
              'timeout', 'nonzero_exit', 'spawn_failed'].includes(result.reason) ? result.reason : null);
          if (backoffReason) {
            const failures = current.providerFailures + 1;
            db.prepare('UPDATE backoff SET failures=?,until_ms=? WHERE id=1')
              .run(failures, Date.now() + Math.min(3600_000, pollMs * 2 ** Math.min(failures, 10)));
            persistBudget();
            event('fixer', 'provider_backoff', 'scheduled', backoffReason);
          } else if (handoff) {
            db.prepare('UPDATE backoff SET failures=0,until_ms=0 WHERE id=1').run();
            persistBudget();
          }
          if (handoff) {
            finished('fixer', result, result.rescued ? 'rescued_candidate' : 'candidate_persisted');
            event('fixer', 'candidate', 'tests_run', options.commandOverride || options.commandRunner
              ? 'python_fixture' : 'crew_fixer_cli');
            await options.afterFixerPersist?.({ issue });
            return { outcome: 'tests_run', issue_key: issue };
          }
          if (['queued','attempted','tests_run'].includes(actual.status)) {
            db.prepare("UPDATE queue SET status='failed', updated_at=? WHERE issue_key=?").run(now(), issue);
          }
          finished('fixer', { ...result, outcome: 'failed' });
          return { outcome: 'failed', issue_key: issue };
        }),
        verifier: record('verifier', async () => {
          const item = getItem();
          if (!item || item.status === 'queued' || activeChildren()) return { outcome: 'skipped' };
          const attempt = attemptFor();
          const action = inspect(item, attempt);
          if (!['verify_only', 'evaluate_preserved'].includes(action)) {
            if (existing && checkpoint?.completedNodeIds?.includes('fixer')) {
              const receipt = db.prepare("SELECT result FROM receipts WHERE cycle_id=? AND role='fixer'").get(cycle.id);
              if (receipt && JSON.parse(receipt.result).outcome === 'tests_run' && item.status !== 'tests_run') {
                event('reconcile', 'checkpoint_disagreement', item.status, 'sqlite_authority');
              }
            }
            return { outcome: action };
          }
          const digest = attemptFor().digest;
          const verdictPath = join(paths.evidenceDir, 'verdict-' + issue + '.json');
          const verification = db.prepare('SELECT digest FROM verification WHERE issue_key=?').get(issue);
          if (verification) {
            const verdict = verification.digest === digest && loadVerdict(verdictPath, item);
            const status = verdict || 'failed';
            db.prepare('UPDATE queue SET status=?,updated_at=? WHERE issue_key=?').run(status, now(), issue);
            event('reconcile', 'sqlite_disposition', status, verdict ? 'verdict_recovered' : 'verification_interrupted');
            return { outcome: status, issue_key: issue };
          }
          if (existsSync(verdictPath)) {
            db.prepare("UPDATE queue SET status='failed',updated_at=? WHERE issue_key=?").run(now(), issue);
            event('reconcile', 'sqlite_disposition', 'failed', 'unexpected_verdict');
            return { outcome: 'failed' };
          }
          event('reconcile', 'candidate_reconciled', 'tests_run', action);
          db.prepare('INSERT INTO verification VALUES(?,?)').run(issue, digest);
          const result = await call('verifier', verifierTool, { issueKey: issue, reposRoot: attempt.root });
          const status = getItem().status;
          if (status === 'tests_run' && result.outcome !== 'wait_active') {
            db.prepare("UPDATE queue SET status='failed',updated_at=? WHERE issue_key=?").run(now(), issue);
          }
          finished('verifier', { ...result, outcome: getItem().status });
          return { outcome: getItem().status, issue_key: issue };
        }),
        reporter: record('reporter', async () => {
          const result = await call('reporter', reporterTool);
          if (result.outcome === 'reported') saveReceipt('reporter', result);
          finished('reporter', result);
          accountReport(result);
          return { outcome: result.outcome };
        }),
      };
      try {
        event('runner', existing ? 'resume' : 'cycle_start', 'running');
        if (existing?.status !== 'succeeded') {
          const result = await runWorkflow({ store, input, existing, handlers,
            onCheckpoint: (next, id) => {
              checkpoint = next;
              omegaId = id;
              event('omega', 'checkpoint', next.phase);
            },
          });
          if (result.status !== 'succeeded') throw new Error('omega_workflow_incomplete');
          if (existing) resumeExecutionId = result.id;
        }
        db.prepare('UPDATE cycles SET finished=1 WHERE id=?').run(cycle.id);
        const fixer = db.prepare("SELECT result FROM receipts WHERE cycle_id=? AND role='fixer'").get(cycle.id);
        summary = { run_id: cycle.run_id, cycle_id: cycle.id, omega_run_id: omegaId, issue_key: issue,
          outcome: getItem()?.status ?? (fixer ? JSON.parse(fixer.result).outcome : 'no_work'),
          llmCalls: options.allowFreeFixer && !options.commandOverride && !options.commandRunner ? null : 0 };
        if (resumeExecutionId) summary.omega_resume_execution_id = resumeExecutionId;
        event('runner', 'cycle_finish', summary.outcome);
        if (index + 1 < cycles) {
          event('runner', 'poll_wait', 'waiting_for_next_poll');
          await sleep(pollMs);
        }
      } finally {
        clearInterval(heartbeat);
      }
    }
    return summary;
  } finally {
    if (owns) db.prepare('UPDATE owner SET pid=NULL WHERE id=1 AND pid=?').run(process.pid);
    inbox.close();
    db.close();
  }
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const arg = (name) => process.argv.includes(name) ? process.argv[process.argv.indexOf(name) + 1] : undefined;
  const crewDir = resolve(arg('--crew-dir') ?? join(root, 'crew-source'));
  try {
    const result = await runNightshift({
      stateDir: arg('--state-dir') ?? 'state', runId: arg('--run-id'), crewDir,
      config: resolve(arg('--config') ?? join(crewDir, 'config', 'safety.json')),
      reposRoot: resolve(arg('--repos-root') ?? join(root, 'repos')), venvsRoot: arg('--venvs-root'),
      cycles: arg('--cycles') === undefined ? Infinity : Number(arg('--cycles')),
      pollMs: Number(arg('--poll-ms') ?? 300_000), heartbeatMs: Number(arg('--heartbeat-ms') ?? 60_000),
      allowFreeFixer: process.argv.includes('--allow-free-fixer'),
    });
    console.log(JSON.stringify(result));
  } catch {
    console.error('Night Shift runner failed. Inspect the private state and public events.');
    process.exitCode = 1;
  }
}
