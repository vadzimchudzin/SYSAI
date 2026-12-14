'use strict';
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {test} = require('node:test');
const {createClient} = require('../lib/supply-ipc');
const {registeredInvoiceService, serviceBase, registeredApiConfig} = require('../lib/supply-registration');

function fixture(t, server = 'https://sysai.example/custom/prefix/') {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-supply-'));
  t.after(() => fs.rmSync(home, {recursive: true, force: true}));
  const registration = {agent:'registered-supply', server, public_key:'fixture-key'};
  function workspace(mode = 'supply', department_id = 42) {
    const doc = {agent:registration.agent, department_id, workspace:{mode, capabilities:mode === 'supply' ? ['invoices'] : []}};
    const bytes = JSON.stringify({doc});
    fs.writeFileSync(path.join(home, 'access.json'), bytes);
    fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({access_sha:crypto.createHash('sha256').update(bytes).digest('hex')}));
  }
  fs.mkdirSync(path.join(home, 'desktop'));
  fs.writeFileSync(path.join(home, 'desktop', 'desktop.json'), JSON.stringify({python:process.execPath}));
  fs.writeFileSync(path.join(home, 'agent.json'), JSON.stringify(registration));
  workspace();
  const credentials = {...registration, department_id:42, token:'first-token'};
  const svc = registeredInvoiceService(home, async (executable, args, options) => {
    assert.equal(executable, process.execPath);
    assert.deepEqual(args, ['-I', '-m', 'sysai_agent.supply_credentials', home]);
    assert.equal(options.env.SYSAI_AGENT_TOKEN, undefined);
    assert.equal(JSON.stringify(options.env).includes(credentials.token), false);
    return {stdout:JSON.stringify(credentials)};
  });
  return {home, svc, workspace, credentials};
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
  const {registerSupplyHandlers} = require('../lib/supply-ipc');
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
    return new Response(JSON.stringify({...info, internal:'hidden'}), {headers:{'Content-Type':'application/json'}});
  });
  assert.deepEqual(client.status(), {configured:true});
  assert.deepEqual(await client.readiness(), info);
  const unavailable = createClient(svc, async () => new Response('{}',{status:503}));
  assert.deepEqual(unavailable.status(), {configured:true});
  await assert.rejects(unavailable.readiness(), /недоступны/);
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
