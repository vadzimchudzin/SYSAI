'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const sources = require('../lib/tender-sources');
const t = require('../lib/tenders');

const fake = {
  id: 'fake-zakupki', label: 'zakupki.example', base: 'https://zakupki.example', pageParam: 'pg',
  tenderId: (p) => (p.match(/^\/lot\/(\d+)$/) || [])[1] || null,
  searchUrls: (kw) => [`https://zakupki.example/find?q=${encodeURIComponent(kw)}`],
};
const { inflateRawSync } = require('node:zlib');
// Части XLSX по именам (локальные заголовки ZIP, сжатие deflate).
function unzip(buf) {
  const parts = {};
  for (let at = 0; buf.readUInt32LE(at) === 0x04034b50;) {
    const size = buf.readUInt32LE(at + 18); const nameLen = buf.readUInt16LE(at + 26);
    const name = buf.subarray(at + 30, at + 30 + nameLen).toString();
    const start = at + 30 + nameLen;
    parts[name] = inflateRawSync(buf.subarray(start, start + size)).toString();
    at = start + size;
  }
  return parts;
}
const html = (body) => ({ ok: true, status: 200, headers: { get: () => 'text/html; charset=utf-8' },
  arrayBuffer: async () => new TextEncoder().encode(body).buffer });

test('built-in sources are modules with one contract', () => {
  assert.deepEqual(sources.ids().slice(0, 2), ['icetrade', 'goszakupki']);
  for (const s of sources.all()) {
    assert.equal(typeof s.searchUrls, 'function');
    assert.equal(typeof s.tenderId, 'function');
    assert.ok(s.base.startsWith('https://'));
  }
  assert.equal(sources.get('icetrade').tenderId('/tenders/all/view/42'), '42');
  assert.equal(sources.get('goszakupki').tenderId('/Other/revision/7'), 'other-7');
  assert.equal(sources.get('goszakupki').tenderId('/news/7'), null);
  assert.deepEqual(Object.keys(t.SOURCES).slice(0, 2), ['icetrade', 'goszakupki']);
});

test('a broken module is refused; built-ins cannot be removed', () => {
  assert.throws(() => sources.register({ ...fake, id: 'Bad id' }), /неверный id/);
  assert.throws(() => sources.register({ ...fake, searchUrls: null }), /searchUrls/);
  assert.throws(() => sources.register({ ...fake, base: 'http://zakupki.example' }), /только https/);
  assert.throws(() => sources.unregister('icetrade'), /встроенную/);
});

test('a new source plugs into search, links and Excel without touching the engine', async (ctx) => {
  sources.register(fake);
  ctx.after(() => sources.unregister(fake.id));
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tender-src-'));
  ctx.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const calls = [];
  const fetchImpl = async (url) => {
    calls.push(url);
    if (url.startsWith('https://zakupki.example/find')) {
      return html('<table><tr><td><a href="/lot/77">Щит управления насосной</a></td><td>ОАО «Завод»</td><td>1 000 BYN</td><td>01.01.2099</td></tr></table>');
    }
    return html('<p>Ничего не найдено</p>');
  };
  fetchImpl.noGap = true;
  const r = await t.search({ dir, keywords: 'щит', sources: [fake.id], fetchImpl });
  assert.deepEqual(r.sources, [fake.id]);
  assert.ok(calls.every((u) => u.startsWith('https://zakupki.example/')), 'only the chosen source is asked');
  assert.equal(r.items.length, 1);
  assert.equal(r.items[0].key, 'fake-zakupki:77');
  assert.equal(r.items[0].label, 'zakupki.example');
  const parts = unzip(t.toExcel(r.items));
  assert.match(parts['xl/worksheets/_rels/sheet1.xml.rels'], /Target="https:\/\/zakupki\.example\/lot\/77"/);
  const stray = unzip(t.toExcel([{ ...r.items[0], url: 'https://evil.example/lot/77' }]));
  assert.equal(stray['xl/worksheets/_rels/sheet1.xml.rels'], undefined, 'no hyperlink to a site that is not a source');
});

test('profile keeps the chosen sources; unknown ones are dropped and empty means all', (ctx) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tender-src-'));
  ctx.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  assert.deepEqual(t.profileSources(t.loadState(dir)).filter((s) => s.on).map((s) => s.id), sources.ids());
  const saved = t.saveSources(dir, ['goszakupki', 'nope', 'goszakupki']);
  assert.deepEqual(t.loadState(dir).sources, ['goszakupki']);
  assert.deepEqual(saved.filter((s) => s.on).map((s) => s.id), ['goszakupki']);
  t.saveSources(dir, []);
  assert.deepEqual(t.loadState(dir).sources, []);
});

test('search uses the profile sources when none are given', async (ctx) => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tender-src-'));
  ctx.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  t.saveSources(dir, ['goszakupki']);
  const calls = [];
  const fetchImpl = async (url) => { calls.push(url); return html('<p>Ничего не найдено</p>'); };
  fetchImpl.noGap = true;
  const r = await t.search({ dir, keywords: 'кабель', fetchImpl });
  assert.deepEqual(r.sources, ['goszakupki']);
  assert.ok(calls.length && calls.every((u) => u.startsWith('https://goszakupki.by/')));
});
