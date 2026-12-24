import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const compiled = ts.transpileModule(readFileSync(new URL('../src/lib/reportContext.ts', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
}).outputText;
const exports = {};
vm.runInNewContext(compiled, { exports, Error });
const resolve = exports.resolveConversationReport;
const task = { id: 'current-task', status: 'completed', instruction: 'Top five enquiries' };

test('ignores newer reports belonging to other tasks', async () => {
  const current = { id: 'current-report', task_id: task.id };
  const result = await resolve(task, {
    listReports: async () => [{ id: 'unrelated-newer', task_id: 'other-task' }, current],
    createReportFromTask: async () => assert.fail('A current report already exists'),
  });
  assert.equal(result.id, current.id);
});

test('creates an attachment from exactly the current task when none exists', async () => {
  let source;
  const result = await resolve(task, {
    listReports: async () => [{ id: 'unrelated-newer', task_id: 'other-task' }],
    createReportFromTask: async body => { source = body.task_id; return { id: 'generated', task_id: source }; },
  });
  assert.equal(source, task.id);
  assert.equal(result.id, 'generated');
});

test('missing or unfinished conversation context never selects any global report', async () => {
  for (const source of [null, undefined, { ...task, status: 'failed' }]) {
    await assert.rejects(resolve(source, { listReports: () => assert.fail('Must not query global reports') }), /no completed report/);
  }
});

test('ambiguous files stop before sending', async () => {
  await assert.rejects(resolve(task, {
    listReports: async () => [{ id: 'first', task_id: task.id }, { id: 'second', task_id: task.id }],
    createReportFromTask: () => assert.fail('Must not create a third report'),
  }), /multiple report files/);
});

test('rejects a generated file associated with a different task', async () => {
  await assert.rejects(resolve(task, {
    listReports: async () => [],
    createReportFromTask: async () => ({ id: 'wrong', task_id: 'another-task' }),
  }), /does not match this conversation/);
});
