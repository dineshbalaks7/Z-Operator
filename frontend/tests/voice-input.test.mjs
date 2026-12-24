import { readFileSync } from 'node:fs';
import assert from 'node:assert/strict';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

// Mock the browser recognition service and React's hook state; no microphone/network calls.
function harness(options = {}) {
  const slots = [];
  let cursor = 0;
  let cleanup;
  let effectInstalled = false;
  const instances = [];
  const transcripts = [];
  const errors = [];
  class Recognition {
    constructor() { instances.push(this); }
    start() { this.started = true; }
    stop() { this.stopped = true; }
    abort() { this.aborted = true; }
  }
  const react = {
    useState(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = typeof initial === 'function' ? initial() : initial;
      return [slots[index], value => { slots[index] = value; }];
    },
    useRef(initial) {
      const index = cursor++;
      if (!(index in slots)) slots[index] = { current: initial };
      return slots[index];
    },
    useCallback(callback) { return callback; },
    useEffect(effect) {
      if (!effectInstalled) { effectInstalled = true; cleanup = effect(); }
    },
  };
  const exports = {};
  const code = ts.transpileModule(readFileSync(new URL('../src/hooks/useVoiceInput.ts', import.meta.url), 'utf8'),
    { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  vm.runInNewContext(code, { exports, require: name => {
    assert.equal(name, 'react');
    return react;
  }, window: { SpeechRecognition: Recognition }, navigator: { language: 'en-US' } });
  let props = { onTranscript: (...args) => transcripts.push(args), onError: message => errors.push(message), ...options };
  const render = (changes = {}) => {
    cursor = 0;
    props = { ...props, ...changes };
    return exports.useVoiceInput(props);
  };
  return { render, instances, transcripts, errors, listening: () => slots[0], interim: () => slots[1], cleanup: () => cleanup() };
}

const result = (text, isFinal) => Object.assign([{ transcript: text, confidence: .8 }], { isFinal });
const emit = (recognition, ...results) => recognition.onresult({ results });

test('tentative guesses never become submitted instructions', () => {
  const h = harness({ lang: 'en-IN' });
  h.render().start();
  const recognition = h.instances[0];
  assert.equal(recognition.lang, 'en-IN');
  emit(recognition, result('delete customer', false));
  assert.deepEqual(h.transcripts, []);
  assert.equal(h.interim(), 'delete customer');
  emit(recognition, result('retrieve customer', true));
  assert.deepEqual(h.transcripts, [['retrieve customer', true]]);
});

test('corrected interim results do not duplicate finalized words', () => {
  const h = harness();
  h.render().start();
  const recognition = h.instances[0];
  emit(recognition, result('Open CRM', true), result('export', false));
  emit(recognition, result('Open CRM', true), result('extract', false));
  assert.deepEqual(h.transcripts, [['Open CRM', true]]);
  emit(recognition, result('Open CRM', true), result('extract records', true));
  assert.deepEqual(h.transcripts.at(-1), ['Open CRM extract records', true]);
  assert.equal(h.interim(), '');
});

test('stop waits for delayed final results and end before permitting another session', () => {
  const h = harness();
  const controls = h.render();
  controls.start();
  const first = h.instances[0];
  controls.stop();
  assert.equal(h.listening(), true);
  controls.start();
  assert.equal(h.instances.length, 1);
  emit(first, result('Final words after stop', true));
  first.onend();
  assert.equal(h.listening(), false);
  assert.deepEqual(h.transcripts, [['Final words after stop', true]]);
  h.render().start();
  emit(first, result('stale callback', true));
  assert.equal(h.transcripts.length, 1);
});

test('rerenders use current callbacks without restarting recognition', () => {
  const h = harness();
  h.render().start();
  const updated = [];
  h.render({ onTranscript: text => updated.push(text) });
  emit(h.instances[0], result('Latest callback', true));
  assert.deepEqual(updated, ['Latest callback']);
  assert.deepEqual(h.transcripts, []);
  assert.equal(h.instances.length, 1);
});

test('unfinalized speech is reported instead of accepted as a command', () => {
  const h = harness();
  h.render().start();
  emit(h.instances[0], result('unfinished', false));
  h.instances[0].onend();
  assert.equal(h.transcripts.length, 0);
  assert.match(h.errors[0], /not finalized/);
  assert.equal(h.interim(), '');
});

test('permission failure explains the error and cleanup disconnects callbacks', () => {
  const h = harness();
  h.render().start();
  h.instances[0].onerror({ error: 'not-allowed' });
  h.instances[0].onend();
  assert.match(h.errors[0], /permission/);
  assert.equal(h.listening(), false);
  h.render().start();
  const next = h.instances[1];
  h.cleanup();
  assert.equal(next.aborted, true);
  assert.equal(next.onresult, null);
});

test('cleanup receives finalized text once after dictation ends', () => {
  const completed = [];
  const h = harness({ onComplete: text => completed.push(text) });
  h.render().start();
  emit(h.instances[0], result('Open CRM no Pending', false));
  assert.deepEqual(completed, []);
  emit(h.instances[0], result('Open CRM status Pending', true));
  h.render().stop();
  assert.deepEqual(completed, []);
  h.instances[0].onend();
  h.instances[0].onend();
  assert.deepEqual(completed, ['Open CRM status Pending']);
});

test('incomplete or failed recognition never triggers automatic cleanup', () => {
  for (const failed of [false, true]) {
    const completed = [];
    const h = harness({ onComplete: text => completed.push(text) });
    h.render().start();
    emit(h.instances[0], result('Open CRM', true), result('unfinished modification', false));
    if (failed) h.instances[0].onerror({ error: 'network' });
    h.instances[0].onend();
    assert.deepEqual(completed, []);
  }
});
