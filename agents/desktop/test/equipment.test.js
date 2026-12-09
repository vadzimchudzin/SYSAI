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
  const persist = () => fs.writeFileSync(path.join(dir, FILE), JSON.stringify({ version: 1, units: [review] }));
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
