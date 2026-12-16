'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { workspaceFor } = require('../lib/department');

test('chat welcome starters follow the installed, capability-backed workspace', async () => {
  const { chatStarters } = await import('../renderer/js/chat-starters.mjs');
  const titles = (workspace) => chatStarters(workspace).map(([, title]) => title);
  const admitted = (mode, capabilities) => workspaceFor('installed', {
    agent: 'installed', department_id: 1, workspace: { mode, capabilities },
  });
  assert.deepEqual(titles(admitted('supply', ['invoices'])), [
    'Что ты умеешь', 'Работа с накладной', 'Поиск по номенклатуре', 'Проверка накладной',
  ]);
  assert.deepEqual(titles(admitted('plc', ['projects', 'plc'])), [
    'Что ты умеешь', 'Проект ПЛК с нуля', 'Экраны EasyBuilder', 'Разбор готового проекта',
  ]);
  for (const mode of ['general', undefined, {}, 'OPO', admitted('plc', ['plc']), admitted('supply', [])]) {
    assert.deepEqual(titles(mode), ['Что ты умеешь']);
  }
  assert.deepEqual(titles(admitted('sales', ['tenders'])), ['Что ты умеешь', 'Найти тендеры']);
  assert.deepEqual(titles(admitted('sales', [])), ['Что ты умеешь']);
});
