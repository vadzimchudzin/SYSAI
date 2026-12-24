'use strict';
// Окно той же версии, но другой сборки — тоже обновление. #121 и #122 вышли под тем же 0.18.9, и ни один ПК их не
// увидел: проверка в окне сравнивала только номера версий.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const updates = require('../lib/updates');

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-upd-'));

test('обновление: та же версия окна, другая сборка — тоже «есть обновление»', async () => {
  const home = tmp();
  const state = { versions: { 'sysai-agent': '0.4.23' } };
  const sha = 'b'.repeat(64);
  const doc = { doc: { synchronizer: { version: '0.4.23', build: '' }, desktop: { version: '0.18.9', sha256: sha } } };
  const request = async () => ({ status: 200, body: doc });
  const ask = (windowBuild) => updates.check({ home, server: 'https://sysai.test', token: 'tok', state, request,
    window: '0.18.9', windowBuild });
  const old = await ask('a'.repeat(64));
  assert.equal(old.update, true, 'номер тот же, содержимое другое — плашка должна быть');
  assert.equal(old.desktop, true);
  assert.equal(old.offered.sha256, sha);
  assert.match(old.why, /та же версия окна 0\.18\.9, но сборка другая/);
  assert.equal((await ask('aaaaaaaa')).update, true, 'по имени папки (8 знаков) тоже');
  assert.equal((await ask(sha.slice(0, 8))).update, false, 'та же сборка — обновлять нечего');
  assert.equal((await ask(sha)).update, false);
  assert.equal((await ask('')).update, false, 'сборка неизвестна (окно из исходников) — не дёргаем человека');
});

test('обновление: по умолчанию сборка берётся из папки, где лежит окно', async () => {
  const home = tmp();
  const doc = { doc: { synchronizer: { version: '0.4.23', build: '' }, desktop: { version: '0.18.9', sha256: 'b'.repeat(64) } } };
  const got = await updates.check({ home, server: 'https://sysai.test', token: 'tok', state: { versions: { 'sysai-agent': '0.4.23' } },
    request: async () => ({ status: 200, body: doc }), window: '0.18.9' });
  assert.equal(got.update, false, 'окно из исходников репозитория: сборка неизвестна, плашки нет');
});

test('обновление: сборка работающего окна — из desktop.json или из имени папки', () => {
  const home = tmp();
  const app = path.join(home, 'desktop', 'app-0.18.9-abcdef12');
  fs.mkdirSync(app, { recursive: true });
  assert.equal(updates.runningBuild(home, app), 'abcdef12', 'desktop.json нет — берём из имени папки');
  fs.writeFileSync(path.join(home, 'desktop', 'desktop.json'), JSON.stringify({ app, sha256: 'ABCDEF12' + 'c'.repeat(56) }));
  assert.equal(updates.runningBuild(home, app), 'abcdef12' + 'c'.repeat(56));
  assert.equal(updates.runningBuild(home, path.join(home, 'src')), '', 'окно из исходников — сборка неизвестна');
  assert.equal(updates.runningBuild('', app), '');
  assert.equal(updates.otherBuild('abcdef12' + 'c'.repeat(56), 'abcdef12'), false);
  assert.equal(updates.otherBuild('d'.repeat(64), 'abcdef12'), true);
  assert.equal(updates.otherBuild('', 'abcdef12'), false);
});
