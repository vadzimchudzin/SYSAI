'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const t = require('../lib/tenders');

const ICE_LIST = `<table class="auctions w100" id="auctions-list"><tr><th>Краткое описание</th><th>Заказчик</th><th>Страна</th><th>Номер</th><th>Стоимость</th><th>Предложения до</th></tr>
<tr class="rw"><td><a href="https://icetrade.by/tenders/all/view/1427662">Насосы центробежные &laquo;К&raquo; для котельной</a></td><td>ОАО &quot;Гомельский завод&quot;</td><td>BY</td><td>2025-1427662</td><td>45 600,50 BYN</td><td>12.12.2099 10:00</td></tr>
<tr class="rw"><td><a href="/tenders/all/view/1400001">Задвижки стальные</a></td><td>УП «Минскводоканал»</td><td>BY</td><td>2025-1400001</td><td></td><td>01.01.2000</td></tr></table>`;
const GOS_LIST = `<table class="table table-hover"><tbody>
<tr><td>auc0001266518</td><td><a href="/other/revision/266518">Поставка насосов центробежных К для котельной</a><div>ОАО "Гомельский завод"</div></td><td>Иной вид</td><td>Подача предложений</td><td>12.12.2099</td><td>45600.50 BYN</td></tr>
<tr><td>auc0001266519</td><td><a href="https://goszakupki.by/tender/view/266519">Кабель силовой</a></td><td>Открытый конкурс</td><td>Подача предложений</td><td>10.10.2099</td><td></td></tr>
</tbody></table>`;
const GOS_DETAIL = `<table><tr><th>Полное наименование заказчика, место нахождения</th><td>КУП «Горсвет»</td></tr>
<tr><th>Ориентировочная стоимость закупки</th><td>1 250 000,00 BYN</td></tr><tr><th>Дата и время окончания приема предложений</th><td>10.10.2099 11:00</td></tr></table>`;

test('keywords split on *| and friends, without duplicates', () => {
  assert.deepEqual(t.splitKeywords('насосы*|задвижки *| Кабель|насосы\nщиты; ПЛК'), ['насосы', 'задвижки', 'Кабель', 'щиты', 'ПЛК']);
  assert.equal(t.joinKeywords(['a', 'b']), 'a*|b');
});

test('mixed keyword separators work inside array entries and text, except commas between digits', () => {
  const entries = [' Щит  управления,кабель 3х2,5 ~ ПЛК; 10', '20\r\nщит управления|*насос*|ПЛК', '~~,;*|\rклапан\nдатчик'];
  const words = ['Щит управления', 'кабель 3х2,5', 'ПЛК', '10', '20', 'насос', 'клапан', 'датчик'];
  assert.deepEqual(t.splitKeywords(entries), words);
  assert.deepEqual(t.splitKeywords(entries.join(', ')), words);
  assert.deepEqual(t.splitKeywords(t.joinKeywords(entries)), words);
});

test('icetrade list rows give title, customer, price and deadline', () => {
  const items = t.parseList('icetrade', ICE_LIST);
  assert.equal(items.length, 2);
  assert.equal(items[0].id, '1427662');
  assert.equal(items[0].url, 'https://icetrade.by/tenders/all/view/1427662');
  assert.equal(items[0].title, 'Насосы центробежные «К» для котельной');
  assert.equal(items[0].customer, 'ОАО "Гомельский завод"');
  assert.equal(items[0].price.amount, 45600.5);
  assert.equal(items[0].price.currency, 'BYN');
  assert.equal(items[0].deadline.text, '12.12.2099 10:00');
  assert.equal(items[1].url, 'https://icetrade.by/tenders/all/view/1400001');
});

test('goszakupki rows and detail card', () => {
  const items = t.parseList('goszakupki', GOS_LIST);
  assert.equal(items.length, 2);
  assert.equal(items[0].url, 'https://goszakupki.by/other/revision/266518');
  assert.equal(items[0].customer, 'ОАО "Гомельский завод"');
  assert.equal(items[0].price.amount, 45600.5);
  const d = t.parseDetail(GOS_DETAIL);
  assert.equal(d.price.amount, 1250000);
  assert.equal(d.customer, 'КУП «Горсвет»');
  assert.equal(d.deadline.text, '10.10.2099 11:00');
});

test('swarm search: both sites, duplicates collapsed, expired dropped, details fetched, fresh marked once', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tenders-'));
  const calls = [];
  const fetchImpl = async (url) => {
    calls.push(url);
    const body = /icetrade\.by\/search/.test(url) ? ICE_LIST : /goszakupki\.by\/(tenders|other)\/posted/.test(url) ? GOS_LIST
      : /goszakupki\.by\/tender\/view\/266519/.test(url) ? GOS_DETAIL : '<html></html>';
    return { ok: true, status: 200, headers: { get: () => 'text/html; charset=utf-8' }, arrayBuffer: async () => new TextEncoder().encode(body).buffer };
  };
  t.saveKeywords(dir, 'насосы*|кабель');
  fetchImpl.noGap = true;
  const r = await t.search({ dir, swarm: true, fetchImpl });
  const keys = r.items.map((i) => i.key).sort();
  assert.deepEqual(keys, ['goszakupki:tender-266519', 'icetrade:1427662']);
  const ice = r.items.find((i) => i.key === 'icetrade:1427662');
  assert.deepEqual(ice.keywords.sort(), ['кабель', 'насосы']);
  assert.equal(ice.also[0].url, 'https://goszakupki.by/other/revision/266518');
  const cable = r.items.find((i) => i.key === 'goszakupki:tender-266519');
  assert.equal(cable.price.amount, 1250000);
  assert.equal(r.fresh, 2);
  assert.deepEqual(r.errors, {});
  const again = await t.search({ dir, swarm: false, fetchImpl });
  assert.equal(again.fresh, 0);
  assert.equal(t.loadState(dir).keywords.join('*|'), 'насосы*|кабель');
});

test('geo-blocked site is reported per source, the other still answers', async () => {
  const fetchImpl = async (url) => {
    const blocked = /icetrade/.test(url);
    const body = blocked ? '<h1>Доступ ограничен</h1>' : GOS_LIST;
    return { ok: !blocked, status: blocked ? 403 : 200, headers: { get: () => 'text/html' }, arrayBuffer: async () => new TextEncoder().encode(body).buffer };
  };
  fetchImpl.noGap = true;
  const r = await t.search({ keywords: 'насосы', fetchImpl });
  assert.match(r.errors.icetrade, /белорусских IP/);
  assert.ok(r.items.every((i) => i.source === 'goszakupki'));
  assert.ok(r.items.length >= 1);
});

test('search models, price filter and Excel export', () => {
  const t = require('../lib/tenders');
  assert.deepEqual(Object.keys(t.MODES), ['normal', 'swarm']);
  const items = [{ source: 'icetrade', title: 'Насос <A&B>', price: { amount: 5000, currency: 'BYN' }, url: 'u1' },
    { source: 'goszakupki', title: 'Кабель', price: { amount: 50000 }, url: 'u2' }, { source: 'icetrade', title: 'Без цены', url: 'u3' }];
  assert.equal(t.filterPrice(items, 1000, 10000).length, 2);
  assert.equal(t.filterPrice(items, 1000, 10000, false).length, 1);
  const x = t.toExcel(items);
  assert.ok(Buffer.isBuffer(x)); assert.equal(x.readUInt32LE(), 0x04034b50); // XLSX, содержимое проверяет openpyxl
});
