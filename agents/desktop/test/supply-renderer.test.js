'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {pathToFileURL} = require('node:url');
const path = require('node:path');
const source = path.join(__dirname, '../renderer/js/supply.js');
const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = data(`export const icon = () => null; export const h = (tag, attrs, ...children) => ({tag, attrs, children, scrollTop:0, querySelectorAll() { return []; }, append(...nodes) {this.children.push(...nodes);}, replaceChildren(...nodes) {this.children = nodes;}});`);
const component = import(data(readFileSync(source,'utf8').replace('./dom.js',dom)
  .replace('./supply-model.mjs',pathToFileURL(path.join(path.dirname(source),'supply-model.mjs')).href)));
const rendered = obj => JSON.stringify(obj);

test('onboarding distinguishes unavailable, waiting, and successfully connected service', async () => {
  const {SupplyView} = await component;
  let configured = false;
  let listCalls = 0;
  let available = false;
  const api = {status: async () => ({configured}), readiness: async () => ({available,catalog_loaded:false}), list: async () => {listCalls++; return {invoices:[]};}};
  const view = new SupplyView({api});
  await view.refresh();
  assert.equal(view.status,'unconfigured');
  assert.equal(listCalls,0);
  assert.doesNotMatch(rendered(view.panel), /Сервис накладных подключён/);
  configured = true;
  await view.refresh();
  assert.equal(view.status,'failed');
  assert.equal(listCalls,0);
  available = true;
  await view.refresh();
  assert.equal(view.status,'connected');
  assert.equal(listCalls,1);
  assert.match(rendered(view.panel), /Добавьте первую накладную/);
  assert.match(rendered(view.panel), /Открыть номенклатуру/);
});

test('catalog picker cancellation stays quiet; successful replacement preserves dirty edits', async () => {
  const {SupplyView} = await component;
  let result = null;
  const view = new SupplyView({api:{importCatalog:async () => result}});
  view.status = 'connected'; view.catalogLoaded = false;
  view.setQueue('catalog');
  assert.match(rendered(view.panel), /Каталог отдела ещё не загружен/);
  await view.importCatalog();
  assert.equal(view.catalogLoaded,false);
  assert.equal(view.message,'');
  // Keep this fixture focused on import state; rendering a draft uses actual DOM helpers.
  view.render = () => {};
  view.card = {id:'fixture',exchange1c_ready:true};
  view.dirty = true; view.draft = {supplier:'Unsaved fixture',items:[]};
  result = {records:17,issues:2};
  await view.importCatalog();
  assert.equal(view.catalogLoaded,true);
  assert.equal(view.card.exchange1c_ready,false);
  assert.equal(view.draft.supplier,'Unsaved fixture');
  assert.equal(view.dirty,true);
  assert.match(view.message,/Позиций: 17.*Замечаний к файлу: 2/);
});

const photo = (name, byte, type = 'image/png') => ({name, type, size:1, arrayBuffer:async () => Uint8Array.of(byte).buffer});
const draftCard = (id, status, mode = 'openrouter') => ({id, revision:status === 'draft_ready' ? 2 : 1,
  draft:{number:status === 'draft_ready' ? `TEST-${id}` : '', items:[]}, ocr_status:status,
  review_status:'draft', ocr_enabled:true, ocr_mode:mode});
const connected = async (api, scope = 'agent-a/workspace-a') => {
  const {SupplyView} = await component;
  const view = new SupplyView({api:{status:async () => ({configured:true}), readiness:async () => ({available:true, consentScope:scope}),
    list:async () => ({invoices:[]}), ...api}});
  await view.refresh();
  return view;
};
const withWindow = async (fn, confirm) => {
  const prior = global.window;
  const storage = new Map();
  global.window = {confirm, localStorage:{getItem:k => storage.get(k), setItem:(k,v) => storage.set(k,v)},
    addEventListener() {}, removeEventListener() {}};
  try { await fn(storage); } finally { global.window = prior; }
};

test('automatic queue isolates failed and invalid files, retries OCR by document ID without reupload', async () => {
  let confirms = 0;
  await withWindow(async () => {
    const calls = [];
    let release, entered;
    const waiting = new Promise(resolve => { entered = resolve; });
    const first = new Promise(resolve => { release = resolve; });
    let attempts = 0;
    const view = await connected({
      upload:async (mime, bytes, scope) => {
        calls.push(['upload', bytes[0], scope]);
        return draftCard(String(bytes[0]),'ready');
      },
      recognize:async (id, external, scope) => {
        calls.push(['ocr',id,external,scope]);
        if (id === '1' && attempts++ === 0) { entered(); await first; return draftCard(id,'failed'); }
        return draftCard(id,'draft_ready');
      },
    });
    const running = view.upload([photo('first.png',1),photo('bad.txt',2,'text/plain'),photo('third.png',3)]);
    assert.match(rendered(view.panel),/Загрузка/);
    await waiting;
    assert.match(rendered(view.panel),/Распознавание…/);
    assert.match(rendered(view.panel),/В очереди/);
    assert.equal(view.pending('1'),true);
    assert.doesNotMatch(rendered(view.panel),/Ошибки:|не заполнено/);
    view.setQueue('review');
    release();
    await running;
    view.setQueue('all');
    assert.deepEqual(view.batch.map(job => job.state), ['failed','invalid','done']);
    assert.match(rendered(view.panel),/Повторить распознавание/);
    assert.match(rendered(view.panel),/TEST-3/);
    await view.processBatch([view.batch[0]]);
    assert.equal(confirms,1);
    assert.deepEqual(calls,[['upload',1,'agent-a/workspace-a'],['ocr','1',true,'agent-a/workspace-a'],
      ['upload',3,'agent-a/workspace-a'],['ocr','3',true,'agent-a/workspace-a'],['ocr','1',true,'agent-a/workspace-a']]);
    assert.deepEqual(view.batch.map(job => job.state), ['done','invalid','done']);
  }, () => { confirms++; return true; });
});

test('group upload preserves page order and never inherits another agent or workspace’s consent', async () => {
  const calls = [];
  let permission = true;
  let prompts = 0;
  await withWindow(async () => {
    const api = {
      uploadMany:async (pages,scope) => {
        calls.push(['pages',pages.map(page => page.bytes[0]),scope]);
        return draftCard('group','ready');
      },
      recognize:async (id,external,scope) => {
        calls.push(['ocr',id,external,scope]);
        return draftCard(id,'draft_ready');
      },
    };
    const grouped = async scope => {
      const view = await connected(api, scope);
      view.combine = true;
      await view.upload([photo('page2.png',2),photo('page1.png',1)]);
      assert.equal(view.batch.length,1);
      assert.deepEqual(view.batch[0].names,['page2.png','page1.png']);
      return view;
    };
    const approved = await grouped('A');
    assert.equal(approved.batch[0].state,'done');
    assert.deepEqual(calls.slice(0,2),[['pages',[2,1],'A'],['ocr','group',true,'A']]);
    permission = false;
    assert.equal((await grouped('A')).batch[0].state,'done');
    const denied = await grouped('B');
    assert.equal(denied.batch[0].state,'consent');
    assert.equal(calls.filter(call => call[0] === 'ocr').length,2);
    assert.equal(prompts,2);
    permission = true;
    await denied.processBatch([denied.batch[0]]);
    assert.deepEqual(calls.at(-1), ['ocr','group',true,'B']);
    assert.equal(calls.filter(call => call[0] === 'pages').length,3);
  }, () => { prompts++; return permission; });
});

test('single result opens the filled saved card while a navigation choice is never displaced', async () => {
  const opened = [];
  let release;
  const deferred = new Promise(resolve => { release = resolve; });
  await withWindow(async () => {
    const view = await connected({
      upload:async (mime, bytes) => draftCard(String(bytes[0]),'ready','local'),
      recognize:async id => { if (id === '2') await deferred; return draftCard(id,'draft_ready','local'); },
      card:async id => ({...draftCard(id,'draft_ready','local'),
        draft:{number:`TEST-${id}`,supplier:'[неразборчиво]',items:[]},
        validation:{issues:[{path:'supplier',code:'unreadable',severity:'warning'}]}}),
      original:async () => ({mime:'image/png',base64:'AQ=='}),
    });
    view.panel.isConnected = true;
    view.panel.closest = () => null;
    view.openCanvas = target => { opened.push(target); view.screen(target); };
    await view.upload([photo('first.png',1)]);
    assert.deepEqual(opened,['supplyCard']);
    assert.equal(view.card.id,'1');
    assert.match(rendered(view.cardPane),/TEST-1/);
    assert.match(rendered(view.cardPane),/supply-field-hint/);
    const pending = view.upload([photo('second.png',2)]);
    view.setQueue('review');
    release();
    await pending;
    assert.deepEqual(opened,['supplyCard']);
    assert.equal(view.card.id,'1');
    assert.equal(view.batch.at(-1).state,'done');
  }, () => assert.fail('local recognition does not require consent'));
});

test('recognition shows safe budget, permission and outage feedback without leaking arbitrary errors', async () => {
  const publicErrors = [
    'Сервис накладных вернул ошибку (429).',
    'Нет доступа к сервису накладных.',
    'Сервис или нужная функция недоступны.',
    'Нет доступа к сервису накладных. raw-provider-diagnostic',
  ];
  let uploads = 0;
  let retry = false;
  const view = await connected({
    upload:async () => draftCard(String(++uploads),'ready','local'),
    recognize:async id => {
      if (retry) return draftCard(id,'draft_ready','local');
      if (id === '5') return {...draftCard(id,'failed','local'), ocr_error:'raw-provider-diagnostic'};
      throw new Error(publicErrors[Number(id) - 1]);
    },
  });
  await view.upload([1,2,3,4,5].map(n => photo(`photo${n}.png`,n)));
  const panel = rendered(view.panel);
  assert.match(panel,/исчерпан бюджет распознавания/);
  assert.match(panel,/Проверьте разрешения агента/);
  assert.match(panel,/Сервис или нужная функция недоступны/);
  assert.match(panel,/Не удалось распознать фото/);
  assert.doesNotMatch(panel,/raw-provider-diagnostic/);
  assert.equal(view.batch.filter(job => job.state === 'failed').length,5);
  retry = true;
  await view.processBatch([view.batch[0]]);
  assert.equal(view.batch[0].state,'done');
  assert.equal(uploads,5);
});

test('IPC scope rejection stops queued files before another request and rechecks readiness on refresh', async () => {
  let scope = 'agent-a';
  const called = [];
  await withWindow(async () => {
    const view = await connected({
      readiness:async () => ({available:true,consentScope:scope}),
      upload:async (mime, bytes, expected) => {
        called.push(['upload',bytes[0],expected]);
        return draftCard('registered-document','ready');
      },
      recognize:async (id, external, expected) => {
        called.push(['recognize',id,external,expected]);
        scope = 'agent-b';
        if (scope !== expected) throw new Error('Подключение или доступ к снабжению изменились.');
      },
    });
    await view.upload([photo('old-a.png',1),photo('old-b.png',2)]);
    assert.deepEqual(called,[['upload',1,'agent-a'],['recognize','registered-document',true,'agent-a']]);
    assert.deepEqual(view.batch.map(job => job.state),['scopeChanged','scopeChanged']);
    assert.equal(view.status,'failed');
    assert.match(rendered(view.panel),/Подключение или доступ к снабжению изменились/);
    await view.refresh();
    assert.equal(view.scope,'agent-b');
    assert.equal(view.status,'connected');
    assert.doesNotMatch(rendered(view.panel),/old-a.png|old-b.png/);
  }, () => true);
});

test('OCR blockers are actionable in readiness, upload jobs and reopened cards without sending photos for OCR', async () => {
  const blockers = [
    ['Agent access does not allow Vision', /Попросите администратора разрешить этому агенту распознавание изображений/],
    ['Select an image-capable invoice recognition model in SYSAI settings', /выберите для распознавания накладных модель с поддержкой изображений/],
    ['Configure an OpenRouter API key in SYSAI settings to enable invoice recognition', /Добавьте ключ API OpenRouter в настройках SYSAI/],
    ['private provider diagnostic', /Проверьте настройки распознавания накладных в SYSAI/],
    [undefined, /Проверьте настройки распознавания накладных в SYSAI/],
  ];
  let confirms = 0;
  let recognitions = 0;
  await withWindow(async () => {
    for (const [reason, instruction] of blockers) {
      const disabled = {ocr_enabled:false, ocr_mode:null, ocr_unavailable_reason:reason};
      const card = {...draftCard('1', 'unavailable'), ...disabled};
      let readiness = disabled;
      const view = await connected({
        readiness:async () => ({available:true, consentScope:'agent-a/workspace-a', ...readiness}),
        upload:async () => card,
        card:async () => card,
        original:async () => null,
        recognize:async () => {recognitions++;},
      });
      view.openCanvas = () => {};
      assert.match(rendered(view.panel), instruction);
      assert.doesNotMatch(rendered(view.panel), /распознавание начнётся автоматически/);
      readiness = {ocr_enabled:true};
      await view.refresh();
      assert.doesNotMatch(rendered(view.panel), instruction);
      assert.match(rendered(view.panel), /распознавание начнётся автоматически/);
      await view.upload([photo('invoice.png',1)]);
      assert.equal(view.batch[0].state,'unavailable');
      assert.match(rendered(view.batchRows()), instruction);
      assert.match(rendered(view.batchRows()), /Открыть карточку/);
      assert.doesNotMatch(rendered(view.batchRows()), /Готово к сверке|Нужно заполнить вручную/);
      await view.selectInvoice('1');
      assert.match(rendered(view.cardPane), instruction);
      assert.match(rendered(view.recognition()), instruction);
      assert.doesNotMatch(rendered(view.cardPane), /Поля заполнены распознаванием|private provider diagnostic/);
      assert.doesNotMatch(rendered(view.batchRows()), /private provider diagnostic/);
    }
  }, () => {confirms++; return true;});
  assert.equal(confirms,0);
  assert.equal(recognitions,0);
});

test('saved unavailable photos recover on card reopen or refresh using the current mode and consent', async () => {
  for (const via of ['reopen', 'refresh']) {
    let prompts = 0;
    await withWindow(async () => {
      let enabled = false;
      const id = `saved-${via}`;
      const uploads = [];
      const recognition = [];
      const card = () => ({...draftCard(id, enabled ? 'ready' : 'unavailable'), ocr_enabled:enabled,
        ocr_mode:enabled ? 'openrouter' : null, ocr_unavailable_reason:enabled ? undefined : 'Agent access does not allow Vision'});
      const view = await connected({
        readiness:async () => ({available:true, consentScope:'agent-a/workspace-a', ocr_enabled:enabled}),
        upload:async (...args) => {uploads.push(args); return card();},
        card:async savedId => {assert.equal(savedId,id); return card();},
        original:async () => null,
        recognize:async (...args) => {recognition.push(args); return draftCard(id,'draft_ready');},
      });
      view.openCanvas = () => {};
      await view.upload([photo('invoice.png',1)]);
      const [job] = view.batch;
      assert.equal(job.state,'unavailable');
      assert.equal(job.pages,null);
      assert.equal(prompts,0);
      if (via === 'refresh') await view.selectInvoice(id);
      enabled = true;
      if (via === 'refresh') await view.refresh();
      else await view.selectInvoice(id);
      assert.equal(job.state,'retryReady');
      assert.equal(job.enabled,true);
      assert.equal(job.mode,'openrouter');
      const button = () => view.recognition().children.find(node => node?.attrs?.text === 'Повторить распознавание');
      assert.equal(button().attrs.disabled,false);
      await button().attrs.onclick();
      assert.equal(job.state,'consent');
      assert.deepEqual(recognition,[]);
      await button().attrs.onclick();
      assert.equal(job.state,'done');
      assert.equal(view.batch.length,1);
      assert.equal(uploads.length,1);
      assert.deepEqual(recognition,[[id,true,'agent-a/workspace-a']]);
      assert.match(rendered(view.cardPane), /Поля заполнены распознаванием/);
    }, () => ++prompts === 2);
    assert.equal(prompts,2);
  }
});

test('accepted saved numeric recheck is a collapsed text-only audit, not human approval', async t => {
  const previousWindow = global.window;
  global.window = {removeEventListener() {}};
  t.after(() => { global.window = previousWindow; });
  const {SupplyView} = await component;
  const change = {row:0, field:'quantity', page:2, previous:'<img src=x onerror=alert(1)>', printed:'2'};
  const latest = {id:'audit-card', revision:3, approved_revision:null, review_status:'needs_review', ocr_status:'draft_ready',
    draft:{items:[{name:'Test row', quantity:'2'}]}, ocr_recheck:{status:'applied',changes:[change,
      {row:null,field:'total',page:1,previous:100,printed:'120'},
    ]}};
  const view = new SupplyView({api:{status:async()=>({configured:true}), list:async()=>({invoices:[]}), card:async()=>structuredClone(latest)}});
  view.setCard({...latest, ocr_recheck:undefined});
  view.editSection = 'items';
  assert.doesNotMatch(rendered(view.documentCard()), /ИИ перепроверил по оригиналу/);
  await view.refresh();
  const walk = function* (node) {
    if (!node || typeof node !== 'object') return;
    if (Array.isArray(node)) {for (const child of node) yield* walk(child); return;}
    yield node; yield* walk(node.children);
  };
  const audit = [...walk(view.documentCard())].find(node=>node.attrs?.class === 'supply-recheck-audit');
  assert.equal(audit.tag,'details');
  assert.equal(audit.attrs.open,undefined);
  assert.equal(audit.children[0].attrs.text,'ИИ перепроверил по оригиналу');
  assert.deepEqual([...walk(audit)].filter(node=>node.tag==='li').map(node=>node.attrs.text),[
    'Позиция 1 · Количество: <img src=x onerror=alert(1)> → 2 (стр. 2)',
    'Итог · С НДС: 100 → 120 (стр. 1)',
  ]);
  assert.ok([...walk(audit)].every(node=>node.tag !== 'img' && node.attrs?.html === undefined));
  assert.equal(view.card.approved_revision,null);
  assert.equal(view.card.review_status,'needs_review');
  assert.equal(view.draft.items[0].quantity,'2');
  for (const ocr_recheck of [null, {status:'attempting', changes:[change]}, {status:'failed', changes:[change]},
    {status:'applied', changes:[]}, {status:'applied', changes:[{...change, field:'__proto__'}, {...change,page:0}]}]) {
    view.card = {...latest, ocr_recheck};
    assert.doesNotMatch(rendered(view.documentCard()), /ИИ перепроверил по оригиналу/);
  }
});

const findText = (node, value) => {
  if (Array.isArray(node)) return node.map(child => findText(child, value)).find(Boolean);
  if (node?.attrs?.text === value) return node;
  return node?.children && findText(node.children, value);
};

test('saved card and automatic job show only allowlisted failure text and retry the original ID', async () => {
  await withWindow(async () => {
    const raw = '<img src=x onerror=providerSecret()>';
    const calls = [];
    let card = draftCard('saved-card', 'ready', 'local');
    const view = await connected({
      upload: async () => { calls.push('upload'); return card; },
      card: async id => { assert.equal(id, card.id); return card; },
      recognize: async id => {
        calls.push(id);
        return card = {...draftCard(id, 'failed', 'local'), ocr_error:'local_failed',
          ocr_diagnostic:{reason:'provider_timeout', explanation:raw, provider_status:raw}};
      },
    });
    await view.upload([photo('saved.png',1)]);
    assert.equal(view.batch[0].state, 'failed');
    assert.match(rendered(view.panel), /Сервис распознавания не ответил вовремя/);
    assert.doesNotMatch(rendered(view.panel), /providerSecret|local_failed|Готово к сверке/);
    await view.selectInvoice(card.id);
    assert.match(rendered(view.documentCard()), /Сервис распознавания не ответил вовремя/);
    assert.doesNotMatch(rendered(view.documentCard()), /providerSecret/);
    const retry = findText(view.recognition(), 'Повторить распознавание');
    assert.equal(retry.attrs.disabled, false);
    await retry.attrs.onclick();
    assert.deepEqual(calls, ['upload','saved-card','saved-card']);

    for (const diagnostic of [undefined, {reason:raw, explanation:raw}, {reason:'toString', explanation:raw}]) {
      view.setCard({...card, ocr_diagnostic:diagnostic});
      assert.match(rendered(view.documentCard()), /Локальное распознавание не удалось/);
      assert.doesNotMatch(rendered(view.documentCard()), /providerSecret|toString/);
    }
  }, () => true);
});

test('batch failures explain known group diagnostics, retain legacy recovery and retry a saved batch', async () => {
  await withWindow(async () => {
    const id = 'a'.repeat(32), goodId = 'b'.repeat(32), failedId = 'c'.repeat(32);
    const raw = '<svg onload=providerSecret()>';
    const calls = [];
    const groups = [{status:'completed', invoice_id:goodId},
      {status:'failed', invoice_id:failedId, error:'extraction_failed',
        error_diagnostic:{reason:'invalid_page_coverage', explanation:raw}},
      {status:'failed', error:'extraction_failed', error_diagnostic:{reason:raw, explanation:raw}}];
    const batch = {batch_id:id, status:'partial', error:'extraction_failed', groups, pages:[{index:0},{index:1},{index:2}]};
    const view = await connected({batchRecognize:async (...args) => { calls.push(args); return batch; }});
    view.durable.set(id,batch);
    const rows = view.durableRows();
    assert.match(rendered(rows), /Документ 2: В ответе модели не удалось подтвердить все страницы/);
    assert.match(rendered(rows), /Повтор обработает только незавершённые карточки/);
    assert.match(rendered(rows), /Карточек готово: 1 из 3/);
    assert.match(rendered(rows), /Все оригиналы пакета.*Страница 1.*Страница 2.*Страница 3/);
    assert.doesNotMatch(rendered(rows), /providerSecret|extraction_failed|Открыть карточку 2/);
    const retry = findText(rows, 'Повторить обработку');
    assert.equal(retry.attrs.disabled, false);
    await retry.attrs.onclick();
    assert.deepEqual(calls, [[id,true,'agent-a/workspace-a']]);
    assert.deepEqual(view.durable.get(id).groups.map(g => g.invoice_id), [goodId,failedId,undefined]);
  }, () => true);
});

test('incomplete recognition keeps the saved draft without presenting it as ready', async () => {
  await withWindow(async () => {
    const partial = {...draftCard('partial', 'draft_ready', 'local'), ocr_error:'extraction_incomplete',
      ocr_diagnostic:{reason:'incomplete_rows'}};
    const view = await connected({
      upload:async () => draftCard(partial.id, 'ready', 'local'),
      recognize:async () => partial,
      card:async () => partial,
    });
    await view.upload([photo('pages.png',1)]);
    assert.equal(view.batch[0].state, 'failed');
    await view.selectInvoice(partial.id);
    assert.equal(view.draft.number, 'TEST-partial');
    assert.match(rendered(view.recognition()), /Неполное распознавание/);
    assert.match(rendered(view.documentCard()), /Не удалось подтвердить все товарные строки/);
    assert.doesNotMatch(rendered(view.documentCard()), /Поля заполнены распознаванием/);
  }, () => true);
});

test('a cold catalog is checking rather than missing, and search is available', async () => {
  let ready = false;
  const view = await connected({readiness:async () => ({available:true, catalog_loaded:ready, catalog_pending:!ready})});
  view.setQueue('catalog');
  assert.match(rendered(view.panel), /Каталог проверяется/);
  assert.doesNotMatch(rendered(view.panel), /Каталог отдела ещё не загружен/);
  assert.match(rendered(view.panel), /"aria-label":"Поиск по номенклатуре","maxlength":300,"disabled":false/);
  ready = true;
  await view.refresh();
  assert.match(rendered(view.panel), /Каталог отдела загружен/);
});

test('search started while the catalog is checking explains the wait', async () => {
  let finish;
  const view = await connected({
    readiness:async () => ({available:true, catalog_loaded:false, catalog_pending:true}),
    catalog:async () => new Promise(resolve => { finish = resolve; }),
  });
  const find = (node, predicate) => !node || typeof node !== 'object' ? undefined :
    predicate(node) ? node : (node.children || []).map(child => find(child, predicate)).find(Boolean);
  const pane = view.catalogPane(false);
  find(pane, node => node.attrs?.['aria-label'] === 'Поиск по номенклатуре').value = '0000005810';
  const click = find(pane, node => node.attrs?.text === 'Найти').attrs.onclick();
  assert.match(rendered(pane), /Поиск продолжится после проверки/);
  finish({candidates:[]});
  await click;
});

function resultNodes(value) {
  if (Array.isArray(value)) return value.flatMap(resultNodes);
  return value && typeof value === 'object' ? [value, ...resultNodes(value.children)] : [];
}

test('a completed upload appears once per saved document with distinct markers, human status, and closed technical details', async () => {
  const {SupplyView} = await component;
  const id = '7'.repeat(32);
  const docs = Array.from({length:6}, (_, i) => ({id:String(i).repeat(32), revision:2,
    review_status:i === 1 ? 'approved' : 'needs_review', draft:{number:i < 2 ? '222' : `TEST-${i}`,
      supplier:`Поставщик ${i}`, total:i === 0 ? 0 : '10.50', currency:'BYN', items:[]}}));
  const view = new SupplyView({api:{batchUpload(){}}});
  view.status = 'connected';
  for (const card of docs) view.rememberInvoice(card);
  view.keepBatch({batch_id:id,status:'completed',pages:[{index:0},{index:1}],duplicates:[{page_index:1,duplicate_of:0}],
    groups:docs.map(card => ({status:'completed',invoice_id:card.id,identity:{document_number:card.draft.number}}))});
  view.renderPanel();
  const all = resultNodes(view.panel);
  const rows = all.filter(node => node.attrs?.class === 'supply-result-card');
  assert.equal(rows.length, 6);
  assert.equal(new Set(rows.map(node => node.attrs.dataset.marker)).size,6);
  assert.equal(rows.filter(row => resultNodes(row).some(node => node.attrs?.['aria-label'] === 'Накладная № 222')).length, 2);
  assert.match(rendered(rows[0]), /Поставщик 0.*0 BYN.*К проверке/);
  assert.match(rendered(rows[1]), /Поставщик 1.*10.50 BYN.*Готова к выгрузке/);
  assert.equal(all.filter(node => node.attrs?.class === 'supply-process-card').length,0);
  const details = resultNodes(rows[0]).find(node => node.tag === 'details');
  assert.equal(details.attrs.open,false);
  assert.match(rendered(details), /ID документа:.*ID обработки:.*Повторных снимков: 1/);
});

test('an idle results pane opens one card automatically, but scope, navigation, focus or edits can veto it', async t => {
  const {SupplyView} = await component;
  const id = 'b'.repeat(32), doc = 'c'.repeat(32);
  const completed = {batch_id:id,status:'completed',groups:[{status:'completed',invoice_id:doc}]};
  const before = global.document;
  t.after(() => { global.document = before; });
  global.document = {activeElement:null};
  const view = new SupplyView({api:{card:async () => ({id:doc})}});
  view.panel.querySelector = () => null;
  view.activeView = 'supplyQueue';
  view.panelVisible = () => true;
  const opened = [];
  view.openInvoiceCard = card => { opened.push(card.id); };
  for (const scenario of ['idle','dirty','navigated','focused','changed_during_fetch','multiple']) {
    global.document.activeElement = null; view.dirty = false;
    view.watchResult(id);
    if (scenario === 'dirty') view.dirty = true;
    if (scenario === 'navigated') view.navigation++;
    if (scenario === 'focused') global.document.activeElement = {closest:()=>true};
    view.api.card = async () => {
      if (scenario === 'changed_during_fetch') view.navigation++;
      return {id:doc};
    };
    const batch = scenario === 'multiple' ? {...completed,groups:[...completed.groups,{status:'completed',invoice_id:'d'.repeat(32)}]} : completed;
    await view.openResult(batch);
    assert.deepEqual(opened,[doc],scenario);
  }
});

test('catalog evidence remains a suggestion and stale row edits cannot inherit it', async () => {
  const {catalogSuggestionFor, catalogMatchKind} = await import('../renderer/js/supply-model.mjs');
  const row = {name:'Стойка 40×40',unit:'шт',code:'Р-40'};
  const candidate = {code:'40',name:row.name,reasons:['normalized_name_exact']};
  const exact = {line:1,query:row.name,status:'exact',candidates:[candidate]};
  const card = {draft:{items:[row]},catalog_matching:{status:'ready',rows:[exact]}};
  assert.equal(catalogSuggestionFor(card,{...row},0),exact);
  assert.equal(catalogSuggestionFor(card,{...row,name:'Стойка 45×45'},0),null);
  assert.equal(catalogSuggestionFor(card,{...row,unit:'м'},0),null);
  assert.equal(catalogSuggestionFor(card,{...row},1),null);
  assert.equal(catalogMatchKind(candidate),'exact');
  const remembered = {...candidate,reasons:['previously_confirmed_selection']};
  assert.equal(catalogMatchKind(remembered),'remembered');
  assert.equal(catalogMatchKind({...candidate,reasons:['shared_leading_name: стойка']}),'approximate');
  assert.equal(catalogMatchKind({...candidate,reasons:[...candidate.reasons,'technical_dimension_conflict']}),'approximate');
  assert.equal(catalogMatchKind({...candidate,code_status:'conflicting_code'}),'conflict');
  const {SupplyView} = await component;
  const view = new SupplyView({});
  view.card = card;
  assert.match(rendered(view.catalogRowStatus(row,0)),/Точное · не выбрано/);
  card.catalog_matching.rows[0] = {...exact,status:'remembered',candidates:[remembered]};
  assert.match(rendered(view.catalogRowStatus(row,0)),/Из прошлого выбора · не выбрано/);
  assert.match(rendered(view.candidate(remembered, () => {}, 'remembered')),/Ранее выбранный код/);
  card.catalog_matching.rows[0] = {...exact,status:'approximate'};
  const pick = view.catalogRowStatus(row,0);
  assert.match(rendered(pick),/Нужен выбор/);
  assert.equal(pick.tag,'button');
  let opened = null; view.open = section => { opened = section; };
  pick.attrs.onclick();
  assert.equal(view.rowIndex,0);
  assert.equal(opened,'items');
  assert.equal(Object.hasOwn(row,'material_status'),false);
});

test('list summaries use supplier and amount without requesting full drafts when both fields are present', async () => {
  const {SupplyView} = await component;
  const id = 'd'.repeat(32), requested = [];
  const summary = {id, number:'71', supplier:'ООО Итог', total:0, currency:'BYN', review_status:'needs_review'};
  const view = new SupplyView({api:{list:async () => ({invoices:[summary]}), card:async id => { requested.push(id); }}});
  view.panelVisible = () => true;
  view.status = 'connected';
  await view.list();
  view.loadInvoiceDetails(view.invoices);
  view.renderPanel();
  assert.deepEqual(requested,[]);
  assert.match(rendered(view.panel), /Накладная № 71.*ООО Итог.*0 BYN.*К проверке/);
});

test('settled chat refresh reads a newer saved revision without navigating or overwriting unsaved edits', async () => {
  await withWindow(async () => {
    const id = 'c'.repeat(32), scope = 'chat-test';
    const card = (revision, supplier) => ({id,revision,draft:{supplier,items:[{name:'Test'}, {name:'Second'}]},review_status:'needs_review'});
    let saved = card(2,'Initial');
    const view = new (await component).SupplyView({api:{card:async () => structuredClone(saved),list:async () => ({invoices:[]})}});
    view.status = 'connected'; view.scope = scope; view.setCard(saved);
    view.selected = view.editSection = 'items'; view.rowIndex = 1;
    saved = card(3,'Chat');
    await view.refreshAfterChat(scope);
    assert.equal(view.draft.supplier,'Chat');
    assert.equal(view.rowIndex,1);
    assert.equal(view.selected,'items');
    view.draft.supplier = 'Unsaved'; view.dirty = true;
    saved = card(4,'Another chat edit');
    await view.refreshAfterChat(scope);
    assert.equal(view.draft.supplier,'Unsaved');
    assert.equal(view.card.revision,3);
    assert.match(view.chatNotice(), /В чате сохранена новая версия/);
    assert.equal(view.invoices[0].supplier,'Another chat edit');
  }, () => true);
});

test('bulk selection lists only unique eligible exact and remembered suggestions and waits for an explicit click', async () => {
  await withWindow(async () => {
    const statuses = ['exact','remembered','approximate','ambiguous','exact'];
    const reasons = ['exact_code','previously_confirmed_selection','normalized_name_tokens: стойка','exact_article','exact_code'];
    const items = statuses.map((_, i) => ({name:`Стойка ${i}`}));
    const view = new (await component).SupplyView({});
    view.setCard({id:'fixture',revision:2,draft:{items},ocr_quality:{uncertain_fields:['items[4].name']},
      catalog_matching:{status:'ready',rows:items.map((row,i) => ({line:i+1,query:row.name,status:statuses[i],
        candidates:[{code:`C-${i}`,name:row.name,reasons:[reasons[i]]}]}))}});
    view.render = () => {}; view.markDirty = () => { view.dirty = true; };
    const choice = view.bulkCatalogChoices();
    assert.match(rendered(choice),/C-0.*C-1/);
    assert.doesNotMatch(rendered(choice),/C-[234]/);
    assert.ok(view.draft.items.every(row => !row.material_id));
    view.draft.items[0].name = 'Changed';
    findText(choice,'Выбрать перечисленные коды').attrs.onclick();
    assert.ok(view.draft.items.every(row => !row.material_id));
    view.draft.items[0].name = items[0].name;
    findText(view.bulkCatalogChoices(),'Выбрать перечисленные коды').attrs.onclick();
    assert.deepEqual(view.draft.items.map(row => row.material_id),['C-0','C-1',undefined,undefined,undefined]);
    assert.equal(view.dirty,true);
  }, () => true);
});

test('invoice rows show catalog mass and let picking a candidate inline', async () => {
  const {SupplyView} = await component;
  const rows = [{name:'Гайка М16', quantity:'20', unit:'шт', total:'100'},
    {name:'Шайба М16', quantity:'5', unit:'шт', total:'20'}];
  const candidate = {code:'0010', name:'Гайка М16', reasons:['shared_leading_name: гайка'],
    gross_mass:'7.5', net_mass:'7.5', code_status:'unique'};
  const card = {id:'fixture', revision:1, draft:{items:rows},
    catalog_matching:{status:'ready', rows:[
      {line:1, query:'Гайка М16', status:'approximate', candidates:[candidate],
        selected:{code:'0010', article:'A-10', name:'Гайка М16', unit:'шт', gross_mass:'7.5', net_mass:'7.5'}},
      {line:2, query:'Шайба М16', status:'approximate', candidates:[
        {code:'0011', name:'Шайба М16', reasons:['shared_leading_name: шайба'], gross_mass:'1.25', net_mass:'1.25', code_status:'unique'},
        {code:'0021', name:'Шайба М20', reasons:['shared_leading_name: шайба'], gross_mass:'2', net_mass:'2', code_status:'unique'}]}]}};
  const view = new SupplyView({});
  view.card = card;
  view.draft = structuredClone(card.draft);
  view.catalogChoices = new WeakMap();
  view.draft.items[0].material_id = '0010';
  view.draft.items[0].material_status = 'confirmed';
  view.catalogChoices.set(view.draft.items[0], '0010');
  const mass = rendered(view.rowMassCell(view.draft.items[0], 0));
  assert.match(mass, /7,5 кг/);
  assert.match(mass, /× 20 = 150 кг/);
  assert.match(rendered(view.rowMassCell(view.draft.items[1], 1)), /"—"/);
  assert.match(rendered(view.catalogMassSummary()), /выбрано кодов: 1/);
  assert.match(rendered(view.catalogMassSummary()), /масса по каталогу: 150 кг/);
  const picks = view.rowCatalogPicks(view.draft.items[1], 1);
  assert.equal(picks.children.length, 2);
  assert.match(rendered(picks), /0011/);
  assert.match(rendered(picks), /1,25 кг/);
  view.render = () => {};
  view.markChanged = () => { view.changed = true; };
  picks.children[0].attrs.onclick();
  assert.equal(view.draft.items[1].material_id, '0011');
  assert.equal(view.draft.items[1].material_status, 'confirmed');
  assert.equal(view.materialOf(view.draft.items[1]), '0011');
  assert.equal(view.changed, true);
  assert.equal(view.rowCatalogPicks(view.draft.items[1], 1), null);
  assert.match(rendered(view.rowMassCell(view.draft.items[1], 1)), /1,25 кг/);
});

test('document actions are placed in a sticky toolbar and item tools stay in the item header', async () => {
  const {SupplyView} = await component;
  const view = new SupplyView({});
  view.card = {id:'fixture', revision:1, draft:{items:[{name:'Гайка'}]}, ocr_status:'draft_ready'};
  view.draft = structuredClone(view.card.draft);
  view.dirty = false;
  view.busy = false;
  const bar = view.toolbar('items');
  assert.equal(bar.attrs.class, 'supply-toolbar');
  assert.ok(findText(bar, 'Сохранить черновик'));
  assert.ok(findText(bar, 'Добавить позицию'));
  assert.ok(findText(bar, 'Задать вопрос по карточке'));
  view.render = () => {};
  view.markChanged = () => {};
  findText(bar, 'Добавить позицию').attrs.onclick();
  assert.equal(view.draft.items.length, 2);
  view.selected = view.editSection = 'items';
  view.rowIndex = 0;
  view.catalogLoaded = false;
  view.hasCatalog = () => false;
  view.card.catalog_matching = {status:'unavailable', rows:[]};
  const item = view.item(view.draft.items[0], 0, () => {});
  assert.equal(item.children[0].attrs.class, 'supply-item-head');
  assert.ok(findText(item, 'Удалить'));
  assert.ok(findText(item, 'Задать вопрос по позиции 1'));
});

test('the photo can be hidden so the recognised invoice takes the full width, and the choice is remembered', async t => {
  const {SupplyView} = await component;
  const before = global.window;
  t.after(() => { global.window = before; });
  const stored = new Map();
  global.window = {localStorage:{getItem: k => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v)}};
  const view = new SupplyView({api:{}});
  view.card = {id:'a'.repeat(32),revision:1,draft:{items:[]},pages:[]};
  view.draft = {items:[]};
  view.render = () => {};
  assert.match(rendered(view.documentCard()), /Фото накладной.*Скрыть фото/);
  view.togglePhoto();
  const full = view.documentCard();
  assert.match(full.attrs.class, /no-photo/);
  assert.doesNotMatch(rendered(full), /Фото накладной/);
  assert.match(rendered(full), /Показать фото/);
  assert.equal(new SupplyView({api:{}}).photoHidden(), true);
});
