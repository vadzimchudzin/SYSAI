'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const fs = require('node:fs');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const { registerPlcProjectHandlers } = require('../lib/plc-project-ipc');
const { importVerification, readStageGates } = require('../lib/plc-gates');
const { pipeline } = require('../lib/projects');
const { controllerCards } = require('../lib/controller-actions');

function setup(options = {}) {
  const handlers = new Map();
  const calls = [];
  const info = () => options.info ? options.info() : { path: '/project', name: 'Local', pipeline: { stages: [{ stage: 'build' }] } };
  registerPlcProjectHandlers({
    handle: (key, handler) => handlers.set(key, handler), projects: { info, confirmBuild: options.confirmBuild }, home: options.home,
    getWindow: () => 'window', dialog: {
      showOpenDialog: async (win, opts) => {
        calls.push('picker');
        assert.equal(win, 'window');
        assert.deepEqual(opts.filters[0].extensions, ['json']);
        return options.pick?.() || { canceled: false, filePaths: ['/receipt.json'] };
      },
      showMessageBox: async (win, opts) => {
        calls.push('confirm');
        assert.equal(win, 'window');
        assert.equal(opts.defaultId, opts.cancelId);
        return options.confirm?.() || { response: 1 };
      },
    },
    importVerification: (...args) => { calls.push('writer'); return options.writer?.(...args); },
    appExe: (...args) => { calls.push('ide picker'); return options.appExe?.(...args); },
    startApp: (...args) => { calls.push('launch'); return options.startApp?.(...args); }, watchCompile: () => calls.push('watch'),
  });
  return { calls, invoke: (channel, ...args) => handlers.get(`projects:${channel}`)('Local', ...args) };
}

test('receipt IPC: canceled picker and declined confirmation do not invoke the writer', async () => {
  for (const [options, expected] of [
    [{ pick: () => ({ canceled: true, filePaths: ['/receipt.json'] }) }, ['picker']],
    [{ pick: () => ({ canceled: false, filePaths: [] }) }, ['picker']],
    [{ confirm: () => ({ response: 0 }) }, ['picker', 'confirm']],
  ]) {
    const { invoke, calls } = setup(options);
    assert.equal(await invoke('import-plc-verification'), false);
    assert.deepEqual(calls, expected);
  }
});

test('controller IPC: mutation during IDE selection rejects a stale open before the launch callback', async (t) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-ipc-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const artifact = path.join(root, 'Line.project');
  fs.writeFileSync(artifact, 'original');
  fs.writeFileSync(path.join(root, 'pipeline.json'), JSON.stringify({ facts: { scope: 'plc', controller: 'TM241CE40R' } }));
  const info = () => ({ path: root, pipeline: pipeline(root) });
  const request = controllerCards(root, info().pipeline)[0].open.controllerRequest;
  const { invoke, calls } = setup({ info, appExe: () => { fs.writeFileSync(artifact, 'changed'); return 'mocked'; } });
  await assert.rejects(invoke('open-controller', request), /изменились/);
  assert.deepEqual(calls, ['ide picker']);
});

const stageRepo = process.env.SYSAI_STAGE_REPO;
test('receipt IPC with real stage CLI: isolate units, reject stale hashes and read back a failed result', { skip: !stageRepo }, async (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-ipc-stage-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const root = path.join(home, 'Project One');
  fs.mkdirSync(root);
  fs.mkdirSync(path.join(home, 'tools'));
  const kit = path.join(stageRepo, 'hub/seed/plc-kit');
  fs.symlinkSync(kit, path.join(home, 'tools/plc-kit'), 'junction');
  execFileSync(process.platform === 'win32' ? 'python' : 'python3', ['-c', [
    'import sys', 'from pathlib import Path', 'from test_plc_stage_gates import fixtures',
    'root = Path(sys.argv[1])', '_, files = fixtures(root, 2)',
    'files[1][3].rename(root / "reviewed.json")',
  ].join('\n'), root], { env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1', PYTHONPATH: [path.join(stageRepo, 'tests'), kit].join(path.delimiter) } });
  const receiptFile = path.join(root, 'reviewed.json');
  const receipt = JSON.parse(fs.readFileSync(receiptFile));
  const native = path.join(root, receipt.binding.file);
  const stored = `${native}.plc-verification.json`;
  const original = fs.readFileSync(native);
  const sibling = (await readStageGates(home, root)).plc_gates[0].binding.file;
  const siblingStored = `${path.join(root, sibling)}.plc-verification.json`;
  const siblingBefore = fs.readFileSync(siblingStored);
  const info = () => ({ name: 'Local', path: root, pipeline: pipeline(root) });
  const run = (confirm) => setup({ home, info, writer: importVerification, pick: () => ({ canceled: false, filePaths: [receiptFile] }), confirm });
  function save(value) { fs.writeFileSync(receiptFile, JSON.stringify(value)); }
  for (const binding of [{ unit: 'PLC1' }, { sha256: '0'.repeat(64) }]) {
    save({ ...receipt, binding: { ...receipt.binding, ...binding } });
    await assert.rejects(run().invoke('import-plc-verification'), /привязки/);
    assert.equal(fs.existsSync(stored), false);
    assert.deepEqual(fs.readFileSync(siblingStored), siblingBefore);
  }
  save(receipt);
  await assert.rejects(run(() => { fs.appendFileSync(native, ' changed after picker'); return { response: 1 }; })
    .invoke('import-plc-verification'), /привязки/);
  assert.equal(fs.existsSync(stored), false);
  fs.writeFileSync(native, original);
  save({ ...receipt, connection: { ...receipt.connection, verdict: 'failed' } });
  assert.equal(await run().invoke('import-plc-verification'), true, 'failed observation can be recorded');
  const reopened = await readStageGates(home, root);
  assert.equal(reopened.plc_ready, false);
  assert.equal(reopened.hmi_allowed, false);
  assert.deepEqual(reopened.plc_gates.map((g) => g.ready), [true, false]);
  assert.equal(JSON.parse(fs.readFileSync(stored)).connection.verdict, 'failed');
  save(receipt); // Known synthetic external observations, not a result inferred by IPC.
  assert.equal(await run().invoke('import-plc-verification'), true);
  const recovered = await readStageGates(home, root);
  assert.equal(recovered.plc_ready, true);
  assert.equal(recovered.hmi_allowed, true);
  assert.deepEqual(JSON.parse(fs.readFileSync(stored)), receipt);
  assert.deepEqual(fs.readFileSync(siblingStored), siblingBefore);

  // Desktop hands the entire binding to the stage tool unchanged. Old receipts are not migrated.
  assert.equal(receipt.binding.version, 2);
  assert.match(receipt.binding.config_sha256, /^[a-f0-9]{64}$/);
  assert.ok(Object.hasOwn(receipt.binding, 'style') && Object.hasOwn(receipt.binding, 'language'));
  const { language, style, config_sha256, ...oldKeys } = receipt.binding;
  save({ ...receipt, binding: { ...oldKeys, version: 1 } });
  await assert.rejects(run().invoke('import-plc-verification'), /привязки/);
  assert.deepEqual(JSON.parse(fs.readFileSync(stored)), receipt);

  const snapshot = path.join(root, 'pipeline.json');
  const originalPipeline = JSON.parse(fs.readFileSync(snapshot));
  const change = (fields) => {
    const draft = structuredClone(originalPipeline);
    Object.assign(draft.facts.units.find((u) => u.id === receipt.binding.unit), fields);
    fs.writeFileSync(snapshot, JSON.stringify(draft));
  };
  save(receipt);
  change({ choices: { languages: ['ld'], language_recommended: 'ld', styles: [{ id: 'fixture-inventory-only' }] } });
  const refreshed = await readStageGates(home, root);
  assert.deepEqual(refreshed.plc_gates[1].binding, receipt.binding);
  assert.equal(refreshed.plc_ready, true);
  assert.equal(await run().invoke('import-plc-verification'), true);
  const firstReceipt = JSON.parse(siblingBefore);
  for (const fields of [{ language: firstReceipt.binding.language === 'ld' ? 'st' : 'ld' }, { cabinet: 'renamed cabinet' }]) {
    const draft = structuredClone(originalPipeline);
    Object.assign(draft.facts.units.find((u) => u.id === firstReceipt.binding.unit), fields);
    fs.writeFileSync(snapshot, JSON.stringify(draft));
    const stale = await readStageGates(home, root);
    assert.equal(stale.plc_ready, false);
    assert.deepEqual(stale.plc_gates.map((g) => g.ready), [false, true]);
    assert.notEqual(stale.plc_gates[0].binding.config_sha256, firstReceipt.binding.config_sha256);
    save(firstReceipt);
    await assert.rejects(run().invoke('import-plc-verification'), /привязки/);
    assert.deepEqual(fs.readFileSync(siblingStored), siblingBefore);
  }
});

test('project tidy moves stray files but leaves sibling cabinet verification receipts beside their artifacts', async (t) => {
  const { Projects } = require('../lib/projects');
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-tidy-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const projects = new Projects(home);
  const project = await projects.create('Two cabinets', 'plc');
  const files = ['plc/PLC1/Line.project', 'plc/PLC2/Line.project', 'hawell/PLC3/Line.gpc'];
  const write = (rel, value) => {
    const full = path.join(project.path, rel);
    fs.mkdirSync(path.dirname(full), { recursive: true });
    fs.writeFileSync(full, value);
  };
  for (const file of files) {
    write(file, file);
    write(`${file}.plc-verification.json`, JSON.stringify({ fixture: file }));
  }
  write('plc/PLC1/notes.txt', 'move this stray note');
  assert.deepEqual(await projects.tidy(project.name), [{ rel: 'plc/PLC1/notes.txt', to: '_work/plc/PLC1/notes.txt' }]);
  assert.equal(fs.readFileSync(path.join(project.path, '_work/plc/PLC1/notes.txt'), 'utf8'), 'move this stray note');
  for (const file of files) {
    assert.equal(fs.readFileSync(path.join(project.path, file), 'utf8'), file);
    assert.equal(fs.readFileSync(path.join(project.path, `${file}.plc-verification.json`), 'utf8'), JSON.stringify({ fixture: file }));
  }
  assert.deepEqual(await projects.tidy(project.name), []);
});

test('compile confirmation IPC rejects old card bytes and unknown single-cabinet IDs, and honors cancellation', async (t) => {
  const { Projects } = require('../lib/projects');
  const { compiledAnswer } = await import('../renderer/js/decisions.mjs');
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-compile-ipc-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const projects = new Projects(home);
  const project = await projects.create('Local', 'plc');
  const native = path.join(project.path, 'plc/PLC1.project');
  const receipt = `${native}.build.json`;
  fs.writeFileSync(path.join(project.path, 'pipeline.json'), JSON.stringify({
    facts: { scope: 'plc', units: [{ id: 'PLC1', controller: 'TM241CE40R', program: 'machine_expert', language: 'st' }] },
  }));
  const run = (confirm) => setup({ info: () => projects.info('Local'), confirmBuild: projects.confirmBuild.bind(projects), confirm });
  const snapshot = async () => controllerCards(project.path, (await projects.info('Local')).pipeline)[0].open.controllerRequest;
  fs.writeFileSync(native, 'v1');
  const v1 = await snapshot();
  fs.writeFileSync(native, 'v2');
  const stale = run();
  await assert.rejects(stale.invoke('confirm-build', v1), /изменились/);
  assert.deepEqual(stale.calls, []);
  const v2 = await snapshot();
  await assert.rejects(run().invoke('confirm-build', { ...v2, unit: 'NOT-PLC1' }), /изменились/);
  await assert.rejects(run().invoke('confirm-build', 'PLC1'), /недоступна/);
  let sent = 0;
  const canceled = run(() => ({ response: 0 }));
  assert.equal(await compiledAnswer(() => canceled.invoke('confirm-build', v2), () => sent++, assert.fail), false);
  assert.equal(sent, 0);
  assert.deepEqual(canceled.calls, ['confirm']);
  await assert.rejects(run(() => { fs.writeFileSync(native, 'v3'); return { response: 1 }; }).invoke('confirm-build', v2), /изменились/);
  assert.equal(fs.existsSync(receipt), false);
  const v3 = await snapshot();
  assert.equal((await run().invoke('confirm-build', v3)).sha256, v3.artifact_hash);
  assert.equal(JSON.parse(fs.readFileSync(receipt)).sha256, v3.artifact_hash);
});
