'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');

test('agent AI models flatten from Hermes config groups', async () => {
  const { modelList } = await import('../renderer/js/tenders-ai.mjs');
  const list = modelList([
    { name: 'OpenAI', options: [{ value: 'gpt-5', name: 'GPT-5' }, { value: 'gpt-5-mini' }] },
    { value: 'claude-sonnet', name: 'Claude Sonnet' },
    null, { name: 'пусто', options: [] },
  ]);
  assert.deepEqual(list, [
    { value: 'gpt-5', name: 'GPT-5', group: 'OpenAI' },
    { value: 'gpt-5-mini', name: 'gpt-5-mini', group: 'OpenAI' },
    { value: 'claude-sonnet', name: 'Claude Sonnet', group: '' },
  ]);
  assert.deepEqual(modelList(undefined), []);
});

test('analyze prompt lists visible tenders, at most 30', async () => {
  const { analyzePrompt } = await import('../renderer/js/tenders-ai.mjs');
  const it = (i, extra = {}) => ({ source: 'icetrade', label: 'icetrade.by', title: `Насосы ${i}`, url: `https://icetrade.by/tenders/all/view/${i}`, ...extra });
  const one = analyzePrompt([it(1, { customer: 'ОАО «Завод»', price: { text: '45 600,50 BYN' }, deadline: { text: '12.12.2099 10:00' } }), it(2)], 'насосы*|задвижки');
  assert.match(one, /ключевые слова: насосы\*\|задвижки/);
  assert.match(one, /1\. \[icetrade\.by\] Насосы 1 · заказчик: ОАО «Завод» · сумма: 45 600,50 BYN · предложения до 12\.12\.2099 10:00 · https:\/\/icetrade\.by\/tenders\/all\/view\/1/);
  assert.match(one, /2\. \[icetrade\.by\] Насосы 2 · сумма не указана/);
  assert.match(one, /брать \/ посмотреть \/ пропустить/);
  const many = analyzePrompt(Array.from({ length: 35 }, (_, i) => it(i + 1)));
  assert.match(many, /30\. \[icetrade\.by\] Насосы 30/);
  assert.doesNotMatch(many, /31\. /);
  assert.match(many, /показаны первые 30 из 35/);
});

test('search from chat uses the explicit subject, not the previous profile', async () => {
  const { tenderRequest } = await import('../renderer/js/tenders-ai.mjs');
  assert.deepEqual(tenderRequest('Найди новые тендеры'), { keywords: '' });
  assert.deepEqual(tenderRequest('Найди тендеры на насосы*|кабель!'), { keywords: 'насосы*|кабель' });
  assert.deepEqual(tenderRequest('Тендеры: ПЛК'), { keywords: 'ПЛК' });
  assert.equal(tenderRequest('Сравни тендеры и проверь сроки'), null);
  assert.equal(tenderRequest('Проверь условия тендера №1281'), null);
});

test('price visibility and export selection do not depend on rendering or a price bound', async () => {
  const { visibleTenders } = await import('../renderer/js/tenders-ai.mjs');
  const all = Array.from({ length: 121 }, (_, i) => ({ fresh: i === 120, price: i ? { amount: i } : null }));
  assert.equal(visibleTenders(all, { unpriced: false }).length, 120);
  assert.deepEqual(visibleTenders(all, { unpriced: true, onlyFresh: true }), [all[120]]);
  assert.deepEqual(visibleTenders(all, { from: 118, to: 119, unpriced: true }), [all[0], all[118], all[119]]);
});
