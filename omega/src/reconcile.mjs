import { createHash, randomUUID } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import { existsSync, lstatSync, mkdirSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { basename, dirname, join, relative, resolve, sep } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { gitExecutable, signalGroup, validKey } from './tools.mjs';

export const statuses = ['queued', 'attempted', 'tests_run', 'verified', 'pr_opened', 'failed', 'rejected', 'merged'];
const terminal = new Set(statuses.slice(3));
const directories = { 'johnsonjr/click': 'click', 'johnsonjr/requests': 'requests' };

function contains(root, target) {
  return target === root || target.startsWith(root.endsWith(sep) ? root : root + sep);
}

export function openQueue(dbPath, allowedRoot = homedir()) {
  if (typeof dbPath !== 'string' || !dbPath || dbPath.includes('\0') || dbPath.split(/[\\/]/).includes('..')) {
    throw new Error('invalid_queue_path');
  }
  const root = resolve(allowedRoot);
  const target = resolve(dbPath);
  if (!contains(root, target) || target === root) throw new Error('queue_path_outside_root');

  const realRoot = realpathSync(root);
  let parent = dirname(target);
  while (!lstatSync(parent, { throwIfNoEntry: false })) parent = dirname(parent);
  const realParent = realpathSync(parent);
  if (!contains(realRoot, realParent)) throw new Error('queue_path_outside_root');
  const path = resolve(realParent, relative(parent, target));
  if (/[:?#\0]/.test(path) ||
      !/^[A-Za-z0-9._-]+\.(?:db|sqlite|sqlite3)$/.test(basename(path)) ||
      !path.slice(sep.length).split(sep).every((segment) => /^[A-Za-z0-9._-]+$/.test(segment))) {
    throw new Error('invalid_queue_path');
  }
  const entry = lstatSync(path, { throwIfNoEntry: false });
  if (entry && !entry.isFile()) throw new Error('invalid_queue_path');

  mkdirSync(dirname(path), { recursive: true, mode: 0o700 });
  const prefix = realRoot.endsWith(sep) ? realRoot : realRoot + sep;
  if (!path.startsWith(prefix)) throw new Error('queue_path_outside_root');
  const db = new DatabaseSync(path);
  db.exec(`
    PRAGMA busy_timeout = 5000;
    CREATE TABLE IF NOT EXISTS queue (
      issue_key TEXT PRIMARY KEY, repo TEXT NOT NULL, rule TEXT NOT NULL,
      file TEXT NOT NULL, line INTEGER NOT NULL, severity TEXT NOT NULL,
      message TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
  `);
  if (!db.prepare('PRAGMA table_info(queue)').all().some((column) => column.name === 'message')) {
    db.exec("ALTER TABLE queue ADD COLUMN message TEXT NOT NULL DEFAULT ''");
  }
  return db;
}

export function decide({ status, active = false, candidate = false, clean = false, reserved = false }) {
  if (terminal.has(status)) return 'skip_terminal';
  if (active) return 'wait_active';
  if (status === 'queued') return reserved ? 'quarantine' : clean ? 'eligible' : 'block_workspace';
  if (status === 'attempted') return candidate ? 'evaluate_preserved' : 'quarantine';
  if (status === 'tests_run') return candidate ? 'verify_only' : 'quarantine';
  return 'no_work';
}

export function queueCounts(db) {
  const counts = Object.fromEntries(statuses.map((status) => [status, 0]));
  for (const { status, total } of db.prepare('SELECT status, count(*) AS total FROM queue GROUP BY status').all()) {
    if (Object.hasOwn(counts, status)) counts[status] = total;
  }
  return counts;
}

export function transaction(db, fn) {
  db.exec('BEGIN IMMEDIATE');
  try {
    const value = fn();
    db.exec('COMMIT');
    return value;
  } catch (error) {
    db.exec('ROLLBACK');
    throw error;
  }
}

function git(cwd, args) {
  const result = spawnSync(gitExecutable, ['-c', 'core.hooksPath=/dev/null', '-C', cwd, ...args], {
    encoding: 'utf8', timeout: 30_000, maxBuffer: 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore'],
    env: {
      PATH: process.env.PATH, HOME: cwd, GIT_CONFIG_GLOBAL: '/dev/null',
      GIT_CONFIG_NOSYSTEM: '1', GIT_TERMINAL_PROMPT: '0',
    },
  });
  return result.status === 0 ? result.stdout : null;
}

export function prepareWorkspace({ stateDir, reposRoot, item }) {
  const name = directories[item.repo];
  if (!name || !validKey(item.issue_key)) return null;
  const root = join(stateDir, 'workspaces', randomUUID());
  const checkout = join(root, name);
  const source = resolve(reposRoot, name);
  if (!existsSync(source) || git(source, ['status', '--porcelain', '--untracked-files=all']) !== '') return null;
  mkdirSync(root, { recursive: true, mode: 0o700 });
  if (git(root, ['clone', '--no-local', '--branch', 'main', '--', realpathSync(source), checkout]) === null) return null;
  const base = git(checkout, ['rev-parse', 'HEAD'])?.trim();
  if (!base || git(checkout, ['status', '--porcelain', '--untracked-files=all']) !== '') return null;
  return { root, checkout, base };
}

export function candidateIdentity(item, attempt) {
  if (!attempt?.checkout || !validKey(item.issue_key) ||
      git(attempt.checkout, ['branch', '--show-current'])?.trim() !== 'crew/' + item.issue_key ||
      git(attempt.checkout, ['rev-parse', 'HEAD'])?.trim() !== attempt.base) return null;
  const status = git(attempt.checkout, ['status', '--porcelain=v1', '-z', '--untracked-files=all']);
  if (status !== ' M ' + item.file + '\0') return null;
  const patch = git(attempt.checkout, ['diff', '--no-ext-diff', '--binary', '--', item.file]);
  if (!patch || /^(new file mode|deleted file mode|old mode|new mode|GIT binary patch)/m.test(patch)) return null;
  const digest = createHash('sha256').update(patch).digest('hex');
  return !attempt.digest || attempt.digest === digest ? digest : null;
}

export function reconcile(db, item, attempt) {
  const active = Boolean(attempt?.pid && signalGroup(attempt.pid, 0));
  const digest = active ? null : candidateIdentity(item, attempt);
  const action = decide({ status: item.status, active, candidate: Boolean(digest), reserved: Boolean(attempt) });
  if (action === 'quarantine' || action === 'evaluate_preserved') {
    const status = action === 'quarantine' ? 'failed' : 'tests_run';
    db.prepare('UPDATE queue SET status = ?, updated_at = ? WHERE issue_key = ? AND status = ?')
      .run(status, new Date().toISOString(), item.issue_key, item.status);
  }
  return { action, digest };
}

export function inside(root, path) {
  const target = resolve(root, path);
  let ancestor = target;
  while (!existsSync(ancestor)) ancestor = dirname(ancestor);
  if (target !== root && !target.startsWith(root + sep) ||
      (realpathSync(ancestor) !== root && !realpathSync(ancestor).startsWith(root + sep))) {
    throw new Error('workspace_path_required');
  }
  return target;
}
