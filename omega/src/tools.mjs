import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';

export const gitExecutable = ['/usr/bin/git', '/opt/homebrew/bin/git', '/usr/local/bin/git']
  .find((path) => existsSync(path)) ?? '/usr/bin/git';
export const pythonExecutable = ['/usr/bin/python3', '/opt/homebrew/bin/python3', '/usr/local/bin/python3']
  .find((path) => existsSync(path)) ?? '/usr/bin/python3';

const LIMIT = 64 * 1024;
const timeouts = { watcher: 120_000, fixer: 960_000, verifier: 1860_000, reporter: 60_000 };
const reasons = new Set([
  'success', 'runner_timeout', 'runner_exit_nonzero', 'dirty_checkout',
  'git_preflight_error', 'unknown_repo', 'checkout_main_error', 'checkout_branch_error',
  'empty_diff', 'out_of_scope', 'git_scope_error', 'provider_failure', 'provider_rate_limit',
]);
export const validKey = (key) => typeof key === 'string' && /^[A-Za-z0-9_-]{1,128}$/.test(key);

export function signalGroup(pid, signal) {
  if (!Number.isSafeInteger(pid) || pid <= 1) return false;
  try {
    process.kill(-pid, signal);
    return true;
  } catch (error) {
    if (error.code === 'ESRCH') return false;
    if (error.code === 'EPERM' && signal === 0) return true;
    throw error;
  }
}

export function spawnCommand({ command, args, cwd, env, timeoutMs, onSpawn }) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, {
      cwd, env, shell: false, detached: true, stdio: ['ignore', 'pipe', 'pipe'],
    });
    let stdout = Buffer.alloc(0);
    let stderrBytes = 0;
    let stdoutBytes = 0;
    let timedOut = false;
    let spawnFailed = false;
    let callbackError;
    let escalation;
    const stop = () => {
      signalGroup(child.pid, 'SIGTERM');
      escalation = setTimeout(() => signalGroup(child.pid, 'SIGKILL'), 300);
      escalation.unref();
    };
    const timeout = setTimeout(() => {
      timedOut = true;
      stop();
    }, timeoutMs);
    child.once('spawn', () => {
      try {
        onSpawn?.(child.pid);
      } catch (error) {
        callbackError = error;
        stop();
      }
    });
    child.stdout.on('data', (chunk) => {
      stdoutBytes = Math.min(LIMIT + 1, stdoutBytes + chunk.length);
      if (stdout.length < LIMIT) stdout = Buffer.concat([stdout, chunk.subarray(0, LIMIT - stdout.length)]);
    });
    child.stderr.on('data', (chunk) => { stderrBytes = Math.min(LIMIT + 1, stderrBytes + chunk.length); });
    child.once('error', () => { spawnFailed = true; });
    child.once('close', (code) => {
      clearTimeout(timeout);
      clearTimeout(escalation);
      signalGroup(child.pid, 'SIGKILL');
      if (callbackError) return reject(callbackError);
      resolve({ code, stdout: stdout.toString('utf8'), stdoutBytes, stderrBytes, timedOut, spawnFailed });
    });
  });
}

function parseFixer(data) {
  const { claimed, tests_run, failed, items } = data;
  if (![claimed, tests_run, failed].every((n) => n === 0 || n === 1) ||
      claimed !== tests_run + failed || !Array.isArray(items) || items.length !== claimed) return null;
  if (!claimed) return { outcome: 'no_work' };
  const item = items[0];
  if (!item || !validKey(item.issue_key) || item.status !== (tests_run ? 'tests_run' : 'failed') ||
      typeof item.rescued !== 'boolean' || (item.rescued && !tests_run) ||
      (item.branch !== null && item.branch !== 'crew/' + item.issue_key)) return null;
  return {
    outcome: item.status, issue_key: item.issue_key, branch: item.branch, rescued: item.rescued,
    reason: reasons.has(item.reason) ? item.reason : 'fixer_result',
  };
}

async function invoke(role, args, options, parse) {
  const { cwd, env, onSpawn, commandOverride, runner = spawnCommand } = options;
  const defaults = { command: pythonExecutable, args: ['crew/' + role + '.py', ...args] };
  const command = commandOverride?.(role, defaults) ?? defaults;
  const result = await runner({
    ...command, cwd, env, timeoutMs: options.timeoutMs ?? timeouts[role], onSpawn,
  });
  const bounded = (value) => Number.isSafeInteger(value) && value >= 0 ? Math.min(value, LIMIT + 1) : 0;
  const stdoutBytes = Math.max(bounded(result.stdoutBytes), Buffer.byteLength(result.stdout ?? ''));
  const metadata = { stdoutBytes: bounded(stdoutBytes), stderrBytes: bounded(result.stderrBytes) };
  const failure = (reason) => ({ outcome: 'tool_error', reason, ...metadata });
  if (result.timedOut) return failure('timeout');
  if (result.spawnFailed) return failure('spawn_failed');
  if (result.code !== 0) return failure('nonzero_exit');
  if (stdoutBytes > LIMIT) return failure('output_limit');
  let data;
  try {
    data = JSON.parse(result.stdout);
  } catch {
    return failure('malformed_output');
  }
  const parsed = data && typeof data === 'object' && parse(data);
  return parsed ? { ...parsed, ...metadata } : failure('malformed_output');
}

export const watcherTool = (o) => invoke('watcher', ['--config', o.config, '--db', o.db], o,
  (data) => Number.isSafeInteger(data.enqueued) && data.enqueued >= 0 ? { outcome: 'polled' } : null);

export const fixerTool = (o) => invoke('fixer', ['--db', o.db, '--repos-root', o.reposRoot, '--max-items', '1'], o, parseFixer);

export const verifierTool = (o) => {
  if (!validKey(o.issueKey)) throw new Error('invalid_verifier_issue_key');
  return invoke('verifier', ['--db', o.db, '--repos-root', o.reposRoot, '--issue-key', o.issueKey], o,
    (data) => data.issue_key === o.issueKey && data.found === 1 && [0, 1].includes(data.verified)
      ? { outcome: data.verified ? 'verified' : 'failed', issue_key: o.issueKey } : null);
};

export const reporterTool = (o) => invoke('reporter', ['--db', o.db, '--evidence-dir', o.evidenceDir], o,
  (data) => data.counts && typeof data.counts === 'object' && !Array.isArray(data.counts) &&
    typeof data.report_name === 'string' && /^morning-report-\d{4}-\d{2}-\d{2}\.md$/.test(data.report_name)
    ? { outcome: 'reported', reportName: data.report_name, counts: Object.fromEntries(
      ['queued', 'attempted', 'tests_run', 'verified', 'pr_opened', 'failed', 'rejected', 'merged']
        .filter((status) => Number.isSafeInteger(data.counts[status]) && data.counts[status] >= 0)
        .map((status) => [status, data.counts[status]]),
    ) } : null);
