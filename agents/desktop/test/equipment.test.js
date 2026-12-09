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
  const basis = { controller: 'TM241C24R + 2×TM3DI16', cabinet: 'A', src: 'a.pdf', program: 'machine_expert', language: 'st' };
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
  const review = { unit_id: 'PLC1', basis, cabinet_id: 'cab-A', line_id: 'line-1', catalog_revision: 'rev-mock',
    controller: { instance_id: 'cpu-A', model: 'TM241C24R', catalog_match: 'exact', variant_id: 'mock:cpu' },
    modules: [3, 1].map((slot) => ({ slot, instance_id: `A-${slot}`, model: 'TM3DI16', source: `a.pdf p${slot}`,
      catalog_match: 'unknown', variant_id: 'must-not-show', approved: true })) };
  const persist = () => fs.writeFileSync(path.join(dir, FILE), JSON.stringify({ version: 2, units: [review] }));
  persist();
  const current = pipeline(dir).equipmentCards;
  assert.equal(current[0].catalog_revision, 'rev-mock');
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
  const basis = { controller: 'CPU + 2×MOD', cabinet: 'A', src: 'a.pdf', program: 'machine_expert', language: 'st' };
  fs.writeFileSync(path.join(dir, 'pipeline.json'), JSON.stringify({ facts: { scope: 'plc', units: [{ id: 'PLC1', ...basis }] } }));
  const configuration = { cabinet_id: 'A', line_id: 'L', environment: 'Machine Expert', language: 'ST',
    controller: { instance_id: 'cpu1', model: 'CPU' }, modules: [1, 3].map((slot) => ({ instance_id: `m${slot}`, slot, model: 'MOD' })) };
  const check = { check: 'bus', status: 'unknown', reason: 'missing review', claim_ids: [] };
  const instance = (row) => ({ ...row, status: 'needs_evidence', catalog_match: 'exact', checks: [check] });
  const result = { structuredContent: { ...configuration, catalog_revision: 'old-snapshot', status: 'needs_evidence',
    controller: instance(configuration.controller), modules: configuration.modules.map(instance).reverse(), physical_checks: [check] } };
  const sources = { cpu1: 'a.pdf p1', m1: 'a.pdf p2', m3: 'a.pdf p3' };
  assert.throws(() => writeReview(dir, 'PLC1', configuration, result, sources, { ...basis, src: 'stale.pdf' }));
  writeReview(dir, 'PLC1', configuration, result, sources, basis);
  const [card] = pipeline(dir).equipmentCards;
  assert.deepEqual(card.modules.map((m) => [m.instance_id, m.slot]), [['m1', 1], ['m3', 3]]);
  assert.equal(card.modules[0].snapshot_status, 'needs_evidence');
  assert.deepEqual(card.modules[0].checks, [check]);
  assert.deepEqual(card.physical_checks, [check]);
  assert.equal(card.catalog_revision, 'old-snapshot');
  assert.equal(card.current, undefined);
  result.structuredContent.modules[0].slot = 99;
  assert.throws(() => writeReview(dir, 'PLC1', configuration, result, sources, basis));
});
