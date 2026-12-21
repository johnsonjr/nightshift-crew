import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { openQueue } from '../src/reconcile.mjs';
import { statePaths } from '../src/runner.mjs';
import { gitExecutable, pythonExecutable } from '../src/tools.mjs';

export const root = fileURLToPath(new URL('..', import.meta.url));
export function fixture(stateDir, mode = 'normal') {
  const reposRoot = join(stateDir, 'repos');
  return {
    stateDir, reposRoot, crewDir: root, config: join(stateDir, 'unused.json'),
    cycles: 1, pollMs: 10, heartbeatMs: 20,
    commandOverride: (role, defaults) => ({
      command: pythonExecutable, args: [join(root, 'test', 'fixture.py'), role, mode,
        join(stateDir, 'effects.jsonl'), ...defaults.args.slice(1)],
    }),
  };
}

export function newState(parent = join(root, '.runs')) {
  mkdirSync(parent, { recursive: true, mode: 0o700 });
  return mkdtempSync(join(parent, 'omega-'));
}

export function seed(stateDir, keys, { inbox = false } = {}) {
  const path = statePaths(stateDir);
  const db = openQueue(inbox ? path.inbox : path.db, stateDir);
  for (const key of keys) {
    db.prepare(`INSERT INTO queue(issue_key,repo,rule,file,line,severity,status,created_at,updated_at)
      VALUES(?,'johnsonjr/click','test:rule','fixture.txt',1,'MINOR','queued',?,?)`).run(key, '2000', '2000');
  }
  db.close();
}

export function setupRepo(stateDir) {
  const repo = join(stateDir, 'repos', 'click');
  mkdirSync(repo, { recursive: true });
  const git = (...args) => execFileSync(gitExecutable, args, { cwd: repo, stdio: 'ignore' });
  git('init', '-b', 'main');
  writeFileSync(join(repo, 'fixture.txt'), 'baseline\n');
  git('add', 'fixture.txt');
  git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.test', '-c', 'commit.gpgSign=false', 'commit', '-m', 'baseline');
}
