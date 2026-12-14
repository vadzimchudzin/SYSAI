'use strict';
// Opt-in adapter. Only the desktop main process receives the configured URL and token.
const LIMIT = 12 * 1024 * 1024;
const MAX_PHOTO = 8 * 1024 * 1024;
function serviceConfig(env) {
  const source = env.SYSAI_DESKTOP_INVOICE_URL?.trim();
  if (!source) return null;
  let url;
  try { url = new URL(source); } catch { throw new Error('Некорректный адрес сервиса накладных.'); }
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if (url.username || url.password || url.search || url.hash || url.pathname !== '/' ||
      (url.protocol !== 'https:' && !(loopback && url.protocol === 'http:'))) {
    throw new Error('Сервис накладных: нужен HTTPS-адрес без пути или локальный HTTP.');
  }
  const token = env.SYSAI_DESKTOP_INVOICE_TOKEN || '';
  if ((!loopback && !token) || /[^\x21-\x7e]/.test(token)) throw new Error('Настройте токен сервиса накладных.');
  return {origin: url.origin, token};
}
function docPath(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('Неверный идентификатор накладной.');
  return `/api/invoices/${id}`;
}
function revision(value) {
  if (Number.isSafeInteger(value) && value > 0) return value;
  throw new Error('Неверная версия карточки.');
}
async function readLimited(response) {
  const reader = response.body?.getReader();
  if (!reader) return Buffer.alloc(0);
  const chunks = [];
  let count = 0;
  try {
    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      count += value.byteLength;
      if (count > LIMIT) { await reader.cancel(); throw new Error('Слишком большой ответ сервиса накладных.'); }
      chunks.push(Buffer.from(value));
    }
  } finally { reader.releaseLock(); }
  return Buffer.concat(chunks, count);
}
function createClient(env = {}, fetcher = globalThis.fetch) {
  async function request(path, method = 'GET', body, type = 'application/json', binary = false, timeout = 30000) {
    const cfg = serviceConfig(env);
    if (!cfg) throw new Error('Сервис накладных не подключён.');
    const headers = {};
    if (cfg.token) headers.Authorization = `Bearer ${cfg.token}`;
    if (body !== undefined) headers['Content-Type'] = type;
    const data = body !== undefined && type === 'application/json' ? JSON.stringify(body) : body;
    if (typeof data === 'string' && Buffer.byteLength(data) > 524288) throw new Error('Черновик слишком большой.');
    let response;
    try {
      response = await fetcher(`${cfg.origin}${path}`, {method, headers, body: data,
        redirect: 'error', signal: AbortSignal.timeout(timeout)});
    } catch { throw new Error('Нет связи с сервисом накладных.'); }
    if (!response.ok) {
      await response.body?.cancel().catch(() => {});
      const errors = {401:'Нет доступа к сервису накладных.', 403:'Нет доступа к сервису накладных.', 404:'Карточка или операция не найдена.', 409:'Карточка изменилась. Откройте её заново.', 413:'Файл или черновик слишком большой.', 415:'Нужна фотография JPEG или PNG.', 422:'Проверьте поля карточки и условия операции.', 503:'Сервис или нужная функция недоступны.'};
      throw new Error(errors[response.status] || `Сервис накладных вернул ошибку (${response.status}).`);
    }
    let buffer;
    try { buffer = await readLimited(response); }
    catch { throw new Error('Ответ сервиса накладных неполный или слишком большой.'); }
    const mime = response.headers.get('content-type')?.split(';')[0];
    if (binary) {
      if (!binary.includes(mime)) throw new Error('Неожиданный формат файла.');
      return {mime, base64: buffer.toString('base64')};
    }
    if (mime !== 'application/json') throw new Error('Сервис накладных вернул ответ неизвестного формата.');
    try { return JSON.parse(buffer.toString('utf8')); }
    catch { throw new Error('Сервис накладных вернул некорректные данные.'); }
  }
  return {
    status: () => ({configured: Boolean(serviceConfig(env))}),
    list: () => request('/api/invoices'),
    card: (id) => request(docPath(id)),
    original: (id) => request(`${docPath(id)}/original`, 'GET', undefined, undefined, ['image/jpeg', 'image/png']),
    upload: (mime, bytes) => {
      if (!['image/jpeg','image/png'].includes(mime) || !(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength > MAX_PHOTO) throw new Error('Выберите JPEG или PNG до 8 МБ.');
      return request('/api/invoices', 'POST', bytes, mime);
    },
    recognize: (id, allowExternal) => request(`${docPath(id)}/recognize`, 'POST', {recognize: true, ...(allowExternal === true ? {allow_external: true} : {})}, undefined, false, 215000),
    catalog: (query) => {
      if (typeof query !== 'string' || !query.trim() || [...query.trim()].length > 300) throw new Error('Введите от 1 до 300 символов для поиска.');
      return request(`/api/catalog?${new URLSearchParams({query})}`);
    },
    save: (id, rev, draft) => request(docPath(id), 'PUT', {revision: revision(rev), draft}),
    validate: (id) => request(`${docPath(id)}/validate`),
    approve: (id, rev, confirmed) => {
      if (confirmed !== true) throw new Error('Нужна явная проверка оригинала.');
      return request(`${docPath(id)}/approve`, 'POST', {revision: revision(rev), confirmed});
    },
    export: (id, rev, format) => {
      if (!['json','csv','exchange1c'].includes(format)) throw new Error('Неизвестный формат экспорта.');
      return request(`${docPath(id)}/export?revision=${revision(rev)}&format=${format}`, 'GET', undefined, undefined, [format === 'csv' ? 'text/csv' : 'application/json']);
    },
  };
}
// Pass a private, main-only configuration object via options.env. Do not pass the
// bearer token by ambient process.env when the desktop also spawns agent children.
function registerSupplyHandlers(handle, options) {
  const client = createClient(options?.env, options?.fetcher);
  for (const [action, fn] of Object.entries(client)) handle(`supply:${action}`, fn);
}
module.exports = {createClient, registerSupplyHandlers};
