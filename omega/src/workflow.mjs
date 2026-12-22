import {
  AgentWorkflowRunner, FileWorkflowRunStore, OmegaRuntime, ToolRegistry,
  defineWorkflow, inputStep, outputStep, tool, toolStep,
} from '@future-agi/omega-core';
import { fileURLToPath } from 'node:url';

export const roles = ['watcher', 'fixer', 'verifier', 'reporter'];
export const workflow = defineWorkflow({
  id: 'nightshift-four-roles',
  name: 'Night Shift',
  steps: [
    inputStep(),
    ...roles.map((role) => toolStep(role, role, { arguments: {} })),
    outputStep('final', { inputFrom: 'nodes.reporter.content' }),
  ],
}).workflow;

export function openStore(path) {
  process.env.OMEGA_HOME = fileURLToPath(new URL('../.omega', import.meta.url));
  return new FileWorkflowRunStore(path);
}
export const checkpoints = (record) => (record?.run?.checkpoints ?? []).map((entry) => entry.checkpoint ?? entry);

export async function runWorkflow({ store, input, existing, handlers, onCheckpoint }) {
  const tools = new ToolRegistry();
  for (const role of roles) {
    tools.register(tool({ name: role, description: 'Run the Night Shift ' + role,
      inputSchema: {}, execute: handlers[role] }));
  }
  let first = !existing;
  const startedAt = existing?.startedAt ?? new Date().toISOString();
  const runner = new AgentWorkflowRunner({
    runtime: new OmegaRuntime({ tools }),
    agents: [],
    durability: 'sync',
    onCheckpoint: async (checkpoint, context) => {
      // Omega 1.4.2 assigns a fresh execution ID on resume. Continue the
      // original durable run record, using its ID as the resume lineage.
      const runId = existing?.id ?? context.workflowRunId;
      await store.appendCheckpoint({
        workflow, input: { input }, runId, workflowId: context.workflowId,
        traceId: context.traceId, startedAt, endedAt: new Date().toISOString(),
        status: checkpoint.phase === 'finished' ? 'succeeded' : checkpoint.phase === 'failed' ? 'failed' : 'waiting',
        supersteps: checkpoint.superstep + 1, checkpoint, isFirst: first,
      });
      first = false;
      onCheckpoint(checkpoint, runId);
    },
  });
  if (existing) {
    return runner.resume(workflow, { input }, { checkpoint: checkpoints(existing).at(-1), runId: existing.id });
  }
  return runner.run(workflow, { input });
}
