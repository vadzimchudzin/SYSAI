'use strict';
// Поиск тендеров для коммерческого отдела: icetrade.by и goszakupki.by по ключевым словам.
// Оба сайта открываются только с белорусских IP, поэтому ходит сам ПК (главный процесс окна), а не сервер SYSAI.
// «Рой» — запросы (ключевое слово × площадка) и догрузка карточек идут параллельно, а не по одному.
// Площадки — отдельные модули (./tender-sources): движок не знает адресов и разметки конкретных сайтов.
const fs = require('node:fs');
const path = require('node:path');
const sources = require('./tender-sources');

const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36';
const MAX_SEEN = 5000;

// ── ключевые слова ───────────────────────────────────────────────────────────
function splitKeywords(text) {
  // Запятая между цифрами — часть числа (например, «кабель 2,5 мм»).
  const list = (Array.isArray(text) ? text : [text])
    .flatMap(value => String(value ?? '').split(/[|*;~\n\r]+|(?<!\d),|,(?!\d)/));
  const out = [];
  const seen = new Set();
  for (const raw of list) {
    const k = raw.replace(/\s+/g, ' ').trim();
    const key = k.toLowerCase();
    if (k && !seen.has(key)) { seen.add(key); out.push(k); }
  }
  return out;
}
const joinKeywords = (list) => splitKeywords(list).join('*|');

function stateFile(dir) { return path.join(dir, 'tenders.json'); }
// Выбранные площадки профиля: только известные, без дублей; пустой список — все площадки.
function cleanSources(list) {
  const known = new Set(sources.ids());
  return (Array.isArray(list) ? list : []).map(String).filter((id, i, arr) => known.has(id) && arr.indexOf(id) === i);
}
function loadState(dir) {
  try {
    const s = JSON.parse(fs.readFileSync(stateFile(dir), 'utf8'));
    return { keywords: splitKeywords(s.keywords || []), sources: cleanSources(s.sources), seen: s.seen && typeof s.seen === 'object' ? s.seen : {}, last: s.last || null };
  } catch { return { keywords: [], sources: [], seen: {}, last: null }; }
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
function saveSources(dir, list) {
  const state = loadState(dir);
  state.sources = cleanSources(list);
  saveState(dir, state);
  return profileSources(state);
}
// Площадки для окна: все подключённые и отметка, какие ищутся по профилю.
function profileSources(state) {
  const on = new Set(sources.pick(state.sources).map((s) => s.id));
  return sources.describe().map((s) => ({ ...s, on: on.has(s.id) }));
}

// ── HTML ─────────────────────────────────────────────────────────────────────
const ENT = { amp: '&', lt: '<', gt: '>', quot: '"', apos: "'", nbsp: ' ', laquo: '«', raquo: '»', ndash: '–', mdash: '—', hellip: '…', shy: '' };
function decodeEntities(s) {
  return String(s || '').replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (m, e) => {
    if (e[0] === '#') {
      const n = e[1] === 'x' || e[1] === 'X' ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      return n <= 0x10ffff ? String.fromCodePoint(n) : m;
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
  if (+mo < 1 || +mo > 12 || +d < 1 || +d > new Date(Date.UTC(+y, +mo, 0)).getUTCDate() || +hh > 23 || +mm > 59) return null;
  return { text: `${d}.${mo}.${y}${hh ? ` ${hh.padStart(2, '0')}:${mm}` : ''}`, iso: `${y}-${mo}-${d}${hh ? `T${hh.padStart(2, '0')}:${mm}` : ''}` };
}
const ORG = /(ОАО|ЗАО|ООО|ОДО|ЧУП|ЧТУП|РУП|КУП|КУПП|УП|ГУ|ГП|ГУО|ГПО|СООО|ИООО|ИП|ПУП|ОАО|учреждени|предприяти|завод|комбинат|управлени|исполнительн|министерств|комитет|холдинг|компани|объединени|больниц|поликлиник|университет|колледж|«|")/i;

function anchors(html) {
  const out = [];
  const re = /<a\b[^>]*?\shref\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))[^>]*>([\s\S]*?)<\/a>/gi;
  let m;
  while ((m = re.exec(html))) out.push({ raw: m[0], href: decodeEntities(m[1] || m[2] || m[3]), inner: m[4] });
  return out;
}

function tenderLink(source, href) {
  const src = sources.get(source);
  if (!src) return null;
  let url;
  try { url = new URL(href, src.base); } catch { return null; }
  if (!/^https?:$/.test(url.protocol) || url.host.replace(/^www\./, '') !== src.label ||
      url.username || url.password) return null;
  const id = src.tenderId(url.pathname);
  if (!id) return null;
  url.protocol = 'https:';
  return { source, id, url: url.href };
}

const END_LABEL = /окончани|до какого|предложени[яй]\s+до|срок\s+подачи|при[её]м\S*\s+до/i;
const OTHER_DATE = /публикац|опубликован|размещен|начал|вскрыти|подведени|проведени|обновлен/i;
function endDate(value) {
  // В интервале «с … по …» важна вторая дата.
  return parseDate(value.match(new RegExp(DATE.source, 'g'))?.at(-1));
}

// В выдаче встречаются одновременно таблица, отдельные карточки и ссылки-дубли.
function parseList(source, html) {
  const found = new Map();
  const links = (fragment) => anchors(fragment).map((a) => ({ ...a, link: tenderLink(source, a.href) })).filter((a) => a.link);
  let headers = [];
  for (const row of rows(html)) {
    const cs = cells(row);
    const rowLinks = links(row);
    if (!rowLinks.length) {
      if (cs.some((c) => c.tag === 'th')) headers = cs.map((c) => c.text);
      continue;
    }
    const a = rowLinks.find((x) => text(x.inner).length >= 6) || rowLinks[0];
    const titleCell = cs.find((c) => c.html.includes(a.raw));
    const title = text(a.inner) || titleCell?.text || '';
    let price = null; let deadline = null; let candidate = null; let customer = ''; let number = ''; let status = '';
    for (const [i, c] of cs.entries()) {
      if (c === titleCell) continue;
      const label = headers.length === cs.length ? headers[i] : '';
      const date = endDate(c.text);
      if (date) {
        if (END_LABEL.test(label || c.text)) deadline = date;
        else if (!OTHER_DATE.test(label || c.text)) candidate = date;
        continue;
      }
      if (!price) { const p = parsePrice(c.text); if (p) { price = p; continue; } }
      if (!number && /^(?:auc|№)?\s*[\w-]*\d{4,}[\w/-]*$/i.test(c.text) && c.text.length < 30) { number = c.text.replace(/^№\s*/, ''); continue; }
      if (!customer && c.text.length > 4 && ORG.test(c.text) && !/^\d/.test(c.text)) { customer = c.text; continue; }
      if (!status && /(приём|прием|подач|заверш|отмен|рассмотр|состоял|объявлен|продлен|активн)/i.test(c.text) && c.text.length < 60) status = c.text;
    }
    if (!customer && titleCell) {
      const extra = titleCell.text.replace(title, '').replace(/^[\s,.:;–-]+/, '').trim();
      if (extra.length > 4 && ORG.test(extra)) customer = extra;
    }
    if (!price && titleCell) price = parsePrice(titleCell.text);
    const item = { ...a.link, title: title.slice(0, 400), customer: customer.slice(0, 300), price, deadline: deadline || candidate, number, status };
    const prev = found.get(item.id);
    if (prev) enrich(prev, item);
    else found.set(item.id, item);
  }
  for (const { inner, link } of links(html)) {
    const title = text(inner).slice(0, 400);
    const prev = found.get(link.id);
    if (!prev) found.set(link.id, { ...link, title, customer: '', price: null, deadline: null, number: '', status: '' });
    else if (prev.title.length < 6 && title.length > prev.title.length) prev.title = title;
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
    if (!out.deadline && END_LABEL.test(label)) out.deadline = endDate(value);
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
const GAP = { normal: 1000, swarm: 400 };
const nextAt = {};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function polite(url, gapMs) {
  if (!gapMs) return;
  let host = ''; try { host = new URL(url).host; } catch { /* */ }
  const now = Date.now();
  const at = Math.max(now, nextAt[host] || 0);
  nextAt[host] = at + gapMs + Math.floor(Math.random() * gapMs / 2);
  if (at > now) await sleep(at - now);
}
const WAF = /Доступ\s+к\s+странице\s+был\s+заблокирован|не\s+удовлетворяют\s+политике\s+безопасности/i;
async function fetchHtml(url, opts = {}) {
  const waits = opts.waits || [30000, 90000];
  for (let i = 0; ; i++) {
    try { await polite(url, opts.gapMs); opts.onRequest(); return await fetchOnce(url, opts); }
    catch (err) {
      if (!err.waf || i >= waits.length || !opts.gapMs) throw err;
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
    if (/title[^>]*>\s*(?:captcha|just a moment|проверка браузера)|подтвердите, что вы не робот/i.test(html)) {
      throw new Error('площадка запросила проверку в браузере');
    }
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

// Обе площадки показывают сроки по минскому времени (UTC+3), а не в часовом поясе ПК.
function today(now) {
  return new Date(now.getTime() + 3 * 3600000).toISOString().slice(0, 10).split('-').reverse().join('.');
}
function searchUrls(source, keyword, now = new Date()) {
  const src = sources.get(source);
  if (!src) throw new Error(`неизвестная площадка ${source}`);
  return src.searchUrls(keyword, { today: today(now) });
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
function stillOpen(item, now) {
  const iso = item.deadline?.iso;
  if (!iso) return true;
  return Date.parse(`${iso.length > 10 ? iso : iso + 'T23:59:59.999'}+03:00`) >= now.getTime();
}

const itemKey = (it) => `${it.source}:${it.id}`;
function enrich(prev, item) {
  for (const field of ['price', 'customer', 'number', 'status']) prev[field] ||= item[field];
  if (!prev.title || (prev.title.length < 6 && item.title?.length > prev.title.length)) prev.title = item.title;
  if (item.deadline && (!prev.deadline || item.deadline.iso > prev.deadline.iso)) prev.deadline = item.deadline;
  for (const kw of item.keywords || []) if (!prev.keywords.includes(kw)) prev.keywords.push(kw);
}

// Собираем повторные выдачи одного ID до загрузки карточек. Разные ID одной площадки не склеиваем.
function byId(items) {
  const unique = new Map();
  for (const it of items) {
    const key = itemKey(it);
    if (unique.has(key)) enrich(unique.get(key), it);
    else unique.set(key, { ...it, keywords: [...(it.keywords || [])] });
  }
  return [...unique.values()];
}

function dedupe(items) {
  const unique = byId(items);
  const groups = new Map();
  for (const it of unique) {
    const customer = norm(it.customer);
    // «Поставка насосов центробежных» и «Насосы центробежные» — один предмет.
    const title = norm(it.title).replace(/^(поставка|закупка) /, '').replace(/([а-я]{4,})(ов|ы|ые|ых)(?= |$)/g, '$1');
    if (title.length < 10 || customer.length < 5 || !it.price?.amount || !it.price.currency || !it.deadline?.iso) continue;
    const key = [title, customer, it.price.amount, it.price.currency, it.deadline.iso.slice(0, 10)].join('|');
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(it);
  }
  const merged = new Set();
  for (const group of groups.values()) {
    if (group.length !== 2) continue; // несколько похожих лотов — соответствие неоднозначно
    const [a, b] = group;
    if (a.source === b.source || (a.deadline.iso.length > 10 && b.deadline.iso.length > 10 && a.deadline.iso !== b.deadline.iso)) continue;
    enrich(a, b);
    a.also = [...(a.also || []), { source: b.source, url: b.url }];
    merged.add(b);
  }
  return unique.filter((it) => !merged.has(it));
}

// Рой влияет только на параллелизм, но не на полноту выдачи.
const MODES = { normal: { label: 'Без роя — по одному запросу', limit: 1 }, swarm: { label: 'Рой — роевые агенты параллельно', limit: 3 } };
const MAX_PAGES = 2000;
function pageUrl(source, url, n) {
  if (n <= 1) return url;
  return `${url}&${sources.get(source).pageParam}=${n}`;
}

function filterPrice(items, from, to, keepUnpriced = true) {
  const lo = Number(from) > 0 ? Number(from) : null; const hi = Number(to) > 0 ? Number(to) : null;
  if (lo == null && hi == null && keepUnpriced) return items;
  return items.filter((it) => !it.price ? keepUnpriced : (lo == null || it.price.amount >= lo) && (hi == null || it.price.amount <= hi));
}

const { toExcel } = require('./tenders-xlsx');

// Не превращаем страницу входа или новую разметку в успешный отчёт «0 закупок».
const EMPTY_LIST = /ничего не найден|не найден[оыа]? (?:ни одн|запис|закуп|тендер|результат|данн)|(?:запис|закуп|тендер|результат|данн)\S* (?:не найден|отсутству|нет)|нет (?:запис|закуп|тендер|результат|данн)|(?:найдено|всего)(?: [а-яё]+)?\s*:?\s*0\b|no (?:results|records|data)/i;

// Номер из навигации позволяет дойти до следующей страницы даже через пустую
// или повторную. Ссылки не запрашиваем напрямую: сохраняем фильтры и адрес площадки.
function lastPageHint(source, url, html) {
  const base = new URL(url);
  let last = 1;
  for (const a of anchors(html)) {
    let link;
    try { link = new URL(a.href, base); } catch { continue; }
    if (link.origin !== base.origin || link.pathname !== base.pathname) continue;
    const n = Number(link.searchParams.get(sources.get(source).pageParam));
    if (Number.isSafeInteger(n) && n > last) last = n;
  }
  return last;
}

async function search({ dir, keywords, sources: only, keepProfile = false, swarm = true, fetchImpl, onProgress, detailLimit = Infinity, now = new Date() } = {}) {
  const state = dir ? loadState(dir) : { keywords: [], sources: [], seen: {} };
  const picked = sources.pick(cleanSources(only).length ? cleanSources(only) : state.sources);
  const words = splitKeywords(keywords && (Array.isArray(keywords) ? keywords.length : String(keywords).trim()) ? keywords : state.keywords);
  if (!words.length) throw new Error('Не заданы ключевые слова. Введите их в панели «Тендеры» через запятую или по одному на строку.');
  const started = Date.now();
  const limit = (swarm ? MODES.swarm : MODES.normal).limit;
  let requests = 0;
  const opts = { fetchImpl, gapMs: fetchImpl?.noGap ? 0 : (swarm ? GAP.swarm : GAP.normal), onRequest: () => { requests++; } };
  const progress = (p) => { try { onProgress?.(p); } catch { /* окно закрыто — поиск идёт дальше */ } };
  const issues = new Map();
  function warn(source, context, error) {
    if (!issues.has(source)) issues.set(source, []);
    issues.get(source).push(`${context}: ${error.message || error}`);
  }

  const jobs = [];
  for (const kw of words) for (const { id: source } of picked) for (const url of searchUrls(source, kw, now)) jobs.push({ kw, source, url });
  let done = 0;
  const listed = await pool(jobs.map(({ kw, source, url }) => async () => {
    const found = new Map();
    let page = 1; let last = 1;
    const report = () => progress({ stage: 'search', done, total: jobs.length, source, keyword: kw, page });
    try {
      for (; page <= MAX_PAGES; page++) {
        report();
        try {
          let html = await fetchHtml(pageUrl(source, url, page), opts);
          let batch = parseList(source, html);
          const relaxed = page === 1 && !batch.length && sources.get(source).relaxUrl?.(url);
          if (relaxed && relaxed !== url && lastPageHint(source, url, html) === 1) {
            url = relaxed;
            html = await fetchHtml(url, opts);
            batch = parseList(source, html);
          }
          last = Math.max(last, lastPageHint(source, url, html));
          if (page === 1 && !batch.length && !EMPTY_LIST.test(text(html))) {
            warn(source, `«${kw}», стр. 1`, new Error('не удалось распознать выдачу площадки — проверьте страницу в браузере'));
          }
          const size = found.size;
          for (const it of batch) {
            if (found.has(it.id)) enrich(found.get(it.id), it);
            else found.set(it.id, { ...it, keywords: [kw], page });
          }
          if (found.size === size && page >= last) break;
          if (page === MAX_PAGES) {
            warn(source, `«${kw}»`, new Error(`достигнут предел в ${MAX_PAGES} страниц`));
            break;
          }
        } catch (error) {
          warn(source, `«${kw}», стр. ${page}`, error);
          if (error.blocked || page >= last) break;
        }
      }
      return [...found.values()];
    } finally { done++; report(); }
  }), limit);

  let items = byId(listed.flatMap((r, i) => {
    if (r.ok) return r.value;
    warn(jobs[i].source, `«${jobs[i].kw}»`, r.error);
    return [];
  }));
  // Не берём даты из старого снимка: заказчик мог продлить подачу предложений.
  const need = items.filter((it) => !it.price || !it.deadline || !it.customer || !it.title).slice(0, detailLimit);
  let completed = 0;
  const details = await pool(need.map((it) => async () => {
    const report = () => progress({ stage: 'details', done: completed, total: need.length, source: it.source, keyword: it.keywords[0], page: it.page });
    report();
    try {
      const det = parseDetail(await fetchHtml(it.url, opts));
      it.price ||= det.price || null;
      it.customer ||= det.customer || '';
      if (det.deadline) it.deadline = det.deadline;
      if ((!it.title || it.title.length < 6) && det.title) it.title = det.title;
    } finally { completed++; report(); }
  }), limit);
  details.forEach((r, i) => {
    if (!r.ok) warn(need[i].source, `карточка ${need[i].id}`, r.error);
  });

  // Закрытый лот с другой площадки не должен скрыть ещё активную закупку.
  items = dedupe(items.filter((it) => stillOpen(it, now)));
  const errors = {};
  for (const [source, messages] of issues) {
    const prefix = items.some((it) => it.source === source || it.also?.some((a) => a.source === source)) ? 'показано не всё: ' : '';
    errors[source] = prefix + messages.slice(0, 3).join('; ') + (messages.length > 3 ? ` (ещё ${messages.length - 3})` : '');
  }
  const at = now.toISOString();
  let fresh = 0;
  for (const it of items) {
    delete it.page;
    it.key = itemKey(it);
    it.label = sources.get(it.source)?.label || it.source;
    const keys = [it.key, ...(it.also || []).map((a) => itemKey(tenderLink(a.source, a.url)))];
    it.fresh = !keys.some((key) => state.seen[key]);
    if (it.fresh) fresh++;
    for (const key of keys) state.seen[key] = at;
  }
  items.sort((a, b) => (b.fresh - a.fresh) || (Number(String(b.id).replace(/\D/g, '')) - Number(String(a.id).replace(/\D/g, ''))));
  const result = { at, keywords: words, sources: picked.map((s) => s.id), swarm, total: items.length, fresh, errors, items, ms: Date.now() - started, requests };
  // Пустая выдача при сбоях — не доказательство, что тендеров нет.
  if (dir && (items.length || !issues.size)) {
    if (!keepProfile) state.keywords = words;
    state.seen = Object.fromEntries(Object.entries(state.seen).sort((a, b) => String(b[1]).localeCompare(String(a[1]))).slice(0, MAX_SEEN));
    state.last = result;
    saveState(dir, state);
  }
  return result;
}

function last(dir) { return loadState(dir).last; }

module.exports = { MODES, filterPrice, toExcel, search, last, loadState, saveKeywords, saveSources, profileSources, splitKeywords, joinKeywords,
  parseList, parseDetail, parsePrice, parseDate, dedupe, searchUrls, sources };
// Совместимость: { id: { label, base } } всех подключённых площадок, включая добавленные позже.
Object.defineProperty(module.exports, 'SOURCES', { enumerable: true,
  get: () => Object.fromEntries(sources.all().map((s) => [s.id, { label: s.label, base: s.base }])) });
