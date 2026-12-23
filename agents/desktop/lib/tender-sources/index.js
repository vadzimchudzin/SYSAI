'use strict';
// Реестр площадок тендеров. Каждая площадка — отдельный модуль с одним и тем же контрактом, движок поиска
// (../tenders.js) ничего не знает о конкретных сайтах. Новая площадка = новый файл + строка в BUILTIN.
//
// Контракт модуля площадки:
//   id         'icetrade'                    — ключ в выдаче, профиле и Excel
//   label      'icetrade.by'                 — подпись и хост (www. отбрасывается)
//   base       'https://icetrade.by'         — для относительных ссылок
//   pageParam  'p'                           — параметр номера страницы в выдаче
//   searchUrls(keyword, { today }) → [url]   — адреса выдачи по одному слову (today — дата по Минску, ДД.ММ.ГГГГ)
//   tenderId(pathname) → id | null           — ID закупки по пути ссылки или null, если это не карточка
//   relaxUrl?(url) → url | null              — запасной адрес, если выдача с фильтром пуста
const icetrade = require('./icetrade');
const goszakupki = require('./goszakupki');

const BUILTIN = [icetrade, goszakupki];
const registry = new Map();

function validate(source) {
  if (!source || typeof source !== 'object') throw new Error('площадка: нужен объект модуля');
  if (!/^[a-z][a-z0-9-]{1,31}$/.test(source.id || '')) throw new Error(`площадка: неверный id «${source.id}»`);
  for (const field of ['label', 'base', 'pageParam']) {
    if (typeof source[field] !== 'string' || !source[field]) throw new Error(`площадка ${source.id}: нет поля ${field}`);
  }
  for (const fn of ['searchUrls', 'tenderId']) {
    if (typeof source[fn] !== 'function') throw new Error(`площадка ${source.id}: нет функции ${fn}`);
  }
  if (new URL(source.base).protocol !== 'https:') throw new Error(`площадка ${source.id}: только https`);
  return Object.freeze({ relaxUrl: null, ...source });
}

function register(source) {
  const s = validate(source);
  registry.set(s.id, s);
  return s;
}

function unregister(id) {
  if (BUILTIN.some((s) => s.id === id)) throw new Error(`встроенную площадку ${id} не удалить — отключите её в профиле`);
  return registry.delete(id);
}

for (const s of BUILTIN) register(s);

const get = (id) => registry.get(id) || null;
const all = () => [...registry.values()];
const ids = () => [...registry.keys()];

// Выбор площадок из профиля: неизвестные и дубли отбрасываются, пустой выбор = все площадки.
function pick(wanted) {
  const list = (Array.isArray(wanted) ? wanted : []).filter((id, i, arr) => registry.has(id) && arr.indexOf(id) === i);
  return list.length ? list.map(get) : all();
}

const describe = (list = all()) => list.map((s) => ({ id: s.id, label: s.label, base: s.base }));

module.exports = { register, unregister, get, all, ids, pick, describe };
