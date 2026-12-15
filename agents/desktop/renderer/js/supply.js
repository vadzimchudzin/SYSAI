import { h, icon } from './dom.js';
import { STAGES, CARDS, HEADERS, ITEMS, HEADER_GROUPS, ITEM_GROUPS, HEADER_LABELS, ITEM_LABELS, QUEUES, queueInvoices, approved, candidateList, canChoose, checkedSavedCard, catalogQuery, clearMatch, questionContext, selectedMaterial, validatedMaterial, stageStates, pendingInitialRecognition, uncertainField, explicitPagePartition } from './supply-model.mjs';

const text = (value) => h('p', { text: value });
const btn = (label, click, disabled = false, kind = '') => h('button', { class: `btn ${kind}`, type: 'button', text: label, onclick: click, disabled });
const localCopy = (draft) => structuredClone(draft || { items: [] });
const suggestionCopy = (draft) => {
  const copy = localCopy(draft);
  // OCR output is never a human catalog choice, even if a provider returns a status.
  for (const row of copy.items) clearMatch(row);
  return copy;
};
const recheckTotals = ['subtotal', 'vat', 'total'];
const recheckItemFields = ['quantity', 'unit_price', 'vat_rate', ...recheckTotals];
const auditValue = value => typeof value === 'string' || Number.isFinite(value) ? String(value) : '—';

function recheckAudit(card) {
  const audit = card?.ocr_recheck;
  if (audit?.status !== 'applied' || !Array.isArray(audit.changes)) return null;
  const changes = audit.changes.slice(0, 16).flatMap(change => {
    const {row, field, page, previous, printed} = change || {};
    if (!Number.isSafeInteger(page) || page < 1 || typeof printed !== 'string' || !printed.trim()) return [];
    const total = row === null;
    if (total ? !recheckTotals.includes(field) : !Number.isSafeInteger(row) || row < 0 || !recheckItemFields.includes(field)) return [];
    const label = total ? `Итог · ${HEADER_LABELS[field]}` : `Позиция ${row + 1} · ${ITEM_LABELS[field]}`;
    return [h('li', {text:`${label}: ${auditValue(previous)} → ${printed} (стр. ${page})`})];
  });
  return changes.length ? h('details', {class:'supply-recheck-audit'},
    h('summary', {text:'ИИ перепроверил по оригиналу'}),
    text('Это история распознавания, а не подтверждение накладной. Сверьте изменения с оригиналом.'),
    h('ul', {}, changes)) : null;
}

const imageTypes = ['image/jpeg', 'image/png'];
const maxPhoto = 8 * 1024 * 1024;
const maxGroupedPhotos = 5;
const maxGroupedBytes = 24 * 1024 * 1024;
const maxBatchPhotos = 20;
const maxBatchBytes = 64 * 1024 * 1024;
const scopeChanged = 'Подключение или доступ к снабжению изменились.';
const retryableJob = job => ['failed','consent','retryReady'].includes(job.state);
const batchRecovery = {
  authorization_changed: 'Доступ к распознаванию изменился. Проверьте подключение агента и разрешение Vision, затем повторите.',
  budget_exceeded: 'Лимит распознавания исчерпан. Попросите администратора проверить лимит и повторите обработку позже.',
  recognition_unavailable: 'Распознавание недоступно. Проверьте модель и настройки OpenRouter в SYS AI, затем повторите.',
  classification_failed: 'Не удалось распределить страницы. Повторите обработку сохранённых фото.',
  interrupted: 'Обработка прервалась. Продолжите с сохранённого пакета.',
  extraction_failed: 'Не удалось получить данные всех документов. Повтор обработает только незавершённые карточки.',
};
export const incompleteExtractionWarning = 'Часть позиций могла не распознаться. Откройте неполный черновик и сверьте все страницы с оригиналами.';
const retainedPartial = (batch, group) => batch.status !== 'running' && group.error === 'extraction_incomplete' && !!group.invoice_id;
const recognitionRetry = 'Фото уже сохранено. Повторите распознавание без загрузки.';
const ocrUnavailableReasons = new Map([
  ['Agent access does not allow Vision', 'Попросите администратора разрешить этому агенту распознавание изображений (Vision).'],
  ['Select an image-capable invoice recognition model in SYSAI settings', 'В настройках SYSAI выберите для распознавания накладных модель с поддержкой изображений.'],
  ['Configure an OpenRouter API key in SYSAI settings to enable invoice recognition', 'Добавьте ключ API OpenRouter в настройках SYSAI, чтобы включить распознавание накладных.'],
]);
const ocrUnavailable = data => data?.ocr_enabled === false || data?.ocr_status === 'unavailable'
  ? `Автоматическое распознавание недоступно. ${ocrUnavailableReasons.get(data.ocr_unavailable_reason) || 'Проверьте настройки распознавания накладных в SYSAI или обратитесь к администратору.'}`
  : null;
// IPC discards HTTP error bodies. Keep only known public adapter messages;
// arbitrary exceptions can include private diagnostics even when short.
const recognitionErrors = new Map([
  ['Сервис накладных вернул ошибку (429).', 'Достигнут лимит или исчерпан бюджет распознавания. Повторите позже или обратитесь к администратору.'],
  ['Нет доступа к сервису накладных.', 'Нет доступа к сервису накладных. Проверьте разрешения агента.'],
  ['Сервис или нужная функция недоступны.', 'Сервис или нужная функция недоступны. Повторите позже.'],
  ['Нет связи с сервисом накладных. Обновите список и проверьте результат перед повтором.', 'Нет связи с сервисом накладных. Проверьте подключение.'],
  ['Карточка или операция не найдена.', 'Карточка или операция не найдена. Обновите список.'],
  ['Карточка изменилась. Откройте её заново.', 'Карточка изменилась. Откройте её заново.'],
  ['Проверьте поля карточки и условия операции.', 'Проверьте поля карточки и условия операции.'],
]);
const publicRecognitionError = error => typeof error?.message === 'string' && error.message.length <= 240
  ? recognitionErrors.get(error.message) : undefined;
// Only reason identifiers cross the display boundary. Ignore API explanation,
// provider status and any other payload fields, even for a known reason.
const diagnosticMessages = new Map([
  ['provider_timeout', 'Сервис распознавания не ответил вовремя. Повторите позже.'],
  ['provider_http_error', 'Сервис распознавания отклонил запрос. Повторите позже или обратитесь к администратору.'],
  ['provider_transport', 'Не удалось связаться с сервисом распознавания. Повторите позже.'],
  ['provider_invalid_envelope', 'Сервис распознавания вернул ответ без результата. Повторите позже или обратитесь к администратору.'],
  ['invalid_json', 'Модель вернула некорректный JSON. Повторите распознавание или заполните накладную вручную.'],
  ['malformed_result', 'Модель вернула строки или реквизиты в неподдерживаемом формате. Повторите распознавание или заполните их вручную.'],
  ['invalid_draft', 'Не удалось разобрать поля накладной. Повторите распознавание или заполните их вручную.'],
  ['invalid_page_coverage', 'В ответе модели не удалось подтвердить все страницы. Проверьте порядок и читаемость фото перед повтором.'],
  ['incomplete_rows', 'Не удалось подтвердить все товарные строки. Сверьте черновик с оригиналом.'],
  ['original_unreadable', 'Не удалось открыть сохранённый оригинал. Проверьте, открывается ли фото, или обратитесь к администратору.'],
  ['recognition_failed', 'Не удалось получить черновик. Повторите распознавание или заполните накладную вручную.'],
]);
const diagnosticMessage = diagnostic => diagnosticMessages.get(diagnostic?.reason);
const recognitionFailure = (code, diagnostic) => diagnosticMessage(diagnostic) || legacyRecognitionFailure(code);
const legacyRecognitionFailure = code => code === 'openrouter_failed' ? 'OpenRouter не смог обработать фото.' :
  code === 'local_failed' ? 'Локальное распознавание не удалось.' : 'Не удалось распознать фото.';
const cardRecognitionFailure = card => card.ocr_status === 'failed' || card.ocr_error === 'extraction_incomplete'
  ? diagnosticMessage(card.ocr_diagnostic) || (card.ocr_error === 'extraction_incomplete'
    ? incompleteExtractionWarning : legacyRecognitionFailure(card.ocr_error)) : null;
const issueLabels = {missing:'не заполнено',unreadable:'неразборчиво',invalid_text:'ожидается текст',invalid_number:'неверное число',invalid_date:'неверная дата',invalid_currency_format:'ожидается трёхбуквенный код валюты',vat_rate_out_of_range:'ставка вне диапазона 0–100',line_subtotal_mismatch:'не совпадает с количеством × ценой',line_vat_mismatch:'не совпадает с рассчитанным НДС',line_total_mismatch:'не совпадает с суммой и НДС строки',invoice_total_mismatch:'не совпадает с суммой и НДС накладной',line_sum_mismatch:'не совпадает с итогом позиций',unmatched:'код каталога ещё не выбран'};
function issuePath(path) {
  const match = /^items\[(\d+)\](?:\.(\w+))?$/.exec(path);
  if (match) return `Позиция ${Number(match[1]) + 1}${match[2] ? ` · ${ITEM_LABELS[match[2]] || match[2]}` : ''}`;
  return HEADER_LABELS[path] || (path === 'items' ? 'Позиции' : path);
}

export class SupplyView {
  constructor({ api, openCanvas, ask }) {
    this.api = api; this.openCanvas = openCanvas; this.ask = ask;
    this.panel = h('section', { class: 'supply-flow', 'aria-label': 'Этапы снабжения' });
    this.canvas = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Холст снабжения' });
    this.originalPane = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Оригинал накладной' });
    this.cardPane = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Карточка документа' });
    this.queue = 'all'; this.exported = new Map(); this.rowIndex = 0;
    this.invoices = []; this.catalogPending = false; this.selected = 'overview'; this.message = ''; this.status = 'unknown';
    this.busy = false; this.dirty = false;
    this.batch = []; this.batchRunning = false; this.combine = false; this.scope = null; this.navigation = 0;
    this.durable = new Map(); this.memberships = new Map(); this.batchPreview = null;
    this.warnUnsaved = (event) => { event.preventDefault(); event.returnValue = ''; };
    this.render();
  }

  screen(view) {
    this.navigation++;
    if (view === 'supplyOriginal') {
      if (this.card && !this.photo && !this.busy) this.loadPhoto();
      return this.originalPane;
    }
    if (view === 'supplyCard') {
      if (this.card && !this.photo && !this.busy) this.loadPhoto();
      return this.cardPane;
    }
    return view === 'supplyCanvas' ? this.canvas : this.panel;
  }

  setQueue(key) { this.navigation++; this.queue = Object.hasOwn(QUEUES, key) ? key : 'all'; this.render(); }

  start() { if (this.status === 'unknown' && !this.busy) this.refresh(); }

  async run(fn) {
    if (this.busy) return;
    this.busy = true; this.message = ''; this.render();
    try { await fn(); }
    catch (error) { this.message = error?.message || 'Операцию не удалось выполнить.'; }
    finally { this.busy = false; this.render(); }
  }

  refresh() {
    if (this.batchRunning) return;
    return this.run(async () => {
      try {
        this.ocrReadiness = null;
        const service = await this.api?.status();
        const ready = service?.configured && this.api.readiness ? await this.api.readiness() : null;
        const scope = typeof ready?.consentScope === 'string' && ready.consentScope ? ready.consentScope : null;
        if (scope !== this.scope) {
          // A card, its originals, and its batch labels belong to the previous registration.
          if (this.dirty) window.removeEventListener('beforeunload', this.warnUnsaved);
          this.scope = scope; this.card = null; this.photo = null; this.draft = null; this.validation = null;
          this.dirty = false; this.invoices = []; this.exported.clear(); this.catalogLoaded = null; this.catalogPending = false;
          this.clearDurable();
        }
        if (!service?.configured) { this.status = 'unconfigured'; return; }
        if (this.api.readiness) {
          if (ready?.available !== true) throw new Error('Обработчик накладных пока не готов.');
          this.catalogLoaded = ready.catalog_loaded;
          this.catalogPending = ready.catalog_pending === true && !ready.catalog_loaded;
          this.ocrReadiness = ocrUnavailable(ready);
        }
        await this.list(); this.status = 'connected';
        if (this.api.batchList && scope) await this.restoreDurable(scope);
      }
      catch (error) {
        this.batchFailure(error, 'Не удалось проверить подключение к пакетам.');
        this.status = 'failed'; throw error;
      }
      if (this.card) {
        const latest = await this.api.card(this.card.id);
        if (latest?.id !== this.card.id) throw new Error('Не удалось обновить карточку.');
        if (!this.dirty) this.setCard(latest);
        else this.syncJobRecognition(latest);
      }
    });
  }

  async list(scope) {
    const result = await (scope ? this.api.list(scope) : this.api.list());
    if (!scope || this.scope === scope) this.invoices = result.invoices;
  }

  hasCatalog() { return this.catalogLoaded ?? this.card?.catalog_configured ?? false; }

  stageCard() { return this.card && { ...this.card, catalog_configured: this.hasCatalog() }; }

  stageLabels() {
    const labels = stageStates(this.stageCard(), this.draft, this.validation, this.dirty, row => this.materialOf(row));
    if (this.card?.ocr_error === 'extraction_incomplete') labels[1] = 'Неполное распознавание';
    return labels;
  }

  materialOf(row) { return selectedMaterial(row) && this.catalogChoices?.get(row) === selectedMaterial(row) ? selectedMaterial(row) : ''; }

  syncMaterialChoices() {
    this.catalogChoices = new WeakMap();
    this.draft.items.forEach((row, i) => {
      const code = validatedMaterial(row, this.validation?.items?.[i]);
      if (code) this.catalogChoices.set(row, code);
    });
  }

  setCard(card) {
    if (card.id !== this.card?.id) this.rowIndex = 0;
    this.card = card; this.draft = localCopy(card.draft); this.dirty = false;
    window.removeEventListener('beforeunload', this.warnUnsaved);
    this.updateSavedStatus(card);
  }

  syncJobRecognition(card) {
    const job = this.batch.find(entry => entry.scope === this.scope && entry.id === card.id);
    if (!job || !['unavailable','retryReady','failed','consent'].includes(job.state)) return;
    this.setJobRecognition(job, card);
    if (!job.enabled) {
      job.state = 'unavailable';
      job.detail = this.unavailableJobDetail(job);
    } else if (job.state === 'unavailable') {
      job.state = 'retryReady';
      job.detail = 'Фото уже сохранено. Можно распознать без повторной загрузки.';
    }
  }

  unavailableJobDetail(job) {
    return `Фото сохранено. ${job.unavailable || ocrUnavailable({ocr_enabled:false})}`;
  }

  setJobRecognition(job, card) {
    job.unavailable = ocrUnavailable(card);
    job.enabled = card.ocr_enabled === true && !job.unavailable;
    job.mode = card.ocr_mode;
  }

  updateSavedStatus(card) {
    this.syncJobRecognition(card);
    this.card = card;
    if (card.review_status !== 'approved' || (this.exported.has(card.id) && this.exported.get(card.id) !== card.revision)) this.exported.delete(card.id);
    this.rememberInvoice(card);
    this.validation = card.validation ? { ...card.validation, revision: card.revision } : null;
    if (!this.dirty) this.syncMaterialChoices();
  }

  rememberInvoice(card) {
    const i = this.invoices.findIndex(item => item.id === card.id);
    const summary = { id: card.id, number: card.draft?.number, review_status: card.review_status };
    if (i < 0) this.invoices.push(summary);
    else this.invoices[i] = summary;
  }

  markDirty() {
    if (!this.dirty) window.addEventListener('beforeunload', this.warnUnsaved);
    this.dirty = true; this.validation = null;
    const states = this.stageLabels();
    this.canvas.querySelectorAll('[data-stage]').forEach((node, i) => { node.textContent = states[i]; });
    const table = this.cardPane.querySelector('.supply-table-wrap');
    if (table) table.replaceWith(this.rowTable());
    for (const view of [this.canvas, this.cardPane]) {
      const info = view.querySelector('.supply-revision');
      if (info) info.textContent = this.revisionText();
      const badge = view.querySelector('.supply-issues-count');
      if (badge) badge.textContent = this.issueSummary();
    }
    this.onBatchViewChange?.();
  }

  revisionText() {
    return `Накладная · версия ${this.card.revision}${this.dirty ? ' · есть несохранённые изменения' : ''}`;
  }

  open(which) {
    this.selected = which;
    if (['header','items'].includes(which)) this.editSection = which;
    this.canvas.scrollTop = 0;
    this.render(); this.openCanvas(which === 'original' ? 'supplyOriginal' : ['header','items'].includes(which) ? 'supplyCard' : 'supplyCanvas');
    if (which === 'original' && this.card && !this.photo && !this.busy) this.loadPhoto();
    if (which === 'issues' && this.card && !this.validation && !this.dirty && !this.busy) this.run(() => this.validate());
  }

  async fetchPhoto(page = this.photoPage || 1) {
    this.photoPage = page; this.photo = null;
    this.photoState = 'loading'; this.render();
    try { this.photo = await this.api.original(this.card.id, page === 1 ? undefined : page); this.photoState = 'ready'; }
    catch (error) { this.photoState = 'error'; throw error; }
  }
  loadPhoto() { return this.run(() => this.fetchPhoto()); }
  async validate() {
    if (!this.card || this.dirty) return;
    const current = this.card;
    // The full card contains validation and readiness computed in the same response.
    let latest;
    try { latest = await this.api.card(current.id); }
    catch (error) { this.updateSavedStatus(checkedSavedCard(current, null)); throw error; }
    const checked = checkedSavedCard(current, latest);
    this.updateSavedStatus(checked);
    if (!checked.validation) throw new Error('Статус версии не подтверждён. Откройте карточку заново.');
  }
  mayReplace() { return !this.dirty || window.confirm('Открыть другой документ и отбросить несохранённые изменения?'); }

  selectInvoice(id) {
    this.navigation++;
    if (!id || this.pending(id) || !this.mayReplace()) { this.render(); return; }
    return this.run(async () => {
      this.setCard(await this.api.card(id)); this.photo = null; this.photoPage = 1;
      // The current section may still be visible when returning to the canvas.
      this.selected = 'overview'; this.editSection = 'header'; this.openCanvas('supplyCard'); await this.fetchPhoto();
    });
  }

  pending(id) {
    return this.batch.some(job => job.id === id && ['queued','recognizing'].includes(job.state)) || [...this.durable.values()].some(batch =>
      batch.groups?.some(group => group.invoice_id === id && group.status !== 'completed' && !retainedPartial(batch, group)));
  }

  async upload(files) {
    const photos = Array.from(files || []);
    if (!photos.length || this.batchRunning || this.status !== 'connected') return;
    if (this.api.batchUpload) return this.uploadDurable(photos);
    const grouped = this.combine && photos.length > 1;
    const additions = (grouped ? [photos] : photos.map(photo => [photo])).map(pages => ({
      pages, names: pages.map(page => page.name), scope: this.scope, state: 'queued',
    }));
    const navigation = this.navigation;
    this.batch.push(...additions);
    await this.processBatch(additions);
    // Open a single finished document if the user stayed on the upload screen.
    // Never displace a card they opened while the queue was running.
    if (additions.length === 1 && additions[0].state === 'done' && this.openCanvas &&
        this.navigation === navigation && this.panel.isConnected && !this.panel.closest('[hidden]') &&
        !this.dirty && !this.busy) {
      await this.selectInvoice(additions[0].id);
    }
  }

  externalConsent(scope) {
    const key = scope ? `sysai:supply:openrouter-consent:v1:${scope}` : null;
    try { if (key && window.localStorage.getItem(key) === 'yes') return true; } catch { /* storage unavailable */ }
    if (!window.confirm('Разрешить отправлять фото накладных этого агента в OpenRouter для распознавания? Согласие действует для этого агента и рабочего пространства.')) return false;
    try { if (key) window.localStorage.setItem(key, 'yes'); } catch { /* consent applies to this queue only */ }
    return true;
  }

  async processBatch(jobs) {
    if (this.batchRunning || this.status !== 'connected') return;
    this.batchRunning = true;
    let consent;
    let registrationChanged = false;
    const update = (job, state, detail) => { job.state = state; job.detail = detail; this.renderPanel(); };
    try {
      for (const job of jobs) {
        if (registrationChanged || job.scope !== this.scope) {
          job.pages = null;
          update(job, 'scopeChanged', 'Подключение изменилось. Проверьте подключение и выберите фото заново.');
          continue;
        }
        if (!job.id) {
          update(job, 'uploading');
          try {
            if (job.pages.some(file => !imageTypes.includes(file.type) || file.size > maxPhoto || !file.size)) throw new Error();
            if (job.pages.length > 1 && (!this.api.uploadMany || job.pages.length > maxGroupedPhotos ||
                job.pages.reduce((size, file) => size + file.size, 0) > maxGroupedBytes)) {
              job.pages = null;
              update(job, 'invalid', 'Можно объединить до 5 фото общим размером до 24 МБ.');
              continue;
            }
          } catch {
            job.pages = null;
            update(job, 'invalid', 'Выберите непустые файлы JPEG или PNG до 8 МБ каждый.');
            continue;
          }
          try {
            const pages = [];
            for (const file of job.pages) pages.push({mime:file.type, bytes:new Uint8Array(await file.arrayBuffer())});
            const uploaded = pages.length === 1 ? await this.api.upload(pages[0].mime, pages[0].bytes, job.scope) : await this.api.uploadMany(pages, job.scope);
            if (typeof uploaded?.id !== 'string' || !uploaded.id) throw new Error();
            job.id = uploaded.id;
            this.setJobRecognition(job, uploaded);
            job.pages = null;
            this.rememberInvoice(uploaded);
          } catch (error) {
            if (error?.message === scopeChanged) {
              registrationChanged = true; job.pages = null;
              update(job, 'scopeChanged', scopeChanged);
              continue;
            }
            update(job, 'uploadFailed', 'Не удалось подтвердить загрузку. Перед повтором проверьте список документов.');
            continue;
          }
        }
        if (!job.enabled) { update(job, 'unavailable', this.unavailableJobDetail(job)); continue; }
        if (job.mode === 'openrouter' && !(consent ??= this.externalConsent(job.scope))) {
          update(job, 'consent', 'Фото сохранено. Для распознавания нужно разрешение на отправку в OpenRouter.');
          continue;
        }
        update(job, 'recognizing');
        if (this.card?.id === job.id) this.render();
        try {
          const result = await this.api.recognize(job.id, job.mode === 'openrouter', job.scope);
          if (result?.id !== job.id) throw new Error();
          if (!['draft_ready','text_ready','empty'].includes(result.ocr_status)) {
            this.rememberInvoice(result);
            if (this.card?.id === job.id && !this.dirty) this.setCard(result);
            update(job, 'failed', `${recognitionFailure(result.ocr_error, result.ocr_diagnostic)} ${recognitionRetry}`);
            continue;
          }
          this.rememberInvoice(result);
          if (this.card?.id === job.id && !this.dirty) this.setCard(result);
          if (result.ocr_error === 'extraction_incomplete') {
            update(job, 'failed', cardRecognitionFailure(result));
            continue;
          }
          update(job, result.ocr_status === 'draft_ready' ? 'done' : 'manual',
            result.ocr_status === 'draft_ready' ? undefined : 'Готовых полей нет. Сверьтесь с фото и заполните карточку.');
        } catch (error) {
          if (error?.message === scopeChanged) {
            registrationChanged = true;
            update(job, 'scopeChanged', scopeChanged);
          } else {
            update(job, 'failed', `${publicRecognitionError(error) || recognitionFailure()} ${recognitionRetry}`);
          }
        }
      }
    } finally {
      this.batchRunning = false;
      if (registrationChanged) {
        this.status = 'failed';
        this.message = scopeChanged;
      }
      this.renderPanel();
      if (jobs.some(job => job.id && job.id === this.card?.id)) this.render();
    }
  }

  clearDurable() {
    clearTimeout(this.batchTimer); this.batchTimer = null;
    this.durable.clear(); this.memberships.clear(); this.batchPreview = null; this.pendingUpload = null; this.recentBatchId = null;
  }

  keepBatch(value, id = value?.batch_id) {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || value?.batch_id !== id || typeof value.status !== 'string') throw new Error('Сервис не подтвердил состояние пакета.');
    this.durable.set(id, value);
    if (value.status !== 'needs_confirmation') this.memberships.delete(id);
    return value;
  }

  batchFailure(error, fallback) {
    if ([scopeChanged, 'Подключение агента изменилось', 'Нет доступа к сервису накладных', 'Снабжение недоступно этому агенту'].some(reason => error?.message?.includes(reason))) {
      this.clearDurable(); this.status = 'failed'; this.message = scopeChanged;
      if (this.dirty) window.removeEventListener('beforeunload', this.warnUnsaved);
      this.scope = null; this.invoices = []; this.exported.clear(); this.card = null; this.photo = null;
      this.draft = null; this.validation = null; this.dirty = false; this.render();
    } else this.message = fallback;
  }

  async restoreDurable(scope) {
    try {
      const recovered = [];
      const cursors = new Set();
      let cursor;
      do {
        const result = await this.api.batchList(scope, cursor);
        if (scope !== this.scope) return;
        if (!Array.isArray(result?.batches)) throw new Error();
        recovered.push(...result.batches);
        cursor = result.next_after_batch_id;
        if (cursor && cursors.has(cursor)) throw new Error();
        cursors.add(cursor);
      } while (cursor);
      this.durable.clear();
      for (const batch of recovered) this.keepBatch(batch);
    } catch (error) {
      this.batchFailure(error, 'Не удалось обновить список пакетов. Нажмите «Обновить список» и проверьте сохранённые фото.');
    } finally { this.scheduleBatches(); }
  }

  scheduleBatches() {
    clearTimeout(this.batchTimer); this.batchTimer = null;
    if (this.status !== 'connected' || ![...this.durable.values()].some(batch => batch.status === 'running')) return;
    this.batchTimer = setTimeout(() => this.pollBatches(), 1500);
    this.batchTimer?.unref?.();
  }

  async pollBatches() {
    if (this.busy || this.batchRunning) { this.scheduleBatches(); return; }
    if (this.batchPolling) return;
    this.batchPolling = true;
    const scope = this.scope;
    let changed = false;
    try {
      let refreshCards = false;
      for (const batch of this.durable.values()) {
        if (batch.status !== 'running') continue;
        const latest = await this.api.batchGet(batch.batch_id, scope);
        if (scope !== this.scope || this.durable.get(batch.batch_id) !== batch) continue;
        if (JSON.stringify(latest) === JSON.stringify(batch)) continue;
        this.keepBatch(latest, batch.batch_id); changed = true;
        refreshCards ||= latest.status !== 'running' || latest.groups?.some(group => group.status === 'completed' &&
          !batch.groups?.some(previous => previous.invoice_id === group.invoice_id && previous.status === 'completed'));
      }
      if (refreshCards && scope === this.scope) await this.list(scope);
      this.scheduleBatches();
    } catch (error) {
      this.batchFailure(error, 'Не удалось проверить ход обработки. Нажмите «Обновить список». Фото загружать заново не нужно.');
      changed = true;
    } finally { this.batchPolling = false; }
    if (changed) this.renderPanel();
  }

  async uploadDurable(photos) {
    if (this.pendingUpload) return;
    this.message = '';
    if (!this.scope || photos.length > maxBatchPhotos || photos.reduce((sum, file) => sum + file.size, 0) > maxBatchBytes ||
        photos.some(file => !imageTypes.includes(file.type) || file.size < 1 || file.size > maxPhoto)) {
      this.message = 'Выберите до 20 фото JPEG или PNG: до 8 МБ на фото и до 64 МБ на пакет.';
      this.renderPanel(); return;
    }
    // A new selection is a new logical drop, even when the photos are the
    // same. Only a retry of this drop reuses the key, scope, and file order.
    const uploadKey = `desktop:${globalThis.crypto.randomUUID()}`;
    this.pendingUpload = {photos, scope:this.scope, uploadKey};
    return this.savePendingUpload();
  }

  async savePendingUpload() {
    const pending = this.pendingUpload;
    if (!pending || this.status !== 'connected' || this.busy || this.batchRunning || pending.scope !== this.scope) return;
    const {photos, scope, uploadKey} = pending;
    this.message = ''; this.batchRunning = true; this.batchUploading = true; this.renderPanel();
    try {
      // Reuse the exact bytes if the first response was lost after storage.
      pending.files ??= await Promise.all(photos.map(async file => ({mime:file.type, bytes:new Uint8Array(await file.arrayBuffer())})));
      const batch = this.keepBatch(await this.api.batchUpload(pending.files, scope, uploadKey));
      this.recentBatchId = batch.batch_id;
      this.pendingUpload = null;
      this.batchUploading = false; this.renderPanel();
      if (!this.ocrReadiness && batch.status === 'uploaded') await this.launchBatch(batch.batch_id, scope);
    } catch (error) {
      this.batchFailure(error, this.batchUploading
        ? 'Загрузка не подтверждена. Повторите сохранение этого пакета: повтор не создаст копию. Если фото не читаются, отмените повтор и выберите снимки заново.'
        : 'Не удалось запустить обработку. Обновите список и повторите для сохранённого пакета.');
    } finally {
      this.batchRunning = false; this.batchUploading = false; this.scheduleBatches(); this.renderPanel();
    }
  }

  async saveChatPaths(job, phase, changed) {
    const scope = job.scope;
    this.batchRunning = true;
    this.message = '';
    try {
      phase('uploading');
      const uploaded = await this.api.batchUploadPaths(job.paths, scope, job.uploadKey);
      if (scope !== this.scope) throw new Error(scopeChanged);
      const batch = this.keepBatch(uploaded);
      job.id = batch.batch_id;
      job.paths = null;
      this.recentBatchId = job.id;
      phase('saved');
      if (batch.status !== 'uploaded') return;
      if (this.ocrReadiness) { phase('saved', this.ocrReadiness); return; }
      if (!this.externalConsent(scope)) {
        phase('saved', 'Фото сохранены. Вы отменили отправку в OpenRouter. Распознавание можно запустить позже.');
        return;
      }
      phase('starting');
      await this.sendBatchRecognition(job.id, scope);
      phase('saved');
    } catch (error) {
      const detail = job.id ? 'Фото сохранены. Не удалось подтвердить запуск распознавания. Обновите состояние пакета.' :
        'Загрузка не подтверждена. Проверьте, что фото читаются (JPEG/PNG, до 8 МБ на фото и до 64 МБ на пакет), и повторите. Повтор не создаст копию.';
      this.batchFailure(error, detail);
      phase(job.id ? 'recognition_error' : 'upload_error', detail);
    } finally {
      this.batchRunning = false;
      this.scheduleBatches(); this.renderPanel(); changed();
    }
  }

  showChatBatch(id) {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) return;
    this.recentBatchId = id;
    this.setQueue('all');
    this.back();
    this.panel.querySelector(`[data-batch-id="${id}"]`)?.scrollIntoView({block:'nearest'});
  }

  async launchBatch(id, scope) {
    if (!this.externalConsent(scope)) {
      this.message = 'Фото сохранены. Чтобы распознать их, разрешите отправку в OpenRouter.'; return;
    }
    await this.sendBatchRecognition(id, scope);
  }

  async sendBatchRecognition(id, scope) {
    const result = await this.api.batchRecognize(id, true, scope);
    const batch = this.keepBatch(result?.batch_id && result.status ? result : await this.api.batchGet(id, scope), id);
    if (batch.groups?.some(group => group.status === 'completed')) await this.list(scope);
  }

  batchHasUnsavedCard(id) {
    return !!this.dirty && this.durable.get(id)?.groups?.some(group => group.invoice_id === this.card?.id && group.status !== 'completed');
  }

  async actOnBatch(id, groups) {
    if (this.batchHasUnsavedCard(id)) return 'Сохраните правки открытого черновика перед повторным распознаванием.';
    if (this.batchRunning || this.busy || this.status !== 'connected' || this.ocrReadiness) return;
    const scope = this.scope;
    this.batchRunning = true; this.message = ''; this.renderPanel();
    try {
      if (groups) {
        // Never start recognition until the explicit partition is accepted.
        if (!this.externalConsent(scope)) {
          this.message = 'Фото сохранены. Для распознавания нужно согласие на отправку в OpenRouter.'; return this.message;
        }
        const confirmed = this.keepBatch(await this.api.batchConfirm(id, groups, scope), id);
        if (confirmed.status !== 'uploaded') throw new Error();
        await this.sendBatchRecognition(id, scope);
      } else await this.launchBatch(id, scope);
    } catch (error) {
      this.batchFailure(error, 'Операция не подтверждена. Обновите список и повторите для сохранённого пакета.');
    } finally { this.batchRunning = false; this.scheduleBatches(); this.renderPanel(); }
    return this.message;
  }

  async previewBatchOriginal(id, index, name) {
    if (this.batchRunning || this.busy || this.status !== 'connected') return;
    const scope = this.scope;
    this.batchPreview = {id, name}; this.renderPanel();
    this.panel.querySelector?.('.supply-batch-original')?.scrollIntoView({block:'nearest'});
    const preview = this.batchPreview;
    try {
      const photo = await this.api.batchOriginal(id, index, scope);
      if (this.batchPreview === preview && scope === this.scope) this.batchPreview = {...preview, photo};
    } catch (error) {
      if (this.batchPreview === preview && scope === this.scope) {
        this.batchPreview = {...preview, error:true};
        this.batchFailure(error, 'Не удалось открыть оригинал. Повторите просмотр.');
      }
    }
    this.renderPanel();
  }

  durableRows() {
    if (!this.durable.size && !this.pendingUpload && !this.batchUploading) return null;
    const disabled = this.batchRunning || this.busy || this.status !== 'connected';
    const labels = {uploaded:'Фото сохранены', running:'Распознаём документы…', needs_confirmation:'Проверьте распределение страниц',
      partial:'Часть документов готова', failed:'Обработка не завершилась', completed:'Готово к сверке'};
    const priority = batch => batch.batch_id === this.recentBatchId ? -1 : Number(batch.status === 'completed');
    const rows = [...this.durable.values()].sort((a, b) => priority(a) - priority(b));
    return h('section', {class:'supply-batch', 'aria-label':'Пакеты накладных'},
      h('h3', {text:'Пакеты фото'}), this.batchUploading && h('p', {role:'status', text:'Загружаем оригиналы…'}),
      this.pendingUpload && !this.batchUploading && h('div', {class:'supply-actions'},
        btn('Повторить сохранение пакета', () => this.savePendingUpload(), disabled, 'primary'),
        btn('Отменить повтор', () => {this.pendingUpload = null; this.message = ''; this.renderPanel();}, disabled, 'outline')),
      h('ul', {}, rows.map((batch) => {
        const id = batch.batch_id;
        const pages = (Array.isArray(batch.pages) ? batch.pages : []).map((page, index) => ({
          id: Number.isInteger(page?.index) ? page.index : Number.isInteger(page?.page_index) ? page.page_index : index,
          name: `Страница ${index + 1}`, size: page?.size,
        }));
        const invoiceGroups = Array.isArray(batch.groups) ? batch.groups : [];
        const duplicateIds = new Set((Array.isArray(batch.duplicates) ? batch.duplicates : []).map(entry => entry?.page_index));
        const uncertainIds = new Set((Array.isArray(batch.uncertain) ? batch.uncertain : []).map(entry => entry?.page_index));
        const reviewPages = pages.map(page => ({...page, duplicate:duplicateIds.has(page.id), uncertain:uncertainIds.has(page.id)}));
        let review;
        if (batch.status === 'needs_confirmation' && reviewPages.length) {
          let groups = this.memberships.get(id);
          if (!groups) {
            // Proposals are editable, never accepted without the user's click.
            // An oversized proposal stays one group until the user corrects it.
            const available = new Set(reviewPages.filter(page => !page.duplicate && !page.uncertain).map(page => page.id));
            groups = Array.from({length: reviewPages.length}, (_, index) =>
              (invoiceGroups[index]?.page_indices || []).filter(page => available.delete(page)));
            this.memberships.set(id, groups);
          }
          review = this.pageMembership({batch_id:id, pages:reviewPages}, groups, {
            disabled: disabled || !!this.ocrReadiness,
            assign: (page, target) => {
              for (const group of groups) { const i = group.indexOf(page); if (i >= 0) group.splice(i, 1); }
              if (target !== null && groups[target]) groups[target].push(page);
              this.renderPanel();
            },
            move: (index, position, delta) => {
              const group = groups[index];
              [group[position + delta], group[position]] = [group[position], group[position + delta]];
              this.renderPanel();
            },
            preview: page => this.previewBatchOriginal(id, page, pages.find(p => p.id === page)?.name),
            confirm: partition => this.actOnBatch(id, partition),
          });
        }
        const preview = this.batchPreview?.id === id ? this.batchPreview : null;
        const readyGroups = invoiceGroups.filter(group => group.status === 'completed' && group.invoice_id);
        const partialGroups = invoiceGroups.filter(group => retainedPartial(batch, group));
        const failedBatch = ['partial','failed'].includes(batch.status);
        const groupFailures = failedBatch ? invoiceGroups.flatMap((group, index) => {
          const message = group.status === 'failed' && diagnosticMessage(group.error_diagnostic);
          return message ? [text(`Документ ${index + 1}: ${message}`)] : [];
        }) : [];
        const dirtyPartial = this.batchHasUnsavedCard(id);
        const done = readyGroups.length;
        return h('li', {dataset:{batchId:id}}, h('strong', {text:`Пакет ${id.slice(0, 8)} · фото: ${pages.length}`}),
          h('p', {role:'status', text:batch.status === 'running' && !invoiceGroups.length ? 'Группируем страницы…' : labels[batch.status] || 'Состояние не подтверждено'}),
          invoiceGroups.length > 0 && text(`Карточек готово: ${done} из ${invoiceGroups.length}`),
          duplicateIds.size > 0 && text(`Повторных снимков: ${duplicateIds.size}. Они не учитываются в товарных строках.`),
          partialGroups.length > 0 && text(incompleteExtractionWarning),
          dirtyPartial && text('Сохраните правки открытого черновика перед повторным распознаванием.'),
          groupFailures,
          failedBatch && text(typeof batch.error === 'string' && Object.hasOwn(batchRecovery, batch.error)
            ? batchRecovery[batch.error] : 'Оригиналы сохранены. Повторите обработку без загрузки фото.'),
          ['uploaded','partial','failed'].includes(batch.status) && btn(batch.status === 'uploaded' ? 'Распознать сохранённые фото' : 'Повторить обработку пакета',
            () => this.actOnBatch(id), disabled || dirtyPartial || !!this.ocrReadiness),
          h('details', {open:!!preview}, h('summary', {text:'Все оригиналы пакета'}), h('div', {class:'supply-actions'}, pages.map(page =>
            btn(page.name, () => this.previewBatchOriginal(id, page.id, page.name), disabled, 'outline')))),
          preview && h('figure', {class:'supply-batch-original'}, h('figcaption', {text:preview.name}),
            btn('Закрыть оригинал', () => {this.batchPreview = null; this.renderPanel();}),
            preview.photo && imageTypes.includes(preview.photo.mime) ? h('img', {src:`data:${preview.photo.mime};base64,${preview.photo.base64}`, alt:preview.name}) :
              text(preview.error ? 'Оригинал не загрузился.' : 'Загружаем оригинал…')),
          review && invoiceGroups.some(group => group.error === 'group_exceeds_limits') &&
            text('Предложенная группа превышает 5 страниц или 24 МБ на документ. Проверьте состав: группа не будет разбита автоматически.'),
          review && invoiceGroups.length > 0 && h('div', {}, h('strong', {text:'Предварительные группы ИИ'}),
            h('ul', {}, invoiceGroups.map(group => h('li', {text:group.page_indices?.map(index => `стр. ${index + 1}`).join(' → ')})))),
          review,
          h('div', {class:'supply-actions'}, readyGroups.map((group, index) =>
            btn(group.identity?.document_number ? `Открыть накладную № ${group.identity.document_number}` : `Открыть карточку ${index + 1}`,
              () => this.selectInvoice(group.invoice_id), disabled, 'outline')),
          partialGroups.map(group => btn(group.identity?.document_number ? `Открыть неполный черновик № ${group.identity.document_number}` :
            'Открыть неполный черновик', () => this.selectInvoice(group.invoice_id), disabled, 'outline'))));
      })));
  }

  pageMembership(batch, groups, {disabled, assign, move, preview, confirm}) {
    const pages = batch.pages;
    const assigned = new Set(groups.flat());
    const selectedPages = pages.filter(page => !page.duplicate || assigned.has(page.id));
    const valid = explicitPagePartition(selectedPages.map(page => page.id), groups.filter(group => group.length));
    const withinLimits = valid?.every(group => group.length <= maxGroupedPhotos &&
      group.reduce((sum, id) => sum + (pages.find(page => page.id === id)?.size || 0), 0) <= maxGroupedBytes);
    const label = page => page.name || `Страница ${pages.indexOf(page) + 1}`;
    const original = page => btn(`Оригинал: ${label(page)}`, () => preview(page.id), disabled, 'outline');
    return h('fieldset', {class:'supply-surface supply-batch-membership', disabled},
      h('legend', {text:'Проверьте состав документов'}),
      text('Откройте оригиналы. Назначьте страницы документам и расставьте их по порядку. Повторный снимок можно не включать.'),
      h('ul', {}, pages.map(page => h('li', {}, original(page),
        page.uncertain && text('ИИ не смог уверенно определить документ.'),
        h('label', {}, `Документ — ${label(page)}`, h('select', {
          'data-batch-page': `${batch.batch_id}:${page.id}`,
          onchange:event => {
            assign(page.id, event.target.value === '' ? null : Number(event.target.value));
            this.panel.querySelector?.(`[data-batch-page="${batch.batch_id}:${page.id}"]`)?.focus();
          },
        }, h('option', {value:'', selected:!assigned.has(page.id), text:page.duplicate ? 'Не включать (повторный снимок)' : 'Не назначена'}),
        pages.map((_, index) => h('option', {value:String(index), selected:groups[index]?.includes(page.id), text:`Документ ${index + 1}`}))))))),
      groups.map((group, index) => group.length ? h('section', {}, h('h4', {text:`Документ ${index + 1}`}),
        h('ol', {}, group.map((id, position) => {
          const page = pages.find(p => p.id === id);
          return h('li', {}, text(label(page)), h('div', {class:'supply-actions'},
            btn(`Раньше: ${label(page)}`, () => move(index, position, -1), position === 0),
            btn(`Позже: ${label(page)}`, () => move(index, position, 1), position === group.length - 1)));
        }))) : null),
      valid && !withinLimits && text('В одном документе может быть не более 5 страниц и 24 МБ. Проверьте состав.'),
      btn('Подтвердить состав и начать распознавание', () => withinLimits && confirm(valid), disabled || !withinLimits, 'primary'));
  }

  batchRows() {
    const jobs = this.batch.filter(job => job.scope === this.scope);
    if (!jobs.length) return null;
    const labels = {scopeChanged:'Подключение изменилось', queued:'В очереди', uploading:'Загрузка…', recognizing:'Распознавание…',
      done:'Готово к сверке', failed:'Ошибка распознавания', uploadFailed:'Загрузка не подтверждена',
      invalid:'Фото не принято', retryReady:'Можно распознать сохранённое фото', unavailable:'Распознавание недоступно', manual:'Нужно заполнить вручную', consent:'Ожидает согласия'};
    return h('section', {class:'supply-batch', 'aria-label':'Пакетная обработка'},
      h('h3', {text:'Обработка фото'}), h('ul', {}, jobs.map(job => h('li', {},
        h('strong', {text:job.names.join(' → ')}), h('p', {role:'status', text:labels[job.state]}),
        job.detail && text(job.detail),
        (retryableJob(job) || job.state === 'uploadFailed') && btn(job.state === 'uploadFailed' ? 'Повторить загрузку' : 'Повторить распознавание',
          () => {
            if (job.state === 'uploadFailed' && !window.confirm('Продолжить загрузку? Сначала убедитесь, что этого документа нет в списке.')) return;
            return this.processBatch([job]);
          }, this.batchRunning || this.status !== 'connected' || (job.id === this.card?.id && (this.dirty || this.busy))),
        job.id && ['done','manual','unavailable','retryReady','failed','consent'].includes(job.state) && btn('Открыть карточку',
          () => this.selectInvoice(job.id), this.busy || this.status !== 'connected')))));
  }

  renderPanel() {
    const unavailable = this.status !== 'connected';
    const status = this.status === 'unconfigured' ? 'Подключение накладных пока недоступно. Убедитесь, что агент снабжения установлен и связан с SYS AI.' :
      this.status === 'failed' ? 'Не удалось связаться с обработчиком накладных. Проверьте интернет и повторите проверку.' :
        this.status === 'connected' ? 'Сервис накладных подключён. Адрес и токен вводить не нужно.' : this.busy ? 'Проверяем подключение…' : 'Подключение ещё не проверено.';
    const uploadDisabled = unavailable || this.batchRunning || this.busy || (this.api?.batchUpload && (!this.scope || !!this.pendingUpload));
    const photoInput = h('input', { hidden: true, type: 'file', multiple: true, accept: imageTypes.join(','), disabled: uploadDisabled,
      onchange: (event) => this.upload(event.target.files) });
    const filtered = queueInvoices(this.invoices, this.queue, this.exported);
    const content = [h('h2', { text: QUEUES[this.queue] }), h('p', { role: 'status', text: status }),
      !unavailable && this.ocrReadiness && text(this.ocrReadiness),
      !unavailable && this.api?.batchUpload && !this.scope && text('Синхронизируйте агент с SYS AI, чтобы подтвердить доступ к пакетам накладных.'),
      btn(unavailable ? 'Проверить подключение' : 'Обновить список', () => this.refresh(), this.busy || this.batchRunning),
      (this.message || this.busy) && this.messageNode(),
      this.queue === 'catalog' ? this.catalogPane(unavailable) : h('div', { class: 'supply-queue' },
        this.queue === 'all' && h('div', { class: 'supply-upload' }, btn('Загрузить фото', () => photoInput.click(), uploadDisabled, 'primary'),
          h('small', { text: 'JPEG / PNG до 8 МБ на фото. Страницы распределяются по накладным автоматически.' }), photoInput),
        this.queue === 'all' && (this.api?.batchUpload ? (!unavailable && this.durableRows()) : this.batchRows()),
        this.queue === 'exported' && text('Показаны выгрузки, выполненные в этом окне. История на сервере пока не ведётся.'),
        this.queue === 'all' && !filtered.length && !unavailable && h('div', { class: 'supply-surface supply-onboarding' },
          h('h3', { text: 'Добавьте первую накладную' }),
          text(this.ocrReadiness ? 'Можно загрузить фото и сохранить оригиналы в пакете до восстановления распознавания.' :
            'Загрузите фото: распознавание начнётся автоматически. После сверки и подтверждения сохранённой версии можно скачать файл.'),
          this.catalogLoaded !== true && !this.catalogPending && text('Если каталог отдела ещё не загружен, добавьте книгу Excel в разделе «Номенклатура».'),
          btn('Открыть номенклатуру', () => { this.setQueue('catalog'); this.back(); }, false, 'outline')),
        filtered.length ? h('ul', {}, filtered.map(i => h('li', {}, btn(i.number ? `Накладная № ${i.number}` : `Накладная · ${String(i.id).slice(0, 8)}`,
          () => this.selectInvoice(i.id), unavailable || this.busy || this.pending(i.id))))) : text('В этом списке нет накладных.'))];
    this.panel.replaceChildren(...content.filter(Boolean));
    this.onBatchViewChange?.();
    return status;
  }

  render() {
    const status = this.renderPanel();
    const unavailable = this.status !== 'connected';
    const states = this.stageLabels();
    const targets = ['original', 'recognition', 'items', 'issues', 'export'];
    const statusLine = () => this.card ? h('p', { class: 'supply-revision', text: this.revisionText() }) : text(unavailable ? status : 'Загрузите фото или выберите сохранённую накладную.');
    const head = (label) => [h('header', { class: 'supply-head' }, h('div', {}, h('div', { class: 'supply-kicker', text: 'Снабжение / Накладные' }),
      h('h2', { text: label }), statusLine()), btn('К накладным', () => this.back(), false, 'outline'))];
    const redraw = (view, ...elements) => { const scroll = view.scrollTop; view.replaceChildren(...elements.flat().filter(Boolean)); view.scrollTop = scroll; };
    const current = targets.indexOf(this.selected);
    redraw(this.canvas, ...head('Холст снабжения'), h('ol', { class: 'supply-stages' }, STAGES.map(([key, label], i) =>
      h('li', {}, h('span', { class: 'supply-step', text: String(i + 1), 'aria-hidden': 'true' }),
        h('button', { class: 'supply-stage', type: 'button', 'aria-label': label, 'aria-current': i === current ? 'step' : undefined,
          onclick: () => this.open(targets[i]) }, h('strong', { text: label }), h('span', { class: 'supply-badge', dataset: { stage: key }, text: states[i] }), icon('chevR', 'sm'))))),
      this.card && this.nextAction(),
      this.card && ['recognition','issues','export'].includes(this.selected) && h('section', { class:'supply-surface' }, this.section()), this.messageNode());
    redraw(this.originalPane, ...head('Оригинал'), this.original(), this.messageNode());
    redraw(this.cardPane, ...head('Карточка документа'), this.card ? this.documentCard() : this.original(true), this.messageNode());
  }

  nextAction() {
    if (this.pending(this.card.id)) return text('Идёт распознавание.');
    if (this.selected === 'export' && !this.dirty && approved(this.card)) return null;
    if (!this.dirty && approved(this.card)) return btn('Перейти к выгрузке', () => this.open('export'), this.busy, 'primary');
    if (this.dirty) return btn('Вернуться к черновику', () => this.open(this.editSection || 'header'), this.busy, 'primary');
    if (!this.draft.number || !this.draft.items.length) return btn('Заполнить карточку', () => this.open(this.draft.number ? 'items' : 'header'), this.busy, 'primary');
    if (this.selected !== 'issues') return btn('Перейти к проверке', () => this.open('issues'), this.busy, 'primary');
    return null;
  }

  original(compact = false) {
    const placeholder = !this.card ? 'Загрузите фото накладной, чтобы сравнить его с полями документа.' :
      this.photoState === 'loading' ? 'Загружаем оригинал…' : this.photoState === 'error' ? 'Не удалось загрузить оригинал.' : 'Оригинал ещё не открыт.';
    const pages = this.card?.pages || [];
    return h('div', { class: 'supply-original supply-surface' }, h('div', { class: 'supply-preview-title' }, icon('image', 'sm'), h('h3', { text: 'Фото накладной' })),
      pages.length > 1 && h('div', { class:'supply-actions', role:'group', 'aria-label':'Страницы оригинала' },
        pages.map(({page}) => btn(`Страница ${page}`, () => this.run(() => this.fetchPhoto(page)), this.busy || (page === this.photoPage && Boolean(this.photo))))),
      this.photo ? h('div', { class: 'supply-preview' }, h('img', { class: 'supply-photo', alt: 'Оригинал накладной', src: `data:${this.photo.mime};base64,${this.photo.base64}` })) :
        h('div', { class: 'supply-preview supply-preview-empty', role: 'status' }, icon('fileText'), text(placeholder)),
      !this.photo && this.card && this.photoState !== 'loading' && btn(this.photoState === 'error' ? 'Повторить загрузку' : 'Показать оригинал', () => this.loadPhoto(), this.busy, 'outline'),
      !compact && this.card && this.question('original'));
  }

  issueSummary() {
    if (this.pending(this.card?.id)) return 'Распознавание…';
    if (pendingInitialRecognition(this.card)) return 'Распознавание ещё не выполнено';
    const issues = this.validation?.issues;
    if (!issues || this.dirty) return this.dirty ? 'Есть несохранённые правки' : 'Ещё не проверено';
    const errors = issues.filter(issue => issue.severity === 'error').length;
    return `Ошибки: ${errors} · Предупреждения: ${issues.length - errors}`;
  }

  documentCard() {
    const active = this.editSection || 'header';
    const failure = cardRecognitionFailure(this.card);
    const unavailable = ocrUnavailable(this.card);
    return h('div', { class: 'supply-review-layout' }, this.original(true), h('div', { class: 'supply-data supply-surface' },
      h('div', { class: 'supply-cards', role: 'group', 'aria-label': 'Разделы карточки' },
        ...[['header','Реквизиты'],['items','Позиции'],['issues','Замечания']].map(([key,label]) => h('button', { class: 'supply-segment',
          type:'button', text:label, 'aria-pressed': String(key === active), onclick: () => this.open(key) }))),
      h('p', { class: 'supply-issues-count', text: this.issueSummary() }),
      unavailable && text(unavailable),
      failure && text(failure),
      this.card.ocr_error === 'extraction_incomplete' && failure !== incompleteExtractionWarning && text(incompleteExtractionWarning),
      this.card.ocr_error !== 'extraction_incomplete' && this.card.review_status !== 'approved' && this.card.ocr_status === 'draft_ready' && text('Поля заполнены распознаванием. Сверьте значения со всеми страницами оригинала.'),
      (this.card.ocr_warnings || []).map(text), recheckAudit(this.card),
      active === 'header' && this.section('header'), this.rowTable(), active === 'items' && this.section('items')));
  }

  rowTable() {
    if (!this.draft.items.length) return text('Нет позиций.');
    return h('div', { class: 'supply-table-wrap' }, h('table', { class: 'supply-table' },
      h('thead', {}, h('tr', {}, ['№','Наименование','Кол-во','Ед.','Сумма с НДС','Код каталога'].map(value => h('th', { scope: 'col', text: value })))),
      h('tbody', {}, this.draft.items.map((row, i) => h('tr', { class: this.selected === 'items' && i === this.rowIndex ? 'on' : '' },
        h('td', {}, h('button', { type: 'button', class: 'btn', text: String(i + 1), 'aria-label': `Открыть позицию ${i + 1}`,
          onclick: () => { this.rowIndex = i; this.open('items'); } })),
        [row.name, row.quantity, row.unit, row.total, this.materialOf(row) || '—'].map(value => h('td', { text: value ?? '—' })))))));
  }

  importCatalog() {
    if (this.status !== 'connected' || !this.api?.importCatalog) return;
    return this.run(async () => {
      const result = await this.api.importCatalog();
      if (result == null) return; // Native picker or replacement confirmation was canceled.
      this.catalogLoaded = true; this.catalogPending = false;
      this.message = `Каталог загружен. Позиций: ${result.records}. Замечаний к файлу: ${result.issues}.`;
      if (this.card && this.dirty) {
        this.catalogChoices = new WeakMap(); // Preserve edits, but do not reuse old catalog validation.
        this.card = { ...this.card, catalog_configured: true, exchange1c_ready: false };
        this.message += ' Сверьте коды в несохранённом черновике с новым каталогом.';
      } else if (this.card) {
        try { await this.validate(); }
        catch { this.message += ' Статус открытой накладной нужно проверить заново.'; }
      }
    });
  }

  catalogPane(unavailable) {
    const cannotSearch = unavailable || this.busy || (this.catalogLoaded === false && !this.catalogPending);
    const heading = h('h3', { text: this.catalogPending ? 'Каталог проверяется' : this.catalogLoaded === true ? 'Каталог отдела загружен' : this.catalogLoaded === false ? 'Каталог отдела ещё не загружен' : 'Каталог отдела' });
    const query = h('input', { placeholder: 'Название или код', 'aria-label': 'Поиск по номенклатуре', maxlength: 300, disabled: cannotSearch });
    const results = h('div', { class: 'supply-candidates', role: 'status' });
    return h('div', { class: 'supply-queue' }, h('div', { class: 'supply-surface supply-onboarding' },
      heading,
      text('Выберите файл Excel (.xlsx, до 8 МБ) с кодами и наименованиями. Новый файл заменит каталог для отдела.'),
      btn(this.catalogLoaded === true || this.catalogPending ? 'Заменить каталог XLSX' : 'Загрузить каталог XLSX', () => this.importCatalog(), unavailable || this.busy || !this.api?.importCatalog, 'primary')),
      query,
      btn('Найти', async () => {
        if (!query.value.trim()) { results.replaceChildren(text('Введите запрос.')); return; }
        results.replaceChildren(text(this.catalogPending ? 'Каталог проверяется. Поиск продолжится после проверки…' : 'Поиск…'));
        try { const list = candidateList(await this.api.catalog(query.value));
          // Only the same rendered view can act on the settled search.
          if (!results.isConnected) return;
          results.replaceChildren(...(list.length ? list.map(c => this.candidate(c)) : [text('Совпадений нет.')]));
          if (this.catalogPending && this.api.readiness) {
            const refreshed = await this.api.readiness().catch(() => null);
            if (results.isConnected && refreshed?.available && refreshed.catalog_loaded &&
                (refreshed.consentScope ?? null) === this.scope) {
              this.catalogPending = false; this.catalogLoaded = true;
              heading.textContent = 'Каталог отдела загружен';
            }
          }
        } catch (error) { results.replaceChildren(text(error.message)); }
      }, cannotSearch), results);
  }

  candidate(c, action) {
    return h('details', {}, h('summary', { text: `${c.code} · ${c.name}` }),
      text([c.article && `Артикул ${c.article}`, c.unit && `Ед. ${c.unit}`, c.full_name].filter(Boolean).join(' · ')),
      !canChoose(c) ? text('Конфликт или отсутствует код. Выбор недоступен.') : action ? btn('Выбрать код', action) : null);
  }

  messageNode() { return h('p', { role: 'status', class: 'supply-message', text: this.busy ? 'Выполняется операция…' : this.message }); }

  question(which = this.selected, i) {
    return btn(i === undefined ? 'Задать вопрос по карточке' : `Задать вопрос по позиции ${i + 1}`,
      () => this.ask(questionContext(this.card?.id, which, i)), this.busy);
  }

  section(which = this.selected) {
    if (which === 'recognition') return this.recognition();
    if (which === 'export') return this.exportControls();
    if (which === 'issues') return this.review();
    if (this.pending(this.card.id)) return text('Идёт распознавание.');
    const form = h('fieldset', { disabled: this.busy, class: 'supply-form' });
    const save = btn('Сохранить черновик', () => this.run(async () => {
      this.setCard(await this.api.save(this.card.id, this.card.revision, this.draft));
      this.message = 'Черновик сохранён.';
    }), !this.dirty, 'primary');
    const changed = () => { this.markDirty(); save.disabled = false; };
    const actions = h('div', { class: 'supply-actions' }, save, this.question(which));
    if (which === 'header') {
      form.append(h('div', { class: 'supply-fields' }, Object.entries(HEADERS).map(([key,label]) => this.field(label, this.draft, key, changed))),
        ...this.fieldGroups(HEADER_GROUPS, this.draft, changed));
    } else {
      if (!this.hasCatalog() && !this.catalogPending) form.append(text('Каталог ещё не загружен. Добавьте файл XLSX в «Номенклатуре» или заполните строки вручную.'));
      if (!this.draft.items.length) form.append(text('Пока нет позиций.'));
      const i = this.rowIndex;
      if (this.draft.items[i]) form.append(this.item(this.draft.items[i], i, changed));
      form.append(btn('Добавить позицию', () => { this.draft.items.push({}); this.rowIndex = this.draft.items.length - 1; changed(); this.render(); }, this.draft.items.length >= 100));
    }
    form.append(actions);
    return form;
  }

  fieldGroups(groups, source, changed) {
    return Object.entries(groups).map(([title, fields]) => {
      const filled = Object.keys(fields).filter(key => source[key] != null && String(source[key]).trim()).length;
      return h('details', {class:'supply-extra-fields'}, h('summary', {text:filled ? `${title} · заполнено ${filled}` : title}),
        h('div', {class:'supply-fields'}, Object.entries(fields).map(([key,label]) => this.field(label, source, key, changed))));
    });
  }

  field(label, source, key, change) {
    const input = h('input', { maxlength: 2000, oninput: (e) => { source[key] = e.target.value; change(); } });
    input.value = source[key] ?? '';
    const index = this.draft.items.indexOf(source);
    const path = source === this.draft ? key : `items[${index}].${key}`;
    const showIssues = !this.pending(this.card.id) && !pendingInitialRecognition(this.card);
    const issue = showIssues && this.validation?.issues?.find(issue => issue.path === path);
    const hint = issue ? issueLabels[issue.code] || issue.code :
      uncertainField(this.card, path, source[key]) ? 'Сомнительное значение — сверьте с оригиналом' : null;
    return h('label', { class: 'supply-field' }, h('span', { text: label }), input,
      hint && h('small', { class:'supply-field-hint', text:hint }));
  }

  item(row, i, changed) {
    const holder = h('section', { class: 'supply-item' }, h('h3', { text: `Позиция ${i + 1}` }), this.question('items', i));
    const match = h('p');
    const setMatch = () => {
      const code = this.materialOf(row);
      match.textContent = code ? `Выбран код ${code}` : row.material_id || row.material_status === 'needs_confirmation'
        ? 'Код каталога не подтверждён. Выберите совпадение вручную.' : 'Код каталога не выбран.';
    };
    setMatch();
    const results = h('div', { role: 'status', class: 'supply-candidates' });
    const query = h('input', { maxlength: 300, 'aria-label': `Запрос каталога для позиции ${i + 1}`, oninput: () => { generation++; results.replaceChildren(); } });
    query.value = catalogQuery(row);
    let generation = 0;
    holder.append(h('div', { class: 'supply-fields' }, Object.entries(ITEMS).map(([key,label]) => this.field(label, row, key, () => {
      if (['name', 'code', 'unit'].includes(key)) {
        clearMatch(row); this.catalogChoices.delete(row); setMatch(); generation++; results.replaceChildren(); query.value = catalogQuery(row);
      }
      changed();
    }))));
    holder.append(...this.fieldGroups(ITEM_GROUPS, row, changed));
    const stale = Boolean(row.material_id || row.material_status) && !this.materialOf(row);
    holder.append(match, btn(stale ? 'Очистить устаревший выбор' : 'Снять совпадение', () => {
      clearMatch(row); this.catalogChoices.delete(row); changed(); this.render();
    }, !row.material_id && !row.material_status),
      btn('Удалить позицию', () => { this.draft.items.splice(i, 1); this.rowIndex = Math.max(0, Math.min(i, this.draft.items.length - 1)); changed(); this.render(); }));
    if (this.hasCatalog() || this.catalogPending) holder.append(query, btn('Найти в каталоге', async () => {
      if (!query.value.trim()) { results.replaceChildren(text('Введите запрос для поиска.')); return; }
      const current = ++generation;
      results.replaceChildren(text(this.catalogPending ? 'Каталог проверяется. Поиск продолжится после проверки…' : 'Поиск…'));
      try {
        const candidates = candidateList(await this.api.catalog(query.value));
        if (current !== generation || !results.isConnected) return;
        results.replaceChildren(candidates.length ? text('Сверьте варианты и выберите код вручную.') : text('Подходящих позиций не найдено.'));
        for (const c of candidates) results.append(this.candidate(c, () => {
          row.material_id = c.code; row.material_status = 'confirmed'; this.catalogChoices.set(row, c.code); changed(); this.render();
        }));
      } catch (error) { if (current === generation) results.replaceChildren(text(error.message || 'Поиск не выполнен.')); }
    }), results);
    return holder;
  }

  recognition() {
    const doc = this.card;
    const unavailable = ocrUnavailable(doc);
    const job = this.batch.find(entry => entry.scope === this.scope && entry.id === doc.id);
    const retry = job ? retryableJob(job) : ['ready','failed'].includes(doc.ocr_status);
    const failure = cardRecognitionFailure(doc);
    return h('div', {}, text(this.stageLabels()[1]),
      this.dirty && text('Сохраните изменения перед распознаванием.'),
      unavailable && text(unavailable),
      job?.detail && job.state !== 'unavailable' && text(job.detail),
      !job?.detail && failure && text(failure),
      retry && btn('Повторить распознавание', () => {
        if (job) return this.processBatch([job]);
        const recovery = {id:doc.id, names:[doc.draft?.number || doc.id], mode:doc.ocr_mode,
          enabled:doc.ocr_enabled, scope:this.scope, state:'queued'};
        this.batch.push(recovery);
        return this.processBatch([recovery]);
      }, this.busy || this.batchRunning || this.dirty || !(job ? job.enabled : doc.ocr_enabled)),
      doc.ocr_text && h('pre', { text: doc.ocr_text }),
      (doc.ocr_warnings || []).map(text), recheckAudit(doc),
      doc.ocr_suggestion && h('details', {}, h('summary', { text: 'Предложенные поля' }),
        h('pre', { text: JSON.stringify(suggestionCopy(doc.ocr_suggestion), null, 2) }),
        btn('Использовать предложенные поля', () => {
          if (!window.confirm('Заменить поля черновика результатом распознавания? Нужно сверить их с фото и сохранить.')) return;
          this.draft = suggestionCopy(doc.ocr_suggestion); this.catalogChoices = new WeakMap(); this.markDirty(); this.open('header');
        }, this.busy)));
  }

  review() {
    if (this.pending(this.card.id)) return text('Дождитесь завершения распознавания.');
    const validation = pendingInitialRecognition(this.card) ? null : this.validation;
    const issues = validation?.issues || [];
    return h('div', { class: 'supply-review-controls' }, h('p', { class: 'supply-issues-count', text: this.issueSummary() }), this.question(), this.dirty ? text('Сохраните черновик перед проверкой.') :
      validation ? issues.length ? h('ul', {}, issues.map(i => h('li', { text: `${i.severity === 'error' ? 'Ошибка' : 'Предупреждение'}: ${issuePath(i.path)} — ${issueLabels[i.code] || i.code}` }))) : text('Замечаний к сохранённой версии нет.') : text('Сохранённая версия ещё не проверена.'),
    btn('Проверить сохранённую версию', () => this.run(() => this.validate()), this.dirty || this.busy, 'primary'),
    btn('Подтвердить сверку с оригиналом', () => {
      if (!window.confirm('Подтверждаете, что сверили сохранённую версию с оригиналом?')) return;
      this.run(async () => this.setCard(await this.api.approve(this.card.id, this.card.revision, true)));
    }, this.dirty || this.busy || validation?.revision !== this.card.revision || issues.some(i => i.severity === 'error') || approved(this.card)),
    !this.dirty && approved(this.card) && text('Сохранённая версия подтверждена.'));
  }

  exportControls() {
    const available = !this.dirty && approved(this.card);
    const exchangeAvailable = available && this.card.exchange1c_ready === true;
    const exportButton = (label, format, filename, title) => {
      const button = btn(label, () => this.downloadExport(format, filename), this.busy || !(format === 'exchange1c' ? exchangeAvailable : available));
      if (title) button.title = title;
      return button;
    };
    const exchangeHelp = 'JSON-пакет; нужна настроенная внешняя обработка. Не прямая загрузка в 1С.';
    return h('div', { class: 'supply-review-controls' },
      text(available ? 'Обычные JSON и CSV не предназначены для импорта в 1С.' : 'Экспорт доступен после сверки и подтверждения сохранённой версии.'),
      h('div', { class: 'supply-actions' }, ['json','csv'].map(format => exportButton(`Выгрузить ${format.toUpperCase()}`,
        format, (id) => `invoice-${id}-generic.${format}`)),
        exportButton('Для обработки 1С', 'exchange1c', (id, revision) => `invoice-${id}-r${revision}-exchange1c.json`, exchangeHelp)),
      h('small', { text: exchangeHelp }),
      available && !exchangeAvailable && h('small', { text: this.card.exchange1c_ready === false
        ? 'Для пакета подтвердите код каталога по каждой позиции и подтвердите исправленную версию.'
        : 'Этот сервис не сообщил, что пакет для обработки 1С доступен.' }));
  }

  downloadExport(format, filename) {
    if (this.dirty || !approved(this.card) || (format === 'exchange1c' && this.card.exchange1c_ready !== true)) return;
    return this.run(async () => {
      const { id, revision } = this.card;
      let out;
      try { out = await this.api.export(id, revision, format); }
      catch (error) {
        // A rejection may invalidate previously cached approval (e.g. catalog changed).
        // Refresh the server view but never retry a download automatically.
        try { await this.validate(); } catch { /* Keep export unavailable without current status. */ }
        throw error;
      }
      const bytes = Uint8Array.from(atob(out.base64), c => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: out.mime }));
      const a = h('a', { href: url, download: filename(id, revision) });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      this.exported.set(id, revision);
      this.message = format === 'exchange1c' ? 'JSON-пакет передан в загрузки. Данные в 1С не передавались.' : 'Файл передан в загрузки.';
    });
  }
}
