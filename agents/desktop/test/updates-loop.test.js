'use strict';
// «Висит на „Синхронизатор получил просьбу“»: run.lock остался от фонового цикла, который упал или завис. Окно
// проверяло только, что файл есть, клало «wake» и ждало бесконечно. Теперь живость — по свежести run.lock/state.json,
// а мёртвый цикл окно запускает заново само.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const updates = require('../lib/updates');

const tmp = () => fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-loop-'));
const age = (home, ms) => {
  const t = new Date(Date.now() - ms);
  for (const f of ['run.lock', 'state.json']) if (fs.existsSync(path.join(home, f))) fs.utimesSync(path.join(home, f), t, t);
};

test('обновление: run.lock без признаков жизни — цикл не отвечает', () => {
  const home = tmp();
  assert.equal(updates.loopState(home).state, 'none');
  fs.writeFileSync(path.join(home, 'run.lock'), '4242');
  fs.writeFileSync(path.join(home, 'state.json'), '{}');
  assert.equal(updates.loopState(home).state, 'running');
  age(home, updates.STALE + 60000);
  assert.equal(updates.loopState(home).state, 'stale');
  const st = updates.status({ home });
  assert.equal(st.running, false);
  assert.equal(st.loop, 'stale');
  fs.utimesSync(path.join(home, 'state.json'), new Date(), new Date());
  assert.equal(updates.loopState(home).state, 'running', 'пульс пишет state.json — цикл жив');
});

test('обновление: «Установить» при зависшем цикле запускает его заново, а не ждёт вечно', async () => {
  const home = tmp();
  fs.writeFileSync(path.join(home, 'run.lock'), '4242');
  age(home, updates.STALE + 60000);
  const started = [];
  const start = (args) => { started.push(args); fs.writeFileSync(path.join(home, 'run.lock'), '5151'); };
  const got = await updates.wake(home, start, { wait: 1000, sleep: async () => {} });
  assert.equal(got.asking, true);
  assert.deepEqual(started, [['run']], 'старый замок не считается живым циклом');
  assert.equal(fs.readFileSync(path.join(home, 'wake'), 'utf8'), 'wake');
  assert.equal(updates.revive(home, start), false, 'новый цикл жив — второго не запускаем');
});
