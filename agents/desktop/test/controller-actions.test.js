'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pipeline } = require('../lib/projects');
const build = require('../lib/buildrecord');
const { controllerCards, verifiedOpen } = require('../lib/controller-actions');

const units = [
  { id: 'PLC1', line_id: 'L1', cabinet: 'C1', program: 'machine_expert', controller: 'TM241CE40R', language: 'st' },
  { id: 'PLC2', line_id: 'L2', cabinet: 'C2', program: 'haiwell_happy', controller: 'T60S0T', language: 'ld' },
  { id: 'PLC3', line_id: 'L3', cabinet: 'C3', program: 'machine_expert', controller: 'TM241CE40R', language: 'ld' },
];
const files = ['plc/PLC1/Shared.project', 'hawell/PLC2/Shared.gpc', 'plc/PLC3/Shared.project'];
function fixture(t, selected) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-cards-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const put = (name, data) => {
    const f = path.join(root, name);
    fs.mkdirSync(path.dirname(f), { recursive: true });
    fs.writeFileSync(f, data);
  };
  const done = { state: 'done' };
  const save = (next) => put('pipeline.json', JSON.stringify({
    facts: { scope: 'plc', units: next },
    stages: { materials: done, decisions: done, plc: done, build: done },
    units: Object.fromEntries(next.map((u) => [u.id, { plc: done, build: done }])),
  }));
  save(selected);
  for (const u of selected) put(files[Number(u.id.slice(3)) - 1], u.id);
  const read = () => pipeline(root);
  const cards = () => controllerCards(root, read());
  return { root, put, save, read, cards };
}

test('three mixed cabinets and repeated basenames keep isolated IDE, language, build and open identities after reload', async (t) => {
  const { root, put, save, read, cards } = fixture(t, units);
  const { uploadCards, compileCards } = await import('../renderer/js/decisions.mjs');
  assert.deepEqual(uploadCards(read(), cards()), [], 'no clean receipts yet');
  for (const u of units.slice(0, 2)) build.confirm(root, { units }, u.id);
  const initial = cards();
  assert.deepEqual(initial.map((c) => [c.unit, c.id, c.language, c.open.controllerRequest.file, c.compiled]),
    [['PLC1', 'me', 'st', files[0], true], ['PLC2', 'hawell', 'ld', files[1], true], ['PLC3', 'me', 'ld', files[2], false]]);
  assert.equal(new Set(initial.map((c) => c.open.controllerRequest.artifact_hash)).size, 3);
  assert.deepEqual(compileCards(read(), { controllers: initial }).map((c) => c.open.controllerRequest.file), [files[2]]);
  assert.deepEqual(uploadCards(read(), initial).map((c) => c.unit), ['PLC1', 'PLC2']);
  const request = initial[0].open.controllerRequest;
  for (const invalid of [{ unit: 'PLC99' }, { file: files[2] }, { file: files[1] }, { IDE: 'haiwell_happy' },
    { cabinet_id: 'C3' }, { controller_id: 'PLC3' }, { line_id: 'L3' }, { project_id: 'another' },
    { target: 'ambiguous' }, { operation: 'upload' }, { operation: 'connect' }]) {
    assert.throws(() => verifiedOpen(root, read(), { ...request, ...invalid }));
  }
  assert.equal(verifiedOpen(root, read(), request).file, path.join(root, files[0]));
  put(files[0], 'changed content');
  assert.throws(() => verifiedOpen(root, read(), request));
  assert.deepEqual(uploadCards(read(), cards()).map((c) => c.unit), ['PLC2']);
  save(units.map((u) => u.id === 'PLC2' ? { ...u, language: 'st' } : u));
  assert.equal(cards()[1].language, '', 'Happy ST cannot be selected');
  assert.throws(() => verifiedOpen(root, read(), initial[1].open.controllerRequest));
  fs.unlinkSync(path.join(root, files[2]));
  put('plc/PLC3/Shared.gpc', 'wrong ext');
  assert.equal(cards()[2].open, null);
  put(files[2], 'second ME');
  put('plc/PLC3/Another.project', 'ambiguous ME');
  assert.equal(cards()[2].open, null);
});

test('one known cabinet still has a local IDE action, without silently opening a sibling file', async (t) => {
  const { root, read, cards, put } = fixture(t, [units[0]]);
  const { uploadCards } = await import('../renderer/js/decisions.mjs');
  const initial = cards()[0];
  assert.equal(initial.language, 'st');
  assert.equal(verifiedOpen(root, read(), initial.open.controllerRequest).id, 'me');
  build.confirm(root, { units: [units[0]] });
  assert.equal(uploadCards(read(), cards()).length, 1);
  fs.unlinkSync(path.join(root, files[0]));
  put(files[2], 'sibling cabinet');
  assert.equal(cards()[0].open, null);
});

test('desktop consumes computed stage status and passes an external receipt unchanged to the stage writer', async (t) => {
  const { root, put } = fixture(t, [units[0]]);
  const { readStageGates, importVerification } = require('../lib/plc-gates');
  put('tools/plc-kit/plcstage.py', 'installed stage tool placeholder');
  const project = path.join(root, 'Project One');
  const receipt = path.join(root, 'Reviewed observations.json');
  const expected = (cmd, extra = []) => ['-s', path.join(root, 'tools', 'plc-kit', 'plcstage.py'), cmd, '--project-dir', project, ...extra];
  const view = { plc_ready: false, hmi_allowed: false, plc_gates: [{ unit: 'PLC1', ready: false }] };
  const exec = (cmd, args) => {
    assert.deepEqual(args, expected('status'));
    return { stdout: JSON.stringify(view) };
  };
  assert.deepEqual(await readStageGates(root, project, exec), view);
  await assert.rejects(readStageGates(root, project, () => ({ stdout: '{}' })), /Обновите plc-kit/);
  await assert.rejects(importVerification(root, project, receipt, (cmd, args) => {
    assert.deepEqual(args, expected('record-verification', ['--input', receipt]));
    throw Object.assign(Error('rejected'), { stderr: 'привязка изменилась' });
  }), /привязка изменилась/);
});
