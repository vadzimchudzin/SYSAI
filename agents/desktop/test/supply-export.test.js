'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {pathToFileURL} = require('node:url');
const path = require('node:path');
const {createClient} = require('../lib/supply-ipc');

const source = path.join(__dirname, '../renderer/js/supply.js');
const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = data(`export const icon = () => null;
export const h = (tag, attrs, ...children) => ({tag, attrs, children, dataset:{},
  click() { globalThis.downloads.push(this.attrs.download); }, remove() {},
  replaceChildren(...nodes) {this.children = nodes;}});`);
const component = import(data(readFileSync(source, 'utf8').replace('./dom.js', dom)
  .replace('./supply-model.mjs', pathToFileURL(path.join(path.dirname(source), 'supply-model.mjs')).href)));
const id = 'a'.repeat(32);
const exchangeMime = 'application/json';
const xlsxMime = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
const makeCard = (opts = {}) => ({id, revision: 3, review_status: 'approved', approved_revision: 3,
  exchange1c_ready: true, ...opts});

async function fixture(t) {
  const saved = new Map();
  const prev = {window:global.window, document:global.document, downloads:global.downloads};
  Object.assign(global, {window:{localStorage:{getItem:key => saved.get(key), setItem:(key, value) => saved.set(key, value)}},
    document:{body:{append(){}}}, downloads:[]});
  t.after(() => Object.assign(global, prev));
  const calls = [];
  const {SupplyView} = await component;
  function makeView() {
    const view = new SupplyView({api:{export: async (...args) => {
      calls.push(args);
      return {mime:args[2] === 'xlsx' ? xlsxMime : exchangeMime, base64:'e30='};
    }}});
    view.render = () => {};
    view.open = section => { view.selected = section; };
    view.scope = 'verified-account-a/department-1';
    view.card = makeCard();
    return view;
  }
  return {makeView, calls, saved};
}

test('selecting the format persists without downloading; the next invoice exports in one click', async t => {
  const {makeView, calls} = await fixture(t);
  const first = makeView();
  assert.equal(first.exportFormat(), null);
  first.exportAction().attrs.onclick();
  assert.equal(first.selected, 'export');
  const [,, chooser] = first.exportControls().children;
  chooser.children[0].children[1].attrs.onchange({target:{value:'xlsx'}});
  assert.equal(calls.length, 0);
  const reopened = makeView();
  reopened.card = makeCard({id:'b'.repeat(32)});
  assert.equal(reopened.exportFormat(), 'xlsx');
  assert.match(reopened.exportAction().attrs.text, /Excel/);
  await reopened.exportAction().attrs.onclick();
  assert.deepEqual(calls, [[reopened.card.id, 3, 'xlsx', reopened.scope]]);
  assert.deepEqual(downloads, [`invoice-${reopened.card.id}-generic.xlsx`]);
  reopened.scope = 'verified-account-b/department-1';
  assert.equal(reopened.exportFormat(), null);
  reopened.scope = 'verified-account-a/department-2';
  assert.equal(reopened.exportFormat(), null);
  reopened.scope = null;
  reopened.chooseExportFormat('csv');
  assert.equal(reopened.exportFormat(), null);
  assert.equal(makeView().exportFormat(), 'xlsx');
});

test('dirty, unapproved, and catalog-incomplete drafts cannot export in saved format', async t => {
  const {makeView, calls} = await fixture(t);
  const view = makeView();
  view.chooseExportFormat('exchange1c');
  view.dirty = true;
  await view.downloadExport('exchange1c');
  view.dirty = false;
  view.card = makeCard({approved_revision:2});
  await view.downloadExport('exchange1c');
  view.card = makeCard({exchange1c_ready:false});
  assert.match(JSON.stringify(view.exportControls()), /подтвердите код каталога/);
  await view.downloadExport('exchange1c');
  assert.deepEqual(calls, []);
  assert.equal(view.exportFormat(), 'exchange1c');
  view.card = makeCard();
  await view.exportAction().attrs.onclick();
  assert.equal(calls.length, 1);
  assert.match(view.message, /Данные в 1С не передавались/);
  assert.deepEqual(downloads, [`invoice-${id}-r3-exchange1c.json`]);
});

test('scope switch rejects stale chooser and suppresses the pending old download', async t => {
  const {makeView} = await fixture(t);
  const view = makeView();
  const scope = view.scope;
  view.chooseExportFormat('csv');
  let finish;
  view.api.export = () => new Promise(resolve => { finish = resolve; });
  const pending = view.exportAction().attrs.onclick();
  view.scope = 'another-registration';
  finish({mime:'text/csv', base64:'e30='});
  await pending;
  view.chooseExportFormat('xlsx', scope);
  assert.deepEqual(downloads, []);
  assert.equal(view.exportFormat(), null);
  assert.equal(makeView().exportFormat(), 'csv');
});

test('IPC binds export to current registration, verifies XLSX MIME and gives a useful rejection', async () => {
  let resultMime = xlsxMime;
  let responseCode = 200;
  let calls = 0;
  const service = {resolve: async () => ({base:'https://mock.invalid', token:'private', consentScope:'current', current:()=>true})};
  const client = createClient(service, async url => {
    calls++;
    assert.equal(url, `https://mock.invalid/api/invoices/${id}/export?revision=3&format=xlsx`);
    return new Response('file', {status:responseCode, headers:{'Content-Type':resultMime}});
  });
  await assert.rejects(client.export(id, 3, 'xlsx', 'stale'), /изменились/);
  assert.equal(calls, 0);
  assert.deepEqual(await client.export(id, 3, 'xlsx', 'current'), {mime:xlsxMime, base64:'ZmlsZQ=='});
  resultMime = exchangeMime;
  await assert.rejects(client.export(id, 3, 'xlsx', 'current'), /Неожиданный формат/);
  responseCode = 422;
  await assert.rejects(client.export(id, 3, 'xlsx', 'current'), /Попробуйте CSV/);
});

const resultRow = (n, review_status = 'approved') => ({id:n.toString(16).padStart(32,'0'),
  number:`SYNTH-${n}`, supplier:'Безопасные тестовые данные', total:'1', currency:'BYN', review_status});
const findNode = (node, predicate) => Array.isArray(node) ? node.map(it => findNode(it, predicate)).find(Boolean) :
  node && typeof node === 'object' ? predicate(node) ? node : findNode(node.children, predicate) : undefined;

test('rendered results toolbar reuses saved format and starts one ZIP for six visible approved invoices', async t => {
  const {makeView} = await fixture(t);
  const setup = makeView();
  setup.chooseExportFormat('xlsx');
  const view = makeView();
  view.status = 'connected';
  view.resultLimit = 7;
  const ready = Array.from({length:6}, (_, i) => resultRow(i + 1));
  const notReviewed = resultRow(7, 'needs_review');
  const hidden = resultRow(8);
  view.invoices = [...ready, notReviewed, hidden];
  let requests = 0;
  view.api.exportBatch = async (ids, format, scope) => {
    requests++;
    assert.deepEqual(ids, ready.map(row => row.id));
    assert.equal(format, 'xlsx');
    assert.equal(scope, view.scope);
    return {mime:'application/zip', base64:'UEsDBA==', exported:ready.map((row, i) => ({id:row.id,revision:i+2})), skipped:[]};
  };
  view.renderPanel();
  const getButton = () => findNode(view.panel, node => node.tag === 'button' && /Экспорт ZIP: Excel/.test(node.attrs?.text));
  const button = getButton();
  assert.ok(button && !button.attrs.disabled);
  await button.attrs.onclick();
  assert.equal(requests, 1);
  assert.deepEqual(downloads, ['invoices-xlsx.zip']);
  assert.equal(view.exported.size, 6);
  assert.equal(view.exported.has(hidden.id), false);
  assert.match(view.message, /Документов: 6. Пропущено: 1/);
  view.renderPanel();
  assert.match(JSON.stringify(view.panel), /SYNTH-7 — Нужно сверить и подтвердить/);
});

test('batch blocks dirty local card and explains invalid 1C documents without an empty ZIP', async t => {
  const {makeView} = await fixture(t);
  const view = makeView();
  view.chooseExportFormat('exchange1c');
  const untouched = resultRow(1);
  const dirty = resultRow(2);
  view.invoices = [dirty, untouched];
  view.card = makeCard({id:dirty.id});
  view.dirty = true;
  view.api.exportBatch = async ids => {
    assert.deepEqual(ids, [untouched.id]);
    return {mime:'application/zip', base64:null, exported:[], skipped:[{id:untouched.id, reason:'exchange_requirements'}]};
  };
  await view.downloadBatchExport(view.invoices);
  assert.deepEqual(downloads, []);
  assert.equal(view.exported.size, 0);
  assert.match(view.message, /Ни одна накладная.*Пропущено: 2/);
  const panel = JSON.stringify(view.batchExportControls(view.invoices));
  assert.match(panel, /SYNTH-2 — Есть несохранённые исправления/);
  assert.match(panel, /SYNTH-1 — Проверьте и подтвердите коды каталога/);
  assert.match(panel, /Данные в 1С не отправляются/);
});

test('IPC allowlists the batch ZIP endpoint and validates the scope and response membership', async () => {
  const ok = resultRow(1).id, missing = resultRow(2).id;
  const service = {resolve:async () => ({base:'https://mock.invalid', token:'private', consentScope:'current', current:()=>true})};
  let response = {archive_base64:'UEsDBA==',exported:[{id:ok,revision:2}],skipped:[{id:missing,reason:'needs_review'}]};
  let calls = 0;
  const client = createClient(service, async (url, options) => {
    calls++;
    assert.equal(url, 'https://mock.invalid/api/invoices/exports');
    assert.equal(options.method, 'POST');
    assert.equal(options.headers.Authorization,'Bearer private');
    assert.deepEqual(JSON.parse(options.body), {document_ids:[ok,missing],format:'xlsx'});
    return Response.json(response);
  });
  assert.throws(() => client.exportBatch(['../x'], 'xlsx', 'current'), /идентификатор/);
  assert.throws(() => client.exportBatch([ok,ok], 'xlsx', 'current'), /разных накладных/);
  assert.throws(() => client.exportBatch([ok], 'json', 'current'), /формат/);
  await assert.rejects(client.exportBatch([ok,missing], 'xlsx','stale'), /изменились/);
  assert.equal(calls, 0);
  assert.deepEqual(await client.exportBatch([ok,missing], 'xlsx', 'current'), {
    mime:'application/zip',base64:response.archive_base64,exported:response.exported,skipped:response.skipped});
  response = {...response, skipped:[{id:ok,reason:'needs_review'}]};
  await assert.rejects(client.exportBatch([ok,missing], 'xlsx', 'current'), /неполный результат/);
});
