'use strict';
const fs = require('node:fs/promises');
const {constants} = require('node:fs');
const path = require('node:path');
// Narrow routes on the registered server; the credential stays in main.
const LIMIT = 12 * 1024 * 1024;
const MAX_PHOTO = 8 * 1024 * 1024;
const MAX_PAGES = 5;
const MAX_PAGE_BYTES = 24 * 1024 * 1024;
const BATCH_PATH = '/api/invoices/batches';
const EXPORT_BATCH_PATH = '/api/invoices/exports';
const MAX_EXPORT_DOCUMENTS = 48;
const EXPORT_SKIP_REASONS = ['not_available','needs_review','exchange_requirements','excel_unsupported'];
const MAX_BATCH_PAGES = 20;
const MAX_BATCH_BYTES = 64 * 1024 * 1024;
// A cold catalog may still be indexing when the first user searches.
const CATALOG_SEARCH_TIMEOUT = 120_000;
const SCOPE_CHANGED = 'Подключение или доступ к снабжению изменились.';
function batchPath(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('Неверный идентификатор пакета.');
  return `${BATCH_PATH}/${id}`;
}
function batchIndex(index) {
  if (!Number.isSafeInteger(index) || index < 0 || index >= MAX_BATCH_PAGES) throw new Error('Неверный номер страницы пакета.');
  return index;
}
function batchGroups(groups) {
  const seen = new Set();
  if (!Array.isArray(groups) || !groups.length || groups.length > MAX_BATCH_PAGES) throw new Error('Проверьте состав документов.');
  return groups.map(group => {
    if (!Array.isArray(group) || !group.length || group.length > MAX_BATCH_PAGES) throw new Error('Проверьте состав документов.');
    return group.map(value => {
      const index = batchIndex(value);
      if (seen.has(index)) throw new Error('Каждая страница должна быть назначена только один раз.');
      seen.add(index); return index;
    });
  });
}
const PHOTO_TYPES = ['image/jpeg', 'image/png'];
const JPEG_HEADER = [0xff, 0xd8, 0xff];
const PNG_HEADER = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
const MAX_CATALOG = 8 * 1024 * 1024;
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

async function readCatalog(file) {
  const invalid = () => new Error('Выберите файл каталога XLSX до 8 МБ.');
  if (typeof file !== 'string' || path.extname(file).toLowerCase() !== '.xlsx') throw invalid();
  let handle;
  try {
    if (!(await fs.stat(file)).isFile()) throw invalid();
    handle = await fs.open(file, 'r');
    const stat = await handle.stat();
    if (!stat.isFile() || !stat.size || stat.size > MAX_CATALOG) throw invalid();
    // Read no more than the upload limit even if the file grows while open.
    const bytes = Buffer.allocUnsafe(stat.size);
    let offset = 0;
    while (offset < bytes.length) {
      const { bytesRead } = await handle.read(bytes, offset, bytes.length - offset);
      if (!bytesRead) throw invalid();
      offset += bytesRead;
    }
    if ((await handle.stat()).size !== stat.size) throw invalid();
    return bytes;
  } catch {
    throw invalid(); // Do not send absolute paths or filesystem errors to the renderer.
  } finally {
    await handle?.close().catch(() => {});
  }
}
function docPath(id) {
  if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) throw new Error('Неверный идентификатор накладной.');
  return `/api/invoices/${id}`;
}
function revision(value) {
  if (Number.isSafeInteger(value) && value > 0) return value;
  throw new Error('Неверная версия карточки.');
}
const BATCH_PHOTO_LIMITS = {minimum: 1, maximum: MAX_BATCH_PAGES, maxBytes: MAX_BATCH_BYTES};
function photoCount(files, minimum, maximum) {
  if (!Array.isArray(files) || files.length < minimum || files.length > maximum) {
    throw new Error(`Выберите от ${minimum} до ${maximum} страниц накладной.`);
  }
}
function checkTotalPhotoBytes(total, maxBytes) {
  if (total > maxBytes) throw new Error(`Общий размер страниц не должен превышать ${maxBytes / 1024 ** 2} МБ.`);
}
function validatePhoto(mime, bytes) {
  if (!PHOTO_TYPES.includes(mime) || !(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength > MAX_PHOTO) {
    throw new Error('Каждая страница должна быть фотографией JPEG или PNG до 8 МБ.');
  }
  // Check the declared type before sending bytes. The service still validates the full image.
  const header = mime === 'image/jpeg' ? JPEG_HEADER : PNG_HEADER;
  if (!header.every((byte, i) => bytes[i] === byte)) throw new Error('Формат страницы не соответствует JPEG или PNG.');
}
function groupedPhotos(files, {minimum = 2, maximum = MAX_PAGES, maxBytes = MAX_PAGE_BYTES} = {}) {
  photoCount(files, minimum, maximum);
  let total = 0;
  const pages = [];
  for (const file of files) {
    const {mime, bytes} = file || {};
    validatePhoto(mime, bytes);
    total += bytes.byteLength;
    checkTotalPhotoBytes(total, maxBytes);
    const extension = mime === 'image/jpeg' ? 'jpg' : 'png';
    pages.push({mime, bytes, name: `page-${pages.length + 1}.${extension}`});
  }
  const body = new FormData();
  for (const {mime, bytes, name} of pages) {
    body.append('pages', new Blob([bytes], {type: mime}), name);
  }
  return body;
}
function photoPathType(file) {
  const invalid = () => new Error('Выберите локальные фотографии JPEG или PNG.');
  if (typeof file !== 'string' || file.includes('\0') || !path.isAbsolute(file) ||
      (process.platform === 'win32' && (!/^[a-z]:[\\/]/i.test(file) || file.slice(2).includes(':'))) ||
      (process.platform !== 'win32' && file.startsWith('//'))) throw invalid();
  switch (path.extname(file).toLowerCase()) {
    case '.jpg': case '.jpeg': return 'image/jpeg';
    case '.png': return 'image/png';
    default: throw invalid();
  }
}
async function readPhoto(file, previousBytes, cfg) {
  const invalid = () => new Error('Не удалось прочитать фотографию JPEG или PNG до 8 МБ.');
  let handle;
  try {
    // Do not open directories, links or special files. Nonblocking open also avoids
    // waiting on a FIFO if a regular file is replaced between these checks.
    if (!(await fs.lstat(file)).isFile()) throw invalid();
    if (!cfg.current()) return {};
    handle = await fs.open(file, constants.O_RDONLY | (constants.O_NOFOLLOW || 0) | (constants.O_NONBLOCK || 0));
    const stat = await handle.stat();
    if (!stat.isFile() || !stat.size || stat.size > MAX_PHOTO) throw invalid();
    const total = previousBytes + stat.size;
    if (total > MAX_BATCH_BYTES || !cfg.current()) return {total};
    const bytes = Buffer.allocUnsafe(stat.size);
    let offset = 0;
    while (offset < bytes.length) {
      const {bytesRead} = await handle.read(bytes, offset, bytes.length - offset);
      if (!bytesRead) throw invalid();
      offset += bytesRead;
    }
    if ((await handle.stat()).size !== stat.size) throw invalid();
    return {bytes, total};
  } catch {
    throw invalid(); // Never return OS error details or local paths.
  } finally {
    await handle?.close().catch(() => {});
  }
}
function validateUploadKey(uploadKey) {
  if (typeof uploadKey !== 'string' || uploadKey.length < 1 || uploadKey.length > 128 || /[^A-Za-z0-9._:-]/.test(uploadKey)) {
    throw new Error('Неверный ключ повторной загрузки пакета.');
  }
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
function createClient(service, fetcher = globalThis.fetch) {
  async function request(path, method = 'GET', body, type = 'application/json', binary = false, timeout = 30000, {scope, metadata, uploadKey, resolved} = {}) {
    const cfg = resolved ?? await service.resolve();
    if (scope != null && (scope !== cfg.consentScope || !cfg.current())) throw new Error('Подключение или доступ к снабжению изменились.');
    const headers = { Authorization: `Bearer ${cfg.token}` };
    if (uploadKey !== undefined) headers['Idempotency-Key'] = uploadKey;
    // A null type lets fetch supply the multipart Content-Type and matching boundary.
    if (body !== undefined && type !== null) headers['Content-Type'] = type;
    const data = body !== undefined && type === 'application/json' ? JSON.stringify(body) : body;
    if (typeof data === 'string' && Buffer.byteLength(data) > 524288) throw new Error('Черновик слишком большой.');
    const verifyResult = 'Обновите список и проверьте результат перед повтором.';
    let response;
    const signal = AbortSignal.timeout(timeout);
    try {
      response = await fetcher(`${cfg.base}${path}`, {method, headers, body: data,
        redirect: 'error', signal});
    } catch {
      if (signal.aborted && method === 'GET' && path.startsWith('/api/catalog?')) {
        throw new Error('Поиск по каталогу не завершился вовремя. Повторите запрос.');
      }
      throw new Error(method === 'GET' ? 'Нет связи с сервисом накладных. Повторите попытку.'
        : `Нет связи с сервисом накладных. ${verifyResult}`);
    }
    if (!response.ok) {
      await response.body?.cancel().catch(() => {});
      const errors = {401:'Нет доступа к сервису накладных.', 403:'Нет доступа к сервису накладных.', 404:'Карточка или операция не найдена.', 409:'Карточка изменилась. Откройте её заново.', 413:'Файл или черновик слишком большой.', 415:'Нужна фотография JPEG или PNG.', 422:'Проверьте поля карточки и условия операции.', 503:'Сервис или нужная функция недоступны.'};
      if (method === 'PUT' && path === '/api/catalog' && [415, 422].includes(response.status)) {
        throw new Error('Сервис не принял каталог. Проверьте формат XLSX и строки с кодами номенклатуры.');
      }
      if (method === 'GET' && path.includes('/export?')) {
        if (response.status === 409) throw new Error('Карточка изменилась или сохранённая версия больше не подтверждена. Проверьте её.');
        if (response.status === 422 && path.endsWith('&format=exchange1c')) throw new Error('Проверьте подтверждённые коды каталога по всем позициям для пакета 1С.');
        if (response.status === 422 && path.endsWith('&format=xlsx')) throw new Error('Не удалось представить данные в Excel. Попробуйте CSV или проверьте поля карточки.');
      }
      if (path === EXPORT_BATCH_PATH) {
        if ([404,405].includes(response.status)) throw new Error('Сервис пока не поддерживает выгрузку ZIP. Выгрузите накладные по одной.');
        if (response.status === 413) throw new Error('Архив слишком большой. Сузьте список или выгрузите накладные по одной.');
      }
      if (path.endsWith('/send-1c')) {
        if (response.status === 409) throw new Error('Карточка изменилась или в 1С уже есть другая ревизия накладной. Обновите карточку и сверьте документ.');
        if (response.status === 422) throw new Error('1С отклонила накладную. Проверьте поля и коды каталога.');
        if ([502, 504].includes(response.status)) throw new Error('Сервис 1С временно недоступен или отклонил токен. Проверьте настройки 1С.');
      }
      if (path === '/api/catalog/1c' && [502, 504].includes(response.status)) {
        throw new Error('Не удалось получить каталог из 1С. Проверьте адрес, токен и сервис 1С.');
      }
      throw new Error(errors[response.status] || `Сервис накладных вернул ошибку (${response.status}).`);
    }
    let buffer;
    try { buffer = await readLimited(response); }
    catch {
      throw new Error(`Ответ сервиса накладных неполный или слишком большой.${method === 'GET' ? '' : ` ${verifyResult}`}`);
    }
    if (!cfg.current()) throw new Error(SCOPE_CHANGED);
    const mime = response.headers.get('content-type')?.split(';')[0];
    if (binary) {
      if (!binary.includes(mime)) throw new Error('Неожиданный формат файла.');
      return {mime, base64: buffer.toString('base64')};
    }
    if (mime !== 'application/json') throw new Error('Сервис накладных вернул ответ неизвестного формата.');
    let result;
    try { result = JSON.parse(buffer.toString('utf8')); }
    catch { throw new Error('Сервис накладных вернул некорректные данные.'); }
    return metadata ? metadata(result, cfg) : result;
  }
  function batchRequest(path, scope, method = 'GET', body, type, binary = false, timeout, uploadKey) {
    if (typeof scope !== 'string' || !scope) throw new Error(SCOPE_CHANGED);
    return request(path, method, body, type, binary, timeout, {scope, uploadKey});
  }
  const uploadBatch = (files, scope, uploadKey, resolved) => request(BATCH_PATH, 'POST',
    groupedPhotos(files, BATCH_PHOTO_LIMITS), null, false, 60000, {scope, uploadKey, resolved});
  return {
    batchList: (scope, after) => {
      if (after === undefined) return batchRequest(BATCH_PATH, scope);
      batchPath(after);
      return batchRequest(`${BATCH_PATH}?after_batch_id=${after}`, scope);
    },
    batchGet: (id, scope) => batchRequest(batchPath(id), scope),
    batchUpload: (files, scope, uploadKey) => {
      validateUploadKey(uploadKey);
      if (typeof scope !== 'string' || !scope) throw new Error(SCOPE_CHANGED);
      return uploadBatch(files, scope, uploadKey);
    },
    batchUploadPaths: async (paths, scope, uploadKey) => {
      validateUploadKey(uploadKey);
      if (typeof scope !== 'string' || !scope) throw new Error(SCOPE_CHANGED);
      photoCount(paths, BATCH_PHOTO_LIMITS.minimum, BATCH_PHOTO_LIMITS.maximum);
      const selected = Array.from(paths, file => ({file, mime: photoPathType(file)}));
      const cfg = await service.resolve();
      const checkAccess = () => {
        if (scope !== cfg.consentScope || !cfg.current()) throw new Error(SCOPE_CHANGED);
      };
      const files = [];
      let total = 0;
      for (const {file, mime} of selected) {
        checkAccess();
        const photo = await readPhoto(file, total, cfg);
        checkAccess();
        checkTotalPhotoBytes(photo.total, MAX_BATCH_BYTES);
        total = photo.total;
        const {bytes} = photo;
        validatePhoto(mime, bytes);
        files.push({mime, bytes});
      }
      // Keep the verified registration pinned from disk access to upload.
      return uploadBatch(files, scope, uploadKey, cfg);
    },
    batchRecognize: (id, external, scope) => {
      if (external !== true) throw new Error('Нужно согласие на внешнее распознавание.');
      return batchRequest(`${batchPath(id)}/recognize`, scope, 'POST', {recognize:true, allow_external:true});
    },
    batchConfirm: (id, groups, scope) => batchRequest(`${batchPath(id)}/confirm`, scope, 'POST', {groups:batchGroups(groups)}),
    batchOriginal: (id, index, scope) => batchRequest(`${batchPath(id)}/original/${batchIndex(index)}`, scope, 'GET', undefined, undefined, PHOTO_TYPES),
    status: () => ({configured: service.configured()}),
    readiness: () => request('/api/status', undefined, undefined, undefined, undefined, undefined, {metadata: (result, cfg) => {
      if (![result?.available, result?.catalog_loaded, result?.ocr_enabled].every(value => typeof value === 'boolean')) {
        throw new Error('Сервис накладных не подтвердил готовность. Повторите подключение.');
      }
      return {available: result.available, catalog_loaded: result.catalog_loaded, ocr_enabled: result.ocr_enabled,
        ...(result.catalog_pending === true && !result.catalog_loaded ? {catalog_pending: true} : {}),
        ocr_mode: result.ocr_mode === 'openrouter' ? 'openrouter' : null,
        ...(!result.ocr_enabled && typeof result.ocr_unavailable_reason === 'string'
          ? {ocr_unavailable_reason: result.ocr_unavailable_reason.slice(0, 240)} : {}),
        ...(cfg.consentScope ? {consentScope: cfg.consentScope} : {})};
    }}),
    list: scope => request('/api/invoices', undefined, undefined, undefined, undefined, undefined, {scope}),
    card: (id) => request(docPath(id)),
    original: (id, page) => {
      const path = `${docPath(id)}/original`;
      if (page === undefined) return request(path, 'GET', undefined, undefined, PHOTO_TYPES);
      if (!Number.isSafeInteger(page) || page < 1 || page > MAX_PAGES) throw new Error('Неверный номер страницы накладной.');
      return request(`${path}/${page}`, 'GET', undefined, undefined, PHOTO_TYPES);
    },
    upload: (mime, bytes, scope) => {
      if (!PHOTO_TYPES.includes(mime) || !(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength > MAX_PHOTO) throw new Error('Выберите JPEG или PNG до 8 МБ.');
      return request('/api/invoices', 'POST', bytes, mime, false, undefined, {scope});
    },
    uploadMany: (files, scope) => request('/api/invoices/pages', 'POST', groupedPhotos(files), null, false, undefined, {scope}),
    recognize: (id, allowExternal, scope) => request(`${docPath(id)}/recognize`, 'POST', {recognize: true, ...(allowExternal === true ? {allow_external: true} : {})}, undefined, false, 215000, {scope}),
    catalog: (query) => {
      if (typeof query !== 'string' || !query.trim() || [...query.trim()].length > 300) throw new Error('Введите от 1 до 300 символов для поиска.');
      return request(`/api/catalog?${new URLSearchParams({query})}`, 'GET', undefined, undefined, false, CATALOG_SEARCH_TIMEOUT);
    },
    replaceCatalog: (bytes) => {
      if (!(bytes instanceof Uint8Array) || !bytes.byteLength || bytes.byteLength > MAX_CATALOG) throw new Error('Выберите файл каталога XLSX до 8 МБ.');
      return request('/api/catalog', 'PUT', bytes, XLSX, false, 120000);
    },
    save: (id, rev, draft) => request(docPath(id), 'PUT', {revision: revision(rev), draft}),
    validate: (id) => request(`${docPath(id)}/validate`),
    approve: (id, rev, confirmed) => {
      if (confirmed !== true) throw new Error('Нужна явная проверка оригинала.');
      return request(`${docPath(id)}/approve`, 'POST', {revision: revision(rev), confirmed});
    },
    exportBatch: (ids, format, scope) => {
      if (!['csv','xlsx','exchange1c'].includes(format)) throw new Error('Неизвестный формат экспорта.');
      if (typeof scope !== 'string' || !scope) throw new Error(SCOPE_CHANGED);
      if (!Array.isArray(ids) || !ids.length || ids.length > MAX_EXPORT_DOCUMENTS || new Set(ids).size !== ids.length) {
        throw new Error('Для выгрузки ZIP нужен список из 1–48 разных накладных.');
      }
      ids.forEach(docPath);
      return request(EXPORT_BATCH_PATH, 'POST', {document_ids:ids, format}, undefined, false, 60000, {
        scope, metadata: result => {
          const {archive_base64:base64, exported, skipped} = result || {};
          const remaining = new Set(ids);
          const invalid = () => new Error('Сервис вернул неполный результат выгрузки. Архив не скачан.');
          if (!Array.isArray(exported) || !Array.isArray(skipped) || exported.length + skipped.length !== ids.length) throw invalid();
          for (const item of exported) {
            if (!remaining.delete(item?.id) || !Number.isSafeInteger(item.revision) || item.revision < 1) throw invalid();
          }
          for (const item of skipped) {
            if (!remaining.delete(item?.id) || !EXPORT_SKIP_REASONS.includes(item.reason)) throw invalid();
          }
          // A ZIP containing files starts with the PK local-file header (UEsDB on the wire).
          if (exported.length ? (typeof base64 !== 'string' || !base64.startsWith('UEsDB')) : base64 !== null) throw invalid();
          return {exported, skipped, base64, mime:'application/zip'};
        },
      });
    },
    export: (id, rev, format, scope) => {
      if (!['json','csv','exchange1c','xlsx'].includes(format)) throw new Error('Неизвестный формат экспорта.');
      return request(`${docPath(id)}/export?revision=${revision(rev)}&format=${format}`, 'GET', undefined, undefined, [format === 'csv' ? 'text/csv' : format === 'xlsx' ? XLSX : 'application/json'],
        30000, {scope});
    },
    sendOneC: (id, rev, scope) => {
      if (typeof scope !== 'string' || !scope) throw new Error(SCOPE_CHANGED);
      return request(`${docPath(id)}/send-1c`, 'POST', {revision: revision(rev)}, undefined, false, 60000, {scope, metadata: result => {
        if (!Number.isSafeInteger(result?.revision) || !result?.exchange_1c?.status) {
          throw new Error('Сервис не подтвердил отправку в 1С. Проверьте карточку перед повтором.');
        }
        return result;
      }});
    },
    syncCatalogOneC: () => request('/api/catalog/1c', 'POST', undefined, undefined, false, 180000, {metadata: result => {
      if (!Number.isSafeInteger(result?.items) || result.items < 0 || !result?.summary) {
        throw new Error('Сервис не подтвердил загрузку каталога из 1С. Проверьте каталог перед повтором.');
      }
      return result;
    }}),
  };
}
function registerSupplyHandlers(handle, options) {
  const {replaceCatalog, ...client} = createClient(options.service, options.fetcher);
  for (const [action, fn] of Object.entries(client)) handle(`supply:${action}`, fn);
  handle('supply:importCatalog', async () => {
    // Bind the replacement confirmation to this registration, even if it is the first operation.
    await options.service.resolve();
    const selected = await options.pickCatalog();
    if (!selected) return null;
    const result = await replaceCatalog(await readCatalog(selected));
    if (![result?.records, result?.issues].every(n => Number.isSafeInteger(n) && n >= 0)) {
      throw new Error('Сервис не подтвердил замену каталога. Проверьте каталог перед повтором.');
    }
    return {records: result.records, issues: result.issues};
  });
}
module.exports = {createClient, registerSupplyHandlers};
