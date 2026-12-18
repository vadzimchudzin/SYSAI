'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const t = require('../lib/tenders');

const now = new Date('2026-12-17T21:10:00Z'); // 18 декабря 00:10 в Минске
const ice = (id) => `<a href="/tenders/all/view/${id}">Поставка оборудования</a>`;
const row = (id, deadline = '18.12.2026') => `<tr><td>${ice(id)}</td><td>ОАО Завод</td><td>120 BYN</td><td>${deadline}</td></tr>`;
function mock(handler) {
  const fetchImpl = async (url) => new Response(handler(new URL(url)));
  fetchImpl.noGap = true;
  return fetchImpl;
}
function tempDir(ctx) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tenders-search-'));
  ctx.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  return dir;
}

test('all keywords survive saving and search beyond 50; a genuine empty result is not an error', async (ctx) => {
  const dir = tempDir(ctx);
  const words = Array.from({ length: 53 }, (_, i) => 'ключ ' + i);
  t.saveKeywords(dir, words.concat('КЛЮЧ 52').join('*|'));
  assert.deepEqual(t.loadState(dir).keywords, words);
  const searched = new Set();
  const fetchImpl = mock((u) => {
    searched.add(u.searchParams.get('search_text') || u.searchParams.get('TendersSearch[text]'));
    return u.hostname === 'icetrade.by' ? '<p>По Вашему запросу ничего не найдено</p>' : '<div>Нет данных для отображения.</div>';
  });
  const result = await t.search({ dir, fetchImpl, now });
  assert.deepEqual(result.errors, {});
  assert.deepEqual(searched, new Set(words));
  assert.equal(result.total, 0);
});

test('unrecognized HTTP 200 list responses warn and leave the known good snapshot intact', async (ctx) => {
  const dir = tempDir(ctx);
  await t.search({ dir, keywords: 'щит', now, fetchImpl: mock((u) => u.hostname === 'icetrade.by' ? row(1) : 'Нет данных') });
  const good = t.last(dir);
  const result = await t.search({ dir, now, fetchImpl: mock(() => '<main>Вход в личный кабинет</main>') });
  assert.equal(result.total, 0);
  for (const source of ['icetrade', 'goszakupki']) assert.match(result.errors[source], /не удалось распознать/);
  assert.deepEqual(t.last(dir), good);
});

test('table, short stand-alone links and secondary links coexist; only same-site cards are valid', () => {
  const items = t.parseList('icetrade', `<table>${row(1)}
    <tr><td>${ice(2)}${ice(3)}</td></tr></table>${ice(1)}
    <a href=/tenders/single-source/view/4>ПЛК</a>
    <a href="//www.icetrade.by/tenders/all/view/5">Щиты</a>
    <a href="https://example.org/tenders/all/view/6">Чужая ссылка</a>`);
  assert.deepEqual(items.map((it) => it.id).sort(), ['1', '2', '3', '4', '5']);
  assert.equal(items[0].price.amount, 120);
  assert.equal(items.find((it) => it.id === '4').title, 'ПЛК');
});

test('publication is not a deadline; prefer labelled closing date or end of an interval', () => {
  const [item] = t.parseList('icetrade', `<table><tr><th>Закупка</th><th>Дата публикации</th>
    <th>Окончание подачи</th><th>Дата вскрытия</th></tr><tr><td>${ice(1)}</td>
    <td>10.12.2026</td><td>18.12.2026</td><td>20.12.2026</td></tr></table>`);
  assert.equal(item.deadline.iso, '2026-12-18');
  assert.equal(t.parseDetail('<dl><dt>Срок подачи предложений</dt><dd>с 01.12.2026 по 19.12.2026 11:30</dd></dl>').deadline.iso, '2026-12-19T11:30');
  assert.equal(t.parseDate('31.02.2026'), null);
  assert.equal(t.parseDate('18.12.2026 25:15'), null);
});

test('distinct IDs, currencies, subjects and incomplete rows do not collapse into a false duplicate', () => {
  const [a] = t.parseList('icetrade', row(1));
  const b = { ...a, source: 'goszakupki', id: 'other-2', url: 'https://goszakupki.by/other/view/2' };
  for (const other of [{ ...a, id: '2' }, { ...b, price: t.parsePrice('120 USD') },
    { ...b, title: 'Закупка другой продукции' }, { ...b, price: t.parsePrice('120.01 BYN') },
    { ...b, deadline: t.parseDate('19.12.2026') }]) assert.equal(t.dedupe([a, other]).length, 2);
  assert.equal(t.dedupe([a, b].map((it) => ({ ...it, price: null, customer: '' }))).length, 2);
  assert.equal(t.dedupe([a, b, { ...a, id: '3' }]).length, 3);
  const merged = t.dedupe([{ ...a, keywords: ['ПЛК'] }, { ...a, keywords: ['щит'] }, b]);
  assert.equal(merged.length, 1);
  assert.deepEqual(merged[0].keywords, ['ПЛК', 'щит']);
  assert.equal(merged[0].also[0].url, b.url);
});

test('known later pages survive repeats and a page failure; warnings, request counts and progress reflect real work', async () => {
  const calls = []; const events = [];
  const fetchImpl = mock((u) => {
    calls.push(u.href);
    if (u.pathname === '/search/auctions') {
      switch (u.searchParams.get('p')) {
        case null: return row(1) + '<a href="?p=4">4</a>';
        case '2': return row(1);
        case '3': throw new Error('page unavailable');
        case '4': return ice(4);
        default: return '';
      }
    }
    if (u.pathname === '/tenders/all/view/4') throw new Error('card unavailable');
    if (u.pathname === '/other/posted') throw new Error('section unavailable');
    return '<a href="/tender/view/9">Шкаф управления</a>';
  });
  const result = await t.search({ keywords: 'щит', now, fetchImpl, onProgress: (e) => events.push(e) });
  assert.deepEqual(result.items.map((it) => it.id).sort(), ['1', '4', 'tender-9']);
  assert.match(result.errors.icetrade, /показано не всё.*стр. 3.*page unavailable.*карточка 4.*card unavailable/);
  assert.match(result.errors.goszakupki, /показано не всё.*section unavailable/);
  assert.equal(result.requests, calls.length);
  assert.ok(events.some((e) => e.stage === 'search' && e.page === 4 && e.source === 'icetrade' && e.keyword === 'щит'));
  for (const stage of ['search', 'details']) {
    const group = events.filter((e) => e.stage === stage);
    assert.equal(group[0].done, 0);
    assert.equal(group.at(-1).done, group.at(-1).total);
    assert.ok(group.every((p, i) => p.source && p.keyword && p.page && (!i || p.done >= group[i - 1].done)));
  }
});

test('Minsk date and current detail take priority over publication, local PC time and stale state', async (ctx) => {
  const dir = tempDir(ctx);
  let date; let end = '18.12.2026 00:05';
  const fetchImpl = mock((u) => {
    if (u.pathname === '/search/auctions') {
      date = u.searchParams.get('request_end_from');
      return row(1) + row(2, '18.12.2026 00:09') + ice(3);
    }
    if (u.pathname === '/tenders/all/view/3') return `<dt>Срок подачи</dt><dd>${end}</dd>`;
    return '';
  });
  const first = await t.search({ dir, keywords: 'щит', fetchImpl, now });
  assert.equal(date, '18.12.2026');
  assert.deepEqual(first.items.map((it) => it.id), ['1']);
  end = '19.12.2026 11:00';
  const again = await t.search({ dir, fetchImpl, now });
  assert.deepEqual(again.items.map((it) => it.id), ['3', '1']);
  assert.equal(again.fresh, 1);
});

test('failed search does not replace the last usable result, keywords or seen state; successful empty search does', async (ctx) => {
  const dir = tempDir(ctx);
  await t.search({ dir, keywords: 'щит', now, fetchImpl: mock((u) => u.hostname === 'icetrade.by' ? row(1) : '') });
  const good = t.loadState(dir);
  assert.equal(good.last.total, 1);
  for (const fetchImpl of [mock(() => { throw new Error('network down'); }), mock(() => '<title>Captcha</title>')]) {
    const failed = await t.search({ dir, keywords: 'сеть', now, fetchImpl });
    assert.equal(failed.total, 0);
    assert.deepEqual(Object.keys(failed.errors).sort(), ['goszakupki', 'icetrade']);
    assert.deepEqual(t.loadState(dir), good);
  }
  await t.search({ dir, keywords: 'кабель', now, fetchImpl: mock(() => '<p>Ничего не найдено</p>') });
  assert.equal(t.last(dir).total, 0);
});

test('unfiltered fallback keeps all pages and records the alternate site as already seen', async (ctx) => {
  const dir = tempDir(ctx);
  let iceAvailable = true;
  const fetchImpl = mock((u) => {
    if (u.hostname === 'icetrade.by') {
      if (!iceAvailable) throw new Error('offline');
      if (u.searchParams.has('request_end_from')) return '';
      return u.searchParams.has('p') ? row(2, '20.12.2026') : row(1);
    }
    return row(1).replace('/tenders/all/view/1', '/other/view/42');
  });
  const first = await t.search({ dir, keywords: 'щит', now, fetchImpl });
  assert.equal(first.total, 2);
  assert.equal(first.fresh, 2);
  iceAvailable = false;
  const second = await t.search({ dir, now, fetchImpl });
  assert.equal(second.total, 1);
  assert.equal(second.fresh, 0);
});

test('a one-off subject from chat does not overwrite the saved search profile', async (ctx) => {
  const dir = tempDir(ctx);
  t.saveKeywords(dir, 'насосы*|кабель');
  const result = await t.search({ dir, keywords: 'щит', keepProfile: true, now,
    fetchImpl: mock(u => u.hostname === 'icetrade.by' ? row(1) : 'Ничего не найдено') });
  assert.equal(result.total, 1);
  assert.deepEqual(t.last(dir).keywords, ['щит']);
  assert.deepEqual(t.loadState(dir).keywords, ['насосы', 'кабель']);
});

test('multiline chat searches send each distinct phrase to IceTrade and both Goszakupki sections', async () => {
  const { tenderRequest } = await import('../renderer/js/tenders-ai.mjs');
  const request = tenderRequest('Найди тендеры на шкаф управления,кабель 2,5 мм~ПЛК;\nнасос*|Шкаф управления!');
  assert.ok(request);
  const words = ['шкаф управления', 'кабель 2,5 мм', 'ПЛК', 'насос'];
  const calls = [];
  const fetchImpl = mock(u => {
    if (u.searchParams.has('p')) return '';
    const key = u.hostname === 'icetrade.by' ? 'search_text' :
      u.pathname === '/other/posted' ? 'OtherSearch[text]' : 'TendersSearch[text]';
    calls.push([u.hostname + u.pathname, u.searchParams.get(key)]);
    return u.hostname === 'icetrade.by' ? row(1) : 'Ничего не найдено';
  });
  const result = await t.search({ keywords: request.keywords, fetchImpl, now });
  assert.deepEqual(result.errors, {});
  assert.deepEqual(result.keywords, words);
  const sections = ['icetrade.by/search/auctions', 'goszakupki.by/tenders/posted', 'goszakupki.by/other/posted'];
  assert.deepEqual(calls.sort(), sections.flatMap(site => words.map(word => [site, word])).sort());
});
