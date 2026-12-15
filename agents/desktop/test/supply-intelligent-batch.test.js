'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const model = import('../renderer/js/supply-model.mjs');

test('explicit review requires every original exactly once and preserves page order', async () => {
  const {explicitPagePartition} = await model;
  const originals = ['a', 'b', 'c'];
  assert.deepEqual(explicitPagePartition(originals, [['b', 'a'], ['c']]), [['b', 'a'], ['c']]);
  for (const groups of [[['a', 'b']], [['a', 'b'], ['a', 'c']], [['a', 'b'], ['c', 'd']], [['a', 'b', 'c'], []]]) {
    assert.equal(explicitPagePartition(originals, groups), null);
  }
});

const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {createClient} = require('../lib/supply-ipc');
const renderer = path.join(__dirname, '../renderer/js');
const moduleUrl = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = moduleUrl(`export const icon = () => null;
export const h = (tag, attrs, ...children) => ({tag, attrs, children, replaceChildren(...nodes) { this.children = nodes; } });`);
const component = import(moduleUrl(fs.readFileSync(path.join(renderer, 'supply.js'), 'utf8')
  .replace('./dom.js', dom).replace('./supply-model.mjs', pathToFileURL(path.join(renderer, 'supply-model.mjs')).href)));
const png = Uint8Array.of(137, 80, 78, 71, 13, 10, 26, 10, 1);
const id = 'a'.repeat(32);
const secondId = 'b'.repeat(32);
const scope = 'qa-scope';
const photos = [0,1,2].map(i => ({name:`local-${i}.png`, size:png.length, type:'image/png', arrayBuffer: async () => png.buffer}));
function flatten(tree) {
  if (!tree || typeof tree !== 'object') return [];
  if (Array.isArray(tree)) return tree.flatMap(flatten);
  return [tree, ...flatten(tree.children)];
}
const button = (view, text) => {
  const node = flatten(view.panel).find(node => node.tag === 'button' && (node.attrs['aria-label'] || node.attrs.text) === text);
  assert.ok(node, `Missing button ${text}`); return node.attrs;
};
const visible = (view, query) => flatten(view.panel).some(node => node.attrs?.text?.includes(query));

test('desktop groups automatically, reloads review, then retries only the saved batch and exposes completed cards', async t => {
  const originalWindow = global.window;
  t.after(() => { global.window = originalWindow; });
  const storage = new Map();
  const calls = [];
  global.window = {localStorage:{getItem:key=>storage.get(key), setItem:(key,value)=>storage.set(key,value)},
    confirm: () => {calls.push('consent'); return true;}};
  const {SupplyView} = await component;
  const pages = photos.map((photo, page_index) => ({page_index, size:photo.size, mime:photo.type}));
  let state = {batch_id:id, status:'uploaded', pages, groups:[]};
  let poll;
  const workspaces = [];
  const ready = {...state, batch_id:secondId, status:'completed'};
  const api = {
    status: async () => ({configured:true}), readiness: async () => ({available:true, ocr_enabled:true, consentScope:scope}),
    list: async () => ({invoices:[]}),
    batchList: async (key, cursor) => {
      assert.equal(key, scope); workspaces.push(cursor);
      return cursor ? {batches:[ready]} : {batches:poll ? [state] : [], next_after_batch_id:secondId};
    },
    batchUpload: async (files, key, uploadKey) => {
      assert.match(uploadKey, /^desktop:[a-f0-9-]{36}$/);
      assert.equal(key, scope); assert.equal(files.length, 3); assert.deepEqual(files[0].bytes, png);
      calls.push('upload'); return state;
    },
    batchRecognize: async (batch, allowed, key) => {
      assert.equal(batch, id); assert.equal(allowed, true); assert.equal(key, scope);
      calls.push('recognize');
      if (!poll) poll = {...state, status:'needs_confirmation', groups:[{page_indices:[1,0], status:'pending'}], uncertain:[{page_index:2}]};
      else if (state.status === 'partial') poll = {...state, status:'completed', groups:state.groups.map(g=>({...g, status:'completed'}))};
      else poll = {...state, status:'partial', error:'extraction_failed', groups:[
        {status:'completed', invoice_id:'1'.repeat(32), identity:{document_number:'900'}},
        {status:'failed', invoice_id:'2'.repeat(32)},
      ]};
      return state = {...state, status:'running'};
    },
    batchGet: async (batch, key) => {assert.equal(batch,id); assert.equal(key,scope); return state = poll;},
    batchOriginal: async (batch, index, key) => {assert.deepEqual([batch,index,key],[id,2,scope]); return {mime:'image/png',base64:'AA=='};},
    batchConfirm: async (batch, groups, key) => {
      assert.deepEqual([batch,groups,key],[id,[[2,0],[1]],scope]); calls.push('confirm');
      return state = {...state, status:'uploaded', groups:groups.map(page_indices=>({page_indices, status:'pending'}))};
    },
  };
  const first = new SupplyView({api});
  t.after(() => first.clearDurable());
  await first.refresh();
  assert.deepEqual(workspaces,[undefined,secondId]);
  assert.ok(first.durable.has(secondId));
  assert.ok(!visible(first,'Объединить выбранные фото'));
  await first.upload(photos);
  assert.deepEqual(calls,['upload','consent','recognize']);
  assert.ok(visible(first,'Группируем страницы'));
  await first.pollBatches();
  assert.ok(visible(first,'Проверьте распределение страниц'));
  const reopened = new SupplyView({api});
  t.after(() => reopened.clearDurable());
  await reopened.refresh();
  assert.deepEqual([...reopened.durable.keys()],[id,secondId]);
  const confirm = () => button(reopened,'Подтвердить состав и начать распознавание');
  assert.deepEqual(reopened.memberships.get(id),[[1,0],[],[]]);
  assert.equal(confirm().disabled,true);
  await button(reopened,'Оригинал: Страница 3').onclick();
  assert.ok(flatten(reopened.panel).some(node => node.tag === 'img' && node.attrs.alt === 'Страница 3'));
  const assign = (index,value) => flatten(reopened.panel).filter(node=>node.tag === 'select')[index].attrs.onchange({target:{value}});
  assign(1,'1'); assign(2,'0');
  button(reopened,'Раньше: Страница 3').onclick();
  assert.equal(confirm().disabled,false);
  await confirm().onclick();
  assert.deepEqual(calls,['upload','consent','recognize','confirm','recognize']);
  assert.ok(visible(reopened,'Распознаём документы'));
  await reopened.pollBatches();
  assert.ok(visible(reopened,'Карточек готово: 1 из 2'));
  assert.equal(button(reopened,'Накладная № 900').disabled,false);
  await button(reopened,'Повторить обработку').onclick();
  await reopened.pollBatches();
  assert.equal(flatten(reopened.panel).filter(node => node.attrs?.class === 'supply-result-card').length, 2);
  assert.ok(!visible(reopened,'Карточек готово: 2 из 2'));
  assert.deepEqual(calls,['upload','consent','recognize','confirm','recognize','recognize']);
});

test('batch IPC allows only authenticated narrow routes, validates page indices and never sends external data without consent', async () => {
  const calls = [];
  let current = true;
  const client = createClient({resolve: async () => ({base:'https://local.test', token:'private', consentScope:scope, current:()=>current})},
    async (url, options) => {
      calls.push({...options, path:new URL(url).pathname, query:new URL(url).search});
      if (url.includes('/original/')) return new Response(png, {headers:{'Content-Type':'image/png'}});
      return new Response('{}', {headers:{'Content-Type':'application/json'}});
    });
  assert.throws(() => client.batchRecognize(id, false, scope), /согласие/);
  assert.throws(() => client.batchOriginal(id, -1, scope), /номер страницы/);
  assert.throws(() => client.batchGet('../status', scope), /идентификатор/);
  assert.throws(() => client.batchConfirm(id, [[0,1],[1]],scope), /один раз/);
  await assert.rejects(client.batchConfirm(id, [[0]],'another-scope'), /изменились/);
  assert.equal(calls.length,0);
  await client.batchList(scope,secondId);
  for (const bad of [undefined, '', 'x\n', 'x/y', 'x'.repeat(129)]) {
    assert.throws(() => client.batchUpload([{mime:'image/png',bytes:png}],scope,bad), /ключ/);
  }
  await client.batchUpload([{name:'private-filename.png', mime:'image/png', bytes:png}],scope,'desktop:stable-1');
  await client.batchConfirm(id,[[1,0],[2]],scope);
  assert.equal((await client.batchOriginal(id,0,scope)).mime,'image/png');
  await client.batchRecognize(id,true,scope);
  assert.deepEqual(calls.map(c=>[c.method,c.path]), [
    ['GET','/api/invoices/batches'], ['POST','/api/invoices/batches'],
    ['POST',`/api/invoices/batches/${id}/confirm`], ['GET',`/api/invoices/batches/${id}/original/0`],
    ['POST',`/api/invoices/batches/${id}/recognize`],
  ]);
  assert.equal(calls[0].query, `?after_batch_id=${secondId}`);
  assert.equal(calls[1].body.get('pages').name,'page-1.png');
  assert.equal(calls[1].headers['Idempotency-Key'],'desktop:stable-1');
  assert.ok(calls.filter((_,i)=>i!==1).every(c=>!c.headers['Idempotency-Key']));
  assert.deepEqual(JSON.parse(calls[2].body),{groups:[[1,0],[2]]});
  assert.deepEqual(JSON.parse(calls[4].body),{recognize:true,allow_external:true});
  assert.ok(calls.every(call=>call.headers.Authorization === 'Bearer private' && call.redirect === 'error'));
  current = false;
  await assert.rejects(client.batchRecognize(id,true,scope),/изменились/);
  assert.equal(calls.length,5);
});

test('declining consent keeps saved originals, and revocation during a resumed batch clears its cached details', async t => {
  const originalWindow = global.window;
  t.after(() => { global.window = originalWindow; });
  let approve = false;
  let prompts = 0;
  const stored = new Map();
  global.window = {localStorage:{getItem:key=>stored.get(key), setItem:(key,value)=>stored.set(key,value)},
    confirm: () => {prompts++; return approve;}};
  const {SupplyView} = await component;
  let uploads = 0;
  let sends = 0;
  let snapshot;
  const api = {
    status: async () => ({configured:true}), readiness: async () => ({available:true, consentScope:scope}), list: async () => ({invoices:[]}),
    batchList: async () => ({batches:snapshot ? [snapshot] : []}),
    batchUpload: async () => {uploads++; return snapshot = {batch_id:id, pages:[{page_index:0}], groups:[], status:'uploaded'};},
    batchRecognize: async () => {sends++; return snapshot = {...snapshot, status:'running'};},
    batchGet: async () => {throw new Error('Нет доступа к сервису накладных.');},
  };
  const before = new SupplyView({api});
  await before.refresh();
  await before.upload([photos[0]]);
  assert.equal(uploads,1);
  assert.equal(sends,0);
  assert.equal(stored.size,0);
  assert.ok(visible(before,'Фото сохранены'));
  const after = new SupplyView({api});
  t.after(() => after.clearDurable());
  await after.refresh();
  assert.ok(visible(after,'Фото сохранены'));
  assert.ok(visible(after, `ID обработки: ${id}`));
  approve = true;
  await button(after,'Распознать сохранённые фото').onclick();
  assert.equal(uploads,1);
  assert.equal(sends,1);
  assert.equal(prompts,2);
  assert.equal(stored.size,1);
  await after.pollBatches();
  assert.equal(after.status,'failed');
  assert.equal(after.scope,null);
  assert.equal(after.durable.size,0);
  assert.ok(!visible(after, `ID обработки: ${id}`));
});

test('unknown upload outcome retries the same logical drop with the same key and bytes', async t => {
  const originalWindow = global.window;
  t.after(() => { global.window = originalWindow; });
  global.window = {localStorage:{getItem:()=>null}, confirm:()=>false};
  const {SupplyView} = await component;
  const calls = [];
  const accepted = new Map();
  const api = {
    status: async () => ({configured:true}), readiness: async () => ({available:true, consentScope:scope}), list: async () => ({invoices:[]}),
    batchList: async () => ({batches:[...accepted.values()]}),
    batchUpload: async (files, currentScope, key) => {
      calls.push({files, currentScope, key});
      if (accepted.has(key)) return accepted.get(key);
      const batch = {batch_id: calls.length === 1 ? id : secondId, pages:[{page_index:0}], groups:[], status:'uploaded'};
      accepted.set(key,batch);
      if (calls.length === 1) throw new Error('response lost after accept');
      return batch;
    },
  };
  const view = new SupplyView({api});
  await view.refresh();
  await view.upload([photos[0]]);
  assert.equal(button(view,'Загрузить фото без чата').disabled,true);
  await view.refresh();
  assert.ok(visible(view,'Фото сохранены'));
  await button(view,'Повторить сохранение фото').onclick();
  assert.equal(calls.length,2);
  assert.equal(calls[1].key,calls[0].key);
  assert.equal(calls[1].files,calls[0].files);
  assert.equal(accepted.size,1);
  assert.equal(button(view,'Загрузить фото без чата').disabled,false);
  await view.upload([photos[0]]);
  assert.notEqual(calls[2].key,calls[1].key);
  assert.equal(accepted.size,2);
});

test('oversized proposals stay unsplit and cannot be confirmed until the user changes membership', async () => {
  const {SupplyView} = await component;
  const proposed = [4,5,0,1,2,3];
  const batch = {batch_id:id, status:'needs_confirmation', pages:proposed.map((_,page_index)=>({page_index, size:4*1024**2})),
    groups:[{page_indices:proposed, status:'pending', error:'group_exceeds_limits'}]};
  const view = new SupplyView({api:{batchUpload () {}, status: async () => ({configured:true}),
    readiness: async () => ({available:true,consentScope:scope}), list:async () => ({invoices:[]}), batchList:async () => ({batches:[batch]})}});
  await view.refresh();
  assert.deepEqual(view.memberships.get(id),[proposed,[],[],[],[],[]]);
  assert.ok(visible(view,'группа не будет разбита автоматически'));
  assert.equal(button(view,'Подтвердить состав и начать распознавание').disabled,true);
  flatten(view.panel).filter(node=>node.tag==='select')[5].attrs.onchange({target:{value:'1'}});
  assert.equal(button(view,'Подтвердить состав и начать распознавание').disabled,false);
  assert.deepEqual(batch.groups[0].page_indices,proposed);
});
