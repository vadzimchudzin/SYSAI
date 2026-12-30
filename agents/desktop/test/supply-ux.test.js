'use strict';
const test = require('node:test');
const assert = require('node:assert');
const load = () => import('../renderer/js/supply-ux-model.mjs');

test('the card offers exactly one next step', async () => {
  const { nextStep } = await load();
  const base = { pending: false, dirty: false, approved: false, validated: true, errors: 0 };
  assert.strictEqual(nextStep({ ...base, pending: true }).action, null);
  assert.strictEqual(nextStep({ ...base, dirty: true, approved: true }).action, 'save');
  assert.strictEqual(nextStep({ ...base, validated: false }).action, 'validate');
  assert.strictEqual(nextStep({ ...base, errors: 2 }).action, 'issues');
  assert.strictEqual(nextStep(base).action, 'approve');
  assert.strictEqual(nextStep({ ...base, approved: true }).action, 'export');
});

test('hidden fields stay visible when they have a problem', async () => {
  const { fieldHidden, parseFieldSettings } = await load();
  const settings = parseFieldSettings('{"header":["buyer"],"onlyFilled":true}');
  assert.strictEqual(fieldHidden(settings, 'header', 'buyer', 'x', false), true);
  assert.strictEqual(fieldHidden(settings, 'header', 'buyer', 'x', true), false);
  assert.strictEqual(fieldHidden(settings, 'items', 'name', '', false), true);
  assert.strictEqual(fieldHidden(settings, 'items', 'name', 'Кабель', false), false);
  assert.deepStrictEqual(parseFieldSettings('broken'), { header: [], items: [], onlyFilled: false });
});
