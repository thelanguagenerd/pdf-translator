const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const html = fs.readFileSync(path.join(__dirname, '..', 'index.html'), 'utf8');
const script = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function setup(replies) {
  const elements = new Map();
  const calls = [];
  const alerts = [];
  const element = () => ({
    value: '', checked: false, disabled: false, textContent: '', innerHTML: '', children: [],
    classList: { add() {}, remove() {} },
    addEventListener() {}, querySelector() { return { textContent: '' }; },
    appendChild(child) { this.children.push(child); },
  });
  const context = vm.createContext({
    document: {
      getElementById(id) {
        if (!elements.has(id)) elements.set(id, element());
        return elements.get(id);
      },
      createElement: element,
    },
    window: { location: { origin: 'http://127.0.0.1:8000' } },
    FormData: class { append() {} },
    setTimeout(fn) { fn(); },
    alert(message) { alerts.push(message); },
    console: { error() {} },
    async fetch(url, options) {
      assert.equal(elements.get('download').children.length, 0, 'No premature download');
      calls.push({ url, options });
      const response = replies.shift();
      assert.ok(response, 'Unexpected request');
      return { ok: response.ok !== false, json: async () => response.body, text: async () => response.text ?? 'failed' };
    },
  });
  vm.runInContext(script, context);
  vm.runInContext('selectedFile = { size: 100, name: "sample.pdf" };', context);
  return { elements, calls, alerts, context, run: () => vm.runInContext('upload()', context) };
}

test('upload polls the actual API and downloads only after completion', async () => {
  const ui = setup([
    { body: { job: { job_id: '123', status: 'queued', progress: 0 } } },
    { body: { job_id: '123', status: 'translating', progress: 40 } },
    { body: { job_id: '123', status: 'done', progress: 100 } },
  ]);
  await ui.run();
  assert.deepEqual(ui.calls.map(c => c.url), [
    'http://127.0.0.1:8000/upload', 'http://127.0.0.1:8000/job/123', 'http://127.0.0.1:8000/job/123',
  ]);
  assert.equal(ui.elements.get('download').children[0].href, 'http://127.0.0.1:8000/job/123/pdf');
  assert.equal(ui.elements.get('uploadBtn').disabled, false);
});

test('failed job reports an error without a download', async () => {
  const ui = setup([
    { body: { job: { job_id: '123', status: 'queued', progress: 0 } } },
    { body: { job_id: '123', status: 'error', progress: 100, message: 'Compilation failed' } },
  ]);
  await ui.run();
  assert.match(ui.elements.get('status').textContent, /Compilation failed/);
  assert.equal(ui.elements.get('download').children.length, 0);
  assert.equal(ui.elements.get('uploadBtn').disabled, false);
});

test('missing API key is not silently treated as no translation', async () => {
  const ui = setup([]);
  ui.elements.get('useOpenAI').checked = true;
  await ui.run();
  assert.equal(ui.calls.length, 0);
  assert.match(ui.alerts[0], /API-Key/);
});

test('polling HTTP errors reset controls and do not offer a download', async () => {
  const ui = setup([
    { body: { job: { job_id: '123', status: 'queued', progress: 0 } } },
    { ok: false },
  ]);
  await ui.run();
  assert.match(ui.elements.get('status').textContent, /Job-Status/);
  assert.equal(ui.elements.get('download').children.length, 0);
  assert.equal(ui.elements.get('uploadBtn').disabled, false);
});

test('malformed upload response is reported', async () => {
  const ui = setup([{ body: { job_id: 'old-contract' } }]);
  await ui.run();
  assert.match(ui.elements.get('status').textContent, /Job-ID fehlt/);
  assert.equal(ui.elements.get('download').children.length, 0);
});

test('server error detail is shown without the JSON wrapper', async () => {
  const ui = setup([{ ok: false, text: '{"detail":"Unsupported target language."}' }]);
  await ui.run();
  assert.equal(ui.elements.get('status').textContent, 'Fehler: Serverfehler: Unsupported target language.');
  assert.equal(ui.elements.get('uploadBtn').disabled, false);
});
