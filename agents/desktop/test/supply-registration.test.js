'use strict';
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {test} = require('node:test');
const {runInNewContext} = require('node:vm');
const {pathToFileURL} = require('node:url');
const {createClient, registerSupplyHandlers} = require('../lib/supply-ipc');
const {registeredInvoiceService, serviceBase, registeredApiConfig} = require('../lib/supply-registration');

function fixture(t, server = 'https://sysai.example/custom/prefix/') {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-supply-'));
  t.after(() => fs.rmSync(home, {recursive: true, force: true}));
  const registration = {agent:'registered-supply', server, public_key:'fixture-key'};
  const account = {agent_id:17, user:'fixture-account'};
  function workspace(mode = 'supply', department_id = 42) {
    const doc = {agent:registration.agent, ...account, department_id, workspace:{mode, capabilities:mode === 'supply' ? ['invoices'] : []}};
    const bytes = JSON.stringify({doc});
    fs.writeFileSync(path.join(home, 'access.json'), bytes);
    fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({access_sha:crypto.createHash('sha256').update(bytes).digest('hex')}));
  }
  fs.mkdirSync(path.join(home, 'desktop'));
  fs.writeFileSync(path.join(home, 'desktop', 'desktop.json'), JSON.stringify({python:process.execPath}));
  fs.writeFileSync(path.join(home, 'agent.json'), JSON.stringify(registration));
  workspace();
  const credentials = {...registration, department_id:42, token:'first-token'};
  const newService = () => registeredInvoiceService(home, async (executable, args, options) => {
    assert.equal(executable, process.execPath);
    assert.deepEqual(args, ['-I', '-m', 'sysai_agent.supply_credentials', home]);
    assert.equal(options.env.SYSAI_AGENT_TOKEN, undefined);
    assert.equal(JSON.stringify(options.env).includes(credentials.token), false);
    return {stdout:JSON.stringify(credentials)};
  });
  function update(changes) {
    const {department_id = credentials.department_id, agent_id = account.agent_id, user = account.user, ...settings} = changes;
    Object.assign(account, {agent_id, user});
    Object.assign(registration, settings);
    Object.assign(credentials, registration, {department_id});
    fs.writeFileSync(path.join(home, 'agent.json'), JSON.stringify(registration));
    workspace('supply', department_id);
  }
  return {home, svc:newService(), newService, workspace, credentials, update};
}

const json = () => new Response('{"invoices":[]}', {headers:{'Content-Type':'application/json'}});

test('Supply uses the registered prefix, rotating credential and no redirect', async t => {
  const {svc, credentials, workspace, home} = fixture(t);
  const requests = [];
  const client = createClient(svc, async (url, opts) => { requests.push([url, opts.headers.Authorization, opts.redirect]); return json(); });
  assert.deepEqual(client.status(), {configured:true});
  assert.deepEqual(await client.list(), {invoices:[]});
  credentials.token = 'rotated-token';
  await client.list();
  assert.deepEqual(requests, ['first-token', 'rotated-token'].map(token => [
    'https://sysai.example/custom/prefix/agents/api/supply/api/invoices', `Bearer ${token}`, 'error',
  ]));
  workspace('plc');
  await assert.rejects(client.list(), /недоступно/);
  assert.deepEqual(client.status(), {configured:false});
  workspace('supply');
  fs.unlinkSync(path.join(home, 'agent.json'));
  await assert.rejects(client.list(), /недоступно/);
  assert.equal(requests.length, 2);
});

test('in-flight responses are discarded after revocation and a tenant change needs a fresh window', async t => {
  const {svc, workspace} = fixture(t);
  const client = createClient(svc, async () => { workspace('general'); return json(); });
  await assert.rejects(client.list(), /доступ.*изменились/);
  workspace('supply', 43);
  await assert.rejects(client.list(), /Перезапустите окно/);
});

test('malformed registration is refused and a lost mutation response is never retried implicitly', async t => {
  for (const url of ['http://remote.example/prefix', 'https://user:pass@sysai.example', 'https://sysai.example/?', 'https://sysai.example/#fragment']) {
    assert.throws(() => serviceBase(url));
  }
  assert.equal(serviceBase('http://[::1]:3000/prefix'), 'http://[::1]:3000/prefix/agents/api/supply');
  const {svc} = fixture(t);
  let calls = 0;
  const client = createClient(svc, async () => { calls++; throw Error('private diagnostic'); });
  await assert.rejects(client.upload('image/png', new Uint8Array([42])), /Обновите список и проверьте результат/);
  assert.equal(calls, 1);
});

test('catalog import reads only the main-selected XLSX and cancel sends nothing', async t => {
  const {home, svc} = fixture(t);
  const handlers = new Map();
  const calls = [];
  let selection = null;
  const bytes = Buffer.from('fixture-xlsx-bytes');
  const oversized = path.join(home, 'oversized.xlsx');
  fs.writeFileSync(oversized, 'x');
  fs.truncateSync(oversized, 8 * 1024 * 1024 + 1);
  const file = path.join(home, 'catalog.XLSX');
  fs.writeFileSync(file, bytes);
  registerSupplyHandlers((key, fn) => handlers.set(key, fn), {
    service:svc,
    pickCatalog:async () => selection,
    fetcher:async (url, options) => {
      calls.push([url,options]);
      return new Response(JSON.stringify({records:2,issues:1,provider:'not passed through'}), {headers:{'Content-Type':'application/json'}});
    },
  });
  assert.equal(handlers.has('supply:replaceCatalog'), false);
  const choose = handlers.get('supply:importCatalog');
  assert.equal(await choose(file), null); // A caller-supplied path is ignored.
  for (selection of [oversized, path.join(home, 'agent.json'), path.join(home, 'missing.xlsx')]) {
    await assert.rejects(choose(), /XLSX до 8 МБ/);
  }
  assert.equal(calls.length,0);
  selection = file;
  assert.deepEqual(await choose(), {records:2,issues:1});
  assert.equal(calls.length,1);
  const [[url,{method,headers,body}]] = calls;
  assert.equal(url,'https://sysai.example/custom/prefix/agents/api/supply/api/catalog');
  assert.equal(method,'PUT');
  assert.equal(headers['Content-Type'],'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet');
  assert.deepEqual(body,bytes);
});

test('readiness is authenticated and returns only available catalog and OCR metadata', async t => {
  const {svc} = fixture(t);
  const info = {available:true, catalog_loaded:false, ocr_enabled:true, ocr_mode:'openrouter'};
  const client = createClient(svc, async (url, options) => {
    assert.equal(url,'https://sysai.example/custom/prefix/agents/api/supply/api/status');
    assert.equal(options.headers.Authorization,'Bearer first-token');
    return new Response(JSON.stringify({...info, consentScope:'spoofed', internal:'hidden'}), {headers:{'Content-Type':'application/json'}});
  });
  assert.deepEqual(client.status(), {configured:true});
  const {consentScope, ...metadata} = await client.readiness();
  assert.match(consentScope, /^[a-f0-9]{64}$/);
  assert.deepEqual(metadata, info);
  const unavailable = createClient(svc, async () => new Response('{}',{status:503}));
  assert.deepEqual(unavailable.status(), {configured:true});
  await assert.rejects(unavailable.readiness(), /недоступны/);
});

test('readiness forwards a bounded OCR setup reason only when recognition is disabled', async t => {
  const {svc} = fixture(t);
  let enabled = false;
  const client = createClient(svc, async () => new Response(JSON.stringify({available:true,
    catalog_loaded:false, ocr_enabled:enabled, ocr_unavailable_reason:'Agent access does not allow Vision'}),
    {headers:{'Content-Type':'application/json'}}));
  assert.equal((await client.readiness()).ocr_unavailable_reason, 'Agent access does not allow Vision');
  enabled = true;
  assert.equal((await client.readiness()).ocr_unavailable_reason, undefined);
});

test('shared desktop APIs read the linked credential without Hermes and reject a changed registration', async t => {
  const f = fixture(t);
  f.workspace('general');
  const resolve = async (_, args, options) => {
    assert.deepEqual(args, ['-I', '-m', 'sysai_agent.supply_credentials', f.home, 'registered']);
    assert.equal(options.env.SYSAI_AGENT_TOKEN, undefined);
    return {stdout: JSON.stringify(f.credentials)};
  };
  assert.deepEqual(await registeredApiConfig(f.home, resolve), {
    server: 'https://sysai.example/custom/prefix', token: 'first-token',
  });
  f.credentials.token = 'new-token';
  assert.equal((await registeredApiConfig(f.home, resolve)).token, 'new-token');
  assert.equal((await registeredApiConfig(f.home, async (...args) => {
    fs.unlinkSync(path.join(f.home, 'agent.json'));
    return resolve(...args);
  })).token, '');
  assert.deepEqual(await registeredApiConfig(f.home, resolve), {server: '', token: ''});
});

test('readiness scope survives restarts and token rotation but follows the verified registration', async t => {
  const f = fixture(t);
  const reply = () => new Response(JSON.stringify({available:true, catalog_loaded:false, ocr_enabled:true}),
    {headers:{'Content-Type':'application/json'}});
  const client = createClient(f.svc, reply);
  const original = (await client.readiness()).consentScope;
  f.credentials.token = 'rotated-token';
  assert.equal((await client.readiness()).consentScope, original);
  let previous = original;
  for (const change of [{agent:'replacement-agent'}, {server:'https://other.example/prefix'},
    {public_key:'replacement-key'}, {department_id:43}, {agent_id:18}, {user:'replacement-account'}]) {
    assert.equal((await createClient(f.newService(), reply).readiness()).consentScope, previous);
    f.update(change);
    const replacement = createClient(f.newService(), reply);
    const result = await replacement.readiness();
    assert.match(result.consentScope, /^[a-f0-9]{64}$/);
    assert.notEqual(result.consentScope, previous);
    assert.doesNotMatch(JSON.stringify(result), /replacement|other\.example|rotated-token/);
    await assert.rejects(replacement.recognize('a'.repeat(32), true, previous), /доступ.*изменились/);
    previous = result.consentScope;
  }
  await assert.rejects(client.readiness(), /Перезапустите окно/);
  f.update({agent_id:null, user:''});
  assert.equal((await createClient(f.newService(), reply).readiness()).consentScope, undefined);
});

test('renderer remembers consent through the preload and registration, but prompts again after department change', async t => {
  const f = fixture(t);
  const data = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
  const renderer = path.join(__dirname, '../renderer/js');
  const dom = data(`export const icon = () => null; export const h = (tag, attrs, ...children) => ({tag, attrs, children, scrollTop:0, append(...nodes) {this.children.push(...nodes);}, replaceChildren(...nodes) {this.children = nodes;}});`);
  const {SupplyView} = await import(data(fs.readFileSync(path.join(renderer, 'supply.js'), 'utf8')
    .replace('./dom.js', dom).replace('./supply-model.mjs', pathToFileURL(path.join(renderer, 'supply-model.mjs')).href)));
  const seen = [];
  const storage = new Map();
  const id = 'a'.repeat(32);
  const oldWindow = global.window;
  t.after(() => { global.window = oldWindow; });
  let prompts = 0;
  global.window = {localStorage:{getItem:k => storage.get(k), setItem:(k,v) => storage.set(k,v)},
    confirm: () => ++prompts === 1, addEventListener() {}, removeEventListener() {}};
  const photo = byte => ({name:`page-${byte}.png`, type:'image/png', size:9,
    arrayBuffer:async () => Uint8Array.of(137, 80, 78, 71, 13, 10, 26, 10, byte).buffer});
  async function freshView() {
    const handlers = new Map();
    const batch = {batch_id:id, status:'uploaded', pages:[{page_index:0}, {page_index:1}], groups:[]};
    registerSupplyHandlers((key, fn) => handlers.set(key, fn), {service:f.newService(), fetcher:async (url, options) => {
      const route = new URL(url).pathname.split('/agents/api/supply')[1];
      seen.push([route, options.headers.Authorization]);
      let result;
      if (route === '/api/status') result = {available:true, catalog_loaded:false, ocr_enabled:true, ocr_mode:'openrouter'};
      else if (route.endsWith('/recognize')) {
        assert.deepEqual(JSON.parse(options.body), {recognize:true, allow_external:true});
        result = {...batch, status:'completed'};
      } else if (route === '/api/invoices/batches' && options.method === 'POST') {
        assert.equal(options.body.getAll('pages').length, 2);
        result = batch;
      }
      else if (route === '/api/invoices/batches') result = {batches:[]};
      else result = {invoices:[]};
      return new Response(JSON.stringify(result), {headers:{'Content-Type':'application/json'}});
    }});
    let api;
    runInNewContext(fs.readFileSync(require.resolve('../preload'), 'utf8'), {require: () => ({
      contextBridge:{exposeInMainWorld: (_name, bridge) => { api = bridge.supply; }},
      ipcRenderer:{invoke:async (key, ...args) => ({ok:true, value:await handlers.get(key)(...args)})},
    })});
    const view = new SupplyView({api});
    await view.refresh();
    assert.equal(view.status, 'connected');
    await view.upload([photo(1), photo(2)]);
    return view;
  }
  const first = await freshView();
  assert.equal(first.durable.get(id).status, 'completed');
  f.credentials.token = 'rotated-token';
  const reopened = await freshView();
  assert.equal(reopened.scope, first.scope);
  assert.equal(reopened.durable.get(id).status, 'completed');
  assert.equal(prompts, 1);
  f.update({department_id:43});
  const otherDepartment = await freshView();
  assert.notEqual(otherDepartment.scope, first.scope);
  assert.equal(otherDepartment.durable.get(id).status, 'uploaded');
  assert.equal(prompts, 2);
  assert.equal(seen.filter(([route]) => route === '/api/invoices/batches').length, 6);
  assert.deepEqual(seen.filter(([route]) => route.endsWith('/recognize')).map(([,auth]) => auth),
    ['Bearer first-token','Bearer rotated-token']);
  assert.deepEqual([...storage.keys()], [`sysai:supply:openrouter-consent:v1:${first.scope}`]);
});

test('readiness preserves the checking state without overriding a validated catalog', async t => {
  const {svc} = fixture(t);
  let loaded = false;
  const client = createClient(svc, async () => new Response(JSON.stringify({available:true,
    catalog_loaded:loaded, catalog_pending:true, ocr_enabled:true}), {headers:{'Content-Type':'application/json'}}));
  assert.equal((await client.readiness()).catalog_pending, true);
  loaded = true;
  assert.equal((await client.readiness()).catalog_pending, undefined);
});

test('first catalog search can outlast the ordinary request deadline without changing readiness timeout', {timeout: 3000}, async t => {
  const {svc} = fixture(t);
  const deadlines = [];
  let onSearch;
  t.mock.method(AbortSignal, 'timeout', (ms) => {
    const controller = new AbortController();
    deadlines.push({ms, controller});
    return controller.signal;
  });
  const client = createClient(svc, (url, {signal}) => {
    if (url.endsWith('/api/status')) return new Response(JSON.stringify({available:true,
      catalog_loaded:false, catalog_pending:true, ocr_enabled:true}), {headers:{'Content-Type':'application/json'}});
    assert.match(url, /\/api\/catalog\?query=0000005810$/);
    return new Promise((resolve, reject) => {
      signal.addEventListener('abort', () => reject(signal.reason), {once:true});
      onSearch((elapsed) => {
        const {ms, controller} = deadlines.at(-1);
        if (elapsed >= ms) controller.abort();
        else resolve(new Response('{"candidates":[{"code":"0000005810"}]}', {headers:{'Content-Type':'application/json'}}));
      });
    });
  });
  assert.equal((await client.readiness()).catalog_pending, true);
  let entered = new Promise(resolve => { onSearch = resolve; });
  let result = client.catalog('0000005810');
  (await entered)(55_000);
  assert.deepEqual(await result, {candidates:[{code:'0000005810'}]});
  assert.deepEqual(deadlines.map(({ms}) => ms), [30_000, 120_000]);
  entered = new Promise(resolve => { onSearch = resolve; });
  result = client.catalog('0000005810');
  const timedOut = assert.rejects(result, /Поиск по каталогу не завершился вовремя/);
  (await entered)(120_000);
  await timedOut;
});
