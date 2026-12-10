'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { pipeline, prompts } = require('../lib/projects');
const { FILE } = require('../lib/equipment');

test('PLC first pass carries review instructions and exposes independent equipment without guessing slots', (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-equipment-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  fs.mkdirSync(path.dirname(path.join(dir, FILE)));
  const basis = { controller: 'TM241C24R + 2×TM3DI16', cabinet: 'A', src: 'a.pdf', program: 'machine_expert', language: 'st', line_id: 'line-1', cabinet_id: 'cab-A', spec_revision: '2'.repeat(64) };
  const facts = { scope: 'plc', units: [{ id: 'PLC1', ...basis }, { id: 'PLC2', cabinet: 'B', controller: 'Unknown-SKU' }] };
  const save = () => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts }));
  save();
  const first = prompts({ name: 'Mock', path: dir }).create;
  assert.match(first, /plc_units.*plc_equipment_review_bom/s);
  assert.match(first, /не выводи слот из позиции/);
  assert.match(first, /не имитируй/);
  assert.doesNotMatch(first, /12 входов/);
  const initial = pipeline(dir).equipmentCards;
  assert.deepEqual(initial.map((g) => g.unit_id), ['PLC1', 'PLC2']);
  assert.deepEqual(initial[0].modules.map((m) => [m.model, m.slot]), [['TM3DI16', null], ['TM3DI16', null]]);
  assert.equal(initial[1].controller.model, 'Unknown-SKU');

  // Mock an agent's persisted MCP lookup output plus documented physical positions.
  const review = { unit_id: 'PLC1', basis, cabinet_id: 'cab-A', line_id: 'line-1', spec_revision: '2'.repeat(64), catalog_revision: 'a'.repeat(64),
    controller: { instance_id: 'cpu-A', model: 'TM241C24R', catalog_match: 'exact', variant_id: 'mock:cpu' },
    modules: [3, 1].map((slot) => ({ slot, instance_id: `A-${slot}`, model: 'TM3DI16', source: `a.pdf p${slot}`,
      catalog_match: 'unknown', variant_id: 'must-not-show', approved: true })) };
  const persist = () => fs.writeFileSync(path.join(dir, FILE), JSON.stringify({ version: 2, units: [review] }));
  persist();
  const current = pipeline(dir).equipmentCards;
  assert.equal(current[0].catalog_revision, 'a'.repeat(64));
  assert.deepEqual(current[0].modules.map((m) => [m.instance_id, m.slot, m.catalog_match, m.variant_id]),
    [['A-3', 3, 'unknown', ''], ['A-1', 1, 'unknown', '']]);
  assert.equal(current[0].modules[0].approved, undefined);
  assert.deepEqual(current[1], initial[1]);
  review.modules[0].catalog_match = 'exact';
  persist();
  assert.equal(pipeline(dir).equipmentCards[0].modules[0].catalog_match, 'exact');
  review.modules[0].slot = 1;
  persist();
  assert.deepEqual(pipeline(dir).equipmentCards, initial);
  review.modules[0].slot = 3;
  persist();
  facts.units[0].language = 'ld';
  save();
  assert.deepEqual(pipeline(dir).equipmentCards, initial);
  facts.scope = 'hmi';
  save();
  assert.deepEqual(pipeline(dir).equipmentCards, []);
  assert.doesNotMatch(prompts({ name: 'Mock', path: dir }).create, /plc_equipment_review_bom/);
});

test('writer binds the structured MCP snapshot to explicit IDs and the captured unit basis', (t) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'plc-equipment-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const { writeReview } = require('../lib/equipment');
  const basis = { controller: 'CPU + 2×MOD', cabinet: 'A', src: 'a.pdf', program: 'machine_expert', language: 'st', line_id: 'line-1', cabinet_id: 'cab-A', spec_revision: '2'.repeat(64) };
  const other = { ...basis, cabinet: 'B', cabinet_id: 'cab-B', line_id: 'line-2' };
  const units = [{ id: 'PLC1', ...basis }, { id: 'PLC2', ...other }];
  const save = () => fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { scope: 'plc', units } }));
  save();
  const configuration = { unit_id: 'PLC1', cabinet_id: basis.cabinet_id, line_id: basis.line_id, spec_revision: basis.spec_revision, environment: 'Machine Expert', language: 'ST',
    controller: { instance_id: 'cpu1', model: 'CPU' }, modules: [1, 3].map((slot) => ({ instance_id: `m${slot}`, slot, model: 'MOD' })) };
  const check = { check: 'bus', status: 'unknown', reason: 'missing review', claim_ids: [] };
  const instance = (row) => ({ ...row, status: 'needs_evidence', catalog_match: 'exact', checks: [check] });
  const result = { structuredContent: { ...configuration, catalog_revision: 'b'.repeat(64), status: 'needs_evidence',
    controller: instance(configuration.controller), modules: configuration.modules.map(instance).reverse(), physical_checks: [check] } };
  const sources = { cpu1: 'a.pdf p1', m1: 'a.pdf p2', m3: 'a.pdf p3' };
  assert.throws(() => writeReview(dir, 'PLC1', configuration, result, sources, { ...basis, src: 'stale.pdf' }));
  writeReview(dir, 'PLC1', configuration, result, sources, basis);
  const [card, sibling] = pipeline(dir).equipmentCards;
  assert.equal(card.spec_revision, '2'.repeat(64));
  assert.equal(sibling.catalog_revision, '');
  assert.deepEqual(card.modules.map((m) => [m.instance_id, m.slot]), [['m1', 1], ['m3', 3]]);
  assert.equal(card.modules[0].snapshot_status, 'needs_evidence');
  assert.deepEqual(card.modules[0].checks, [check]);
  assert.deepEqual(card.physical_checks, [check]);
  assert.equal(card.catalog_revision, 'b'.repeat(64));
  assert.equal(card.current, undefined);
  const file = path.join(dir, FILE);
  const valid = fs.readFileSync(file, 'utf8');
  for (const scope of [{ unit_id: 'PLC2' }, { line_id: 'line-2' }, { cabinet_id: 'cab-B' }, { spec_revision: '1'.repeat(64) }, { spec_revision: undefined }]) {
    assert.throws(() => writeReview(dir, 'PLC1', configuration, { structuredContent: { ...result.structuredContent, ...scope } }, sources, basis));
    assert.throws(() => writeReview(dir, 'PLC1', { ...configuration, ...scope }, result, sources, basis));
  }
  assert.throws(() => writeReview(dir, 'PLC2', configuration, result, sources, other));
  assert.equal(fs.readFileSync(file, 'utf8'), valid);
  units[0].spec_revision = '3'.repeat(64);
  save();
  assert.equal(pipeline(dir).equipmentCards[0].catalog_revision, '');
  assert.throws(() => writeReview(dir, 'PLC1', configuration, result, sources, basis));
  units[0].spec_revision = 'human-rev-2';
  save();
  const label = { ...configuration, spec_revision: units[0].spec_revision };
  assert.throws(() => writeReview(dir, 'PLC1', label, { structuredContent: { ...result.structuredContent, spec_revision: label.spec_revision } }, sources, { ...basis, spec_revision: label.spec_revision }));
  assert.equal(pipeline(dir).equipmentCards[0].catalog_revision, '');
  units[0].spec_revision = basis.spec_revision;
  save();
  assert.equal(pipeline(dir).equipmentCards[0].spec_revision, '2'.repeat(64));
  for (const revisions of [{ catalog_revision: 'not-a-digest' }, { catalog_revision: 'a'.repeat(63) },
    { catalog_revision: 'g'.repeat(64) }, { claim_bundle_revision: 42 }, { claim_bundle_revision: '' }]) {
    const invalid = { structuredContent: { ...result.structuredContent, ...revisions } };
    assert.throws(() => writeReview(dir, 'PLC1', configuration, invalid, sources, basis));
    assert.equal(fs.readFileSync(file, 'utf8'), valid);
    const snapshot = JSON.parse(valid);
    Object.assign(snapshot.units[0], revisions);
    fs.writeFileSync(file, JSON.stringify(snapshot));
    const [pending] = pipeline(dir).equipmentCards;
    assert.equal(pending.catalog_revision, '');
    assert.equal(pending.snapshot_status, undefined);
    assert.ok(pending.modules.every((m) => m.slot === null));
    fs.writeFileSync(file, valid);
  }
  result.structuredContent.claim_bundle_revision = 'F'.repeat(64);
  writeReview(dir, 'PLC1', configuration, result, sources, basis);
  assert.equal(pipeline(dir).equipmentCards[0].claim_bundle_revision, 'F'.repeat(64));
  result.structuredContent.modules[0].slot = 99;
  assert.throws(() => writeReview(dir, 'PLC1', configuration, result, sources, basis));
});
