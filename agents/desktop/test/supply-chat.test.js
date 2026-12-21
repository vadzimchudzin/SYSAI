'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {pathToFileURL} = require('node:url');
const path = require('node:path');
const renderer = path.join(__dirname, '../renderer/js');
const model = import('../renderer/js/supply-chat.mjs');
const data = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const dom = data(`export const icon = () => null;
export const h = (tag, attrs, ...children) => ({tag, attrs, children, append(...nodes) {this.children.push(...nodes);},
  replaceChildren(...nodes) {this.children = nodes;}, querySelector() { return null; }, querySelectorAll() { return []; }});`);
const component = import(data(readFileSync(path.join(renderer, 'supply.js'), 'utf8').replace('./dom.js', dom)
  .replace('./supply-model.mjs', pathToFileURL(path.join(renderer, 'supply-model.mjs')).href)));
const batchId = 'a'.repeat(32);
const firstDoc = 'b'.repeat(32);
const secondDoc = 'c'.repeat(32);
const files = ['/tmp/page A.jpg', '/tmp/page B.PNG'];
const uploaded = {batch_id:batchId, status:'uploaded', pages:[{index:0}, {index:1}], groups:[]};

function fixture(t, overrides = {}) {
  const before = global.window;
  const storage = new Map();
  const consent = {allow:true, calls:[]};
  global.window = { localStorage:{getItem:key => storage.get(key), setItem:(key,value) => storage.set(key,value)},
    confirm: text => { consent.calls.push(text); return consent.allow; }, addEventListener() {}, removeEventListener() {} };
  t.after(() => { global.window = before; });
  const calls = [];
  const api = {status:async () => ({configured:true}), readiness:async () => ({available:true, consentScope:'supply-a', catalog_loaded:true, ocr_enabled:true, ocr_mode:'openrouter'}),
    batchUpload:async () => { throw new Error('chat reused the separate photo form'); },
    list:async () => ({invoices:[]}), batchList:async () => ({batches:[]}),
    batchUploadPaths:async (...args) => { calls.push(['upload', ...args]); return uploaded; },
    batchRecognize:async (...args) => { calls.push(['recognize', ...args]); return {...uploaded, status:'running'}; },
    ...overrides};
  return {api, calls, consent};
}

function nodes(root) {
  if (!root || typeof root !== 'object') return [];
  if (Array.isArray(root)) return root.flatMap(nodes);
  return [root, ...nodes(root.children)];
}

const byLabel = (root, label) => nodes(root).find(node => (node.attrs?.['aria-label'] || node.attrs?.text) === label);

test('invoice routing requires Supply, an attachment and an explicit processing request', async () => {
  const {invoiceRequest, invoicePhotoSelection, NEW_INVOICE, batchPromptContext} = await model;
  for (const text of [NEW_INVOICE, 'Распознай', 'Обработай эти фото', 'Пожалуйста, оформи ТТН по этим фото', 'Создай две накладные', 'Create an invoice from these scans']) {
    assert.equal(invoiceRequest('supply', text, files), true, text);
    assert.equal(invoiceRequest('plc', text, files), false, text);
    assert.equal(invoiceRequest('supply', text, []), false, text);
  }
  for (const text of ['Что на этом фото?', 'Найди номер накладной', 'Как создать накладную по фото?']) {
    assert.equal(invoiceRequest('supply', text, files), false, text);
  }
  assert.equal(invoicePhotoSelection(files), true);
  assert.equal(invoicePhotoSelection([...files, 'manual.pdf']), false);
  assert.equal(invoicePhotoSelection(Array(21).fill(files[0])), false);
  assert.match(batchPromptContext(batchId), /batch_read.*draft_read.*catalog_status.*draft_catalog_match/);
  assert.match(batchPromptContext(batchId), /не спрашивай у пользователя ID документа, номер строки/);
  assert.equal(batchPromptContext('/tmp/private'), '');
});

test('agent continuation only qualifies for this scoped terminal batch and never dispatches twice', async () => {
  const {invoiceTurnReady, makeInvoiceJob} = await model;
  const job = {...makeInvoiceJob(files, 'chat:test'), id:batchId, scope:'supply-a', instruction:'Создай накладную и исправь массу'};
  for (const status of ['uploaded', 'running', 'needs_confirmation']) {
    assert.equal(invoiceTurnReady(job, {...uploaded, status}, job.scope), false);
  }
  for (const status of ['completed', 'partial', 'failed']) {
    assert.equal(invoiceTurnReady(job, {...uploaded, status}, job.scope), true);
  }
  const done = {...uploaded,status:'completed'};
  assert.equal(invoiceTurnReady(job, done, 'other'), false);
  assert.equal(invoiceTurnReady(job, {...done,batch_id:firstDoc}, job.scope), false);
  for (const turn of ['sending','sent','error']) assert.equal(invoiceTurnReady({...job, turn}, done, job.scope), false);
});

test('chat saves ordered originals first, uses scoped consent, and then polls grouping and completed cards', async t => {
  const {api, calls, consent} = fixture(t, {batchGet: async (id, scope) => {
    assert.equal(id, batchId); assert.equal(scope, 'supply-a');
    return {...uploaded, status:'completed', groups:[{invoice_id:firstDoc, status:'completed', identity:{document_number:'123'}}]};
  }});
  const {SupplyView} = await component;
  const {makeInvoiceJob, saveChatInvoice} = await model;
  const view = new SupplyView({api});
  t.after(() => clearTimeout(view.batchTimer));
  const phases = [];
  const job = makeInvoiceJob(files, 'chat:stable-key');
  await saveChatInvoice(view, job, () => phases.push(job.phase));
  assert.deepEqual(calls, [['upload', files, 'supply-a', 'chat:stable-key'], ['recognize', batchId, true, 'supply-a']]);
  assert.equal(consent.calls.length, 1);
  assert.equal(job.id, batchId);
  assert.equal(job.paths, null);
  assert.deepEqual([...new Set(phases)], ['connecting','uploading','saved','starting']);
  assert.match(JSON.stringify(view.panel), /Группируем страницы/);
  await view.pollBatches();
  assert.match(JSON.stringify(view.panel), /К проверке/);
  assert.ok(byLabel(view.panel, 'Накладная № 123'));
});

test('consent cancellation preserves a saved upload and retry recognizes it without uploading twice', async t => {
  const {api, calls, consent} = fixture(t);
  const {SupplyView} = await component;
  const {makeInvoiceJob, saveChatInvoice} = await model;
  const view = new SupplyView({api});
  t.after(() => clearTimeout(view.batchTimer));
  const job = makeInvoiceJob(files, 'chat:cancelled-consent');
  consent.allow = false;
  await saveChatInvoice(view, job, () => {});
  assert.match(job.detail, /отменили отправку/);
  assert.equal(view.durable.get(batchId).status, 'uploaded');
  assert.equal(calls.length, 1);
  assert.match(await view.actOnBatch(batchId), /нужно|разрешите/);
  assert.equal(calls.length, 1);
  consent.allow = true;
  await view.actOnBatch(batchId);
  assert.deepEqual(calls.map(call => call[0]), ['upload', 'recognize']);
  assert.equal(view.externalConsent('supply-a'), true);
  assert.equal(consent.calls.length, 3);
  consent.allow = false;
  assert.equal(view.externalConsent('supply-b'), false);
});

test('lost upload response retries with the same key/order, and cancellation never starts a second upload', async t => {
  const {api} = fixture(t);
  const calls = [];
  api.batchUploadPaths = async (...args) => {
    calls.push(args);
    if (calls.length !== 2) throw new Error('private backend body');
    return {...uploaded, status:'completed'};
  };
  const {SupplyView} = await component;
  const {makeInvoiceJob, saveChatInvoice, cancelChatInvoice} = await model;
  const view = new SupplyView({api});
  const job = makeInvoiceJob(files, 'chat:retry-stable');
  await saveChatInvoice(view, job, () => {});
  assert.equal(job.phase, 'upload_error');
  assert.doesNotMatch(job.detail, /private backend body/);
  await saveChatInvoice(view, job, () => {});
  assert.deepEqual(calls[0], calls[1]);
  assert.equal(job.id, batchId);
  const cancelled = makeInvoiceJob(files, 'chat:user-cancelled');
  await saveChatInvoice(view, cancelled, () => {});
  assert.equal(cancelChatInvoice(cancelled), true);
  await saveChatInvoice(view, cancelled, () => {});
  assert.deepEqual(calls.map(parts => parts[2]), ['chat:retry-stable','chat:retry-stable','chat:user-cancelled']);
  assert.equal(cancelled.phase, 'cancelled');
});

test('failed partial extraction remains openable, is not counted ready, and cannot retry over unsaved edits', async t => {
  const {api, calls} = fixture(t);
  const {SupplyView, incompleteExtractionWarning} = await component;
  const view = new SupplyView({api});
  await view.refresh();
  view.keepBatch({...uploaded, status:'partial', error:'extraction_incomplete', groups:[
    {invoice_id:firstDoc, status:'failed', error:'extraction_incomplete'}, {invoice_id:secondDoc, status:'completed'},
  ]});
  view.renderPanel();
  assert.ok(byLabel(view.panel, incompleteExtractionWarning));
  assert.ok(byLabel(view.panel, 'Карточек готово: 1 из 2'));
  assert.equal(view.pending(firstDoc), false);
  let open;
  view.selectInvoice = id => { open = id; };
  const row = nodes(view.panel).find(node => node.attrs?.dataset?.invoiceId === firstDoc);
  assert.ok(byLabel(row, 'Неполный черновик'));
  byLabel(row, 'Накладная без номера').attrs.onclick();
  assert.equal(open, firstDoc);
  view.card = {id:firstDoc};
  view.dirty = true;
  view.renderPanel();
  assert.equal(byLabel(view.panel, 'Повторить обработку').attrs.disabled, true);
  assert.match(await view.actOnBatch(batchId), /Сохраните правки/);
  assert.deepEqual(calls, []);
});

const appSource = readFileSync(path.join(renderer, 'app.js'), 'utf8');
const readinessQueue = import(data(appSource.slice(appSource.indexOf('function chatInvoiceQueue('),
  appSource.indexOf('const chatInvoiceUploads =')) + '\nexport {chatInvoiceQueue};'));
const flushQueue = () => new Promise(resolve => setImmediate(resolve));

test('chat sends queued during startup automatically drain once in order', async t => {
  const {chatInvoiceQueue} = await readinessQueue;
  const {makeInvoiceJob, saveChatInvoice} = await model;
  const {SupplyView} = await component;
  let finishReady;
  const ready = new Promise(resolve => { finishReady = resolve; });
  const {api, calls} = fixture(t, {readiness: () => ready});
  const view = new SupplyView({api});
  const jobs = [makeInvoiceJob(files, 'chat:first'), makeInvoiceJob(files, 'chat:second')];
  const queue = chatInvoiceQueue(() => true, saveChatInvoice);
  view.onBatchViewChange = queue.wake;
  const opening = view.refresh();
  for (const job of jobs) queue.enqueue(view, 'chat', job, () => {});
  queue.enqueue(view, 'chat', jobs[0], () => {});
  await flushQueue();
  assert.deepEqual(calls, []);
  assert.deepEqual(jobs.map(job => job.phase), ['connecting', 'connecting']);
  finishReady({available:true, consentScope:'supply-a', catalog_loaded:true, ocr_enabled:true, ocr_mode:'openrouter'});
  await opening;
  await flushQueue();
  assert.deepEqual(calls.filter(call => call[0] === 'upload'), jobs.map(job => ['upload', files, 'supply-a', job.uploadKey]));
  queue.wake();
  await flushQueue();
  assert.equal(calls.filter(call => call[0] === 'upload').length, 2);
});

test('chat readiness failure keeps instruction, files and retry key; stale scope is not sent', async () => {
  const {chatInvoiceQueue} = await readinessQueue;
  const {makeInvoiceJob} = await model;
  const saves = [];
  const queue = chatInvoiceQueue(() => true, async (_view, job) => saves.push(job.uploadKey));
  const view = {busy:false, status:'unknown', scope:null, refresh:async () => { throw new Error('not ready'); }};
  const job = {...makeInvoiceJob(files, 'chat:retry'), instruction:'Распознай накладные'};
  queue.enqueue(view, 'chat', job, () => {});
  await flushQueue();
  assert.equal(job.phase, 'upload_error');
  assert.deepEqual(job.paths, files);
  assert.equal(job.instruction, 'Распознай накладные');
  view.status = 'connected'; view.scope = 'supply-a';
  queue.wake(); await flushQueue();
  assert.deepEqual(saves, []); // actual failure needs a deliberate retry
  queue.enqueue(view, 'chat', job, () => {}); await flushQueue();
  assert.deepEqual(saves, ['chat:retry']);
  const stale = makeInvoiceJob(files, 'chat:old-scope');
  view.busy = true;
  queue.enqueue(view, 'chat', stale, () => {}); await flushQueue();
  view.busy = false; view.scope = 'supply-b';
  queue.wake(); await flushQueue();
  assert.equal(stale.phase, 'cancelled');
  assert.deepEqual(saves, ['chat:retry']);
});
