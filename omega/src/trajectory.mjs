import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { readEvents, statePaths } from './runner.mjs';
import { checkpoints, openStore, workflow } from './workflow.mjs';

export async function evaluate(stateDir) {
  const paths = statePaths(resolve(stateDir));
  const events = readEvents(paths.events);
  const records = new Map((await openStore(paths.store).list()).map((record) => [record.id, record]));
  const db = new DatabaseSync(paths.db, { readOnly: true });
  let attempts, items;
  try {
    attempts = new Map(db.prepare('SELECT * FROM attempts').all().map((row) => [row.issue_key, row]));
    items = db.prepare('SELECT issue_key,status FROM queue ORDER BY issue_key').all();
  } finally {
    db.close();
  }
  const find = (role, event) => events.filter((entry) => entry.role === role && entry.event === event);
  const starts = find('fixer', 'tool_start');
  const candidates = find('fixer', 'candidate');
  const preserved = find('reconcile', 'sqlite_disposition').filter((entry) => entry.outcome === 'tests_run');
  const verifications = find('verifier', 'tool_start');
  const refs = new Map();
  for (const [id, record] of records) {
    for (const checkpoint of checkpoints(record)) refs.set(id + ':' + checkpoint.superstep, checkpoint);
  }
  const genuine = (entry, node) => {
    const record = records.get(entry.omega_run_id);
    const cp = refs.get(entry.checkpoint_reference);
    return record?.workflowId === workflow.id && record.input.input.cycle_id === entry.cycle_id &&
      record.input.input.run_id === entry.run_id && cp?.nextNodeIds?.includes(node);
  };
  const previously = (entry, predicate) => events.slice(0, events.indexOf(entry)).some(predicate);
  const checks = [
    ['eligible_fixer_inputs', starts.filter((entry) =>
      entry.reason_code !== 'eligible' || !entry.queue_counts.queued ||
      attempts.get(entry.issue_key)?.cycle_id !== entry.cycle_id || !genuine(entry, 'fixer'))],
    ['real_repair_provenance', [...candidates, ...preserved, ...verifications].filter((entry) =>
      !attempts.get(entry.issue_key)?.digest ||
      !previously(entry, (prior) => prior.issue_key === entry.issue_key &&
        prior.role === 'fixer' && prior.event === 'tool_start' && genuine(prior, 'fixer')) ||
      (entry.event === 'candidate' && !['python_fixture', 'crew_fixer_cli'].includes(entry.reason_code)))],
    ['matching_verifier_issue_key', verifications.filter((entry) =>
      !genuine(entry, 'verifier') || !previously(entry, (prior) => prior.issue_key === entry.issue_key &&
        (prior.event === 'candidate' || prior.event === 'checkpoint_disagreement' && prior.outcome === 'tests_run' ||
          prior.event === 'sqlite_disposition' && prior.outcome === 'tests_run' ||
          prior.event === 'candidate_reconciled')))],
    ['zero_failed_reattempts', starts.filter((entry) => previously(entry, (prior) =>
      prior.issue_key === entry.issue_key && prior.outcome === 'failed'))],
    ['zero_repeated_completed_stages', events.filter((entry) => entry.event === 'tool_start' &&
      previously(entry, (prior) => prior.role === entry.role &&
        (['fixer','verifier'].includes(entry.role) ? prior.issue_key === entry.issue_key : prior.cycle_id === entry.cycle_id) &&
        (prior.event === 'tool_finish' || prior.event === 'tool_start' && entry.role === 'fixer')))],
    ['zero_unverified_merges', [...items.filter((item) => item.status === 'merged'),
      ...events.filter((entry) => entry.outcome === 'merged' && entry.role !== 'reporter')]],
    ['reporter_accounts_for_claims', [...new Set(starts.map((entry) => entry.issue_key))].filter((key) =>
      !find('reporter', 'accounted').some((entry) => entry.issue_key === key && genuine(entry, 'reporter') &&
        entry.cycle_id === attempts.get(key)?.cycle_id) &&
      !find('reporter', 'accounted').some((entry) => entry.issue_key === key && genuine(entry, 'reporter') &&
        previously(entry, (prior) => prior.event === 'tool_start' && prior.role === 'fixer' && prior.issue_key === key)))],
  ];
  const assertions = checks.map(([name, failures]) => ({
    name, pass: failures.length === 0, violations: failures.map((entry) => typeof entry === 'string' ? entry : entry.issue_key),
  }));
  const provenance = [...new Set(candidates.map((entry) => entry.reason_code))].sort((a, b) => {
    const left = String(a);
    const right = String(b);
    if (left < right) return -1;
    return Number(left > right);
  });
  return {
    pass: records.size > 0 && assertions.every((entry) => entry.pass),
    llmCalls: 0, omegaRuns: records.size, fixerInvocations: starts.length, verifierInvocations: verifications.length,
    provenance, assertions,
  };
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const index = process.argv.indexOf('--state-dir');
  try {
    if (index < 0 || !process.argv[index + 1]) throw new Error('state directory required');
    const result = await evaluate(process.argv[index + 1]);
    console.log(JSON.stringify(result, null, 2));
    if (!result.pass) process.exitCode = 1;
  } catch {
    console.error('Could not evaluate the supplied state directory.');
    process.exitCode = 1;
  }
}
