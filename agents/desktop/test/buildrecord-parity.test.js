'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const record = require('../lib/buildrecord');

test('Desktop distinguishes malformed evidence from changed project bytes', (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-parity-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const file = path.join(dir, 'Test.project');
  fs.writeFileSync(file, 'initial');
  const clean = record.confirm(dir, {});
  const write = (patch) => fs.writeFileSync(file + record.SUFFIX, JSON.stringify({ ...clean, ...patch }));
  for (const patch of [{ source: 'agent' }, { source: 'constructor' }, { sha256: 'xyz' }, { sha256: 'a'.repeat(63) }]) {
    write(patch);
    assert.equal(record.evidence(dir, {}).state, 'broken');
  }
  write({ source: 'me_build', sha256: ` ${clean.sha256.toUpperCase()} ` });
  assert.equal(record.evidence(dir, {}).source, 'me_build');
  fs.writeFileSync(file, 'changed');
  assert.equal(record.evidence(dir, {}).state, 'stale');
});

test('Desktop does not confirm an outside, mismatched or ambiguously assigned PLC file', (t) => {
  const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-identity-'));
  t.after(() => fs.rmSync(temp, { recursive: true, force: true }));
  const dir = path.join(temp, 'project');
  fs.mkdirSync(dir);
  for (const rel of ['../external.project', 'Test-PLC2.project', 'Test-PLC1.gpc', 'Test-PLC1A.project']) {
    fs.writeFileSync(path.resolve(dir, rel), 'fixture');
  }
  const unit = { id: 'PLC1', program: 'machine_expert' };
  for (const file of ['../external.project', 'Test-PLC2.project', 'Test-PLC1.gpc']) {
    const facts = { units: [unit], project_file: file };
    assert.equal(record.evidence(dir, facts).state, 'no_file');
    assert.throws(() => record.confirm(dir, facts), record.RecordError);
    assert.ok(!fs.existsSync(path.resolve(dir, file) + record.SUFFIX));
  }
  assert.throws(() => record.unitFile(dir, { units: [unit, { ...unit, id: 'plc1' }] }, 'PLC1'), /повторяются/);
  assert.throws(() => record.unitFile(dir, { units: [unit, { ...unit, id: 'PLC2' }] }, 'PLC1'), /нет файла/);
  assert.equal(record.unitFile(dir, { units: [unit], project_file: 'Test-PLC1A.project' }), 'Test-PLC1A.project');
});
