'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const {registerSupplyHandlers} = require('../lib/supply-ipc');

const png = Buffer.from([137, 80, 78, 71, 13, 10, 26, 10, 42]);
const jpeg = Buffer.from([255, 216, 255, 43]);
const scope = 'scope';
const key = 'desktop:photo-1';
const response = {batch_id: 'a'.repeat(32), status: 'uploaded'};
async function setup(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'supply-paths-'));
  t.after(() => fs.rm(dir, {recursive: true, force: true}));
  const first = path.join(dir, 'private-name.PNG');
  const second = path.join(dir, 'private-name.jpeg');
  await fs.writeFile(first, png);
  await fs.writeFile(second, jpeg);
  const handlers = new Map();
  const state = {current: () => true, resolveCalls: 0};
  const calls = [];
  registerSupplyHandlers((key, fn) => handlers.set(key, fn), {
    service: {resolve: async () => {
      state.resolveCalls++;
      if (state.denied) throw new Error('Нет доступа к снабжению.');
      return {base: 'https://invoice.invalid', token: 'test-credential', consentScope: scope, current: state.current};
    }},
    fetcher: async (url, details) => {
      const pages = await Promise.all(details.body.getAll('pages').map(async file =>
        [file.name, file.type, Buffer.from(await file.arrayBuffer())]));
      calls.push({url, method: details.method, headers: details.headers, pages});
      return Response.json(response);
    },
  });
  return {dir, first, second, state, calls, upload: handlers.get('supply:batchUploadPaths'),
    bytesUpload: handlers.get('supply:batchUpload')};
}

test('path IPC matches byte upload response and sends ordered anonymous pages with the same idempotency key', async t => {
  const {first, second, state, calls, upload, bytesUpload} = await setup(t);
  assert.deepEqual(await upload([second, first, second], scope, key), response);
  assert.equal(state.resolveCalls, 1);
  assert.deepEqual(await upload([second, first, second], scope, key), response);
  assert.deepEqual(await bytesUpload([{mime: 'image/jpeg', bytes: jpeg}, {mime: 'image/png', bytes: png},
    {mime: 'image/jpeg', bytes: jpeg}], scope, key), response);
  assert.deepEqual(calls, Array(3).fill({url: 'https://invoice.invalid/api/invoices/batches', method: 'POST',
    headers: {Authorization: 'Bearer test-credential', 'Idempotency-Key': key}, pages: [
      ['page-1.jpg', 'image/jpeg', jpeg], ['page-2.png', 'image/png', png], ['page-3.jpg', 'image/jpeg', jpeg],
    ]}));
});

test('path IPC checks scope and registration before attempting to read an absent file', async t => {
  const {dir, first, state, calls, upload} = await setup(t);
  const missing = path.join(dir, 'missing.png');
  await assert.rejects(upload([missing], undefined, key), /доступ к снабжению изменились/);
  await assert.rejects(upload([missing], 'old-scope', key), /доступ к снабжению изменились/);
  state.denied = true;
  await assert.rejects(upload([missing], scope, key), /Нет доступа к снабжению/);
  state.denied = false;
  state.current = () => false;
  await assert.rejects(upload([missing], scope, key), /доступ к снабжению изменились/);
  let checks = 0;
  state.current = () => ++checks < 4;
  await assert.rejects(upload([first], scope, key), /доступ к снабжению изменились/);
  assert.deepEqual(calls, []);
});

test('path IPC rejects invalid inputs, unreadable files, signature mismatches and oversized selections without sending photos', async t => {
  const {dir, first, calls, upload} = await setup(t);
  const invalid = path.join(dir, 'private.txt');
  for (const paths of [[invalid], ['relative.png'], ['https://files.invalid/photo.png'], [null],
    [first + '\0.png'], ['//server/photo.png'], Array(1)]) {
    await assert.rejects(upload(paths, scope, key), /локальные фотографии/);
  }
  for (const paths of [[], Array(21).fill(first)]) await assert.rejects(upload(paths, scope, key), /от 1 до 20/);
  await assert.rejects(upload([first], scope, 'bad\nkey'), /Неверный ключ/);
  const missing = path.join(dir, 'never-expose-this-name.png');
  const noRead = error => /Не удалось прочитать/.test(error.message) && !error.message.includes(dir) &&
    !error.message.includes('never-expose-this-name');
  await assert.rejects(upload([missing], scope, key), noRead);
  const notFile = path.join(dir, 'directory.png');
  await fs.mkdir(notFile);
  await assert.rejects(upload([notFile], scope, key), noRead);
  if (process.platform !== 'win32') {
    const link = path.join(dir, 'link.png');
    await fs.symlink(first, link);
    await assert.rejects(upload([link], scope, key), noRead);
  }
  const mismatched = path.join(dir, 'mismatch.png');
  await fs.writeFile(mismatched, jpeg);
  await assert.rejects(upload([mismatched], scope, key), /Формат страницы/);
  const large = path.join(dir, 'large.png');
  await fs.writeFile(large, png);
  await fs.truncate(large, 8 * 1024 * 1024 + 1);
  await assert.rejects(upload([large], scope, key), noRead);
  await fs.truncate(large, 8 * 1024 * 1024);
  await assert.rejects(upload([...Array(8).fill(large), first], scope, key), /64 МБ/);
  assert.deepEqual(calls, []);
});

test('preload forwards ordered paths, scope and upload key to the dedicated channel', async t => {
  const {first, second, calls, upload} = await setup(t);
  const vm = require('node:vm');
  let api;
  vm.runInNewContext(await fs.readFile(path.join(__dirname, '../preload.js'), 'utf8'), {
    require: name => {
      assert.equal(name, 'electron');
      return {
        contextBridge: {exposeInMainWorld: (name, value) => { assert.equal(name, 'sysai'); api = value; }},
        ipcRenderer: {invoke: async (channel, ...args) => {
          assert.equal(channel, 'supply:batchUploadPaths');
          assert.deepEqual(args, [[first, second], scope, key]);
          return {ok: true, value: await upload(...args)};
        }},
      };
    },
  });
  assert.deepEqual(await api.supply.batchUploadPaths([first, second], scope, key), response);
  assert.equal(calls.length, 1);
});
