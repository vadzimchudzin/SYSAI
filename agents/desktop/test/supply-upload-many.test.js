'use strict';
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {runInNewContext} = require('node:vm');
const {test} = require('node:test');
const {createClient} = require('../lib/supply-ipc');

const base = 'https://invoices.example';
const token = 'fixture-token';
const id = 'a'.repeat(32);
const MiB = 1024 * 1024;
const png = {mime: 'image/png', bytes: Uint8Array.of(137, 80, 78, 71, 13, 10, 26, 10, 42)};
const jpg = {mime: 'image/jpeg', bytes: Uint8Array.of(255, 216, 255, 224, 42)};
const service = {resolve: async () => ({base, token, current: () => true})};
const json = (body, status = 200) => new Response(JSON.stringify(body), {status, headers: {'Content-Type': 'application/json'}});

function sized(size) {
  const bytes = new Uint8Array(size);
  bytes.set(png.bytes);
  return {...png, bytes};
}

test('grouped upload sends one authenticated multipart request with ordered pages and no original filenames', async () => {
  const card = {id, revision: 1, pages: [{page: 1, mime: png.mime}, {page: 2, mime: jpg.mime}]};
  let calls = 0;
  const client = createClient(service, async (url, options) => {
    calls++;
    assert.equal(url, `${base}/api/invoices/pages`);
    assert.equal(options.redirect, 'error');
    const request = new Request(url, options);
    assert.equal(request.method, 'POST');
    assert.equal(request.headers.get('authorization'), `Bearer ${token}`);
    assert.match(request.headers.get('content-type'), /^multipart\/form-data; boundary=/);
    const parts = [...(await request.formData())];
    assert.deepEqual(parts.map(([field, file]) => [field, file.name, file.type]), [
      ['pages', 'page-1.png', png.mime], ['pages', 'page-2.jpg', jpg.mime],
    ]);
    assert.deepEqual(new Uint8Array(await parts[0][1].arrayBuffer()), png.bytes);
    assert.deepEqual(new Uint8Array(await parts[1][1].arrayBuffer()), jpg.bytes);
    return json(card, 201);
  });
  assert.deepEqual(await client.uploadMany([{...png, name: 'do-not-send.png'}, jpg]), card);
  assert.equal(calls, 1); // No implicit OCR, retry, or independent per-page uploads.
});

test('grouped upload validates count, MIME, byte type, signature, and size before resolving registration', async () => {
  const client = createClient({resolve: async () => assert.fail('Unexpected registration lookup')},
    async () => assert.fail('Unexpected upload'));
  for (const files of [null, [], [png], Array(6).fill(png)]) {
    assert.throws(() => client.uploadMany(files), /от 2 до 5/);
  }
  for (const page of [null, {...png, mime: 'image/svg+xml'}, {...png, bytes: [...png.bytes]},
    {...png, bytes: new Uint8Array()}, sized(8 * MiB + 1)]) {
    assert.throws(() => client.uploadMany([jpg, page]), /до 8 МБ/);
  }
  assert.throws(() => client.uploadMany([png, {...jpg, mime: png.mime}]), /не соответствует/);
  const max = sized(8 * MiB);
  assert.throws(() => client.uploadMany([max, max, max, jpg]), /24 МБ/);
});

test('grouped upload honors exact aggregate and count limits', async () => {
  const client = createClient(service, async (_url, {body}) => {
    const parts = body.getAll('pages');
    assert.equal(parts.length, 5);
    assert.equal(parts.reduce((total, part) => total + part.size, 0), 24 * MiB);
    return json({id}, 201);
  });
  const max = sized(8 * MiB);
  await client.uploadMany([max, max, sized(8 * MiB - png.bytes.length * 2), png, png]);
});

test('grouped upload redacts response errors and discards results after registration changes', async () => {
  const secret = `${base}/?credential=${token}`;
  const redacted = error => !error.message.includes(base) && !error.message.includes(token);
  await assert.rejects(createClient(service, async () => { throw new Error(secret); }).uploadMany([png, jpg]),
    error => redacted(error) && /Нет связи/.test(error.message));
  await assert.rejects(createClient(service, async () => json({detail: secret}, 413)).uploadMany([png, jpg]),
    error => redacted(error) && /слишком большой/.test(error.message));
  const changed = {resolve: async () => ({base, token, current: () => false})};
  await assert.rejects(createClient(changed, async () => json({id}, 201)).uploadMany([png, jpg]), /доступ.*изменились/);
});

test('preload exposes grouped upload and numbered originals without changing legacy arguments', async () => {
  let bridge;
  const calls = [];
  const mockElectron = {
    contextBridge: {exposeInMainWorld: (name, api) => { assert.equal(name, 'sysai'); bridge = api; }},
    ipcRenderer: {invoke: async (...args) => { calls.push(args); return {ok: true, value: {id}}; }},
  };
  runInNewContext(readFileSync(require.resolve('../preload'), 'utf8'), {require: name => {
    assert.equal(name, 'electron');
    return mockElectron;
  }});
  assert.deepEqual(await bridge.supply.uploadMany([png, jpg]), {id});
  await bridge.supply.upload(png.mime, png.bytes);
  await bridge.supply.original(id);
  await bridge.supply.original(id, 2);
  assert.deepEqual(calls, [
    ['supply:uploadMany', [png, jpg]], ['supply:upload', png.mime, png.bytes],
    ['supply:original', id], ['supply:original', id, 2],
  ]);
});

test('numbered originals use the bounded authenticated image route', async () => {
  const urls = [];
  const client = createClient(service, async (url, options) => {
    assert.equal(options.method, 'GET');
    assert.equal(options.headers.Authorization, `Bearer ${token}`);
    urls.push(url);
    return new Response(jpg.bytes, {headers: {'Content-Type': jpg.mime}});
  });
  await client.original(id);
  assert.deepEqual(await client.original(id, 2), {mime: jpg.mime, base64: Buffer.from(jpg.bytes).toString('base64')});
  for (const page of [0, 6, 1.5, '2', '2/../api', null]) assert.throws(() => client.original(id, page), /номер страницы/);
  assert.deepEqual(urls, [`${base}/api/invoices/${id}/original`, `${base}/api/invoices/${id}/original/2`]);
});
