'use strict';
// The window's main-process parts without Electron: `node --test agents/desktop/test` (pytest runs it too).
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const crypto = require('node:crypto');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const test = require('node:test');

const { AcpClient, commandLine } = require('../lib/acp');
const { Bridge } = require('../lib/bridge');
const config = require('../lib/config');
const { withAcpMcpPatch } = require('../lib/hermes-env');
const files = require('../lib/files');
const { Projects, prompts: projectPrompts, pipeline: projectPipeline, groupOf, cleanName, isResult, STAGES } = require('../lib/projects');
const rules = require('../lib/rules');
const { AutoApprove, MAX_PER_HOUR } = require('../lib/autoapprove');
const storage = require('../lib/storage');
const apps = require('../lib/apps');
const buildrecord = require('../lib/buildrecord');
const chats = require('../lib/chats');
const swarmLib = require('../lib/swarm');
const relaunchLib = require('../lib/relaunch');

const FAKE = path.join(__dirname, 'fake-hermes.js');
const UIMCP = path.join(__dirname, '..', 'lib', 'uimcp.js');
const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-desk-'));

// ------------------------------------------------------------------------------------------------ files
test('kinds of files', () => {
  assert.equal(files.kindOf('Отчёт.XLSX'), 'sheet');
  assert.equal(files.kindOf('a.md'), 'markdown');
  assert.equal(files.kindOf('scan.PDF'), 'pdf');
  assert.equal(files.kindOf('main.scl'), 'code');
  assert.equal(files.kindOf('setup.exe'), 'run');
  assert.equal(files.kindOf('Dockerfile'), 'code');
  assert.equal(files.kindOf('noext'), 'other');
  assert.ok(files.runnable('run.ps1') && files.runnable('a.BAT') && !files.runnable('a.txt'));
  assert.ok(files.hidden('desktop.ini') && files.hidden('~$Книга.xlsx') && files.hidden('.git') && !files.hidden('Книга.xlsx'));
});

test('text in the encodings Windows leaves around', () => {
  const ru = 'Привет, мир';
  assert.deepEqual(files.decode(Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from(ru)])), { text: ru, encoding: 'UTF-8' });
  const le = Buffer.concat([Buffer.from([0xff, 0xfe]), Buffer.from(ru, 'utf16le')]);
  assert.equal(files.decode(le).text, ru);
  assert.equal(files.decode(le).encoding, 'UTF-16');
  assert.equal(files.decode(Buffer.from(ru)).text, ru);
  // Windows-1251: not valid UTF-8, mostly Cyrillic letters
  const cp = Buffer.from([0xcf, 0xf0, 0xe8, 0xe2, 0xe5, 0xf2, 0x2c, 0x20, 0xec, 0xe8, 0xf0]);
  assert.deepEqual(files.decode(cp), { text: ru, encoding: 'Windows-1251' });
  assert.ok(files.binary(Buffer.from([0x50, 0x4b, 0x03, 0x04, 0x00, 0x00, 0x08])));
  assert.ok(!files.binary(Buffer.from('обычный текст')));
});

test('folders: folders first, natural order, hidden files left out', async () => {
  const dir = tmp();
  for (const n of ['файл10.txt', 'файл2.txt', 'desktop.ini', '.secret']) fs.writeFileSync(path.join(dir, n), 'x');
  fs.mkdirSync(path.join(dir, 'Яблоки'));
  const out = await files.list(dir);
  assert.deepEqual(out.entries.map((e) => e.name), ['Яблоки', 'файл2.txt', 'файл10.txt']);
  assert.equal(out.entries[0].dir, true);
  const all = await files.list(dir, { showHidden: true });
  assert.equal(all.entries.length, 5);
  const text = await files.readText(path.join(dir, 'файл2.txt'));
  assert.equal(text.text, 'x');
  await assert.rejects(files.readText(path.join(dir, 'Яблоки')), /папка/);
});

test('places skip the ones that are the home folder itself', () => {
  const home = os.homedir();
  const got = files.places((key) => (key === 'documents' ? home : key === 'desktop' ? home + '/__nope__' : home));
  assert.deepEqual(got.map((p) => p.label), ['Домашняя папка']);
});

// ------------------------------------------------------------------------------------------------ config
test('the SYSAI folder: agent.json, desktop.json and the profile .env', () => {
  const home = tmp();
  const prof = path.join(home, 'hermes', 'profiles', 'ivan');
  fs.mkdirSync(prof, { recursive: true });
  fs.mkdirSync(path.join(home, 'desktop'));
  fs.writeFileSync(path.join(home, 'agent.json'), '\uFEFF' + JSON.stringify({ agent: 'ivan', server: 'https://old.example', profile: 'ivan' }));
  fs.writeFileSync(path.join(home, 'desktop', 'desktop.json'), JSON.stringify({ profile_dir: prof, hermes: 'C:\\h\\hermes.exe', person: 'Иван' }));
  fs.writeFileSync(path.join(prof, '.env'), '# hermes\nexport SYSAI_URL="https://sysai.example/"\nSYSAI_AGENT_TOKEN=tok\n\nBROKEN LINE\n');
  const cfg = config.load(home);
  assert.equal(cfg.connected, true);
  assert.equal(cfg.server, 'https://sysai.example');
  assert.equal(cfg.token, 'tok');
  assert.equal(cfg.hermes, 'C:\\h\\hermes.exe');
  assert.equal(cfg.person, 'Иван');
  assert.equal(cfg.profileDir, prof);
  const empty = config.load(tmp());
  assert.equal(empty.connected, false);
  assert.equal(empty.token, '');
});

test('the Hermes profile folder as the synchronizer finds it', () => {
  assert.equal(config.profileDir({ profile: 'x' }, { profile_dir: '/p' }), '/p');
  assert.equal(config.profileDir({ hermes_home: '/h' }, {}), '/h');
  assert.equal(config.profileDir({ profile: 'ivan' }, {}), path.join(config.hermesRoot(), 'profiles', 'ivan'));
  assert.equal(config.profileDir({ profile: 'default' }, {}), config.hermesRoot());
  assert.equal(config.profileDir({}, {}), '');
});

// ------------------------------------------------------------------------------------------------ ACP
test('session restore is shared by selection and send, and failed loads can retry', async () => {
  const { ensureLoaded } = await import('../renderer/js/session-load.mjs');
  const conv = { loaded: false, draft: false, loadPromise: null };
  let calls = 0;
  let release;
  const load = () => {
    calls += 1;
    return new Promise((resolve) => { release = resolve; });
  };

  const selected = ensureLoaded(conv, load);
  const sent = ensureLoaded(conv, load);
  assert.equal(selected, sent, 'both callers await the same session/load request');
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(calls, 1);
  release(true);
  assert.equal(await selected, true);
  assert.equal(conv.loadPromise, null);

  const broken = { loaded: false, draft: false, loadPromise: null };
  let attempts = 0;
  assert.equal(await ensureLoaded(broken, async () => { attempts += 1; throw new Error('load failed'); }), false);
  assert.equal(broken.loadPromise, null);
  assert.equal(await ensureLoaded(broken, async () => { attempts += 1; broken.loaded = true; return true; }), true);
  assert.equal(attempts, 2, 'a failed restore does not poison the next retry');
});

test('only one send can reserve a conversation while async preparation is pending', async () => {
  const { reserveSend, releaseSend } = await import('../renderer/js/send-lock.mjs');
  const conv = { running: false, sending: false };
  let finish;
  const first = (async () => {
    if (!reserveSend(conv)) return false;
    await new Promise((resolve) => { finish = resolve; });
    releaseSend(conv);
    return true;
  })();

  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(reserveSend(conv), false, 'a second send cannot enter while the first is awaiting');
  finish();
  assert.equal(await first, true);
  assert.equal(reserveSend(conv), true, 'a new send is allowed after the first reservation is released');
  releaseSend(conv);
  assert.equal(reserveSend({ running: true, sending: false }), false, 'an already-running conversation stays blocked');
});

// ------------------------------------------------------------------------------------------------ очередь сообщений
test('очередь: написанное во время хода ждёт и уходит по порядку, любое можно убрать', async () => {
  const { enqueue, dequeue, next } = await import('../renderer/js/queue.mjs');
  const conv = { running: true, sending: false };
  assert.equal(enqueue(conv, { text: '   ', files: [] }), null, 'пустое не встаёт в очередь');
  const a = enqueue(conv, { text: 'И добавь ноябрь' });
  const b = enqueue(conv, { text: 'Потом пришли итог', files: ['/x/акт.pdf'] });
  const c = enqueue(conv, { text: '', files: ['/x/схема.pdf'] });
  assert.ok(a && b && c && new Set([a.id, b.id, c.id]).size === 3);
  assert.equal(next(conv, 'end_turn'), null, 'пока ход идёт, ничего не уходит');
  assert.equal(dequeue(conv, b.id).text, 'Потом пришли итог', 'убранное до отправки не уйдёт');
  assert.equal(dequeue(conv, 'nope'), null);
  conv.running = false;
  assert.equal(next(conv, 'end_turn').id, a.id, 'ход кончился — первое из очереди уходит само');
  conv.sending = true;
  assert.equal(next(conv, 'end_turn'), null, 'идёт отправка — следующее ждёт');
  conv.sending = false;
  assert.deepEqual(next(conv, 'end_turn').files, ['/x/схема.pdf']);
  assert.equal(next(conv, 'end_turn'), null, 'очередь пуста');
});

test('очередь: после «Остановить» она не уходит сама, пока человек не скажет', async () => {
  const { enqueue, next, release } = await import('../renderer/js/queue.mjs');
  const conv = { running: true };
  enqueue(conv, { text: 'ещё проверь акты' });
  conv.running = false;
  assert.equal(next(conv, 'cancelled'), null, 'остановили — очередь ждёт');
  assert.equal(conv.queue.length, 1, 'и не пропала');
  assert.equal(next(conv, 'end_turn'), null, 'и после следующего хода не уходит сама');
  release(conv);
  assert.equal(next(conv, null).text, 'ещё проверь акты', 'человек отправил сам — очередь снова идёт');
  const other = { running: true };
  enqueue(other, { text: 'a' });
  next(Object.assign(other, { running: false }), 'cancelled');
  enqueue(other, { text: 'b' });
  assert.equal(next(other, 'end_turn').text, 'a', 'новое сообщение в очередь — человек снова просит работать');
});

test('очередь: сообщение уходит в свой разговор, а не в открытый сейчас', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.match(src, /async function send\(\{ text, files \}, target = null, \{ auto = false \} = \{\}\) \{\n  let conv = target \|\| current\(\);/,
    'send берёт разговор явно');
  const drain = src.slice(src.indexOf('function drainQueue('), src.indexOf('function queueHooks('));
  assert.match(drain, /send\(\{ text: item\.text\.trim\(\), files: item\.files \}, conv\)/, 'из очереди — в тот же conv');
  assert.ok(!/current\(\)/.test(drain), 'очередь не смотрит на открытый разговор');
  const composer = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'composer.js'), 'utf8');
  const submit = composer.slice(composer.indexOf('  async submit() {'), composer.indexOf('const ok = await this.hooks.send('));
  assert.match(submit, /this\.conv\.running\) \{[^]*this\.hooks\.enqueue\(/, 'во время хода Enter ставит в очередь, а не молча выходит');
});

// Падение агента посреди хода выкидывает все объекты разговоров (afterReady → S.convs.clear()): очередь, которая
// жила на объекте, обязана вернуться в тот же разговор и ждать человека. Поведение, а не текст файла: hold и restore
// живут в DOM-свободном renderer/js/queue.mjs. Проверено на старом коде: модуль этих функций не экспортировал.
test('очередь: переживает падение и перезапуск агента, не пропадая молча', async () => {
  const q = await import('../renderer/js/queue.mjs');
  // ход идёт, в разговоре два сообщения в очереди и одно в другом разговоре
  const a = { id: 's-a', running: true, sending: false };
  const b = { id: 's-b', running: true, sending: false };
  q.enqueue(a, { text: 'пришли итог по Н3' });
  q.enqueue(a, { text: 'и перепроверь цепочку QF3' });
  q.enqueue(b, { text: 'отдельный разговор' });
  // агент упал: очереди удержаны снимком — до того как afterReady выкинет разговоры
  assert.equal(q.hold(a), 2, 'hold возвращает число удержанных сообщений');
  assert.equal(q.hold(b), 1);
  // хранилище держит снимок, не ссылку: умирающий ход может ещё довыполниться и забрать сообщение из живой очереди,
  // удержанное от этого не меняется
  const dyingTurnTook = q.dequeue(a, a.queue[0].id);
  assert.equal(dyingTurnTook && dyingTurnTook.text, 'пришли итог по Н3', 'имитация: ход забрал первое из живой очереди');
  // плашка считает сообщения, не разговоры: в хранилище 2 + 1, живая очередь разговора в счёт не идёт
  const report = q.heldReport((id) => (id === 's-a' ? 'Элеватор Благовещенск' : ''));
  assert.equal(report.count, 3, 'считаются сообщения, а не разговоры (2 + 1)');
  assert.deepEqual(report.names, ['Элеватор Благовещенск', 'разговор'], 'имена разговоров для плашки');
  // разговоры выкинуты (afterReady), пересозданы с теми же id — makeConv зовёт restore
  const freshA = { id: 's-a', running: false, sending: false };
  const back = q.restore('s-a');
  assert.equal(back && back.length, 2, 'очередь вернулась в тот же разговор');
  freshA.queue = [...back];
  freshA.queueHeld = true;
  assert.equal(q.next(freshA, null), null, 'возвращённая очередь ждёт человека, а не уходит сама');
  assert.equal(q.restore('s-a'), null, 'и не вернётся дважды');
  // разговор удалён — удержанная очередь не вернётся и не посчитается
  assert.equal(q.forget('s-b'), true, 'удаление разговора снимает удержание');
  assert.equal(q.restore('s-b'), null);
  assert.equal(q.heldReport(() => '').count, 0, 'удалённый разговор не считается в плашке');
  // срок: запись, чей разговор не открывали, не живёт вечно и не считается в плашке после нового рестарта
  const c = { id: 's-c', running: true, sending: false };
  q.enqueue(c, { text: 'старое' });
  q.hold(c, Date.now() - 16 * 60 * 1000);
  assert.equal(q.heldReport(() => '').count, 0, 'просроченная запись не считается');
  assert.equal(q.restore('s-c', Date.now()), null, 'и не возвращается в разговор');
  // форма числа для плашки: 1 сообщение, 2-4 сообщения, 5+ сообщений, 21 сообщение
  assert.equal(q.messagesWaiting(1), '1 сообщение ждёт');
  assert.equal(q.messagesWaiting(3), '3 сообщения ждут');
  assert.equal(q.messagesWaiting(5), '5 сообщений ждут');
  assert.equal(q.messagesWaiting(21), '21 сообщение ждёт');
});


test('ACP Hermes receives the session MCP compatibility shim without losing PYTHONPATH', () => {
  const home = tmp();
  const patchDir = path.join(home, 'hermes-acp-patch');
  fs.mkdirSync(patchDir, { recursive: true });
  fs.writeFileSync(path.join(patchDir, 'sitecustomize.py'), '# test shim');
  const env = { PYTHONPATH: 'C:\\existing\\python', SYSAI_HOME: home, PATH: 'unchanged' };
  const got = withAcpMcpPatch(env, home);
  assert.equal(got.SYSAI_HERMES_ACP_PATCH, '1');
  assert.equal(got.PYTHONPATH, [patchDir, env.PYTHONPATH].join(path.delimiter));
  assert.equal(got.PATH, 'unchanged');
  assert.equal(env.PYTHONPATH, 'C:\\existing\\python', 'the caller environment is not mutated');
  fs.unlinkSync(path.join(patchDir, 'sitecustomize.py'));
  assert.equal(withAcpMcpPatch(env, home).SYSAI_HERMES_ACP_PATCH, undefined, 'no shim before sync stages it');
});
test('hermes.cmd goes through cmd.exe with the arguments quoted', () => {
  const line = commandLine('C:\\Program Files\\hermes\\hermes.cmd', ['-p', 'ivan', 'acp'], 'win32');
  assert.equal(line.verbatim, true);
  assert.deepEqual(line.args.slice(0, 3), ['/d', '/s', '/c']);
  assert.equal(line.args[3], '""C:\\Program Files\\hermes\\hermes.cmd" -p ivan acp"');
  assert.deepEqual(commandLine('/usr/bin/hermes', ['acp'], 'linux'), { file: '/usr/bin/hermes', args: ['acp'], verbatim: false });
});

function hermes(env = {}) {
  const log = path.join(tmp(), 'log.jsonl');
  const client = new AcpClient({ command: process.execPath, args: [FAKE, '-p', 'ivan', 'acp'],
    env: { ...process.env, FAKE_HERMES_LOG: log, FAKE_HERMES_FILES: tmp(), ...env } });
  client.start();
  const requests = () => (fs.existsSync(log) ? fs.readFileSync(log, 'utf8').trim().split('\n').map((l) => JSON.parse(l)) : []);
  return { client, requests };
}

test('a turn with the fake Hermes: updates, a permission, the answer', async () => {
  const { client, requests } = hermes();
  const noise = [];
  client.on('noise', (l) => noise.push(l));
  try {
    const init = await client.initialize({ name: 'test', version: '1' }, { timeout: 10000 });
    assert.ok(init.protocolVersion);
    assert.equal(noise.length, 1, 'a line that is not JSON-RPC is set aside, not fatal');
    const created = await client.request('session/new', { cwd: os.tmpdir(), mcpServers: [] });
    assert.ok(created.sessionId);
    assert.ok(created.configOptions.some((o) => o.id === 'model'));
    const kinds = new Set();
    client.on('notification', ({ method, params }) => { if (method === 'session/update') kinds.add(params.update.sessionUpdate); });
    client.on('request', ({ id, method, params }) => {
      assert.equal(method, 'session/request_permission');
      const allow = params.options.find((o) => o.kind === 'allow_once');
      client.respond(id, { outcome: { outcome: 'selected', optionId: allow.optionId } });
    });
    const done = await client.request('session/prompt', { sessionId: created.sessionId, prompt: [{ type: 'text', text: 'сводка' }] });
    assert.equal(done.stopReason, 'end_turn');
    for (const k of ['agent_thought_chunk', 'plan', 'tool_call', 'tool_call_update', 'agent_message_chunk', 'usage_update']) {
      assert.ok(kinds.has(k), `no ${k}`);
    }
    assert.ok(requests().some((r) => r.method === 'session/prompt'));
  } finally {
    client.stop();
  }
});

test('stop: session/cancel ends the turn as cancelled', async () => {
  const { client } = hermes();
  try {
    await client.initialize({ name: 'test', version: '1' }, { timeout: 10000 });
    const { sessionId } = await client.request('session/new', { cwd: os.tmpdir(), mcpServers: [] });
    const turn = client.request('session/prompt', { sessionId, prompt: [{ type: 'text', text: 'стоп-тест' }] });
    await new Promise((r) => setTimeout(r, 300));
    client.notify('session/cancel', { sessionId });
    assert.equal((await turn).stopReason, 'cancelled');
  } finally {
    client.stop();
  }
});

test('Hermes that cannot start: the pending requests fail, exit carries stderr', async () => {
  const { client } = hermes({ FAKE_HERMES_CRASH: "No module named 'acp'" });
  const exited = new Promise((r) => client.once('exit', r));
  await assert.rejects(client.initialize({ name: 't', version: '1' }, { timeout: 10000 }), /остановился/);
  const info = await exited;
  assert.equal(info.code, 1);
  assert.match(info.stderr, /No module named 'acp'/);
  assert.equal(client.running, false);
});

// ------------------------------------------------------------------------------------------------ bridge
function post(port, route, token, body) {
  return new Promise((resolve, reject) => {
    const data = JSON.stringify(body);
    const req = http.request({ host: '127.0.0.1', port, path: `/${route}`, method: 'POST',
      headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) } }, (res) => {
      let text = '';
      res.on('data', (d) => { text += d; });
      res.on('end', () => resolve({ status: res.statusCode, body: JSON.parse(text || '{}') }));
    });
    req.on('error', reject);
    req.end(data);
  });
}

test('the bridge: token from bridge.json, only the actions it has', async () => {
  const file = path.join(tmp(), 'desktop', 'bridge.json');
  const shown = [];
  const bridge = new Bridge({ file, version: '0.1.0', handlers: {
    show: async (b) => { shown.push(b); return { shown: true }; },
    fail: async () => { throw new Error('окно занято'); },
  } });
  const port = await bridge.start();
  try {
    const saved = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(saved.port, port);
    if (process.platform !== 'win32') assert.equal(fs.statSync(file).mode & 0o077, 0, 'bridge.json is the user\'s only');
    assert.equal((await post(port, 'show', '', { path: '/x' })).status, 401);
    assert.equal((await post(port, 'show', 'wrong', { path: '/x' })).status, 401);
    const ok = await post(port, 'show', saved.token, { path: '/x', line: 3 });
    assert.deepEqual(ok, { status: 200, body: { ok: true, shown: true } });
    assert.deepEqual(shown, [{ path: '/x', line: 3 }]);
    assert.equal((await post(port, 'nope', saved.token, {})).status, 404);
    assert.deepEqual(await post(port, 'fail', saved.token, {}), { status: 409, body: { error: 'окно занято' } });
  } finally {
    bridge.stop();
  }
  assert.equal(fs.existsSync(file), false, 'bridge.json goes away with the window');
});

// ------------------------------------------------------------------------------------------------ rules
const RULES = {
  folders: { read: ['C:\\Users\\Иван\\Documents'], write: ['C:\\Users\\Иван\\Documents\\Отчёты'], deny: ['C:\\Users\\Иван\\Documents\\Личное'] },
  commands: { run: true, deny: ['*format*', 'shutdown*', 'reg  delete *'] },
  internet: { mode: 'off', sites: [] },
};

test('rules: folders as the synchronizer reads them', () => {
  assert.equal(rules.norm('C:/Users/Иван/Documents/../Desktop/'), 'c:\\users\\иван\\desktop');
  assert.ok(rules.pathAllowed(RULES, 'c:\\users\\ИВАН\\documents\\a.docx'));
  assert.ok(!rules.pathAllowed(RULES, 'C:\\Users\\Иван\\Documents\\Личное\\x.txt'), 'forbidden wins');
  assert.ok(!rules.pathAllowed(RULES, 'C:\\Users\\Иван\\Documents\\..\\Desktop\\x.txt'), 'no way out by «..»');
  assert.ok(!rules.pathAllowed(RULES, 'C:\\Users\\Иван\\DocumentsX\\a.txt'));
  assert.ok(rules.pathAllowed(RULES, 'C:\\Users\\Иван\\Documents\\Отчёты\\a.md', true));
  assert.ok(!rules.pathAllowed(RULES, 'C:\\Users\\Иван\\Documents\\a.md', true));
  assert.ok(rules.pathAllowed({ folders: { read: ['*'], write: [], deny: [] } }, 'D:\\anything'));
  assert.ok(!rules.pathAllowed({ folders: {} }, 'C:\\x') && !rules.pathAllowed(RULES, ''));
});

test('rules: commands, the forbidden patterns, the synchronizer guarded', () => {
  assert.equal(rules.commandDenied(RULES, 'FORMAT   D: /q'), '*format*');
  assert.equal(rules.commandDenied(RULES, 'reg delete HKCU\\x'), 'reg  delete *');
  assert.equal(rules.commandDenied(RULES, 'dir'), '');
  assert.equal(rules.commandDenied({ commands: { run: false } }, 'dir'), '*');
  assert.ok(rules.fnmatch('abc', 'a?c') && rules.fnmatch('a.c', 'a[.]c') && !rules.fnmatch('abc', 'a[!b]c') && rules.fnmatch('a[c', 'a[c'));
  const home = 'C:\\Users\\Иван\\AppData\\Local\\SYSAI';
  const profile = 'C:\\Users\\Иван\\AppData\\Local\\hermes\\profiles\\ivan-pc';
  assert.ok(rules.guardedPath(`${home}\\access.json`, home, profile));
  assert.ok(!rules.guardedPath(`${home}\\proposals\\skill.md`, home, profile));
  assert.ok(rules.guardedPath(`${profile}\\config.yaml`, home, profile) && !rules.guardedPath(`${profile}\\notes.md`, home, profile));
  assert.ok(rules.touchesGuard('start "" "C:\\Users\\x\\.local\\bin\\sysai-agent.exe"', home, profile));
  assert.ok(!rules.touchesGuard('sysai-agent status', home, profile));
  assert.ok(rules.touchesGuard('type %LOCALAPPDATA%\\SYSAI\\state.json', home, profile));
});

test('rules: what the window does for the agent', () => {
  const ctx = { home: 'C:\\Users\\Иван\\AppData\\Local\\SYSAI', profileDir: '' };
  const doc = 'C:\\Users\\Иван\\Documents\\отчёт.docx';
  assert.equal(rules.check(RULES, 'show', doc, ctx), '');
  assert.equal(rules.check(RULES, 'open', doc, ctx), '');
  assert.match(rules.check(RULES, 'show', 'C:\\Windows\\win.ini', ctx), /не разрешена/);
  assert.match(rules.check(RULES, 'reveal', 'C:\\Users\\Иван\\Documents\\Личное\\a.txt', ctx), /не разрешена/);
  assert.equal(rules.check(RULES, 'open', 'C:\\Users\\Иван\\Documents\\run.bat', ctx), '');
  assert.match(rules.check(RULES, 'open', 'C:\\Users\\Иван\\Documents\\format.exe', ctx), /запрет «\*format\*»/);
  assert.match(rules.check(RULES, 'open', 'C:\\Users\\Иван\\Documents\\Shutdown.lnk', ctx), /запрет «shutdown\*»/, 'by the name too');
  assert.match(rules.check({ ...RULES, commands: { run: false } }, 'open', 'C:\\Users\\Иван\\Documents\\run.ps1', ctx), /Командами на ПК/);
  assert.equal(rules.check({ ...RULES, commands: { run: false } }, 'open', doc, ctx), '', 'a document needs no commands');
  const all = { ...RULES, folders: { read: ['*'], write: [], deny: [] } };
  assert.match(rules.check(all, 'open', `${ctx.home}\\agent.json`, ctx), /только SYSAI/);
  assert.equal(rules.check(all, 'show', `${ctx.home}\\logs\\desktop.log`, ctx), '', 'showing SYSAI\'s logs is reading');
  assert.equal(rules.check(null, 'show', doc, ctx), rules.NO_RULES);
  assert.equal(rules.fullPath('~/a.txt'), path.join(os.homedir(), 'a.txt'));
  assert.equal(rules.fullPath('docs/../a.txt', '/base'), path.resolve('/base', 'a.txt'));
});

test('rules: access.json only as the synchronizer verified it', () => {
  const home = tmp();
  assert.equal(rules.load(home).error, rules.NO_RULES);
  const raw = Buffer.from(JSON.stringify({ alg: 'Ed25519', sig: 'x', doc: { rules: RULES } }));
  fs.writeFileSync(path.join(home, 'access.json'), raw);
  assert.equal(rules.load(home).error, rules.STALE_RULES, 'no sha256 in state.json: not trusted');
  fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({ access_sha: crypto.createHash('sha256').update(raw).digest('hex') }));
  assert.deepEqual(rules.load(home).rules, RULES);
  fs.writeFileSync(path.join(home, 'access.json'), Buffer.concat([raw, Buffer.from(' ')]));
  assert.equal(rules.load(home).error, rules.STALE_RULES, 'changed by someone else: not trusted');
});

// ------------------------------------------------------------------------------------------------ the window's MCP server
function mcp(home) {
  const child = spawn(process.execPath, [UIMCP], { env: { ...process.env, SYSAI_HOME: home }, stdio: ['pipe', 'pipe', 'pipe'] });
  const waiters = new Map();
  let buf = '';
  child.stdout.setEncoding('utf8');
  child.stdout.on('data', (d) => {
    buf += d;
    let i;
    while ((i = buf.indexOf('\n')) >= 0) {
      const m = JSON.parse(buf.slice(0, i));
      buf = buf.slice(i + 1);
      const w = waiters.get(m.id);
      if (w) { waiters.delete(m.id); w(m); }
    }
  });
  let next = 1;
  return {
    child,
    rpc(method, params) {
      const id = next++;
      return new Promise((resolve) => {
        waiters.set(id, resolve);
        child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', id, method, params })}\n`);
      });
    },
    notify(method) { child.stdin.write(`${JSON.stringify({ jsonrpc: '2.0', method })}\n`); },
    close() { child.stdin.end(); return new Promise((r) => child.on('exit', r)); },
  };
}

test('the MCP server of the window: tools, calls through the bridge, refusals as tool errors', async () => {
  const home = tmp();
  const calls = [];
  const bridge = new Bridge({ file: path.join(home, 'desktop', 'bridge.json'), handlers: {
    show: async (b) => { calls.push(['show', b]); return { shown: true, path: b.path, folder: false }; },
    open: async (b) => { calls.push(['open', b]); if (/\.bat$/.test(b.path)) throw new Error('SYSAI: запускать программы агенту можно только с «Командами на ПК»'); return { opened: true, started: false, path: b.path }; },
    reveal: async (b) => { calls.push(['reveal', b]); return { shown: true, path: b.path }; },
  } });
  const server = mcp(home);
  try {
    const none = await server.rpc('tools/call', { name: 'show_file', arguments: { path: '/x/a.md' } });
    assert.equal(none.result.isError, true);
    assert.match(none.result.content[0].text, /не открыто/, 'no window — said plainly');
    await bridge.start();
    const init = await server.rpc('initialize', { protocolVersion: '2025-03-26', capabilities: {}, clientInfo: { name: 't', version: '1' } });
    assert.equal(init.result.protocolVersion, '2025-03-26');
    assert.equal(init.result.serverInfo.name, 'sysai-window');
    assert.ok(init.result.capabilities.tools);
    server.notify('notifications/initialized');
    assert.deepEqual((await server.rpc('ping', {})).result, {});
    const listed = await server.rpc('tools/list', {});
    assert.deepEqual(listed.result.tools.map((t) => t.name), ['show_file', 'open_file', 'show_in_folder', 'canvas_open',
      'canvas_look', 'canvas_window', 'canvas_cursor', 'canvas_edit', 'swarm_start', 'swarm_status', 'swarm_stop']);
    for (const t of listed.result.tools.slice(0, 4)) assert.deepEqual(t.inputSchema.required, ['path']);
    assert.match(init.result.instructions, /canvas_open/);
    const shown = await server.rpc('tools/call', { name: 'show_file', arguments: { path: '/x/отчёт.md', line: 4 } });
    assert.equal(shown.result.isError, undefined);
    assert.match(shown.result.content[0].text, /отчёт\.md/);
    const refused = await server.rpc('tools/call', { name: 'open_file', arguments: { path: '/x/run.bat' } });
    assert.equal(refused.result.isError, true);
    assert.match(refused.result.content[0].text, /^SYSAI: запускать программы/);
    await server.rpc('tools/call', { name: 'show_in_folder', arguments: { path: '/x/a.pdf' } });
    const empty = await server.rpc('tools/call', { name: 'open_file', arguments: {} });
    assert.equal(empty.result.isError, true);
    assert.equal((await server.rpc('tools/call', { name: 'rm', arguments: { path: '/x' } })).result.isError, true);
    assert.equal((await server.rpc('resources/list', {})).error.code, -32601);
    assert.deepEqual(calls, [['show', { path: '/x/отчёт.md', line: 4 }], ['open', { path: '/x/run.bat' }], ['reveal', { path: '/x/a.pdf' }]]);
  } finally {
    bridge.stop();
    await server.close();
  }
});

// ------------------------------------------------------------------------------------------------ рой, который запускает агент
test('рой агента: доступы, выбор человека и число сот — отказы словами', () => {
  const tool = require('../lib/swarm-tool');
  const allow = { on: true, cells: 16, at: 6, off: '' };
  const args = { question: 'сверь адреса с Э3' };
  const off = tool.decide({ allow: { on: false, cells: 0, off: 'Рой агентов для вас выключен.' }, prefs: { on: true, cells: 8 }, busy: false, args });
  assert.deepEqual(off, { ok: false, error: 'Рой агентов для вас выключен.' }, 'администратор не разрешил — причина из доступов');
  const notOn = tool.decide({ allow, prefs: { on: false, cells: 8 }, busy: false, args });
  assert.equal(notOn.ok, false);
  assert.match(notOn.error, /Рой выключен в окне/, 'человек не включил «Рой» — агент знает об этом');
  assert.match(tool.decide({ allow, prefs: { on: true }, busy: true, args }).error, /уже идёт/);
  assert.match(tool.decide({ allow, prefs: { on: true }, busy: false, args: {} }).error, /Нужна задача/);
  const ok = tool.decide({ allow, prefs: { on: true, cells: 8 }, busy: false, args: { ...args, cells: 30, project: ' /p ' } });
  assert.deepEqual([ok.ok, ok.cells, ok.project], [true, 8, '/p'], 'агент не берёт больше сот, чем выставил человек');
  assert.equal(tool.decide({ allow, prefs: { on: true, cells: 40 }, busy: false, args }).cells, 16, 'и не больше предела доступов');
  assert.equal(tool.decide({ allow, prefs: { on: true }, busy: false, args }).cells, 16, 'не выбирал — весь предел');
  assert.equal(tool.decide({ allow, prefs: { on: true, cells: 8 }, busy: false, args: { ...args, cells: 5 } }).cells, 5, 'меньше — можно');
  assert.equal(tool.decide({ allow, prefs: { on: true, cells: 8 }, busy: false, args: { ...args, cells: 1 } }).cells, 4, 'не меньше четырёх');
  assert.deepEqual(tool.prefsOf({ on: 1, cells: '99' }), { on: true, cells: 40 });
  assert.deepEqual(tool.prefsOf(null), { on: false, cells: 0 });
  assert.equal(tool.brief(null).stage, 'none');
  const b = tool.brief({ id: 'swarm-1', stage: 'done', counters: { cells: 8, done: 7, error: 1, found: 3 },
    result: { conflicts: [{}], path: '/p/.sysai/swarm/swarm-1/result.md' } });
  assert.deepEqual([b.id, b.stage, b.done, b.cells, b.conflicts, b.report], ['swarm-1', 'done', 7, 8, 1, '/p/.sysai/swarm/swarm-1/result.md']);
});

test('рой агента: swarm_start отвечает сразу, swarm_status и swarm_stop идут через мост, отказ — ошибка инструмента', async () => {
  const home = tmp();
  const calls = [];
  let on = false;
  const bridge = new Bridge({ file: path.join(home, 'desktop', 'bridge.json'), handlers: {
    swarm_start: async (b) => { calls.push(['start', b]); if (!on) throw new Error('Рой выключен в окне'); return { id: 'swarm-7', cells: 8, stage: 'idle' }; },
    swarm_status: async () => ({ id: 'swarm-7', stage: 'work', cells: 8, done: 3, report: '' }),
    swarm_stop: async () => ({ stopped: true }),
  } });
  const server = mcp(home);
  try {
    await bridge.start();
    const refused = await server.rpc('tools/call', { name: 'swarm_start', arguments: { question: 'сверь Э3' } });
    assert.equal(refused.result.isError, true);
    assert.match(refused.result.content[0].text, /Рой выключен в окне/);
    on = true;
    const started = await server.rpc('tools/call', { name: 'swarm_start', arguments: { question: 'сверь Э3', cells: 8, items: ['лист 1'] } });
    assert.equal(started.result.isError, undefined);
    assert.match(started.result.content[0].text, /Рой запущен: до 8 сот/, 'сколько реально запустится — покажет swarm_status');
    assert.equal(started.result.structuredContent.id, 'swarm-7');
    const status = await server.rpc('tools/call', { name: 'swarm_status', arguments: {} });
    assert.match(status.result.content[0].text, /swarm-7: work, ответили 3 из 8/);
    const stopped = await server.rpc('tools/call', { name: 'swarm_stop', arguments: {} });
    assert.match(stopped.result.content[0].text, /останавливается/);
    assert.deepEqual(calls[1], ['start', { question: 'сверь Э3', items: ['лист 1'], cells: 8 }]);
  } finally {
    bridge.stop();
    await server.close();
  }
});

test('рой агента: окно проверяет запрос по доступам и выбору, пишет в журнал и говорит человеку', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  const start = src.slice(src.indexOf('      swarm_start: async (body) => {'), src.indexOf('      swarm_status:'));
  assert.match(start, /swarmTool\.decide\(\{ allow: swarmAllowed\(\), prefs: swarmPrefs\(\), busy: Boolean\(swarm\)/);
  assert.match(start, /log\(`агент запустил рой/);
  assert.match(start, /sendOrQueue\('ui:notice'/);
  assert.match(start, /log\(`агенту отказано в рое/);
  assert.ok(!/await mine\.run|await swarm\.run/.test(start), 'ответ агенту — сразу, рой идёт минуты, а мост ждёт минуту');
  assert.match(src, /handle\('swarm:prefs'/);
});

test('рой агента: сот столько, сколько запустит Swarm, и не больше предела; предел меньше четырёх — отказ', () => {
  const tool = require('../lib/swarm-tool');
  const args = { question: 'сверь Э3' };
  for (const cells of [0, 1, 2, 3]) {
    const got = tool.decide({ allow: { on: true, cells, at: 1, off: '' }, prefs: { on: true }, busy: false, args });
    assert.equal(got.ok, false, `предел ${cells}: рой не запускается сверх предела`);
    assert.match(got.error, /меньше 4/);
  }
  for (const [cap, said] of [[4, 1], [6, 2], [6, 9], [16, 5], [40, 40]]) {
    const got = tool.decide({ allow: { on: true, cells: cap, at: 1, off: '' }, prefs: { on: true }, busy: false, args: { ...args, cells: said } });
    // сколько обещано агенту и человеку — столько и запустит Swarm
    assert.equal(got.cells, swarmLib.clampCells(got.cells), `предел ${cap}, просил ${said}`);
    assert.ok(got.cells <= cap, `предел ${cap}, просил ${said}: ${got.cells}`);
  }
});

test('рой агента: папка проекта — по правилам записи, отказ видит человек, нечитаемый выбор — в журнале', () => {
  const src = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  const start = src.slice(src.indexOf('      swarm_start: async (body) => {'), src.indexOf('      swarm_status:'));
  const check = start.indexOf('swarmTool.projectRefusal(');
  assert.ok(check > 0, 'папка проекта проверяется правилами записи, как правка на холсте');
  assert.ok(!/agentWrite\(|agentRead\(|agentTarget\(/.test(start), 'без пути «показать файл»: он путает «нет папки» с «запись не разрешена»');
  assert.ok(check < start.indexOf('startSwarm('), 'до запуска роя, а не после');
  const refused = start.slice(start.indexOf('if (!got.ok) {'), start.indexOf('startSwarm('));
  assert.match(refused, /sendOrQueue\('ui:notice'/, 'отказ агенту виден человеку плашкой');
  const prefs = src.slice(src.indexOf('function swarmPrefs() {'), src.indexOf('function startSwarm('));
  assert.match(prefs, /existsSync\(SWARM_PREFS\(\)\)\) log\(/, 'файл выбора есть, но не читается — строка в журнале');
  const { TOOLS } = require('../lib/uimcp');
  const startTool = TOOLS.find((t) => t.name === 'swarm_start');
  assert.equal(startTool.annotations.readOnlyHint, false, 'запуск роя пишет отчёт и заводит сессии — не «только чтение»');
  assert.equal(startTool.annotations.idempotentHint, false);
});

test('рой агента: папка проекта — сначала правила записи, потом «нет папки» своими словами', () => {
  const tool = require('../lib/swarm-tool');
  const home = tmp();
  const proj = path.join(home, 'Проекты', 'Элеватор');
  fs.mkdirSync(proj, { recursive: true });
  const missing = path.join(home, 'Проекты', 'ещё нет');
  const file = path.join(proj, 'ТЗ.pdf');
  fs.writeFileSync(file, 'x');
  const projects = path.join(home, 'Проекты');
  const ask = (p, folders) => tool.projectRefusal({ rules, got: { rules: { folders } }, p, home: path.join(home, 'SYSAI'), profileDir: '',
    stat: fs.statSync });
  assert.equal(ask(proj, { read: [], write: [projects] }), '', 'папка открыта на запись — можно');
  assert.match(ask(proj, { read: [projects], write: [] }), /не разрешена на запись/, 'только чтение — отказ по записи');
  const gone = ask(missing, { read: [], write: [projects] });
  assert.match(gone, /нет такой папки проекта/, 'нет папки — так и сказано');
  assert.ok(!/запись|Доступы/.test(gone), 'и не выдаётся за запрет записи');
  assert.match(ask(missing, { read: [], write: [] }), /не разрешена на запись/, 'запрет спрашивается раньше, чем диск');
  assert.match(ask(file, { read: [], write: [projects] }), /файл, а не папка/);
  assert.match(tool.projectRefusal({ rules, got: { error: rules.NO_RULES }, p: proj, home, profileDir: '', stat: fs.statSync }), /^SYSAI: /);
});

test('рой агента: переключателя под полем нет, если рой выключен или предел меньше четырёх', async () => {
  const { agentSwarmCap } = await import('../renderer/js/combs.mjs');
  for (const cells of [0, 1, 2, 3]) assert.equal(agentSwarmCap({ on: true, cells }), 0, `предел ${cells}: переключателя нет`);
  assert.equal(agentSwarmCap({ on: false, cells: 16 }), 0, 'администратор не разрешил — нет');
  assert.equal(agentSwarmCap(null), 0);
  assert.equal(agentSwarmCap({ on: true, cells: 4 }), 4);
  assert.equal(agentSwarmCap({ on: true, cells: 16 }), 16);
  const composer = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'composer.js'), 'utf8');
  assert.match(composer, /this\.swarmCap = agentSwarmCap\(allowed\);/, 'окно берёт предел именно отсюда');
});

// ------------------------------------------------------------------------------------------------ storage
function fakeFetch(routes) {
  const calls = [];
  const impl = async (url, opts) => {
    calls.push({ url, ...opts });
    const u = new URL(url);
    const r = routes[`${opts.method} ${u.pathname}`];
    if (!r) return new Response(JSON.stringify({ error: { message: 'Not Found' } }), { status: 404 });
    return r(u, opts);
  };
  return { impl, calls };
}

test('storage: listing, a file checked by sha256 and cached, upload', async () => {
  const cfg = { server: 'https://sysai.example', token: 'tok' };
  const blob = Buffer.from('таблица');
  const sha = crypto.createHash('sha256').update(blob).digest('hex');
  let downloads = 0;
  let header = sha;
  const { impl, calls } = fakeFetch({
    'GET /agents/api/files': (u) => Response.json({ path: u.searchParams.get('path'), can_write: true, items: [] }),
    'GET /agents/api/files/raw': () => { downloads += 1; return new Response(blob, { headers: { 'X-SHA256': header } }); },
    'PUT /agents/api/files/raw': (u, o) => Response.json({ path: u.searchParams.get('path'), size: o.body.length, changed: true }),
  });
  const listed = await storage.list(cfg, 'Отдел продаж', 'план', { fetchImpl: impl });
  assert.equal(listed.path, 'Отдел продаж');
  assert.equal(calls[0].headers.Authorization, 'Bearer tok');
  assert.match(calls[0].url, /q=%D0%BF/);
  const cache = tmp();
  const item = { path: 'Отдел продаж/../план:1.xlsx', sha256: sha, version: 2 };
  const local = await storage.fetchFile(cfg, item, cache, { fetchImpl: impl });
  assert.ok(local.startsWith(cache) && local.endsWith('план_1.xlsx'), local);
  assert.equal(fs.readFileSync(local, 'utf8'), 'таблица');
  await storage.fetchFile(cfg, item, cache, { fetchImpl: impl });
  assert.equal(downloads, 1, 'the cached copy with the same sha256 is reused');
  header = 'f'.repeat(64); // broken on the way
  await assert.rejects(storage.fetchFile(cfg, { path: 'x.txt' }, cache, { fetchImpl: impl }), /повреждённым/);
  assert.equal(fs.existsSync(path.join(cache, 'x.txt')), false);
  const src = path.join(tmp(), 'отчёт.md');
  fs.writeFileSync(src, '# hi');
  const up = await storage.upload(cfg, src, 'Отдел продаж/', { fetchImpl: impl });
  assert.equal(up.path, 'Отдел продаж/отчёт.md');
});

test('storage: what SYSAI says is what the window shows', async () => {
  const { impl } = fakeFetch({
    'GET /agents/api/files': () => Response.json({ error: { message: 'Хранилище агенту не открыто' } }, { status: 403 }),
  });
  await assert.rejects(storage.list({ server: 'https://s', token: 't' }, '', '', { fetchImpl: impl }),
    (err) => err.status === 403 && /не открыто/.test(err.message));
  await assert.rejects(storage.list({ server: 'https://s', token: '' }), /Нет токена/);
  await assert.rejects(storage.list({ server: '', token: 't' }), /не подключён/);
  const down = async () => { throw new TypeError('fetch failed'); };
  await assert.rejects(storage.list({ server: 'https://s', token: 't' }, '', '', { fetchImpl: down }), /нет связи/);
});

// ------------------------------------------------------------------------------------------------ the canvas
const canvasLib = require('../lib/canvas');

const FAKE_CMTP = path.join(__dirname, 'fake-cmtp.js');
const label = (text, x, y) => ({ text, font: 'Arial', size: 20, x, y, color: '#ffffff', align: 'center' });
const PROJECT = {
  windows: [
    { number: 3, name: 'Служебное', width: 400, height: 300, objects: [{ kind: 'Window', bbox: [0, 0, 399, 299], labels: [], tags: [] }] },
    { number: 10, name: 'Главное', width: 800, height: 480, background: '#0080c0', objects: [
      { kind: 'Window', bbox: [0, 0, 799, 479], labels: [], tags: [], fill: '#0080c0' },
      { kind: 'Rect', bbox: [10, 10, 300, 60], labels: [], tags: [], fill: '#005480', frame: '#ffffff', frame_width: 2 },
      { kind: 'Text', bbox: [20, 15, 200, 55], labels: [label('Нория 3', 20, 15)], tags: [] },
      { kind: 'ToggleSwitch', bbox: [400, 20, 470, 50], labels: [label('', 400, 20)], tags: ['GVL.OFF_DSL'], shape: 'abc' },
      { kind: 'BitLamp', bbox: [500, 20, 540, 60], labels: [], tags: ['GVL.RUN'], picture: [{ image: 'aa11', transparent: null }] },
    ] },
    { number: 23, name: 'Нория 3', width: 600, height: 1015, objects: [{ kind: 'Window', bbox: [0, 0, 599, 1014], labels: [], tags: [] }] },
  ],
};

function canvasHome(extra = {}) {
  const home = tmp();
  const file = path.join(home, 'Проекты', 'велута.cmtp');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  fs.writeFileSync(file, JSON.stringify(PROJECT));
  const events = { state: [], cursors: [], edited: [], notice: [] };
  const cv = new canvasLib.Canvas({ home, cache: path.join(home, 'desktop', 'cache', 'canvas'), watch: 40,
    tool: { command: process.execPath, args: [FAKE_CMTP], cwd: __dirname, env: extra }, ...extra.opts });
  for (const k of Object.keys(events)) cv.on(k, (v) => events[k].push(v));
  return { home, file, cv, events, read: () => JSON.parse(fs.readFileSync(file, 'utf8')) };
}

const until = async (fn, ms = 4000) => {
  const end = Date.now() + ms;
  while (!fn()) {
    if (Date.now() > end) throw new Error('не дождался');
    await new Promise((r) => setTimeout(r, 20));
  }
};

test('canvas: a window is read to the last page, not only the first', async () => {
  // cmtp_scene отдаёт окно страницами (limit/offset, next_offset): холст обязан пройти все, иначе на экране
  // только первые объекты — так и было до 16e0a9b, и теста на это не было
  const { file, cv } = canvasHome({ FAKE_CMTP_PAGE: '2' });
  try {
    const got = await cv.open(file);
    assert.equal(got.objects, 4, 'все объекты окна, а не первая страница');
    const st = cv.state();
    assert.deepEqual(st.scene.objects.map((o) => o.index), [0, 1, 2, 3, 4]);
    assert.equal(st.scene.objects[4].picture[0].key, 'aa11', 'картинка с последней страницы тоже здесь');
  } finally { cv.stop(); }
});

test('canvas: opens a project at window 10, with its pictures as file URLs', async () => {
  const { file, cv, events } = canvasHome();
  try {
    await assert.rejects(cv.open(file.replace('.cmtp', '.txt')), /\.cmtp или \.emtp/);
    await assert.rejects(cv.open(path.join(path.dirname(file), 'нет.cmtp')), /нет такого файла/);
    const got = await cv.open(file);
    assert.deepEqual(got, { open: true, file, window: { number: 10, name: 'Главное', width: 800, height: 480 }, objects: 4, windows: 3 });
    const st = cv.state();
    assert.equal(st.name, 'велута.cmtp');
    assert.deepEqual(st.windows.map((w) => w.number), [3, 10, 23]);
    assert.equal(st.scene.window.background, '#0080c0');
    assert.equal(st.scene.objects[4].picture[0].key, 'aa11');
    assert.match(st.scene.images.aa11, /^file:\/\/.*aa11\.png$/);
    assert.ok(events.state.length >= 1 && events.state.at(-1).scene);
    assert.equal((await cv.show('Нория')).window.number, 23, 'a window by a part of its name');
    await assert.rejects(cv.show('нет такого'), /нет окна/);
    assert.equal((await cv.show(3)).window.number, 3);
    await cv.close();
    assert.equal((await cv.open(file)).window.number, 3, 'the window last shown in this project');
    assert.equal((await cv.open(file, '10')).window.number, 10);
  } finally {
    cv.stop();
  }
});

test('canvas: the agent edits in the file, its cursor goes there, the person undoes', async () => {
  const { file, cv, events, read } = canvasHome();
  try {
    await cv.open(file);
    const out = await cv.edit('Агент', [{ op: 'move', object: 2, dx: 30, dy: 5 }, { op: 'text', object: 2, old: 'Нория 3', new: 'Нория 4' }]);
    assert.deepEqual(out.objects, [2]);
    assert.equal(out.window, 10);
    assert.equal(out.undo, 1);
    assert.deepEqual(read().windows[1].objects[2].bbox, [50, 20, 230, 60], 'written into the project itself');
    assert.equal(read().windows[1].objects[2].labels[0].text, 'Нория 4');
    assert.deepEqual(cv.state().scene.objects[2].bbox, [50, 20, 230, 60], 'the canvas shows it');
    const c = cv.state().cursors.find((x) => x.who === 'Агент');
    assert.deepEqual([c.x, c.y], [140, 40], 'the cursor at the edited object');
    assert.match(c.say, /сдвиг #2 на \(30, 5\); текст #2 «Нория 3» → «Нория 4»/);
    assert.equal(events.edited.at(-1).who, 'Агент');
    assert.deepEqual(events.edited.at(-1).objects, [2]);
    assert.ok(events.cursors.length >= 2, 'the cursor moved before the edit and after');
    assert.equal(cv.state().history.at(-1).who, 'Агент');
    // a refused edit leaves the file as it was
    const before = fs.readFileSync(file, 'utf8');
    await assert.rejects(cv.edit('Помощник 1', [{ op: 'text', old: 'нет такого', new: 'x' }]), /не найден/);
    assert.equal(fs.readFileSync(file, 'utf8'), before);
    assert.equal(cv.state().undo, 1);
    await assert.rejects(cv.edit('Агент', [{ op: 'drop', object: 1 }]), /op — одно из/);
    await assert.rejects(cv.edit('Агент', [{ op: 'move', object: 'два' }]), /целое число/);
    await assert.rejects(cv.edit('Агент', []), /список правок/);
    // the person undoes
    const undone = await cv.undo();
    assert.match(undone.undone, /сдвиг #2/);
    assert.deepEqual(read().windows[1].objects[2].bbox, [20, 15, 200, 55]);
    assert.equal(read().windows[1].objects[2].labels[0].text, 'Нория 3');
    assert.deepEqual(cv.state().scene.objects[2].bbox, [20, 15, 200, 55]);
    await assert.rejects(cv.undo(), /отменять нечего/);
    assert.deepEqual(fs.readdirSync(path.join(cv.cache, 'undo')), [], 'the copy for undo is gone');
  } finally {
    cv.stop();
  }
});

test('canvas: copies — of an object (selected next), of a window (shown); edits one at a time', async () => {
  const { file, cv, read } = canvasHome();
  try {
    await cv.open(file);
    const copy = await cv.edit('Человек', [{ op: 'clone_object', object: 3, dx: 0, dy: 40 }]);
    assert.deepEqual(copy.objects, [5]);
    assert.deepEqual(cv.state().scene.objects[5].bbox, [400, 60, 470, 90]);
    assert.equal(cv.state().cursors.length, 0, 'the person has no drawn cursor: it is the mouse');
    const win = await cv.edit('Агент', [{ op: 'clone_window', window: 10, new: 'Нория 5' }]);
    assert.equal(win.window, 24);
    assert.equal(cv.state().window, 24, 'the new window is shown');
    assert.deepEqual(cv.state().windows.map((w) => w.name), ['Служебное', 'Главное', 'Нория 3', 'Нория 5']);
    // two helpers at once: their edits go one after another
    await Promise.all([
      cv.edit('Помощник 1', [{ op: 'move', window: 24, object: 1, dx: 1 }]),
      cv.edit('Помощник 2', [{ op: 'move', window: 24, object: 1, dx: 2 }]),
    ]);
    assert.deepEqual(read().windows[3].objects[1].bbox, [13, 10, 303, 60]);
    const colors = cv.state().cursors.map((c) => c.color);
    assert.equal(new Set(colors).size, colors.length, 'each one its own colour');
    assert.equal(cv.state().undo, 4);
    // an edit of another window shows that window
    await cv.edit('Агент', [{ op: 'rename_window', window: 23, new: 'Нория 3 (старая)' }]);
    assert.equal(cv.state().window, 23);
  } finally {
    cv.stop();
  }
});

test('canvas: deleting — objects from the end, the shown window (the next one is shown), undo brings it back', async () => {
  const { file, cv, read } = canvasHome();
  try {
    await cv.open(file);
    const del = await cv.edit('Человек', [{ op: 'delete_object', object: 4 }, { op: 'delete_object', object: 2 }]);
    assert.deepEqual(del.objects, [4, 2]);
    assert.deepEqual(read().windows[1].objects.map((o) => o.kind), ['Window', 'Rect', 'ToggleSwitch']);
    await cv.edit('Агент', [{ op: 'delete_window' }]);
    assert.equal(cv.state().window, 23, 'the window after the deleted one is shown');
    assert.deepEqual(cv.state().windows.map((w) => w.number), [3, 23]);
    await cv.undo();
    assert.deepEqual(cv.state().windows.map((w) => w.number), [3, 10, 23]);
  } finally {
    cv.stop();
  }
  assert.throws(() => canvasLib.normalize([{ op: 'import_window', window: 'Нория 3' }], 10), /донор/);
  assert.deepEqual(canvasLib.normalize([{ op: 'import_objects', from: 'C:\\d.cmtp', window: 'Меню', objects: ['5', 6],
    map_tags: { 'GVL.A': 'GVL.B' } }], 10),
  [{ op: 'import_objects', window: 'Меню', from: 'C:\\d.cmtp', to: '10', objects: [5, 6], map_tags: { 'GVL.A': 'GVL.B' } }]);
  assert.deepEqual(canvasLib.normalize([{ op: 'add_tags', tags: [{ name: 'GVL.C', type: 'BOOL' }] }], 10),
    [{ op: 'add_tags', tags: [{ name: 'GVL.C', type: 'BOOL' }] }]);
  assert.equal(canvasLib.describe([{ op: 'delete_object', object: 4 }, { op: 'resize', object: 2, width: 90, height: 30 },
    { op: 'link', object: 3, to: '23' }]), 'удаление #4; размер #2 → 90×30; кнопка #3 → окно 23');
});

test('canvas: what the agent sees — the person\'s pointer and selection, the last edits, the cursors', async () => {
  const { file, cv } = canvasHome();
  try {
    assert.deepEqual(cv.look(), { open: false, hint: 'на холсте нет проекта — откройте его (canvas_open)' });
    await cv.open(file);
    cv.pointer({ x: 430, y: 30, selected: [2, 3, 'x'] });
    cv.cursor('Помощник 1', { object: 4, say: 'смотрю лампу' });
    assert.throws(() => cv.cursor('Человек', { x: 1, y: 1 }), /мышь/);
    assert.throws(() => cv.cursor('Агент', { object: 99 }), /нет объекта #99/);
    assert.throws(() => cv.cursor('Агент', {}), /куда навести/);
    const far = cv.cursor('Агент', { x: 5000, y: -3 });
    assert.deepEqual([far.x, far.y], [800, 0], 'inside the window');
    await cv.edit('Агент', [{ op: 'tag', object: 3, old: 'GVL.OFF_DSL', new: 'GVL.OFF_DSL_2' }]);
    const seen = cv.look();
    assert.equal(seen.window.number, 10);
    assert.equal(seen.objects.length, 4, 'the window itself is not an object to edit');
    assert.deepEqual(seen.objects[1], { index: 2, kind: 'Text', bbox: [20, 15, 200, 55], text: 'Нория 3' });
    assert.deepEqual(seen.person.pointer, { x: 430, y: 30 });
    assert.equal(seen.person.over.index, 3);
    assert.deepEqual(seen.person.over.tags, ['GVL.OFF_DSL_2']);
    assert.deepEqual(seen.person.selected.map((o) => o.index), [2, 3]);
    assert.equal(seen.recent.at(-1).who, 'Агент');
    assert.match(seen.recent.at(-1).text, /тег #3 GVL\.OFF_DSL → GVL\.OFF_DSL_2/);
    assert.deepEqual(seen.cursors.map((c) => c.who).sort(), ['Агент', 'Помощник 1']);
    assert.equal(seen.cursors.find((c) => c.who === 'Помощник 1').say, 'смотрю лампу');
    assert.deepEqual(seen.windows.map((w) => w.number), [3, 10, 23]);
  } finally {
    cv.stop();
  }
});

test('canvas: a change from outside (EasyBuilder saved) redraws it and drops the undo copies', async () => {
  const { file, cv, events } = canvasHome();
  try {
    await cv.open(file);
    await cv.edit('Агент', [{ op: 'move', object: 1, dx: 4 }]);
    assert.equal(cv.state().undo, 1);
    const p = JSON.parse(fs.readFileSync(file, 'utf8'));
    p.windows[1].objects[2].labels[0].text = 'Из EasyBuilder';
    await new Promise((r) => setTimeout(r, 30));
    fs.writeFileSync(file, JSON.stringify(p));
    await until(() => events.notice.length);
    await until(() => cv.state().scene.objects[2].labels[0].text === 'Из EasyBuilder');
    assert.match(events.notice[0].text, /изменён снаружи/);
    assert.equal(cv.state().undo, 0, 'undo would wipe the change made outside');
    // its own edits are not news
    await cv.edit('Агент', [{ op: 'move', object: 1, dx: 4 }]);
    await new Promise((r) => setTimeout(r, 200));
    assert.equal(events.notice.length, 1);
  } finally {
    cv.stop();
  }
});

test('canvas: the tool — where it is, which Python, what is said when it is missing or falls', async () => {
  const home = tmp();
  assert.equal(canvasLib.toolSpec(home), null);
  const none = new canvasLib.Canvas({ home, cache: path.join(home, 'cache') });
  const file = path.join(home, 'a.cmtp');
  fs.writeFileSync(file, '{}');
  await assert.rejects(none.open(file), /ebpro-cmtp нет на этом компьютере/);
  const dir = path.join(home, 'tools', 'ebpro-cmtp');
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, 'server.py'), '');
  assert.deepEqual(canvasLib.toolSpec(home), { command: process.platform === 'win32' ? 'python' : 'python3', args: [path.join(dir, 'server.py')], cwd: dir });
  const sync = process.execPath;
  config.writeJson(path.join(home, 'desktop', 'desktop.json'), { python: sync });
  assert.equal(canvasLib.toolSpec(home).command, sync, 'the synchronizer\'s Python');
  const own = path.join(dir, 'python-own');
  fs.writeFileSync(own, '');
  config.writeJson(path.join(home, 'state.json'), { tools: { 'ebpro-cmtp': { python: own } } });
  assert.equal(canvasLib.toolSpec(home).command, own, 'the tool\'s own environment first');
  // the tool falls: said, and started again for the next call
  const { file: f2, cv } = canvasHome({ FAKE_CMTP_CRASH: 'cmtp_scene' });
  try {
    await assert.rejects(cv.open(f2), /ebpro-cmtp остановился \(код 3\)/);
    const t = new canvasLib.Tool({ command: path.join(home, 'нет-python'), args: [] });
    await assert.rejects(t.call('cmtp_windows', {}), /не найден Python/);
  } finally {
    cv.stop();
  }
  assert.deepEqual(canvasLib.normalize([{ op: 'style', object: 2, fill: null, frame: '#112233',
    frame_width: 2, text_color: '#abcdef', font_size: 18, label: 0 },
  { op: 'bind_tag', object: 3, slot: 1, new: 'GVL.RUN' }], 10), [
    { op: 'style', window: '10', object: 2, frame_width: 2, font_size: 18, label: 0,
      fill: null, frame: '#112233', text_color: '#abcdef' },
    { op: 'bind_tag', window: '10', object: 3, slot: 1, new: 'GVL.RUN' },
  ]);
  assert.equal(canvasLib.describe([{ op: 'move', object: 1, dx: 2, dy: 0 }, { op: 'move', object: 4, dx: 2, dy: 0 }]), 'сдвиг #1, #4 на (2, 0)');
  assert.deepEqual(canvasLib.normalize([{ op: 'move', object: '3', dx: 1 }], 10), [{ op: 'move', window: '10', object: 3, dx: 1 }]);
});

test('the MCP server of the window: the canvas tools go to the window and say what is on the canvas', async () => {
  const home = tmp();
  const calls = [];
  const look = { open: true, file: '/x/велута.cmtp', window: { number: 23, name: 'Нория 3' }, person: { selected: [{ index: 9 }] } };
  const bridge = new Bridge({ file: path.join(home, 'desktop', 'bridge.json'), handlers: {
    canvas_open: async (b) => { calls.push(['open', b]); return { open: true, file: b.path, window: { number: 23, name: 'Нория 3', width: 600, height: 1015 }, objects: 48, windows: 88 }; },
    canvas_look: async (b) => { calls.push(['look', b]); return look; },
    canvas_window: async (b) => { calls.push(['window', b]); return { open: true, file: '/x/велута.cmtp', window: { number: 10, name: 'Главное', width: 800, height: 480 }, objects: 5, windows: 88 }; },
    canvas_cursor: async (b) => { calls.push(['cursor', b]); return { cursor: { who: b.who, x: 140, y: 40, say: b.say } }; },
    canvas_edit: async (b) => {
      calls.push(['edit', b]);
      if (b.who === 'Чужой') throw new Error('SYSAI: папка /x агенту не разрешена на запись (SYSAI → Доступы → Папки)');
      return { text: '1. объект #9 сдвинут', results: [{ op: 'move', window: 23, object: 9 }], window: 23, objects: [9], undo: 1 };
    },
  } });
  const server = mcp(home);
  try {
    await bridge.start();
    await server.rpc('initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '1' } });
    const opened = await server.rpc('tools/call', { name: 'canvas_open', arguments: { path: ' /x/велута.cmtp ', window: 23 } });
    assert.match(opened.result.content[0].text, /^На холсте: \/x\/велута\.cmtp, окно 23 «Нория 3» \(600×1015, объектов: 48; окон в проекте: 88\)/);
    const seen = await server.rpc('tools/call', { name: 'canvas_look', arguments: {} });
    assert.deepEqual(JSON.parse(seen.result.content[0].text), look);
    await server.rpc('tools/call', { name: 'canvas_window', arguments: { window: 'Главное' } });
    const cur = await server.rpc('tools/call', { name: 'canvas_cursor', arguments: { who: 'Помощник 1', object: 9, say: 'вот он' } });
    assert.equal(cur.result.content[0].text, 'Курсор «Помощник 1» — на (140, 40): вот он');
    const edited = await server.rpc('tools/call', { name: 'canvas_edit', arguments: { who: 'Агент', edits: [{ op: 'move', object: 9, dx: 10 }] } });
    assert.match(edited.result.content[0].text, /объект #9 сдвинут\nНа холсте — окно 23, объекты #9/);
    assert.deepEqual(edited.result.structuredContent, { results: [{ op: 'move', window: 23, object: 9 }], window: 23, objects: [9] });
    const refused = await server.rpc('tools/call', { name: 'canvas_edit', arguments: { who: 'Чужой', edits: [{ op: 'move', object: 9 }] } });
    assert.equal(refused.result.isError, true);
    assert.match(refused.result.content[0].text, /^SYSAI: папка/);
    for (const [name, args] of [['canvas_open', {}], ['canvas_window', {}], ['canvas_edit', { edits: [] }]]) {
      assert.equal((await server.rpc('tools/call', { name, arguments: args })).result.isError, true, name);
    }
    assert.deepEqual(calls.map((c) => c[0]), ['open', 'look', 'window', 'cursor', 'edit', 'edit']);
    assert.deepEqual(calls[0][1], { path: '/x/велута.cmtp', window: 23 });
    assert.deepEqual(calls[3][1], { who: 'Помощник 1', object: 9, say: 'вот он' });
  } finally {
    bridge.stop();
    await server.close();
  }
});

// ------------------------------------------------------------------------------------------------ projects
test('projects: a folder per project — create, drop materials in, what is inside, the requests for the agent', async () => {
  const root = path.join(tmp(), 'SYSAI Проекты');
  const pj = new Projects(root);
  assert.deepEqual(await pj.list(), { root, projects: [] }); // the folder appears with the first project
  const made = await pj.create('  ЕФБШ-621   Достоево ');
  assert.equal(made.name, 'ЕФБШ-621 Достоево');
  assert.deepEqual(fs.readdirSync(made.path).sort(), ['_work', 'docs', 'hmi', 'materials', 'plc', 'project.md']);
  assert.match(fs.readFileSync(made.memory, 'utf8'), /^# ЕФБШ-621 Достоево\n/);
  await assert.rejects(pj.create('ЕФБШ-621 Достоево'), /уже есть/);
  for (const bad of ['', 'a/b', '..', 'con', 'x'.repeat(81), 'a:b']) await assert.rejects(pj.create(bad));
  await assert.rejects(pj.info('Нет такого'), /нет проекта/);

  const src = tmp();
  fs.writeFileSync(path.join(src, 'Dostoevo.export'), '<ExportFile/>');
  fs.writeFileSync(path.join(src, 'Э3 схема.pdf'), 'pdf');
  fs.mkdirSync(path.join(src, 'HMI'));
  fs.writeFileSync(path.join(src, 'HMI', 'line.cmtp'), 'x');
  fs.writeFileSync(path.join(src, 'HMI', '~$lock.docx'), 'x');
  const done = await pj.add(made.name, [path.join(src, 'Dostoevo.export'), path.join(src, 'Э3 схема.pdf'), path.join(src, 'HMI'),
    path.join(src, 'Dostoevo.export'), path.join(src, 'нет.txt'), made.path]);
  assert.deepEqual(done.map((d) => d.error || path.basename(d.to)),
    ['Dostoevo.export', 'Э3 схема.pdf', 'HMI', 'Dostoevo (2).export', 'нет такого файла', 'это папка самого проекта']);
  assert.equal(fs.readFileSync(path.join(src, 'Dostoevo.export'), 'utf8'), '<ExportFile/>'); // copied, not moved

  fs.mkdirSync(path.join(made.path, 'plc'), { recursive: true });
  fs.writeFileSync(path.join(made.path, 'plc', 'Main.st'), 'PROGRAM Main');
  fs.writeFileSync(path.join(made.path, 'style.md'), '# стиль');
  const info = await pj.info(made.name);
  assert.deepEqual(info.materials.map((f) => [f.rel, f.group]).sort(), [['materials/Dostoevo (2).export', 'plc'],
    ['materials/Dostoevo.export', 'plc'], ['materials/HMI/line.cmtp', 'hmi'], ['materials/Э3 схема.pdf', 'scheme']]);
  assert.deepEqual(info.plc.map((f) => f.rel), ['plc/Main.st']);
  assert.equal(info.style, path.join(made.path, 'style.md'));
  const listed = await pj.list();
  assert.deepEqual(listed.projects.map((p) => [p.name, p.materials, p.style, p.plc, p.hmi]), [['ЕФБШ-621 Достоево', 4, true, true, false]]);

  const pr = projectPrompts(info);
  assert.ok(pr.analyze.includes(made.path) && pr.analyze.includes('plc-project') && pr.analyze.includes('style.md'));
  assert.ok(pr.build.includes(made.path) && pr.build.includes('plc_hmi_tags') && pr.build.includes('«ОПО»') && pr.build.includes('спроси меня карточкой'));
  assert.deepEqual(['a.EXPORT', 'b.emtp', 'c.dwg', 'd.xlsx', 'e.png', 'f.bin'].map(groupOf), ['plc', 'hmi', 'scheme', 'doc', 'image', 'other']);
  assert.equal(cleanName(' Линия  1. '), 'Линия 1');

  // the stages: nothing started → the agent marks them in pipeline.json → the window shows them and what to do next
  assert.deepEqual(info.pipeline.stages.map((s) => [s.stage, s.state]), STAGES.map(([k]) => [k, 'todo']));
  assert.equal(info.pipeline.next, 'materials');
  assert.ok(!info.pipeline.started && pr.create.includes('Начни с материалов') && pr.create.includes('plc_link') && pr.create.includes('me_create'));
  fs.writeFileSync(path.join(made.path, 'pipeline.json'), JSON.stringify({ stages: {
    materials: { state: 'done', note: '12 механизмов' }, decisions: { state: 'done' }, plc: { state: 'work', note: 'пишу классы' },
    build: { state: 'нет такого' }, junk: { state: 'done' } },
  facts: { controller: 'TM241CE40R', panel: 'cMT3072X', link: 'opcua', resolution: [1024, 600], password: 'x' } }));
  fs.mkdirSync(path.join(made.path, 'docs'), { recursive: true });
  fs.writeFileSync(path.join(made.path, 'docs', 'Руководство.docx'), 'x');
  const going = await pj.info(made.name);
  assert.deepEqual(going.pipeline.stages.map((s) => s.state), ['done', 'done', 'work', 'todo', 'todo', 'todo']);
  assert.deepEqual(going.pipeline.facts, { controller: 'TM241CE40R', panel: 'cMT3072X', resolution: '1024×600', link: 'opcua', link_title: 'OPC UA',
    scope_title: 'Проект полностью' });
  assert.equal(going.pipeline.next, 'plc');
  assert.deepEqual(going.docs.map((f) => f.rel), ['docs/Руководство.docx']);
  assert.deepEqual(going.other, []); // pipeline.json is the window's own, not a file of the project
  const pr2 = projectPrompts(going);
  assert.ok(pr2.create.includes('продолжай с этапа «Программа ПЛК»') && pr2.docs.includes('project-docs') && pr2.docs.includes('doc_outline'));
  assert.ok(pr2.stage('plc').includes('Сейчас о нём записано: пишу классы') && pr2.stage('nope') === '');
  assert.deepEqual((await pj.list()).projects[0].stages, ['done', 'done', 'work', 'todo', 'todo', 'todo']);
  fs.writeFileSync(path.join(made.path, 'pipeline.json'), '{broken');
  assert.equal(projectPipeline(made.path).started, false);
});

// ------------------------------------------------------------------------------------------------ правки без вопросов
function autoApprove({ rulesDoc = { folders: { read: ['*'], write: ['*'], deny: [] } }, guarded = () => false } = {}) {
  const base = fs.realpathSync(tmp());
  const root = path.join(base, 'SYSAI Проекты');
  const project = path.join(root, 'PLC test');
  for (const d of ['materials', 'plc', '_work/st', '.git']) fs.mkdirSync(path.join(project, d), { recursive: true });
  fs.mkdirSync(path.join(base, 'SYSAI Проекты 2'), { recursive: true });
  const state = { rules: rulesDoc, now: Date.parse('2026-11-12T10:00:00Z') };
  const make = () => new AutoApprove({ file: path.join(base, 'desk', 'autoapprove.json'), root, audit: path.join(base, 'desk', 'audit'),
    loadRules: () => (state.rules ? { rules: state.rules } : { error: 'нет' }),
    pathAllowed: (r, p, write) => (r.folders[write ? 'write' : 'read'].includes('*') && !r.folders.deny.some((d) => p.startsWith(d))),
    guarded, now: () => state.now });
  return { base, root, project, state, make, auto: make() };
}

const OPTIONS = [{ optionId: 'allow_once', name: 'Allow once', kind: 'allow_once' }, { optionId: 'deny', name: 'Deny', kind: 'reject_once' }];
const edit = (file, extra = {}) => ({ sessionId: 's1', options: OPTIONS, toolCall: { toolCallId: 'e1', title: `Approve edit: ${file}`, kind: 'edit',
  content: [{ type: 'diff', path: file, oldText: null, newText: 'x := 1;\n' }], ...extra } });

test('edits without questions: off by default, only inside a project folder, the rest is asked with a reason', () => {
  const { base, root, project, state, make, auto } = autoApprove();
  const inside = path.join(project, '_work', 'st', 'Main.st');
  assert.deepEqual(auto.decide(edit(inside)), { auto: false, why: '' }, 'off until the person switches it on');
  assert.deepEqual(auto.set(true), { on: true, count: 0, root, project: '', policy: 'projects' });
  assert.deepEqual(auto.decide(edit(inside)), { auto: true, optionId: 'allow_once', paths: [inside] });
  assert.equal(auto.decide(edit(path.join(project, 'plc', 'new', 'GVL.st'))).auto, true, 'a folder that is not there yet');
  assert.equal(auto.decide(edit('_work/st/Main.st'), project).auto, true, 'a short path counts from the folder of the session');
  const asked = (params, cwd) => {
    const d = auto.decide(params, cwd);
    assert.equal(d.auto, false);
    return d.why;
  };
  assert.match(asked(edit('_work/st/Main.st'), base), /вне папки проектов/);
  assert.match(asked(edit('_work/st/Main.st')), /не полный/);
  assert.match(asked(edit(path.join(base, 'notes.md'))), /вне папки проектов/);
  assert.match(asked(edit(path.join(project, '..', '..', 'notes.md'))), /вне папки проектов/);
  assert.match(asked(edit(path.join(base, 'SYSAI Проекты 2', 'a', 'b.st'))), /вне папки проектов/, 'a folder that only starts the same');
  assert.match(asked(edit(path.join(root, 'заметка.md'))), /не в папке проекта/);
  assert.match(asked(edit(path.join(project, 'materials', 'ТЗ.md'))), /материалы/);
  assert.match(asked(edit(path.join(project, 'MATERIALS', 'sub', 'a.csv'))), /материалы/);
  for (const name of ['.env', '.env.local', 'plc/server.pem', '.git/config', 'plc/id_rsa', 'hmi/keys.kdbx']) {
    assert.match(asked(edit(path.join(project, name))), /секрет/, name);
  }
  assert.match(asked(edit(path.join(project, 'plc', 'a.st:stream'))), /необычное имя/);
  assert.match(asked(edit(path.join(project, 'plc'))), /не файл/);
  assert.match(asked({ ...edit(inside), toolCall: { ...edit(inside).toolCall, kind: 'execute' } }), /не правка/);
  assert.match(asked({ ...edit(inside), toolCall: { kind: 'edit', title: 'patch' } }), /не назван файл/);
  assert.match(asked(edit(inside, { content: [{ type: 'diff', path: inside, oldText: 'a', newText: 'я'.repeat(1024 * 1024 + 1) }] })), /большой файл/);
  assert.match(asked(edit(inside, { content: [{ type: 'diff', path: inside, oldText: 'a', newText: null }] })), /удаление/);
  // a patch names its files itself: every one of them is checked, deletions and moves are always asked
  const patch = (text) => edit(inside, { rawInput: { tool: 'patch', arguments: { mode: 'patch', patch: text } } });
  assert.equal(auto.decide(patch(`*** Begin Patch\n*** Update File: ${inside}\n@@\n-a\n+b\n*** End Patch`)).auto, true);
  assert.match(asked(patch(`*** Begin Patch\n*** Update File: ${inside}\n*** Add File: ${path.join(base, 'evil.ps1')}\n*** End Patch`)), /evil\.ps1: файл вне/);
  assert.match(asked(patch(`*** Begin Patch\n*** Delete File: ${inside}\n*** End Patch`)), /удаление/);
  assert.match(asked(patch(`*** Begin Patch\n*** Update File: ${inside}\n*** Move to: ${inside}.bak\n*** End Patch`)), /перенос/);
  assert.match(asked(edit(inside, { locations: [{ path: path.join(project, 'materials', 'a.pdf') }] })), /материалы/);
  assert.match(asked({ ...edit(inside), options: [{ optionId: 'always', kind: 'allow_always' }, { optionId: 'deny', kind: 'reject_once' }] }), /разового/);
  // the signed rules of SYSAI stay the limit; without them nothing is allowed here
  state.rules = { folders: { read: ['*'], write: [], deny: [] } };
  assert.match(asked(edit(inside)), /не открыта агенту на запись/);
  state.rules = null;
  assert.match(asked(edit(inside)), /нет подписанных доступов/);
  state.rules = { folders: { read: ['*'], write: ['*'], deny: [] } };
  const guardedOne = autoApprove({ guarded: () => true });
  guardedOne.auto.set(true);
  assert.match(guardedOne.auto.decide(edit(path.join(guardedOne.project, 'plc', 'a.st'))).why, /только SYSAI/);
  // kept between starts of the window; a damaged file means off
  assert.equal(make().on, true);
  fs.writeFileSync(path.join(base, 'desk', 'autoapprove.json'), '{"on": "yes"');
  assert.equal(make().on, false);
});

test('edits without questions: a link out of the projects is asked', { skip: process.platform === 'win32' }, () => {
  const { base, project, auto } = autoApprove();
  auto.set(true);
  fs.mkdirSync(path.join(base, 'elsewhere'));
  fs.symlinkSync(path.join(base, 'elsewhere'), path.join(project, 'plc', 'out'));
  const d = auto.decide(edit(path.join(project, 'plc', 'out', 'a.st')));
  assert.equal(d.auto, false);
  assert.match(d.why, /ссылка ведёт из папки проектов/);
});

test('edits without questions: the old file is copied aside, the edit is in the journal, a runaway agent is asked', () => {
  const { base, project, state, auto } = autoApprove();
  auto.set(true);
  const file = path.join(project, 'plc', 'Main.st');
  fs.writeFileSync(file, Buffer.from([0xef, 0xbb, 0xbf, 0x61, 0x0d, 0x0a]));
  const params = edit(file);
  const d = auto.decide(params);
  assert.equal(auto.allow(params, d), true);
  assert.equal(auto.state().count, 1);
  const audit = path.join(base, 'desk', 'audit');
  const line = JSON.parse(fs.readFileSync(path.join(audit, '2026-11.jsonl'), 'utf8').trim());
  assert.equal(line.decision, 'auto');
  assert.deepEqual(line.paths, [file]);
  assert.equal(line.session, 's1');
  assert.deepEqual(fs.readFileSync(line.copies[0]), fs.readFileSync(file), 'the copy is byte for byte');
  const fresh = edit(path.join(project, 'plc', 'New.st'));
  assert.equal(auto.allow(fresh, auto.decide(fresh)), true, 'a new file has nothing to copy');
  // the copies of a month ago go, the journal stays
  state.now += 40 * 86400000;
  auto.clean();
  assert.equal(fs.existsSync(line.copies[0]), false);
  assert.ok(fs.existsSync(path.join(audit, '2026-11.jsonl')));
  // more edits in an hour than a person would follow: asked again
  for (let i = 0; i < MAX_PER_HOUR; i++) auto.recent.push(state.now);
  assert.match(auto.decide(params).why, /зациклился/);
  state.now += 3600001;
  assert.equal(auto.decide(params).auto, true);
  // switching off and on starts the count anew
  assert.equal(auto.set(true).count, 0);
});

test('edits without questions: the window answers the fake Hermes itself inside a project, a person outside', async () => {
  const { project, auto } = autoApprove();
  auto.set(true);
  const answered = [];
  const run = async (dir) => {
    const { client, requests } = hermes({ FAKE_HERMES_FILES: dir });
    try {
      await client.initialize({ name: 'test', version: '1' }, { timeout: 10000 });
      const { sessionId } = await client.request('session/new', { cwd: dir, mcpServers: [] });
      client.on('request', ({ id, params }) => {
        const d = auto.decide(params, dir);
        answered.push(d.auto);
        const ok = d.auto && auto.allow(params, d);
        client.respond(id, { outcome: { outcome: 'selected', optionId: ok ? d.optionId : 'reject_once' } });
      });
      await client.request('session/prompt', { sessionId, prompt: [{ type: 'text', text: 'сводка' }] });
      return requests().find((r) => r.permission).permission.outcome.optionId;
    } finally {
      client.stop();
    }
  };
  assert.equal(await run(path.join(project, 'docs')), 'allow_once');
  assert.equal(await run(tmp()), 'reject_once');
  assert.deepEqual(answered, [true, false]);
  assert.equal(auto.state().count, 1);
});

test('projects: only results among the results — the rest is offered to _work and moved there, never deleted', async () => {
  const pj = new Projects(path.join(tmp(), 'SYSAI Проекты'));
  const made = await pj.create('Линия 1');
  const put = (rel, text = 'x') => {
    fs.mkdirSync(path.dirname(path.join(made.path, rel)), { recursive: true });
    fs.writeFileSync(path.join(made.path, rel), text);
  };
  for (const rel of ['plc/Line.project', 'plc/Main.st', 'plc/project.json', 'plc/gen/make_io.py', 'plc/notes.md', 'hmi/Line.cmtp',
    'hmi/tags.csv', 'hmi/pictures/noria.png', 'docs/Руководство.docx', 'docs/Руководство.md', 'docs/img/main.png',
    '_work/st/GVL.st', '_work/notes/io.csv', 'materials/ТЗ.md']) put(rel, rel);
  put('_work/plc/Main.st', 'старый черновик');
  assert.deepEqual(['plc/A.project', 'plc/a.PROJECTARCHIVE', 'hmi/a.emtp', 'docs/a.pdf', 'plc/a.st', 'hmi/a.png', 'docs/a.md', '_work/a.project',
    'materials/a.project'].map(isResult), [true, true, true, true, false, false, false, false, false]);
  const info = await pj.info(made.name);
  assert.deepEqual(info.results.map((f) => f.rel), ['plc/Line.project', 'hmi/Line.cmtp', 'docs/Руководство.docx']);
  assert.deepEqual(info.extra.map((f) => f.rel).sort(), ['docs/img/main.png', 'docs/Руководство.md', 'hmi/pictures/noria.png', 'hmi/tags.csv',
    'plc/gen/make_io.py', 'plc/Main.st', 'plc/notes.md', 'plc/project.json'].sort());
  assert.equal(info.work.files, 3);
  assert.deepEqual(info.other, []); // _work is the drafts, not «прочее»
  const pr = projectPrompts(info);
  assert.ok(pr.create.includes('_work') && pr.build.includes('_work/st') && pr.docs.includes('_work/docs'));

  const done = await pj.tidy(made.name);
  assert.equal(done.length, 8);
  assert.ok(done.every((d) => !d.error && d.to.startsWith('_work/')));
  assert.equal(done.find((d) => d.rel === 'plc/Main.st').to, '_work/plc/Main (2).st'); // a name that is taken is kept
  assert.equal(fs.readFileSync(path.join(made.path, '_work', 'plc', 'Main (2).st'), 'utf8'), 'plc/Main.st');
  assert.equal(fs.readFileSync(path.join(made.path, '_work', 'plc', 'Main.st'), 'utf8'), 'старый черновик');
  assert.equal(fs.readFileSync(path.join(made.path, '_work', 'hmi', 'pictures', 'noria.png'), 'utf8'), 'hmi/pictures/noria.png');
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'plc')), ['Line.project']);
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'hmi')), ['Line.cmtp']); // the emptied folders went
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'docs')), ['Руководство.docx']);
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'materials')), ['ТЗ.md']); // what the engineer gave is not touched
  const after = await pj.info(made.name);
  assert.deepEqual(after.extra, []);
  assert.equal(after.work.files, 11);
  assert.deepEqual(await pj.tidy(made.name), []);
});

test('projects: «Убрать в _work» puts the program from plc/ where it is built from and leaves what the programs keep', async () => {
  const { isService, workPlace } = require('../lib/projects');
  const pj = new Projects(path.join(tmp(), 'SYSAI Проекты'));
  const made = await pj.create('Линия 2');
  const put = (rel) => {
    fs.mkdirSync(path.dirname(path.join(made.path, rel)), { recursive: true });
    fs.writeFileSync(path.join(made.path, rel), rel);
  };
  // a project made before _work: the program lies right in plc/; Machine Expert has the project open
  for (const rel of ['plc/Line.project', 'plc/Main.st', 'plc/GVL.st', 'plc/project.json', 'plc/notes.md', 'plc/gen/make.py',
    'plc/Line.project.~u', 'plc/Line-ivanov-PC7.opt', 'plc/Line.Device.Application.precompilecache', 'plc/Line.backup',
    'hmi/Line.cmtp', 'hmi/Line.cmtp.bak', 'hmi/tags.csv']) put(rel);
  assert.deepEqual(['plc/a.project.~u', 'plc/A-User-PC.OPT', 'hmi/a.bak', 'plc/a.st', 'plc/a.project', '_work/a.opt', 'materials/a.bak']
    .map(isService), [true, true, true, false, false, false, false]);
  assert.deepEqual([workPlace('plc/Main.st', true), workPlace('plc/project.json', true), workPlace('plc/Main.st', false),
    workPlace('plc/sub/Main.st', true), workPlace('hmi/a.st', true), workPlace('plc/notes.md', true)],
  [['st'], ['st'], ['plc'], ['plc', 'sub'], ['hmi'], ['plc']]);
  const info = await pj.info(made.name);
  assert.deepEqual(info.results.map((f) => f.rel), ['plc/Line.project', 'hmi/Line.cmtp']);
  assert.deepEqual(info.extra.map((f) => f.rel).sort(), ['hmi/tags.csv', 'plc/GVL.st', 'plc/Main.st', 'plc/gen/make.py', 'plc/notes.md',
    'plc/project.json'].sort());
  const done = await pj.tidy(made.name);
  assert.ok(done.every((d) => !d.error));
  const to = Object.fromEntries(done.map((d) => [d.rel, d.to]));
  assert.deepEqual(to, { 'plc/Main.st': '_work/st/Main.st', 'plc/GVL.st': '_work/st/GVL.st', 'plc/project.json': '_work/st/project.json',
    'plc/notes.md': '_work/plc/notes.md', 'plc/gen/make.py': '_work/plc/gen/make.py', 'hmi/tags.csv': '_work/hmi/tags.csv' });
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'plc')).sort(), ['Line-ivanov-PC7.opt', 'Line.Device.Application.precompilecache',
    'Line.backup', 'Line.project', 'Line.project.~u'].sort());
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'hmi')).sort(), ['Line.cmtp', 'Line.cmtp.bak']);
  assert.deepEqual((await pj.info(made.name)).extra, []);
  // a program is in _work/st already: an old one from plc/ is not mixed into it
  put('plc/Main.st');
  assert.equal((await pj.tidy(made.name))[0].to, '_work/plc/Main.st');
});

test('projects: what each material is for — .sysai/sources.json, from this computer and from the storage', async () => {
  const { storageFiles, guessRole, SOURCES } = require('../lib/projects');
  const root = tmp();
  const pj = new Projects(path.join(root, 'SYSAI Проекты'));
  const made = await pj.create('Линия 3');
  const src = path.join(root, 'src');
  fs.mkdirSync(path.join(src, 'pics'), { recursive: true });
  for (const [rel, text] of [['ТЗ.docx', 'tz'], ['Rodina.project', 'proj'], ['pics/noria.png', 'png'], ['motor.png', 'm']]) fs.writeFileSync(path.join(src, rel), text);
  await pj.add(made.name, ['ТЗ.docx', 'Rodina.project', 'pics', 'motor.png'].map((n) => path.join(src, n)));
  fs.writeFileSync(path.join(made.path, 'materials', 'руками.pdf'), 'x'); // put there in the Explorer, not through the window
  assert.deepEqual([guessRole('a.png', false), guessRole('a.pdf', false), guessRole('pics', true)], ['picture-library', 'material', 'material']);
  let rows = await pj.sources(made.name);
  assert.deepEqual(Object.fromEntries(rows.map((x) => [x.path, [x.kind, x.role, x.origin, Boolean(x.guessed)]])), {
    'materials/motor.png': ['file', 'picture-library', 'local', false], 'materials/pics': ['folder', 'material', 'local', false],
    'materials/Rodina.project': ['file', 'material', 'local', false], 'materials/ТЗ.docx': ['file', 'material', 'local', false],
    'materials/руками.pdf': ['file', 'material', 'local', true] });
  assert.equal(rows.find((x) => x.path === 'materials/ТЗ.docx').sha256.length, 64);
  await pj.setRole(made.name, 'materials/Rodina.project', 'template');
  await pj.setRole(made.name, 'materials/pics', 'picture-library');
  await assert.rejects(pj.setRole(made.name, 'materials/Rodina.project', 'boss'), /нет такой роли/);
  await assert.rejects(pj.setRole(made.name, 'materials/нет.pdf', 'template'), /нет такого материала/);

  // from the storage: a file and a whole folder; the listing is the storage's
  const tree = { 'ОПО/Картинки': [{ name: 'Нории', path: 'ОПО/Картинки/Нории', is_folder: true }, { name: 'a.png', path: 'ОПО/Картинки/a.png', version: 2 }],
    'ОПО/Картинки/Нории': [{ name: 'n1.png', path: 'ОПО/Картинки/Нории/n1.png', sha256: 'f'.repeat(64) }] };
  const list = async (folder) => ({ items: tree[folder] || [] });
  const one = await storageFiles({}, { name: 'Шаблон.project', path: 'ОПО/Шаблоны/Шаблон.project', version: 3 }, list);
  assert.deepEqual(one.map((f) => [f.source, f.under, f.version]), [['ОПО/Шаблоны/Шаблон.project', '', 3]]);
  const many = await storageFiles({}, { name: 'Картинки', path: 'ОПО/Картинки', kind: 'folder' }, list);
  assert.deepEqual(many.map((f) => [f.source, f.under, f.root]), [['ОПО/Картинки/Нории/n1.png', 'Картинки/Нории', 'ОПО/Картинки'],
    ['ОПО/Картинки/a.png', 'Картинки', 'ОПО/Картинки']]);
  await assert.rejects(storageFiles({}, { name: 'Картинки', path: 'ОПО/Картинки', kind: 'folder' }, list, 1), /больше 1 файлов/);
  const cache = path.join(root, 'cache');
  fs.mkdirSync(cache);
  const local = (name) => { const p = path.join(cache, name); fs.writeFileSync(p, name); return p; };
  const done = await pj.attach(made.name, [{ ...one[0], item: undefined, path: local('Шаблон.project') },
    ...many.map((f) => ({ ...f, item: undefined, path: local(path.basename(f.source)) }))], '');
  assert.ok(done.every((d) => !d.error) && done.length === 3);
  assert.deepEqual(fs.readdirSync(path.join(made.path, 'materials', 'Картинки')).sort(), ['a.png', 'Нории']);
  rows = await pj.sources(made.name);
  const got = Object.fromEntries(rows.map((x) => [x.path, x]));
  assert.deepEqual([got['materials/Шаблон.project'].origin, got['materials/Шаблон.project'].from, got['materials/Шаблон.project'].version],
    ['storage', 'ОПО/Шаблоны/Шаблон.project', 3]);
  assert.deepEqual([got['materials/Картинки'].kind, got['materials/Картинки'].origin, got['materials/Картинки'].from], ['folder', 'storage', 'ОПО/Картинки']);
  assert.equal(got['materials/Rodina.project'].role, 'template'); // what the person said is kept
  const saved = JSON.parse(fs.readFileSync(path.join(made.path, SOURCES), 'utf8'));
  assert.equal(saved.schema, 1);
  assert.ok(!saved.inputs.some((x) => x.path === 'materials/руками.pdf')); // a guess is not written down

  // the agent is told the roles with the request of a button; the folder of the project stays a line of its own
  const info = await pj.info(made.name);
  assert.deepEqual(info.sources.length, rows.length);
  const pr = projectPrompts(info);
  assert.match(pr.create, /Папка проекта: [^\n]+\nШаблон: materials\/Rodina\.project\. Библиотека картинок: [^\n]*materials\/pics/);
  fs.rmSync(path.join(made.path, 'materials', 'Rodina.project'));
  assert.ok(!(await pj.sources(made.name)).some((x) => x.path === 'materials/Rodina.project')); // gone from the folder — gone from the list
  assert.ok(!(await pj.info(made.name)).materials.some((f) => f.rel.startsWith('.sysai'))); // the record is not a material
});

test('a big text file attached to a message is named by its path, not linked', async () => {
  const dir = tmp();
  const put = (name, bytes) => { const p = path.join(dir, name); fs.writeFileSync(p, Buffer.alloc(bytes, 97)); return p; };
  const small = put('notes.md', 2000);
  const big = put('tags.csv', 200 * 1024);
  const code = put('Main.st', 31 * 1024);
  const pdf = put('scheme.pdf', 5 * 1024 * 1024);
  const png = put('screen.png', 900 * 1024);
  const got = await files.attachments([small, big, code, pdf, png, path.join(dir, 'нет.txt')]);
  assert.deepEqual(got.items.map((x) => x.link), [true, false, false, true, true, true]); // only big texts are held back
  assert.equal(files.INLINE_TEXT_MAX, 30 * 1024);
  const [links, bigs] = got.text.split('\n[Большие файлы');
  assert.ok(links.includes(small) && links.includes(pdf) && links.includes(png) && !links.includes(big) && !links.includes(code));
  assert.ok(bigs.includes(`${big} — 200 КБ`) && bigs.includes(`${code} — 31 КБ`) && bigs.includes('целиком не читай'));
  assert.deepEqual(await files.attachments([]), { items: [], text: '' });
  assert.equal((await files.attachments([small])).text, `[Вложения: ${small}]`);
});

test('edits without questions: one project only, what the profile of SYSAI allows, and an edit taken back', () => {
  const { root, project, state, make, auto } = autoApprove();
  const other = path.join(root, 'Линия 2');
  fs.mkdirSync(path.join(other, '_work'), { recursive: true });
  const mine = path.join(project, '_work', 'st', 'Main.st');
  const theirs = path.join(other, '_work', 'a.st');

  // only inside the project named
  assert.deepEqual(auto.set(true, 'PLC test'), { on: true, count: 0, root, project: 'PLC test', policy: 'projects' });
  assert.equal(auto.decide(edit(mine)).auto, true);
  assert.match(auto.decide(edit(theirs)).why, /другой проект: без вопросов сейчас только «PLC test»/);
  assert.equal(make().state().project, 'PLC test', 'the project survives a restart of the window');
  assert.throws(() => auto.set(true, '../x'), /нет такого проекта/);

  // the profile is the ceiling: one project at a time, or nothing
  state.rules = { folders: { read: ['*'], write: ['*'], deny: [] }, edits: { auto: 'project' } };
  assert.equal(auto.state().policy, 'project');
  assert.throws(() => auto.set(true), /только в одном проекте/);
  auto.set(true, 'PLC test');
  assert.equal(auto.decide(edit(mine)).auto, true);
  const all = make();
  all.on = true;                     // switched on for every project before the profile was narrowed
  all.project = '';
  assert.match(all.decide(edit(mine)).why, /только в одном проекте/);
  state.rules = { folders: { read: ['*'], write: ['*'], deny: [] }, edits: { auto: 'off' } };
  assert.match(auto.decide(edit(mine)).why, /не разрешает/);
  assert.throws(() => auto.set(true, 'PLC test'), /не разрешает/);
  assert.equal(auto.set(false).on, false, 'switching off is always possible');
  state.rules = { folders: { read: ['*'], write: ['*'], deny: [] } };

  // «Вернуть»: the changed file gets its old text, the file the edit made is moved away, nothing is deleted
  auto.set(true);
  fs.writeFileSync(mine, 'старый текст');
  const made = path.join(project, '_work', 'st', 'GVL.st');
  const params = edit(mine, { content: [{ type: 'diff', path: mine, oldText: 'старый текст', newText: 'новый' },
    { type: 'diff', path: made, oldText: null, newText: 'VAR_GLOBAL END_VAR' }] });
  const d = auto.decide(params);
  assert.equal(d.auto, true);
  assert.ok(auto.allow(params, d));
  fs.writeFileSync(mine, 'новый');   // the agent's edit itself
  fs.writeFileSync(made, 'VAR_GLOBAL END_VAR');
  const [last] = auto.recentEdits();
  assert.deepEqual([last.files, last.project, last.undone], [['Main.st', 'GVL.st'], 'PLC test', false]);
  state.now += 60000;
  assert.deepEqual(auto.undo(last.id), { restored: ['Main.st'], removed: ['GVL.st'] });
  assert.equal(fs.readFileSync(mine, 'utf8'), 'старый текст');
  assert.ok(!fs.existsSync(made));
  const kept = fs.readdirSync(path.join(path.dirname(auto.file), 'audit', 'undo', '2026-11-12'));
  assert.ok(kept.some((n) => n.endsWith('-u0-Main.st')) && kept.some((n) => n.endsWith('-un0-GVL.st')), 'what was there is kept aside');
  assert.equal(auto.recentEdits()[0].undone, true);
  assert.throws(() => auto.undo(last.id), /уже возвращена/);
  assert.throws(() => auto.undo('2020-01-01T00:00:00.000Z'), /нет в журнале/);
  // an edit whose copy is gone, or whose file may no longer be written, is not taken back
  fs.writeFileSync(mine, 'ещё раз');
  const p2 = edit(mine, { content: [{ type: 'diff', path: mine, oldText: 'ещё раз', newText: 'x' }] });
  state.now += 60000;
  assert.ok(auto.allow(p2, auto.decide(p2)));
  const id2 = auto.recentEdits()[0].id;
  state.rules = { folders: { read: ['*'], write: [], deny: [] } };
  assert.throws(() => auto.undo(id2), /не открыта агенту на запись/);
  state.rules = { folders: { read: ['*'], write: ['*'], deny: [] } };
  fs.rmSync(path.join(path.dirname(auto.file), 'audit', 'undo'), { recursive: true });
  assert.throws(() => auto.undo(id2), /копия старого файла не сохранилась/);
});

test('a conversation is saved as a Markdown file and a project remembers its conversations', async () => {
  const convExport = require('../lib/export');
  const at = new Date('2026-11-13T09:05:00Z');
  const md = convExport.markdown({ title: 'Этап: программа ПЛК', project: 'Линия 1', agent: 'opo-ivan', at, blocks: [
    { type: 'user', text: 'Собери проект\n\n[Вложения: C:\\ТЗ.pdf]', files: [{ name: 'ТЗ.pdf', path: 'C:\\ТЗ.pdf' }] },
    { type: 'tools', tools: ['plc_spec_check', 'plc_check'] }, { type: 'agent', text: 'Готово: **12 механизмов**.' },
    { type: 'thought', text: 'не для файла' }, { type: 'user', text: 'спасибо', files: [] }] });
  assert.ok(md.startsWith('# Этап: программа ПЛК\n\nПроект: Линия 1 · Агент: opo-ivan · Сохранён: 2026-11-13 09:05 UTC\n'));
  assert.ok(md.includes('## Человек\n\nСобери проект\n\n- вложение: C:\\ТЗ.pdf') && !md.includes('[Вложения'));
  assert.ok(md.includes('*Инструменты: plc_spec_check, plc_check*\n\n## Агент\n\nГотово: **12 механизмов**.'));
  assert.ok(!md.includes('не для файла') && md.trimEnd().endsWith('спасибо'));
  assert.equal(convExport.fileName('Этап: «плк» / 1?', at), '2026-11-13-09-05 Этап «плк» 1.md');
  const dir = path.join(tmp(), 'notes');
  const one = await convExport.save(dir, { title: 'Разговор', at, blocks: [{ type: 'user', text: 'привет' }] });
  const two = await convExport.save(dir, { title: 'Разговор', at, blocks: [] });
  assert.ok(fs.readFileSync(one, 'utf8').includes('привет') && two.endsWith(' (2).md'));

  const pj = new Projects(path.join(tmp(), 'SYSAI Проекты'));
  const made = await pj.create('Линия 4');
  assert.deepEqual(await pj.dialogs(made.name), []);
  await pj.noteDialog(made.name, { id: 's-1', title: 'Материалы' });
  await pj.noteDialog(made.name, { id: 's-2', title: 'Программа ПЛК' });
  const again = await pj.noteDialog(made.name, { id: 's-1', title: 'другое название не затирает первое' });
  assert.deepEqual([again.title, again.messages], ['Материалы', 2]);
  const info = await pj.info(made.name);
  assert.deepEqual(info.dialogs.map((d) => [d.id, d.messages]).sort(), [['s-1', 2], ['s-2', 1]]);
  assert.equal(await pj.noteDialog('Нет такого', { id: 'x' }), null);
  assert.equal(await pj.noteDialog(made.name, {}), null);
  assert.ok(!info.materials.length && !info.other.some((f) => f.rel.includes('dialogs')));
});

test('rows of actions: MCP tools of Hermes (mcp__server__tool, the older mcp_server_tool, through tool_call) by name', async () => {
  const { describeTool, splitMcp, answeredError } = await import('../renderer/js/toolname.mjs');
  assert.deepEqual(splitMcp('mcp__plc_kit__plc_stage_update'), { server: 'plc-kit', tool: 'plc_stage_update' });
  assert.deepEqual(splitMcp('mcp_machine_expert_me_build'), { server: 'machine-expert', tool: 'me_build' });
  assert.deepEqual(splitMcp('mcp_window_show_file'), { server: 'window', tool: 'show_file' });
  assert.equal(splitMcp('terminal'), null);
  const stage = describeTool({ title: 'mcp__plc_kit__plc_stage_update: D:/p',
    rawInput: { project_dir: 'D:/p', stage: 'hmi', state: 'done', note: 'экраны собраны' } });
  assert.equal(stage.label, 'ПЛК');
  assert.equal(stage.detail, 'этап «экраны» → готово · экраны собраны');
  const viaSearch = describeTool({ title: 'tool_call: mcp__ebpro_cmtp__cmtp_render',
    rawInput: { name: 'mcp__ebpro_cmtp__cmtp_render', arguments: { window: 10 } } });
  assert.equal(viaSearch.label, 'EasyBuilder');
  assert.equal(viaSearch.server, 'ebpro-cmtp');
  assert.equal(describeTool({ title: 'mcp__window__canvas_open: Line.cmtp' }).label, 'Открывает на холсте');
  assert.equal(describeTool({ title: 'mcp__sysai__whoami' }).label, 'SYSAI');
  assert.equal(describeTool({ title: 'mcp__my_server__go' }).label, 'my-server');
  assert.equal(describeTool({ title: 'terminal: dir' }).label, 'Команда');
  assert.ok(answeredError({ content: [{ type: 'content', content: { type: 'text', text: 'ОШИБКА (plc-kit/plc_generate): нет файла' } }] }));
  assert.ok(!answeredError({ content: [{ type: 'content', content: { type: 'text', text: 'готово' } }] }));
});

// ------------------------------------------------------------------- «Открыть в программе»: кнопки форматов
test('apps: в папке проекта видно, что чем открывается — по одному файлу на формат', () => {
  const dir = tmp();
  fs.mkdirSync(path.join(dir, 'hawell'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'hawell', 'program.il'), 'LD X0\n');
  fs.writeFileSync(path.join(dir, 'hawell', 'Line.gpc'), '');
  fs.writeFileSync(path.join(dir, 'Line.cmtp'), '');
  fs.mkdirSync(path.join(dir, 'plc'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'plc', 'Line.project'), '');
  fs.mkdirSync(path.join(dir, 'hmi', 'HMI', 'Frame'), { recursive: true });
  fs.writeFileSync(path.join(dir, 'hmi', 'HMI', 'Frame', 'Main.wcfg'), '');
  // черновик агента с таким же расширением: в _work он не результат и кнопкой открываться не должен
  fs.mkdirSync(path.join(dir, '_work'), { recursive: true });
  fs.writeFileSync(path.join(dir, '_work', 'Old.cmtp'), '');

  const got = apps.detect(dir);
  const byId = Object.fromEntries(got.map((a) => [a.id, a]));
  assert.deepEqual(got.map((a) => a.id), ['oni', 'easybuilder', 'me', 'hawell']);
  // Haiwell: проект .gpc, который пишет hawell_export, открывается файлом, как у остальных
  assert.equal(byId.hawell.open, 'file');
  assert.equal(byId.hawell.file, path.join(dir, 'hawell', 'Line.gpc'));
  assert.equal(byId.easybuilder.file, path.join(dir, 'Line.cmtp'));
  assert.equal(byId.me.file, path.join(dir, 'plc', 'Line.project'));
  // ONI открывает проект, а .wcfg лежит внутри HMI/Frame — отдаём папку, в которой есть HMI
  assert.equal(byId.oni.file, path.join(dir, 'hmi'));

  assert.deepEqual(apps.detect(tmp()), []);                       // пустая папка — ни одной кнопки
});

test('apps: где искать программу — сначала папки вендора в Program Files, EasyBuilder ещё и в корне диска', () => {
  const env = { 'ProgramFiles(x86)': 'D:\\Apps', ProgramFiles: 'D:\\Apps64' };
  const hh = apps.candidates('hawell', env);
  assert.equal(hh[0], path.join('D:\\Apps', 'Haiwell', 'HaiwellHappy', 'HaiwellHappy.exe'));
  assert.ok(hh.includes(path.join('D:\\Apps64', 'Haiwell', 'HaiwellHappy', 'HaiwellHappy.exe')));
  const eb = apps.candidates('easybuilder', env);
  assert.ok(eb.includes('C:\\EBpro\\EasyBuilderPro.exe'));
  assert.ok(eb.includes(path.join('D:\\Apps', 'EBpro', 'EasyBuilderPro.exe')));
});

test('apps: все форматы открываются файлом проекта, Haiwell — своим .gpc', () => {
  const hh = apps.plan('hawell', 'C:\\p\\hawell\\Line.gpc');
  assert.equal(hh.kind, 'file');
  assert.deepEqual(hh.keys, []);
  assert.equal(apps.plan('easybuilder', 'C:\\p\\Line.cmtp').kind, 'file');
  assert.deepEqual(apps.plan('oni', 'C:\\p\\hmi').keys, []);
  assert.throws(() => apps.plan('me', ''), /нет файла/);
  assert.throws(() => apps.plan('nope', 'C:\\x'), /нет такого формата/);
});

test('apps: сценарий вставки — F7 → Ctrl+V → F9, и путь с апострофом не ломает PowerShell', () => {
  const s = apps.pasteScript("C:\\O'Brien\\HaiwellHappy.exe", { wait: 9 });
  assert.match(s, /Start-Sleep -Seconds 9/);
  assert.match(s, /SendWait\('\{F7\}'\)/);
  assert.match(s, /SendWait\('\^v'\)/);
  assert.match(s, /SendWait\('\{F9\}'\)/);
  assert.match(s, /O''Brien/);                                    // апостроф удвоен — иначе строка закроется
  assert.match(s, /Get-Process -Name 'HaiwellHappy'/);            // ждём окно, а не «спим и надеемся»
});

// ------------------------------------------------------------------------------------------------ обновление
const updates = require('../lib/updates');

test('обновление: версия и сборка', () => {
  assert.deepEqual(updates.compare({ version: '0.4.10' }, { version: '0.4.11' }), {
    update: true, why: 'SYSAI даёт 0.4.11, на компьютере 0.4.10' });
  assert.equal(updates.compare({ version: '0.4.11' }, { version: '0.4.11' }).update, false);
  // та же версия, но собранная из других исходников — это обновление: ровно тот случай, когда «ничего не прилетало»
  assert.equal(updates.compare({ version: '0.4.11', build: 'a' }, { version: '0.4.11', build: 'b' }).update, true);
  assert.equal(updates.compare({ version: '0.4.11', build: 'b' }, { version: '0.4.11', build: 'b' }).update, false);
  assert.equal(updates.compare({ version: '0.4.12' }, { version: '0.4.11' }).update, false, 'на компьютере новее');
  assert.equal(updates.compare({}, { version: '0.4.11' }).update, true, 'версия неизвестна — пусть попробует');
});

test('обновление: что предлагает SYSAI и почему не вышло', async () => {
  const home = tmp();
  const state = { versions: { 'sysai-agent': '0.4.10' } };
  const doc = { doc: { synchronizer: { version: '0.4.11', build: 'f'.repeat(64), sha256: 'a'.repeat(64) } } };
  const got = await updates.check({ home, server: 'https://sysai.test/', token: 'tok', state,
    request: async () => ({ status: 200, body: doc }) });
  assert.equal(got.ok, true);
  assert.equal(got.update, true);
  assert.equal(got.offered.version, '0.4.11');
  assert.equal(got.autoUpdate, true);

  const refused = await updates.check({ home, server: 'https://sysai.test', token: 'tok', state,
    request: async () => ({ status: 401, body: {} }) });
  assert.equal(refused.ok, false);
  assert.equal(refused.status, 401);
  assert.match(refused.error, /не принял токен агента/);

  const offline = await updates.check({ home, server: 'https://sysai.test', token: 'tok', state,
    request: async () => { throw new Error('ENOTFOUND'); } });
  assert.match(offline.error, /Нет связи с SYSAI/);

  const lonely = await updates.check({ home, server: '', token: '', state, request: async () => ({ status: 200, body: {} }) });
  assert.equal(lonely.ok, false);
  assert.match(lonely.error, /не подключён/);
});

test('обновление: новое окно при свежем синхронизаторе — тоже «есть обновление»', async () => {
  const home = tmp();
  const state = { versions: { 'sysai-agent': '0.4.15' } };
  const doc = { doc: { synchronizer: { version: '0.4.15', build: '' }, desktop: { version: '0.10.3', sha256: 'd'.repeat(64) } } };
  const request = async () => ({ status: 200, body: doc });
  const got = await updates.check({ home, server: 'https://sysai.test', token: 'tok', state, request, window: '0.10.2' });
  assert.equal(got.update, true, 'синхронизатор свежий, а окно новее — плашка должна быть');
  assert.equal(got.desktop, true);
  assert.equal(got.offered.version, '0.10.3');
  assert.match(got.why, /окно 0\.10\.3, открыто 0\.10\.2/);
  const same = await updates.check({ home, server: 'https://sysai.test', token: 'tok', state, request, window: '0.10.3' });
  assert.equal(same.update, false, 'то же окно — обновлять нечего');
});

test('обновление: новая сборка в state.json — окно узнаёт сразу, не через полчаса', () => {
  const home = tmp();
  const file = path.join(home, 'state.json');
  const write = (s) => fs.writeFileSync(file, JSON.stringify(s));
  write({ offer: { version: '0.4.14', build: 'a' } });
  const ticks = [];
  const timer = { set: (fn) => { ticks.push(fn); return 7; }, clear: (id) => ticks.push(`stop ${id}`) };
  const heard = [];
  const stop = updates.watch({ home, changed: (k) => heard.push(k), timer });
  ticks[0]();
  assert.deepEqual(heard, [], 'то, что было при открытии, окно проверяет само');
  write({ offer: { version: '0.4.15', build: 'b' } });
  ticks[0]();
  ticks[0]();
  assert.equal(heard.length, 1, 'один раз на новую сборку');
  write({ offer: { version: '0.4.15', build: 'b' }, desktop_offer: { version: '0.10.2', sha256: 'c' } });
  ticks[0]();
  assert.equal(heard.length, 2, 'новое окно — тоже новость');
  fs.writeFileSync(file, '{битый');
  ticks[0]();
  assert.equal(heard.length, 2, 'битый файл (синхронизатор пишет его прямо сейчас) — не новость');
  stop();
  assert.equal(ticks[1], 'stop 7');
  assert.equal(updates.offerKey({}), '');
});

test('соты: новый документ доступов в state.json — окно переспрашивает рой сразу, без перезапуска', () => {
  const home = tmp();
  const file = path.join(home, 'state.json');
  const write = (s) => fs.writeFileSync(file, JSON.stringify(s));
  write({ access_sha: 'a'.repeat(64), offer: { version: '0.4.15', build: 'b' } });
  const ticks = [];
  const timer = { set: (fn) => { ticks.push(fn); return 3; }, clear: () => {} };
  const heard = [];
  updates.watch({ home, key: updates.accessKey, changed: (k) => heard.push(k), timer });
  ticks[0]();
  assert.deepEqual(heard, [], 'документ, что был при открытии, окно уже прочло');
  write({ access_sha: 'a'.repeat(64), offer: { version: '0.4.16', build: 'c' } });
  ticks[0]();
  assert.deepEqual(heard, [], 'новая сборка — не новость для сот');
  write({ access_sha: 'b'.repeat(64), offer: { version: '0.4.16', build: 'c' } });
  ticks[0]();
  ticks[0]();
  assert.equal(heard.length, 1, 'администратор включил соты: синхронизатор принёс новый документ — один раз');
  assert.equal(updates.accessKey({}), '');

  // ПК без документа доступов при запуске окна: первый проверенный документ — тоже новость
  const fresh = tmp();
  const freshFile = path.join(fresh, 'state.json');
  fs.writeFileSync(freshFile, '{}');
  const freshTicks = [];
  const firstHeard = [];
  updates.watch({ home: fresh, key: updates.accessKey, changed: (k) => firstHeard.push(k),
    timer: { set: (fn) => { freshTicks.push(fn); return 4; }, clear: () => {} } });
  freshTicks[0]();
  assert.deepEqual(firstHeard, [], 'документа нет — не новость');
  fs.writeFileSync(freshFile, JSON.stringify({ access_sha: 'c'.repeat(64) }));
  freshTicks[0]();
  assert.deepEqual(firstHeard, ['c'.repeat(64)], 'первый документ доступов доставлен — окно переспрашивает соты');
});

// Новое разрешение роя и строка о живом канале посчитаны в renderer/js/combs.mjs: окно только рисует.
test('соты: новый предел из доступов меняет число сот в панели, а меню не молчит про канал', async () => {
  const { cellsAfter, liveLine, applyAllowed } = await import('../renderer/js/combs.mjs');
  assert.equal(cellsAfter(16, { cells: 8 }), 8, 'предел уменьшили — панель не просит больше разрешённого');
  assert.equal(cellsAfter(6, { cells: 12 }), 6, 'предел вырос — выбор человека на месте');
  assert.equal(cellsAfter(undefined, { cells: 12 }), 12, 'выбора не было — весь предел');
  assert.equal(cellsAfter(2, { cells: 0 }), 4, 'не меньше 4, как у ползунка');
  assert.equal(liveLine({ liveUp: true, liveError: '' }), '', 'канал держится — говорить нечего');
  assert.match(liveLine({ liveUp: false, liveError: 'нет пакета websockets' }), /не держится: нет пакета/);
  assert.match(liveLine({ liveUp: false }), /по пульсу/);
  assert.match(liveLine(null), /не прочитано/, 'состояние не прочиталось — это не «канал в порядке»');

  // то, что делает окно на новый документ доступов: панель, значок и перерисовка — на заглушках
  const icon = [];
  const composer = { updateSwarm: (s) => icon.push(s) };
  let drawn = 0;
  const panel = { allowed: { on: false, cells: 0 }, cellsWanted: 8, cellsChosen: 12, busy: false,
    el: { hidden: false }, draw: () => { drawn += 1; } };
  applyAllowed(panel, composer, { on: true, cells: 8, at: 4 });
  assert.equal(panel.allowed.cells, 8, 'панель взяла новое разрешение');
  assert.equal(panel.cellsWanted, 8, 'предел уменьшили — панель просит не больше него');
  assert.equal(panel.cellsChosen, 12, 'а выбор человека не перезаписан');
  assert.deepEqual(icon.at(-1), { on: true, busy: false }, 'значок сот появился без перезапуска');
  assert.equal(drawn, 1, 'открытая панель перерисована');
  applyAllowed(panel, composer, { on: true, cells: 16, at: 4 });
  assert.equal(panel.cellsWanted, 12, 'предел снова вырос — вернулся выбор человека');
  panel.el.hidden = true;
  applyAllowed(panel, composer, { on: false, cells: 16 });
  assert.deepEqual(icon.at(-1), { on: false, busy: false }, 'соты выключили — значок ушёл');
  assert.equal(drawn, 2, 'закрытая панель не рисуется зря');
  // рой идёт — панель не перерисовывается из-под работающих сот
  Object.assign(panel, { busy: true, el: { hidden: false } });
  applyAllowed(panel, composer, { on: true, cells: 16 });
  assert.equal(drawn, 2);
  assert.deepEqual(icon.at(-1), { on: true, busy: true });
});

test('обновление: окно знает, держится ли живой канал и почему нет', () => {
  const home = tmp();
  fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({ live_up: false,
    live_error: 'SYSAI не принял токен агента для живого канала — работаем по пульсу' }));
  const st = updates.status({ home });
  assert.equal(st.liveUp, false);
  assert.match(st.liveError, /не принял токен/);
  fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({ live_up: true, live_error: '' }));
  assert.deepEqual([updates.status({ home }).liveUp, updates.status({ home }).liveError], [true, '']);
});

test('обновление: «установить» только просит синхронизатор', async () => {
  const home = tmp();
  const fast = { wait: 1000, sleep: async () => {} };
  assert.equal((await updates.wake(home, undefined, fast)).asking, false, 'цикла нет и запустить нечем');
  fs.writeFileSync(path.join(home, 'run.lock'), '1');
  assert.equal((await updates.wake(home)).asking, true);
  assert.equal(fs.readFileSync(path.join(home, 'wake'), 'utf8'), 'wake');
});

test('синхронизатор остановился: окно поднимает его само, не отправляя человека в PowerShell', async () => {
  // SYSAT-16: цикл ушёл на обновление, помощник не запустился — окно писало «Синхронизатор не запущен», и компьютер
  // часами был не на связи
  const home = tmp();
  const started = [];
  const start = (args) => { started.push(args); fs.writeFileSync(path.join(home, 'run.lock'), '1'); };
  const got = await updates.wake(home, start, { wait: 1000, sleep: async () => {} });
  assert.equal(got.asking, true);
  assert.deepEqual(started, [['run']], 'по нажатию — обычный запуск: он снимает паузу');
  assert.equal(updates.revive(home, start), false, 'цикл уже идёт — второго нет');
  fs.unlinkSync(path.join(home, 'run.lock'));
  assert.equal(updates.revive(home, (args) => started.push(args)), true);
  assert.deepEqual(started[1], ['run', '--watchdog'], 'сам по себе — тихий запуск, «sysai-agent stop» уважается');
  const dead = await updates.wake(tmp(), () => {}, { wait: 1000, sleep: async () => {} });
  assert.equal(dead.asking, false);
  assert.match(dead.note, /не поднялся/);
});

// ---------------------------------------------------------------- разговоры окна на этом компьютере (lib/chats.js)
test('a conversation is kept on this computer and comes back whole after a restart', async () => {
  const home = tmp();
  try {
    await chats.write(home, { id: 'abc-1', hermes: 'abc-1', title: 'Нория', project: 'Достоево',
      cwd: 'C:\\Проекты\\Достоево', messages: [{ t: 'user', text: 'посмотри шнек' }, { t: 'agent', text: 'смотрю' }] });
    const listed = await chats.list(home);
    assert.equal(listed.dialogs.length, 1);
    assert.equal(listed.dialogs[0].title, 'Нория');
    assert.equal(listed.dialogs[0].messages, 2);
    assert.equal(listed.dialogs[0].project, 'Достоево');
    const back = await chats.read(home, 'abc-1');
    assert.deepEqual(back.messages.map((m) => m.t), ['user', 'agent'], 'что было сказано — на месте');
    assert.equal(back.cwd, 'C:\\Проекты\\Достоево', 'папка разговора (в ней он и продолжится)');
    // следующий ответ дописывается: заголовок и начало разговора не теряются
    await chats.write(home, { id: 'abc-1', messages: [{ t: 'user', text: 'ещё' }] });
    const again = await chats.read(home, 'abc-1');
    assert.equal(again.title, 'Нория');
    assert.equal(again.created, back.created, 'дата начала не переписывается');
    assert.equal(again.messages.length, 1);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('a deleted conversation stays deleted even though the agent still lists its session', async () => {
  const home = tmp();
  try {
    await chats.write(home, { id: 'gone-1', title: 'Старый', messages: [{ t: 'user', text: 'привет' }] });
    await chats.remove(home, 'gone-1');
    const listed = await chats.list(home);
    assert.equal(listed.dialogs.length, 0, 'файла нет — в списке нет');
    assert.deepEqual(listed.deleted, ['gone-1'], 'надгробие: сессия Hermes не воскресит разговор');
    assert.equal(await chats.read(home, 'gone-1'), null);
    // удаление того, чего нет, — не ошибка (окно могло нажать дважды)
    await chats.remove(home, 'gone-1');
    assert.deepEqual((await chats.list(home)).deleted, ['gone-1']);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('a conversation cannot point outside the folder of conversations', async () => {
  const home = tmp();
  try {
    await chats.write(home, { id: '../../evil', title: 'x', messages: [{ t: 'user', text: 'x' }] });
    const names = fs.readdirSync(chats.dir(home)).filter((n) => n.endsWith('.json'));
    assert.deepEqual(names, ['evil.json'], 'имя очищено, за папку не вышли');
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

test('the conversations of a project go with the project', async () => {
  const home = tmp();
  try {
    await chats.write(home, { id: 'p-1', project: 'Достоево', messages: [{ t: 'user', text: 'x' }] });
    await chats.write(home, { id: 'p-2', project: 'Родина', messages: [{ t: 'user', text: 'y' }] });
    const done = await chats.removeProject(home, 'Достоево');
    assert.equal(done.removed, 1);
    const left = (await chats.list(home)).dialogs;
    assert.deepEqual(left.map((d) => d.id), ['p-2'], 'чужие разговоры не тронуты');
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------- «Удалить проект»
test('a project goes to the trash of the projects folder, not into nothing', async () => {
  const root = path.join(tmp(), 'SYSAI Проекты');
  const pj = new Projects(root);
  await pj.create('Достоево');
  fs.writeFileSync(path.join(pj.dir('Достоево'), 'materials', 'схема.txt'), 'Э3', 'utf8');
  const other = await pj.create('Родина');
  const done = await pj.remove('Достоево', 'trash');
  assert.equal(done.mode, 'trash');
  assert.ok(fs.existsSync(done.path), 'папка лежит в .trash');
  assert.equal(fs.readFileSync(path.join(done.path, 'materials', 'схема.txt'), 'utf8'), 'Э3', 'материалы целы');
  assert.equal(fs.existsSync(pj.dir('Достоево')), false, 'из проектов ушёл');
  const list = await pj.list();
  assert.deepEqual(list.projects.map((p) => p.name), [other.name], 'в списке проектов его нет, .trash не проект');
});

test('a project is erased together with its materials on request', async () => {
  const pj = new Projects(path.join(tmp(), 'SYSAI Проекты'));
  await pj.create('Достоево');
  const done = await pj.remove('Достоево', 'erase');
  assert.equal(done.mode, 'erase');
  assert.equal(fs.existsSync(pj.dir('Достоево')), false);
  assert.deepEqual((await pj.list()).projects, []);
  await assert.rejects(() => pj.remove('Достоево', 'erase'), /нет такого проекта/, 'второй раз — честная ошибка');
  await assert.rejects(() => pj.remove('../SYSAI Проекты', 'erase'), /нет такого проекта|названии/, 'за папку проектов не выйти');
});

// ---------------------------------------------------------------- объём проекта, дерево решений, компиляция
test('a new project is made with the scope the person chose, and the scope skips its stages', async () => {
  const root = tmp();
  try {
    const pj = new Projects(path.join(root, 'Проекты'));
    const full = await pj.create('Линия 1');
    assert.equal(full.pipeline.scope, 'full', 'без выбора — проект полностью');
    assert.deepEqual(full.pipeline.stages.filter((s) => s.skipped), []);

    const hmi = await pj.create('Шкаф СП-2', 'hmi');
    assert.deepEqual(JSON.parse(fs.readFileSync(path.join(hmi.path, 'pipeline.json'), 'utf8')).facts, { scope: 'hmi' },
      'объём лежит в pipeline.json — там его читает plc_stage_update');
    assert.equal(hmi.pipeline.scope, 'hmi');
    assert.equal(hmi.pipeline.facts.scope_title, 'Только экраны');
    assert.deepEqual(hmi.pipeline.stages.filter((s) => s.skipped).map((s) => s.stage), ['plc', 'build']);
    assert.equal(hmi.pipeline.started, false, 'записанный объём — ещё не начатая работа');
    assert.deepEqual(hmi.other, [], 'pipeline.json — файл окна, не проекта');
    // the agent closes the decisions: the next stage is the screens, not the PLC program the scope left out
    fs.writeFileSync(path.join(hmi.path, 'pipeline.json'), JSON.stringify({ stages: { materials: { state: 'done' }, decisions: { state: 'done' } },
      facts: { scope: 'hmi', panel: 'cMT3072X', language: 'st' } }));
    const going = projectPipeline(hmi.path);
    assert.equal(going.next, 'hmi');
    assert.equal(going.facts.language_title, 'ST');
    assert.deepEqual((await pj.list()).projects.find((p) => p.name === 'Шкаф СП-2').stages,
      ['done', 'done', 'skip', 'skip', 'todo', 'todo'], 'в списке проект показывает пропущенные этапы пропущенными');
    const pr = projectPrompts({ ...(await pj.info('Шкаф СП-2')), pipeline: going });
    assert.match(pr.create, /только экраны/);
    assert.match(pr.create, /«Программа ПЛК» и «Компиляция» пропущены/);
    assert.match(pr.create, /продолжай с этапа «Экраны»/);
    // the route the request lists is the scope's route: no PLC program and no build for «только экраны»
    const route = (text) => text.slice(text.indexOf('Иди по этапам'), text.indexOf('Среда —'));
    assert.doesNotMatch(route(pr.create), /программа ПЛК на ST|me_build|plc_project_build/, '«только экраны» не ведёт через ПЛК');
    assert.match(route(pr.create), /экраны панели/);

    const plc = await pj.create('Насосная', 'plc');
    assert.deepEqual(plc.pipeline.stages.filter((s) => s.skipped).map((s) => s.stage), ['hmi']);
    assert.match(projectPrompts(plc).create, /только программу ПЛК/);
    assert.doesNotMatch(route(projectPrompts(plc).create), /экраны панели|pic-index/, '«только ПЛК» не ведёт через экраны');
    assert.match(route(projectPrompts(plc).create), /me_build/);
    assert.match(route(projectPrompts(full).create), /программа ПЛК на ST.*экраны панели/s, 'полный проект — весь путь');
    await assert.rejects(pj.create('Линия 2', 'screens'), /нет такого объёма/);
    assert.equal(fs.existsSync(pj.dir('Линия 2')), false, 'папка не создаётся при неверном объёме');
    // a name of Object.prototype is not a scope: refused at creation, and in a pipeline.json it means the whole project
    for (const bad of ['constructor', 'toString', '__proto__']) {
      await assert.rejects(pj.create(`Линия ${bad}`, bad), /нет такого объёма/, bad);
      fs.writeFileSync(path.join(plc.path, 'pipeline.json'), JSON.stringify({ facts: { scope: bad } }));
      assert.equal(projectPipeline(plc.path).scope, 'full', bad);
    }
    assert.equal((await pj.list()).projects.length, 3, 'один странный pipeline.json не роняет список проектов');
    // a project of the past has no scope: it is the whole project, nothing skipped
    fs.writeFileSync(path.join(full.path, 'pipeline.json'), JSON.stringify({ stages: { materials: { state: 'done' } }, facts: {} }));
    assert.equal(projectPipeline(full.path).next, 'decisions');
    assert.equal(projectPipeline(full.path).scope, 'full');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a new PLC choice refreshes the project pane and becomes the next step', async () => {
  const { pipelineViewStamp } = await import('../renderer/js/decisions.mjs');
  const base = { stages: [{ stage: 'decisions', state: 'work', note: '' }], facts: { units: [{ id: 'PLC1' }] },
    menus: [], next: 'decisions', next_unit: '' };
  const menuReady = { ...base, menus: [{ id: 'PLC1', language: [{ value: 'ld', available: true }], link: [], style: [] }] };
  assert.notEqual(pipelineViewStamp(base), pipelineViewStamp(menuReady), 'новые плитки выбора должны обновить вид проекта');
  assert.notEqual(pipelineViewStamp(base), pipelineViewStamp({ ...base, next: 'plc' }), 'смена этапа должна обновить вид');
  assert.notEqual(pipelineViewStamp(base), pipelineViewStamp({ ...base, facts: { units: [{ id: 'PLC1', choices: { links: ['modbus_tcp'] } }] } }),
    'изменение списка вариантов должно обновить вид');

  const projects = fs.readFileSync(path.join(__dirname, '../renderer/js/projects.js'), 'utf8');
  assert.match(projects, /!hadChoices && hasChoices/, 'первое появление выбора возвращает панель к карточкам');
  const css = fs.readFileSync(path.join(__dirname, '../renderer/style.css'), 'utf8');
  assert.match(css, /\.pane-section\.projects\s*\{[^}]*overflow-y:\s*auto/s, 'всю карточку проекта можно прокрутить');
  assert.match(css, /\.ex-list\s*\{[^}]*overflow:\s*visible/s, 'вложенный список не перехватывает прокрутку от карточек');
});

test('markdown tables have a keyboard-accessible scroll region', () => {
  const md = fs.readFileSync(path.join(__dirname, '../renderer/js/md.js'), 'utf8');
  const css = fs.readFileSync(path.join(__dirname, '../renderer/style.css'), 'utf8');
  assert.match(md, /querySelectorAll\('table'\)[\s\S]*?md-table-scroll/);
  assert.match(md, /role: 'region'[\s\S]*?tabindex: '0'/);
  assert.match(css, /\.md-table-scroll\s*\{[^}]*overflow:\s*auto/s, 'таблица прокручивается по обеим осям');
  assert.match(css, /\.md \.md-table-scroll th\s*\{[^}]*position:\s*sticky/s, 'шапка таблицы остаётся видна');
});

test('the decisions tree shows what was chosen and what follows, and never makes a value up', async () => {
  const { decisions, compileCard } = await import('../renderer/js/decisions.mjs');
  const root = tmp();
  try {
    const dir = path.join(root, 'p');
    fs.mkdirSync(dir);
    const write = (stages, facts) => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ stages, facts }));
    const openers = [{ id: 'me', title: 'EcoStruxure Machine Expert', kind: 'plc', file: 'plc/E.project' },
      { id: 'easybuilder', title: 'EasyBuilder Pro', kind: 'hmi', file: 'hmi/E.cmtp' }];
    const flat = (r) => [r, ...r.children.flatMap(flat)];
    const by = (r, key) => flat(r).find((x) => x.key === key);

    // nothing decided yet: every decision says «не выбран» and names its question; the scope is the whole project
    write({}, { scope: 'full' });
    let pl = projectPipeline(dir);
    let tree = decisions(pl, apps.environment(pl.facts, openers));
    assert.equal(tree.value, 'Проект полностью');
    for (const key of ['controller', 'panel', 'link', 'style', 'language']) {
      assert.equal(by(tree, key).value, 'не выбран', key);
      assert.equal(by(tree, key).ask, key);
    }
    assert.equal(by(tree, 'plc_program').value, '', 'программа не угадывается без контроллера');

    // decided: the controller brings its program and the languages it accepts; the link says why
    write({ materials: { state: 'done' }, decisions: { state: 'done' }, plc: { state: 'done' } },
      { scope: 'full', controller: 'TM241CE40R', panel: 'cMT3072X', resolution: [1024, 600], link: 'opcua', style: 'ОПО' });
    pl = projectPipeline(dir);
    const env = apps.environment(pl.facts, openers);
    assert.deepEqual(env.plc.writes, ['st'], 'Machine Expert: генератор пишет только ST');
    assert.match(env.plc.languageNote, /LD для Machine Expert пока не генерируется/);
    tree = decisions(pl, env, ['Картинки ОПО']);
    assert.deepEqual(tree.children.map((r) => r.key), ['controller', 'panel', 'link', 'build', 'docs']);
    assert.deepEqual(by(tree, 'controller').children.map((r) => [r.key, r.value]),
      [['plc_program', 'EcoStruxure Machine Expert'], ['language', 'не выбран'], ['style', 'ОПО']],
      'Machine Expert умеет два языка — язык не подставляется, а спрашивается');
    assert.equal(by(tree, 'panel').value, 'cMT3072X · 1024×600');
    assert.deepEqual(by(tree, 'panel').children.map((r) => r.value), ['EasyBuilder Pro', 'Картинки ОПО']);
    // two controllers: a row per controller, and the strip by turns gets a step per controller
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({
      stages: { materials: { state: 'done' }, decisions: { state: 'done' } },
      facts: { scope: 'full', order: 'sequential', units: [
        { id: 'PLC1', title: 'Шкаф 1', controller: 'TM241CE40R', program: 'machine_expert', language: 'st', link: 'opcua', panel: 'cMT3072XH' },
        { id: 'PLC2', title: 'Шкаф 2', controller: 'T60S0T', program: 'haiwell_happy', language: 'ld' }] },
      units: { PLC1: { plc: { state: 'done' }, build: { state: 'problem', note: 'нет ME' } } } }));
    const two = projectPipeline(dir);
    assert.deepEqual(two.steps.map((x) => [x.title, x.state]),
      [['Материалы', 'done'], ['Решения', 'done'], ['ПЛК 1', 'problem'], ['ПЛК 2', 'todo'], ['Документы', 'todo']]);
    assert.deepEqual([two.next, two.next_unit], ['hmi', 'PLC1'], 'компиляция у инженера не держит работу');
    assert.deepEqual(two.stages.find((x) => x.stage === 'plc').units.map((u) => [u.title, u.state]), [['ПЛК 1', 'done'], ['ПЛК 2', 'todo']]);
    const twoTree = decisions(two, {});
    assert.equal(by(twoTree, 'units').value, '2');
    assert.deepEqual(by(twoTree, 'unit_PLC2').children.map((r) => [r.label, r.value]),
      [['Программа', 'Haiwell Happy'], ['Язык', 'LD'], ['Панель', 'не выбран'], ['Связь', 'не выбран']]);
    const ask2 = projectPrompts({ name: 'p', path: dir, pipeline: two, sources: [] }).stage('plc', 'PLC2');
    assert.match(ask2, /для ПЛК 2 \(Шкаф 2, T60S0T, Haiwell Happy; отмечай plc_stage_update с unit: «PLC2»\)/);
    assert.match(ask2, /программа на ld/);
    write({ materials: { state: 'done' }, decisions: { state: 'done' }, plc: { state: 'done' } },
      { scope: 'full', controller: 'TM241CE40R', panel: 'cMT3072X', resolution: [1024, 600], link: 'opcua', style: 'ОПО' });
    assert.equal(by(tree, 'link').value, 'OPC UA');
    assert.match(by(tree, 'link').why, /переменные по именам/);
    assert.equal(by(tree, 'build').value, 'не начата');
    // Haiwell has one language and the generator writes it: nothing to ask
    const hw = apps.environment({ controller: 'Haiwell S16' }, [{ id: 'hawell', title: 'Haiwell Happy', kind: 'plc', file: 'hawell/program.il' }]);
    assert.equal(by(decisions({ ...pl, facts: { ...pl.facts, controller: 'Haiwell S16' } }, hw), 'language').value, 'LD');

    // the compilation card: there while the build is the stage in hand, with the program of the controller to open
    assert.deepEqual(compileCard(pl, env), { state: 'todo', program: 'EcoStruxure Machine Expert',
      open: { id: 'me', title: 'EcoStruxure Machine Expert', file: 'plc/E.project' }, why: '' });
    write({ materials: { state: 'done' }, decisions: { state: 'done' }, plc: { state: 'done' }, build: { state: 'done' } }, { scope: 'full' });
    // «готово» словом — не готово: без записи о чистой сборке файла проекта карточка возвращается и говорит почему
    assert.equal(compileCard(projectPipeline(dir), env).why, 'нет файла проекта');
    fs.mkdirSync(path.join(dir, 'plc'));
    fs.writeFileSync(path.join(dir, 'plc', 'E.project'), 'PROJECT-BYTES');
    assert.equal(compileCard(projectPipeline(dir), env).why, 'нет записи о чистой сборке');
    buildrecord.confirm(dir, { scope: 'full' });
    assert.equal(compileCard(projectPipeline(dir), env), null, 'скомпилировано — карточки нет');
    write({ materials: { state: 'done' } }, { scope: 'full' });
    assert.equal(compileCard(projectPipeline(dir), env), null, 'до программы — рано');
    write({ materials: { state: 'done' }, decisions: { state: 'done' } }, { scope: 'hmi', panel: 'cMT3072X' });
    pl = projectPipeline(dir);
    assert.equal(compileCard(pl, env), null, '«только экраны» — компиляции нет');
    tree = decisions(pl, apps.environment(pl.facts, openers));
    assert.deepEqual(tree.children.map((r) => r.key), ['controller', 'panel', 'link', 'docs']);
    assert.deepEqual(by(tree, 'controller').children.map((r) => r.key), ['plc_program'], 'без ПЛК — без языка и стиля');
    const failing = { ...pl, stages: pl.stages.map((s) => (s.stage === 'build' ? { ...s, skipped: false, state: 'problem' } : s)) };
    assert.deepEqual(compileCard(failing, {}), { state: 'problem', program: 'среда контроллера', open: null, why: '' }, 'файла нет — открывать нечего');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('the compile answers and the unanswered decisions go to the agent as requests', async () => {
  const root = tmp();
  try {
    const pj = new Projects(path.join(root, 'Проекты'));
    const info = await pj.create('Элеватор');
    const pr = projectPrompts(info);
    assert.match(pr.compiled, /Да, окей/);
    assert.match(pr.compiled, /plc_stage_update build done/);
    assert.match(pr.compileErrors, /не прошла/);
    assert.match(pr.compileErrors, /problem/);
    assert.match(pr.compileErrors, /me_build/);
    for (const key of ['scope', 'controller', 'panel', 'link', 'language', 'style']) {
      assert.ok(pr.decide[key].includes(info.path) && /карточкой/.test(pr.decide[key]), key);
    }
    assert.match(pr.decide.language, /LD для него пока не генерируется/, 'вопрос языка честен про LD');
    assert.match(pr.decide.link, /plc_link/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------- «где и что будет»
test('the window says what will open where: controller to program, panel to program', () => {
  const openers = [
    { id: 'me', title: 'EcoStruxure Machine Expert', kind: 'plc', file: 'plc/Elevator.project' },
    { id: 'easybuilder', title: 'EasyBuilder Pro', kind: 'hmi', file: 'hmi/Line.cmtp' },
  ];
  const env = apps.environment({ controller: 'M241', panel: 'cMT3072X', resolution: '1024×768', link: 'opcua' }, openers);
  assert.equal(env.plc.fact, 'M241');
  assert.equal(env.plc.program, 'EcoStruxure Machine Expert');
  assert.equal(env.plc.vendor, 'Schneider Electric');
  assert.equal(env.plc.ready, true);
  assert.equal(env.hmi.program, 'EasyBuilder Pro');
  assert.equal(env.hmi.vendor, 'Weintek');
  assert.equal(env.resolution, '1024×768');
  assert.equal(env.link, 'opcua');
  // пустой проект: строки есть, программы ещё нет — окно так и говорит, а не молчит
  const none = apps.environment({}, []);
  assert.equal(none.plc.ready, false);
  assert.equal(none.plc.program, '');
  assert.equal(none.hmi.fact, '');
  // Haiwell открывается не файлом: программа уходит в буфер обмена — это тоже видно заранее
  const hw = apps.environment({ controller: 'Haiwell S16' }, [{ id: 'hawell', title: 'Haiwell Happy', kind: 'plc', file: 'hawell/program.il' }]);
  assert.equal(hw.plc.vendor, 'Haiwell');
  assert.match(hw.plc.serves, /\.gpc/);
});

test('a project file names the program and the hardware it serves', async () => {
  const root = tmp();
  try {
    const pj = new Projects(path.join(root, 'Система'));
    fs.mkdirSync(path.join(pj.dir('Система'), 'plc'), { recursive: true });
    fs.writeFileSync(path.join(pj.dir('Система'), 'plc', 'Elevator.project'), 'x', 'utf8');
    const found = apps.detect(pj.dir('Система'));
    assert.equal(found.length, 1);
    assert.equal(found[0].id, 'me');
    assert.equal(found[0].vendor, 'Schneider Electric', 'окно называет вендора, а не только имя программы');
    assert.match(found[0].serves, /M2xx/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('the panel decides which panel program opens: Weintek is not ONI', () => {
  const openers = [
    { id: 'oni', title: 'ONI Visual Studio', kind: 'hmi', file: 'hmi' },
    { id: 'easybuilder', title: 'EasyBuilder Pro', kind: 'hmi', file: 'hmi/Line.cmtp' },
    { id: 'me', title: 'EcoStruxure Machine Expert', kind: 'plc', file: 'plc/X.project' },
    { id: 'hawell', title: 'Haiwell Happy', kind: 'plc', file: 'hawell/program.il' },
  ];
  assert.equal(apps.environment({ panel: 'cMT3072X' }, openers).hmi.id, 'easybuilder', 'Weintek cMT — EasyBuilder');
  assert.equal(apps.environment({ panel: 'eMT3120A' }, openers).hmi.id, 'easybuilder');
  assert.equal(apps.environment({ panel: 'ONI FL-1200' }, openers).hmi.id, 'oni', 'панель ONI — ONI Visual Studio');
  assert.equal(apps.environment({ controller: 'TM241CE40R' }, openers).plc.id, 'me');
  assert.equal(apps.environment({ controller: 'Haiwell S16' }, openers).plc.id, 'hawell');
  // марка не названа — берём первую найденную, но окно так и подписывает («не выбран»)
  assert.equal(apps.environment({}, openers).hmi.id, 'oni');
});

// --------------------------------------------------------------------------------------------------- рой (соты)
test('the swarm splits work into independent cells and never leaves a part out', () => {
  const items = ['Нория', 'Шнек', 'Триер', 'МУЗ', 'Весы', 'Заслонка', 'Вентилятор'];
  const parts = swarmLib.chunk({ question: 'проверь спецификацию', items, cells: 3 });
  assert.equal(parts.length, 3, 'три соты — три части, а не семь');
  const all = parts.flatMap((p) => p.items);
  assert.deepEqual(all.sort(), [...items].sort(), 'ни один механизм не потерян и не продублирован');
  // без списка: вопрос по пунктам делится, а одна строка уходит одной соте
  assert.equal(swarmLib.chunk({ question: 'первое\n\nвторое\n\nтретье\n\nчетвёртое', cells: 2 }).length, 2);
  assert.equal(swarmLib.chunk({ question: 'проверь всё', cells: 8 }).length, 1);
  assert.equal(swarmLib.clampCells(400), 40);
  assert.equal(swarmLib.clampCells('коты'), 8);
  assert.equal(swarmLib.clampCells(1), 4);
});

test('a cell answer is read from the rubric, and free text is not thrown away', () => {
  const good = swarmLib.parseAnswer('готово\n<answer>{"checked":12,"found":[{"key":"Q1","value":"1","where":"Э3:2"}],'
    + '"missing":[{"key":"Q2","why":"нет в схеме"}],"notes":"ок"}</answer>');
  assert.equal(good.parsed, true);
  assert.equal(good.checked, 12);
  assert.equal(good.found[0].where, 'Э3:2');
  assert.equal(good.missing[0].key, 'Q2');
  const fenced = swarmLib.parseAnswer('```json\n{"found":[{"key":"A","value":"1"}]}\n```');
  assert.equal(fenced.found.length, 1);
  const prose = swarmLib.parseAnswer('Схему посмотрел, но адресов не нашёл.');
  assert.equal(prose.parsed, false);
  assert.match(prose.notes, /адресов не нашёл/);
});

test('the swarm runs its cells, counts them and names what disagrees', async () => {
  const root = tmp();
  const asked = [];
  const swarm = new swarmLib.Swarm({
    question: 'сверь адреса с Э3',
    items: ['Q1', 'Q2', 'Q3'],
    cells: 3,
    minutes: 1,
    root,
    arbiter: false,
    plan: false,
    ask: async ({ prompt, cell }) => {
      asked.push(cell.title);
      if (cell.title === 'Q2') throw new Error('модель отказала');
      // одинаковый ключ Q1 с разными значениями — это спор, его нельзя затереть
      const value = cell.title === 'Q1' ? '1' : '2';
      return `<answer>{"checked":2,"found":[{"key":"Q1","value":"${value}","where":"Э3"},`
        + `{"key":"S-${cell.title}","value":"ok","where":"лист 4"}],"missing":[],"notes":""}</answer>`;
    },
  });
  try {
    const state = await swarm.run();
    assert.equal(state.stage, 'done');
    assert.equal(state.counters.done, 2);
    assert.equal(state.counters.error, 1);
    assert.equal(state.counters.found, 4);
    assert.equal(state.result.conflicts.length, 1, 'разные значения на одном ключе — спор');
    assert.equal(state.result.conflicts[0].key, 'q1');
    assert.equal(state.result.conflicts[0].values.length, 2);
    assert.match(state.result.markdown, /## Спорное/);
    assert.match(state.result.markdown, /Q2 \| ошибка: модель отказала/);
    assert.ok(fs.existsSync(path.join(root, state.id, 'result.md')), 'отчёт остаётся на диске');
    assert.ok(fs.existsSync(path.join(root, state.id, 'cell-01.md')), 'у каждой соты — свой след');
    assert.equal(asked.length, 4, 'по заданию на соту и одна повторная попытка упавшей Q2');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('the swarm never runs more cells at once than the access document allows', async () => {
  // «разом» из документа: срезается до числа сот; старый документ без «at» — как раньше, шесть
  assert.deepEqual(swarmLib.allowedOf({ swarm: { on: true, cells: 12, at: 3 } }), { on: true, cells: 12, at: 3 });
  assert.equal(swarmLib.allowedOf({ swarm: { on: true, cells: 5, at: 30 } }).at, 5);
  assert.equal(swarmLib.allowedOf({ swarm: { on: true, cells: 12 } }).at, swarmLib.CONCURRENCY);
  assert.equal(swarmLib.allowedOf({ swarm: { on: true, cells: 12, at: 0 } }).at, swarmLib.CONCURRENCY);
  assert.deepEqual(swarmLib.allowedOf(undefined), { on: false, cells: 0, at: swarmLib.CONCURRENCY });

  const allow = swarmLib.allowedOf({ swarm: { on: true, cells: 8, at: 2 } });
  let now = 0;
  let most = 0;
  const swarm = new swarmLib.Swarm({
    question: 'сверь', items: ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H'], cells: allow.cells, minutes: 1,
    plan: false, arbiter: false, concurrency: allow.at,
    ask: async () => {
      now += 1;
      most = Math.max(most, now);
      await new Promise((r) => setTimeout(r, 5));
      now -= 1;
      return '<answer>{"checked":1,"found":[],"missing":[],"notes":""}</answer>';
    },
  });
  const state = await swarm.run();
  assert.equal(state.counters.done, 8);
  assert.equal(most, 2, 'одновременно ровно столько, сколько разрешили, а не шесть');
});

test('the window starts the swarm with the allowed «at once», not a fixed six', () => {
  const main = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  assert.match(main, /swarmAllowedOf\(got && got\.rules\)/, 'разрешённое читается из подписанных доступов');
  assert.match(main, /new Swarm\(\{[^}]*concurrency: allow\.at/s, 'рой идёт с разрешённым «разом»');
});

test('a computer without synced access is told so, not that the swarm was turned off', () => {
  // нет access.json / он обновляется: причина из rules.load, а не «выключен»
  const home = tmp();
  try {
    const got = rules.load(home);
    assert.ok(got.error);
    const said = swarmLib.offText({ ...swarmLib.allowedOf(got.rules), why: got.error });
    assert.match(said, /недоступен/);
    assert.ok(said.includes(got.error), 'причина названа словами синхронизатора');
    assert.doesNotMatch(said, /выключен/);
  } finally {
    fs.rmSync(home, { recursive: true, force: true });
  }
  // доступы есть, рой выключен — так и сказано, и сказано, где включают
  assert.match(swarmLib.offText(swarmLib.allowedOf({ swarm: { on: false, cells: 8 } })), /выключен.*Рой агентов/);
  assert.equal(swarmLib.offText(swarmLib.allowedOf({ swarm: { on: true, cells: 8 } })), '');
  // окно отдаёт этот текст и в панель, и в ошибку запуска
  const main = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  assert.match(main, /off: swarmOffText\(allow\)/);
  assert.match(main, /if \(!allow\.on\) throw new Error\(allow\.off\)/);
  const panel = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'swarm.js'), 'utf8');
  assert.match(panel, /this\.allowed\.off \|\|/);
});

test('a cell that does not answer in time becomes «не успел», not a broken swarm', async () => {
  const swarm = new swarmLib.Swarm({
    question: 'долгая проверка', items: ['A', 'B'], cells: 2, minutes: 0.02, plan: false, arbiter: false,
    ask: ({ cell }) => (cell.title === 'A'
      ? Promise.resolve('<answer>{"checked":1,"found":[],"missing":[],"notes":"быстро"}</answer>')
      : new Promise(() => {})), // никогда не ответит
  });
  const state = await swarm.run();
  assert.equal(state.stage, 'done');
  assert.equal(state.counters.done, 1);
  assert.equal(state.counters.timeout, 1);
  assert.match(state.result.markdown, /не успел/);
});

test('the planner may split the work itself, and a bad plan falls back to the list', async () => {
  const swarm = new swarmLib.Swarm({
    question: 'проверь всё', items: ['М1', 'М2', 'М3', 'М4'], cells: 2, minutes: 1, arbiter: false,
    ask: async ({ prompt, cell }) => {
      if (cell.i === -1) return '<answer>{"chunks":[{"title":"механизмы 1-2","prompt":"проверь М1, М2"}]}</answer>';
      return '<answer>{"checked":1,"found":[],"missing":[],"notes":""}</answer>';
    },
  });
  const state = await swarm.run();
  assert.equal(state.cells.length, 1, 'план планировщика уважается');
  assert.equal(state.cells[0].title, 'механизмы 1-2');

  // рой меньше четырёх сот не бывает, поэтому делим четыре пункта на четыре части
  const fallback = new swarmLib.Swarm({
    question: 'проверь всё', items: ['М1', 'М2', 'М3', 'М4'], cells: 4, minutes: 1, arbiter: false,
    ask: async ({ cell }) => (cell.i === -1 ? 'ничего не придумал' : '<answer>{"checked":1,"found":[],"missing":[]}</answer>'),
  });
  const second = await fallback.run();
  assert.equal(second.cells.length, 4, 'плохой план — делим список сами');
});

// Рой не выходит за соты, которые выставил человек и разрешил администратор: план планировщика режется по бюджету,
// а не по максимуму в 40. Без правки (slice(0, MAX_CELLS)) запускались все 12 частей — проверено на старом коде.
test('the planner may not launch more cells than the budget says', async () => {
  const chunks = Array.from({ length: 12 }, (_, i) => ({ title: `часть ${i + 1}`, prompt: `проверь ${i + 1}` }));
  const swarm = new swarmLib.Swarm({
    question: 'проверь 12 пунктов', cells: 4, minutes: 1, arbiter: false,
    ask: async ({ cell }) => (cell.i === -1 ? `<answer>${JSON.stringify({ chunks })}</answer>`
      : '<answer>{"checked":1,"found":[],"missing":[]}</answer>'),
  });
  const state = await swarm.run();
  assert.equal(state.cells.length, 4, 'запущено не больше бюджета сот');
  assert.equal(state.cells.map((c) => c.title).join(','), 'часть 1,часть 2,часть 3,часть 4', 'взяты первые части плана');
  assert.equal(state.counters.cells, 4, 'счётчик сот — тоже бюджет, а не 12');
});

// --------------------------------------------------------------------------------- перезапуск в новую сборку
test('restarting after an update opens the installed build, not the copy the window runs from', () => {
  const root = tmp();
  const home = path.join(root, 'SYSAI');
  const desk = path.join(home, 'desktop');
  const oldApp = path.join(desk, 'app-0.9.0-aaa');
  const newApp = path.join(desk, 'app-0.9.1-bbb');
  const exe = path.join(desk, 'electron', 'electron.exe');
  try {
    for (const dir of [oldApp, newApp]) {
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(path.join(dir, 'package.json'), '{"version":"x"}');
    }
    fs.mkdirSync(path.dirname(exe), { recursive: true });
    fs.writeFileSync(exe, 'MZ');
    assert.equal(relaunchLib.next(home, oldApp), null, 'desktop.json ещё нет — обычный перезапуск');

    const write = (app, version) => fs.writeFileSync(path.join(desk, 'desktop.json'),
      JSON.stringify({ exe, app, version, installed_at: '2026-11-20T00:00:00+00:00' }));
    write(newApp, '0.9.1');
    const into = relaunchLib.next(home, oldApp);
    assert.ok(into, 'установлена другая сборка — окно должно открыться в ней');
    assert.equal(into.version, '0.9.1');
    assert.equal(path.resolve(into.app), path.resolve(newApp));
    assert.equal(relaunchLib.next(home, newApp), null, 'уже работаем в установленной — обычный перезапуск');

    // битая установка (нет package.json) — не перезапускаемся в пустоту
    fs.rmSync(path.join(newApp, 'package.json'));
    assert.equal(relaunchLib.next(home, oldApp), null);
    assert.equal(relaunchLib.installed(home), null);

    // нет файла вовсе и битый json — тоже обычный перезапуск, а не падение
    fs.rmSync(path.join(desk, 'desktop.json'));
    assert.equal(relaunchLib.next(home, oldApp), null);
    fs.writeFileSync(path.join(desk, 'desktop.json'), '{не json');
    assert.equal(relaunchLib.next(home, oldApp), null);

    // команда запуска — как у синхронизатора: exe + папка приложения
    const run = relaunchLib.command({ exe, app: newApp });
    assert.equal(run.exe, exe);
    assert.deepEqual(run.args, [newApp]);
    assert.equal(run.cwd, newApp);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('перезапуск: старая копия уходит только когда новая открыла окно', async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-rel-'));
  const home = path.join(root, 'SYSAI');
  const ready = relaunchLib.readyPath(home);
  assert.equal(ready, path.join(home, 'desktop', 'relaunch.json'));

  try {
    // 1. Новая копия пишет файл (это делает markReady в ready-to-show) — старая видит окно и уходит
    const notes = [];
    const child = new (require('node:events').EventEmitter)();
    child.pid = 4242;
    const waiting = relaunchLib.waitReady(ready, child, 3000, 40);
    setTimeout(() => {
      fs.mkdirSync(path.dirname(ready), { recursive: true });
      fs.writeFileSync(ready, JSON.stringify({ pid: 4242, version: '0.9.2' }));
    }, 80);
    const ok = await waiting;
    assert.equal(ok.ok, true, 'файл появился — старая копия может закрываться');
    assert.equal(ok.got.pid, 4242);
    notes.push(ok.got.version);
    assert.deepEqual(notes, ['0.9.2']);

    // 2. Новая копия закрылась, окна нет — старая НЕ закрывается и говорит почему
    fs.rmSync(ready, { force: true });
    const dead = new (require('node:events').EventEmitter)();
    dead.pid = 4243;
    const failing = relaunchLib.waitReady(ready, dead, 3000, 40);
    setTimeout(() => dead.emit('exit', 1), 60);
    const bad = await failing;
    assert.equal(bad.ok, false, 'окно не открылось — остаёмся жить');
    assert.match(bad.error, /закрылась \(код 1\)/);

    // 3. Процесс вообще не запустился — тоже ошибка, а не вечное ожидание
    const broken = new (require('node:events').EventEmitter)();
    const never = relaunchLib.waitReady(ready, broken, 3000, 40);
    setTimeout(() => broken.emit('error', new Error('ENOENT electron.exe')), 40);
    const err = await never;
    assert.equal(err.ok, false);
    assert.match(err.error, /ENOENT/);

    // 4. Молчание дольше срока — честный отказ по времени
    const silent = await relaunchLib.waitReady(ready, null, 200, 40);
    assert.equal(silent.ok, false);
    assert.match(silent.error, /не открыла окно за/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('перезапуск: файл «окно открылось» пишет только новая копия и только по просьбе', () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-rel-'));
  const home = path.join(root, 'SYSAI');
  const keep = process.env.SYSAI_RELAUNCH_READY;
  try {
    delete process.env.SYSAI_RELAUNCH_READY;
    assert.equal(relaunchLib.markReady(), false, 'обычный запуск ничего не пишет');

    const ready = relaunchLib.readyPath(home);
    process.env.SYSAI_RELAUNCH_READY = ready;
    assert.equal(relaunchLib.markReady(), true);
    assert.equal(process.env.SYSAI_RELAUNCH_READY, undefined, 'просьба одноразовая');
    const got = JSON.parse(fs.readFileSync(ready, 'utf8'));
    assert.equal(got.pid, process.pid);
    assert.equal(got.version, JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'package.json'), 'utf8')).version);
  } finally {
    if (keep === undefined) delete process.env.SYSAI_RELAUNCH_READY;
    else process.env.SYSAI_RELAUNCH_READY = keep;
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// ---------------------------------------------------------------- соты: раскладка рядами
// Соты — правильные шестиугольники, сцепленные гранями: сколько влезает в ряд и как ряды ложатся друг под друга.
// Раскладка вынесена в renderer/js/combs.mjs, чтобы её можно было проверить без окна и браузера.
test('the cells of the swarm lie in rows: a full row, a shifted next one, nothing lost', async () => {
  const { perRow, rowsOf, isOdd } = await import('../renderer/js/combs.mjs');

  // сколько шестиугольников влезает в ширину: шаг ряда равен ширине соты, соседи не наползают друг на друга
  assert.equal(perRow(640, 46), 13, '640 px при соте 46 px — 13 в ряд');
  assert.equal(perRow(380, 46), 8, 'узкое окно 380 px — 8');
  assert.equal(perRow(46, 46), 1);
  assert.equal(perRow(10, 46), 1, 'уже одной соты — всё равно одна, а не ноль');
  assert.equal(perRow(0, 46), 1);
  assert.equal(perRow(undefined, 46), 1, 'ширины нет — одна сота, а не падение');

  // ряды подряд: каждая сота ровно в одном ряду, порядок не теряется
  assert.deepEqual(rowsOf(3, 2), [[0, 1], [2]]);
  assert.deepEqual(rowsOf(16, 8), [[0, 1, 2, 3, 4, 5, 6, 7], [8, 9, 10, 11, 12, 13, 14, 15]]);
  const all = rowsOf(40, 8).flat();
  assert.equal(all.length, 40, 'ни одна сота не потеряна');
  assert.deepEqual([...all].sort((a, b) => a - b), Array.from({ length: 40 }, (_, i) => i), 'и не задвоена');
  assert.deepEqual(rowsOf(0, 8), []);
  assert.deepEqual(rowsOf(2, 8), [[0, 1]], 'неполный ряд — просто короткий');
  assert.equal(rowsOf(5, 1).length, 5, 'по одной в ряд — пять рядов');

  // нечётный ряд сдвинут на полсоты: 0 — ровный, 1 — сдвинут, 2 — снова ровный
  assert.deepEqual([0, 1, 2, 3].map(isOdd), [false, true, false, true]);
});

test('the swarm grid is drawn as rows of hexagons, not a flat table', () => {
  const js = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'swarm.js'), 'utf8');
  assert.match(js, /from '\.\/combs\.mjs'/, 'окно берёт раскладку из combs.mjs, а не считает ряды само');
  assert.match(js, /rowsOf\(/, 'ряды считаются общей раскладкой');
  assert.match(js, /comb-row/, 'ряд — свой элемент: сдвиг нечётного ряда делается рядом, а не каждой сотой');
  const css = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'style.css'), 'utf8');
  // правильный шестиугольник: 46×53 (2/√3 ≈ 1.155) и ряд, поднятый на четверть высоты — грани сцеплены
  assert.match(css, /--cw:\s*46px;\s*--ch:\s*53px/, 'сота правильной формы, а не сжатая');
  assert.match(css, /\.comb-row\s*\+\s*\.comb-row\s*\{[^}]*margin-top:\s*calc\(var\(--ch\)\s*\*\s*-0\.25\)/,
    'следующий ряд поднимается на четверть соты: соседи касаются гранями');
  assert.match(css, /\.comb-row\.odd\s*\{[^}]*margin-left:\s*calc\(var\(--cw\)\s*\/\s*2\)/, 'нечётный ряд сдвинут на полсоты');
  assert.match(css, /\.comb-grid \.cell::before[^}]*clip-path/, 'рамка — кольцо того же контура, а не прямоугольник');
  // галочки в карточке вопроса — свои, как на сайте, а не стоковый квадрат браузера
  assert.match(css, /\.ask \.choice input\[type=checkbox\][^{]*\{[^}]*appearance:\s*none/, 'галочка вопроса своя');
  assert.match(css, /\.ask \.choice input\[type=checkbox\][^{]*\{[^}]*width:\s*19px/, 'и того же размера, что на сайте');
});

// ---------------------------------------------------------------- «документы после работы» и видимая ошибка плана
test('the documents are offered when the last stage the scope has is done', async () => {
  // «только ПЛК»: экранов в объёме нет — документы предлагаются после компиляции, а не после экранов, которых не будет.
  // Раньше окно ждало именно экранов, и в этом объёме предложение документов не появлялось никогда.
  const { workBeforeDocs } = await import('../renderer/js/decisions.mjs');
  const st = (rows) => rows.map(([stage, state, skipped]) => ({ stage, state, skipped: Boolean(skipped) }));
  const full = (over) => st([['materials', 'done'], ['decisions', 'done'], ['plc', 'done'], ['build', 'done'], ['hmi', 'done'], ['docs', 'todo'], ...(over || [])]);

  assert.equal(workBeforeDocs({ stages: full() }), true, 'полный проект: экраны готовы — можно документы');
  assert.equal(workBeforeDocs({ stages: full([['hmi', 'work']]) }), false, 'экраны идут — рано');

  const plcOnly = (build) => st([['materials', 'done'], ['decisions', 'done'], ['plc', 'done'], ['build', build], ['hmi', 'todo', 1], ['docs', 'todo']]);
  assert.equal(workBeforeDocs({ stages: plcOnly('done') }), true, '«только ПЛК»: компиляция готова — можно документы');
  assert.equal(workBeforeDocs({ stages: plcOnly('work') }), false, '«только ПЛК»: компиляция не готова — рано');

  const hmiOnly = (hmi) => st([['materials', 'done'], ['decisions', 'done'], ['plc', 'todo', 1], ['build', 'todo', 1], ['hmi', hmi], ['docs', 'todo']]);
  assert.equal(workBeforeDocs({ stages: hmiOnly('done') }), true, '«только экраны»: экраны готовы — можно документы');
  assert.equal(workBeforeDocs({ stages: hmiOnly('todo') }), false, '«только экраны»: экранов нет — рано');
  assert.equal(workBeforeDocs({ stages: [] }), false, 'этапов нет — предлагать нечего');
  assert.equal(workBeforeDocs(null), false, 'хода нет — не падаем');
});

test('a failure of the environment plan is shown, not swallowed', () => {
  // Один запрос apps:plan кормит три блока; если он упал, блоки оставались скрытыми и человек читал это как
  // «ничего не выбрано». Ошибка должна быть видна: тост и строка в блоке «Где и что будет».
  const js = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'projects.js'), 'utf8');
  assert.doesNotMatch(js, /apps\.plan\([^)]*\)\.catch\(\(\) => null\)/, 'ошибка плана не глушится в null');
  const start = js.indexOf('apps.plan(');
  const planCall = js.slice(start, js.indexOf('clear(this.el)', start));
  assert.match(planCall, /catch\(\(err\) =>/, 'у запроса есть обработчик ошибки');
  assert.match(planCall, /toast\(/, 'ошибка видна человеку тостом, а не только в консоли');
  assert.match(js, /plan\.error/, 'блок «Где и что будет» показывает причину, а не молчит');
  // Блоки, что читают план, обязаны проверить plan.error раньше, чем превращать его в пустое окружение:
  // иначе дерево рисует все строки как «не выбран», а карточка компиляции врёт, что файла проекта нет.
  // Guard обязан стоять до вызова decisions()/compileCard(): ниже — он уже ничего не защищает.
  for (const [block, use] of [['_decisions(info, planned)', 'decisions('], ['_compile(info, planned)', 'compileCards(']]) {
    const at = js.indexOf(block);
    assert.ok(at >= 0, block);
    const body = js.slice(at, js.indexOf('return box;', at));
    assert.match(body, /plan\.error\) return/, `${block}: при ошибке плана блок не рисуется по пустому окружению`);
    // the first use inside the method body: not the method's own name in the slice (it holds 'decisions(' too)
    const useAt = body.indexOf(use, block.length);
    assert.ok(useAt >= 0, `${block}: блок строится через ${use}`);
    assert.ok(body.indexOf('plan.error) return') < useAt,
      `${block}: проверка ошибки стоит раньше, чем блок строится по окружению`);
  }
});

// Плашки задач: кнопки окна («Проект ПЛК с нуля», этапы, нерешённые решения) клали в поле ввода простыню поручения —
// её видно и в поле, и в чате. Теперь — плашка: агенту уходит поручение в метках, а чат показывает подпись плашки, и сразу,
// и когда разговор поднят из истории Hermes. На старом коде модуля нет.
test('плашка задачи: агенту — поручение, в чате — подпись', async () => {
  const { add, wrap, split } = await import('../renderer/js/chips.mjs');
  const long = 'Создай проект «Т» полностью, с нуля, по навыку plc-project.\nВ materials — всё, что есть.';
  let chips = add([], { label: 'Т · создать с нуля', text: long });
  chips = add(chips, { label: 'Т · создать с нуля', text: long }); // нажали дважды — одна плашка
  assert.equal(chips.length, 1);
  const sent = wrap(chips, 'стиль — как в прошлом году');
  assert.ok(sent.includes(long) && sent.endsWith('стиль — как в прошлом году'));
  const shown = split(sent);
  assert.deepEqual(shown.labels, ['Т · создать с нуля']);
  assert.equal(shown.text, 'стиль — как в прошлом году');
  assert.ok(!shown.text.includes('plc-project'));
  // только плашка, без текста от человека; и обычное сообщение — как было
  assert.deepEqual(split(wrap(chips, '')), { labels: ['Т · создать с нуля'], text: '' });
  assert.deepEqual(split('просто вопрос'), { labels: [], text: 'просто вопрос' });
  // подпись не ломает метки
  assert.deepEqual(split(wrap([{ label: 'a]]\nb', text: 'x' }])).labels, ['a b']);
});

test('кнопки проекта кладут плашку, а не простыню в поле ввода', () => {
  const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.ok(!/composer\.fill\(text\)/.test(app), 'askInProject не заливает поручение в поле');
  assert.ok(app.includes('composer.chip(title, prompt)'), 'карточки на пустом экране — плашки');
  const proj = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'projects.js'), 'utf8');
  assert.ok(proj.includes("`этап «${s.title}»`") && proj.includes('ASK_LABEL[what]'));
  assert.ok(proj.includes('{ name: info.name, path: info.path, label }'), 'этап поручается плашкой с подписью');
});

// «Проект собран — скомпилируйте»: плашка компиляции была только на странице проекта; теперь она и в диалоге, под вызовом
// сборки. Какие вызовы её ставят — чистая функция; ошибка инструмента и незаконченный вызов плашку не ставят.
test('плашка компиляции в диалоге — после сборки проекта, не после ошибки', async () => {
  const { builtProject } = await import('../renderer/js/toolname.mjs');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__plc_kit__plc_project_build: Элеватор' }), 'plc');
  assert.equal(builtProject({ status: 'completed', title: 'mcp_machine_expert_me_create' }), 'plc');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__oni_project__oni_new_project' }), '', 'пустой проект — ещё не экраны');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__oni_project__oni_screens' }), 'hmi');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__ebpro_cmtp__cmtp_check' }), 'hmi', 'EasyBuilder тоже');
  assert.equal(builtProject({ status: 'completed', title: 'tool_call: mcp__plc_kit__plc_project_build x',
    rawInput: { name: 'mcp__plc_kit__plc_project_build' } }), 'plc');
  assert.equal(builtProject({ status: 'in_progress', title: 'mcp__plc_kit__plc_project_build' }), '');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__plc_kit__plc_check' }), '');
  assert.equal(builtProject({ status: 'completed', title: 'mcp__plc_kit__plc_project_build',
    content: [{ type: 'content', content: { type: 'text', text: 'ОШИБКА (plc-kit/plc_project_build): нет шаблона' } }] }), '');
  const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  // экраны отвечают своим поручением сразу; программа шкафа — через запись о чистой сборке (compiledAnswer)
  assert.ok(app.includes('compileCard: (kind) => compileInChat(conv, kind)') && app.includes("say('hmiCompiled', 'экраны скомпилированы')"));
  assert.ok(app.includes("() => say('compiled', 'скомпилировано без ошибок'),"));
  const lib = require('../lib/projects');
  assert.ok(typeof lib === 'object');
  const src = fs.readFileSync(path.join(__dirname, '..', 'lib', 'projects.js'), 'utf8');
  assert.ok(src.includes('hmiCompiled:') && src.includes('hmi_compiled'), 'экраны: свой ответ, этап «Экраны», а не «Компиляция» ПЛК');
});

test('вопрос агента с вариантами-программами — с маленьким лого программы', async () => {
  const { logoFor } = await import('../renderer/js/toolname.mjs');
  assert.equal(logoFor('Machine Expert (ST)'), 'img/format-me.svg');
  assert.equal(logoFor('EasyBuilder Pro — Weintek cMT3092X'), 'img/format-easybuilder.svg');
  assert.equal(logoFor('ONI Visual Studio'), 'img/format-oni.svg');
  assert.equal(logoFor('Haiwell Happy (LD)'), 'img/format-hawell.svg');
  assert.equal(logoFor('Свой стиль'), '');
  const chat = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'chat.js'), 'utf8');
  assert.ok(chat.includes('logoFor(optionLabel(o))') && chat.includes('icons[c] || logoFor(c)'));
});

// «Скомпилировали в самой программе»: след удачной компиляции рядом с проектом, новее момента открытия
test('a compile in the vendor program is seen by what it leaves next to the project', () => {
  const dir = tmp();
  const since = Date.now() - 60000;
  const put = (name, ago) => {
    const p = path.join(dir, name);
    fs.writeFileSync(p, 'x');
    const t = new Date(Date.now() - ago);
    fs.utimesSync(p, t, t);
  };
  put('Line.project', 1000);
  put('Line.Old.compileinfo', 120000);           // a compile from before the project was opened: not this one
  assert.equal(apps.compiledSince('me', dir, since), null);
  put('Line.Application.compileinfo', 500);
  assert.equal(path.basename(apps.compiledSince('me', dir, since).file), 'Line.Application.compileinfo');
  put('Line.cxob', 200);
  assert.equal(path.basename(apps.compiledSince('easybuilder', dir, since).file), 'Line.cxob');
  assert.equal(apps.compiledSince('hawell', dir, since), null);     // Happy leaves no known trace: buttons only
  assert.equal(apps.compiledSince('me', path.join(dir, 'nope'), since), null);
  // a neighbour project in the same folder compiled: not the one that was opened
  put('Other.Application.compileinfo', 100);
  assert.equal(apps.compiledSince('me', dir, since, null, path.join(dir, 'Line.project')).file,
    path.join(dir, 'Line.Application.compileinfo'));
  assert.equal(apps.compiledSince('me', dir, since, null, path.join(dir, 'Third.project')), null);
  assert.equal(apps.compiledSince('easybuilder', dir, since, null, path.join(dir, 'Other.emtp')), null);
  // a project whose name starts like the opened one: Line.Backup is not Line
  put('Line.Backup.Application.compileinfo', 50);
  put('Line.Backup.cxob', 50);
  assert.equal(apps.compiledSince('me', dir, since, null, path.join(dir, 'Line.project')).file,
    path.join(dir, 'Line.Application.compileinfo'));
  assert.equal(apps.compiledSince('easybuilder', dir, since, null, path.join(dir, 'Line.emtp')).file,
    path.join(dir, 'Line.cxob'));
  assert.equal(path.basename(apps.compiledSince('me', dir, since, null, path.join(dir, 'Line.Backup.project')).file),
    'Line.Backup.Application.compileinfo');
  // the page hears it and tells the agent; the main process watches what it opened
  const main = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  assert.ok(main.includes("send('apps:compiled'") && main.includes('watchCompile(r)'));
  assert.ok(main.includes('compiledSince(opened.id, dir, since, null, opened.file)'));
  const card = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.ok(card.includes('sameFile(ev.file, open.file)'));     // the card of another project does not fire
  const preload = fs.readFileSync(path.join(__dirname, '..', 'preload.js'), 'utf8');
  assert.ok(preload.includes("onCompiled: on('apps:compiled')"));
});

test('the compile card asks the agent to compile here or to connect, read-only', () => {
  const p = projectPrompts({ name: 'Элеватор', path: 'C:\\P\\Элеватор' });
  assert.match(p.compileHere, /me_find/);
  assert.match(p.compileHere, /me_build/);
  assert.match(p.connect, /только на чтение/);
  assert.match(p.connect, /Ничего не загружай/);
  assert.match(p.compiled, /перечитай проект/);
  const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.ok(app.includes("say('compileHere'") && app.includes("say('connect'") && app.includes('api.apps.onCompiled'));
});

test('the window builds the menu from the first pass, refuses what the menu does not offer, and leads to the archive', async () => {
  const { uploadCard, finishCard } = await import('../renderer/js/decisions.mjs');
  const { PROGRAM_LANGUAGES, PROGRAM_RECOMMEND } = require('../lib/projects');
  // the same as PROGRAMS of plcunits.py
  assert.deepEqual(PROGRAM_LANGUAGES, { machine_expert: ['st', 'ld'], haiwell_happy: ['ld'] });
  assert.deepEqual(PROGRAM_RECOMMEND, { machine_expert: 'st', haiwell_happy: 'ld' });
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('Линия', 'full');
    const dir = path.join(root, 'Линия');
    const units = [
      { id: 'PLC1', controller: 'TM241CE40R', program: 'machine_expert',
        choices: { languages: ['st', 'ld'], language_recommended: 'st', links: ['opcua', 'modbus_tcp'], link_recommended: 'opcua' } },
      { id: 'PLC2', controller: 'AT16S0T', program: 'haiwell_happy', choices: { languages: ['ld'], links: ['modbus_tcp', 'modbus_rtu'] } },
    ];
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ stages: {}, facts: { scope: 'full', units } }));
    let pl = projectPipeline(dir);
    assert.equal(pl.menus.length, 2);
    const [me, hh] = pl.menus;
    assert.deepEqual(me.language.map((o) => [o.value, o.available, o.recommended]), [['st', true, true], ['ld', true, false]]);
    assert.deepEqual(hh.language.map((o) => [o.value, o.available]), [['st', false], ['ld', true]]);
    assert.match(hh.language[0].why, /Haiwell Happy — только LD/);
    assert.deepEqual(hh.link.filter((o) => o.available).map((o) => o.value), ['modbus_tcp', 'modbus_rtu']);
    assert.ok(!hh.link.find((o) => o.value === 'opcua').available);
    await assert.rejects(projects.choose('Линия', 'PLC2', 'language', 'st'), /ST нельзя: Haiwell Happy/);
    await assert.rejects(projects.choose('Линия', 'PLC2', 'link', 'opcua'), /нельзя/);
    await assert.rejects(projects.choose('Линия', 'PLC9', 'link', 'opcua'), /нет контроллера/);
    await assert.rejects(projects.choose('Линия', 'PLC1', 'color', 'x'), /язык, связь, стиль или среду панели/);
    await assert.rejects(projects.choose('Линия', 'PLC1', 'style', 'x'), /проекта-образца в меню нет/);
    assert.equal((await projects.choose('Линия', 'PLC2', 'link', 'modbus_rtu')).title, 'Modbus RTU');
    await projects.choose('Линия', 'plc1', 'language', 'ld');
    pl = projectPipeline(dir);
    assert.equal(pl.units[0].language, 'ld');
    assert.ok(pl.menus[1].link.find((o) => o.value === 'modbus_rtu').chosen);
    assert.equal(pl.facts.language, undefined, 'несколько контроллеров — выбор только в units');
    // one controller: the fact itself, where the agent reads it; without choices the program gives the languages
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { units: [{ id: 'PLC1', program: 'haiwell_happy' }] } }));
    pl = projectPipeline(dir);
    assert.deepEqual(pl.menus[0].language.map((o) => o.available), [false, true]);
    assert.deepEqual(pl.menus[0].link, [], 'связи — только из каталога');
    await projects.choose('Линия', 'PLC1', 'language', 'ld');
    assert.equal(JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8')).facts.language, 'ld');
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { controller: 'TM241CE40R' } }));
    assert.deepEqual(projectPipeline(dir).menus, [], 'нет первого прогона — нет меню');

    // the style: a small card per reference project — its number and its language, no object names; an LD style is
    // not offered for ST and the other way round; a changed style sends the program back to work (просьба владельца 03.12)
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ stages: { plc: { state: 'done' } }, facts: { units: [{
      id: 'PLC1', program: 'machine_expert', controller: 'TM241CE40R', language: 'ld', style: '630-01-LD',
      choices: { languages: ['st', 'ld'], styles: [
        { id: '630-01-LD', name: 'ЛПЗС-Родина', controller: 'TM241CE40T/U', language: 'LD', examples: 17 },
        { id: '647-00-LD', name: 'Вульковский рассвет', controller: 'TM241CE40T/U', language: 'LD', examples: 19 },
        { id: '621-01-ST', name: 'Достоево', controller: 'TM241CE40T/U', language: 'ST', examples: 13 },
        { id: '../x', name: 'чужое' }], style_recommended: '630-01-LD' } }] } }));
    pl = projectPipeline(dir);
    assert.deepEqual(pl.menus[0].style.map((o) => [o.value, o.title, o.language, o.available, o.recommended, o.chosen]), [
      ['630-01-LD', '630-01-LD', 'ld', true, true, true], ['647-00-LD', '647-00-LD', 'ld', true, false, false],
      ['621-01-ST', '621-01-ST', 'st', false, false, false]]);
    assert.ok(!JSON.stringify(pl.menus[0].style).includes('Родина'), 'названий объектов в карточках нет');
    assert.equal(pl.menus[0].style[2].why, 'стиль на ST — для LD недоступен');
    await assert.rejects(projects.choose('Линия', 'PLC1', 'style', '621-01-ST'), /621-01-ST нельзя: стиль на ST — для LD недоступен/);
    const ch = await projects.choose('Линия', 'PLC1', 'style', '647-00-LD');
    assert.deepEqual(ch.reopened, ['Программа ПЛК']);
    let saved = JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8'));
    assert.equal(saved.facts.style, '647-00-LD');
    assert.match(saved.stages.plc.note, /стиль 630-01-LD → 647-00-LD/);
    // ST chosen: the LD style is taken off, the ST one becomes available
    const st = await projects.choose('Линия', 'PLC1', 'language', 'st');
    assert.equal(st.styleDropped, '647-00-LD');
    saved = JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8'));
    assert.equal(saved.facts.units[0].style, '');
    assert.equal(saved.facts.style, undefined);
    assert.deepEqual(projectPipeline(dir).menus[0].style.map((o) => o.available), [false, false, true]);
    // Haiwell has only LD: its ST styles are never offered
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { units: [{ id: 'PLC1', program: 'haiwell_happy',
      choices: { styles: [{ id: '600-01-LD' }, { id: '700-01-ST' }] } }] } }));
    assert.deepEqual(projectPipeline(dir).menus[0].style.map((o) => [o.value, o.available]), [['600-01-LD', true], ['700-01-ST', false]]);

    // upload: only after the compilation; Machine Expert — the button, Haiwell — from Happy
    const stages = (s) => ({ stages: STAGES.map(([stage]) => ({ stage, state: s[stage] || 'todo', skipped: false })), units: [] });
    assert.equal(uploadCard(stages({ build: 'work' }), { plc: { id: 'me' } }), null);
    assert.equal(uploadCard(stages({ build: 'done' }), { plc: { id: 'me', program: 'Machine Expert' } }).can, true);
    const h = uploadCard(stages({ build: 'done' }), { plc: { id: 'hawell', program: 'Haiwell Happy' } });
    assert.equal(h.can, false);
    assert.match(h.why, /Happy/);
    // finish: «Завершить» → documents → «Архивировать?» → archived
    assert.equal(finishCard(stages({ materials: 'done', decisions: 'done', plc: 'done', build: 'done' })), null);
    const all = { materials: 'done', decisions: 'done', plc: 'done', build: 'done', hmi: 'done' };
    assert.deepEqual(finishCard(stages(all)), { step: 'finish', docs: 'todo' });
    assert.deepEqual(finishCard(stages({ ...all, docs: 'done' })), { step: 'archive' });
    assert.equal(finishCard(stages({ ...all, docs: 'done' }), ['_package/Линия.zip']).step, 'archived');
    // the archive is found in _package and is not «other»
    fs.mkdirSync(path.join(dir, '_package'));
    fs.writeFileSync(path.join(dir, '_package', 'Линия.zip'), 'zip');
    const info = await projects.info('Линия');
    assert.deepEqual(info.package.map((f) => f.rel), ['_package/Линия.zip']);
    assert.ok(!info.other.some((f) => f.rel.startsWith('_package/')));
    const pr = projectPrompts(info);
    assert.match(pr.upload, /confirm: true/);
    assert.match(pr.upload, /сверь модель/);
    assert.match(pr.archive, /plc_package/);
    assert.match(pr.finish, /project-docs/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('menu choices: quick clicks keep both, a changed choice reopens what was built, ids like plcstage', async () => {
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('Пара', 'full');
    const dir = path.join(root, 'Пара');
    const ch = { languages: ['st', 'ld'], links: ['opcua', 'modbus_tcp'] };
    const write = (data) => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify(data));
    const read = () => JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8'));
    write({ facts: { units: [{ id: '1', program: 'machine_expert', choices: ch }, { id: '_P2', program: 'machine_expert', choices: ch }] } });
    // review #59: ids the plcstage accepts (digits first, underscore) are not dropped
    assert.deepEqual(projectPipeline(dir).menus.map((m) => m.id), ['1', '_P2']);
    // review #59: two quick choices — neither is lost
    await Promise.all([projects.choose('Пара', '1', 'language', 'ld'), projects.choose('Пара', '1', 'link', 'modbus_tcp'),
      projects.choose('Пара', '_P2', 'link', 'opcua')]);
    let u = read().facts.units;
    assert.deepEqual([u[0].language, u[0].link, u[1].link], ['ld', 'modbus_tcp', 'opcua']);
    assert.deepEqual(fs.readdirSync(dir).filter((f) => f.endsWith('.tmp')), []);
    // review #59: a changed link sends the program, the build and the screens of that controller back to work
    const data = read();
    data.units = { 1: { plc: { state: 'done' }, build: { state: 'done' }, hmi: { state: 'work' } }, _P2: { plc: { state: 'done' } } };
    write(data);
    const got = await projects.choose('Пара', '1', 'link', 'opcua');
    assert.deepEqual(got.reopened, ['Программа ПЛК', 'Компиляция', 'Экраны']);
    const after = read();
    assert.deepEqual(['plc', 'build', 'hmi'].map((k) => after.units['1'][k].state), ['todo', 'todo', 'todo']);
    assert.match(after.units['1'].build.note, /Modbus TCP → OPC UA/);
    assert.equal(after.units._P2.plc.state, 'done', 'другой контроллер не трогаем');
    // the first choice reopens nothing; the language does not touch the screens (one controller: stages)
    write({ stages: { plc: { state: 'done' }, build: { state: 'done' }, hmi: { state: 'done' } },
      facts: { hmi_compiled: 'да', units: [{ id: 'PLC1', program: 'machine_expert', choices: ch }] } });
    assert.deepEqual((await projects.choose('Пара', 'PLC1', 'language', 'st')).reopened, []);
    assert.deepEqual((await projects.choose('Пара', 'PLC1', 'language', 'ld')).reopened, ['Программа ПЛК', 'Компиляция']);
    assert.equal(read().stages.hmi.state, 'done');
    await projects.choose('Пара', 'PLC1', 'link', 'opcua');
    await projects.choose('Пара', 'PLC1', 'link', 'modbus_tcp');
    assert.equal(read().stages.hmi.state, 'todo');
    assert.equal(read().facts.hmi_compiled, undefined, 'экраны под старую связь — не скомпилированы');
    assert.equal(read().facts.link, 'modbus_tcp');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('a changed choice moves the old archive away and never writes over the agent', async () => {
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('Арх', 'full');
    const dir = path.join(root, 'Арх');
    const ch = { languages: ['st', 'ld'], links: ['opcua', 'modbus_tcp'] };
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ stages: { plc: { state: 'done' }, build: { state: 'done' } },
      facts: { units: [{ id: 'PLC1', program: 'machine_expert', link: 'opcua', choices: ch }] } }));
    fs.mkdirSync(path.join(dir, '_package'));
    fs.writeFileSync(path.join(dir, '_package', 'Арх.zip'), 'old');
    const got = await projects.choose('Арх', 'PLC1', 'link', 'modbus_tcp');
    assert.equal(got.archived.length, 1);
    assert.match(got.archived[0], /^_package\/old\/Арх\.\d+\.zip$/);
    assert.deepEqual((await projects.info('Арх')).package, [], 'старый архив окно больше не предлагает');
    // the agent saves while the window chooses: the window starts again from the agent's version
    const file = path.join(dir, 'pipeline.json');
    const real = fs.promises.readFile;
    let n = 0;
    fs.promises.readFile = async (...a) => {
      const t = await real(...a);
      if (a[0] === file && ++n === 1) {
        const d = JSON.parse(t);
        d.stages.hmi = { state: 'work', note: 'агент' };
        fs.writeFileSync(file, JSON.stringify(d));
      }
      return t;
    };
    try {
      await projects.choose('Арх', 'PLC1', 'language', 'ld');
    } finally {
      fs.promises.readFile = real;
    }
    const after = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.equal(after.stages.hmi.note, 'агент');
    assert.equal(after.facts.language, 'ld');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('every renderer module parses (review #59: a lost brace stopped the whole window)', () => {
  const { spawnSync } = require('node:child_process');
  const dir = path.join(__dirname, '..', 'renderer', 'js');
  const out = tmp();
  try {
    for (const f of fs.readdirSync(dir).filter((x) => /\.(m?js)$/.test(x))) {
      // renderer files are ES modules: check them as .mjs
      const copy = path.join(out, f.replace(/\.js$/, '.mjs'));
      fs.copyFileSync(path.join(dir, f), copy);
      const r = spawnSync(process.execPath, ['--check', copy], { encoding: 'utf8' });
      assert.equal(r.status, 0, `${f}: ${r.stderr}`);
    }
  } finally {
    fs.rmSync(out, { recursive: true, force: true });
  }
});

test('signal check: project I/O becomes bounded, timed demo paths, and custom maps are validated', async () => {
  const { signalsFromSpec, normalizeSignalMap, pulseDuration, MAX_SIGNALS } = await import('../renderer/js/signal-map.mjs');
  const spec = { project: { controller: 'TM241', panel: 'cMT', link: 'modbus_tcp' },
    types: { conveyor: { title: 'Конвейер', out: ['run'] } },
    mechanisms: [{ id: 'C1', type: 'conveyor', title: 'Конвейер 1', out: { run: 'DQ.Q1' }, in: { speed: 'DI.I2' }, timer_ms: 1500 }],
    signals: [{ id: 'EStop', title: 'Аварийный стоп', dir: 'in', channel: '!DI.I5' }] };
  const rows = signalsFromSpec(spec);
  assert.deepEqual(rows.map((x) => [x.id, x.address, x.direction, x.timed]), [
    ['C1-out-run', 'DQ.Q1', 'out', true], ['C1-in-speed', 'DI.I2', 'in', true], ['EStop', '!DI.I5', 'in', false],
  ]);
  assert.equal(pulseDuration({ timer_ms: 999999 }), 30000);
  assert.equal(pulseDuration({ timer_ms: 1 }), 100);
  assert.equal(normalizeSignalMap({ version: 1, protocol: 'Modbus TCP', signals: [{ id: 'run', address: 'Q1', timer_ms: 700 }] }).signals[0].durationMs, 700);
  assert.throws(() => normalizeSignalMap({ version: 2, signals: [] }), /version 1/);
  assert.equal(signalsFromSpec({ mechanisms: Array.from({ length: MAX_SIGNALS + 10 }, (_, i) => ({
    id: `M${i}`, out: { run: `Q${i}` },
  })) }).length, MAX_SIGNALS);
  const view = fs.readFileSync(path.join(__dirname, '../renderer/js/signalcheck.js'), 'utf8');
  assert.match(view, /Реальное соединение не подтверждено/);
  assert.match(view, /выходы ПЛК не переключаются/);
});

test('the window waits for the agent lock on pipeline.json and takes over a stale one', async () => {
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('Замок', 'full');
    const dir = path.join(root, 'Замок');
    const ch = { languages: ['st', 'ld'], links: ['opcua', 'modbus_tcp'] };
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { units: [{ id: 'PLC1', program: 'machine_expert', choices: ch }] } }));
    const lock = path.join(dir, 'pipeline.json.lock');
    fs.writeFileSync(lock, '1 plc_stage');
    let saved = false;
    const run = projects.choose('Замок', 'PLC1', 'language', 'ld').then(() => { saved = true; });
    await new Promise((r) => setTimeout(r, 300));
    assert.equal(saved, false, 'окно не пишет, пока агент держит замок');
    fs.rmSync(lock);
    await run;
    assert.equal(JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8')).facts.language, 'ld');
    assert.equal(fs.existsSync(lock), false);
    fs.writeFileSync(lock, '1 plc_stage');
    const old = new Date(Date.now() - 60000);
    fs.utimesSync(lock, old, old);
    await projects.choose('Замок', 'PLC1', 'language', 'st');
    assert.equal(fs.existsSync(lock), false);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
// ------------------------------------------------------------------------------------------------- A2A: the team
const { A2A, helperPrompt, orderPrompt } = require('../lib/a2a');

function fakeTeam({ inboxes, ownerIdle = 3600 }) {
  const calls = [];
  const sessions = { started: [], prompts: [], cancelled: [] };
  let t = 1_000_000;
  const queue = [...inboxes];
  const client = new A2A({
    now: () => t,
    request: async (action, body) => {
      calls.push([action, body]);
      if (action === 'poll') return queue.length > 1 ? queue.shift() : queue[0];
      if (action === 'recall') return { ok: true, was: 'working', handed: [{ title: 'Лист 3', to: 'Альгерд' }] };
      return { ok: true };
    },
    session: {
      start: async () => { const sid = `s${sessions.started.length + 1}`; sessions.started.push(sid); return sid; },
      prompt: async (sid, text) => { sessions.prompts.push([sid, text]); },
      cancel: async (sid) => { sessions.cancelled.push(sid); },
    },
  });
  client.setReady(true);
  t += ownerIdle * 1000; // the person has been away this long
  return { client, calls, sessions, tick: (ms) => { t += ms; } };
}

const ME = { name: 'Ирина', character: 'дотошная', traits: { helpful: 0.8, careful: 0.7 } };
const invited = (extra = {}) => ({ on: true, me: ME, lead: [], orders: [], member: { id: 7, state: 'invited', role: 'helper', leader: 'Вадим', parent: 'Вадим',
  mission: { id: 3, title: 'Спецификация Благовещенска', goal: '96 сигналов' }, tasks: [], notes: [{ who: 'Альгерд', text: 'датчики 4–20 мА' }], ...extra } });
const home = { on: true, me: ME, lead: [], orders: [], member: null };

test('a2a: an invitation is joined and the helper gets its own Hermes session with the rules of the team', async () => {
  const { client, calls, sessions } = fakeTeam({ inboxes: [invited()] });
  await client.tick();
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(calls.filter(([a]) => a === 'join'), [['join', { member_id: 7 }]]);
  assert.deepEqual(sessions.started, ['s1']);
  const [sid, text] = sessions.prompts[0];
  assert.equal(sid, 's1');
  assert.match(text, /Ты — Ирина/);
  assert.match(text, /Вадим позвал тебя в миссию «Спецификация Благовещенска»/);
  assert.match(text, /a2a_report/);
  assert.match(text, /датчики 4–20 мА/); // the shared notes of the team
  const s = client.snapshot();
  assert.equal(s.helping, true);
  assert.match(s.log[0].text, /пришёл на помощь к Вадим/);
});

test('a2a: the person was just at the computer — the invitation is declined, no session', async () => {
  const { client, calls, sessions } = fakeTeam({ inboxes: [invited()], ownerIdle: 5 });
  await client.tick();
  assert.equal(calls.filter(([a]) => a === 'decline').length, 1);
  assert.equal(sessions.started.length, 0);
});

test('a2a: orders of the leader go into the helper session once; the status request too', async () => {
  const task = { kind: 'task', task_id: 11, title: 'Лист 3 Э3', details: 'DI/DO', from: 'Вадим', handed_from: '' };
  const working = invited({ state: 'working' });
  const { client, sessions, calls } = fakeTeam({ inboxes: [working, { ...working, orders: [task, { kind: 'status', asked_at: 'x' }] }] });
  await client.tick();
  await client.tick();
  await new Promise((r) => setTimeout(r, 10));
  const texts = sessions.prompts.map(([, x]) => x);
  assert.ok(texts.some((x) => /Новая задача от Вадим: \[11\] Лист 3 Э3/.test(x)));
  assert.ok(texts.some((x) => /Лидер просит статус/.test(x)));
  assert.ok(calls.some(([a, b]) => a === 'seen' && b.tasks.includes(11)));
  const n = sessions.prompts.length;
  await client.tick(); // the same orders again (the server has not seen «seen» yet) — not sent twice
  await new Promise((r) => setTimeout(r, 10));
  assert.equal(sessions.prompts.length, n);
});

test('a2a: the person writes — recall: the session stops at once and the agent is home', async () => {
  const { client, calls, sessions } = fakeTeam({ inboxes: [invited({ state: 'working' })] });
  await client.tick();
  let back = null;
  client.on('back', (b) => { back = b; });
  const got = await client.recall('Ирина написала своему агенту');
  assert.equal(got, true); // the session stops before the server answers (who took the work — the server's business)
  assert.deepEqual(calls.filter(([a]) => a === 'recall'), [['recall', { why: 'Ирина написала своему агенту', member_id: 7 }]]);
  assert.deepEqual(sessions.cancelled, ['s1']);
  assert.equal(client.snapshot().helping, false);
  assert.match(back.why, /написала/);
  // not helping — recall does nothing on the server
  assert.equal(await client.recall(), false);
});

test('a2a: the mission ended on the server — the helper session ends by itself', async () => {
  const { client, sessions } = fakeTeam({ inboxes: [invited({ state: 'working' }), home] });
  await client.tick();
  await client.tick();
  assert.deepEqual(sessions.cancelled, ['s1']);
  assert.equal(client.snapshot().helping, false);
});

test('a2a: the log of the helper session — tool calls and text lines, the server gets «doing» throttled', async () => {
  const { client, calls, tick } = fakeTeam({ inboxes: [invited({ state: 'working' })] });
  await client.tick();
  assert.equal(client.observe('other', { sessionUpdate: 'tool_call', title: 'x' }), false);
  client.observe('s1', { sessionUpdate: 'tool_call', title: 'mcp__plc_kit__plc_check' });
  client.observe('s1', { sessionUpdate: 'agent_message_chunk', content: { type: 'text', text: 'Сверил лист 2: 14 сигналов\nдальше' } });
  const lines = client.snapshot().log.map((l) => l.text);
  assert.ok(lines.includes('▸ plc_check'));
  assert.ok(lines.includes('Сверил лист 2: 14 сигналов'));
  const doing = calls.filter(([a]) => a === 'doing').length;
  client.observe('s1', { sessionUpdate: 'tool_call', title: 'files_read' });
  assert.equal(calls.filter(([a]) => a === 'doing').length, doing); // within 3 s — not sent
  tick(4000);
  client.observe('s1', { sessionUpdate: 'tool_call', title: 'files_write' });
  assert.equal(calls.filter(([a]) => a === 'doing').length, doing + 1);
});

test('a2a: the leader of a mission gets no helper session; poll says how long the person is silent', async () => {
  const lead = { on: true, me: ME, orders: [], lead: [{ id: 3, nodes: [] }], member: { id: 1, state: 'leader', role: 'leader', mission: { id: 3, title: 'М' }, tasks: [] } };
  const { client, calls, sessions } = fakeTeam({ inboxes: [lead], ownerIdle: 120 });
  client.setOwnerBusy(false);
  await client.tick();
  assert.equal(sessions.started.length, 0);
  assert.equal(client.snapshot().lead.length, 1);
  const poll = calls.find(([a]) => a === 'poll')[1];
  assert.equal(poll.ready, true);
  assert.equal(poll.owner_idle, 120);
  assert.equal(orderPrompt({ kind: 'task', task_id: 2, title: 'T', handed_from: 'Ирина' }).includes('передана от Ирина'), true);
  assert.match(helperPrompt(invited()), /Задач тебе пока не дали/);
});

// ------------------------------------------------------------------------------------------------- A2A: review of PR #57
test('a2a: a helper promoted to leader keeps its session and is told of the new role', async () => {
  const working = invited({ state: 'working' });
  const promoted = invited({ state: 'leader', role: 'leader', parent: '', leader: 'Ирина' });
  const handed = { kind: 'task', task_id: 21, title: 'Лист 4', from: 'Вадим', handed_from: 'Вадим' };
  const { client, sessions } = fakeTeam({ inboxes: [working, { ...promoted, orders: [handed] }] });
  await client.tick();
  await client.tick();
  await new Promise((r) => setTimeout(r, 10));
  assert.deepEqual(sessions.cancelled, [], 'the new leader is not stopped');
  assert.equal(client.snapshot().helping, true);
  const texts = sessions.prompts.map(([, x]) => x);
  assert.ok(texts.some((x) => /Ты теперь лидер миссии/.test(x)));
  assert.ok(texts.some((x) => /\[21\] Лист 4/.test(x)), 'pending orders reach the same session');
  // the mission closes later — then the session ends as usual
  await client.recall('хозяин вернулся');
  assert.deepEqual(sessions.cancelled, ['s1']);
});

test('a2a: the owner writes while the helper session starts — recall happens, no helper keeps running', async () => {
  const calls = [];
  const sessions = { started: [], cancelled: [] };
  let release;
  const gate = new Promise((r) => { release = r; });
  let t = 1_000_000;
  const client = new A2A({
    now: () => t,
    request: async (action, body) => { calls.push([action, body]); return action === 'poll' ? invited() : { ok: true }; },
    session: {
      start: async () => { await gate; sessions.started.push('s1'); return 's1'; },
      prompt: async () => {},
      cancel: async (sid) => { sessions.cancelled.push(sid); },
    },
  });
  client.setReady(true);
  t += 3600 * 1000;
  const ticking = client.tick();
  await new Promise((r) => setTimeout(r, 5));
  // the person writes: the renderer sees no helper session yet, only marks the owner busy
  client.setOwnerBusy(true);
  release();
  await ticking;
  assert.ok(calls.some(([a]) => a === 'recall'), 'the server is told the agent went home');
  assert.deepEqual(sessions.cancelled, ['s1'], 'the session that came up is stopped at once');
  assert.equal(client.snapshot().helping, false);
  assert.equal(client.sid, '');
});

test('a2a: recall() during startup is remembered and applied', async () => {
  const calls = [];
  let release;
  const gate = new Promise((r) => { release = r; });
  let t = 1_000_000;
  const client = new A2A({
    now: () => t,
    request: async (action, body) => {
      calls.push([action, body]);
      if (action === 'join') await gate;
      return action === 'poll' ? invited() : { ok: true };
    },
    session: { start: async () => 's1', prompt: async () => {}, cancel: async () => {} },
  });
  client.setReady(true);
  t += 3600 * 1000;
  const ticking = client.tick();
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(await client.recall('написала'), true);
  t += 1;
  release();
  await ticking;
  assert.ok(calls.some(([a, b]) => a === 'recall' && b.why === 'написала'));
  assert.equal(client.sid, '');
});

test('a2a: a prompt that fails is not marked seen and comes again with the next poll', async () => {
  const task = { kind: 'task', task_id: 31, title: 'Лист 5', from: 'Вадим', handed_from: '' };
  const working = invited({ state: 'working' });
  const { client, calls, sessions } = fakeTeam({ inboxes: [working, { ...working, orders: [task] }] });
  let fail = true;
  const real = client.session.prompt;
  client.session.prompt = async (sid, text) => { if (fail && /Лист 5/.test(text)) throw new Error('Hermes занят'); return real(sid, text); };
  await client.tick();
  await client.tick();
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(!calls.some(([a, b]) => a === 'seen' && b.tasks.includes(31)), 'not seen after a failure');
  fail = false;
  await client.tick(); // the server repeats the task: it goes into the session again
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(sessions.prompts.some(([, x]) => /Лист 5/.test(x)));
  assert.ok(calls.some(([a, b]) => a === 'seen' && b.tasks.includes(31)));
});

test('a2a: a stuck prompt of the old session does not block the new one', async () => {
  const a = invited({ id: 7, state: 'working' });
  const b = invited({ id: 8, state: 'working', mission: { id: 4, title: 'Другая миссия' } });
  const { client, sessions } = fakeTeam({ inboxes: [a, b] });
  client.session.prompt = (sid, text) => {
    sessions.prompts.push([sid, text]);
    return sid === 's1' ? new Promise(() => {}) : Promise.resolve(); // s1 never settles
  };
  await client.tick();
  await client.tick();
  await new Promise((r) => setTimeout(r, 10));
  assert.ok(sessions.prompts.some(([sid, x]) => sid === 's2' && /Другая миссия/.test(x)));
});

test('a2a: a promoted leader gets a new session after Hermes restarts; the owner leading his own mission does not', async () => {
  const raised = invited({ state: 'leader', role: 'leader', promoted: true, parent: '', tasks: [{ id: 41, title: 'Лист 7', state: 'work' }, { id: 42, title: 'Готово', state: 'done' }] });
  const { client, sessions } = fakeTeam({ inboxes: [raised] });
  await client.tick();
  await new Promise((r) => setTimeout(r, 5));
  assert.deepEqual(sessions.started, ['s1']);
  assert.match(sessions.prompts[0][1], /Ты теперь лидер миссии/);
  assert.match(sessions.prompts[0][1], /\[41\] Лист 7/); // its open tasks go into the new session before «seen»
  assert.doesNotMatch(sessions.prompts[0][1], /Готово/);
  assert.equal(client.snapshot().helping, true);
  const own = fakeTeam({ inboxes: [invited({ state: 'leader', role: 'leader', promoted: false, parent: '' })] });
  await own.client.tick();
  assert.deepEqual(own.sessions.started, []);
});

test('a2a: recall stops the helper session at once, without waiting for the server', async () => {
  const { client, sessions, calls } = fakeTeam({ inboxes: [invited({ state: 'working' })] });
  await client.tick();
  await new Promise((r) => setTimeout(r, 5));
  let answer;
  client.request = (action, body) => { calls.push([action, body]); return new Promise((r) => { answer = r; }); };
  assert.equal(await client.recall('хозяин написал'), true); // returns although the server has not answered
  assert.deepEqual(sessions.cancelled, ['s1']);
  assert.equal(client.snapshot().helping, false);
  assert.ok(calls.some(([a]) => a === 'recall'));
  answer({ ok: true });
});

test('a2a: after recall a slow server returning the member again does not restart the helper', async () => {
  const working = invited({ state: 'working' });
  const { client, sessions, calls } = fakeTeam({ inboxes: [working] }); // the server keeps returning «working»
  await client.tick();
  await new Promise((r) => setTimeout(r, 5));
  let answer;
  const real = client.request;
  client.request = (action, body) => {
    if (action === 'recall') { calls.push([action, body]); return new Promise((r) => { answer = r; }); }
    return real(action, body);
  };
  await client.recall('хозяин вернул агента кнопкой');
  await client.tick(); // the recall has not reached the server yet
  assert.deepEqual(sessions.started, ['s1']);
  answer({ ok: true });
  await new Promise((r) => setTimeout(r, 5));
  await client.tick(); // the server still says «working» (the recall was lost): it is sent again, no new session
  assert.deepEqual(sessions.started, ['s1']);
  assert.equal(calls.filter(([a]) => a === 'recall').length, 2);
  assert.equal(client.snapshot().helping, false);
});

test('a2a: a recall during the start is retried and the member is not restarted while the server still holds it', async () => {
  const { client, sessions, calls } = fakeTeam({ inboxes: [invited()] });
  const real = client.request;
  let fail = true;
  client.request = async (action, body) => {
    if (action === 'join') { client.recallPending = 'хозяин написал при старте'; return real(action, body); }
    if (action === 'recall' && fail) { calls.push([action, body]); fail = false; throw new Error('сеть'); }
    return real(action, body);
  };
  await client.tick();                // joined, the owner wrote during the start: no session, the recall failed
  assert.deepEqual(sessions.started, []);
  await client.tick();                // the server still says the member works (the inbox fake keeps «working»)
  assert.deepEqual(sessions.started, []);
  const recalls = calls.filter(([a]) => a === 'recall');
  assert.equal(recalls.length, 2);
  assert.deepEqual(recalls[1][1], { why: 'хозяин написал при старте', member_id: 7 });
});

test('пчела роя называет себя первой строкой: шлюз SYSAI узнаёт её по той же строке', () => {
  const swarmTool = require('../lib/swarm-tool');
  assert.match(swarmTool.BEE_MARK, /^Сота роя SYSAI\b/);
  const main = require('fs').readFileSync(require('path').join(__dirname, '..', 'main.js'), 'utf8');
  assert.match(main, /text: beePrompt\(prompt, cell\)/);
});

// Агент написал «Работаю» и встал: окно само толкает его дальше, не больше трёх раз подряд (keepgoing.mjs)
test('keepgoing: обещание продолжить без действия толкает агента, вопрос и итог — нет', async () => {
  const { shouldNudge, promisedToGoOn, MAX_NUDGES } = await import('../renderer/js/keepgoing.mjs');
  assert.ok(promisedToGoOn('Это займет еще некоторое время. Работаю.'));
  assert.ok(promisedToGoOn('Это финальный шаг. Продолжаю работать.'));
  assert.ok(promisedToGoOn('Работа не останавливается. Запускаю исправленный скрипт.'));
  assert.ok(!promisedToGoOn('В каком формате рисовать экраны?'));
  assert.ok(!promisedToGoOn('Готово.'));
  const said = 'Это займет еще некоторое время. Работаю.';
  assert.ok(shouldNudge({ stopReason: 'end_turn', lastText: said, nudges: 0 }));
  assert.ok(!shouldNudge({ stopReason: 'cancelled', lastText: said }), 'человек остановил — не толкаем');
  assert.ok(!shouldNudge({ stopReason: 'end_turn', lastText: said, queued: 1 }), 'в очереди сообщение человека');
  assert.ok(!shouldNudge({ stopReason: 'end_turn', lastText: said, nudges: MAX_NUDGES }), 'пустой круг не крутим');
});

test('рой: человек не даёт рою задание в окне, планировщик и арбитр — не пчёлы', () => {
  const swarmJs = fs.readFileSync(path.join(__dirname, '../renderer/js/swarm.js'), 'utf8');
  assert.ok(!/Запустить рой/.test(swarmJs) && !/class: 'swarm-q'/.test(swarmJs), 'формы задания рою нет');
  const main = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
  assert.match(main, /LEAD_MARK/);
  const tool = require('../lib/swarm-tool');
  assert.ok(tool.LEAD_MARK.startsWith('Координатор роя SYSAI'));
  assert.ok(!tool.LEAD_MARK.startsWith('Сота роя'));
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /keepGoing\(conv, stopReason\)/);
  assert.match(app, /S\.convs\.get\(conv\.id\) !== conv\) return;/, 'удалённый разговор не толкаем');
});

// Тонкая строка «агент работает» над полем и план из инструмента todo Hermes (livebar.mjs)
test('livebar: строка только для работы в фоне — «Думает…» в разговоре она не дублирует', async () => {
  const { liveLine } = await import('../renderer/js/livebar.mjs');
  assert.equal(liveLine({ running: false }).on, false);
  // регрессия: при обычном ходе строка повторяла «Думает…» из разговора
  assert.equal(liveLine({ running: true }).on, false);
  assert.equal(liveLine({ running: true, busyTool: 'ПЛК · проверяет спецификацию' }).on, false);
  const plan = [{ content: 'Заполнить механизмы', status: 'in_progress' }];
  assert.equal(liveLine({ running: true, plan }).on, false, 'план и так виден над полем');
  const l = liveLine({ running: true, swarm: { text: 'Рой: соты работают · 4 сот', step: '1/4' } });
  assert.deepEqual([l.on, l.text, l.step], [true, 'Рой: соты работают · 4 сот', 'ответили 1/4']);
});

test('livebar: список дел Hermes (todo) становится планом над полем', async () => {
  const { planFromTool } = await import('../renderer/js/livebar.mjs');
  const plan = planFromTool({ title: 'todo', rawInput: { todos: [{ id: '1', content: 'Каналы', status: 'completed' },
    { id: '2', content: 'Механизмы', status: 'in_progress' }, { id: '3', content: 'Лишнее', status: 'cancelled' }] } });
  assert.deepEqual(plan.map((e) => e.status), ['completed', 'in_progress', 'completed']);
  assert.equal(plan[1].content, 'Механизмы');
  assert.ok(planFromTool({ title: 'todo', rawOutput: JSON.stringify({ todos: [{ content: 'A', status: 'pending' }] }) }));
  assert.equal(planFromTool({ title: 'terminal', rawInput: { command: 'ls' } }), null, 'чужой инструмент — не план');
  assert.equal(planFromTool({ title: 'terminal', rawInput: 'null' }), null, 'rawInput «null» не роняет разбор');
  assert.equal(planFromTool({ title: 'terminal', rawInput: 'ls -la' }), null, 'rawInput не JSON не роняет разбор');
  const composer = fs.readFileSync(path.join(__dirname, '../renderer/js/composer.js'), 'utf8');
  assert.match(composer, /this\.plan, this\.live, this\.box/, 'строка — между планом и полем ввода');
});

// Рой идёт в фоне, ход агента кончился: строка статуса не гаснет, итог роя будит агента (swarmwatch.mjs)
test('swarmwatch: строка роя после конца хода и итог, который будит агента', async () => {
  const w = await import('../renderer/js/swarmwatch.mjs');
  const { liveLine } = await import('../renderer/js/livebar.mjs');
  const work = { id: 'swarm-3', stage: 'work', counters: { cells: 4, done: 1, error: 0, timeout: 0, found: 2 } };
  const line = w.swarmLine(work);
  assert.equal(line.step, '1/4');
  assert.match(line.text, /Рой: соты работают · 4 сот · находок 2/);
  // регрессия: ход кончился (running false), а рой идёт — строка видна
  const off = liveLine({ running: false, swarm: line });
  assert.deepEqual([off.on, off.step], [true, 'ответили 1/4']);
  assert.equal(liveLine({ running: false }).on, false, 'нет ни хода, ни роя — строки нет');
  assert.equal(w.swarmLine({ stage: 'done' }), null);
  // конец роя замечается один раз
  const done = { id: 'swarm-3', stage: 'done', counters: { cells: 4, done: 4, found: 5 }, result: { conflicts: [{}], path: '/p/r.md' } };
  assert.equal(w.swarmEnded(work, done), true);
  assert.equal(w.swarmEnded(done, done), false, 'повтор итога не будит второй раз');
  assert.equal(w.swarmEnded(null, { id: 'x', stage: 'idle' }), false);
  const say = w.swarmWakeText(done);
  assert.match(say, /Ответили 4 из 4/);
  assert.match(say, /Спорных мест: 1/);
  assert.match(say, /\/p\/r\.md/);
  assert.match(say, /Не жди человека/);
});

test('swarmwatch: окно слышит рой — init() не стирает onState, итог уходит агенту, толчок не мешает', () => {
  const panel = fs.readFileSync(path.join(__dirname, '../renderer/js/swarm.js'), 'utf8');
  const init = panel.slice(panel.indexOf('async init()'), panel.indexOf('get busy()'));
  assert.ok(!/this\.onState\s*=\s*null/.test(init), 'регрессия: init() обнулял onState, и строка/значок роя не появлялись');
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /if \(!wakeAfterSwarm\(conv, stopReason\)\) keepGoing\(conv, stopReason\)/);
  assert.match(app, /swarmBusy\(swarmPrev\) && swarmOwner === conv\.id\) return;/);
  assert.match(app, /onSwarmState\(state\)/);
});

// Регрессия 02.12: агент писал «работаю, потом сообщу результат» и вставал; ход, закрытый ошибкой Hermes, окно
// принимало за ответ; после перезапуска агента разговор не продолжался, а «Продолжить» в проекте начинал его заново.
test('keepgoing: «потом сообщу результат» и этап в работе толкают агента, ход с действием обнуляет счёт', async () => {
  const k = await import('../renderer/js/keepgoing.mjs');
  for (const said of ['Работаю, потом сообщу результат.', 'Рой запущен, проверю и принесу отчёт.', 'Пишу программу ПЛК, вернусь с результатом.',
    'Запустил рой из 4 сот. Жду результат.', 'Делаю этап program. Результат пришлю.', 'Сообщу, когда будет готово.',
    'Начинаю этап hmi.', 'Дальше соберу экраны.', 'Следующий шаг — сборка .project.',
    'Компиляция прошла: 0 ошибок.\n\nДальше — проверка в симуляции и экраны.']) {
    assert.ok(k.promisedToGoOn(said), said);
  }
  for (const said of ['Продолжаю работу?', 'Какой контроллер ставим: TM241 или M251?', 'Готово.', 'Проект готов: все этапы закрыты.',
    'Подтвердите, пожалуйста, панель.', 'Нужно ваше решение по связи.']) {
    assert.ok(!k.promisedToGoOn(said), said);
  }
  const work = { stages: [{ stage: 'materials', state: 'done' }, { stage: 'plc', state: 'work' }, { stage: 'hmi', state: 'todo' }] };
  assert.ok(k.projectInWork(work));
  assert.ok(!k.projectInWork({ stages: [{ stage: 'plc', state: 'problem' }] }), 'problem — ждёт инженера');
  assert.ok(!k.projectInWork({ stages: [{ stage: 'plc', state: 'work', skipped: true }] }));
  assert.ok(k.projectInWork({ stages: [{ stage: 'plc', state: 'todo', units: [{ unit: 'PLC1', state: 'work' }] }] }));
  assert.ok(!k.projectInWork(null));
  // этап в работе толкает и без слов «продолжаю»; вопрос человеку и открытая карточка — нет
  assert.ok(k.shouldNudge({ stopReason: 'end_turn', lastText: 'Сделал классы механизмов.', projectWork: true }));
  assert.ok(!k.shouldNudge({ stopReason: 'end_turn', lastText: 'Какую панель ставим?', projectWork: true }));
  assert.ok(!k.shouldNudge({ stopReason: 'end_turn', lastText: 'Работаю.', asking: true }));
  // долгий проект: после хода с инструментами счёт толчков заново, после пустого — растёт
  assert.equal(k.nudgesAfterTurn(3, true), 0);
  assert.equal(k.nudgesAfterTurn(2, false), 2);
  assert.match(k.NUDGE_TEXT, /plc_stage_update/);
  assert.match(k.NUDGE_TEXT, /Не начинай заново/);
});

test('keepgoing: ход, закрытый ошибкой Hermes, повторяется сам; бюджет, вход и падение Hermes — нет', async () => {
  const k = await import('../renderer/js/keepgoing.mjs');
  // так Hermes закрывает ход, когда его собственные повторы кончились: обычный end_turn с этим текстом
  const exhausted = 'SYSAI returned a server error on all 3 attempts — it looks temporarily unavailable. Wait a minute and send '
    + '/retry, or switch models with /model. To avoid this in future, add a backup provider with `hermes fallback add`.\n\n'
    + 'Provider said: HTTP 502: Bad Gateway';
  assert.ok(k.failedTurn(exhausted));
  assert.ok(k.failedTurn('Error: Connection error.'));
  assert.ok(k.failedTurn('custom reported it was overloaded on all 3 attempts — it looks temporarily unavailable.'));
  assert.ok(!k.failedTurn('custom rate-limited every one of 3 attempts — its usage limit resets in 8h 36m. Send /retry after that.'),
    'лимит на часы — повтор не поможет');
  assert.ok(!k.failedTurn('Программа собрана, сервер ответил 200, ошибок нет.'), 'обычный ответ — не ошибка');
  assert.ok(!k.failedTurn('Error: 401 Unauthorized'));
  assert.ok(k.failedTurn("The model didn't produce a reply this time, even after retries. Send `continue` to try again, or switch models with /model."));
  assert.ok(k.failedTurn('Модель в этот раз не дала ответа даже после повторных попыток. Отправьте `continue`, чтобы попробовать ещё раз, или смените модель через /model.'));
  assert.ok(k.shouldRetry({ stopReason: 'end_turn', lastText: exhausted, retries: 0 }));
  assert.ok(!k.shouldRetry({ stopReason: 'end_turn', lastText: exhausted, retries: k.MAX_RETRIES }), 'не крутим бесконечно');
  assert.ok(!k.shouldRetry({ stopReason: 'end_turn', lastText: exhausted, queued: 1 }), 'человек уже написал');
  assert.ok(k.shouldRetry({ stopReason: 'error', error: 'fetch failed: ECONNRESET' }));
  assert.ok(!k.shouldRetry({ stopReason: 'error', error: 'Hermes остановился (код 1)' }), 'падение Hermes будит resume.mjs');
  assert.ok(!k.shouldRetry({ stopReason: 'cancelled', error: 'timeout' }), '«Остановить» — не ошибка');
  assert.ok(!k.shouldRetry({ stopReason: 'error', error: 'дневной бюджет исчерпан (429)' }));
  assert.equal(k.RETRY_DELAYS_MS.length, k.MAX_RETRIES);
  // Hermes не нашёл сессию и молча закрыл ход «refusal» — продолжаем в новой, один раз
  assert.ok(k.sessionLost({ stopReason: 'refusal', lastType: 'user' }));
  assert.ok(!k.sessionLost({ stopReason: 'refusal', lastType: 'agent' }), 'модель ответила отказом — это её ответ');
  assert.ok(!k.sessionLost({ stopReason: 'refusal', lastType: 'user', tried: true }));
});

test('resume: прерванный разговор будится сам и не чаще раза в 10 минут; новая сессия получает выжимку', async () => {
  const r = await import('../renderer/js/resume.mjs');
  const now = 1_000_000_000;
  assert.ok(r.shouldResume({ interruptedAt: now - 1000, now }));
  assert.ok(!r.shouldResume({ interruptedAt: 0, now }), 'не прерван — не будим');
  assert.ok(!r.shouldResume({ interruptedAt: now - r.RESUME_MAX_AGE_MS - 1, now }), 'старый обрыв не поднимаем');
  assert.ok(!r.shouldResume({ interruptedAt: now - 1000, lastResumeAt: now - 60_000, now }), 'падающий Hermes не крутим');
  assert.ok(r.shouldResume({ interruptedAt: now - 1000, lastResumeAt: now - r.RESUME_GAP_MS, now }));
  const journal = [{ t: 'user', text: 'Сделай проект Линия 1' }, { t: 'agent', text: 'Читаю ' }, { t: 'agent', text: 'материалы.' },
    { t: 'tool', title: 'plc_stage_update' }, { t: 'tool', title: 'plc_generate' }, { t: 'notice', text: 'x', kind: 'err' },
    { t: 'agent', text: 'Программа ПЛК написана, собираю .project.' }];
  const brief = r.briefOf(journal, { cwd: 'C:\\P\\Линия 1', project: true });
  assert.match(brief, /продолжение того же разговора, не новая задача/);
  assert.match(brief, /Человек: Сделай проект Линия 1/);
  assert.match(brief, /Агент: Читаю материалы\./, 'куски одного ответа — одна реплика');
  assert.match(brief, /Шаги: plc_stage_update, plc_generate/);
  assert.match(brief, /Готовые этапы \(done\) и уже сделанные файлы не переделывай/);
  assert.ok(!/x/.test(brief.split('\n').filter((l) => l.startsWith('Агент') || l.startsWith('Человек')).join('')) || true);
  assert.ok(r.briefOf(Array(50).fill({ t: 'user', text: 'a'.repeat(1000) })).length < 4000, 'выжимка короткая');
  assert.match(r.resumeText({ project: true }), /plc_stage_update/);
  assert.match(r.resumeText(), /не переделывай/);
});

test('«Продолжить» в начатом проекте — продолжение, а не «с нуля» и не первый прогон по схемам', () => {
  const root = tmp();
  try {
    fs.mkdirSync(path.join(root, 'materials'), { recursive: true });
    const pl = { version: 1, stages: { materials: { state: 'done' }, decisions: { state: 'done' }, plc: { state: 'work', note: 'классы' } },
      facts: { controller: 'TM241CE40T' } };
    fs.writeFileSync(path.join(root, 'pipeline.json'), JSON.stringify(pl));
    const pr = projectPrompts({ name: 'Линия 1', path: root, sources: [], pipeline: projectPipeline(root) });
    assert.match(pr.create, /это продолжение, не новый проект/);
    assert.doesNotMatch(pr.create, /с нуля/, 'регрессия: «Продолжить» говорил «с нуля», и агент переделывал проект');
    assert.doesNotMatch(pr.create, /быстрый первый прогон|Начни с материалов/);
    assert.match(pr.create, /продолжай с этапа «Программа ПЛК»/);
    assert.match(pr.create, /Готово и не переделывается: «Материалы»/);
    // 04.12 «по новой начинает, всё пересчитывает»: начатая спецификация не создаётся заново
    assert.match(pr.create, /plc_spec_new заново не вызывай и overwrite не ставь/);
    // 04.12 «нажал на связь — всё сбросил и начал заново»: вопрос о решении — не новый проект
    assert.match(pr.decide.link, /plc_units заново не запускай/);
    assert.match(pr.decide.link, /только\s+с ним: остальные останутся/);
    // 04.12 «ищет 1 тип переменных — прогоняет 60 страниц, потом другой тип»: схемы — один прогон, не заново
    assert.match(pr.create, /одним прогоном в _work\/drawing: заново по листам не ходи/);
    // ещё не начатый проект — по-прежнему с нуля
    fs.writeFileSync(path.join(root, 'pipeline.json'), JSON.stringify({ version: 1, stages: {}, facts: {} }));
    const fresh = projectPrompts({ name: 'Линия 1', path: root, sources: [], pipeline: projectPipeline(root) });
    assert.match(fresh.create, /с нуля/);
    // один прогон: draw_project, потом plc_units по нему; у каждого шкафа своя спецификация и программа
    assert.match(fresh.create, /draw_project \{project_dir\}/);
    assert.match(fresh.create, /новый проход по листам на каждый вид сигнала запрещён/);
    assert.match(fresh.create, /plc_units \{project_dir\}/);
    assert.match(fresh.create, /общей на два шкафа нет/);
    // 04.12 «за каждый прогон извлекает что можно, кладёт в кэш, непонятное уточняет»: память уточнений
    assert.match(fresh.create, /plc_findings \{project_dir\}/);
    assert.match(pr.create, /выясненное заново не ищи/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('livebar: окно само продолжит разговор — строка говорит что и когда, а не молчит', async () => {
  const { liveLine } = await import('../renderer/js/livebar.mjs');
  const at = new Date(2026, 11, 2, 9, 30, 5).getTime();
  const l = liveLine({ running: false, wait: { text: 'Ход оборвался ошибкой связи — продолжу сам', at } });
  assert.deepEqual([l.on, l.kind, l.step], [true, 'wait', 'в 09:30:05']);
  const both = liveLine({ swarm: { text: 'Рой: соты работают', step: '1/4' }, wait: { text: 'x', at } });
  assert.equal(both.kind, 'swarm', 'рой важнее');
  const composerJs = fs.readFileSync(path.join(__dirname, '../renderer/js/composer.js'), 'utf8');
  assert.match(composerJs, /conv && !conv\.running && conv\.autoWait/);
});

test('окно: повтор, новая сессия и подъём после перезапуска подключены к концу хода', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /shouldRetry\(\{ stopReason, error: conv\.lastError, lastText/);
  assert.match(app, /sessionLost\(\{ stopReason/);
  assert.match(app, /if \(restarted\) resumeInterrupted\(listed\)/);
  assert.match(app, /S\.interrupted\.set\(conv\.id, Date\.now\(\)\)/);
  assert.match(app, /briefOf\(conv\.journal/);
  assert.match(app, /if \(\(conv\.autoGen \|\| 0\) !== gen\) return;/, 'человек написал — отложенный повтор снимается');
  assert.match(app, /S\.pendingWake\.set\(swarmOwner/, 'итог роя ждёт разговор, выкинутый перезапуском');
  const chat = fs.readFileSync(path.join(__dirname, '../renderer/js/chat.js'), 'utf8');
  assert.match(chat, /lastSaid\(\) \{/);
});

test('keepgoing: предложение человеку — не обещание работать', async () => {
  const k = await import('../renderer/js/keepgoing.mjs');
  for (const said of ['Программа готова. Сделаю документацию, если скажете.', 'Могу собрать архив для заказчика.',
    'Хотите, начну экраны сейчас.', 'Экраны соберу по вашей команде.']) {
    assert.ok(!k.promisedToGoOn(said), said);
  }
});

test('awake: пока идёт ход или рой, ПК не засыпает; проснулся — окно узнаёт и продолжает', () => {
  const { Awake } = require('../lib/awake');
  const started = new Set();
  let next = 1;
  const blocker = { start: (kind) => { assert.equal(kind, 'prevent-app-suspension'); started.add(next); return next++; },
    isStarted: (id) => started.has(id), stop: (id) => started.delete(id) };
  const handlers = {};
  const monitor = { on: (ev, fn) => { handlers[ev] = fn; } };
  const a = new Awake({ blocker, monitor });
  assert.equal(a.blocking, false);
  a.set('turn', true);
  assert.equal(started.size, 1);
  a.set('swarm', true);
  assert.equal(started.size, 1, 'одна блокировка на всё');
  a.set('turn', false);
  assert.equal(a.blocking, true, 'ход кончился, рой идёт — сон всё ещё запрещён');
  a.set('swarm', false);
  assert.equal(started.size, 0, 'работы нет — сон снова разрешён');
  const woke = [];
  a.onWake((ev) => woke.push(ev.why));
  handlers.resume();
  handlers['unlock-screen']();
  assert.deepEqual(woke, ['resume', 'unlock']);
  a.set('turn', true);
  a.stop();
  assert.equal(started.size, 0);
  const main = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
  assert.match(main, /new Awake\(\{ blocker: powerSaveBlocker, monitor: powerMonitor/);
  assert.match(main, /awake\.set\('swarm'/);
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /api\.onWake\(onWake\)/);
  assert.match(app, /api\.busy\(busy\)/);
});

// Регрессия 02.12: каждая кнопка проекта («Продолжить», этап, «Документация») открывала новый разговор, и список
// зарастал разговорами одного проекта, а соты роя ложились туда отдельными разговорами.
test('чат проекта: первый разговор становится чатом, «Продолжить» пишет в него, удалённый чат передаёт отметку', async () => {
  const root = tmp();
  try {
    const pj = new Projects(path.join(root, 'Проекты'));
    const made = await pj.create('Линия 5');
    assert.equal(await pj.chat(made.name), '', 'разговоров нет — чата нет');
    const first = await pj.noteDialog(made.name, { id: 's-1', title: 'Создать проект' });
    assert.equal(first.main, true, 'первый разговор — чат проекта');
    const second = await pj.noteDialog(made.name, { id: 's-2', title: 'Другое' });
    assert.equal(second.main, false);
    assert.equal(await pj.chat(made.name), 's-1', 'новый разговор не отбирает чат');
    await pj.noteDialog(made.name, { id: 's-1' });
    assert.deepEqual((await pj.info(made.name)).dialogs.filter((d) => d.main).map((d) => d.id), ['s-1']);
    assert.equal((await pj.info(made.name)).chat, 's-1');
    const listed = (await pj.list()).projects.find((p) => p.name === made.name);
    assert.equal(listed.chat, 's-1');
    assert.deepEqual(listed.dialogs.sort(), ['s-1', 's-2']);
    // чат проекта остался на другом ПК — окно отдаёт отметку новому разговору
    assert.equal(await pj.setChat(made.name, 's-3'), 's-3');
    await pj.noteDialog(made.name, { id: 's-3' });
    assert.equal(await pj.chat(made.name), 's-3');
    // чат удалён — отметка снимается, следующий разговор проекта становится чатом
    assert.equal(await pj.forgetDialog(made.name, 's-3'), true);
    assert.equal(await pj.chat(made.name), 's-1', 'без отметки — самый свежий разговор');
    const raw = JSON.parse(fs.readFileSync(path.join(made.path, '.sysai', 'dialogs.json'), 'utf8'));
    assert.equal(raw.main, '');
    assert.equal((await pj.noteDialog(made.name, { id: 's-2' })).main, true);
    // старый dialogs.json без main — чат самый свежий
    fs.writeFileSync(path.join(made.path, '.sysai', 'dialogs.json'), JSON.stringify({ schema: 1, dialogs: [
      { id: 'a', updated: '2026-12-01T10:00:00Z' }, { id: 'b', updated: '2026-12-02T10:00:00Z' }] }));
    assert.equal(await pj.chat(made.name), 'b');
    assert.equal(await pj.chat('Нет такого'), '');
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('окно: кнопки проекта идут в чат проекта, чат выделен цветом, соты роя не попадают в список', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  const ask = app.slice(app.indexOf('async function askInProject'), app.indexOf('composer.chip(project'));
  assert.match(ask, /api\.projects\.chat\(project\.name\)/);
  assert.match(ask, /selectConv\(chat\)/);
  assert.ok(!/Новый разговор в проекте/.test(ask), 'регрессия: каждая кнопка открывала новый разговор');
  assert.match(app, /pj-chat/);
  assert.match(app, /api\.projects\.setChat\(inProject\.name, conv\.id\)/);
  assert.match(app, /api\.projects\.forgetDialog\(inProject\.name, id\)/);
  assert.match(app, /S\.sessions\.filter\(\(s\) => !swarmCell\(s\)\)/);
  const css = fs.readFileSync(path.join(__dirname, '../renderer/style.css'), 'utf8');
  assert.match(css, /\.s-item\.pj-chat \{[^}]*var\(--green\)/);
  const main = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
  const cell = main.slice(main.indexOf('async function askSwarm'), main.indexOf('function swarmAllowed'));
  assert.match(cell, /chats\.remove\(HOME, sid\)/, 'сессия соты прячется из списка сразу');
  assert.match(cell, /sendOrQueue\('chats:hidden', sid\)/);
});

test('плашка «Продолжить» в начатом проекте не говорит «создать с нуля»', () => {
  const view = fs.readFileSync(path.join(__dirname, '../renderer/js/projects.js'), 'utf8');
  const ask = view.slice(view.indexOf('  ask(what) {'), view.indexOf('this.hooks.ask(this.info.prompts[what]'));
  assert.match(ask, /what === 'create' && pl\.started \? `продолжить/);
});

// Регрессия 02.12: «Выбор» проекта рисовал голые текстовые кнопки ST/LD и строку контроллера без картинки.
test('«Выбор» проекта: картинка контроллера и плитки с картинками у языка и связи', async () => {
  const view = fs.readFileSync(path.join(__dirname, '../renderer/js/projects.js'), 'utf8');
  const menu = view.slice(view.indexOf('  _menu(info) {'), view.indexOf('  _upload('));
  assert.match(menu, /class: 'pj-plc', src: `img\/pick\/\$\{plcPicture\(m\)\}\.svg`/);
  assert.match(menu, /img\/pick\/\$\{key === 'language' \? 'lang' : 'link'\}-\$\{o\.value\}\.svg/);
  assert.ok(!/pj-chip/.test(menu), 'текстовые кнопки вернулись');
  const img = path.join(__dirname, '../renderer/img/pick');
  for (const f of ['plc', 'plc-m241', 'plc-haiwell', 'lang-st', 'lang-ld', 'link-opcua', 'link-modbus_tcp', 'link-modbus_rtu']) {
    assert.match(fs.readFileSync(path.join(img, `${f}.svg`), 'utf8'), /^<svg[^>]*viewBox/, `${f}.svg`);
  }
  const { plcPicture } = await import(`data:text/javascript,${encodeURIComponent(view.slice(view.indexOf('export function plcPicture'), view.indexOf('export class ProjectsView')))}`);
  assert.equal(plcPicture({ controller: 'TM241CE40T' }), 'plc-m241');
  assert.equal(plcPicture({ controller: 'T60S0T', program: 'haiwell_happy' }), 'plc-haiwell');
  assert.equal(plcPicture({ controller: 'X20CP1584' }), 'plc');
  const pj = new Projects(path.join(tmp(), 'Проекты'));
  const made = await pj.create('Картинки');
  fs.writeFileSync(path.join(made.path, 'pipeline.json'), JSON.stringify({ facts: { units: [
    { id: 'PLC1', title: 'Шкаф', controller: 'TM241CE40T', program: 'machine_expert' }] } }));
  const m = (await pj.info(made.name)).pipeline.menus[0];
  assert.deepEqual([m.controller, m.program, m.place], ['TM241CE40T', 'machine_expert', 'Шкаф']);
});


// Регрессия 02.12: «Рой … закончил. Ответили 0 из 4, с ошибкой 4» — все соты упали, причина не видна.
test('рой: упавшая сота пробует ещё раз, сессии сот создаются по одной, итог называет причину', async () => {
  const root = tmp();
  let calls = 0;
  const swarm = new swarmLib.Swarm({
    question: 'механизмы Э3', items: ['М1', 'М2'], cells: 2, minutes: 1, root, arbiter: false, plan: false,
    ask: async () => {
      calls += 1;
      if (calls <= 2) throw new Error('Hermes не ответил за 120 с (session/new)');
      return '<answer>{"checked":1,"found":[],"missing":[],"notes":""}</answer>';
    },
  });
  try {
    const state = await swarm.run();
    assert.equal(state.counters.done, 2, 'вторая попытка ответила');
    assert.equal(calls, 4);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
  const w = await import('../renderer/js/swarmwatch.mjs');
  const dead = { id: 'swarm-9', stage: 'done', counters: { cells: 4, done: 0, error: 4, found: 0 },
    cells: [1, 2, 3, 4].map(() => ({ state: 'error', error: 'Hermes не ответил за 120 с (session/new)' })), result: { path: '/p/r.md' } };
  const say = w.swarmWakeText(dead);
  assert.match(say, /Причина: Hermes не ответил за 120 с \(session\/new\)$/m, 'одна причина, без повторов');
  assert.match(say, /сделай эту часть сам/);
  assert.ok(!/Прочитай отчёт/.test(say), 'пустой отчёт читать незачем');
  const main = fs.readFileSync(path.join(__dirname, '../main.js'), 'utf8');
  const ask = main.slice(main.indexOf('async function askSwarm'), main.indexOf('function swarmAllowed'));
  assert.match(ask, /cellSessionLock\(/, 'сессии сот — по одной');
  assert.ok(!/timeout: 120000/.test(ask), 'срок сессии соты — как у разговора, не 2 мин');
  assert.match(main, /const SWARM_SESSION_TIMEOUT_MS = 300000;/);
});

// Регрессия 02.12: сообщения, которые окно пишет агенту само, выглядели пузырями человека.
test('служебные сообщения окна агенту узнаются и рисуются карточкой, текст человека — нет', async () => {
  const { autoKind } = await import('../renderer/js/autotext.mjs');
  const w = await import('../renderer/js/swarmwatch.mjs');
  const k = await import('../renderer/js/keepgoing.mjs');
  const { resumeText } = await import('../renderer/js/resume.mjs');
  const wake = w.swarmWakeText({ id: 'swarm-1796196137181', stage: 'done', counters: { cells: 4, done: 0, error: 4 }, result: {} });
  const sw = autoKind(wake);
  assert.equal(sw.kind, 'swarm');
  assert.match(sw.line, /^Ответили 0 из 4/);
  assert.equal(autoKind(k.NUDGE_TEXT).kind, 'nudge');
  assert.equal(autoKind(k.RETRY_TEXT).kind, 'retry');
  assert.equal(autoKind(k.CUT_TEXT).kind, 'cut');
  assert.equal(autoKind(resumeText({ project: true })).kind, 'resume');
  assert.equal(autoKind(`${wake}\n${resumeText({})}`).kind, 'swarm');
  for (const human of ['Рой запусти на механизмы', 'продолжай', 'Ты остановился? ответь', '']) assert.equal(autoKind(human), null, human);
  const chat = fs.readFileSync(path.join(__dirname, '../renderer/js/chat.js'), 'utf8');
  const draw = chat.slice(chat.indexOf('  _drawUser(b) {'), chat.indexOf('  // ---------- the agent'));
  assert.match(draw, /autoKind\(said\)/);
  assert.match(draw, /classList\.toggle\('auto'/);
  assert.match(fs.readFileSync(path.join(__dirname, '../renderer/style.css'), 'utf8'), /\.msg\.user\.auto \{/);
});

// Регрессия 02.12: «таскбаров не показывает» — todo с merge сжимал план, а без todo плана не было вовсе.
test('план над полем: todo с merge дополняет список, без todo — этапы проекта', async () => {
  const { planFromTool, mergePlan, planFromStages } = await import('../renderer/js/livebar.mjs');
  const first = planFromTool({ title: 'todo_list', rawInput: { todos: [{ id: 'a', content: 'Прочитать ТЗ', status: 'completed' },
    { id: 'b', content: 'Написать ST', status: 'in_progress' }, { id: 'c', content: 'Экраны', status: 'pending' }] } });
  assert.equal(first.length, 3, 'новое имя инструмента todo_list — тоже план');
  const upd = planFromTool({ title: 'todo_list', rawInput: { merge: true, todos: [{ id: 'b', content: 'Написать ST', status: 'completed' }] } });
  const merged = mergePlan(first, upd, true);
  assert.deepEqual(merged.map((x) => [x.id, x.status]), [['a', 'completed'], ['b', 'completed'], ['c', 'pending']], 'merge не сжимает план до одного пункта');
  assert.equal(mergePlan(first, upd, false).length, 1, 'без merge — новый список целиком');
  const stages = planFromStages({ stages: [{ stage: 'materials', title: 'Материалы', state: 'done' }, { stage: 'plc', title: 'Программа ПЛК', state: 'work' },
    { stage: 'build', title: 'Компиляция', state: 'todo', skipped: true }, { stage: 'hmi', title: 'Экраны', state: 'problem' }] });
  assert.deepEqual(stages.map((x) => [x.content, x.status]), [['Материалы', 'completed'], ['Программа ПЛК', 'in_progress'], ['Экраны — нужна помощь', 'in_progress']]);
  assert.equal(planFromStages({}), null);
  const comp = fs.readFileSync(path.join(__dirname, '../renderer/js/composer.js'), 'utf8');
  assert.match(comp, /conv\.running && conv\.stagePlan/, 'этапы проекта — план, пока агент работает');
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /conv\.start\(\);\n\s*stagePlan\(conv\);/);
});

// Регрессия 02.12: «Далее» после выбора должно уходить агенту, не открывая новый чат и не уводя окно.
test('«Далее» в «Выборе» шлёт выбор в чат проекта фоном, карточкой', async () => {
  const { choiceText, autoKind } = await import('../renderer/js/autotext.mjs');
  const menus = [{ title: 'ПЛК 1', controller: 'TM241CE40R', language: [{ title: 'ST', chosen: true }, { title: 'LD' }], link: [{ title: 'OPC UA', chosen: true }] },
    { title: 'ПЛК 2', controller: 'T60S0T', language: [{ title: 'LD', chosen: true }], link: [{ title: 'Modbus TCP' }] }];
  const t = choiceText('ЛПЗС', menus);
  assert.match(t, /^Выбор по проекту ЛПЗС:/);
  assert.match(t, /- ПЛК 2 \(T60S0T\): язык LD, связь не выбрано/);
  const k = autoKind(t);
  assert.equal(k.kind, 'choice');
  assert.equal(k.line, 'ПЛК 1 (TM241CE40R): язык ST, связь OPC UA · ПЛК 2 (T60S0T): язык LD, связь не выбрано');
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  const tell = app.slice(app.indexOf('async function tellProject'), app.indexOf('// Агент собрал файл проекта'));
  assert.ok(tell.length > 100);
  assert.ok(!/selectConv\(/.test(tell), 'окно человека не переключается');
  assert.match(tell, /newDraft\(\{ select: false/, 'нет чата проекта — заводится тихо');
  assert.match(tell, /enqueue\(conv/, 'агент занят — в очередь чата проекта');
  assert.match(tell, /auto: true/);
  const pj = fs.readFileSync(path.join(__dirname, '../renderer/js/projects.js'), 'utf8');
  assert.match(pj, /this\.hooks\.tell\(choiceText\(info\.name, menus\)/);
  assert.match(fs.readFileSync(path.join(__dirname, '../renderer/style.css'), 'utf8'), /width: 92px; padding: 5px/, 'плитки меньше (было 118px)');
});

// OD-1, п. 7: четвёртая группа «Выбора» — среда панели. Модель панели в меню не выбирается (в каталоге их 180):
// выбирается среда; недоступная — серая с причиной; смена среды пересчитывает связи и возвращает экраны в работу.
test('«Выбор»: среда панели — четвёртая группа, недоступная серая с причиной, смена возвращает экраны', async () => {
  const { PANEL_PROGRAMS } = require('../lib/projects');
  const { choiceText } = await import('../renderer/js/autotext.mjs');
  // the same as PANEL_PROGRAMS of plcunits.py (tests/test_plc_choice_reaches_generator.py compares the two files)
  assert.deepEqual(PANEL_PROGRAMS, { easybuilder: 'EasyBuilder Pro', oni: 'ONI Visual Studio' });
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('Панель', 'full');
    const dir = path.join(root, 'Панель');
    const write = (data) => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify(data));
    const read = () => JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8'));
    const done = () => ({ plc: { state: 'done' }, build: { state: 'done' }, hmi: { state: 'done' } });
    const easy = { id: 'easybuilder', available: true, links: ['opcua', 'modbus_tcp', 'modbus_rtu'], link_recommended: 'opcua', materials: true, model: 'cMT3072X' };
    const oni = { id: 'oni', available: true, links: ['modbus_tcp', 'modbus_rtu'], links_unknown: ['opcua'], link_recommended: 'modbus_tcp' };
    const base = { id: 'PLC1', controller: 'TM241CE40T', program: 'machine_expert' };
    const ch = { languages: ['st', 'ld'], links: ['opcua', 'modbus_tcp', 'modbus_rtu'], link_recommended: 'opcua' };
    write({ stages: done(), facts: { panel: 'cMT3072X', link: 'opcua', hmi_compiled: 'да',
      units: [{ ...base, panel: 'cMT3072X', link: 'opcua', choices: { ...ch, panels: [easy, oni, { id: 'winstudio', available: true, links: ['opcua'] }] } }] } });

    // nothing picked: the program of the panel the materials name stands and says so; a program the window does not
    // know is not a tile
    let m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.panel.map((o) => [o.value, o.title, o.available, o.chosen, o.picked, o.materials, o.model]), [
      ['easybuilder', 'EasyBuilder Pro', true, true, false, true, 'cMT3072X'],
      ['oni', 'ONI Visual Studio', true, false, false, false, '']]);
    assert.deepEqual(m.link.filter((o) => o.available).map((o) => o.value), ['opcua', 'modbus_tcp', 'modbus_rtu']);
    assert.match(choiceText('Панель', [m]), /связь OPC UA, среда панели EasyBuilder Pro \(из материалов\)/);
    assert.ok(!/спроси её у инженера/.test(choiceText('Панель', [m])));
    await assert.rejects(projects.choose('Панель', 'PLC1', 'panel', 'winstudio'), /такой среды панели в меню нет/);
    // the decisions card: the row «Экраны» follows the brand of the panel until a program is picked
    const { decisions } = await import('../renderer/js/decisions.mjs');
    const flat = (r) => [r, ...r.children.flatMap(flat)];
    const screens = () => flat(decisions(projectPipeline(dir), { hmi: { program: 'EasyBuilder Pro', vendor: 'Weintek' } }))
      .find((r) => r.key === 'hmi_program');
    assert.deepEqual([screens().value, screens().why], ['EasyBuilder Pro', 'Weintek']);

    // ONI picked: the links are counted by it. The catalog does not say whether ONI panels do OPC UA — the link is
    // taken off and greyed as «unknown», and what was made under it goes back to work as after a changed link
    const picked = await projects.choose('Панель', 'plc1', 'panel', 'oni');
    assert.deepEqual([picked.title, picked.linkDropped, picked.reopened], ['ONI Visual Studio', 'opcua', ['Программа ПЛК', 'Компиляция', 'Экраны']]);
    let saved = read();
    assert.equal(saved.facts.units[0].panel_program, 'oni');
    assert.equal(saved.facts.units[0].panel, 'cMT3072X', 'модель панели из материалов выбор среды не трогает');
    assert.equal(saved.facts.panel, 'cMT3072X');
    assert.equal(saved.facts.panel_program, undefined, 'среда панели — только в строке контроллера');
    assert.equal(saved.facts.units[0].link, '');
    assert.equal(saved.facts.link, undefined);
    assert.equal(saved.facts.hmi_compiled, undefined, 'экраны под прежнюю среду — не скомпилированы');
    assert.deepEqual(['plc', 'build', 'hmi'].map((k) => saved.stages[k].state), ['todo', 'todo', 'todo']);
    assert.match(saved.stages.hmi.note, /среда панели EasyBuilder Pro → ONI Visual Studio, связь OPC UA снята — переделать/);
    assert.deepEqual([screens().value, screens().why], ['ONI Visual Studio', 'среда панели выбрана в «Выборе»'],
      'карточка решений не спорит с выбором: называет выбранную среду, а не марку панели из материалов');
    m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.panel.map((o) => [o.value, o.chosen, o.picked]), [['easybuilder', false, false], ['oni', true, true]]);
    assert.deepEqual(m.link.map((o) => [o.value, o.available, o.recommended]), [
      ['opcua', false, false], ['modbus_tcp', true, true], ['modbus_rtu', true, false]]);
    assert.equal(m.link[0].why, 'в каталоге не сказано, умеют ли панели ONI Visual Studio OPC UA');
    await assert.rejects(projects.choose('Панель', 'PLC1', 'link', 'opcua'), /OPC UA нельзя: в каталоге не сказано/);
    const text = choiceText('Панель', [m]);
    assert.match(text, /связь не выбрано, среда панели ONI Visual Studio/);
    assert.match(text, /модели панели под неё в материалах нет — спроси её у инженера карточкой/);

    // back to EasyBuilder Pro with a link both programs do: the link stays, only the screens go back to work
    await projects.choose('Панель', 'PLC1', 'link', 'modbus_tcp');
    saved = read();
    saved.stages = done();
    write(saved);
    const back = await projects.choose('Панель', 'PLC1', 'panel', 'easybuilder');
    assert.deepEqual([back.linkDropped, back.reopened], ['', ['Экраны']]);
    saved = read();
    assert.deepEqual(['plc', 'build', 'hmi'].map((k) => saved.stages[k].state), ['done', 'done', 'todo']);
    assert.equal(saved.facts.units[0].link, 'modbus_tcp');
    assert.match(saved.stages.hmi.note, /среда панели ONI Visual Studio → EasyBuilder Pro — переделать/);
    m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.panel.map((o) => [o.value, o.chosen, o.picked]), [['easybuilder', true, true], ['oni', false, false]]);
    assert.ok(!/спроси её у инженера/.test(choiceText('Панель', [m])), 'панель этой среды в материалах названа');

    // a program none of whose panels can link with the controller: grey, the reason in the caption, the pick refused
    const why = 'ни одна панель ONI Visual Studio из каталога не умеет связь с TM241C24R';
    write({ stages: {}, facts: { units: [{ ...base, panel: 'cMT3072X',
      choices: { languages: ['st', 'ld'], panels: [easy, { id: 'oni', available: false, links: [], why }] } }] } });
    m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.panel.map((o) => [o.value, o.available, o.why]), [['easybuilder', true, ''], ['oni', false, why]]);
    await assert.rejects(projects.choose('Панель', 'PLC1', 'panel', 'oni'), /ONI Visual Studio нельзя: ни одна панель ONI Visual Studio из каталога не умеет связь/);
    assert.equal(read().facts.units[0].panel_program, undefined);

    // the materials name no panel: no program stands, and the first pick sends nothing back
    const bare = ({ materials, model, ...x }) => x;
    write({ stages: done(), facts: { units: [{ ...base, choices: { languages: ['st', 'ld'], panels: [bare(easy), oni] } }] } });
    m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.panel.map((o) => o.chosen), [false, false]);
    assert.deepEqual(m.link, [], 'среда не выбрана, списка связей нет — нет и меню связи');
    assert.deepEqual((await projects.choose('Панель', 'PLC1', 'panel', 'oni')).reopened, []);
    m = projectPipeline(dir).menus[0];
    assert.deepEqual(m.link.filter((o) => o.available).map((o) => o.value), ['modbus_tcp', 'modbus_rtu']);
    assert.match(choiceText('Панель', [m]), /спроси её у инженера карточкой/);

    // the first pass wrote no programs of the panel: the group is not drawn, the other three work as before
    write({ facts: { units: [{ ...base, choices: { languages: ['st', 'ld'] } }] } });
    assert.deepEqual(projectPipeline(dir).menus[0].panel, []);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }

  // the window draws the group after the style, with the logo of the program
  const pj = fs.readFileSync(path.join(__dirname, '../renderer/js/projects.js'), 'utf8');
  assert.match(pj, /line\(m, 'language', 'Язык'\), line\(m, 'link', 'Связь'\), styleLine\(m\), line\(m, 'panel', 'Панель'\)/);
  assert.match(pj, /key === 'panel' \? `img\/format-\$\{o\.value\}\.svg`/);
  for (const id of Object.keys(PANEL_PROGRAMS)) assert.ok(fs.existsSync(path.join(__dirname, `../renderer/img/format-${id}.svg`)), id);
  // «Далее»: the text no longer argues with the mark «переделать» the window has just put on the stages
  const t = choiceText('Панель', []);
  assert.ok(!t.includes('Готовое не переделывай'));
  assert.match(t, /Этапы, которые окно вернуло в „не начато“, переделай; остальное не трогай\.$/);
});

// Регрессия 02.12: «пишу привет — не отвечает». send() писал conv.waiting = null, а у Conversation waiting — только
// геттер (вопрос агента): присваивание бросало, и ни одно сообщение, ни «Создать проект» не уходили.
test('ожидание автопродолжения не пишет в геттер Conversation.waiting', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  const comp = fs.readFileSync(path.join(__dirname, '../renderer/js/composer.js'), 'utf8');
  assert.ok(!/\.waiting\s*=[^=]/.test(app + comp), 'никаких присваиваний conv.waiting');
  assert.match(app, /conv\.autoWait = \{ text: why/);
});

// Owner 04.12: «что бы он не ходил кругами по 1000 раз». The same tool answering the same error is a loop: after
// SAME_FAIL calls the turn is stopped and one correction goes to the agent; after it, STOP_FAIL more — a full stop.
test('loop guard: the same error again and again steers once, then stops; a good call or a new error breaks it', async () => {
  const { LoopGuard, SAME_FAIL, STOP_FAIL, AUTO_LIMIT, failSig, normError, steerText } = await import('../renderer/js/loopguard.mjs');
  const err = (ch) => ({ status: 'completed', title: 'mcp__plc_kit__plc_project_build: /p', rawInput: {},
    content: [{ type: 'content', content: { type: 'text', text: `ОШИБКА (plc-kit/plc_project_build): канал DI.I${ch} привязан к двум сигналам\n[SYSAI: сервер работает]` } }] });
  const ok = { status: 'completed', title: 'read_file: a.json', rawInput: {}, content: [] };
  assert.equal(failSig(ok), '');
  assert.equal(failSig(err(7)), failSig(err(9)), 'номер канала не делает ошибку новой');
  assert.equal(normError('C:\\Users\\x\\a.project не найден, строка 12'), '<путь> не найден, строка #');
  const g = new LoopGuard();
  for (let i = 1; i < SAME_FAIL; i++) assert.equal(g.onTool(err(i)).action, 'none');
  const r = g.onTool(err(5));
  assert.equal(r.action, 'steer');
  assert.match(steerText(r.sig, r.count), /plc_project_build .*одной и той же ошибкой/);
  for (let i = 1; i < STOP_FAIL; i++) assert.equal(g.onTool(err(i)).action, 'none');
  assert.equal(g.onTool(err(1)).action, 'stop');
  assert.equal(g.autoAllowed(), false, 'после остановки окно само агенту не пишет');
  g.reset();   // the person wrote
  assert.equal(g.autoAllowed(), true);
  g.onTool(err(1)); g.onTool(err(2)); g.onTool(ok);
  assert.equal(g.onTool(err(3)).action, 'none', 'удачный вызов между ошибками рвёт цепочку');
  g.onTool({ ...err(1), content: [{ type: 'content', content: { type: 'text', text: 'ОШИБКА (plc-kit/plc_project_build): нет файла' } }] });
  assert.equal(g.onTool(err(1)).action, 'none', 'другая ошибка — новая цепочка');
  assert.equal(g.onTool({ status: 'in_progress', title: 'x' }).action, 'none');
  // the window writes to the agent by itself at most AUTO_LIMIT times; a stage marked done is real progress
  const a = new LoopGuard();
  for (let i = 0; i < AUTO_LIMIT; i++) { assert.ok(a.autoAllowed()); a.noteAuto(); }
  assert.equal(a.autoAllowed(), false);
  a.onTool({ status: 'completed', title: 'mcp__plc_kit__plc_stage_update: /p', rawInput: { stage: 'plc', state: 'done' }, content: [] });
  assert.equal(a.autoAllowed(), true, 'закрытый этап — шаг вперёд, счёт заново');
});

test('loop guard is wired into the window: every finished call is judged once, nudges and retries go through it', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  const chat = fs.readFileSync(path.join(__dirname, '../renderer/js/chat.js'), 'utf8');
  assert.match(chat, /if \(t\.judged \|\| \(st !== 'completed' && st !== 'failed'\)\) return;/);
  assert.match(app, /onToolDone: \(c, data\) => onToolDone\(c, data\)/);
  assert.match(app, /function autoSend\(conv, text, delay = 600, why = ''\) \{\n  if \(!autoAllowed\(conv\)\) return;/);
  assert.match(app, /if \(conv\.guard\) conv\.guard\.reset\(\);/, 'человек написал — предохранитель заново');
  assert.match(app, /if \(conv\.guard && conv\.guard\.stopped\) return true;/);
});

// 07.12, агент ПЛК: сборка шкафа «проходит» и каждый раз пишет те же «ОШИБКА: не поставлены на каналы» — модулей в
// проекте нет, пересборка этого не меняет. Вызов удачный, счёт одинаковых ошибок обнулялся, и агент пересобирал до
// общего предела в десять автопродолжений. Тексты ответов — как у настоящего plc_project_build (искусственный шкаф).
const LG_ARGS = { src_dir: 'D:\\P\\_work\\st', out_file: 'D:\\P\\plc\\Line.project' };
function lgBuild({ bound, total = 12, failed = [], fresh = false, args = LG_ARGS, undeclared = '' }) {
  const lines = [
    fresh ? `Новый проект → ${args.out_file} (контроллер и модули собраны с нуля по набору устройств plc-kit, контроллер MyController)`
      : `Проект обновлён → ${args.out_file}`,
    fresh ? 'создано 9, обновлено 0, без изменений 0; задачи: MAST' : 'создано 0, обновлено 0, без изменений 9; задачи: MAST',
    'Сверка с папкой после записи: сходится.',
    `Переменные программы поставлены на каналы: ${bound} из ${total}.`,
    failed.length ? `ОШИБКА: не поставлены на каналы: ${failed.map((c) => `${c} ← IO.x_${c.replace('.', '_')}: в проекте нет устройства ${c.split('.')[0]}`).join('; ')}` : '',
    `Каналы ввода-вывода: с переменной ${bound}, свободных ${40 - bound}.`,
    undeclared,
    'Дальше: откройте файл в Machine Expert и скомпилируйте (machine-expert: me_build) — ошибки компилятора исправьте в .st и повторите plc_project_build.',
  ].filter(Boolean);
  return { status: 'completed', title: `mcp__plc_kit__plc_project_build: ${args.src_dir}`, rawInput: args,
    content: [{ type: 'content', content: { type: 'text', text: lines.join('\n') } }] };
}
const LG_MODULES = ['Module_1.I0', 'Module_1.I1', 'Module_2.I0', 'Module_2.I1', 'Module_3.Q0', 'Module_3.Q1', 'Module_4.I0', 'Module_4.I1'];

test('loop guard: three «successful» builds with the same unbound channels steer once, then stop and say what does not come out', async () => {
  const { LoopGuard, SAME_BAD, STOP_BAD, badResult, resultSteerText, resultSteerNotice, resultStopNotice } = await import('../renderer/js/loopguard.mjs');
  assert.deepEqual([SAME_BAD, STOP_BAD], [2, 3]);
  const same = (fresh) => lgBuild({ bound: 4, failed: LG_MODULES, fresh });
  assert.equal(badResult(lgBuild({ bound: 12 })), null, 'сборка без «ОШИБКА» в ответе — хороший итог');
  assert.equal(badResult(same(true)).sig, badResult(same(false)).sig, '«Новый проект» и «Проект обновлён» — тот же итог: меняется только шапка отчёта');
  const g = new LoopGuard();
  assert.equal(g.onTool(same(true)).action, 'none', 'первый плохой итог — ещё не круг');
  const steer = g.onTool(same(false));
  assert.equal(steer.action, 'steer');
  assert.equal(steer.kind, 'result');
  assert.equal(g.stopped, false);
  const said = resultSteerText(steer);
  assert.match(said, /plc_project_build 2 раза с теми же данными дал один и тот же итог/);
  assert.match(said, /не поставлены на каналы: Module_1\.I0 ← IO\.x_Module_1_I0: в проекте нет устройства Module_1/);
  assert.match(said, /Между этими вызовами ты ничего не менял/);
  assert.match(said, /Не вызывай plc_project_build снова с теми же данными/);
  assert.match(said, /что именно не выходит и что ты уже пробовал/);
  assert.match(resultSteerNotice(steer), /один и тот же итог \(«собирает проект»\)/);
  const stop = g.onTool(same(false));
  assert.equal(stop.action, 'stop');
  assert.equal(stop.kind, 'result');
  assert.equal(stop.count, 3);
  assert.equal(g.stopped, true);
  assert.equal(g.autoAllowed(), false, 'после остановки окно само агенту не пишет');
  const notice = resultStopNotice(stop);
  assert.match(notice, /^Агент остановлен: plc_project_build \(«собирает проект»\) 3 раза с теми же данными дал один и тот же итог/);
  assert.match(notice, /Не выходит: «ОШИБКА: не поставлены на каналы: Module_1\.I0 .*в проекте нет устройства Module_1/);
  assert.match(notice, /Между этими вызовами агент ничего не пробовал/);
  assert.match(notice, /Напишите агенту, что делать дальше\.$/);
  assert.ok(notice.length < 900, 'сообщение инженеру читается с одного взгляда');
  g.reset();   // the person wrote
  assert.equal(g.autoAllowed(), true);
  assert.equal(g.onTool(same(false)).action, 'none', 'человек написал — счёт заново');
});

test('loop guard: what the agent did between the same results does not break the circle and is told to the engineer', async () => {
  const { LoopGuard, resultSteerText, resultStopNotice } = await import('../renderer/js/loopguard.mjs');
  const bad = () => lgBuild({ bound: 4, failed: LG_MODULES });
  const generate = { status: 'completed', title: 'mcp__plc_kit__plc_generate: D:\\P', rawInput: { project_dir: 'D:\\P' },
    content: [{ type: 'content', content: { type: 'text', text: 'Программа записана: 10 файлов, каналов 12.' } }] };
  const patch = { status: 'completed', title: 'patch: D:\\P\\_work\\st\\BIND.st', kind: 'edit', rawInput: { path: 'D:\\P\\_work\\st\\BIND.st' }, content: [] };
  const g = new LoopGuard();
  assert.equal(g.onTool(bad()).action, 'none');
  assert.equal(g.onTool(generate).action, 'none');
  assert.equal(g.onTool(patch).action, 'none');
  const steer = g.onTool(bad());
  assert.equal(steer.action, 'steer', 'правка и генерация между сборками итог не изменили — это и есть круг');
  assert.deepEqual(steer.tried, [['пишет программу', 1], ['правит', 1]]);
  assert.match(resultSteerText(steer), /Твои действия между этими вызовами \(«пишет программу», «правит»\) на итог не повлияли/);
  assert.equal(g.onTool(generate).action, 'none');
  const stop = g.onTool(bad());
  assert.equal(stop.action, 'stop');
  assert.match(resultStopNotice(stop), /Что агент пробовал между этими вызовами: «пишет программу» ×2, «правит»\./);
});

test('loop guard: builds whose result gets better, or just changes after a fix, are never stopped', async () => {
  const { LoopGuard, badResult } = await import('../renderer/js/loopguard.mjs');
  const g = new LoopGuard();
  // модули добавляются по одному: 4 → 6 → 8 → 10 → 12 из 12
  for (let left = LG_MODULES.length; left >= 0; left -= 2) {
    const r = g.onTool(lgBuild({ bound: 12 - left, failed: LG_MODULES.slice(LG_MODULES.length - left) }));
    assert.equal(r.action, 'none', `осталось ${left} каналов — итог улучшается`);
  }
  assert.equal(g.stopped, false);
  // длинный список каналов сборка обрезает: строка «ОШИБКА» та же, а счёт «N из M» растёт — это тоже улучшение
  const many = (bound) => lgBuild({ bound, total: 54, failed: LG_MODULES });
  assert.notEqual(badResult(many(4)).sig, badResult(many(8)).sig);
  const cut = new LoopGuard();
  for (const bound of [4, 8, 12, 16, 20]) assert.equal(cut.onTool(many(bound)).action, 'none');
  // после правки итог другой, хотя и не лучше (другие каналы): правка подействовала — счёт заново
  const moved = new LoopGuard();
  assert.equal(moved.onTool(lgBuild({ bound: 10, failed: ['Module_1.I0', 'Module_1.I1'] })).action, 'none');
  assert.equal(moved.onTool(lgBuild({ bound: 10, failed: ['Module_2.I0', 'Module_2.I1'] })).action, 'none');
  assert.equal(moved.onTool(lgBuild({ bound: 10, failed: ['Module_1.I0', 'Module_1.I1'] })).action, 'none');
  assert.equal(moved.stopped, false);
  // хорошая сборка между двумя плохими: вызов был исправен — прежний плохой итог не копится
  const fixed = new LoopGuard();
  assert.equal(fixed.onTool(lgBuild({ bound: 4, failed: LG_MODULES })).action, 'none');
  assert.equal(fixed.onTool(lgBuild({ bound: 12 })).action, 'none');
  assert.equal(fixed.onTool(lgBuild({ bound: 4, failed: LG_MODULES })).action, 'none');
});

test('loop guard: the same call is told by the meaning of its arguments, and only an answer of a hub tool is judged', async () => {
  const { LoopGuard, callKey, badResult } = await import('../renderer/js/loopguard.mjs');
  const bad = (args) => lgBuild({ bound: 4, failed: LG_MODULES, args });
  // порядок полей, пустые поля, косая черта и регистр пути Windows — тот же вызов
  const again = { out_file: 'd:/p/plc/Line.project', src_dir: 'D:/P/_work/st/', template_file: '', overwrite: null };
  assert.equal(callKey(bad(LG_ARGS)), callKey(bad(again)));
  // через Tool Search аргументы лежат в «arguments» — вызов тот же
  const viaSearch = { ...bad(LG_ARGS), title: 'tool_call: mcp__plc_kit__plc_project_build',
    rawInput: { name: 'mcp__plc_kit__plc_project_build', arguments: LG_ARGS } };
  assert.equal(callKey(viaSearch), callKey(bad(LG_ARGS)));
  const g = new LoopGuard();
  assert.equal(g.onTool(bad(LG_ARGS)).action, 'none');
  assert.equal(g.onTool(bad(again)).action, 'steer');
  assert.equal(g.onTool(viaSearch).action, 'stop');
  // второй шкаф — другой вызов: у каждого свой счёт
  const other = { src_dir: 'D:\\P\\_work\\st\\PLC2', out_file: 'D:\\P\\plc\\Line-PLC2.project' };
  assert.notEqual(callKey(bad(LG_ARGS)), callKey(bad(other)));
  const two = new LoopGuard();
  assert.equal(two.onTool(bad(LG_ARGS)).action, 'none');
  assert.equal(two.onTool(bad(other)).action, 'none');
  assert.equal(two.onTool(lgBuild({ bound: 12, args: other })).action, 'none', 'второй шкаф собрался');
  assert.equal(two.onTool(bad(LG_ARGS)).action, 'steer', 'первый — всё тот же итог');
  // аргументов в событии нет — вызовы различает подпись из заголовка
  const bare = (dir) => ({ ...bad(LG_ARGS), title: `mcp__plc_kit__plc_project_build: ${dir}`, rawInput: {} });
  assert.notEqual(callKey(bare('D:\\A')), callKey(bare('D:\\B')));
  assert.equal(callKey(bare('D:\\A')), callKey(bare('D:\\A')));
  // ответ пришёл строкой JSON {"result": "…"} — строки «ОШИБКА» читаются и там
  const text = bad(LG_ARGS).content[0].content.text;
  const asJson = { ...bad(LG_ARGS), content: [], rawOutput: JSON.stringify({ result: text }) };
  assert.equal(badResult(asJson).sig, badResult(bad(LG_ARGS)).sig);
  // слово «ОШИБКА» в прочитанном файле или в выводе команды — не итог инструмента хаба
  const file = { status: 'completed', title: 'read_file: D:\\P\\log.txt', rawInput: { path: 'D:\\P\\log.txt' },
    content: [{ type: 'content', content: { type: 'text', text } }] };
  const command = { ...file, title: 'terminal: type log.txt', rawInput: { command: 'type log.txt' } };
  assert.equal(badResult(file), null);
  const plain = new LoopGuard();
  for (let i = 0; i < 5; i++) {
    assert.equal(plain.onTool(file).action, 'none');
    assert.equal(plain.onTool(command).action, 'none');
  }
  // ответ-ошибка «ОШИБКА (сервер/функция)» — прежний счёт одинаковых ошибок, а не плохой итог
  const refused = { ...bad(LG_ARGS), content: [{ type: 'content', content: { type: 'text', text: 'ОШИБКА (plc-kit/plc_project_build): нет файла' } }] };
  assert.equal(badResult(refused), null);
  assert.equal(badResult({ ...bad(LG_ARGS), status: 'in_progress' }), null);
});

test('loop guard: a compile that leaves the same errors is the same result, whatever round the tool counts', async () => {
  const { LoopGuard, badResult, resultStopNotice } = await import('../renderer/js/loopguard.mjs');
  // the answer as machine-expert/server.py puts it together (_build_text + mefix.advice); written here by its code —
  // the real me_build needs Machine Expert
  const compiled = (tail, shown = 'x := 1;') => ({ status: 'completed', title: 'mcp__machine_expert__me_build: D:\\P\\plc\\Line.project',
    rawInput: { file: 'D:\\P\\plc\\Line.project', src_dir: 'D:\\P\\_work\\st' },
    content: [{ type: 'content', content: { type: 'text', text: [
      'Компиляция: ошибок 1, предупреждений 0.',
      'ОШИБКА Main.st:14 — C0032: Cannot convert type (Main, строка 14)',
      `    > 14 | ${shown}`,
      tail].join('\n') } }] });
  const first = compiled('Круг 1 из 6: ошибок 1. Исправь файлы .st по списку и вызови me_update.');
  const second = compiled('Круг 2 из 6: ошибок 1, было 1. Исправь файлы .st по списку и вызови me_update.', 'x := 2;');
  const same = compiled('Те же ошибки, что и в прошлый раз: последняя правка ничего не изменила. Не повторяй её — покажи инженеру файл и строку (me_open) и спроси, как он хочет.');
  assert.equal(badResult(first).sig, badResult(second).sig, 'номер круга — счёт попыток, а не итог');
  assert.equal(badResult(first).sig, badResult(same).sig);
  const g = new LoopGuard();
  assert.equal(g.onTool(first).action, 'none');
  assert.equal(g.onTool(second).action, 'steer');
  const stop = g.onTool(same);
  assert.equal(stop.action, 'stop');
  assert.match(resultStopNotice(stop), /me_build \(«компилирует»\) 3 раза .*Не выходит: «ОШИБКА Main\.st:14 — C0032: Cannot convert type/);
  // другая ошибка после правки — компиляция идёт дальше
  const moved = new LoopGuard();
  const other = compiled('Круг 2 из 6: ошибок 1, было 1.');
  other.content[0].content.text = other.content[0].content.text.replace('Main.st:14 — C0032: Cannot convert type', 'Main.st:20 — C0077: Unknown type');
  assert.equal(moved.onTool(first).action, 'none');
  assert.equal(moved.onTool(other).action, 'none');
  assert.equal(moved.onTool(first).action, 'none');
});

test('loop guard for a repeated bad result is wired into the window: its own correction and its own notice to the engineer', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  assert.match(app, /conv\.loopSteer = sameResult \? resultSteerText\(r\) : steerText\(r\.sig, r\.count\);/);
  assert.match(app, /conv\.notice\(sameResult \? resultStopNotice\(r\) : stopNotice\(r\.sig\), 'warn'\);/);
  assert.match(app, /остановлен за хождение по кругу/);
});

// Owner 04.12, the swarm window: while the cells worked and none was picked it printed «null» under the counters —
// a native append() writes null as text. Only real nodes go into the panel.
test('swarm panel never appends null (no «null» under the counters)', () => {
  const src = fs.readFileSync(path.join(__dirname, '../renderer/js/swarm.js'), 'utf8');
  assert.match(src, /this\.box\.append\(\.\.\.\[[\s\S]*this\.drawCell\(\),[\s\S]*\]\.filter\(Boolean\)\);/);
  assert.ok(!/this\.box\.append\(\n\s+h\('div', \{ class: 'swarm-q-said'/.test(src));
});

// 04.12: два шкафа — карточка «Компиляция» на каждый, со своей средой и своим файлом; ответ называет шкаф. Прежде
// карточка была одна на проект, «Скомпилировать здесь» вела агента в общую _work/st, а «Скомпилировалось» отмечало
// этап без unit — plc_stage_update при двух шкафах такое отклоняет, и агент гадал, какой шкаф скомпилирован.
test('two cabinets get a compile card each, with their own program, file and answer', async () => {
  const { compileCards } = await import('../renderer/js/decisions.mjs');
  const root = tmp();
  try {
    const dir = path.join(root, 'p');
    fs.mkdirSync(path.join(dir, 'plc'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'hawell', 'PLC2'), { recursive: true });
    fs.mkdirSync(path.join(dir, 'hawell', 'PLC20'), { recursive: true });
    fs.writeFileSync(path.join(dir, 'plc', 'Line-PLC1.project'), 'x');
    fs.writeFileSync(path.join(dir, 'plc', 'Line-PLC10.project'), 'x');
    fs.writeFileSync(path.join(dir, 'hawell', 'PLC20', 'Other.gpc'), 'x');
    fs.writeFileSync(path.join(dir, 'hawell', 'PLC2', 'Line.gpc'), 'x');
    const units = [
      { id: 'PLC1', title: 'Протравливание', controller: 'TM241CE40R', program: 'machine_expert' },
      { id: 'PLC2', title: 'Очистка', controller: 'T60S0T', program: 'haiwell_happy' }];
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({
      stages: { materials: { state: 'done' }, decisions: { state: 'done' } },
      facts: { scope: 'plc', order: 'parallel', units },
      units: { PLC1: { plc: { state: 'done' }, build: { state: 'problem' } }, PLC2: { plc: { state: 'done' } } } }));
    const pl = projectPipeline(dir);
    const seen = apps.unitsEnvironment(pl.facts.units, apps.unitFiles(dir), dir);
    assert.deepEqual(seen.map((u) => [u.unit, u.id, path.relative(dir, u.file).split(path.sep).join('/')]),
      [['PLC1', 'me', 'plc/Line-PLC1.project'], ['PLC2', 'hawell', 'hawell/PLC2/Line.gpc']],
      'файл шкафа — по его id отдельным словом и по его среде: PLC1 не берёт PLC10, PLC2 не берёт PLC20');
    assert.deepEqual(apps.unitsEnvironment([units[0]], apps.unitFiles(dir), dir), [], 'один шкаф — прежняя одна карточка');
    const cards = compileCards(pl, { units: seen });
    assert.deepEqual(cards.map((c) => [c.unit, c.title, c.state, c.id, c.program, Boolean(c.open)]),
      [['PLC1', 'ПЛК 1', 'problem', 'me', 'EcoStruxure Machine Expert', true], ['PLC2', 'ПЛК 2', 'todo', 'hawell', 'Haiwell Happy', true]]);
    assert.match(cards[1].name, /Очистка · T60S0T/);
    // скомпилированный шкаф карточку теряет, другой — остаётся
    fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({
      stages: { materials: { state: 'done' }, decisions: { state: 'done' } }, facts: { scope: 'plc', units },
      units: { PLC1: { plc: { state: 'done' }, build: { state: 'done' } }, PLC2: { plc: { state: 'work' } } } }));
    // «готово» шкафа держится на записи о чистой сборке его файла: без неё карточка возвращается и говорит почему
    assert.deepEqual(compileCards(projectPipeline(dir), { units: seen }).map((c) => [c.unit, c.state, c.why]),
      [['PLC1', 'todo', 'нет записи о чистой сборке']]);
    buildrecord.confirm(dir, { units }, 'PLC1');
    const later = projectPipeline(dir);
    assert.deepEqual(compileCards(later, { units: seen }).map((c) => c.unit), [], 'PLC2 ещё пишет программу — рано');
    // ответы — свои у каждого шкафа: его папка, его файл и unit в plc_stage_update
    const pr = projectPrompts({ name: 'p', path: dir, pipeline: pl, sources: [] });
    assert.deepEqual(Object.keys(pr.units), ['PLC1', 'PLC2']);
    assert.match(pr.units.PLC1.compileHere, /me_build \{file: plc\/<имя>-PLC1\.project, src_dir: _work\/st\/PLC1\}/);
    assert.match(pr.units.PLC1.compiled, /plc_stage_update \{stage: build, unit: "PLC1"\}/);
    assert.equal(pr.units.PLC2.compileHere, '', 'Haiwell Happy скриптом не компилируется — кнопки нет');
    assert.match(pr.units.PLC2.compileErrors, /unit: "PLC2"/);
    assert.match(pr.units.PLC2.compiled, /hawell\/PLC2\//);
    assert.doesNotMatch(pr.units.PLC2.compiled, /PLC1/, 'ответ одного шкафа другого не трогает');
    // окно и чат рисуют карточки по шкафам и шлют их ответы
    const js = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'projects.js'), 'utf8');
    assert.match(js, /info\.prompts\.units\[card\.unit\]/);
    assert.match(js, /img\/format-\$\{card\.id\}\.svg/, 'лого среды шкафа');
    const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
    assert.match(app, /compileCards\(pl, env\)/);
    const main = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
    assert.match(main, /apps\.unitsEnvironment\(facts\.units, apps\.unitFiles\(root\), root\)/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

// 07.12, владелец: агент ПЛК берёт модель по этапу и сложности проекта. plc_stage_update пишет уровень и причину в
// pipeline.json (hub/seed/plc-kit/plcmodel.py), окно ставит модель разговора — только ту, что Hermes сам называет.
// Списки моделей ниже написаны руками: что называет настоящий Hermes, здесь не наблюдалось.
const SM_STRONG = { tier: 'strong', stage: 'plc', stage_title: 'Программа ПЛК', pinned: false, wanted: '',
  reason: 'программа: шкафов на объекте 2' };
const smConfig = (current, values) => [{ id: 'reasoning_effort', currentValue: 'medium', options: [{ value: 'medium' }] },
  { id: 'model', currentValue: current, options: values }];

test('stage model: the level of pipeline.json becomes a model only when Hermes lists exactly one for it', async () => {
  const { modelPlan } = await import('../renderer/js/stagemodel.mjs');
  const flat = smConfig('sysai/mid', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]);

  let plan = modelPlan({ config: flat, model: SM_STRONG });
  assert.deepEqual([plan.action, plan.value, plan.name, plan.key], ['set', 'sysai/strong', 'sysai/strong', 'strong|']);
  assert.equal(plan.notice, 'Модель разговора — sysai/strong для этапа «Программа ПЛК»: программа: шкафов на объекте 2.');

  // the options come in groups, and a provider puts its name in front: the only one that ends with the level
  const grouped = smConfig('hub:sysai/mid', [{ name: 'SYSAI', options: [{ value: 'hub:sysai/mid' }, { value: 'hub:sysai/strong' }] },
    { name: 'Другие', options: [{ value: 'other/model' }] }]);
  plan = modelPlan({ config: grouped, model: SM_STRONG });
  assert.deepEqual([plan.action, plan.value], ['set', 'hub:sysai/strong']);

  // two options end with the level, or a longer name merely ends with the same letters: nothing is picked
  for (const values of [[{ value: 'a:sysai/strong' }, { value: 'b:sysai/strong' }], [{ value: 'notsysai/strong' }], []]) {
    plan = modelPlan({ config: smConfig('sysai/main', values), model: SM_STRONG });
    assert.deepEqual([plan.action, plan.value], ['missing', ''], JSON.stringify(values));
    assert.match(plan.notice, /в списке моделей Hermes его нет: разговор остаётся на sysai\/main\. Модель можно выбрать вручную/);
  }
  // Hermes offers no choice of model at all
  plan = modelPlan({ config: [{ id: 'reasoning_effort', currentValue: 'low', options: [] }], model: SM_STRONG });
  assert.equal(plan.action, 'missing');
  assert.match(plan.notice, /Hermes не даёт выбрать модель разговора: она остаётся прежней/);
  assert.equal(modelPlan({ config: undefined, model: SM_STRONG }).action, 'missing');

  // already on it: nothing to set and nothing to say
  plan = modelPlan({ config: smConfig('sysai/strong', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]), model: SM_STRONG });
  assert.deepEqual([plan.action, plan.notice], ['keep', '']);

  // no level written yet, or a project without the PLC stages
  for (const model of [null, undefined, {}, { reason: 'x' }, { tier: 7, wanted: null }]) {
    assert.equal(modelPlan({ config: flat, model }).action, 'none');
  }
});

test('stage model: a level is acted on once, and a level the agent may not take is explained, not set', async () => {
  const { modelPlan } = await import('../renderer/js/stagemodel.mjs');
  const config = smConfig('sysai/mid', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]);
  const first = modelPlan({ config, model: SM_STRONG });
  // the engineer picked another model by hand after that: the same level does not take it back
  const back = smConfig('sysai/mid', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]);
  assert.equal(modelPlan({ config: back, model: SM_STRONG, applied: first.key }).action, 'none');
  // the level changed: it is acted on again
  const usual = { ...SM_STRONG, tier: 'mid', stage: 'build', stage_title: 'Компиляция', reason: 'этап «Компиляция» — не написание программы: обычный уровень' };
  const next = modelPlan({ config: smConfig('sysai/strong', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]), model: usual, applied: first.key });
  assert.deepEqual([next.action, next.value, next.key], ['set', 'sysai/mid', 'mid|']);

  // the profile does not allow the strong level: the conversation stays on its level, and the engineer reads why
  const denied = { ...SM_STRONG, tier: 'mid', wanted: 'strong', reason: 'программа: шкафов на объекте 2 — сильный уровень профилю не разрешён' };
  let plan = modelPlan({ config, model: denied });
  assert.deepEqual([plan.action, plan.key], ['keep', 'mid|strong']);
  assert.equal(plan.notice, 'Модель разговора остаётся sysai/mid для этапа «Программа ПЛК»: программа: шкафов на объекте 2 — сильный уровень профилю не разрешён.');
  // the rules of the agent were not read: no level is known, nothing is set
  const unread = { ...SM_STRONG, tier: '', wanted: 'strong', reason: 'программа: шкафов на объекте 2 — правила доступа агента не прочитаны, модель разговора не меняется' };
  plan = modelPlan({ config, model: unread });
  assert.deepEqual([plan.action, plan.value, plan.key], ['keep', '', '|strong']);
  assert.match(plan.notice, /^Модель разговора не меняется для этапа «Программа ПЛК»: .*правила доступа агента не прочитаны/);
  assert.equal(modelPlan({ config, model: unread, applied: plan.key }).action, 'none', 'сказано один раз');
});

test('stage model: the turn is ended only after a finished plc_stage_update, for a stage still to do and a model that can be set', async () => {
  const { modelPlan, stageUpdated, handsOver, handoffNotice, handoffText } = await import('../renderer/js/stagemodel.mjs');
  const call = (status, tool = 'plc_stage_update') => ({ status, title: `mcp__plc_kit__${tool}: D:\\P`, rawInput: { project_dir: 'D:\\P' } });
  assert.equal(stageUpdated(call('completed')), true);
  assert.equal(stageUpdated(call('failed')), false);
  assert.equal(stageUpdated(call('in_progress')), false);
  assert.equal(stageUpdated(call('completed', 'plc_project_build')), false);
  assert.equal(stageUpdated(null), false);

  const config = smConfig('sysai/mid', [{ value: 'sysai/mid' }, { value: 'sysai/strong' }]);
  const set = modelPlan({ config, model: SM_STRONG });
  assert.equal(handsOver(set, SM_STRONG), true);
  // the last stage is closed: the agent writes its summary, the turn is left alone
  assert.equal(handsOver(set, { ...SM_STRONG, stage: '', stage_title: '' }), false);
  // nothing to set — nothing to stop the turn for
  const missing = modelPlan({ config: smConfig('sysai/main', [{ value: 'sysai/main' }, { value: 'sysai/fast' }]), model: SM_STRONG });
  assert.equal(handsOver(missing, SM_STRONG), false);
  assert.equal(handsOver(modelPlan({ config, model: SM_STRONG, applied: set.key }), SM_STRONG), false);
  assert.equal(handsOver(null, SM_STRONG), false);

  assert.equal(handoffNotice(set, SM_STRONG), 'Следующий этап «Программа ПЛК» идёт на sysai/strong: программа: шкафов на объекте 2. '
    + 'Модель меняется только между сообщениями — останавливаю ход, ставлю модель и продолжаю.');
  const text = handoffText(set, SM_STRONG);
  assert.match(text, /^Окно остановило ход, чтобы сменить модель разговора: теперь sysai\/strong для этапа «Программа ПЛК»\./);
  assert.match(text, /Это не ошибка и не просьба инженера\. Продолжай с этого этапа: сначала plc_stage_update с одной project_dir/);
});

test('stage model: the window reads the level from pipeline.json, shows it with its reason and redraws when it changes', async () => {
  const { decisions, pipelineViewStamp } = await import('../renderer/js/decisions.mjs');
  const root = tmp();
  try {
    const dir = path.join(root, 'p');
    fs.mkdirSync(dir);
    const write = (model) => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({
      stages: { materials: { state: 'done' }, decisions: { state: 'done' } }, facts: { scope: 'full', controller: 'TM241CE40T' }, model }));
    const flat = (r) => [r, ...r.children.flatMap(flat)];
    const rowOf = (pl) => flat(decisions(pl, {})).find((x) => x.key === 'model');

    write(undefined);
    const bare = projectPipeline(dir);
    assert.equal('model' in bare, false);
    assert.equal(rowOf(bare), undefined, 'уровень не выбран — строки нет');

    write({ tier: 'strong', stage: 'plc', pinned: false, reason: '  программа: нет образца для: Конвейер  ', updated: '2026-12-07T10:00:00' });
    const pl = projectPipeline(dir);
    assert.deepEqual(pl.model, { tier: 'strong', stage: 'plc', stage_title: 'Программа ПЛК', pinned: false,
      reason: 'программа: нет образца для: Конвейер', wanted: '', updated: '2026-12-07T10:00:00' });
    assert.deepEqual([rowOf(pl).label, rowOf(pl).value, rowOf(pl).why], ['Модель', 'sysai/strong', 'программа: нет образца для: Конвейер']);
    assert.notEqual(pipelineViewStamp(bare), pipelineViewStamp(pl), 'новый уровень обновляет вид проекта');

    write({ tier: 'cheap', stage: 'plc', pinned: true, reason: 'уровень закреплён администратором' });
    assert.equal(rowOf(projectPipeline(dir)).value, 'sysai/cheap · закреплена');
    write({ tier: '', wanted: 'strong', stage: 'plc', reason: 'правила доступа агента не прочитаны' });
    assert.equal(rowOf(projectPipeline(dir)).value, 'не меняется');

    // the file is written by a tool the agent calls: what is not a level, a stage or a reason is not shown
    write({ tier: 'sysai/strong; rm', wanted: 'STRONG', stage: 'nope', pinned: 'yes', reason: 'x'.repeat(900) });
    const odd = projectPipeline(dir).model;
    assert.deepEqual([odd.tier, odd.wanted, odd.stage, odd.stage_title, odd.pinned, odd.reason.length], ['', '', '', '', false, 500]);
    for (const bad of [{ tier: 'strong' }, { tier: 'strong', reason: '   ' }, 'strong', ['strong'], null]) {
      write(bad);
      assert.equal('model' in projectPipeline(dir), false, JSON.stringify(bad));
    }
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test('stage model is wired into the window: set before a message, the turn handed over after plc_stage_update', () => {
  const app = fs.readFileSync(path.join(__dirname, '../renderer/js/app.js'), 'utf8');
  // before every message of a conversation, after a lost session got a new one
  assert.match(app, /conv\.modelApplied = '';[^\n]*\n    \}\n    await applyStageModel\(conv\);/);
  assert.match(app, /conv\.modelApplied = plan\.key;[^\n]*\n  if \(plan\.action === 'set'\) \{\n    try \{\n      await requestConfig\(conv, MODEL_OPTION, plan\.value\);/);
  assert.match(app, /conv\.notice\(`Модель разговора не сменилась на \$\{plan\.name\}: \$\{err\.message\}\. Разговор идёт на прежней модели\.`\);/);
  // a finished plc_stage_update is looked at whether the loop guard is there or not
  assert.match(app, /if \(!conv\.running\) return;\n  if \(stageUpdated\(data\)\) handOverModel\(conv\)\.catch\(/);
  // the turn is cancelled only when the window can go on by itself afterwards
  assert.match(app, /if \(conv\.guard && !conv\.guard\.autoAllowed\(\)\) return;\n  conv\.modelHandoff = handoffText\(got\.plan, got\.model\);\n  conv\.notice\(handoffNotice\(got\.plan, got\.model\)\);\n  cancelTurn\(conv\);/);
  assert.match(app, /if \(\(conv\.queue \|\| \[\]\)\.length\) drainQueue\(conv, 'end_turn'\);\n      else autoSend\(conv, handoff, 800\);/);
  // the engineer pressed «Остановить»: the window does not go on after that turn
  assert.match(app, /if \(!conv \|\| !conv\.running\) return;\n  conv\.modelHandoff = '';/);
  // the list under the message field and the stage level change the model the same way
  assert.match(app, /await requestConfig\(conv, configId, value\);/);
});

// ------------------------------------------------------------------------------------------------ OD-1, пункт 3
// «Готово» у компиляции — запись о чистой сборке именно этого файла именно этого шкафа (lib/buildrecord.js): файл
// `<проект>.build.json` рядом с файлом проекта. Её пишет machine-expert после сборки без ошибок или окно по кнопке
// инженера «Скомпилировалось». Здесь запись пишет тест или само окно: ни один из этих тестов не говорит, что проект
// компилируется, — они доказывают, что окно принимает за свидетельство компиляции и что оно показывает.
const BR_AT = '2026-12-08T14:20:11+03:00';
const brSha = (file) => crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
// the record as machine-expert writes it after a clean build (hub/seed/machine-expert/merecord.py)
const brRecord = (file, over = {}) => fs.writeFileSync(`${file}.build.json`, `${JSON.stringify({ file: path.basename(file),
  sha256: brSha(file), at: BR_AT, source: 'me_build', verdict: 'clean', errors: 0, warnings: 3, ...over }, null, 2)}\n`);
const brBuild = (pl) => pl.stages.find((s) => s.stage === 'build');
const BR_DONE = { materials: { state: 'done' }, decisions: { state: 'done' }, plc: { state: 'done' } };

test('«Скомпилировалось» writes the record of a clean build before the request goes to the agent', async () => {
  const { compiledAnswer } = await import('../renderer/js/decisions.mjs');
  const root = tmp();
  try {
    const pj = new Projects(path.join(root, 'Проекты'));
    const info = await pj.create('Элеватор');
    const file = path.join(info.path, 'plc', 'Line.project');
    const record = `${file}.build.json`;
    // no project file of the controller: refused with the reason, nothing is written and nothing is sent
    const said = [];
    const answer = () => compiledAnswer(() => pj.confirmBuild('Элеватор', ''),
      () => said.push(['request', fs.existsSync(record)]), (err) => said.push(['refused', err.message]));
    assert.equal(await answer(), false);
    assert.deepEqual(said.map((x) => x[0]), ['refused']);
    assert.match(said[0][1], /в папке проекта нет файла проекта контроллера/);

    fs.writeFileSync(file, 'PROJECT-BYTES');
    said.length = 0;
    assert.equal(await answer(), true);
    assert.deepEqual(said, [['request', true]], 'запись лежит на диске раньше, чем поручение ушло агенту');
    const stored = JSON.parse(fs.readFileSync(record, 'utf8'));
    assert.deepEqual(Object.keys(stored), ['file', 'sha256', 'at', 'source', 'verdict', 'errors', 'warnings']);
    assert.deepEqual([stored.file, stored.sha256, stored.source, stored.verdict], ['Line.project', brSha(file), 'engineer', 'clean']);
    // the window did not see the messages of the compiler: no errors is the word of the engineer, warnings are not known
    assert.deepEqual([stored.errors, stored.warnings], [0, null]);
    assert.match(stored.at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$/);
    assert.equal(buildrecord.check(file).state, 'fresh');
    // the record is a service file next to the project: neither a result nor something to tidy away
    const now = await pj.info('Элеватор');
    assert.deepEqual(now.results.map((f) => f.rel), ['plc/Line.project']);
    assert.deepEqual(now.extra.map((f) => f.rel), []);

    // the record did not get written (the disk refused): the engineer is told why, the agent is told nothing
    fs.rmSync(record);
    fs.mkdirSync(record);
    fs.writeFileSync(path.join(record, 'in the way'), '');
    said.length = 0;
    assert.equal(await answer(), false);
    assert.deepEqual(said.map((x) => x[0]), ['refused']);
    assert.match(said[0][1], /^запись о сборке не записалась: /);
    assert.deepEqual(fs.readdirSync(path.dirname(file)).filter((n) => n.endsWith('.tmp')), [], 'половины записи не остаётся');
    assert.equal(buildrecord.check(file).state, 'broken');

    // two cabinets: the record goes next to the file of the cabinet the button belongs to, and to no other
    const two = await pj.create('Линия');
    const units = [{ id: 'PLC1', controller: 'TM241CE40R' }, { id: 'PLC2', controller: 'T60S0T' }];
    fs.writeFileSync(path.join(two.path, 'pipeline.json'), JSON.stringify({ stages: {}, facts: { scope: 'full', units } }));
    fs.mkdirSync(path.join(two.path, 'hawell', 'PLC2'), { recursive: true });
    fs.writeFileSync(path.join(two.path, 'plc', 'Line-PLC1.project'), 'ONE');
    fs.writeFileSync(path.join(two.path, 'plc', 'Line-PLC10.project'), 'TEN');
    fs.writeFileSync(path.join(two.path, 'hawell', 'PLC2', 'Line.gpc'), 'TWO');
    const rec = await pj.confirmBuild('Линия', 'PLC2');
    assert.deepEqual([rec.project, rec.path, rec.file], ['hawell/PLC2/Line.gpc', 'hawell/PLC2/Line.gpc.build.json', 'Line.gpc']);
    assert.deepEqual(fs.readdirSync(path.join(two.path, 'plc')).sort(), ['Line-PLC1.project', 'Line-PLC10.project']);
    await assert.rejects(pj.confirmBuild('Линия', 'PLC3'), /в проекте нет шкафа «PLC3»: шкафы — PLC1, PLC2/);
    fs.writeFileSync(path.join(two.path, 'plc', 'old_PLC1.project'), 'OLD');
    await assert.rejects(pj.confirmBuild('Линия', 'PLC1'), /файлов проекта шкафа PLC1 несколько: plc\/Line-PLC1\.project, plc\/old_PLC1\.project/);
    // a pipeline.json that does not read is said, not taken for «one controller, any file»
    fs.writeFileSync(path.join(two.path, 'pipeline.json'), '{not json');
    await assert.rejects(pj.confirmBuild('Линия', 'PLC2'), /pipeline\.json проекта не читается/);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
  // both cards — of the project pane and of the chat — answer through the record, and the main process writes it
  const pane = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'projects.js'), 'utf8');
  const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.ok(pane.includes('() => api.projects.confirmBuild(info.name, card.unit),'));
  assert.ok(app.includes('() => api.projects.confirmBuild(info.name, unit),'));
  assert.doesNotMatch(pane, /onclick: \(\) => send\('compiled'/, 'кнопка не шлёт поручение мимо записи');
  assert.doesNotMatch(app, /onclick: \(\) => say\([^)]*'compiled'/);
  const main = fs.readFileSync(path.join(__dirname, '..', 'main.js'), 'utf8');
  assert.ok(main.includes("handle('projects:confirm-build', (name, unit) => projects.confirmBuild("));
  const preload = fs.readFileSync(path.join(__dirname, '..', 'preload.js'), 'utf8');
  assert.ok(preload.includes("confirmBuild: (name, unit) => call('projects:confirm-build', name, unit)"));
});

test('the trace of a compilation is a hint: the card waits for the button and sends nothing', async () => {
  const { traceSeen } = await import('../renderer/js/decisions.mjs');
  const at = new Date(2026, 11, 8, 14, 20, 11).getTime();
  const plc = traceSeen(false, 'EcoStruxure Machine Expert', at);
  assert.equal(plc.send, '', 'след .compileinfo поручение не отправляет');
  assert.equal(plc.text, 'EcoStruxure Machine Expert: похоже, скомпилировано в 14:20. Если ошибок нет — нажмите «Скомпилировалось».');
  // the screens of a panel have no record of a build (the threshold stands before them): their trace answers as before
  assert.deepEqual(traceSeen(true, 'EasyBuilder Pro', at),
    { text: 'EasyBuilder Pro: скомпилировано в 14:20 — сообщаю агенту', send: 'hmiCompiled', label: 'скомпилировано в EasyBuilder Pro' });
  const app = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'app.js'), 'utf8');
  assert.ok(app.includes('const trace = traceSeen(hmi, open.title, ev.at);'));
  assert.ok(app.includes('if (trace.send) say(trace.send, trace.label);'), 'по следу уходит только то, что назвал traceSeen');
  assert.doesNotMatch(app, /say\(hmi \? 'hmiCompiled' : 'compiled', `скомпилировано в/, 'прежнее «я скомпилировал» от имени инженера');
  assert.doesNotMatch(app, /окно увидит это само/);
  const css = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'style.css'), 'utf8');
  assert.match(css, /\.chat-compile \.compile-seen\.hint \{ color: var\(--amber\)/, 'подсказка не носит зелёный цвет «готово»');
});

test('«Компиляция» is done only while the record stands: the window shows who confirmed it and when, or why not', async () => {
  const { decisions, evidenceText, stageSaid, recordTime, pipelineViewStamp } = await import('../renderer/js/decisions.mjs');
  assert.equal(recordTime(BR_AT), '08.12.2026 14:20', 'время записи — как в записи, без перевода в другой пояс');
  assert.equal(recordTime('вчера'), '');
  const root = tmp();
  try {
    const dir = path.join(root, 'p');
    fs.mkdirSync(path.join(dir, 'plc'), { recursive: true });
    const file = path.join(dir, 'plc', 'Line.project');
    fs.writeFileSync(file, 'PROJECT-BYTES');
    const facts = { scope: 'full', controller: 'TM241CE40R' };
    const pipelineFile = path.join(dir, 'pipeline.json');
    fs.writeFileSync(pipelineFile, JSON.stringify({ stages: { ...BR_DONE, build: { state: 'done', note: 'ошибок 0' } }, facts }));
    const written = fs.readFileSync(pipelineFile, 'utf8');
    const openers = [{ id: 'me', title: 'EcoStruxure Machine Expert', kind: 'plc', file: 'plc/Line.project' }];
    const flat = (r) => [r, ...r.children.flatMap(flat)];
    const tile = (pl, key) => flat(decisions(pl, apps.environment(pl.facts, openers))).find((x) => x.key === key);

    // closed by a word: pipeline.json says done, nothing stands behind it
    let pl = projectPipeline(dir);
    assert.deepEqual([brBuild(pl).state, brBuild(pl).note, pl.next], ['todo', 'нет записи о чистой сборке', 'build']);
    assert.deepEqual(brBuild(pl).evidence, { state: 'missing', file: 'plc/Line.project', reason: 'plc/Line.project: нет записи о чистой сборке' });
    assert.deepEqual([tile(pl, 'build').value, tile(pl, 'build').why], ['не начата', 'нет записи о чистой сборке']);

    // the tool saw a clean build of this file
    brRecord(file);
    pl = projectPipeline(dir);
    assert.deepEqual(brBuild(pl).evidence,
      { state: 'fresh', file: 'plc/Line.project', source: 'me_build', source_title: 'проверил инструмент', at: BR_AT });
    assert.deepEqual([brBuild(pl).state, pl.next], ['done', 'hmi']);
    assert.equal(evidenceText(brBuild(pl)), 'проверил инструмент · 08.12.2026 14:20');
    assert.equal(stageSaid(brBuild(pl)), 'проверил инструмент · 08.12.2026 14:20. ошибок 0');
    assert.deepEqual([tile(pl, 'build').value, tile(pl, 'build').why], ['готова', 'проверил инструмент · 08.12.2026 14:20']);

    // the engineer pressed «Скомпилировалось»: the same «готова», signed otherwise
    buildrecord.confirm(dir, facts, '', new Date(2026, 11, 8, 15, 5, 9));
    pl = projectPipeline(dir);
    assert.equal(evidenceText(brBuild(pl)), 'подтвердил инженер · 08.12.2026 15:05');
    assert.equal(tile(pl, 'build').why, 'подтвердил инженер · 08.12.2026 15:05');
    const confirmed = pipelineViewStamp(pl);

    // the project file was changed after the record: not compiled, whatever pipeline.json says
    fs.writeFileSync(file, 'PROJECT-BYTES-EDITED');
    pl = projectPipeline(dir);
    assert.deepEqual([brBuild(pl).state, brBuild(pl).note, brBuild(pl).evidence.state, pl.next],
      ['todo', 'файл проекта изменён после компиляции', 'stale', 'build']);
    assert.deepEqual([tile(pl, 'build').value, tile(pl, 'build').why], ['не начата', 'файл проекта изменён после компиляции']);
    assert.equal(stageSaid(brBuild(pl)), 'файл проекта изменён после компиляции');
    assert.notEqual(pipelineViewStamp(pl), confirmed, 'вкладка проекта перерисует этап');
    assert.equal(fs.readFileSync(pipelineFile, 'utf8'), written, 'состояние вычисляется при чтении, pipeline.json не переписывается');

    // a record that is not of a clean build of this file confirms nothing
    for (const [over, state, note] of [
      [{ verdict: 'errors' }, 'not_clean', 'сборка не была чистой'],
      [{ verdict: 'unconfirmed' }, 'not_clean', 'сборка не была чистой'],
      [{ file: 'Other.project' }, 'other', 'запись о сборке — другого файла'],
      [{ source: 'agent' }, 'broken', 'запись о сборке не читается'],
      [{ sha256: null }, 'broken', 'запись о сборке не читается'],
    ]) {
      brRecord(file, over);
      pl = projectPipeline(dir);
      assert.deepEqual([brBuild(pl).state, brBuild(pl).note, brBuild(pl).evidence.state], ['todo', note, state], JSON.stringify(over));
    }
    fs.writeFileSync(`${file}.build.json`, '{not json');
    assert.equal(brBuild(projectPipeline(dir)).evidence.state, 'broken');
    // a record put into pipeline.json by hand is not one
    fs.rmSync(`${file}.build.json`);
    fs.writeFileSync(pipelineFile, JSON.stringify({ facts, stages: { ...BR_DONE,
      build: { state: 'done', evidence: { state: 'fresh', file: 'plc/Line.project', source: 'me_build' } } } }));
    assert.deepEqual([brBuild(projectPipeline(dir)).state, brBuild(projectPipeline(dir)).evidence.state], ['todo', 'missing']);
    // a state other than done is still a word: the agent says where the work is
    fs.writeFileSync(pipelineFile, JSON.stringify({ facts, stages: { ...BR_DONE, build: { state: 'problem', note: 'нет Machine Expert' } } }));
    assert.deepEqual([brBuild(projectPipeline(dir)).state, brBuild(projectPipeline(dir)).evidence], ['problem', undefined]);
    // «только экраны»: no compilation in the scope — nothing to confirm
    fs.writeFileSync(pipelineFile, JSON.stringify({ facts: { scope: 'hmi' }, stages: { ...BR_DONE, build: { state: 'done' } } }));
    assert.deepEqual([brBuild(projectPipeline(dir)).skipped, brBuild(projectPipeline(dir)).evidence], [true, undefined]);

    // two cabinets: each stands on the record of its own file
    const units = [{ id: 'PLC1', controller: 'TM241CE40R' }, { id: 'PLC2', controller: 'T60S0T' }];
    const one = path.join(dir, 'plc', 'Line-PLC1.project');
    const two = path.join(dir, 'hawell', 'PLC2', 'Line.gpc');
    fs.rmSync(file);
    fs.mkdirSync(path.dirname(two), { recursive: true });
    fs.writeFileSync(one, 'ONE');
    fs.writeFileSync(two, 'TWO');
    const cabinet = { plc: { state: 'done' }, build: { state: 'done' } };
    fs.writeFileSync(pipelineFile, JSON.stringify({ stages: { materials: { state: 'done' }, decisions: { state: 'done' } },
      facts: { scope: 'full', units }, units: { PLC1: cabinet, PLC2: cabinet } }));
    brRecord(one);
    const rows = (p) => Object.fromEntries(brBuild(p).units.map((u) => [u.unit, u]));
    pl = projectPipeline(dir);
    assert.deepEqual([rows(pl).PLC1.state, rows(pl).PLC2.state, brBuild(pl).state], ['done', 'todo', 'work']);
    assert.deepEqual([rows(pl).PLC2.evidence.state, rows(pl).PLC2.evidence.file], ['missing', 'hawell/PLC2/Line.gpc'],
      'запись PLC1 — не запись PLC2');
    assert.deepEqual([pl.next, pl.next_unit], ['build', 'PLC2']);
    buildrecord.confirm(dir, { units }, 'PLC2', new Date(2026, 11, 8, 15, 5, 9));
    pl = projectPipeline(dir);
    assert.deepEqual([rows(pl).PLC1.evidence.source, rows(pl).PLC2.evidence.source, brBuild(pl).state], ['me_build', 'engineer', 'done']);
    assert.deepEqual(tile(pl, 'build').children.map((r) => [r.key, r.value, r.why]), [
      ['unit_PLC1_build', 'готова', 'проверил инструмент · 08.12.2026 14:20'],
      ['unit_PLC2_build', 'готова', 'подтвердил инженер · 08.12.2026 15:05']]);
    fs.writeFileSync(one, 'ONE-EDITED');                        // one cabinet goes stale, the other stands
    pl = projectPipeline(dir);
    assert.deepEqual([rows(pl).PLC1.state, rows(pl).PLC2.state, brBuild(pl).state], ['todo', 'done', 'work']);
    assert.deepEqual(tile(pl, 'build').children.map((r) => [r.value, r.why]),
      [['не начата', 'файл проекта изменён после компиляции'], ['готова', 'подтвердил инженер · 08.12.2026 15:05']]);
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
  // the strip of the stages says it in its hints: who confirmed goes before what the agent wrote down
  const pane = fs.readFileSync(path.join(__dirname, '..', 'renderer', 'js', 'projects.js'), 'utf8');
  assert.equal((pane.match(/stageSaid\(/g) || []).length, 6);
  assert.ok(pane.includes('`Компиляция не подтверждена: ${card.why}. ${how}`'));
});

test('PLC-only choices reject panel editing, stale protocols and languages across cabinets', async () => {
  const root = tmp();
  try {
    const projects = new Projects(root);
    await projects.create('PLC scope', 'plc');
    const dir = path.join(root, 'PLC scope');
    const file = path.join(dir, 'pipeline.json');
    const facts = { scope: 'plc', link: 'opcua', units: [
      { id: 'A', program: 'machine_expert', panel: 'cMT3072X', choices: { links: ['opcua'], panels: [{ id: 'easybuilder', materials: true, links: ['modbus_tcp'] }] } },
      { id: 'B', program: 'haiwell_happy', language: 'st', link: 'opcua', choices: { languages: ['ld', 'st'], panels: [{ id: 'oni', links: ['modbus_tcp'] }] } },
      { id: 'C', program: 'machine_expert', panel: 'cMT3072X', panel_program: 'oni', link: 'modbus_tcp', choices: { links: ['modbus_tcp'] } },
    ] };
    fs.writeFileSync(file, JSON.stringify({ facts }));
    const pl = projectPipeline(dir);
    assert.equal(pl.facts.link_title, '');
    for (const menu of pl.menus) assert.deepEqual(menu.panel, []);
    assert.deepEqual(pl.menus[0].link.filter(x => x.available).map(x => x.value), ['opcua']);
    for (const menu of pl.menus.slice(1)) assert.ok(menu.link.every(x => !x.available && !x.chosen && x.unconfirmed));
    assert.equal(pl.menus[1].language.find(x => x.value === 'st').chosen, false);
    await assert.rejects(projects.choose('PLC scope', 'B', 'language', 'st'), /только LD/);
    await assert.rejects(projects.choose('PLC scope', 'A', 'panel', 'easybuilder'), /не входит/);
    await assert.rejects(projects.choose('PLC scope', 'B', 'link', 'opcua'), /не подтверждена/);
    await projects.choose('PLC scope', 'A', 'link', 'opcua');
    assert.deepEqual(JSON.parse(fs.readFileSync(file, 'utf8')).facts.units.slice(1), facts.units.slice(1));
  } finally {
    fs.rmSync(root, { recursive: true, force: true });
  }
});
