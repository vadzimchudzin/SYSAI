'use strict';
// «Импорт в 1С» одним нажатием: renderer/js/supply-1c.js поверх SupplyView.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {pathToFileURL} = require('node:url');
const path = require('node:path');

const dir = path.join(__dirname, '../renderer/js');
const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
// A tiny DOM: enough for h(), append, replaceWith and querySelectorAll('button').
const dom = data(`
class Node {
  constructor(tag, attrs = {}) { this.tag = tag; this.attrs = attrs; this.children = []; this.parent = null; this.dataset = {}; }
  get textContent() { return this.attrs.text ?? this.children.map(c => c.textContent).join(''); }
  append(...nodes) { for (const n of nodes.flat(Infinity)) if (n !== null && n !== undefined && n !== false) {
    const node = n instanceof Node ? n : new Node('#text', {text:String(n)}); node.parent = this; this.children.push(node); } }
  replaceWith(node) { const list = this.parent.children; node.parent = this.parent; list[list.indexOf(this)] = node; }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  querySelectorAll(sel) { const out = []; const walk = n => { for (const c of n.children) { if (c.tag === sel) out.push(c); walk(c); } }; walk(this); return out; }
  remove() {} click() {}
}
export const icon = () => null;
export const h = (tag, attrs, ...children) => { const n = new Node(tag, attrs || {}); n.append(...children); return n; };`);
const model = pathToFileURL(path.join(dir, 'supply-model.mjs')).href;
const supply = data(readFileSync(path.join(dir, 'supply.js'), 'utf8').replace('./dom.js', dom).replace('./supply-model.mjs', model));
const ext = import(data(readFileSync(path.join(dir, 'supply-1c.js'), 'utf8').replace("'./supply.js'", `'${supply}'`)
  .replace("'./dom.js'", `'${dom}'`).replace("'./supply-model.mjs'", `'${model}'`)));
const component = import(supply);

const id = 'a'.repeat(32);
const card = (opts = {}) => ({id, revision:3, review_status:'approved', approved_revision:3, exchange1c_ready:true,
  one_c:{configured:true, url:'https://1c.invalid/base'}, ...opts});
const link = 'https://1c.invalid/base/ru_RU/#e1cib/data/Document?ref=1';
const find = (node, pred) => !node ? undefined : pred(node) ? node : node.children?.map(c => find(c, pred)).find(Boolean);
const importButton = node => find(node, n => n.tag === 'button' && /btn-1c/.test(n.attrs.class || ''));

async function makeView(t, {response, sendError} = {}) {
  const prev = global.window;
  global.window = {addEventListener(){}, removeEventListener(){}, localStorage:{getItem(){}, setItem(){}}};
  t.after(() => { global.window = prev; });
  await ext;
  const {SupplyView} = await component;
  const opened = [], sent = [];
  const view = new SupplyView({api:{sendOneC: async (...args) => {
    sent.push(args);
    if (sendError) throw new Error(sendError);
    return response ?? {...card(), exchange_1c:{status:'created', document:{number:'00-000042', link}}};
  }}});
  // In the window this is window.sysai.shell.external.
  view.openExternal = async url => { opened.push(url); };
  view.render = () => {};
  view.validate = async () => {};
  view.open = section => { view.selected = section; };
  view.scope = 'account-a/department-1';
  view.card = card();
  return {view, opened, sent};
}

test('approved card: one click sends to 1C and opens the created document', async t => {
  const {view, opened, sent} = await makeView(t);
  const button = view.nextAction();
  assert.equal(find(button, n => n.tag === 'img').attrs.src, 'img/logo-1c.svg');
  assert.equal(button.textContent, 'Импорт в 1С');
  assert.ok(!button.attrs.disabled);
  await button.attrs.onclick();
  assert.deepEqual(sent, [[id, 3, view.scope]]);
  assert.deepEqual(opened, [link]);
  assert.match(view.message, /документ № 00-000042.*Документ открыт в 1С/);
});

test('export section replaces the old send button and offers to reopen the document', async t => {
  const {view, opened} = await makeView(t);
  view.card = card({exchange_1c:{status:'created', document:{number:'7', link}}});
  const controls = view.exportControls();
  assert.equal(find(controls, n => n.tag === 'button' && /^Отправить в 1С/.test(n.textContent)), undefined);
  assert.equal(importButton(controls).textContent, 'Импорт в 1С повторно');
  await find(controls, n => n.tag === 'button' && n.textContent === 'Открыть в 1С').attrs.onclick();
  assert.deepEqual(opened, [link]);
  view.selected = 'issues';
  assert.ok(importButton(view.review()));
});

test('blocked import explains why and never opens unsafe or missing links', async t => {
  const {view, opened, sent} = await makeView(t, {response:{...card(), exchange_1c:{status:'created', document:{number:'8', link:'javascript:alert(1)'}}}});
  view.card = card({one_c:{configured:false}});
  assert.match(importButton(view.exportControls()).attrs.title, /адрес и токен 1С/);
  assert.equal(view.nextAction().attrs.text, 'Перейти к выгрузке');
  view.card = card({exchange1c_ready:false});
  assert.ok(importButton(view.exportControls()).attrs.disabled);
  view.card = card();
  view.dirty = true;
  assert.ok(importButton(view.exportControls()).attrs.disabled);
  await view.importOneC();
  assert.equal(sent.length, 0);
  view.dirty = false;
  await view.nextAction().attrs.onclick();
  assert.equal(sent.length, 1);
  assert.deepEqual(opened, []);
  assert.match(view.message, /не вернула ссылку/);
});

test('1C error is shown and nothing is opened', async t => {
  const {view, opened} = await makeView(t, {sendError:'Приём накладных в 1С не включён'});
  await view.nextAction().attrs.onclick();
  assert.deepEqual(opened, []);
  assert.equal(view.message, 'Приём накладных в 1С не включён');
});
