'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const { existsSync } = require('node:fs');
const { execFileSync } = require('node:child_process');
const http = require('node:http');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { Projects } = require('../lib/projects');
const { registerPlcIntakeHandlers } = require('../lib/plc-intake');

async function setup(t) {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(), 'sysai-intake-'));
  t.after(() => fs.rm(tmp, { force: true, recursive: true }));
  const projects = new Projects(path.join(tmp, 'projects'));
  const home = path.join(tmp, 'install');
  const handlers = new Map();
  const intakeView = registerPlcIntakeHandlers({ handle: (name, fn) => handlers.set(name, fn), projects, home });
  const info = async (name) => { const p = await projects.info(name); return { ...p, intake: await intakeView(p) }; };
  return { tmp, projects, home, handlers, info, start: handlers.get('projects:intake-start'), clarify: handlers.get('projects:intake-clarify') };
}

async function material(app, name, basename, body) {
  const file = path.join(app.tmp, basename);
  await fs.writeFile(file, body);
  const results = await app.projects.add(name, [file]);
  assert.equal(results.length, 1);
  assert.equal(results[0].error, undefined);
  return file;
}

test('intake IPC confines writes, restricts scope and reports an incomplete installation', async (t) => {
  const a = await setup(t);
  await a.projects.create('PLConly', 'plc');
  await a.projects.create('Full', 'full');
  assert.equal((await a.info('PLConly')).intake.status, 'not_started');
  assert.equal((await a.info('Full')).intake, null);
  await assert.rejects(a.start('PLConly'), /Сначала добавьте материалы/);
  await assert.rejects(a.start('Full'), /Только ПЛК/);
  await assert.rejects(a.start('../Full'), /нельзя/);
  await assert.rejects(a.start({ toString: () => 'PLConly' }), /Выберите проект/);
  assert.throws(() => a.clarify('PLConly', { unit: '--help', snapshot: 'x', answers: { language: 'st' } }), /Карточка изменилась/);
  const other = path.join(a.tmp, 'outside');
  await fs.mkdir(other);
  await fs.symlink(other, path.join(a.projects.root, 'Linked'), 'junction');
  await assert.rejects(a.start('Linked'), /без ссылки/);
  const safe = a.projects.dir('PLConly');
  await fs.rm(path.join(safe, 'materials'), { recursive: true });
  await fs.symlink(other, path.join(safe, 'materials'), 'junction');
  await assert.rejects(a.start('PLConly'), /файловыми ссылками/);
  assert.deepEqual(await fs.readdir(other), []);
  await fs.unlink(path.join(safe, 'materials'));
  await material(a, 'PLConly', 'document.txt', 'No claims');
  await assert.rejects(a.start('PLConly'), /обновите инструменты plc-kit и drawing-kit/);
  for (const [kit, script] of [['plc-kit', 'plcintake.py'], ['drawing-kit', 'drawkit.py']]) {
    const dir = path.join(a.home, 'tools', kit);
    await fs.mkdir(dir, { recursive: true });
    await fs.writeFile(path.join(dir, script), 'raise AssertionError("should not launch")');
  }
  await fs.writeFile(path.join(a.home, 'state.json'), JSON.stringify({ tools: { 'drawing-kit': { python: path.join(a.tmp, 'missing-venv') } } }));
  await assert.rejects(a.start('PLConly'), /Окружение инструмента drawing-kit недоступно/);
  assert.equal((await a.info('PLConly')).intake.status, 'not_started');
  const legacy = await a.projects.create('Already started', 'plc');
  await fs.writeFile(path.join(legacy.path, 'pipeline.json'), JSON.stringify({ facts: { scope: 'plc', controller: 'TM241CE40T' } }));
  assert.equal((await a.info('Already started')).intake, null);
  await assert.rejects(a.start('Already started'), /проект уже начат/);
});

const kitPath = process.env.SYSAI_INTAKE_TEST_SEED || path.resolve(__dirname, '../../../hub/seed');
const python = process.env.SYSAI_INTAKE_TEST_PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const browserModule = process.env.SYSAI_INTAKE_TEST_PLAYWRIGHT;
const backend = existsSync(path.join(kitPath, 'plc-kit', 'plcintake.py'));

// The fixture is an original five-page text PDF, not a mock of the extraction response.
function pdf(sheets, strokes = []) {
  const objects = ['<< /Type /Catalog /Pages 2 0 R >>', '', '<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>'];
  const children = [];
  for (const words of sheets) {
    const ops = words.map(([x, y, s]) => `1 0 0 1 ${x} ${842 - y} Tm (${s}) Tj`);
    const stream = [...strokes.map(([x1, y1, x2, y2]) => `${x1} ${842 - y1} m ${x2} ${842 - y2} l S`), 'BT /F1 8 Tf', ...ops, 'ET'].join('\n');
    objects.push(`<< /Length ${stream.length} >>\nstream\n${stream}\nendstream`);
    objects.push(`<< /Type /Page /Parent 2 0 R /MediaBox [0 0 1191 842] /Contents ${objects.length} 0 R /Resources << /Font << /F1 3 0 R >> >> >>`);
    children.push(`${objects.length} 0 R`);
  }
  objects[1] = `<< /Type /Pages /Count ${children.length} /Kids [${children.join(' ')}] >>`;
  let out = '%PDF-1.4\n';
  const offsets = [];
  for (const [i, obj] of objects.entries()) { offsets.push(out.length); out += `${i + 1} 0 obj\n${obj}\nendobj\n`; }
  return out + `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n${offsets.map((n) => `${String(n).padStart(10, '0')} 00000 n \n`).join('')}`
    + `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${out.length}\n%%EOF\n`;
}
const sheet = (cabinet, model, input, device, output, drive) => [[900, 790, cabinet], [100, 80, model],
  [550, 80, 'Electrical equipment installation wiring diagram'], ...(!input ? [] : [[100, 300, input], [100, 250, device]]),
  ...(!output ? [] : [[220, 560, output], [220, 610, drive], [500, 700, drive.replace('KM', 'M')]])];
const mixed = [sheet('CABINET 1 LINE 10', 'TM241CE40T', 'I0', '10SQ1', 'Q0', '10KM1'),
  sheet('CABINET 2 LINE 20', 'T60S0T', 'X0', '20SQ1', 'Y0', '20KM1'),
  sheet('CABINET 1 LINE 10', 'Module 2 TM3DQ16TK', '', '', 'Q7', '11KM1'),
  sheet('CABINET 1 LINE 10', 'Module 1 TM3DI16', 'I7', '11SQ1'),
  sheet('CABINET 2 LINE 20', 'Module 1 H16DI', 'X7', '21SQ1')];

async function installed(t) {
  const a = await setup(t);
  const executable = execFileSync(python, ['-c', 'import pypdfium2,sys; print(sys.executable)'], { encoding: 'utf8' }).trim();
  await fs.mkdir(path.join(a.home, 'tools'), { recursive: true });
  for (const kit of ['plc-kit', 'drawing-kit', 'plc-mechanisms'].filter((name) => existsSync(path.join(kitPath, name)))) {
    await fs.cp(path.join(kitPath, kit), path.join(a.home, 'tools', kit), { recursive: true, dereference: true });
  }
  await fs.writeFile(path.join(a.home, 'state.json'), JSON.stringify({ tools: { 'drawing-kit': { python: executable } } }));
  return a;
}

test('actual PLC IPC reads sourced modules and I/O, persists isolated choices, rejects old snapshots', { skip: !backend && 'Install the PLC intake seed or set SYSAI_INTAKE_TEST_SEED' }, async (t) => {
  const a = await installed(t);
  const name = 'Two cabinets';
  await a.projects.create(name, 'plc');
  await material(a, name, 'mixed.pdf', pdf(mixed));
  const first = await a.start(name);
  assert.equal(first.status, 'needs_clarification');
  const [me, hh] = first.units;
  assert.equal(me.program, 'machine_expert');
  assert.equal(hh.program, 'haiwell_happy');
  assert.equal(me.evidence.io.di[0].channel, 'I0');
  assert.equal(hh.evidence.io.do[0].channel, 'Y0');
  assert.deepEqual(me.evidence.modules.map((m) => [m.model, m.source.pages]), [['TM3DI16', [4]], ['TM3DQ16TK', [3]]]);
  assert.ok(me.evidence.mechanisms.length);
  await assert.rejects(a.clarify(name, { unit: hh.id, snapshot: first.snapshot, answers: { language: 'st' } }), /недоступен/);
  assert.deepEqual(first.units.map((u) => u.ide), ['', '']);
  assert.throws(() => a.clarify(name, { unit: me.id, snapshot: first.snapshot, answers: { ide: '--help' } }), /Выберите язык, среду/);
  await assert.rejects(a.clarify(name, { unit: hh.id, snapshot: first.snapshot, answers: { ide: 'machine_expert' } }), /среда разработки недоступна/);
  assert.deepEqual((await a.info(name)).intake, first);
  const lang = await a.clarify(name, { unit: me.id, snapshot: first.snapshot, answers: { language: 'st' } });
  assert.equal(lang.status, 'needs_clarification');
  const oneIde = await a.clarify(name, { unit: me.id, snapshot: lang.snapshot, answers: { ide: 'machine_expert' } });
  assert.deepEqual(oneIde.units.map((u) => [u.ide, u.language]), [['machine_expert', 'st'], ['', 'ld']]);
  const chosen = await a.clarify(name, { unit: hh.id, snapshot: oneIde.snapshot, answers: { ide: 'haiwell_happy' } });
  assert.equal(chosen.status, 'ready');
  assert.deepEqual(chosen.units.map((u) => [u.id, u.language]), [[me.id, 'st'], [hh.id, 'ld']]);
  assert.deepEqual((await a.info(name)).intake, chosen);
  await assert.rejects(a.projects.choose(name, me.id, 'language', 'ld'), /актуальной карточке/);
  const source = path.join(a.projects.dir(name), 'materials', 'mixed.pdf');
  const before = await fs.stat(source);
  await fs.writeFile(source, pdf([mixed[1], mixed[0], ...mixed.slice(2)]));
  await fs.utimes(source, before.atime, before.mtime);
  assert.equal((await a.info(name)).intake.status, 'stale');
  await assert.rejects(a.clarify(name, { unit: me.id, snapshot: chosen.snapshot, answers: { language: 'ld' } }), /устарел/);
  await assert.rejects(a.clarify(name, { unit: hh.id, snapshot: chosen.snapshot, answers: { ide: 'haiwell_happy' } }), /устарел/);
  assert.deepEqual((await a.start(name)).units.map((u) => [u.id, u.language, u.ide]), [[hh.id, 'ld', ''], [me.id, '', '']]);
});

test('missing PDF dependency keeps intake unresolved and reports how to recover', {
  skip: !backend && 'Install the PLC intake seed or set SYSAI_INTAKE_TEST_SEED',
}, async (t) => {
  const a = await installed(t);
  const name = 'PDF extractor not installed';
  await a.projects.create(name, 'plc');
  await material(a, name, 'drawing.pdf', pdf([mixed[0]]));
  const emptyEnv = path.join(a.tmp, 'bare-python');
  execFileSync(python, ['-m', 'venv', '--without-pip', emptyEnv]);
  const barePython = path.join(emptyEnv, ...(process.platform === 'win32' ? ['Scripts', 'python.exe'] : ['bin', 'python']));
  await fs.writeFile(path.join(a.home, 'state.json'), JSON.stringify({ tools: { 'drawing-kit': { python: barePython } } }));
  // Some drawing-kit versions return the failure as an indexed per-file question; others fail the invocation.
  const got = await a.start(name).then((view) => ({ view }), (error) => ({ error }));
  if (got.error) {
    assert.match(got.error.message, /PDF-модуль drawing-kit \(pypdfium2\).*Обновите drawing-kit/);
  } else {
    assert.equal(got.view.status, 'needs_clarification');
    assert.equal(got.view.units.length, 0);
    assert.ok(got.view.questions.some((q) => /pypdfium2/.test(q.question) && /обновите инструмент/i.test(q.question)));
  }
});

async function renderer(t, a) {
  const { chromium } = require(browserModule);
  const browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  t.after(() => browser.close());
  const root = path.join(__dirname, '../renderer');
  const sent = [];
  const uploads = [];
  const routes = new Map([...a.handlers, ['info', a.info], ['list', () => a.projects.list()],
    ['create', (...args) => a.projects.create(...args)], ['add', (...args) => a.projects.add(...args)], ['files', () => uploads.shift() || []]]);
  const server = http.createServer(async (req, res) => {
    try {
      if (req.url === '/ipc' && req.method === 'POST') {
        const body = [];
        for await (const part of req) body.push(part);
        const [method, args] = JSON.parse(Buffer.concat(body).toString());
        sent.push(method);
        if (!routes.has(method)) throw Error(`Unexpected RPC ${method}`);
        const data = await routes.get(method)(...args);
        res.setHeader('Content-Type', 'application/json');
        return res.end(JSON.stringify({ data }));
      }
      if (req.url === '/') {
        res.setHeader('Content-Type', 'text/html; charset=utf-8');
        return res.end(`<!doctype html><meta charset="utf-8"><link rel="stylesheet" href="style.css"><main></main><script type="module">
          const rpc = (method) => async (...args) => {
            const r = await fetch('/ipc', { method: 'POST', body: JSON.stringify([method, args]) }); const out = await r.json();
            if (out.error) throw Error(out.error); return out.data;
          };
          window.sysai = { projects: { info: rpc('info'), list: rpc('list'), create: rpc('create'), add: rpc('add'),
            intakeStart: rpc('projects:intake-start'), intakeClarify: rpc('projects:intake-clarify') }, dialog: { files: rpc('files') },
            ui: { confirm: async ({ message }) => ({ response: window.confirm(message) ? 1 : 0 }) } };
          const { ProjectsView } = await import('/js/projects.js');
          const view = new ProjectsView(); document.querySelector('main').append(view.el); view.start();
        </script>`);
      }
      const file = path.resolve(root, `.${new URL(req.url, 'http://127.0.0.1').pathname}`);
      if (!file.startsWith(`${root}${path.sep}`)) throw Error('Unexpected static path');
      const type = { '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' }[path.extname(file)];
      if (!type) { res.statusCode = 404; return res.end(); }
      res.setHeader('Content-Type', type);
      return res.end(await fs.readFile(file));
    } catch (err) {
      res.statusCode = 400;
      res.end(JSON.stringify({ error: err.message }));
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  t.after(() => new Promise((resolve) => { server.close(resolve); server.closeAllConnections(); }));
  const page = await browser.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(e.message));
  await page.goto(`http://127.0.0.1:${server.address().port}/`);
  return { page, sent, uploads, errors };
}

async function newPlc(page, name) {
  await page.getByRole('button', { name: 'Новый проект' }).first().click();
  await page.getByRole('radio', { name: /Только ПЛК/ }).click();
  await page.getByPlaceholder(/Название проекта/).fill(name);
  await page.getByRole('button', { name: 'Создать', exact: true }).click();
  await page.locator('.pj-intake[data-status="not_started"]').waitFor();
}

test('rendered upload → start → cards; cancel, repeat labels, stale sources, and missing-data recovery', {
  skip: (!backend || !browserModule) && 'Set SYSAI_INTAKE_TEST_SEED and SYSAI_INTAKE_TEST_PLAYWRIGHT for local Chromium',
}, async (t) => {
  const a = await installed(t);
  const { page, uploads, sent, errors } = await renderer(t, a);
  const status = (s) => page.locator(`.pj-intake[data-status="${s}"]`);
  const card = (id) => page.locator(`[data-unit="${id}"]`);
  const choose = (id, lang) => card(id).getByRole('button', { name: new RegExp(`^${lang}`) });
  const ide = (id, title) => card(id).getByRole('button', { name: new RegExp(`^${title}`) });
  const confirmIde = async (id, title) => {
    await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), ide(id, title).click()]);
    await ide(id, title).and(page.locator('[aria-pressed="true"]')).waitFor();
  };
  const hasText = async (locator, pattern) => assert.match(await locator.innerText(), pattern);
  const fixture = (name, sheets) => fs.writeFile(path.join(a.tmp, name), pdf(sheets)).then(() => path.join(a.tmp, name));
  const browse = () => page.getByTitle('Добавить файлы в материалы').click();
  const begin = () => page.getByRole('button', { name: 'Начать', exact: true }).click();
  await newPlc(page, 'Renderer mixed');
  assert.equal(await page.getByRole('button', { name: 'Начать', exact: true }).isDisabled(), true);
  await browse(); // File picker cancelled before adding materials.
  assert.equal(sent.filter((method) => method === 'add').length, 0);
  uploads.push([await fixture('mixed.pdf', mixed)]);
  await browse();
  await page.getByText('mixed.pdf', { exact: true }).waitFor();
  await begin();
  await status('needs_clarification').waitFor();
  await hasText(card('PLC1'), /Machine Expert/);
  await hasText(card('PLC2'), /Haiwell Happy/);
  assert.equal(await choose('PLC2', 'ST').isDisabled(), true);
  assert.equal(await choose('PLC2', 'LD').getAttribute('aria-pressed'), 'true');
  await card('PLC1').getByText('Модули · 2', { exact: true }).click();
  await hasText(card('PLC1').locator('details[open]'), /TM3DI16.*л\. 4/s);
  await card('PLC2').getByText('DO — дискретные выходы · 1', { exact: true }).click();
  await hasText(card('PLC2').locator('details[open]'), /Y0.*20KM1/s);
  assert.equal(await ide('PLC1', 'Haiwell Happy').isDisabled(), true);
  assert.equal(await ide('PLC2', 'Machine Expert').isDisabled(), true);
  assert.match(await ide('PLC1', 'Machine Expert').innerText(), /рекомендую/i);
  const beforeIde = sent.filter((method) => method === 'projects:intake-clarify').length;
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), ide('PLC1', 'Machine Expert').click()]);
  assert.equal(sent.filter((method) => method === 'projects:intake-clarify').length, beforeIde);
  assert.equal(await ide('PLC1', 'Machine Expert').getAttribute('aria-pressed'), 'false');
  await confirmIde('PLC1', 'Machine Expert');
  assert.match(await ide('PLC1', 'Machine Expert').innerText(), /подтверждено/i);
  assert.equal(await ide('PLC2', 'Haiwell Happy').getAttribute('aria-pressed'), 'false');
  await choose('PLC1', 'ST').click();
  await choose('PLC1', 'ST').and(page.locator('[aria-pressed="true"]')).waitFor();
  await status('needs_clarification').waitFor();
  await confirmIde('PLC2', 'Haiwell Happy');
  await status('ready').waitFor();
  const choiceWrites = sent.filter((method) => method === 'projects:intake-clarify').length;
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), choose('PLC1', 'LD').click()]);
  assert.equal(sent.filter((method) => method === 'projects:intake-clarify').length, choiceWrites);
  assert.equal(await choose('PLC1', 'ST').getAttribute('aria-pressed'), 'true');
  await page.getByTitle('К списку проектов').click();
  await page.getByText('Renderer mixed', { exact: true }).click();
  await status('ready').waitFor();
  assert.equal(await choose('PLC1', 'ST').getAttribute('aria-pressed'), 'true');
  assert.equal(await choose('PLC2', 'LD').getAttribute('aria-pressed'), 'true');
  assert.equal(await ide('PLC1', 'Machine Expert').getAttribute('aria-pressed'), 'true');
  assert.equal(await ide('PLC2', 'Haiwell Happy').getAttribute('aria-pressed'), 'true');
  const source = path.join(a.projects.dir('Renderer mixed'), 'materials', 'mixed.pdf');
  await fs.writeFile(source, pdf([mixed[1], mixed[0], ...mixed.slice(2)]));
  await page.getByTitle('Обновить', { exact: true }).click();
  await status('stale').waitFor();
  assert.equal(await page.locator('[data-unit]').count(), 0);
  await page.getByRole('button', { name: 'Повторить разбор', exact: true }).click();
  await status('needs_clarification').waitFor();
  assert.equal(await choose('PLC1', 'ST').getAttribute('aria-pressed'), 'false');
  assert.equal(await page.getByRole('button', { name: /^Machine Expert.*рекомендую/i }).count(), 1);
  assert.equal(await page.getByRole('button', { name: /^Haiwell Happy.*рекомендую/i }).count(), 1);
  assert.equal(await choose('PLC2', 'LD').getAttribute('aria-pressed'), 'true');

  await page.getByTitle('К списку проектов').click();
  await newPlc(page, 'Renderer repeated');
  const renamed = sheet('CABINET 1 LINE 10', 'TM241CE40T', 'I0', '20SQ1', 'Q0', '20KM1');
  uploads.push([await fixture('cabinet-first.pdf', [mixed[0]]), await fixture('cabinet-second.pdf', [renamed])]);
  await browse();
  await page.getByText('cabinet-second.pdf', { exact: true }).waitFor();
  await begin();
  await status('needs_clarification').waitFor();
  await hasText(status('needs_clarification'), /имя шкафа повторяется/);
  assert.equal(await page.locator('[data-unit]').count(), 2);
  const ids = await page.locator('[data-unit]').evaluateAll((nodes) => nodes.map((n) => n.dataset.unit));
  assert.equal(new Set(ids).size, 2);
  await hasText(card(ids[0]), /cabinet-first\.pdf/);
  await hasText(card(ids[1]), /cabinet-second\.pdf/);
  await choose(ids[0], 'LD').click();
  await choose(ids[0], 'LD').and(page.locator('[aria-pressed="true"]')).waitFor();
  assert.equal(await choose(ids[1], 'LD').getAttribute('aria-pressed'), 'false');
  await choose(ids[1], 'ST').click();
  await choose(ids[1], 'ST').and(page.locator('[aria-pressed="true"]')).waitFor();
  assert.equal(await choose(ids[0], 'LD').getAttribute('aria-pressed'), 'true');
  await status('needs_clarification').waitFor();

  await page.getByTitle('К списку проектов').click();
  await newPlc(page, 'Renderer missing');
  uploads.push([await fixture('no-io.pdf', [sheet('CABINET 1 LINE 10', 'TM241CE40T')])]);
  await browse();
  await page.getByText('no-io.pdf', { exact: true }).waitFor();
  await begin();
  await status('needs_clarification').waitFor();
  await hasText(card('PLC1'), /каналы PLC не найдены/);
  await choose('PLC1', 'LD').click();
  await choose('PLC1', 'LD').and(page.locator('[aria-pressed="true"]')).waitFor();
  await status('needs_clarification').waitFor();
  const replaced = path.join(a.projects.dir('Renderer missing'), 'materials', 'no-io.pdf');
  await fs.writeFile(replaced, pdf([mixed[0]]));
  await page.getByTitle('Обновить', { exact: true }).click();
  await status('stale').waitFor();
  await page.getByRole('button', { name: 'Повторить разбор', exact: true }).click();
  await status('needs_clarification').waitFor();
  await choose('PLC1', 'LD').click();
  await choose('PLC1', 'LD').and(page.locator('[aria-pressed="true"]')).waitFor();
  await confirmIde('PLC1', 'Machine Expert');
  await status('ready').waitFor();

  await page.getByTitle('К списку проектов').click();
  await newPlc(page, 'Renderer bus');
  uploads.push([await fixture('unordered-bus.pdf', [mixed[0], sheet('CABINET 1 LINE 10', 'TM3DI16', 'I7', '11SQ1')])]);
  await browse();
  await page.getByText('unordered-bus.pdf', { exact: true }).waitFor();
  await begin();
  await status('needs_clarification').waitFor();
  await card('PLC1').getByRole('button', { name: '+ TM3DI16', exact: true }).click();
  const save = card('PLC1').getByRole('button', { name: 'Сохранить порядок', exact: true });
  const beforeBus = sent.filter((method) => method === 'projects:intake-clarify').length;
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), save.click()]);
  assert.equal(sent.filter((method) => method === 'projects:intake-clarify').length, beforeBus);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), save.click()]);
  await card('PLC1').getByText('Модули · 1', { exact: true }).click();
  await hasText(card('PLC1').locator('details[open]'), /TM3DI16.*Уточнено инженером/s);

  await page.getByTitle('К списку проектов').click();
  await newPlc(page, 'Renderer missing tool');
  uploads.push([await fixture('with-cpu.pdf', [mixed[0]])]);
  await browse();
  await page.getByText('with-cpu.pdf', { exact: true }).waitFor();
  const drawingInstall = path.join(a.home, 'tools', 'drawing-kit');
  await fs.rename(drawingInstall, `${drawingInstall}.not-installed`);
  await begin();
  await page.getByRole('alert').filter({ hasText: /обновите инструменты plc-kit и drawing-kit/ }).waitFor();
  assert.equal(await page.locator('[data-unit]').count(), 0);
  await fs.rename(`${drawingInstall}.not-installed`, drawingInstall);
  await begin();
  await status('needs_clarification').waitFor();
  assert.equal(await page.getByRole('alert').count(), 0);
  assert.deepEqual(errors, []);
});

const bugryManifest = process.env.SYSAI_INTAKE_TEST_BUGRY_MANIFEST;
async function readyAfterWrite(page) {
  await page.locator('.pj-intake:has(button:text-is("Повторить разбор"):enabled)').waitFor();
}

test('real Bugry drawings render exact slots, printed wiring and isolated reviews and languages', {
  skip: (!backend || !browserModule || !bugryManifest) && 'Set the joined seed, Chromium and local Bugry manifest',
}, async (t) => {
  const a = await installed(t);
  const { page, uploads, errors } = await renderer(t, a);
  const gt = JSON.parse(await fs.readFile(bugryManifest));
  const files = gt.bugry_551_01.primary_intake_files.map((k) => gt.sources[k]);
  const sha256 = new Map();
  for (const f of files) {
    assert.equal(require('node:crypto').createHash('sha256').update(await fs.readFile(f.path)).digest('hex'), f.sha256);
    sha256.set(`materials/${path.basename(f.path)}`, f.sha256);
  }
  const name = 'Real fixture';
  const status = () => page.locator('.pj-intake[data-status="needs_clarification"]');
  const card = (id) => page.locator(`[data-unit="${id}"]`);
  const choose = (id, lang) => card(id).getByRole('button', { name: new RegExp(`^${lang}`) });
  await newPlc(page, name);
  uploads.push(files.map((f) => f.path));
  await page.getByTitle('Добавить файлы в материалы').click();
  await page.getByText(path.basename(files[0].path), { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Начать', exact: true }).click();
  await status().waitFor({ timeout: 60000 });
  await page.getByText(/Показаны только найденные записи/).waitFor();
  const first = (await a.info(name)).intake;
  assert.deepEqual(first.units.map((u) => u.controller_ref), ['A1', 'A2']);
  assert.equal(await page.locator('[data-unit]').count(), 2);
  for (const u of first.units) {
    const rendered = card(u.id);
    assert.match(await rendered.innerText(), /Machine Expert/);
    assert.equal(u.evidence.modules.length, 7);
    const modules = rendered.locator('details').filter({ has: page.getByText(`Ссылки на позиции модулей в схеме · ${u.evidence.module_observations.length}`, { exact: true }) });
    await modules.locator('summary').click();
    const exactSlots = u.evidence.module_observations.filter((r) => r.association === 'ruled_block');
    assert.deepEqual([...new Set(exactSlots.map((r) => r.slot))].sort(), [1, 2, 3, 4, 5, 6, 7]);
    for (const r of exactSlots) {
      assert.equal(r.owner, u.controller_ref);
      assert.equal(r.source.sha256, sha256.get(r.source.file));
      const text = await modules.locator('li').filter({ hasText: `${r.ref} · ${r.model}` })
        .filter({ hasText: `л. ${r.page} · SHA-256:` }).first().innerText();
      assert.ok(text.includes(`л. ${r.page} · SHA-256: ${r.source.sha256}`));
    }
    const di = rendered.locator('details').filter({ has: page.getByText(/^DI — дискретные входы · /) });
    await di.locator('summary').click();
    const rows = u.evidence.wiring_rows;
    assert.ok(rows.length > 100);
    for (const r of rows) {
      assert.equal(r.owner, u.controller_ref);
      assert.equal(r.source.sha256, sha256.get(r.source.file));
      assert.deepEqual(r.source.pages, [r.page]);
    }
    const r = rows.find((r) => r.group === 'di' && r.caption && r.wire);
    const visible = di.locator('li').filter({ hasText: r.caption }).filter({ hasText: r.wire })
      .filter({ hasText: `л. ${r.page} · SHA-256: ${r.source.sha256}` }).first();
    await visible.waitFor();
    assert.match(await visible.innerText(), /строка таблицы схемы/);
  }
  const [a1, a2] = first.units;
  const cpuUnit = first.units.find((u) => u.intake_questions.some((q) => q.expected_cpu));
  const cpuQuestion = cpuUnit.intake_questions.find((q) => q.expected_cpu);
  const cpuButton = card(cpuUnit.id).getByRole('button', { name: `Подтвердить модель: ${cpuQuestion.expected_cpu}`, exact: true });
  assert.throws(() => a.clarify(name, { unit: cpuUnit.id, snapshot: first.snapshot,
    answers: { question: cpuQuestion.key, answer: '--help' } }), /Выберите язык/);
  await assert.rejects(a.clarify(name, { unit: cpuUnit.id, snapshot: first.snapshot,
    answers: { question: cpuQuestion.key, answer: 'TM241CE24T' } }), /модель/);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), cpuButton.click()]);
  assert.deepEqual((await a.info(name)).intake, first);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), cpuButton.click()]);
  const confirmedCpu = card(cpuUnit.id).getByText(`Модель подтверждена инженером: ${cpuQuestion.expected_cpu}`, { exact: true });
  await confirmedCpu.waitFor();
  const afterCpu = (await a.info(name)).intake;
  assert.deepEqual(afterCpu.units.filter((u) => u.evidence.controller_review).map((u) => u.id), [cpuUnit.id]);
  const review = a1.intake_questions.find((q) => q.key.startsWith('module-review:'));
  const ordered = [...review.expected_models];
  const last = ordered.length - 1;
  [ordered[0], ordered[last]] = [ordered[last], ordered[0]];
  assert.notDeepEqual(ordered, review.expected_models);
  await assert.rejects(a.clarify(name, { unit: a1.id, snapshot: afterCpu.snapshot,
    answers: { question: review.key, answer: ordered } }), /порядок моделей противоречит/);
  assert.deepEqual((await a.info(name)).intake, afterCpu);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()),
    card(a1.id).getByRole('button', { name: 'Подтвердить порядок по схеме', exact: true }).click()]);
  assert.deepEqual((await a.info(name)).intake, afterCpu);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()),
    card(a1.id).getByRole('button', { name: 'Подтвердить порядок по схеме', exact: true }).click()]);
  await card(a1.id).getByText('Порядок модулей сверен со схемой.').waitFor();
  assert.equal((await a.info(name)).intake.units[1].evidence.modules_reviewed, false);
  const meIde = (id) => card(id).getByRole('button', { name: /^Machine Expert/ });
  for (const u of [a1, a2]) {
    await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), meIde(u.id).click()]);
    await meIde(u.id).and(page.locator('[aria-pressed="true"]')).waitFor();
  }
  await choose(a1.id, 'ST').click();
  await choose(a1.id, 'ST').and(page.locator('[aria-pressed="true"]')).waitFor();
  assert.equal(await choose(a2.id, 'ST').getAttribute('aria-pressed'), 'false');
  await choose(a2.id, 'LD').click();
  await choose(a2.id, 'LD').and(page.locator('[aria-pressed="true"]')).waitFor();
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await status().waitFor();
  assert.equal(await choose(a1.id, 'ST').getAttribute('aria-pressed'), 'true');
  assert.equal(await choose(a2.id, 'LD').getAttribute('aria-pressed'), 'true');
  await card(a1.id).getByText('Порядок модулей сверен со схемой.').waitFor();
  assert.equal(await meIde(a1.id).getAttribute('aria-pressed'), 'true');
  assert.equal(await meIde(a2.id).getAttribute('aria-pressed'), 'true');
  assert.deepEqual((await a.info(name)).intake.units.map((u) => [u.ide, u.language]),
    [['machine_expert', 'st'], ['machine_expert', 'ld']]);
  const form = (u) => card(u.id).locator('.pj-intake-ownership');
  const submitMapping = async (u, cabinet, line, accept = true) => {
    await form(u).getByLabel('Физический шкаф').fill(cabinet);
    await form(u).getByLabel('Линия', { exact: true }).fill(line);
    await Promise.all([page.waitForEvent('dialog').then((d) => accept ? d.accept() : d.dismiss()),
      form(u).getByRole('button', { name: 'Подтвердить шкаф и линию' }).click()]);
  };
  const beforeMapping = (await a.info(name)).intake;
  assert.throws(() => a.clarify(name, { unit: a1.id, snapshot: beforeMapping.snapshot,
    answers: { cabinet_id: 'Bad\nName', line_id: 'A' } }), /Выберите язык, среду/);
  await submitMapping(a1, 'QA <Шкаф A>', 'Тестовая линия A', false);
  assert.deepEqual((await a.info(name)).intake, beforeMapping);
  await submitMapping(a1, 'QA <Шкаф A>', 'Тестовая линия A');
  const a1Mapping = card(a1.id).getByText('Подтверждено инженером: шкаф QA <Шкаф A> · линия Тестовая линия A', { exact: true });
  await a1Mapping.waitFor();
  assert.match(await a1Mapping.innerHTML(), /&lt;Шкаф A&gt;/);
  assert.match(await card(a1.id).locator('.pj-intake-source').first().innerText(), /Позиция: A1$/);
  const savedA1 = (await a.info(name)).intake;
  assert.equal(savedA1.units[0].evidence.ownership.kind, 'engineer_confirmation');
  await submitMapping(a2, 'qa <шкаф a>', 'Тестовая линия B');
  await page.getByRole('alert').filter({ hasText: 'имя шкафа уже используется другим PLC' }).waitFor();
  assert.deepEqual((await a.info(name)).intake, savedA1);
  await submitMapping(a2, 'QA Шкаф B', 'Тестовая линия B');
  const a2Mapping = card(a2.id).getByText('Подтверждено инженером: шкаф QA Шкаф B · линия Тестовая линия B', { exact: true });
  await a2Mapping.waitFor();
  for (const u of (await a.info(name)).intake.units) {
    for (const q of u.intake_questions) {
      const label = q.expected_cpu ? `Подтвердить модель: ${q.expected_cpu}`
        : q.expected_models ? 'Подтвердить порядок по схеме' : '';
      if (!label) continue;
      const button = card(u.id).getByRole('button', { name: label, exact: true });
      await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), button.click()]);
      await button.waitFor({ state: 'detached' });
    }
  }
  await readyAfterWrite(page);
  const hardwareReviewed = (await a.info(name)).intake;
  const graph = hardwareReviewed.mechanism_ownership;
  const expectedStatus = graph?.questions.length ? 'needs_clarification' : 'ready';
  const ready = page.locator(`.pj-intake[data-status="${expectedStatus}"]`);
  await ready.waitFor();
  if (graph) {
    for (const unit of [a1, a2]) {
      const owned = graph.signals.filter((s) => s.unit === unit.id);
      assert.ok(owned.length, `No source-owned signals rendered for ${unit.id}`);
      // Scope to the exact section, not its enclosing card.
      const section = card(unit.id).getByText(/^Сигналы этого PLC · /).locator('..');
      await section.locator('summary').first().click();
      await section.locator('li').first().locator('summary').click();
      const first = owned[0].sources[0];
      assert.match(first.sha256, /^[a-f0-9]{64}$/);
      assert.ok(first.page || first.pages?.length);
      await section.getByText(new RegExp(first.sha256)).first().waitFor();
    }
  }
  await ready.getByText(/Это не подтверждение готовности программы или оборудования/).waitFor();
  await ready.getByText(/Показаны только найденные записи/).waitFor();
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await ready.waitFor();
  await a1Mapping.waitFor();
  await a2Mapping.waitFor();
  await confirmedCpu.waitFor();
  const mapped = (await a.info(name)).intake;
  assert.equal(mapped.status, expectedStatus);
  assert.ok(mapped.questions.every((q) => q.kind === 'mechanism_ownership'));
  assert.deepEqual(mapped.units.map((u) => [u.cabinet_id, u.line_id, u.ide, u.language]),
    [['QA <Шкаф A>', 'Тестовая линия A', 'machine_expert', 'st'], ['QA Шкаф B', 'Тестовая линия B', 'machine_expert', 'ld']]);
  if (process.env.SYSAI_INTAKE_TEST_SCREENSHOT) await page.screenshot({ path: process.env.SYSAI_INTAKE_TEST_SCREENSHOT, fullPage: true });
  await fs.appendFile(path.join(a.projects.dir(name), 'materials', path.basename(files[0].path)), '\n');
  await page.getByTitle('Обновить', { exact: true }).click();
  await page.locator('.pj-intake[data-status="stale"]').waitFor();
  assert.equal(await page.locator('[data-unit]').count(), 0);
  await assert.rejects(a.clarify(name, { unit: a1.id, snapshot: mapped.snapshot,
    answers: { cabinet_id: 'Other cabinet', line_id: 'Other line' } }), /устарел/);
  assert.deepEqual(errors, []);
});

test('source-bound signal choices use actual IPC and render separately on repeated-label PLC cards', {
  skip: (!backend || !existsSync(path.join(kitPath, 'plc-kit', 'plcownership.py')) || !browserModule) && 'Requires joined ownership seed and local Chromium',
}, async (t) => {
  const a = await installed(t);
  const { page, sent, uploads, errors } = await renderer(t, a);
  const name = 'Repeated signal labels';
  const lines = [100, 132, 152, 172, 192].map((y) => [100, y, 400, y]).concat([100, 153, 212, 400].map((x) => [x, 100, x, 192]));
  const file = path.join(a.tmp, 'Two PLCs.pdf');
  const sheets = ['A1', 'A2'].map((ref) => [[111, 94, ref === "A1" ? "A3" : `${ref}.1`], [108, 119, 'Pin'], [163, 119, 'Wire'], [224, 119, 'Comment'],
      [115, 148, 'I0'], [160, 148, '2-1X0'], [225, 148, 'Local stop position 101'],
      [115, 168, 'I1'], [160, 168, '2-1X1'], [225, 168, 'Control system power'], [560, 200, ref], [565, 217, ref === 'A1' ? 'TM241CE40T' : 'T60S0T'],
      ...(ref === 'A1' ? [[115, 188, 'A\\(I2+\\)'], [160, 188, '2-1X2'], [225, 188, 'Analog system power']] : []),
      [550, 80, 'Electrical equipment installation wiring diagram'], [900, 790, ref === 'A1' ? 'CABINET 1 LINE 10' : 'CABINET 2 LINE 20']]);
  await fs.writeFile(file, pdf(sheets, lines));
  await newPlc(page, name);
  uploads.push([file]);
  await page.getByTitle('Добавить файлы в материалы').click();
  await page.getByText('Two PLCs.pdf', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Начать', exact: true }).click();
  await page.locator('.pj-intake[data-status="needs_clarification"]').waitFor();
  const read = async () => (await a.info(name)).intake;
  const initial = await read();
  assert.equal(initial.units.length, 2);
  const graph = initial.mechanism_ownership;
  const repeated = graph.signals.filter((s) => s.caption === 'Control system power');
  assert.equal(repeated.length, 2);
  assert.notEqual(repeated[0].id, repeated[1].id);
  const q = graph.questions.find((x) => x.key.startsWith('signal-unit:') && x.subject === repeated[0].id);
  assert.ok(q, JSON.stringify(graph.questions));
  const chosen = q.choices.find((x) => x.id === initial.units.find((u) => u.controller === 'T60S0T').id);
  assert.ok(chosen);
  const card = (unit) => page.locator(`[data-unit="${unit}"]`);
  const item = card(q.unit).locator(`[data-review="${q.key}"]`);
  const open = async (label, unit = q.unit) => {
    const summary = card(unit).getByText(new RegExp(`^${label} · `));
    if (!(await summary.evaluate((el) => el.parentElement.open))) await summary.click();
  };
  const writes = () => sent.filter((method) => method === 'projects:intake-clarify').length;
  await open('Неуточнённые связи');
  const confirm = item.getByRole('button', { name: 'Подтвердить связь' });
  assert.ok(await confirm.isDisabled());
  await item.locator('select').selectOption(chosen.id);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), confirm.click()]);
  assert.equal(writes(), 0);
  assert.equal((await read()).snapshot, initial.snapshot);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), confirm.click()]);
  await confirm.waitFor({ state: 'detached' });
  let current = await read();
  assert.ok(current.mechanism_ownership.reviews.some((r) => r.key === q.key && r.answer === chosen.id));
  assert.deepEqual(current.mechanism_ownership.signals.find((s) => s.id === repeated[1].id), repeated[1]);
  if (/signal-channel:/.test(await fs.readFile(path.join(kitPath, 'plc-kit', 'plcownership.py'), 'utf8'))) {
    const system = current.mechanism_ownership.questions.find((r) => r.key === `signal-mechanism:${q.subject}`);
    assert.ok(system.choices.some((c) => c.id === 'not_mechanism'));
    await a.clarify(name, { unit: system.unit, snapshot: current.snapshot, answers: { question: system.key, answer: 'not_mechanism' } });
    current = await read();
    const address = current.mechanism_ownership.questions.find((r) => r.key === `signal-channel:${q.subject}`);
    assert.ok(address?.choices.length, JSON.stringify({ address, signal: current.mechanism_ownership.signals.find((s) => s.id === q.subject), unit: current.units.find((u) => u.id === q.unit).controller }));
    const addrItem = card(address.unit).locator(`[data-review="${address.key}"]`);
    await page.getByTitle('К списку проектов').click();
    await page.getByText(name, { exact: true }).click();
    await open('Неуточнённые связи', address.unit);
    await addrItem.getByText('Подтвердите адрес IDE для контакта по схеме', { exact: true }).waitFor();
    assert.equal(await addrItem.locator('select').inputValue(), '');
    const addressId = address.choices[0].id;
    assert.throws(() => a.clarify(name, { unit: address.unit, snapshot: current.snapshot,
      answers: { question: address.key, answer: '2-1X1' } }), /ответ из карточки/);
    await assert.rejects(a.clarify(name, { unit: address.unit, snapshot: current.snapshot,
      answers: { question: address.key, answer: 'X9999' } }), /допустимый/);
    const saveAddress = addrItem.getByRole('button', { name: 'Подтвердить связь' });
    await addrItem.locator('select').selectOption(addressId);
    await Promise.all([page.waitForEvent('dialog').then(async (d) => { assert.ok(d.message().includes(addressId)); await d.accept(); }), saveAddress.click()]);
    await saveAddress.waitFor({ state: 'detached' });
    await readyAfterWrite(page);
    current = await read();
    const signal = current.mechanism_ownership.signals.find((s) => s.id === q.subject);
    assert.equal(signal.ide_channel, addressId);
    assert.equal(signal.channel_basis, 'engineer_confirmation');
    await page.getByTitle('К списку проектов').click();
    await page.getByText(name, { exact: true }).click();
    await card(address.unit).getByText(/^Сигналы этого PLC · /).click();
    await card(address.unit).getByText(`Адрес IDE: ${addressId} (подтверждён инженером)`, { exact: false }).waitFor();

    const analog = current.mechanism_ownership.signals.find((s) => s.caption === 'Analog system power');
    assert.equal(analog?.group, 'ai');
    const analogUnit = current.units.find((u) => u.id !== address.unit).id;
    const otherBefore = current.units.find((u) => u.id === address.unit);
    const ownerReview = current.mechanism_ownership.questions.find((r) => r.key === `signal-unit:${analog.id}`);
    current = await a.clarify(name, { unit: ownerReview.unit, snapshot: current.snapshot,
      answers: { question: ownerReview.key, answer: analogUnit } });
    const roleReview = current.mechanism_ownership.questions.find((r) => r.key === `signal-mechanism:${analog.id}`);
    current = await a.clarify(name, { unit: analogUnit, snapshot: current.snapshot,
      answers: { question: roleReview.key, answer: 'not_mechanism' } });
    const analogAddress = current.mechanism_ownership.questions.find((r) => r.key === `signal-channel:${analog.id}`);
    assert.equal(analogAddress.unit, analogUnit);
    assert.deepEqual(analogAddress.choices, []);
    assert.equal(current.status, 'needs_clarification');
    assert.deepEqual(current.units.find((u) => u.id === address.unit), otherBefore);
    await page.getByTitle('К списку проектов').click();
    await page.getByText(name, { exact: true }).click();
    const countBefore = writes();
    await open('Неуточнённые связи', analogUnit);
    const analogItem = card(analogUnit).locator(`[data-review="${analogAddress.key}"]`);
    await analogItem.getByText('Нет подтверждаемого адреса IDE: уточните адрес контакта в исходных документах и повторите разбор.').waitFor();
    assert.equal(await analogItem.locator('button, input, select').count(), 0);
    await card(address.unit).getByText(/^Сигналы этого PLC · /).click();
    await card(address.unit).getByText(`Адрес IDE: ${addressId} (подтверждён инженером)`, { exact: false }).waitFor();
    assert.equal(await card(address.unit).locator(`[data-review="${analogAddress.key}"]`).count(), 0);
    assert.equal(writes(), countBefore);
    assert.equal((await read()).snapshot, current.snapshot);
  }
  const other = initial.units.find((u) => u.id !== q.unit).id;
  await assert.rejects(a.clarify(name, { unit: other, snapshot: current.snapshot, answers: { question: q.key, answer: null } }), /другому/);
  await assert.rejects(a.clarify(name, { unit: q.unit, snapshot: current.snapshot, answers: { question: q.key, answer: 'PLC99' } }), /допустимый/);
  assert.throws(() => a.clarify(name, { unit: q.unit, snapshot: current.snapshot, answers: { question: q.key, answer: 17 } }), /ответ из карточки/);
  assert.equal((await read()).snapshot, current.snapshot);
  await assert.rejects(a.clarify(name, { unit: q.unit, snapshot: initial.snapshot, answers: { question: q.key, answer: null } }), /устарел/);
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await open('Подтверждённые связи');
  await item.getByText(/Подтверждено инженером/).waitFor();
  const alternative = q.choices.find((c) => c.id !== chosen.id);
  assert.ok(alternative, 'Expected a second eligible PLC from the same source');
  {
    await item.locator('select').selectOption(alternative.id);
    await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), item.getByRole('button', { name: 'Изменить подтверждение' }).click()]);
    await item.getByText(/Подтверждено инженером/).waitFor({ state: 'hidden' });
    assert.ok((await read()).mechanism_ownership.reviews.some((r) => r.key === q.key && r.answer === alternative.id));
    await open('Подтверждённые связи');
  }
  const remove = item.getByRole('button', { name: 'Снять подтверждение' });
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), remove.click()]);
  await remove.waitFor({ state: 'detached' });
  current = await read();
  assert.ok(current.mechanism_ownership.questions.some((r) => r.key === q.key));
  await fs.appendFile(path.join(a.projects.dir(name), 'materials', 'Two PLCs.pdf'), '\n');
  await page.getByTitle('Обновить', { exact: true }).click();
  await page.locator('.pj-intake[data-status="stale"]').waitFor();
  assert.equal(await page.locator('[data-review]').count(), 0);
  assert.deepEqual(errors, []);
});

test('behavior review starts from document evidence without an automatic variant', {
  skip: (!backend || !existsSync(path.join(kitPath, 'plc-kit', 'plcbehavior.py')) || !browserModule) && 'Requires joined behavior seed and local Chromium',
}, async (t) => {
  const a = await installed(t);
  const { page, sent, uploads, errors } = await renderer(t, a);
  const name = 'Mechanism behavior';
  const lines = [100, 132, 152, 172, 192].map((y) => [100, y, 400, y]).concat([100, 153, 212, 400].map((x) => [x, 100, x, 192]));
  const file = path.join(a.tmp, 'Behavior evidence.pdf');
  const sheets = ['A1', 'A2'].map((ref, i) => [[111, 94, i === 0 ? 'A3' : 'A2.1'],
    [108, 119, 'Pin'], [163, 119, 'Wire'], [224, 119, 'Comment'],
    [115, 148, 'I0'], [160, 148, '2-1X0'], [225, 148, `Bucket elevator local stop \\(pos. ${101 + i}\\)`],
    [115, 168, 'I1'], [160, 168, '2-1X1'], [225, 168, 'Control system power'],
    [560, 200, ref], [565, 217, i === 0 ? 'TM241CE40T' : 'T60S0T'],
    [550, 80, 'Electrical equipment installation wiring diagram'], [900, 790, i === 0 ? 'CABINET 1 LINE 10' : 'CABINET 2 LINE 20']]);
  await fs.writeFile(file, pdf(sheets, lines));
  await newPlc(page, name);
  uploads.push([file]);
  await page.getByTitle('Добавить файлы в материалы').click();
  await page.getByText('Behavior evidence.pdf', { exact: true }).waitFor();
  await page.getByRole('button', { name: 'Начать', exact: true }).click();
  await page.locator('.pj-intake[data-status="needs_clarification"]').waitFor();
  const read = async () => (await a.info(name)).intake;
  let initial = await read();
  assert.equal(initial.units.length, 2);
  for (const position of ['101', '102']) {
    const { signals, questions, mechanisms } = initial.mechanism_ownership;
    const signal = signals.find((item) => item.position_literals.includes(position));
    const unit = initial.units.find((item) => item.controller === (position === '101' ? 'TM241CE40T' : 'T60S0T')).id;
    const unitQuestion = questions.find((item) => item.key === `signal-unit:${signal.id}`);
    await a.clarify(name, { unit: unitQuestion.unit, snapshot: initial.snapshot, answers: { question: unitQuestion.key, answer: unit } });
    initial = await read();
    const link = initial.mechanism_ownership.questions.find((item) => item.key === `signal-mechanism:${signal.id}`);
    if (link) {
      const mechanism = mechanisms.find((item) => item.position === position);
      assert.ok(link.choices.some((choice) => choice.id === mechanism.id));
      await a.clarify(name, { unit: link.unit, snapshot: initial.snapshot, answers: { question: link.key, answer: mechanism.id } });
      initial = await read();
    }
  }
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  const graph = initial.mechanism_ownership;
  const q = graph.behaviors.questions.find((item) => item.key.startsWith('behavior-contract:') && item.choices.length > 1);
  assert.ok(q, JSON.stringify(graph));
  const card = page.locator(`[data-unit="${q.unit}"]`);
  const review = card.locator(`[data-review="${q.key}"]`);
  await card.getByText(/^Уточнить поведение · /).click();
  assert.equal(await review.locator('select').inputValue(), '');
  const button = review.getByRole('button', { name: 'Подтвердить выбор' });
  assert.ok(await button.isDisabled());
  await review.locator('select').selectOption(q.choices[0].id);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), button.click()]);
  assert.equal(sent.filter((method) => method === 'projects:intake-clarify').length, 0);
  assert.equal((await read()).snapshot, initial.snapshot);
  const alternate = graph.behaviors.questions.find((item) => item.key.startsWith('behavior-contract:') && item.unit !== q.unit);
  assert.ok(alternate);
  const answer = q.choices[0].id;
  assert.throws(() => a.clarify(name, { unit: q.unit, snapshot: initial.snapshot,
    answers: { question: q.key, answer: ['not-a-contract'] } }), /ответ из карточки/);
  await assert.rejects(a.clarify(name, { unit: alternate.unit, snapshot: initial.snapshot,
    answers: { question: q.key, answer } }));
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), button.click()]);
  await button.waitFor({ state: 'detached' });
  let current = await read();
  assert.ok(current.mechanism_ownership.behaviors.reviews.some((item) => item.key === q.key && item.answer === answer));
  assert.deepEqual(current.mechanism_ownership.behaviors.questions.find((item) => item.key === alternate.key), alternate);
  const blocked = current.mechanism_ownership.behaviors.questions.find((item) => item.unit === q.unit && !item.choices.length);
  assert.ok(blocked);
  await card.getByText(/^Уточнить поведение · /).click();
  const blockedItem = card.locator(`[data-review="${blocked.key}"]`);
  await blockedItem.getByText('Разрешить выбором нельзя: уточните документы и повторите разбор.').waitFor();
  assert.equal(await blockedItem.locator('select, button').count(), 0);
  const optional = current.mechanism_ownership.behaviors.questions.find((item) => item.key === `behavior-dependencies:${q.subject}`);
  assert.ok(optional?.choices.some((choice) => choice.id === 'none'));
  const dependency = card.locator(`[data-review="${optional.key}"]`);
  assert.equal(await dependency.locator('select').inputValue(), '');
  await dependency.locator('select').selectOption('none');
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), dependency.getByRole('button', { name: 'Подтвердить выбор' }).click()]);
  await dependency.waitFor({ state: 'detached' });
  const declared = await read();
  const behavior = declared.mechanism_ownership.behaviors.rows.find((row) => row.source_mechanism_id === q.subject);
  assert.equal(behavior.dependencies.status, 'none_declared');
  assert.equal(behavior.generation_allowed, false);
  await card.getByText(/^Поведение механизмов · /).click();
  await card.getByText('Инженер подтвердил отсутствие зависимостей для этого PLC.').waitFor();
  await card.getByText('Стиль не подтверждён.', { exact: true }).waitFor();

  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await card.getByText(/^Подтверждения поведения · /).click();
  assert.equal(await review.locator('select').inputValue(), answer);
  const otherAnswer = q.choices[1].id;
  await review.locator('select').selectOption(otherAnswer);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), review.getByRole('button', { name: 'Изменить подтверждение' }).click()]);
  await review.waitFor({ state: 'detached' });
  current = await read();
  assert.ok(current.mechanism_ownership.behaviors.reviews.some((item) => item.key === q.key && item.answer === otherAnswer));
  await card.getByText(/^Подтверждения поведения · /).click();
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), review.getByRole('button', { name: 'Снять подтверждение' }).click()]);
  await review.waitFor({ state: 'detached' });
  const reopened = await read();
  assert.ok(reopened.mechanism_ownership.behaviors.questions.some((item) => item.key === q.key));
  await assert.rejects(a.clarify(name, { unit: q.unit, snapshot: initial.snapshot,
    answers: { question: q.key, answer } }), /устарел/);
  assert.deepEqual(errors, []);
});

function withFixtureEnvironment(t, environment) {
  for (const [key, value] of Object.entries(environment)) {
    const previous = process.env[key];
    process.env[key] = value;
    t.after(() => { if (previous === undefined) delete process.env[key]; else process.env[key] = previous; });
  }
}

test('trusted style review survives reopening and retracts on its own PLC card', {
  skip: (!browserModule || !existsSync(path.resolve(kitPath, '../../tests/test_plc_implementation_plan.py'))
    || !existsSync(path.join(kitPath, 'plc-kit', 'plcbehavior_evidence.py'))) && 'Requires joined managed catalog seed and local Chromium',
}, async (t) => {
  const a = await installed(t);
  const name = 'Trusted synthetic style';
  const project = await a.projects.create(name, 'plc');
  await material(a, name, 'mixed.pdf', pdf(mixed));
  const fixture = JSON.parse(execFileSync(python, [path.join(__dirname, 'fixtures/plc-behavior.py'),
    path.resolve(kitPath, '../../tests'), project.path, a.tmp], { encoding: 'utf8' }));
  withFixtureEnvironment(t, fixture.environment);
  const { page, errors } = await renderer(t, a);
  const read = async () => (await a.info(name)).intake;
  const first = await read();
  const other = first.units.find((item) => item.id !== fixture.unit);
  assert.ok(other);
  await page.getByText(name, { exact: true }).click();
  const card = page.locator(`[data-unit="${fixture.unit}"]`);
  const otherCard = page.locator(`[data-unit="${other.id}"]`);
  const open = (label, target = card) => target.getByText(new RegExp(`^${label} · `)).click();
  const find = (view, prefix) => view.mechanism_ownership.behaviors.questions.find((item) => item.unit === fixture.unit && item.key.startsWith(prefix));
  const answer = async (question, value) => {
    assert.ok(question?.choices.some((choice) => choice.id === value), JSON.stringify(question));
    await open('Уточнить поведение');
    const item = card.locator(`[data-review="${question.key}"]`);
    assert.equal(await item.locator('select').inputValue(), '');
    await item.locator('select').selectOption(value);
    await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), item.getByRole('button', { name: 'Подтвердить выбор' }).click()]);
    await item.waitFor({ state: 'detached' });
    await readyAfterWrite(page);
    return read();
  };
  const contract = find(first, 'behavior-contract:');
  let view = await answer(contract, contract.choices[0].id);
  const style = find(view, 'behavior-style:');
  assert.ok(style, JSON.stringify({ status: view.status, graph: view.mechanism_ownership.behaviors, ui: await card.innerText() }));
  assert.deepEqual(style.choices.map((choice) => choice.label), ['noria:ordinary-style:3', 'noria:ordinary-style:4']);
  view = await answer(style, style.choices[0].id);
  const role = find(view, 'behavior-role:');
  const roleId = role.key.split(':')[1];
  view = await answer(role, fixture.signals[roleId]);
  for (let next = find(view, 'behavior-role:'); next; next = find(view, 'behavior-role:')) {
    view = await answer(next, fixture.signals[next.key.split(':')[1]]);
  }
  assert.equal(Object.keys(fixture.signals).length, 9);
  const row = view.mechanism_ownership.behaviors.rows.find((item) => item.source_mechanism_id === fixture.mechanism);
  assert.equal(row.style.record.revision, 3);
  assert.deepEqual(Object.fromEntries(row.bindings.map((binding) => [binding.role, binding.signal])), fixture.signals);
  for (const binding of row.bindings) {
    assert.equal(binding.polarity, fixture.polarities[binding.role]);
    assert.deepEqual(binding.polarity_provenance, { kind: 'pinned_operator_evidence',
      project_evidence_sha256: fixture.environment.SYSAI_PLC_PROJECT_EVIDENCE_SHA256 });
  }
  assert.equal(row.generation_allowed, false);
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await open('Поведение механизмов');
  await card.getByText('Стиль подтверждён инженером: noria · ordinary-style · ревизия 3').waitFor();
  await open('Назначения сигналов');
  await card.getByText(new RegExp(roleId)).waitFor();
  for (const binding of row.bindings) {
    await card.getByText(`${binding.role} ·`, { exact: false })
      .filter({ hasText: `полярность: ${binding.polarity} (по закреплённым данным проекта)` }).waitFor();
  }
  await open('Подтверждения поведения', otherCard);
  assert.equal(await otherCard.locator(`[data-review="${style.key}"]`).count(), 0);
  await open('Подтверждения поведения');
  const saved = card.locator(`[data-review="${style.key}"]`);
  assert.equal(await saved.locator('select').inputValue(), style.choices[0].id);
  const edit = saved.getByRole('button', { name: 'Изменить подтверждение' });
  assert.ok(await edit.isDisabled());
  await saved.locator('select').selectOption(style.choices[1].id);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), edit.click()]);
  assert.equal((await read()).snapshot, view.snapshot);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), edit.click()]);
  await saved.waitFor({ state: 'detached' });
  await readyAfterWrite(page);
  await open('Поведение механизмов');
  await card.getByText('Стиль подтверждён инженером: noria · ordinary-style · ревизия 4').waitFor();
  await open('Подтверждения поведения');
  assert.equal(await saved.locator('select').inputValue(), style.choices[1].id);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), saved.getByRole('button', { name: 'Снять подтверждение' }).click()]);
  await saved.waitFor({ state: 'detached' });
  await readyAfterWrite(page);
  const cleared = await read();
  assert.ok(find(cleared, 'behavior-style:'));
  assert.deepEqual(cleared.units.find((item) => item.id === other.id), other);
  assert.deepEqual(errors, []);
});

test('required dependency review offers exactly the documented same-PLC target', {
  skip: (!browserModule || !existsSync(path.resolve(kitPath, '../../tests/test_plc_source_behavior.py'))
    || !existsSync(path.join(kitPath, 'plc-kit', 'plcbehavior_evidence.py'))) && 'Requires joined managed dependency fixture and local Chromium',
}, async (t) => {
  const a = await installed(t);
  const name = 'Trusted synthetic dependency';
  const project = await a.projects.create(name, 'plc');
  const fixture = JSON.parse(execFileSync(python, [path.join(__dirname, 'fixtures/plc-behavior.py'),
    path.resolve(kitPath, '../../tests'), project.path, 'dependency'], { encoding: 'utf8' }));
  withFixtureEnvironment(t, fixture.environment);
  const { page, errors } = await renderer(t, a);
  const read = async () => (await a.info(name)).intake;
  const initial = await read();
  const other = initial.units.find((unit) => unit.id !== fixture.unit);
  assert.ok(other);
  const graph = (view) => view.mechanism_ownership.behaviors;
  const key = fixture.key;
  const target = fixture.mids['102'];
  const q = graph(initial).questions.find((item) => item.key === key);
  assert.deepEqual(q.choices.map((choice) => choice.id), [target]);
  assert.ok(q.choices[0].sources.length);
  await assert.rejects(a.clarify(name, { unit: other.id, snapshot: initial.snapshot,
    answers: { question: key, answer: target } }));
  await assert.rejects(a.clarify(name, { unit: fixture.unit, snapshot: initial.snapshot,
    answers: { question: key, answer: fixture.mids['101'] } }));
  await page.getByText(name, { exact: true }).click();
  const card = page.locator(`[data-unit="${fixture.unit}"]`);
  const neighbor = page.locator(`[data-unit="${other.id}"]`);
  const open = (label, selected = card) => selected.getByText(new RegExp(`^${label} · `)).click();
  const item = card.locator(`[data-review="${key}"]`);
  await open('Уточнить поведение');
  assert.deepEqual(await item.locator('option').evaluateAll((nodes) => nodes.map((node) => node.value)), ['', target]);
  const pick = item.getByRole('button', { name: 'Подтвердить выбор' });
  assert.ok(await pick.isDisabled());
  await item.locator('select').selectOption(target);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), pick.click()]);
  assert.equal((await read()).snapshot, initial.snapshot);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), pick.click()]);
  await item.waitFor({ state: 'detached' });
  await readyAfterWrite(page);
  const confirmed = await read();
  assert.equal(graph(confirmed).reviews.find((review) => review.key === key).answer, target);
  await page.getByTitle('К списку проектов').click();
  await page.getByText(name, { exact: true }).click();
  await open('Поведение механизмов');
  await open('Подтверждённые зависимости');
  await card.locator('summary').filter({ hasText: /^Подтверждённые зависимости · 1$/ })
    .locator('..').getByText(/Позиция 102/).waitFor();
  await open('Подтверждения поведения', neighbor);
  assert.equal(await neighbor.locator(`[data-review="${key}"]`).count(), 0);
  await open('Подтверждения поведения');
  assert.equal(await item.locator('select').inputValue(), target);
  assert.ok(await item.getByRole('button', { name: 'Изменить подтверждение' }).isDisabled());
  const retract = item.getByRole('button', { name: 'Снять подтверждение' });
  await Promise.all([page.waitForEvent('dialog').then((d) => d.dismiss()), retract.click()]);
  assert.equal((await read()).snapshot, confirmed.snapshot);
  await Promise.all([page.waitForEvent('dialog').then((d) => d.accept()), retract.click()]);
  await item.waitFor({ state: 'detached' });
  await readyAfterWrite(page);
  const cleared = await read();
  assert.ok(graph(cleared).questions.some((question) => question.key === key));
  assert.deepEqual(cleared.units.find((unit) => unit.id === other.id), other);
  assert.deepEqual(errors, []);
});
