'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {createClient, registerSupplyHandlers} = require('../lib/supply-ipc');
const model = import('../renderer/js/supply-model.mjs');
const id = 'a'.repeat(32);
const base = 'https://invoice.example';
const service = {configured: () => true, resolve: async () => ({base, token: 'fixture-token', current: () => true})};
const json = (value, status = 200) => new Response(JSON.stringify(value), {status, headers: {'Content-Type': 'application/json'}});

test('Supply uses its own document stages and cards', async () => {
  const {STAGES, CARDS, stageStates} = await model;
  assert.deepEqual(STAGES.map(x => x[0]), ['document','recognition','catalog','review','export']);
  assert.deepEqual(Object.keys(CARDS), ['original','header','items','issues']);
  assert.equal(stageStates(null)[4], 'Недоступен');
  const doc = {revision: 2, approved_revision: 2, review_status: 'approved', ocr_status: 'unavailable', catalog_configured: true};
  const draft = {items: [{name: 'fixture', material_status: 'confirmed', material_id: 'M1'}, {name: 'fixture 2'}]};
  assert.deepEqual(stageStates(doc,draft,null,false), ['Загружен','Распознавание не настроено','Выбрано 1 из 2','Подтверждено','Доступен для этой версии']);
  assert.equal(stageStates(doc,draft,null,true)[4], 'Нужно подтверждение');
  assert.equal(stageStates({...doc, revision:3},draft,null,false)[4], 'Нужно подтверждение');
});

test('up to four catalog options and no automatic selection; question context has no document contents', async () => {
  const {canChoose, catalogQuery, clearMatch, candidateList, questionContext} = await model;
  const options = ['1','2','3','4','5'].map(code => ({code, name: `fixture ${code}`}));
  assert.deepEqual(candidateList({candidates: options}), options.slice(0, 4));
  assert.deepEqual(candidateList({candidates: []}), []);
  assert.equal(canChoose({code:'M1', code_status:'conflicting_code'}), false);
  assert.equal(canChoose(options[0]), true);
  const row = {name:'Private invoice text', material_id:'1', material_status:'confirmed'};
  assert.equal(catalogQuery(row), row.name);
  clearMatch(row);
  assert.deepEqual(row, {name:'Private invoice text'});
  const context = questionContext(id, 'items', 0);
  assert.match(context, /Снабжение.*Позиции, позиция 1/);
  assert.match(context, new RegExp(id));
  assert.match(context, /не спрашивай у пользователя ID документа, номер строки/);
  assert.doesNotMatch(context, /Private invoice text/);
  assert.doesNotMatch(questionContext('private text','__proto__'), /private text/);
});

test('unconfigured IPC does not contact a host; origin and token stay out of status', async () => {
  const fail = () => { assert.fail('Unexpected network call'); };
  const client = createClient({configured: () => false, resolve: async () => { throw new Error('Снабжение недоступно.'); }}, fail);
  assert.deepEqual(client.status(), {configured:false});
  await assert.rejects(client.list(), /недоступно/);
  assert.deepEqual(createClient(service, fail).status(), {configured:true});
});

test('adapter uses only narrow standalone invoice routes and preserves revision and consent', async () => {
  const calls = [];
  const client = createClient(service, async (url, options) => { calls.push({url:new URL(url),...options}); return json({}); });
  const draft = {number:'FIXTURE-1', items:[]};
  await client.list();
  await client.upload('image/png', new Uint8Array([1,2,3]));
  await client.card(id);
  await client.recognize(id, false);
  await client.recognize(id, true);
  await client.catalog('уплотнение & переходник');
  await client.save(id, 2, draft);
  await client.validate(id);
  await client.approve(id, 3, true);
  await client.export(id, 3, 'json');
  assert.deepEqual(calls.map(x => [x.method,x.url.pathname]), [
    ['GET','/api/invoices'], ['POST','/api/invoices'], ['GET',`/api/invoices/${id}`],
    ['POST',`/api/invoices/${id}/recognize`], ['POST',`/api/invoices/${id}/recognize`], ['GET','/api/catalog'],
    ['PUT',`/api/invoices/${id}`], ['GET',`/api/invoices/${id}/validate`], ['POST',`/api/invoices/${id}/approve`], ['GET',`/api/invoices/${id}/export`]
  ]);
  assert.ok(calls.every(x => x.url.origin === 'https://invoice.example' && x.headers.Authorization === 'Bearer fixture-token' && x.redirect === 'error'));
  assert.equal(calls[1].headers['Content-Type'],'image/png');
  assert.deepEqual([...calls[1].body],[1,2,3]);
  assert.deepEqual(JSON.parse(calls[3].body), {recognize:true});
  assert.deepEqual(JSON.parse(calls[4].body), {recognize:true,allow_external:true});
  assert.equal(calls[5].url.searchParams.get('query'), 'уплотнение & переходник');
  assert.deepEqual(JSON.parse(calls[6].body),{revision:2,draft});
  assert.deepEqual(JSON.parse(calls[8].body),{revision:3,confirmed:true});
  assert.equal(calls[9].url.search, '?revision=3&format=json');
  assert.throws(() => client.card('../private'));
  assert.throws(() => client.approve(id, 3, false));
  assert.throws(() => client.export(id, 0, 'csv'));
  assert.throws(() => client.upload('image/svg+xml', new Uint8Array([1])));
  assert.throws(() => client.catalog('x'.repeat(301)));
  assert.equal(calls.length, 10);
});

test('1C connector calls use confirmed revision, scope and strict metadata checks', async () => {
  const calls = [];
  const scoped = {configured: () => true, resolve: async () => ({base, token: 'fixture-token', current: () => true, consentScope: 'scope-1'})};
  const client = createClient(scoped, async (url, options) => {
    calls.push({url:new URL(url), ...options});
    if (url.endsWith('/send-1c')) return json({revision: 4, exchange_1c: {status: 'created', exchange_id: 'e1'}});
    return json({status: 'ok', items: 12, summary: {records: 12}});
  });
  const sent = await client.sendOneC(id, 4, 'scope-1');
  assert.equal(sent.exchange_1c.status, 'created');
  const synced = await client.syncCatalogOneC();
  assert.equal(synced.items, 12);
  assert.deepEqual(calls.map(x => [x.method, x.url.pathname]), [
    ['POST', `/api/invoices/${id}/send-1c`], ['POST', '/api/catalog/1c']
  ]);
  assert.deepEqual(JSON.parse(calls[0].body), {revision: 4});
  assert.throws(() => client.sendOneC(id, 4, ''));
  assert.throws(() => client.sendOneC(id, 0, 'scope-1'));
  const badSend = createClient(scoped, async () => json({revision: 4}));
  await assert.rejects(badSend.sendOneC(id, 4, 'scope-1'), /не подтвердил отправку/);
  const badSync = createClient(scoped, async () => json({items: 'x'}));
  await assert.rejects(badSync.syncCatalogOneC(), /не подтвердил загрузку/);
});

test('preparation exposes no generic request and redacts service error bodies', async () => {
  const handlers = new Map();
  registerSupplyHandlers((key, fn) => handlers.set(key, fn), {service, fetcher: async () => json({detail:'internal secret'},409)});
  assert.deepEqual([...handlers.keys()], ['batchList','batchGet','batchUpload','batchUploadPaths','batchRecognize','batchConfirm','batchOriginal','status','readiness','list','card','original','upload','uploadMany','recognize','catalog','save','validate','approve','exportBatch','export','sendOneC','syncCatalogOneC','importCatalog'].map(x => `supply:${x}`));
  await assert.rejects(handlers.get('supply:card')(id), error => /Карточка изменилась/.test(error.message) && !/secret/.test(error.message));
  const odd = createClient(service, async () => new Response('<svg/>', {headers:{'Content-Type':'image/svg+xml'}}));
  await assert.rejects(odd.original(id), /Неожиданный формат/);
  const jpeg = createClient(service, async () => new Response(Uint8Array.from([1,2,3]), {headers:{'Content-Type':'image/jpeg'}}));
  assert.deepEqual(await jpeg.original(id), {mime:'image/jpeg',base64:'AQID'});
});

test('supply queues distinguish pending review, export-ready, and this-window exports', async () => {
  const {QUEUES, queueInvoices} = await model;
  const cards = [{id:'pending',review_status:'needs_review'}, {id:'ready',review_status:'approved'}, {id:'done',review_status:'approved'}];
  const exported = new Map([['done',2]]);
  assert.deepEqual(Object.keys(QUEUES), ['all','review','ready','exported','catalog']);
  assert.deepEqual(queueInvoices(cards,'all',exported),cards);
  assert.deepEqual(queueInvoices(cards,'review',exported),[cards[0]]);
  assert.deepEqual(queueInvoices(cards,'ready',exported),[cards[1]]);
  assert.deepEqual(queueInvoices(cards,'exported',exported),[cards[2]]);
  assert.deepEqual(queueInvoices(cards,'catalog',exported),[]);
});

test('material IDs with missing or pending status do not count as selected', async () => {
  const {selectedMaterial, stageStates} = await model;
  const pending = {material_id:'NOT-IN-CATALOG',material_status:'needs_confirmation'};
  assert.equal(selectedMaterial(pending),'');
  assert.equal(selectedMaterial({material_id:'NOT-IN-CATALOG'}),'');
  assert.equal(selectedMaterial({material_id:' ',material_status:'confirmed'}),'');
  assert.equal(selectedMaterial({material_id:'P-001',material_status:'confirmed'}),'P-001');
  assert.equal(stageStates({catalog_configured:true}, {items:[pending, {material_id:'P-001',material_status:'confirmed'}]})[2], 'Выбрано 1 из 2');
});

test('saved desktop selection requires matching raw and current validated confirmed code', async () => {
  const {validatedMaterial} = await model;
  const row = {material_id:'P-001',material_status:'confirmed',confirmed_material:'unrelated'};
  assert.equal(validatedMaterial(row,row),'P-001');
  assert.equal(validatedMaterial(row,undefined),'');
  assert.equal(validatedMaterial(row,{...row,material_id:null}),'');
  assert.equal(validatedMaterial(row,{...row,material_id:'P-002'}),'');
  assert.equal(validatedMaterial(row,{...row,material_status:'needs_confirmation'}),'');
  assert.equal(validatedMaterial({...row, material_status:undefined},row),'');
});

test('1C processing package is an allowlisted JSON download scoped to a saved revision', async () => {
  const calls = [];
  const bundle = {format:'sysai.invoice.exchange'};
  const client = createClient(service, async (url, options) => {
    calls.push({url:new URL(url),method:options.method});
    return json(bundle);
  });
  const file = await client.export(id, 7, 'exchange1c');
  assert.equal(file.mime, 'application/json');
  assert.deepEqual(JSON.parse(Buffer.from(file.base64,'base64').toString('utf8')),bundle);
  assert.equal(calls[0].method,'GET');
  assert.equal(calls[0].url.pathname,`/api/invoices/${id}/export`);
  assert.equal(calls[0].url.search,'?revision=7&format=exchange1c');
  assert.throws(() => client.export(id,0,'exchange1c'));
  assert.throws(() => client.export(id,7,'1c'));
  const stale = createClient(service, async () => json({detail:'Not approved'},409));
  await assert.rejects(stale.export(id,6,'exchange1c'), /Карточка изменилась/);
  const wrong = createClient(service, async () => new Response('fixture',{headers:{'Content-Type':'text/csv'}}));
  await assert.rejects(wrong.export(id,7,'exchange1c'), /Неожиданный формат/);
});

test('checking saved metadata disables stale approval and 1C readiness without replacing draft', async () => {
  const {checkedSavedCard, approved} = await model;
  const card = {id, revision:2, approved_revision:2, review_status:'approved', exchange1c_ready:true, draft:{items:[{name:'fixture'}]}, validation:{issues:[]}};
  const blocked = checkedSavedCard(card, {...card, draft:{items:[]}, validation:{issues:[{severity:'error'}]}});
  assert.equal(blocked.draft,card.draft);
  assert.equal(approved(blocked),false);
  assert.equal(blocked.exchange1c_ready,false);
  for (const response of [null, {...card,revision:3}]) {
    const unknown = checkedSavedCard(card,response);
    assert.equal(approved(unknown),false);
    assert.equal(unknown.exchange1c_ready,false);
    assert.equal(unknown.validation,null);
  }
  const genericOnly = checkedSavedCard(card,{...card,exchange1c_ready:false});
  assert.equal(approved(genericOnly),true);
  assert.equal(genericOnly.exchange1c_ready,false);
  assert.equal(checkedSavedCard(card,card).exchange1c_ready,true);
});
