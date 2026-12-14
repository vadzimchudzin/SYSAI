'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');
const base = path.join(__dirname, '../renderer/js');
const moduleUrl = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = moduleUrl(`export const icon = () => null;
export const h = (tag, attrs, ...children) => ({ tag, attrs, children, scrollTop: 0,
 replaceChildren(...nodes) { this.children = nodes; }, append(...nodes) { this.children.push(...nodes); } });`);
const component = import(moduleUrl(fs.readFileSync(path.join(base, 'supply.js'), 'utf8')
  .replace('./dom.js', dom).replace('./supply-model.mjs', pathToFileURL(path.join(base, 'supply-model.mjs')).href)));
const walk = function* (item) {
  if (!item || typeof item !== 'object') return;
  if (Array.isArray(item)) { for (const i of item) yield* walk(i); return; }
  yield item;
  yield* walk(item.children);
};
const click = (tree, text) => {
  const found = [...walk(tree)].find(n => n.tag === 'button' && n.attrs.text === text);
  assert.ok(found, `Visible button: ${text}`);
  assert.ok(!found.attrs.disabled, `Enabled button: ${text}`);
  return found.attrs.onclick();
};
const photo = (name, n, size=1) => ({name, size, type:'image/png', async arrayBuffer() { return Uint8Array.of(n).buffer; }});
const waitable = () => { let resolve; const promise = new Promise(r => { resolve = r; }); return {promise, resolve}; };

async function setup({scope='qa-department-a', storage=new Map(), decisions=[], hold, mode='openrouter', registration={current:scope}} = {}) {
  const previous = global.window;
  const sent = [], stored = [], prompts = [];
  const cards = new Map();
  global.window = {addEventListener() {}, removeEventListener() {}, localStorage: {
    getItem: key => storage.get(key), setItem: (key, value) => storage.set(key, value),
  }, confirm: message => { prompts.push({message, sent:sent.length}); return decisions.shift() ?? false; }};
  const {SupplyView} = await component;
  const newCard = (id, pages) => {
    const card = { id, revision:1, ocr_mode:mode, ocr_enabled:true, ocr_status:'ready', pages,
      draft:{items:[]}, validation:{issues:[{path:'number',severity:'error',code:'missing'}]} };
    cards.set(id, card);
    return card;
  };
  const api = {
    status: async () => ({configured:true}), readiness: async () => ({available:true, consentScope:scope}),
    list: async () => ({invoices:[...cards.values()]}), read: async id => cards.get(id),
    upload: async (mime, bytes, key) => {
      assert.equal(key, scope);
      const id = 'qa-' + bytes[0];
      stored.push({id, photos:[bytes[0]]});
      return newCard(id, [{page:1, mime}]);
    },
    uploadMany: async (pages, key) => {
      assert.equal(key, scope);
      stored.push({id:'qa-group', photos:pages.map(p => p.bytes[0])});
      return newCard('qa-group', pages.map((p, i) => ({page:i+1, mime:p.mime})));
    },
    recognize: async (id, allowExternal, key) => {
      assert.equal(key, scope);
      sent.push({id, allowExternal});
      if (id === 'qa-1' && hold) {
        hold.started.resolve(); await hold.release.promise;
        if (registration.current !== key) throw new Error('Подключение или доступ к снабжению изменились.');
      }
      if (id === 'qa-2' && sent.filter(r=>r.id===id).length === 1) return {...cards.get(id), ocr_status:'failed'};
      const result = {...cards.get(id), ocr_status:'draft_ready', revision:2, draft:{number:id,items:[]}};
      cards.set(id, result);
      return result;
    },
  };
  const view = new SupplyView({api, openCanvas:() => {}});
  await view.refresh();
  return {view, stored, sent, prompts, restore:() => { global.window = previous; }};
}

test('first external send waits for consent; per-file progress, failure, and retry do not duplicate uploads', async () => {
  const started = waitable(), release = waitable();
  const suite = await setup({decisions:[true], hold:{started,release}});
  const {view, stored, sent, prompts} = suite;
  try {
    const run = view.upload([photo('first.png',1), photo('flaky.png',2), photo('last.png',3)]);
    await Promise.race([started.promise, run]);
    try {
      const tree = JSON.stringify(view.panel);
      assert.match(tree,/first\.png/);
      assert.match(tree,/flaky\.png/);
      assert.match(tree,/last\.png/);
      assert.match(tree,/Распозна/);
      assert.deepEqual(prompts.map(p=>p.sent), [0]);
      assert.deepEqual(sent, [{id:'qa-1', allowExternal:true}]);
    } finally { release.resolve(); await run; }
    assert.deepEqual(view.batch.map(j=>j.state), ['done','failed','done']);
    assert.match(JSON.stringify(view.panel), /Повторить распознавание/);
    await click(view.panel,'Повторить распознавание');
    assert.deepEqual(sent.map(r=>r.id), ['qa-1','qa-2','qa-3','qa-2']);
    assert.deepEqual(stored.map(r=>r.id), ['qa-1','qa-2','qa-3']);
    assert.deepEqual(view.batch.map(j=>j.state), ['done','done','done']);
    assert.equal(prompts.length,1);
  } finally { suite.restore(); }
});

test('declining consent still saves each original, sends none, and permits later consent without reupload', async () => {
  const suite = await setup({decisions:[false,true]});
  const {view, stored, sent, prompts} = suite;
  try {
    await view.upload([photo('first.png',1),photo('last.png',3)]);
    assert.equal(prompts.length,1);
    assert.deepEqual(sent,[]);
    assert.deepEqual(view.batch.map(j=>j.state), ['consent','consent']);
    await click(view.panel,'Повторить распознавание');
    await click(view.panel,'Повторить распознавание');
    assert.deepEqual(stored.map(r=>r.id), ['qa-1','qa-3']);
    assert.deepEqual(sent.map(r=>r.id), ['qa-1','qa-3']);
    assert.equal(prompts.length,2);
  } finally { suite.restore(); }
});

test('combine sends one ordered document; accepted consent survives a renderer restart but not a different scope', async () => {
  const storage = new Map();
  const first = await setup({storage,decisions:[true]});
  try {
    first.view.combine = true;
    await first.view.upload([photo('b.png',3),photo('a.png',1)]);
    assert.deepEqual(first.stored,[{id:'qa-group',photos:[3,1]}]);
    assert.deepEqual(first.sent,[{id:'qa-group',allowExternal:true}]);
  } finally { first.restore(); }
  const reload = await setup({storage});
  try {
    await reload.view.upload([photo('third.png',3)]);
    assert.equal(reload.prompts.length,0);
    assert.equal(reload.sent.length,1);
  } finally { reload.restore(); }
  const switched = await setup({storage, scope:'qa-department-b'});
  try {
    await switched.view.upload([photo('third.png',3)]);
    assert.equal(switched.prompts.length,1);
    assert.equal(switched.sent.length,0);
  } finally { switched.restore(); }
});

test('oversized photo does not stop recognition of the following valid photo', async () => {
  const suite = await setup({mode:'local'});
  try {
    await suite.view.upload([photo('large.png',1,8*1024*1024+1),photo('valid.png',3)]);
    assert.deepEqual(suite.view.batch.map(j=>j.state), ['invalid','done']);
    assert.deepEqual(suite.stored.map(r=>r.id), ['qa-3']);
    assert.deepEqual(suite.sent,[{id:'qa-3',allowExternal:false}]);
    assert.equal(suite.prompts.length,0);
  } finally { suite.restore(); }
});

test('required-field hints wait for recognition and uncertain OCR values remain visible', async () => {
  const suite = await setup();
  const {view} = suite;
  try {
    const fresh = {id:'qa-empty', revision:1, ocr_status:'ready', ocr_enabled:true, draft:{items:[]},
      validation:{issues:[{path:'number',severity:'error',code:'missing'}]}};
    view.setCard(fresh);
    const number = () => JSON.stringify(view.field('Номер', view.draft, 'number', ()=>{}));
    assert.doesNotMatch(number(), /не заполнено/);
    assert.doesNotMatch(JSON.stringify(view.review()), /не заполнено|Ошибки: 1/);
    view.setCard({...fresh, revision:2, ocr_status:'draft_ready',
      draft:{supplier:'[неразборчиво]',items:[]}});
    assert.match(number(), /не заполнено/);
    assert.match(JSON.stringify(view.field('Поставщик', view.draft, 'supplier', ()=>{})), /Сомнительное значение/);
  } finally { suite.restore(); }
});


test('registration change during OCR stops the old queue and scopes consent to the prior registration', async () => {
  const registration = {current:'qa-department-a'};
  const storage = new Map(), started = waitable(), release = waitable();
  const old = await setup({registration, storage, decisions:[true], hold:{started,release}});
  try {
    const run = old.view.upload([photo('in-flight.png',1),photo('queued.png',3),photo('queued-2.png',4)]);
    await Promise.race([started.promise, run]);
    try {
      assert.deepEqual(old.sent,[{id:'qa-1',allowExternal:true}]);
      registration.current = 'qa-department-b';
    } finally { release.resolve(); await run; }
    assert.deepEqual(old.stored.map(r=>r.id), ['qa-1']);
    assert.deepEqual(old.sent.map(r=>r.id), ['qa-1']);
    assert.match(JSON.stringify(old.view.panel), /Подключение изменилось/);
    assert.deepEqual(old.view.batch.map(j=>j.state), ['scopeChanged','scopeChanged','scopeChanged']);
    assert.ok(old.view.batch.every(j=>j.pages===null));
  } finally { old.restore(); }
  const fresh = await setup({scope:registration.current, storage, decisions:[false]});
  try {
    assert.doesNotMatch(JSON.stringify(fresh.view.panel), /in-flight\.png|queued\.png/);
    await fresh.view.upload([photo('fresh.png',5)]);
    assert.equal(fresh.prompts.length,1);
    assert.deepEqual(fresh.sent,[]);
  } finally { fresh.restore(); }
});
