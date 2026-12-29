import { h, icon } from './dom.js';
import { STAGES, CARDS, HEADERS, ITEMS, HEADER_GROUPS, ITEM_GROUPS, HEADER_LABELS, ITEM_LABELS, QUEUES, queueInvoices, approved, candidateList, canChoose, checkedSavedCard, catalogQuery, clearMatch, questionContext, selectedMaterial, validatedMaterial, stageStates, pendingInitialRecognition, uncertainField, explicitPagePartition, catalogMatchKind, invoiceAmount, catalogSuggestionFor, massNumber, formatMass, catalogRecordFor, catalogMassLabel } from './supply-model.mjs';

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
const retainedPartial = (batch, group) => !!batch && batch.status !== 'running' && group?.error === 'extraction_incomplete' && !!group.invoice_id;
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
    this.invoiceDetails = new Map(); this.detailsRequested = new Set(); this.resultLimit = 24;
    this.autoOpen = new Map(); this.openDetails = new Set(); this.pollFailures = 0;
    this.warnUnsaved = (event) => { event.preventDefault(); event.returnValue = ''; };
    this.render();
  }

  screen(view) {
    this.navigation++;
    this.activeView = view;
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

  setQueue(key) { this.navigation++; this.resultLimit = 24; this.queue = Object.hasOwn(QUEUES, key) ? key : 'all'; this.render(); }

  start() { if (this.status === 'unknown' && !this.busy) this.refresh(); }

  async run(fn) {
    if (this.busy) return;
    this.busy = true; this.message = ''; this.render();
    try { await fn(); }
    catch (error) { this.message = error?.message || 'Операцию не удалось выполнить.'; }
    finally { this.busy = false; this.render(); this.flushChatRefresh(); }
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
        await this.list(scope, true); this.status = 'connected';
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

  refreshAfterChat(scope) {
    if (!scope || scope !== this.scope || this.status !== 'connected') return;
    this.chatRefreshScope = scope;
    return this.flushChatRefresh();
  }

  async flushChatRefresh() {
    if (this.busy || this.chatRefreshing || !this.chatRefreshScope) return;
    const scope = this.chatRefreshScope;
    this.chatRefreshScope = null;
    if (scope !== this.scope || this.status !== 'connected') return;
    this.chatRefreshing = true;
    const original = this.card;
    let refreshed;
    try {
      if (original) {
        try {
          const latest = await this.api.card(original.id);
          if (scope === this.scope && this.card === original && latest?.id === original.id && latest.revision > original.revision) {
            this.rememberInvoice(latest); refreshed = latest;
            if (this.dirty) {
              this.chatConflict = {id:original.id, revision:latest.revision};
              this.updateChatNotice();
            } else if (!this.busy) {
              this.setCard(latest);
              this.rowIndex = Math.min(this.rowIndex, Math.max(0, this.draft.items.length - 1));
              this.render();
            } else this.chatRefreshScope = scope;
          }
        } catch { /* Keep the last visible revision if the read is unavailable. */ }
      }
      if (scope === this.scope && !this.busy) {
        try {
          await this.list(scope);
          if (scope === this.scope) {
            if (refreshed && this.card?.id === refreshed.id && this.card.revision <= refreshed.revision) this.rememberInvoice(refreshed);
            this.renderPanel();
          }
        }
        catch { /* Keep the current list usable. */ }
      }
    } finally {
      this.chatRefreshing = false;
      if (this.chatRefreshScope) void this.flushChatRefresh();
    }
  }

  chatNotice() {
    return this.chatConflict?.id === this.card?.id && this.dirty ?
      'В чате сохранена новая версия. Ваши правки остались в этой карточке. Перед сохранением откройте новую версию и перенесите нужные изменения.' : '';
  }

  updateChatNotice() {
    for (const view of [this.canvas, this.cardPane, this.originalPane]) {
      const notice = view.querySelector?.('.supply-chat-revision-notice');
      if (notice) notice.textContent = this.chatNotice();
    }
  }

  async list(scope = this.scope, refreshDetails = false) {
    const result = await (scope ? this.api.list(scope) : this.api.list());
    if (scope !== this.scope) return;
    if (!Array.isArray(result?.invoices)) throw new Error('Не удалось обновить накладные.');
    this.invoices = result.invoices;
    if (refreshDetails) { this.detailsRequested = new Set(); this.invoiceDetails.clear(); }
    if (!refreshDetails) for (const batch of this.durable.values()) this.includeBatchCards(batch);
  }

  includeBatchCards(batch) {
    for (const group of batch.groups || []) {
      if (!group.invoice_id || (group.status !== 'completed' && !retainedPartial(batch, group))) continue;
      if (this.invoices.some(invoice => invoice.id === group.invoice_id)) continue;
      this.invoices = [...this.invoices, {id:group.invoice_id, number:group.identity?.document_number, review_status:'needs_review'}];
    }
  }

  loadInvoiceDetails(visible) {
    if (typeof this.api?.card !== 'function' || !this.panelVisible()) return;
    const requests = this.detailsRequested, scope = this.scope;
    const ids = visible.filter(item => !Object.hasOwn(item,'supplier') || !Object.hasOwn(item,'total'))
      .map(item => item.id).filter(id => !requests.has(id) && !this.pending(id));
    if (!ids.length) return;
    ids.forEach(id => requests.add(id));
    const worker = async () => {
      while (ids.length && scope === this.scope && requests === this.detailsRequested) {
        const id = ids.shift();
        try {
          const card = await this.api.card(id);
          if (scope !== this.scope || requests !== this.detailsRequested || card?.id !== id || !card.draft) continue;
          const saved = this.invoiceDetails.get(id);
          if (saved?.revision > card.revision) continue;
          this.storeInvoiceDetails(card);
          // Update the two missing fields in place, leaving keyboard focus and open details alone.
          for (const row of this.panel.querySelectorAll('[data-invoice-id]')) {
            if (row.dataset.invoiceId !== id) continue;
            row.querySelector('.supply-result-supplier').textContent = card.draft.supplier || 'Поставщик не указан';
            row.querySelector('.supply-result-total').textContent = invoiceAmount(card.draft);
          }
        } catch { /* The summary remains usable; a manual refresh can retry metadata. */ }
      }
    };
    const workers = Math.min(ids.length, 4);
    for (let i = 0; i < workers; i++) void worker();
  }

  storeInvoiceDetails(card) {
    const {supplier, total, currency, number} = card.draft;
    this.invoiceDetails.set(card.id, {supplier, total, currency, number, revision:card.revision});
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
    this.card = card; this.draft = localCopy(card.draft); this.dirty = false; this.chatConflict = null;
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
    const summary = {id:card.id, number:card.draft?.number, review_status:card.review_status};
    if (card.draft) for (const key of ['supplier','total','currency']) summary[key] = card.draft[key];
    if (card.draft) {
      this.storeInvoiceDetails(card); this.detailsRequested.add(card.id);
    }
    if (i < 0) this.invoices.push(summary);
    else this.invoices[i] = summary;
  }

  markDirty() {
    if (!this.dirty) window.addEventListener('beforeunload', this.warnUnsaved);
    this.dirty = true; this.validation = null;
    const states = this.stageLabels();
    this.canvas.querySelectorAll('[data-stage]').forEach((node, i) => { node.textContent = states[i]; });
    const table = this.cardPane.querySelector('.supply-rows');
    if (table) table.replaceWith(this.rowTable());
    for (const view of [this.canvas, this.cardPane]) {
      const info = view.querySelector('.supply-revision');
      if (info) info.textContent = this.revisionText();
      const badge = view.querySelector('.supply-issues-count');
      if (badge) badge.textContent = this.issueSummary();
    }
    this.onBatchViewChange?.();
  }

  markChanged() {
    this.markDirty();
    if (this.saveButton && !this.busy) this.saveButton.disabled = false;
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
    const navigation = this.navigation, scope = this.scope;
    if (!id || this.pending(id) || !this.mayReplace()) { this.render(); return; }
    return this.run(async () => {
      const card = await this.api.card(id);
      if (scope !== this.scope || navigation !== this.navigation) return;
      if (card?.id !== id) throw new Error('Не удалось открыть накладную.');
      await this.openInvoiceCard(card);
    });
  }

  async openInvoiceCard(card) {
    this.setCard(card); this.photo = null; this.photoPage = 1;
    this.selected = 'overview'; this.editSection = 'header';
    this.openCanvas('supplyCard'); await this.fetchPhoto();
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
    this.navigation++;
    this.durable.clear(); this.memberships.clear(); this.batchPreview = null; this.pendingUpload = null; this.recentBatchId = null;
    this.autoOpen.clear(); this.openDetails.clear(); this.pollFailures = 0;
    this.chatRefreshScope = null; this.chatConflict = null;
    this.invoiceDetails.clear(); this.detailsRequested = new Set();
  }

  keepBatch(value, id = value?.batch_id) {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || value?.batch_id !== id || typeof value.status !== 'string') throw new Error('Сервис не подтвердил состояние пакета.');
    const prior = this.durable.get(id);
    this.durable.set(id, value);
    for (const group of value.groups || []) {
      if (group.invoice_id && group.status === 'completed' && !prior?.groups?.some(previous =>
        previous.status === 'completed' && previous.invoice_id === group.invoice_id)) {
        this.invoiceDetails.delete(group.invoice_id);
        this.detailsRequested.delete(group.invoice_id);
      }
    }
    this.includeBatchCards(value);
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
      // Replace the history only after validating every page, preserving the last usable view on failure.
      if (!recovered.every(batch => typeof batch?.batch_id === 'string' && /^[a-f0-9]{32}$/.test(batch.batch_id) && typeof batch.status === 'string')) throw new Error();
      this.durable = new Map();
      for (const batch of recovered) {
        this.keepBatch(batch);
        if (batch.status === 'running' && !this.autoOpen.has(batch.batch_id)) this.watchResult(batch.batch_id);
      }
      for (const id of this.autoOpen.keys()) if (this.durable.get(id)?.status !== 'running') this.autoOpen.delete(id);
    } catch (error) {
      this.batchFailure(error, 'Не удалось обновить ход обработки. Сохранённые накладные доступны; список можно обновить в «Других действиях».');
    } finally { this.scheduleBatches(); }
  }

  panelVisible() { return Boolean(this.panel.isConnected && this.panel.getClientRects?.().length); }

  resultContext() { return {scope:this.scope, navigation:this.navigation}; }

  watchResult(id, context = this.resultContext()) { this.autoOpen.set(id, context); }

  canAutoOpen(target) {
    if (target.scope !== this.scope || target.navigation !== this.navigation || this.dirty || this.queue !== 'all' ||
        !this.panelVisible() || this.busy || this.batchRunning ||
        !['supplyQueue','supply',undefined].includes(this.activeView)) return false;
    const focus = globalThis.document?.activeElement;
    return !focus?.closest('input,textarea,select,[contenteditable="true"], .supply-result-details[open], .supply-batch-membership') &&
      !this.panel.querySelector('details[open]');
  }

  async openResult(batch) {
    if (batch?.status !== 'completed') return;
    const target = this.autoOpen.get(batch.batch_id);
    this.autoOpen.delete(batch.batch_id);
    const completed = batch.groups?.filter(group => group.status === 'completed' && group.invoice_id) || [];
    // Multiple documents belong in the list rather than arbitrarily choosing one.
    if (!target || completed.length !== 1 || !this.canAutoOpen(target)) return;
    try {
      const id = completed[0].invoice_id;
      const card = await this.api.card(id);
      if (card?.id !== id || !this.canAutoOpen(target)) return;
      await this.run(() => this.openInvoiceCard(card));
    } catch { /* The result stays in the list for manual opening. */ }
  }

  scheduleBatches() {
    clearTimeout(this.batchTimer); this.batchTimer = null;
    if (this.status !== 'connected' || ![...this.durable.values()].some(batch => batch.status === 'running')) return;
    this.batchTimer = setTimeout(() => this.pollBatches(), 1500 * 2 ** Math.min(this.pollFailures, 3));
    this.batchTimer?.unref?.();
  }

  async pollBatches() {
    if (this.busy || this.batchRunning) { this.scheduleBatches(); return; }
    if (this.batchPolling) return;
    this.batchPolling = true;
    const scope = this.scope;
    let changed = false, refreshCards = false, failed = false;
    const finished = [];
    try {
      for (const batch of [...this.durable.values()]) {
        if (batch.status !== 'running') continue;
        try {
          const latest = await this.api.batchGet(batch.batch_id, scope);
          if (scope !== this.scope || this.durable.get(batch.batch_id) !== batch) continue;
          if (JSON.stringify(latest) === JSON.stringify(batch)) continue;
          this.keepBatch(latest, batch.batch_id); changed = true;
          if (latest.status !== 'running') finished.push(latest);
          refreshCards ||= latest.status !== 'running' || latest.groups?.some(group => group.status === 'completed' &&
            !batch.groups?.some(previous => previous.invoice_id === group.invoice_id && previous.status === 'completed'));
        } catch (error) {
          if (scope !== this.scope) return;
          if (this.durable.get(batch.batch_id) !== batch) continue;
          this.batchFailure(error, this.message);
          if (scope !== this.scope) return;
          failed = true;
        }
      }
      if (refreshCards && scope === this.scope) {
        try { await this.list(scope); }
        catch { /* Batch cards are already available even if the list endpoint is down. */ }
      }
      if (scope !== this.scope) return;
      const previousFailures = this.pollFailures;
      this.pollFailures = failed ? previousFailures + 1 : 0;
      if (changed || Boolean(previousFailures) !== failed) this.renderPanel();
      for (const batch of finished) {
        if (batch.status === 'completed') await this.openResult(batch);
        else this.autoOpen.delete(batch.batch_id);
      }
    } finally { this.batchPolling = false; this.scheduleBatches(); }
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
    const context = this.resultContext();
    this.message = ''; this.batchRunning = true; this.batchUploading = true; this.renderPanel();
    let savedId;
    try {
      // Reuse the exact bytes if the first response was lost after storage.
      pending.files ??= await Promise.all(photos.map(async file => ({mime:file.type, bytes:new Uint8Array(await file.arrayBuffer())})));
      const saved = await this.api.batchUpload(pending.files, scope, uploadKey);
      if (scope !== this.scope) return;
      const batch = this.keepBatch(saved);
      this.recentBatchId = savedId = batch.batch_id;
      this.watchResult(batch.batch_id, context);
      this.pendingUpload = null;
      this.batchUploading = false; this.renderPanel();
      if (!this.ocrReadiness && batch.status === 'uploaded') await this.launchBatch(batch.batch_id, scope);
    } catch (error) {
      this.batchFailure(error, this.batchUploading
        ? 'Загрузка не подтверждена. Повторите сохранение этого пакета: повтор не создаст копию. Если фото не читаются, отмените повтор и выберите снимки заново.'
        : 'Не удалось запустить обработку. Обновите список и повторите для сохранённого пакета.');
    } finally {
      this.batchRunning = false; this.batchUploading = false; this.scheduleBatches(); this.renderPanel();
      if (savedId) await this.openResult(this.durable.get(savedId));
    }
  }

  async saveChatPaths(job, phase, changed) {
    const scope = job.scope;
    const context = this.resultContext();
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
      this.watchResult(job.id, context);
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
      const detail = job.id ? 'Фото сохранены. Не удалось подтвердить запуск. Повторите обработку без новой загрузки.' :
        'Загрузка не подтверждена. Проверьте, что фото читаются (JPEG/PNG, до 8 МБ на фото и до 64 МБ на пакет), и повторите. Повтор не создаст копию.';
      this.batchFailure(error, detail);
      phase(job.id ? 'recognition_error' : 'upload_error', detail);
    } finally {
      this.batchRunning = false;
      this.scheduleBatches(); this.renderPanel(); changed();
      if (job.id) await this.openResult(this.durable.get(job.id));
    }
  }

  showChatBatch(id) {
    if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) return;
    this.recentBatchId = id;
    this.setQueue('all');
    this.back();
    const batch = this.durable.get(id);
    const ready = batch?.groups?.filter(group => group.status === 'completed' && group.invoice_id) || [];
    if (batch?.status === 'completed' && ready.length === 1) return this.selectInvoice(ready[0].invoice_id);
    const result = this.panel.querySelector(`[data-batch-id="${id}"]`);
    if (result) result.scrollIntoView({block:'nearest'});
    else this.panel.scrollTop = 0;
  }

  async launchBatch(id, scope) {
    if (!this.externalConsent(scope)) {
      this.message = 'Фото сохранены. Чтобы распознать их, разрешите отправку в OpenRouter.'; return;
    }
    await this.sendBatchRecognition(id, scope);
  }

  async sendBatchRecognition(id, scope) {
    const result = await this.api.batchRecognize(id, true, scope);
    if (scope !== this.scope) return;
    const latest = result?.batch_id && result.status ? result : await this.api.batchGet(id, scope);
    if (scope !== this.scope) return;
    const batch = this.keepBatch(latest, id);
    if (batch.groups?.some(group => group.status === 'completed')) await this.list(scope).catch(() => {});
  }

  batchHasUnsavedCard(id) {
    return !!this.dirty && this.durable.get(id)?.groups?.some(group => group.invoice_id === this.card?.id && group.status !== 'completed');
  }

  async actOnBatch(id, groups) {
    if (this.batchHasUnsavedCard(id)) return 'Сохраните правки открытого черновика перед повторным распознаванием.';
    if (this.batchRunning || this.busy || this.status !== 'connected' || this.ocrReadiness) return;
    const scope = this.scope;
    this.batchRunning = true; this.message = ''; this.watchResult(id); this.renderPanel();
    try {
      if (groups) {
        // Never start recognition until the explicit partition is accepted.
        if (!this.externalConsent(scope)) {
          this.message = 'Фото сохранены. Для распознавания нужно согласие на отправку в OpenRouter.'; return this.message;
        }
        const result = await this.api.batchConfirm(id, groups, scope);
        if (scope !== this.scope) return;
        const confirmed = this.keepBatch(result, id);
        if (confirmed.status !== 'uploaded') throw new Error();
        await this.sendBatchRecognition(id, scope);
      } else await this.launchBatch(id, scope);
    } catch (error) {
      this.batchFailure(error, 'Не удалось подтвердить запуск. Фото сохранены — повторите обработку.');
    } finally { this.batchRunning = false; this.scheduleBatches(); this.renderPanel(); }
    await this.openResult(this.durable.get(id));
    return this.message;
  }

  async previewBatchOriginal(id, index, name, key = `batch:${id}`) {
    if (this.batchRunning || this.busy || this.status !== 'connected') return;
    const scope = this.scope;
    const details = [...(this.panel.querySelectorAll?.('details[data-detail-key]') || [])].find(node => node.dataset.detailKey === key);
    if (details) details.open = true;
    this.openDetails.add(key);
    this.batchPreview = {id, name, key}; this.renderPanel();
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
    const active = [...this.durable.values()].filter(batch => batch.status !== 'completed');
    if (!active.length && !this.pendingUpload && !this.batchUploading) return null;
    const disabled = this.batchRunning || this.busy || this.status !== 'connected';
    const labels = {uploaded:'Фото сохранены', running:'Распознаём документы…', needs_confirmation:'Проверьте распределение страниц',
      partial:'Часть документов готова', failed:'Обработка не завершилась', completed:'Готово к сверке'};
    const priority = batch => batch.batch_id === this.recentBatchId ? -1 : batch.status === 'running' ? 0 : 1;
    const rows = active.sort((a, b) => priority(a) - priority(b));
    return h('section', {class:'supply-batch supply-processing', 'aria-label':'Обработка фото'},
      h('h3', {text:'Обработка фото'}), this.batchUploading && h('p', {role:'status', text:'Загружаем оригиналы…'}),
      this.pendingUpload && !this.batchUploading && h('div', {class:'supply-actions'},
        btn('Повторить сохранение фото', () => this.savePendingUpload(), disabled, 'primary'),
        btn('Отменить повтор', () => {this.pendingUpload = null; this.message = ''; this.renderPanel();}, disabled, 'outline')),
      h('ul', {class:'supply-result-list'}, rows.map((batch) => {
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
        const partialGroups = invoiceGroups.filter(group => retainedPartial(batch, group));
        const failedBatch = ['partial','failed'].includes(batch.status);
        const groupFailures = failedBatch ? invoiceGroups.flatMap((group, index) => {
          const message = group.status === 'failed' && diagnosticMessage(group.error_diagnostic);
          const number = group.identity?.document_number;
          return message ? [text(`${number ? `Накладная № ${number}` : `Документ ${index + 1}`}: ${message}`)] : [];
        }) : [];
        const dirtyPartial = this.batchHasUnsavedCard(id);
        const done = invoiceGroups.filter(group => group.status === 'completed' && group.invoice_id).length;
        const title = batch.status === 'running' && !invoiceGroups.length ? 'Группируем страницы…' : labels[batch.status] || 'Состояние не подтверждено';
        const retry = ['uploaded','partial','failed'].includes(batch.status);
        return h('li', {class:'supply-process-card', dataset:{batchId:id, state:batch.status}},
          h('div', {class:'supply-process-title'}, icon(failedBatch ? 'alert' : 'image','sm'), h('strong', {role:'status', text:title})),
          invoiceGroups.length > 0 ? text(`Карточек готово: ${done} из ${invoiceGroups.length}`) : text(`Снимков: ${pages.length}`),
          partialGroups.length > 0 && text(incompleteExtractionWarning),
          dirtyPartial && text('Сохраните правки открытого черновика перед повторным распознаванием.'),
          groupFailures,
          failedBatch && text(typeof batch.error === 'string' && Object.hasOwn(batchRecovery, batch.error)
            ? batchRecovery[batch.error] : 'Оригиналы сохранены. Повторите обработку без загрузки фото.'),
          retry && btn(batch.status === 'uploaded' ? 'Распознать сохранённые фото' : 'Повторить обработку',
            () => this.actOnBatch(id), disabled || dirtyPartial || !!this.ocrReadiness, failedBatch ? 'outline' : ''),
          review && invoiceGroups.some(group => group.error === 'group_exceeds_limits') &&
            text('Предложенная группа превышает 5 страниц или 24 МБ на документ. Проверьте состав: группа не будет разбита автоматически.'),
          review && invoiceGroups.length > 0 && h('div', {}, h('strong', {text:'Предварительные группы ИИ'}),
            h('ul', {}, invoiceGroups.map(group => h('li', {text:group.page_indices?.map(index => `стр. ${index + 1}`).join(' → ')})))),
          review,
          this.batchDetails(batch, `batch:${id}`, disabled));
      })));
  }

  batchDetails(batch, key, disabled, invoiceId) {
    const id = batch?.batch_id;
    const preview = this.batchPreview?.id === id && this.batchPreview?.key === key ? this.batchPreview : null;
    const pages = Array.isArray(batch?.pages) ? batch.pages : [];
    const duplicates = Array.isArray(batch?.duplicates) ? batch.duplicates : [];
    const pageNumber = index => Number.isInteger(index) ? String(index + 1) : '—';
    return this.details(key, 'Детали',
      invoiceId && h('small', {text:`ID документа: ${invoiceId}`}),
      id && h('small', {text:`ID обработки: ${id}`}),
      duplicates.length > 0 && text(`Повторных снимков: ${duplicates.length}. Они не учитываются в товарных строках.`),
      duplicates.length > 0 && h('ul', {}, duplicates.map(entry => h('li', {text:
        `Страница ${pageNumber(entry?.page_index)} → повтор страницы ${pageNumber(entry?.duplicate_of)}`}))),
      pages.length > 0 && h('div', {class:'supply-actions', 'aria-label':'Все оригиналы пакета'}, pages.map((page, index) => {
        const pageId = Number.isInteger(page?.index) ? page.index : Number.isInteger(page?.page_index) ? page.page_index : index;
        const name = `Страница ${index + 1}`;
        return btn(name, () => this.previewBatchOriginal(id, pageId, name, key), disabled, 'outline');
      })),
      preview && h('figure', {class:'supply-batch-original'}, h('figcaption', {text:preview.name}),
        btn('Закрыть оригинал', () => {this.batchPreview = null; this.renderPanel();}),
        preview.photo && imageTypes.includes(preview.photo.mime) ? h('img', {src:`data:${preview.photo.mime};base64,${preview.photo.base64}`, alt:preview.name}) :
          text(preview.error ? 'Оригинал не загрузился.' : 'Загружаем оригинал…')));
  }

  details(key, label, ...children) {
    const toggle = event => {
      if (!event.currentTarget.isConnected) return;
      if (event.currentTarget.open) this.openDetails.add(key);
      else this.openDetails.delete(key);
    };
    return h('details', {class:'supply-result-details', dataset:{detailKey:key}, open:this.openDetails.has(key), ontoggle:toggle},
      h('summary', {text:label,dataset:{focusKey:`details:${key}`}}), h('div', {class:'supply-detail-body'}, children));
  }

  invoiceRow(invoice, source, unavailable) {
    const {batch, group, position} = source || {};
    const detail = this.invoiceDetails.get(invoice.id) || {};
    const partial = retainedPartial(batch, group);
    const exported = this.exported.has(invoice.id) && invoice.review_status === 'approved';
    const state = partial ? 'partial' : group?.status === 'failed' ? 'failed' : group?.status === 'running' ? 'running' :
      group?.status === 'pending' ? 'pending' : exported ? 'exported' : invoice.review_status === 'approved' ? 'approved' : 'review';
    const labels = {partial:'Неполный черновик', failed:'Ошибка распознавания', running:'Распознаём…', pending:'Ожидает обработки',
      exported:'Выгружена', approved:'Готова к выгрузке', review:'К проверке'};
    const number = invoice.number || (detail.revision === undefined ? group?.identity?.document_number : detail.number);
    const title = number ? `Накладная № ${number}` : 'Накладная без номера';
    const supplier = Object.hasOwn(invoice,'supplier') ? invoice.supplier :
      detail.revision === undefined ? group?.identity?.supplier : detail.supplier;
    const disabled = unavailable || this.busy || this.pending(invoice.id);
    const descriptions = ['supplier','total','status'].map(field => `supply-${field}-${invoice.id}`);
    return h('li', {class:'supply-result-card', dataset:{invoiceId:invoice.id, batchId:batch?.status === 'completed' ? batch.batch_id : '',
      marker: position === undefined ? '' : String(position % 6)}},
      h('button', {class:'supply-result-open', type:'button', 'aria-label':title, 'aria-describedby':descriptions.join(' '),
        disabled, dataset:{focusKey:`invoice:${invoice.id}`}, onclick:() => this.selectInvoice(invoice.id)},
        h('span', {class:'supply-result-icon','aria-hidden':'true'}, icon('fileText','sm')),
        h('span', {class:'supply-result-identity'}, h('strong', {text:title}),
          h('span', {class:'supply-result-supplier', id:descriptions[0], text:supplier || 'Поставщик не указан'})),
        h('span', {class:'supply-result-meta'}, h('strong', {class:'supply-result-total', id:descriptions[1], text:invoiceAmount({...invoice,...detail})}),
          h('span', {class:'supply-result-status',id:descriptions[2],dataset:{state},text:labels[state]})), icon('chevR','sm')),
      this.batchDetails(batch, `invoice:${invoice.id}`, unavailable || this.batchRunning || this.busy, invoice.id));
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
    if (this.panel.querySelectorAll) for (const detail of this.panel.querySelectorAll('details[data-detail-key]')) {
      if (detail.open) this.openDetails.add(detail.dataset.detailKey);
      else this.openDetails.delete(detail.dataset.detailKey);
    }
    const unavailable = this.status !== 'connected';
    const status = this.status === 'unconfigured' ? 'Подключение накладных пока недоступно. Убедитесь, что агент снабжения установлен и связан с SYS AI.' :
      this.status === 'failed' ? 'Не удалось связаться с обработчиком накладных. Проверьте интернет и повторите проверку.' :
        this.status === 'connected' ? 'Сервис накладных подключён. Адрес и токен вводить не нужно.' : this.busy ? 'Проверяем подключение…' : 'Подключение ещё не проверено.';
    const uploadDisabled = unavailable || this.batchRunning || this.busy || (this.api?.batchUpload && (!this.scope || !!this.pendingUpload));
    const photoInput = h('input', { hidden: true, type: 'file', multiple: true, accept: imageTypes.join(','), disabled: uploadDisabled,
      onchange: (event) => this.upload(event.target.files) });
    const filtered = queueInvoices(this.invoices, this.queue, this.exported);
    const index = new Map();
    for (const batch of this.durable.values()) (batch.groups || []).forEach((group, position) => {
      if (group.invoice_id) index.set(group.invoice_id, {batch, group, position});
    });
    // Recent chat results lead the list. Different document IDs are never
    // collapsed just because suppliers reused the same printed number.
    const recent = item => Number(index.get(item.id)?.batch.batch_id === this.recentBatchId && !!this.recentBatchId);
    const visible = [...filtered].sort((a,b) => recent(b) - recent(a)).slice(0, this.resultLimit);
    const retry = btn(unavailable ? 'Проверить подключение' : 'Обновить список', () => this.refresh(), this.busy || this.batchRunning, 'outline');
    const tools = !unavailable && this.details('tools','Другие действия',
      h('div', {class:'supply-actions supply-upload'}, retry, this.queue === 'all' &&
        btn('Загрузить фото без чата', () => photoInput.click(), uploadDisabled, 'outline'), photoInput),
      this.queue === 'all' && h('small', {text:'JPEG или PNG, до 8 МБ на снимок.'}));
    const processing = this.queue === 'all' && (this.api?.batchUpload ? (!unavailable && this.durableRows()) : this.batchRows());
    const content = [h('header', {class:'supply-result-header'}, h('div', {class:'supply-kicker', text:'Снабжение'}),
      h('h2', {text:QUEUES[this.queue]}), this.queue === 'all' && !unavailable &&
      text('Прикрепите фото в чате и напишите, что сделать. Результаты появятся здесь.')),
      unavailable && h('p', {role:'status',text:status}), unavailable && retry,
      !unavailable && this.ocrReadiness && text(this.ocrReadiness),
      !unavailable && this.api?.batchUpload && !this.scope && text('Синхронизируйте агент с SYS AI, чтобы подтвердить доступ к накладным.'),
      this.pollFailures > 0 && h('p', {role:'status', text:'Связь прервалась. Проверим состояние автоматически — фото уже сохранены.'}),
      (this.message || this.busy) && this.messageNode(),
      this.queue === 'catalog' ? this.catalogPane(unavailable) : h('div', {class:'supply-queue'},
        this.queue === 'exported' && text('Показаны выгрузки, выполненные в этом окне. История на сервере пока не ведётся.'),
        !unavailable && this.batchExportControls(visible),
        visible.length > 0 && h('ul', {class:'supply-result-list','aria-label':'Накладные'}, visible.map(invoice =>
          this.invoiceRow(invoice, index.get(invoice.id), unavailable))),
        filtered.length > visible.length && btn('Показать ещё накладные', () => {this.resultLimit += 24; this.renderPanel();}, false, 'outline'),
        !unavailable && !filtered.length && (this.queue !== 'all' ? text('В этом списке нет накладных.') : !processing &&
          h('div', {class:'supply-surface supply-onboarding supply-result-empty'}, icon('fileText'), h('h3', {text:'Добавьте первую накладную'}),
            text(this.ocrReadiness ? 'Фото можно сохранить до восстановления распознавания.' :
              'После отправки фото распознавание начнётся автоматически. Сверьте результат с оригиналом перед выгрузкой.'),
            this.catalogLoaded === false && !this.catalogPending && btn('Открыть номенклатуру', () => {this.setQueue('catalog'); this.back();}, false, 'outline'))),
        processing), tools];
    // Polls may replace this list while the user is reading it. Restore focus
    // by stable result/action identity, never by the order of cards.
    const active = globalThis.document?.activeElement;
    const key = active && this.panel.contains?.(active) && active.dataset?.focusKey;
    this.panel.replaceChildren(...content.filter(Boolean));
    if (key) [...this.panel.querySelectorAll('[data-focus-key]')].find(node => node.dataset.focusKey === key)?.focus({preventScroll:true});
    if (!unavailable) queueMicrotask(() => {
      if (!this.panel.isConnected || this.queue === 'catalog' || this.status !== 'connected') return;
      const rendered = new Set([...this.panel.querySelectorAll('[data-invoice-id]')].map(row => row.dataset.invoiceId));
      this.loadInvoiceDetails(visible.filter(i => rendered.has(i.id)));
    });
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
      h('h2', { text: label }), statusLine(),
      h('p', {class:'supply-chat-revision-notice supply-message', role:'status', text:this.chatNotice()})), btn('К накладным', () => this.back(), false, 'outline'))];
    const redraw = (view, ...elements) => { const scroll = view.scrollTop; view.replaceChildren(...elements.flat().filter(Boolean)); view.scrollTop = scroll; };
    const current = targets.indexOf(this.selected);
    redraw(this.canvas, ...head('Холст снабжения'), h('ol', { class: 'supply-stages' }, STAGES.map(([key, label], i) =>
      h('li', {}, h('span', { class: 'supply-step', text: String(i + 1), 'aria-hidden': 'true' }),
        h('button', { class: 'supply-stage', type: 'button', 'aria-label': label, 'aria-current': i === current ? 'step' : undefined,
          onclick: () => this.open(targets[i]) }, h('strong', { text: label }), h('span', { class: 'supply-badge', dataset: { stage: key }, text: states[i] }), icon('chevR', 'sm'))))),
      this.card && this.nextAction(),
      this.card && ['recognition','issues','export'].includes(this.selected) && h('section', { class:'supply-surface' }, this.section()), this.messageNode());
    redraw(this.originalPane, ...head('Оригинал'), this.original(), this.messageNode());
    redraw(this.cardPane, ...head(this.draft?.number ? `Накладная № ${this.draft.number}` : 'Карточка документа'), this.card ? this.documentCard() : this.original(true), this.messageNode());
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

  photoHidden() {
    if (this.hidePhoto === undefined) {
      try { this.hidePhoto = window.localStorage.getItem('sysai.supply.hidePhoto') === 'yes'; }
      catch { this.hidePhoto = false; }
    }
    return this.hidePhoto;
  }

  togglePhoto() {
    this.hidePhoto = !this.photoHidden();
    try { window.localStorage.setItem('sysai.supply.hidePhoto', this.hidePhoto ? 'yes' : 'no'); } catch { /* lasts until the window closes */ }
    this.render();
  }

  documentCard() {
    const hidden = this.photoHidden();
    const active = this.editSection || 'header';
    const failure = cardRecognitionFailure(this.card);
    const unavailable = ocrUnavailable(this.card);
    return h('div', { class: hidden ? 'supply-review-layout no-photo' : 'supply-review-layout' }, !hidden && this.original(true), h('div', { class: 'supply-data supply-surface' },
      h('div', { class: 'supply-actions' }, btn(hidden ? 'Показать фото' : 'Скрыть фото', () => this.togglePhoto(), false, 'outline')),
      h('div', { class: 'supply-cards', role: 'group', 'aria-label': 'Разделы карточки' },
        ...[['header','Реквизиты'],['items','Позиции'],['issues','Замечания']].map(([key,label]) => h('button', { class: 'supply-segment',
          type:'button', text:label, 'aria-pressed': String(key === active), onclick: () => this.open(key) }))),
      h('p', { class: 'supply-issues-count', text: this.issueSummary() }),
      unavailable && text(unavailable),
      failure && text(failure),
      this.card.ocr_error === 'extraction_incomplete' && failure !== incompleteExtractionWarning && text(incompleteExtractionWarning),
      this.card.ocr_error !== 'extraction_incomplete' && this.card.review_status !== 'approved' && this.card.ocr_status === 'draft_ready' && text('Поля заполнены распознаванием. Сверьте значения со всеми страницами оригинала.'),
      (this.card.ocr_warnings || []).map(text), recheckAudit(this.card),
      this.toolbar(active), active === 'header' && this.section('header'), this.rowTable(), active === 'items' && this.section('items')));
  }

  toolbar(which) {
    const save = btn('Сохранить черновик', () => this.run(async () => {
      this.setCard(await this.api.save(this.card.id, this.card.revision, this.draft));
      this.message = 'Черновик сохранён.';
    }), !this.dirty || this.busy, 'primary');
    this.saveButton = save;
    const tools = [save];
    if (which === 'items') tools.push(btn('Добавить позицию', () => {
      this.draft.items.push({});
      this.rowIndex = this.draft.items.length - 1;
      this.markChanged();
      this.render();
    }, this.draft.items.length >= 100 || this.busy, 'outline'));
    tools.push(this.question(which));
    return h('div', { class: 'supply-toolbar', role: 'toolbar', 'aria-label': 'Действия с карточкой' }, tools);
  }

  rowTable() {
    if (!this.draft.items.length) return text('Нет позиций.');
    return h('div', { class: 'supply-rows' },
      h('div', { class: 'supply-table-wrap' }, h('table', { class: 'supply-table' },
        h('thead', {}, h('tr', {}, ['№','Наименование','Кол-во','Ед.','Масса','Сумма с НДС','Каталог'].map(value => h('th', { scope: 'col', text: value })))),
        h('tbody', {}, this.draft.items.map((row, i) => h('tr', { class: this.selected === 'items' && i === this.rowIndex ? 'on' : '' },
          h('td', {}, h('button', { type: 'button', class: 'btn', text: String(i + 1), 'aria-label': `Открыть позицию ${i + 1}`,
            onclick: () => { this.rowIndex = i; this.open('items'); } })),
          h('td', { text: row.name ?? '—' }),
          h('td', { text: row.quantity ?? '—' }),
          h('td', { text: row.unit ?? '—' }),
          this.rowMassCell(row, i),
          h('td', { text: row.total ?? '—' }),
          h('td', { class: 'supply-catalog-cell' }, this.catalogRowStatus(row, i), this.rowCatalogPicks(row, i))))))),
      this.catalogMassSummary());
  }

  rowMassCell(row, index) {
    const record = catalogRecordFor(this.card, row, index, this.materialOf(row));
    const gross = massNumber(record?.gross_mass);
    const net = massNumber(record?.net_mass);
    if (record && (gross !== null || net !== null)) {
      const base = gross ?? net;
      const qty = massNumber(row.quantity);
      const label = gross !== null && net !== null && gross !== net
        ? `брутто ${formatMass(gross)} / нетто ${formatMass(net)} кг`
        : `${formatMass(base)} кг`;
      return h('td', { class: 'supply-mass' }, h('span', { text: label }),
        qty !== null ? h('small', { text: `× ${formatMass(qty)} = ${formatMass(base * qty)} кг` }) : null);
    }
    const ownGross = massNumber(row.gross_mass);
    const ownNet = massNumber(row.net_mass);
    if (ownGross === null && ownNet === null) return h('td', { class: 'supply-mass', text: '—' });
    const parts = [];
    if (ownGross !== null) parts.push(`брутто ${formatMass(ownGross)} ${row.gross_mass_unit || 'кг'}`.trim());
    if (ownNet !== null) parts.push(`нетто ${formatMass(ownNet)} ${row.net_mass_unit || 'кг'}`.trim());
    return h('td', { class: 'supply-mass', text: parts.join(' / ') });
  }

  catalogMassSummary() {
    let total = 0, weighed = 0, chosen = 0;
    this.draft.items.forEach((row, index) => {
      if (this.materialOf(row)) chosen++;
      const record = catalogRecordFor(this.card, row, index, this.materialOf(row));
      const base = massNumber(record?.gross_mass) ?? massNumber(record?.net_mass);
      const qty = massNumber(row.quantity);
      if (base !== null && qty !== null) { total += base * qty; weighed++; }
    });
    const parts = [`Позиций: ${this.draft.items.length}`];
    if (chosen) parts.push(`выбрано кодов: ${chosen}`);
    if (weighed) parts.push(`масса по каталогу: ${formatMass(total)} кг`);
    return h('p', { class: 'supply-rows-summary', text: parts.join(' · ') });
  }

  rowCatalogPicks(row, index) {
    if (this.materialOf(row)) return null;
    const candidates = candidateList(catalogSuggestionFor(this.card, row, index)).filter(canChoose).slice(0, 2);
    if (!candidates.length) return null;
    return h('div', { class: 'supply-row-picks' }, ...candidates.map(candidate => {
      const mass = catalogMassLabel(candidate);
      return h('button', { class: 'supply-row-pick', type: 'button',
        title: [candidate.code, candidate.name, mass].filter(Boolean).join(' · '),
        onclick: () => this.pickRowCode(row, candidate) },
      h('span', { class: 'supply-row-pick-code', text: candidate.code }),
      h('span', { class: 'supply-row-pick-name', text: candidate.name }),
      mass ? h('span', { class: 'supply-row-pick-mass', text: mass }) : null);
    }));
  }

  pickRowCode(row, candidate) {
    if (this.busy || this.chatConflict || !canChoose(candidate)) return;
    row.material_id = candidate.code;
    row.material_status = 'confirmed';
    this.catalogChoices.set(row, candidate.code);
    this.markChanged();
    this.render();
  }

  catalogRowStatus(row, index) {
    const selected = this.materialOf(row);
    const suggestion = catalogSuggestionFor(this.card, row, index);
    const state = selected ? 'approved' : suggestion?.status || 'review';
    const labels = {exact:'Точное · не выбрано', remembered:'Из прошлого выбора · не выбрано', approximate:'Нужен выбор', ambiguous:'Нужен выбор', no_match:'Нет совпадения', review:'Не выбрано'};
    if (selected) return h('span', {class:'supply-result-status', dataset:{state}, text:selected});
    return h('button', {type:'button', class:'supply-result-status supply-status-pick', dataset:{state}, text:labels[state] || labels.review,
      title:'Открыть позицию и выбрать код из каталога', 'aria-label':`Открыть позицию ${index + 1} и выбрать код из каталога`,
      onclick: () => { this.rowIndex = index; this.open('items'); }});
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
        this.card = { ...this.card, catalog_configured: true, catalog_matching: null, exchange1c_ready: false };
        this.message += ' Сверьте коды в несохранённом черновике с новым каталогом.';
      } else if (this.card) {
        try { await this.validate(); }
        catch { this.message += ' Статус открытой накладной нужно проверить заново.'; }
      }
    });
  }

  syncCatalogOneC() {
    if (this.status !== 'connected' || !this.api?.syncCatalogOneC) return;
    return this.run(async () => {
      const result = await this.api.syncCatalogOneC();
      this.catalogLoaded = true; this.catalogPending = false;
      this.message = `Каталог загружен из 1С. Позиций: ${result.items}.`;
      if (this.card && this.dirty) {
        this.catalogChoices = new WeakMap();
        this.card = { ...this.card, catalog_configured: true, catalog_matching: null, exchange1c_ready: false };
        this.message += ' Сверьте коды в несохранённом черновике с новым каталогом.';
      } else if (this.card) {
        try { await this.validate(); }
        catch { this.message += ' Статус открытой накладной нужно проверить заново.'; }
      }
    });
  }

  sendOneC() {
    const card = this.card, scope = this.scope;
    if (!card || this.busy || scope !== this.scope || this.dirty || !approved(card) ||
        card.exchange1c_ready !== true || card.one_c?.configured !== true || !this.api?.sendOneC) return;
    return this.run(async () => {
      const { id, revision } = card;
      let result;
      try { result = await this.api.sendOneC(id, revision, scope); }
      catch (error) {
        if (scope !== this.scope || card !== this.card) return;
        try { await this.validate(); } catch { /* validate clears stale approval on failure. */ }
        throw error;
      }
      if (scope !== this.scope || card !== this.card) return;
      if (result?.id) this.setCard(result);
      const exchange = result?.exchange_1c;
      const number = exchange?.document?.number;
      this.message = number ? `Накладная отправлена в 1С, документ № ${number}.`
        : exchange?.status === 'exists' ? 'Накладная уже есть в 1С.' : 'Накладная отправлена в 1С.';
    });
  }

  catalogPane(unavailable) {
    const cannotSearch = unavailable || this.busy || (this.catalogLoaded === false && !this.catalogPending);
    const heading = h('h3', { text: this.catalogPending ? 'Каталог проверяется' : this.catalogLoaded === true ? 'Каталог отдела загружен' : this.catalogLoaded === false ? 'Каталог отдела ещё не загружен' : 'Каталог отдела' });
    const query = h('input', { placeholder: 'Название или код', 'aria-label': 'Поиск по номенклатуре', maxlength: 300, disabled: cannotSearch });
    const results = h('div', { class: 'supply-candidates', role: 'status' });
    return h('div', { class: 'supply-queue' }, h('div', { class: 'supply-surface supply-onboarding' },
      heading,
      text('Выберите файл Excel (.xlsx, до 8 МБ) с кодами и наименованиями. Новый файл заменит каталог для отдела. Если 1С подключена в настройках, каталог можно загрузить прямо из неё.'),
      h('div', { class: 'supply-actions' },
        btn(this.catalogLoaded === true || this.catalogPending ? 'Заменить каталог XLSX' : 'Загрузить каталог XLSX', () => this.importCatalog(), unavailable || this.busy || !this.api?.importCatalog, 'primary'),
        btn('Загрузить каталог из 1С', () => this.syncCatalogOneC(), unavailable || this.busy || !this.api?.syncCatalogOneC, 'outline'))),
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

  candidate(c, action, automaticStatus) {
    const kind = catalogMatchKind(c);
    const tag = kind === 'exact' && automaticStatus === 'ambiguous' ? 'Точный вариант · выберите код' : null;
    const labels = {exact:'Точное совпадение', remembered:'Ранее выбранный код', approximate:'Приблизительный вариант', conflict:'Конфликт кода'};
    const mass = catalogMassLabel(c);
    return h('details', {class:'supply-candidate', open:!!action}, h('summary', {},
      h('span', {text:`${c.code} · ${c.name}`}), h('span', {class:'supply-result-status',dataset:{state:kind},text:tag || labels[kind]})),
      text([c.article && `Артикул ${c.article}`, c.unit && `Ед. ${c.unit}`, mass && `Масса: ${mass}`, c.full_name].filter(Boolean).join(' · ')),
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
    const changed = () => this.markChanged();
    if (which === 'header') {
      form.append(h('div', { class: 'supply-fields' }, Object.entries(HEADERS).map(([key,label]) => this.field(label, this.draft, key, changed))),
        ...this.fieldGroups(HEADER_GROUPS, this.draft, changed));
    } else {
      if (!this.hasCatalog() && !this.catalogPending) form.append(text('Каталог ещё не загружен. Добавьте файл XLSX в «Номенклатуре» или заполните строки вручную.'));
      const bulk = this.bulkCatalogChoices();
      if (bulk) form.append(bulk);
      if (!this.draft.items.length) form.append(text('Пока нет позиций. Нажмите «Добавить позицию» в панели действий.'));
      const i = this.rowIndex;
      if (this.draft.items[i]) form.append(this.item(this.draft.items[i], i, changed));
    }
    return form;
  }

  bulkCatalogChoices() {
    if (this.busy || this.chatConflict || !this.card?.draft || this.card.ocr_error === 'extraction_incomplete') return null;
    const options = () => this.draft.items.flatMap((row, index) => {
      if (row.material_id || row.material_status || uncertainField(this.card, `items[${index}].name`, row.name)) return [];
      const suggestion = catalogSuggestionFor(this.card, row, index);
      if (!['exact','remembered'].includes(suggestion?.status) || suggestion.candidates?.length !== 1) return [];
      const candidate = suggestion.candidates[0];
      if (catalogMatchKind(candidate) !== suggestion.status) return [];
      return [{row, index, candidate, status:suggestion.status}];
    });
    const eligible = options();
    if (eligible.length < 2) return null;
    return h('details', {class:'supply-surface'}, h('summary', {text:`Проверить точные и ранее выбранные коды (${eligible.length})`}),
      text('Сверьте список. Приблизительные и спорные варианты не будут выбраны. Изменения применятся только к черновику.'),
      h('ul', {}, eligible.map(({row,index,candidate,status}) => h('li', {text:
        `${index + 1}. ${row.name} → ${candidate.code} · ${candidate.name} (${status === 'exact' ? 'точное' : 'из прошлого выбора'})`}))),
      btn('Выбрать перечисленные коды', () => {
        if (this.busy || this.chatConflict) return;
        const current = options();
        if (current.length !== eligible.length || current.some((option, i) =>
          option.row !== eligible[i].row || option.candidate !== eligible[i].candidate)) { this.render(); return; }
        for (const {row,candidate} of eligible) {
          row.material_id = candidate.code; row.material_status = 'confirmed'; this.catalogChoices.set(row,candidate.code);
        }
        this.markDirty(); this.render();
      }, false, 'outline'));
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
    const uncertain = showIssues && uncertainField(this.card, path, source[key]);
    const fieldHint = issue && (issueLabels[issue.code] || issue.code);
    const hint = [fieldHint, uncertain && 'Сомнительное значение — сверьте с оригиналом'].filter(Boolean).join(' · ');
    return h('label', { class: 'supply-field', dataset:{state:issue ? issue.severity : uncertain ? 'uncertain' : ''} }, h('span', { text: label }), input,
      hint && h('small', { class:'supply-field-hint', text:hint }));
  }

  item(row, i, changed) {
    const holder = h('section', { class: 'supply-item' }, h('div', { class: 'supply-item-head' },
      h('h3', { text: `Позиция ${i + 1}` }),
      h('div', { class: 'supply-item-tools' }, this.question('items', i),
        btn('Удалить', () => { this.draft.items.splice(i, 1); this.rowIndex = Math.max(0, Math.min(i, this.draft.items.length - 1)); changed(); this.render(); }, this.busy, 'outline'))));
    const match = h('p', {class:'supply-selection',dataset:{state:''}});
    const setMatch = () => {
      const code = this.materialOf(row);
      if (match.dataset) match.dataset.state = code ? 'approved' : 'review';
      match.textContent = code ? `Выбран код ${code}` : row.material_id || row.material_status === 'needs_confirmation'
        ? 'Код каталога не подтверждён. Выберите совпадение вручную.' : 'Код каталога не выбран.';
    };
    setMatch();
    const results = h('div', { role: 'status', class: 'supply-candidates' });
    const query = h('input', { maxlength: 300, 'aria-label': `Запрос каталога для позиции ${i + 1}`, oninput: () => { generation++; results.replaceChildren(); } });
    query.value = catalogQuery(row);
    let generation = 0;
    const stale = Boolean(row.material_id || row.material_status) && !this.materialOf(row);
    const choose = c => () => {
      row.material_id = c.code; row.material_status = 'confirmed'; this.catalogChoices.set(row, c.code); changed(); this.render();
    };
    const showCandidates = (candidates, status) => {
      const labels = {exact:'Точное совпадение. Сверьте предложенный код перед выбором.',
        remembered:'Этот код выбирали раньше. Для новой строки он ещё не выбран — сверьте характеристики.',
        approximate:'Точного совпадения нет. Сверьте характеристики и выберите подходящий код вручную.',
        ambiguous:'Несколько точных вариантов или конфликт кода. Сверьте и выберите подходящую позицию.',
        no_match:'Подходящих позиций не найдено.'};
      results.replaceChildren(text(labels[status]), ...candidates.map(c => this.candidate(c, choose(c), status)));
    };
    holder.append(match);
    const clearSelection = () => btn(stale ? 'Очистить устаревший выбор' : 'Снять совпадение', () => {
      clearMatch(row); this.catalogChoices.delete(row); changed(); this.render();
    }, !row.material_id && !row.material_status, 'outline');
    if (this.hasCatalog() || this.catalogPending || this.card?.catalog_matching?.status === 'ready') {
      const find = async () => {
        if (!query.value.trim()) { results.replaceChildren(text('Введите запрос для поиска.')); return; }
        const current = ++generation, scope = this.scope;
        results.replaceChildren(text(this.catalogPending ? 'Каталог проверяется. Поиск продолжится после проверки…' : 'Поиск…'));
        try {
          const candidates = candidateList(await this.api.catalog(query.value));
          if (scope !== this.scope || current !== generation || !results.isConnected) return;
          const exact = candidates.filter(c => catalogMatchKind(c) === 'exact').length;
          showCandidates(candidates, !candidates.length ? 'no_match' : exact > 1 ? 'ambiguous' : exact ? 'exact' : 'approximate');
        } catch (error) { if (current === generation && results.isConnected) results.replaceChildren(text(error.message || 'Поиск не выполнен.')); }
      };
      const automatic = catalogSuggestionFor(this.card, row, i);
      if (!this.materialOf(row) && automatic) showCandidates(candidateList(automatic), automatic.status);
      else if (!this.materialOf(row) && this.card?.catalog_matching?.status === 'unavailable')
        results.replaceChildren(text('Не удалось сверить строку автоматически. Попробуйте поиск в каталоге.'));
      holder.append(h('div', {class:'supply-match-workspace'}, h('h4',{text:'Сопоставление с каталогом'}),
        h('div', {class:'supply-actions'}, query, btn('Найти в каталоге', find, this.busy, 'outline'), clearSelection()), results));
    }
    holder.append(h('div', {class:'supply-fields'}, Object.entries(ITEMS).map(([key,label]) => this.field(label, row, key, () => {
      if (['name','code','unit'].includes(key)) {
        clearMatch(row); this.catalogChoices.delete(row); setMatch(); generation++; results.replaceChildren(); query.value = catalogQuery(row);
      }
      changed();
    }))));
    holder.append(...this.fieldGroups(ITEM_GROUPS, row, changed));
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
    !this.dirty && approved(this.card) && text('Сохранённая версия подтверждена.'),
    !this.dirty && approved(this.card) && this.exportAction());
  }

  exportFormats() {
    return {csv: 'CSV', xlsx: 'Excel (.xlsx)', exchange1c: 'Пакет для 1С'};
  }

  exportPreferenceKey(scope = this.scope) {
    return scope ? `sysai:supply:export-format:v1:${scope}` : null;
  }

  exportFormat() {
    const key = this.exportPreferenceKey();
    if (!key) return null;
    const session = this.exportSelections?.get(key);
    if (session) return session;
    try {
      const saved = window.localStorage.getItem(key);
      if (Object.hasOwn(this.exportFormats(), saved)) return saved;
    } catch { /* No persistent preference is available. */ }
    return null;
  }

  chooseExportFormat(format, scope = this.scope) {
    const key = this.exportPreferenceKey(scope);
    if (!key || scope !== this.scope || this.busy || !Object.hasOwn(this.exportFormats(), format)) return;
    this.exportSelections ??= new Map();
    this.exportSelections.set(key, format);
    try {
      window.localStorage.setItem(key, format);
      this.message = '';
    } catch {
      this.message = 'Не удалось сохранить формат на устройстве. Выбор действует до закрытия приложения.';
    }
    this.render();
  }

  canDownloadExport(card, format) {
    return Object.hasOwn(this.exportFormats(), format) && !this.dirty && approved(card) &&
      !this.pending(card.id) && (format !== 'exchange1c' || card.exchange1c_ready === true);
  }

  exportFormatPicker(scope, format, focusKey) {
    return h('label', {}, h('span', {text: format ? 'Формат экспорта' : 'Выберите формат экспорта'}),
      h('select', {disabled: this.busy, dataset:focusKey ? {focusKey} : undefined,
        onchange: e => this.chooseExportFormat(e.target.value, scope)},
        h('option', {value: '', selected: !format, disabled: true, text: 'Выберите формат'}),
        Object.entries(this.exportFormats()).map(([value, name]) => h('option', {value, selected: value === format, text: name}))));
  }

  batchExportPlan(invoices) {
    const ready = [], skipped = [], labels = new Map();
    for (const invoice of invoices) {
      const id = invoice?.id;
      if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id) || labels.has(id)) continue;
      const label = typeof invoice.number === 'string' && invoice.number.trim() ? `№ ${invoice.number}` : `Документ ${id.slice(0, 8)}`;
      labels.set(id, label);
      const reason = this.dirty && this.card?.id === id ? 'unsaved' : this.pending(id) ? 'recognizing' :
        invoice.review_status !== 'approved' ? 'needs_review' : null;
      if (reason) skipped.push({id, reason});
      else ready.push(id);
    }
    return {ready, skipped, labels};
  }

  batchExportControls(invoices = []) {
    if (!Array.isArray(invoices) || !this.scope || typeof this.api?.exportBatch !== 'function' || this.queue === 'catalog') return null;
    const scope = this.scope, queue = this.queue, format = this.exportFormat();
    const {ready, skipped} = this.batchExportPlan(invoices);
    const result = this.batchExportResult?.scope === scope && this.batchExportResult?.queue === queue ? this.batchExportResult : null;
    if (!invoices.length && !result) return null;
    const reasonLabels = {unsaved:'Есть несохранённые исправления', recognizing:'Распознавание не завершено',
      needs_review:'Нужно сверить и подтвердить сохранённую версию', not_available:'Документ больше недоступен',
      exchange_requirements:'Проверьте и подтвердите коды каталога по каждой позиции',
      excel_unsupported:'Поля не помещаются в Excel. Проверьте карточку или используйте CSV'};
    const exportButton = btn(format ? `Экспорт ZIP: ${this.exportFormats()[format]}` : 'Экспорт ZIP',
      () => this.downloadBatchExport(invoices, scope, queue, format),
      this.busy || !format || !ready.length || ready.length > 48, 'primary');
    exportButton.dataset.focusKey = 'supply-batch-export';
    return h('section', {class:'supply-export-controls supply-export-batch', 'aria-label':'Выгрузка показанных накладных'},
      h('h3', {text:'Экспорт накладных списком'}),
      invoices.length > 0 && text(`Подтверждено в этом списке: ${ready.length}. Не готово: ${skipped.length}. Один ZIP, отдельный файл на каждую накладную.`),
      ready.length > 48 && text('За один раз можно выгрузить до 48 накладных. Сузьте список или выгрузите документы по одному.'),
      invoices.length > 0 && h('div', {class:'supply-export-formats'}, this.exportFormatPicker(scope, format, 'supply-batch-export-format'), exportButton),
      format === 'exchange1c' && h('small', {text:'В архив попадут только документы с подтверждёнными кодами каталога. Пакеты JSON требуют настроенной внешней обработки. Данные в 1С не отправляются.'}),
      result?.skipped.length > 0 && h('div', {class:'supply-export-skipped'},
        h('strong', {text:'Не вошли в последний экспорт:'}), h('ul', {}, result.skipped.map(({id, reason}) =>
          h('li', {text:`${result.labels.get(id)} — ${reasonLabels[reason] || 'Проверьте карточку'}`})))));
  }

  downloadBatchExport(invoices, scope = this.scope, queue = this.queue, format = this.exportFormat()) {
    if (this.busy || !scope || scope !== this.scope || queue !== this.queue || format !== this.exportFormat() ||
        !Object.hasOwn(this.exportFormats(), format) || typeof this.api?.exportBatch !== 'function') return;
    // Re-read current card/queue statuses for the displayed IDs only. Never run implicit approval.
    const latestById = new Map(this.invoices.map(invoice => [invoice.id, invoice]));
    const {ready, skipped, labels} = this.batchExportPlan(invoices.map(invoice => latestById.get(invoice.id) ||
      {...invoice, review_status:'needs_review'}));
    if (!ready.length || ready.length > 48) return;
    return this.run(async () => {
      this.batchExportResult = null;
      const response = await this.api.exportBatch(ready, format, scope);
      if (scope !== this.scope) return;
      const allSkipped = [...skipped, ...response.skipped];
      const count = response.exported.length;
      if (count) {
        if (this.dirty && response.exported.some(({id}) => id === this.card?.id)) {
          throw new Error('Во время выгрузки появились несохранённые правки. Сохраните и подтвердите их, затем повторите экспорт.');
        }
        this.downloadExportFile(response, `invoices-${format}.zip`);
        for (const {id, revision} of response.exported) this.exported.set(id, revision);
      }
      this.batchExportResult = {scope, queue, labels, skipped:allSkipped};
      this.message = count ? `Архив передан в загрузки. Документов: ${count}. Пропущено: ${allSkipped.length}.` :
        `Ни одна накладная не готова к экспорту в выбранном формате. Пропущено: ${allSkipped.length}.`;
      if (count && format === 'exchange1c') this.message += ' Данные в 1С не передавались.';
    });
  }

  downloadExportFile({base64, mime}, filename) {
    const bytes = Uint8Array.from(atob(base64), c => c.charCodeAt(0));
    const url = URL.createObjectURL(new Blob([bytes], {type:mime}));
    const a = h('a', {href:url, download:filename});
    try { document.body.append(a); a.click(); }
    finally { a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000); }
  }

  exportControls() {
    const card = this.card, scope = this.scope;
    const format = this.exportFormat();
    const formats = this.exportFormats();
    const exchangeHelp = 'Пакет JSON для настроенной внешней обработки или прямая отправка в 1С, если она подключена в настройках.';
    const oneC = card?.one_c || {};
    const sent = card?.exchange_1c;
    const sentNote = sent ? (sent.status === 'failed'
      ? `Прошлая отправка в 1С не удалась: ${sent.message || sent.code || 'ошибка'}.`
      : `Отправлено в 1С${sent.document?.number ? `, документ № ${sent.document.number}` : ''}.`) : '';
    const oneCReason = oneC.configured !== true ? 'Чтобы отправлять накладные в 1С, укажите адрес и токен в настройках.' : '';
    const reason = this.dirty ? 'Сохраните исправления и подтвердите новую версию.' :
      this.pending(card?.id) ? 'Дождитесь завершения распознавания.' :
      !approved(card) ? 'Сверьте сохранённую версию с оригиналом и подтвердите её перед экспортом.' :
      format === 'exchange1c' && card.exchange1c_ready !== true ? (card.exchange1c_ready === false ?
        'Для пакета 1С подтвердите код каталога по каждой позиции и подтвердите исправленную версию.' :
        'Сервис не подтвердил готовность пакета для 1С.') : '';
    return h('div', {class: 'supply-export-controls'},
      reason && text(reason),
      sentNote && text(sentNote),
      oneCReason && text(oneCReason),
      btn(sent && sent.status !== 'failed' ? 'Отправить в 1С повторно' : 'Отправить в 1С', () => this.sendOneC(),
        this.busy || !card || this.dirty || scope !== this.scope || !approved(card) ||
        card.exchange1c_ready !== true || oneC.configured !== true || !this.api?.sendOneC, 'primary'),
      format && btn(`Экспорт: ${formats[format]}`, () => this.downloadExport(format, card, scope),
        this.busy || !this.canDownloadExport(card, format), 'primary'),
      h('div', {class: 'supply-export-formats'}, scope ? this.exportFormatPicker(scope, format) :
        Object.entries(formats).map(([value, name]) => btn(`Экспорт: ${name}`, () => this.downloadExport(value, card, scope),
          this.busy || !this.canDownloadExport(card, value)))),
      !scope && text('Для сохранения формата синхронизируйте агент с аккаунтом отдела.'),
      h('small', {text: exchangeHelp}));
  }

  exportAction(card = this.card, scope = this.scope) {
    const format = this.exportFormat();
    if (!format) return btn('Выбрать формат экспорта', () => this.open('export'), this.busy, 'primary');
    if (!this.canDownloadExport(card, format)) return btn('Условия экспорта', () => this.open('export'), this.busy, 'primary');
    return btn(`Экспорт: ${this.exportFormats()[format]}`, () => this.downloadExport(format, card, scope), this.busy, 'primary');
  }

  downloadExport(format, card = this.card, scope = this.scope) {
    if (this.busy || scope !== this.scope || card !== this.card || !this.canDownloadExport(card, format)) return;
    return this.run(async () => {
      const { id, revision } = card;
      let out;
      try { out = await this.api.export(id, revision, format, scope ?? undefined); }
      catch (error) {
        // Refresh current approval on rejection, but never retry or switch formats automatically.
        if (scope !== this.scope || card !== this.card) return;
        try { await this.validate(); } catch { /* validate clears stale approval on failure. */ }
        throw error;
      }
      if (scope !== this.scope || card !== this.card || !this.canDownloadExport(card, format)) return;
      const filename = format === 'exchange1c' ? `invoice-${id}-r${revision}-exchange1c.json` : `invoice-${id}-generic.${format}`;
      this.downloadExportFile(out, filename);
      this.exported.set(id, revision);
      this.message = format === 'exchange1c' ? 'Пакет передан в загрузки. Данные в 1С не передавались.' : 'Файл передан в загрузки.';
    });
  }
}
