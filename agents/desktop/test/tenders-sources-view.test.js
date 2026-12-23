'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { pathToFileURL } = require('node:url');
const path = require('node:path');

const source = path.join(__dirname, '../renderer/js/tenders.js');
const data = (code) => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = data(`
const walk = (n, out) => { for (const c of (n.children || []).flat()) if (c && typeof c === 'object') { out.push(c); walk(c, out); } return out; };
export const icon = () => null;
export const h = (tag, attrs = {}, ...children) => ({ tag, attrs, children, dataset: {}, style: {}, listeners: {},
  disabled: false, checked: false, value: '', selectedOptions: [],
  addEventListener(type, fn) { this.listeners[type] = fn; },
  append(...nodes) { this.children.push(...nodes); }, replaceChildren(...nodes) { this.children = nodes; },
  querySelectorAll(sel) { return walk(this, []).filter((n) => n.tag === 'input' && (sel !== 'input[data-source]' || n.dataset.source)); },
  querySelector() { return { textContent: '' }; }, remove() {}, before() {}, focus() {} });`);

function setup() {
  const store = new Map();
  globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, String(v)), removeItem: (k) => store.delete(k) };
  globalThis.document = { getElementById: () => null };
  const all = [{ id: 'icetrade', label: 'icetrade.by' }, { id: 'goszakupki', label: 'goszakupki.by' }, { id: 'rts', label: 'rts-tender.ru' }];
  let picked = [];
  const calls = [];
  const list = () => all.map((s) => ({ ...s, on: !picked.length || picked.includes(s.id) }));
  globalThis.window = { sysai: { tenders: {
    keywords: async () => ({ keywords: ['щит'], text: 'щит' }), last: async () => null,
    sources: async () => list(), setSources: async (ids) => { calls.push(ids); picked = ids; return list(); },
    onProgress: () => {},
  } } };
  return { calls };
}

test('the panel lists every connected source and saves the choice; all ticked means all', async () => {
  const { calls } = setup();
  const { TendersView } = await import(data(readFileSync(source, 'utf8').replace('./dom.js', dom)
    .replace('./tenders-ai.mjs', pathToFileURL(path.join(path.dirname(source), 'tenders-ai.mjs')).href)));
  const view = new TendersView();
  await view.start();
  const boxes = view.srcPick.querySelectorAll('input[data-source]');
  assert.deepEqual(boxes.map((b) => b.dataset.source), ['icetrade', 'goszakupki', 'rts']);
  assert.ok(boxes.every((b) => b.checked));
  assert.equal(view.srcBox.children.length, 3);
  boxes[0].checked = false;
  await view.saveSources();
  assert.deepEqual(calls.at(-1), ['goszakupki', 'rts']);
  assert.equal(view.srcBox.children.length, 2);
  for (const b of view.srcPick.querySelectorAll('input[data-source]')) b.checked = true;
  await view.saveSources();
  assert.deepEqual(calls.at(-1), []);
});
