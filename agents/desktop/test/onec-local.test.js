'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const {EventEmitter} = require('node:events');
const {createLocalOneC, findPlatform, parseBases} = require('../lib/onec-local');

const id = 'a'.repeat(32);
const IBASES = '[Папка]\r\nFolder=/\r\n[Бухгалтерия копия]\r\nConnect=File="D:\\Базы\\Копия 1";\r\nID=1\r\n' +
  '[Серверная]\r\nConnect=Srvr="srv01";Ref="buh";\r\n[Веб]\r\nConnect=ws="https://x.invalid/b";\r\n';

function setup(t, {platform = 'win32', exported = {content: '{"format":"sysai.invoice.exchange"}'}} = {}) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'onec-'));
  t.after(() => fs.rmSync(root, {recursive: true, force: true}));
  const put = (file, text = '') => { fs.mkdirSync(path.dirname(file), {recursive: true}); fs.writeFileSync(file, text); return file; };
  const env = {ProgramFiles: path.join(root, 'pf'), APPDATA: path.join(root, 'appdata')};
  for (const version of ['8.3.9.100', '8.3.24.1342']) put(path.join(env.ProgramFiles, '1cv8', version, 'bin', '1cv8.exe'));
  put(path.join(env.APPDATA, '1C', '1CEStart', 'ibases.v8i'), '\uFEFF' + IBASES);
  const epf = put(path.join(root, 'sysai.epf'));
  const calls = [], exports = [];
  const local = createLocalOneC({platform, env, settingsFile: path.join(root, 'desk', 'onec-local.json'),
    outDir: path.join(root, 'desk', 'onec'), pickProcessing: async () => epf,
    exportInvoice: async (...args) => { exports.push(args); return exported; },
    spawn: (exe, args, options) => {
      calls.push({exe, args, options});
      const child = new EventEmitter();
      child.unref = () => {};
      process.nextTick(() => child.emit('spawn'));
      return child;
    }});
  return {local, env, epf, calls, exports, root};
}

test('finds the newest platform and the file and server bases', t => {
  const {env} = setup(t);
  assert.equal(findPlatform(env).version, '8.3.24.1342');
  assert.deepEqual(parseBases(IBASES).map(b => [b.name, ...b.args]),
    [['Бухгалтерия копия', '/F', 'D:\\Базы\\Копия 1'], ['Серверная', '/S', 'srv01\\buh']]);
});

test('one call writes the approved package and starts 1C with the processing', async t => {
  const {local, epf, calls, exports} = setup(t);
  local.setBase('Бухгалтерия копия');
  await local.chooseProcessing();
  assert.deepEqual(await local.open(id, 3, 'scope'), {base: 'Бухгалтерия копия'});
  assert.deepEqual(exports, [[id, 3, 'exchange1c', 'scope']]);
  const [{args, options}] = calls;
  assert.deepEqual(args.slice(0, -1), ['ENTERPRISE', '/F', 'D:\\Базы\\Копия 1', '/Execute', epf, '/C']);
  assert.equal(fs.readFileSync(args.at(-1), 'utf8'), '{"format":"sysai.invoice.exchange"}');
  assert.equal(options.shell, undefined);
});

test('nothing is started without a base, a processing, a valid invoice or Windows', async t => {
  const {local, calls, exports} = setup(t);
  await assert.rejects(local.open(id, 3), /Выберите базу/);
  assert.throws(() => local.setBase('Чужая'), /нет в списке/);
  local.setBase('Серверная');
  await assert.rejects(local.open(id, 3), /\.epf/);
  await local.chooseProcessing();
  await assert.rejects(local.open('../x', 3), /Неверная накладная/);
  await assert.rejects(setup(t, {platform: 'linux'}).local.open(id, 3), /Windows/);
  assert.equal(calls.length + exports.length, 0);
});

test('the screen offers the local button only for an approved invoice', async () => {
  const dir = path.join(__dirname, '../renderer/js');
  const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
  const stub = data('export class SupplyView { pending() { return false; } exportControls() { return null; } nextAction() { return "old"; } }');
  const dom = data('export const h = (tag, attrs) => ({tag, attrs});');
  const model = data('export const approved = card => card.review_status === "approved";');
  const {SupplyView} = await import(stub);
  await import(data(fs.readFileSync(path.join(dir, 'supply-1c-local.js'), 'utf8').replace("'./supply.js'", `'${stub}'`)
    .replace("'./dom.js'", `'${dom}'`).replace("'./supply-model.mjs'", `'${model}'`)));
  const view = new SupplyView();
  view.localOneC = {supported: true, version: '8.3.24.1342', base: 'Копия', processing: 'sysai.epf', bases: []};
  view.card = {id, revision: 1, review_status: 'draft', exchange1c_ready: true, one_c: {configured: false}};
  assert.equal(view.nextAction(), 'old');
  view.card.review_status = 'approved';
  assert.equal(view.nextAction().attrs.text, 'Открыть в 1С на этом компьютере');
  view.card.one_c.configured = true;
  assert.equal(view.nextAction(), 'old');
});
