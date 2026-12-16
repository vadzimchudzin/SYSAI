'use strict';
// Поиск тендеров для коммерческого отдела: icetrade.by и goszakupki.by по ключевым словам.
// Оба сайта открываются только с белорусских IP, поэтому ходит сам ПК (главный процесс окна), а не сервер SYSAI.
// «Рой» — запросы (ключевое слово × площадка) и догрузка карточек идут параллельно, а не по одному.
const fs = require('node:fs');
const path = require('node:path');

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36';
const SOURCES = {
  icetrade: { label: 'icetrade.by', base: 'https://icetrade.by' },
  goszakupki: { label: 'goszakupki.by', base: 'https://goszakupki.by' },
};
const LINKS = {
  icetrade: /(?:https?:\/\/(?:www\.)?icetrade\.by)?\/tenders\/[a-z]+\/view\/(\d+)/i,
  goszakupki: /(?:https?:\/\/(?:www\.)?goszakupki\.by)?\/(tender|other|auction|marketing|request)\/(?:view|revision)\/(\d+)/i,
};
const MAX_SEEN = 5000;

// ── ключевые слова ───────────────────────────────────────────────────────────
function splitKeywords(text) {
  const list = Array.isArray(text) ? text : String(text || '').split(/\*\||\|\*|[|*;\n\r]+/);
  const out = [];
  for (const raw of list) {
    const k = String(raw || '').replace(/\s+/g, ' ').trim();
    if (k && !out.some((x) => x.toLowerCase() === k.toLowerCase())) out.push(k);
  }
  return out.slice(0, 50);
}
const joinKeywords = (list) => splitKeywords(list).join('*|');

function stateFile(dir) { return path.join(dir, 'tenders.json'); }
function loadState(dir) {
  try {
    const s = JSON.parse(fs.readFileSync(stateFile(dir), 'utf8'));
    return { keywords: splitKeywords(s.keywords || []), seen: s.seen && typeof s.seen === 'object' ? s.seen : {}, last: s.last || null };
  } catch { return { keywords: [], seen: {}, last: null }; }
}
function saveState(dir, state) {
  fs.mkdirSync(dir, { recursive: true });
  const tmp = `${stateFile(dir)}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(state, null, 1));
  fs.renameSync(tmp, stateFile(dir));
}
function saveKeywords(dir, text) {
  const state = loadState(dir);
  state.keywords = splitKeywords(text);
  saveState(dir, state);
  return { keywords: state.keywords, text: joinKeywords(state.keywords) };
}

// ── HTML ─────────────────────────────────────────────────────────────────────
const ENT = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', laquo: '«', raquo: '»', ndash: '–', mdash: '—', hellip: '…', shy: '' };
function decodeEntities(s) {
  return String(s || '').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === '#') {
      const n = e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return Number.isFinite(n) ? String.fromCodePoint(n) : m;
    }
    const v = ENT[e.toLowerCase()];
    return v === undefined ? m : v;
  });
}
function text(html) {
  return decodeEntities(String(html || '')
    .replace(/<(script|style)[\s\S]*?<\/\1>/gi, ' ')
    .replace(/<br\s*\/?>/gi, ' ')
    .replace(/<[^>]+>/g, ' '))
    .replace(/[\u00a0\s]+/g, ' ').trim();
}
function cells(rowHtml) {
  const out = [];
  const re = /<(td|th)\b[^>]*>([\s\S]*?)<\/\1>/gi;
  let m;
  while ((m = re.exec(rowHtml))) out.push({ tag: m[1].toLowerCase(), html: m[2], text: text(m[2]) });
  return out;
}
function rows(html) {
  const out = [];
  const re = /<tr\b[^>]*>([\s\S]*?)<\/tr>/gi;
  let m;
  while ((m = re.exec(html))) out.push(m[1]);
  return out;
}

const MONEY = /(\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)\s*(BYN|бел(?:орусских)?\.?\s*руб(?:лей|ля|\.)?|руб(?:лей|ля|\.)?|RUB|российских\s+рублей|USD|долл(?:аров|\.)?\s*США|EUR|евро)/i;
function parsePrice(s) {
  const t = String(s || '').replace(/\s+/g, ' ');
  const m = t.match(MONEY);
  if (!m) return null;
  const amount = Number(m[1].replace(/[ \u00a0\u202f]/g, '').replace(',', '.'));
  if (!Number.isFinite(amount) || amount <= 0) return null;
  const c = m[2].toLowerCase();
  const currency = /usd|долл/.test(c) ? 'USD' : /eur|евро/.test(c) ? 'EUR' : /rub|российск/.test(c) ? 'RUB' : 'BYN';
  return { amount, currency, text: `${amount.toLocaleString('ru-RU', { minimumFractionDigits: amount % 1 ? 2 : 0, maximumFractionDigits: 2 })} ${currency}` };
}
const DATE = /(\d{2})\.(\d{2})\.(\d{4})(?:[^\d]{1,6}(\d{1,2}):(\d{2}))?/;
function parseDate(s) {
  const m = String(s || '').match(DATE);
  if (!m) return null;
  const [, d, mo, y, hh, mm] = m;
  return { text: `${d}.${mo}.${y}${hh ? ` ${hh.padStart(2, '0')}:${mm}` : ''}`, iso: `${y}-${mo}-${d}${hh ? `T${hh.padStart(2, '0')}:${mm}` : ''}` };
}
const ORG = /(ОАО|ЗАО|ООО|ОДО|ЧУП|ЧТУП|РУП|КУП|КУПП|УП|ГУ|ГП|ГУО|ГПО|СООО|ИООО|ИП|ПУП|ОАО|учреждени|предприяти|завод|комбинат|управлени|исполнительн|министерств|комитет|холдинг|компани|объединени|больниц|поликлиник|университет|колледж|«|")/i;

function anchors(html) {
  const out = [];
  const re = /<a\b[^>]*?href\s*=\s*(["'])(.*?)\1[^>]*>([\s\S]*?)<\/a>/gi;
  let m;
  while ((m = re.exec(html))) out.push({ raw: m[0], href: decodeEntities(m[2]), inner: m[3] });
  return out;
}

function absolute(source, href) {
  const h = decodeEntities(href);
  return /^https?:/i.test(h) ? h.replace(/^http:/i, 'https:') : `${SOURCES[source].base}${h.startsWith('/') ? '' : '/'}${h}`;
}

// Строки таблицы результатов: в строке — ссылка на закупку; остальное раскладываем по смыслу ячеек.
function parseList(source, html) {
  const re = LINKS[source];
  const found = new Map();
  const add = (item) => { if (item && item.id && !found.has(item.id)) found.set(item.id, item); };
  for (const row of rows(html)) {
    const a = anchors(row).find((x) => re.test(x.href));
    if (!a) continue;
    const link = a.href.match(re);
    const id = source === 'goszakupki' ? `${link[1]}-${link[2]}` : link[1];
    const cs = cells(row);
    const titleCell = cs.find((c) => c.html.includes(a.raw)) || null;
    let title = text(a.inner);
    if (title.length < 6 && titleCell) title = titleCell.text;
    const rest = cs.filter((c) => c !== titleCell);
    let price = null; let deadline = null; let customer = ''; let number = ''; let status = '';
    for (const c of rest) {
      if (!price) { const p = parsePrice(c.text); if (p) { price = p; continue; } }
      if (!deadline) { const d = parseDate(c.text); if (d) { deadline = d; continue; } }
      if (!number && /^(?:auc|№)?\s*[\w-]*\d{4,}[\w/-]*$/i.test(c.text) && c.text.length < 30) { number = c.text.replace(/^№\s*/, ''); continue; }
      if (!customer && c.text.length > 4 && ORG.test(c.text) && !/^\d/.test(c.text)) { customer = c.text; continue; }
      if (!status && /(приём|прием|подач|заверш|отмен|рассмотр|состоял|объявлен|продлен|активн)/i.test(c.text) && c.text.length < 60) status = c.text;
    }
    if (!customer && titleCell) {
      const extra = titleCell.text.replace(title, '').replace(/^[\s,.:;–-]+/, '').trim();
      if (extra.length > 4 && ORG.test(extra)) customer = extra;
    }
    if (!price && titleCell) price = parsePrice(titleCell.text);
    add({ source, id, url: absolute(source, a.href), title: title.slice(0, 400), customer: customer.slice(0, 300), price, deadline, number, status });
  }
  // таблицы нет (вёрстка другая) — берём просто ссылки, цену и срок догрузим из карточек
  if (!found.size) {
    for (const a of anchors(html)) {
      const link = a.href.match(re);
      const title = text(a.inner);
      if (!link || title.length < 6) continue;
      const id = source === 'goszakupki' ? `${link[1]}-${link[2]}` : link[1];
      add({ source, id, url: absolute(source, a.href), title: title.slice(0, 400), customer: '', price: null, deadline: null, number: '', status: '' });
    }
  }
  return [...found.values()];
}

// Карточка закупки: пары «подпись — значение» (th/td или td/td), из них — цена, срок, заказчик, предмет.
function parseDetail(html) {
  const pairs = [];
  for (const row of rows(html)) {
    const cs = cells(row);
    if (cs.length >= 2 && cs[0].text && cs[0].text.length < 200) pairs.push([cs[0].text, cs.slice(1).map((c) => c.text).join(' ').trim()]);
  }
  const dl = /<dt\b[^>]*>([\s\S]*?)<\/dt>\s*<dd\b[^>]*>([\s\S]*?)<\/dd>/gi;
  let m;
  while ((m = dl.exec(html))) pairs.push([text(m[1]), text(m[2])]);
  const out = {};
  for (const [label, value] of pairs) {
    if (!value) continue;
    if (!out.price && /стоимост|цена/i.test(label)) out.price = parsePrice(value);
    if (!out.deadline && /(окончани|до какого|предложени[яй]\s+до|срок\s+подачи)/i.test(label)) out.deadline = parseDate(value);
    if (!out.customer && /(заказчик|организатор|наименование\s+организации)/i.test(label) && !/(адрес|телефон|e-?mail|унп|контакт|фамили)/i.test(label)) out.customer = value.slice(0, 300);
    if (!out.title && /(предмет\s+закупки|краткое\s+описание|наименование\s+(закупки|процедуры|предмета))/i.test(label)) out.title = value.slice(0, 400);
  }
  if (!out.price) {
    const near = text(html).match(new RegExp(`стоимост[^0-9]{0,80}${MONEY.source}`, 'i'));
    if (near) out.price = parsePrice(near[0]);
  }
  if (!out.title) { const h1 = html.match(/<h1\b[^>]*>([\s\S]*?)<\/h1>/i); if (h1) out.title = text(h1[1]).slice(0, 400); }
  return out;
}

// ── сеть ─────────────────────────────────────────────────────────────────────
function charsetOf(contentType, bytes) {
  const fromHeader = /charset=([\w-]+)/i.exec(contentType || '');
  if (fromHeader) return fromHeader[1];
  const head = Buffer.from(bytes.slice(0, 4096)).toString('latin1');
  const meta = /<meta[^>]+charset=["']?([\w-]+)/i.exec(head);
  return meta ? meta[1] : 'utf-8';
}
// Площадки закрывают IP за частые запросы («Доступ к странице был заблокирован», WAF): запросы к одному сайту идут
// не чаще GAP мс, а на блокировку — пауза и повтор, а не сотня запросов подряд.
const GAP = { normal: 4000, swarm: 2000 };
let gapMs = GAP.normal;
const nextAt = {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function polite(url) {
  if (!gapMs) return;
  let host = ''; try { host = new URL(url).host; } catch { /* */ }
  const now = Date.now();
  const at = Math.max(now, nextAt[host] || 0);
  nextAt[host] = at + gapMs + Math.floor(Math.random() * gapMs / 2);
  if (at > now) await sleep(at - now);
}
const WAF = /Доступ\s+к\s+странице\s+был\s+заблокирован|не\s+удовлетворяют\s+политике\s+безопасности/i;
async function fetchHtml(url, opts = {}) {
  const waits = opts.waits || [60000, 180000];
  for (let i = 0; ; i++) {
    try { await polite(url); return await fetchOnce(url, opts); }
    catch (err) {
      if (!err.waf || i >= waits.length || !gapMs) throw err;
      const host = (() => { try { return new URL(url).host; } catch { return ''; } })();
      nextAt[host] = Math.max(nextAt[host] || 0, Date.now() + waits[i]);
      if (opts.onWait) try { opts.onWait(waits[i]); } catch { /* */ }
    }
  }
}
async function fetchOnce(url, { fetchImpl = globalThis.fetch, timeout = 25000 } = {}) {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), timeout);
  try {
    const res = await fetchImpl(url, { signal: ctl.signal, redirect: 'follow', headers: {
      'User-Agent': UA, Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
      'Accept-Language': 'ru-RU,ru;q=0.9,be;q=0.8,en;q=0.5' } });
    const bytes = new Uint8Array(await res.arrayBuffer());
    let html;
    try { html = new TextDecoder(charsetOf(res.headers.get('content-type'), bytes)).decode(bytes); }
    catch { html = new TextDecoder('utf-8').decode(bytes); }
    if (WAF.test(html.slice(0, 30000))) {
      const err = new Error('площадка временно заблокировала частые запросы с этого IP — подождите 15–30 минут и ищите без роя');
      err.blocked = true; err.waf = true;
      throw err;
    }
    if (res.status === 403 || res.status === 451 || /Доступ\s+ограничен/i.test(html.slice(0, 20000))) {
      const err = new Error('доступ ограничен — площадка открывается только с белорусских IP (проверьте VPN/прокси на ПК)');
      err.blocked = true;
      throw err;
    }
    if (!res.ok) throw new Error(`ответ ${res.status}`);
    return html;
  } catch (err) {
    if (err.name === 'AbortError') throw new Error('площадка не ответила за 25 с');
    if (!err.blocked && /fetch failed|ERR_|ECONN|ENOTFOUND|ETIMEDOUT|certificate/i.test(`${err.message} ${err.cause && (err.cause.code || err.cause.message) || ''}`)) {
      const why = (err.cause && (err.cause.code || err.cause.message)) || err.message;
      throw new Error(`нет связи с площадкой (${why}) — откройте сайт в браузере на этом ПК; если не открывается — нужен интернет/белорусский IP без VPN`);
    }
    throw err;
  } finally { clearTimeout(timer); }
}

function today() {
  const d = new Date();
  return `${String(d.getDate()).padStart(2, '0')}.${String(d.getMonth() + 1).padStart(2, '0')}.${d.getFullYear()}`;
}
function searchUrls(source, keyword) {
  const q = encodeURIComponent(keyword);
  if (source === 'icetrade') {
    const types = ['Trade', 'eTrade', 'socialOrder', 'singleSource', 'Auction', 'Request', 'contractingTrades', 'negotiations', 'Other']
      .map((t) => `t%5B${t}%5D=1`).join('&');
    return [`https://icetrade.by/search/auctions?search_text=${q}&zakup_type%5B1%5D=1&zakup_type%5B2%5D=1&${types}` +
      `&request_end_from=${today()}&sort=num%3Adesc&sbm=1&onPage=100`];
  }
  return [
    `https://goszakupki.by/tenders/posted?TendersSearch%5Btext%5D=${q}&per-page=50`,
    `https://goszakupki.by/other/posted?OtherSearch%5Btext%5D=${q}&TendersSearch%5Btext%5D=${q}&per-page=50`,
  ];
}

async function pool(tasks, limit) {
  const results = new Array(tasks.length);
  let next = 0;
  const worker = async () => {
    while (next < tasks.length) {
      const i = next++;
      try { results[i] = { ok: true, value: await tasks[i]() }; } catch (error) { results[i] = { ok: false, error }; }
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, tasks.length)) }, worker));
  return results;
}

const norm = (s) => String(s || '').toLowerCase().replace(/ё/g, 'е').replace(/[^a-zа-я0-9]+/g, ' ').trim();
function stillOpen(item, now = new Date()) {
  if (!item.deadline || !item.deadline.iso) return true;
  const end = new Date(item.deadline.iso.length > 10 ? item.deadline.iso : `${item.deadline.iso}T23:59`);
  return Number.isNaN(end.getTime()) || end >= now;
}

// Один и тот же тендер — по площадке+номеру, и между площадками/ключевыми словами — по названию и цене.
function dedupe(items) {
  const byKey = new Map();
  const byText = new Map();
  // ключи «того же тендера»: название+цена+заказчик; заказчик+точная цена+дата окончания (между площадками названия разные)
  const twins = (it) => {
    const out = [];
    if (norm(it.title).length > 15) out.push(`t|${norm(it.title).slice(0, 160)}|${it.price ? Math.round(it.price.amount) : ''}|${norm(it.customer).slice(0, 60)}`);
    if (it.price && norm(it.customer).length > 4 && it.deadline) out.push(`c|${norm(it.customer).slice(0, 80)}|${it.price.amount.toFixed(2)}|${it.deadline.iso.slice(0, 10)}`);
    return out;
  };
  const out = [];
  for (const it of items) {
    const key = `${it.source}:${it.id}`;
    const prev = byKey.get(key) || twins(it).map((k) => byText.get(k)).find(Boolean);
    if (prev) {
      for (const k of it.keywords || []) if (!prev.keywords.includes(k)) prev.keywords.push(k);
      prev.price ||= it.price; prev.deadline ||= it.deadline; prev.customer ||= it.customer;
      if (`${prev.source}:${prev.id}` !== key && !(prev.also || []).some((x) => x.url === it.url)) (prev.also ||= []).push({ source: it.source, url: it.url });
      byKey.set(key, prev);
      for (const k of twins(prev)) if (!byText.has(k)) byText.set(k, prev);
      continue;
    }
    const copy = { ...it, keywords: [...(it.keywords || [])] };
    byKey.set(key, copy);
    for (const k of twins(copy)) byText.set(k, copy);
    out.push(copy);
  }
  return out;
}

// модели поиска: сколько запросов параллельно и сколько карточек закупок открывать за ценой/сроком
// Ищем всё: все страницы списков и все карточки. Рой — только скорость: 8 параллельных запросов или один.
const MODES = { normal: { label: 'Без роя — по одному запросу', limit: 1 }, swarm: { label: 'Рой — роевые агенты параллельно', limit: 2 } };
const MAX_PAGES = 100;
function pageUrl(source, url, n) {
  if (n <= 1) return url;
  return source === 'icetrade' ? `${url}&p=${n}` : `${url}&page=${n}`;
}

function filterPrice(items, from, to, keepUnpriced = true) {
  const lo = Number(from) > 0 ? Number(from) : null; const hi = Number(to) > 0 ? Number(to) : null;
  if (lo == null && hi == null) return items;
  return items.filter((it) => !it.price ? keepUnpriced : (lo == null || it.price.amount >= lo) && (hi == null || it.price.amount <= hi));
}

const xmlEsc = (v) => String(v ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
  .replace(/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/g, '');
// Excel 2003 XML (.xls): открывается Excel и LibreOffice без библиотек, кириллица и числа как есть
function toExcel(items) {
  const cell = (v, num) => num && Number.isFinite(v) ? `<Cell><Data ss:Type="Number">${v}</Data></Cell>`
    : `<Cell><Data ss:Type="String">${xmlEsc(v)}</Data></Cell>`;
  const head = ['Площадка', 'Номер', 'Название', 'Заказчик', 'Сумма', 'Валюта', 'Срок подачи', 'Статус', 'Ключевые слова', 'Новый', 'Ссылка', 'Также на'];
  const rows = items.map((it) => `<Row>${[
    cell(it.source === 'icetrade' ? 'icetrade.by' : 'goszakupki.by'), cell(it.number), cell(it.title), cell(it.customer),
    cell(it.price ? it.price.amount : '', true), cell(it.price?.currency || ''), cell(it.deadline?.text || ''), cell(it.status),
    cell((it.keywords || []).join(', ')), cell(it.fresh ? 'да' : ''), cell(it.url), cell((it.also || []).map((a) => a.url).join(' ')),
  ].join('')}</Row>`);
  return '<?xml version="1.0" encoding="UTF-8"?>\n<?mso-application progid="Excel.Sheet"?>\n' +
    '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">' +
    '<Styles><Style ss:ID="h"><Font ss:Bold="1"/></Style></Styles><Worksheet ss:Name="Тендеры"><Table>' +
    `<Row>${head.map((t) => `<Cell ss:StyleID="h"><Data ss:Type="String">${t}</Data></Cell>`).join('')}</Row>` +
    rows.join('') + '</Table></Worksheet></Workbook>';
}

async function search({ dir, keywords, swarm = true, mode, fetchImpl, onProgress, detailLimit, now = new Date() } = {}) {
  const m = swarm ? MODES.swarm : MODES.normal;
  if (detailLimit == null) detailLimit = Infinity;
  const state = dir ? loadState(dir) : { keywords: [], seen: {} };
  const words = splitKeywords(keywords && (Array.isArray(keywords) ? keywords.length : String(keywords).trim()) ? keywords : state.keywords);
  if (!words.length) throw new Error('Не заданы ключевые слова: впишите их в панели «Тендеры» через *|');
  if (dir && keywords) { state.keywords = words; }
  const started = Date.now();
  const limit = m.limit;
  gapMs = fetchImpl && fetchImpl.noGap ? 0 : (swarm ? GAP.swarm : GAP.normal);
  const progress = (p) => { try { onProgress && onProgress(p); } catch { /* окно закрыто — поиск идёт дальше */ } };
  const jobs = [];
  for (const kw of words) for (const source of Object.keys(SOURCES)) for (const url of searchUrls(source, kw)) jobs.push({ kw, source, url });
  let done = 0;
  progress({ stage: 'search', done, total: jobs.length });
  const listed = await pool(jobs.map((j) => async () => {
    try {
      let found = parseList(j.source, await fetchHtml(j.url, { fetchImpl }));
      // фильтр «приём предложений не закончен» площадка могла не понять — повторяем без него, сроки отсеем сами
      if (!found.length && /request_end_from=/.test(j.url)) { j.url = j.url.replace(/&request_end_from=[^&]*/, ''); found = parseList(j.source, await fetchHtml(j.url, { fetchImpl })); }
      // все страницы: следующая, пока она приносит новые закупки
      const seen = new Set(found.map((it) => it.url));
      for (let n = 2; found.length && n <= MAX_PAGES; n++) {
        let next;
        try { next = parseList(j.source, await fetchHtml(pageUrl(j.source, j.url, n), { fetchImpl })); } catch (e) { if (e.waf) j.partial = e.message; break; }
        const fresh = next.filter((it) => it.url && !seen.has(it.url));
        if (!fresh.length) break;
        fresh.forEach((it) => seen.add(it.url));
        found.push(...fresh);
      }
      return found.map((it) => ({ ...it, keywords: [j.kw] }));
    }
    finally { progress({ stage: 'search', done: ++done, total: jobs.length }); }
  }), limit);
  const errors = {};
  let items = [];
  listed.forEach((r, i) => {
    if (r.ok) { items.push(...r.value); return; }
    const src = jobs[i].source;
    const msg = r.error.message || String(r.error);
    if (!errors[src] || r.error.blocked) errors[src] = msg;
  });
  // площадка ответила хотя бы на один запрос — частные ошибки не пугают человека
  for (const src of Object.keys(errors)) if (listed.some((r, i) => r.ok && jobs[i].source === src)) delete errors[src];
  // площадка оборвала обход страниц блокировкой — человек должен знать, что показано не всё
  jobs.forEach((j) => { if (j.partial) errors[j.source] = `показано не всё: ${j.partial}`; });
  items = dedupe(items);
  // догрузка карточек: цены/срока нет в списке — берём из самой закупки
  // кэш карточек: цена/срок/заказчик уже загруженных закупок не запрашиваются второй раз
  const cache = state.details || (state.details = {});
  for (const it of items) { const c = cache[it.url]; if (c) { it.price ||= c.price || null; it.deadline ||= c.deadline || null; it.customer ||= c.customer || ''; } }
  // весь поиск — не дольше ~2 минут: карточки, что не успели, догрузятся в следующий раз (список показан целиком)
  const stopAt = started + (fetchImpl && fetchImpl.noGap ? Infinity : 110000);
  const need = items.filter((it) => (!it.price || !it.deadline || !it.customer) && !cache[it.url]).slice(0, detailLimit);
  if (need.length) {
    let d = 0;
    progress({ stage: 'details', done: 0, total: need.length });
    await pool(need.map((it) => async () => {
      if (Date.now() > stopAt) { progress({ stage: 'details', done: ++d, total: need.length }); return; }
      try {
        const det = parseDetail(await fetchHtml(it.url, { fetchImpl, waits: [] }));
        cache[it.url] = { price: det.price || null, deadline: det.deadline || null, customer: det.customer || '' };
        it.price ||= det.price || null; it.deadline ||= det.deadline || null; it.customer ||= det.customer || '';
        if ((!it.title || it.title.length < 6) && det.title) it.title = det.title;
      } finally { progress({ stage: 'details', done: ++d, total: need.length }); }
    }), limit);
    items = dedupe(items);
  }
  items = items.filter((it) => stillOpen(it, now));
  const fresh = new Set();
  for (const it of items) {
    const key = `${it.source}:${it.id}`;
    it.key = key;
    it.label = SOURCES[it.source].label;
    it.fresh = !state.seen[key];
    if (it.fresh) { state.seen[key] = now.toISOString(); fresh.add(key); }
  }
  items.sort((a, b) => (b.fresh - a.fresh) || (Number(String(b.id).replace(/\D/g, '')) - Number(String(a.id).replace(/\D/g, ''))));
  if (dir) {
    state.details = Object.fromEntries(Object.entries(state.details || {}).slice(-5000));
    const seen = Object.entries(state.seen).sort((a, b) => String(b[1]).localeCompare(String(a[1]))).slice(0, MAX_SEEN);
    state.seen = Object.fromEntries(seen);
    state.last = { at: now.toISOString(), keywords: words, swarm, total: items.length, fresh: fresh.size, errors, items };
    saveState(dir, state);
  }
  return { at: now.toISOString(), keywords: words, swarm, items, total: items.length, fresh: fresh.size, errors, ms: Date.now() - started,
    requests: jobs.length + need.length };
}

function last(dir) { return loadState(dir).last; }

module.exports = { MODES, filterPrice, toExcel, search, last, loadState, saveKeywords, splitKeywords, joinKeywords, parseList, parseDetail, parsePrice, parseDate, dedupe, searchUrls, SOURCES };
