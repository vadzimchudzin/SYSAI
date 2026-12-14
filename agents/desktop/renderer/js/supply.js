import { h, icon } from './dom.js';
import { STAGES, CARDS, HEADERS, ITEMS, QUEUES, queueInvoices, approved, candidateList, canChoose, checkedSavedCard, catalogQuery, clearMatch, questionContext, selectedMaterial, validatedMaterial, stageStates, pendingInitialRecognition, uncertainField } from './supply-model.mjs';

const text = (value) => h('p', { text: value });
const btn = (label, click, disabled = false, kind = '') => h('button', { class: `btn ${kind}`, type: 'button', text: label, onclick: click, disabled });
const localCopy = (draft) => structuredClone(draft || { items: [] });
const suggestionCopy = (draft) => {
  const copy = localCopy(draft);
  // OCR output is never a human catalog choice, even if a provider returns a status.
  for (const row of copy.items) clearMatch(row);
  return copy;
};
const imageTypes = ['image/jpeg', 'image/png'];
const maxPhoto = 8 * 1024 * 1024;
const maxGroupedPhotos = 5;
const maxGroupedBytes = 24 * 1024 * 1024;
const scopeChanged = 'Подключение или доступ к снабжению изменились.';
const retryableJob = job => ['failed','consent','retryReady'].includes(job.state);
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
const recognitionFailure = code => code === 'openrouter_failed' ? 'OpenRouter не смог обработать фото.' :
  code === 'local_failed' ? 'Локальное распознавание не удалось.' : 'Не удалось распознать фото.';
const issueLabels = {missing:'не заполнено',unreadable:'неразборчиво',invalid_text:'ожидается текст',invalid_number:'неверное число',invalid_date:'неверная дата',invalid_currency_format:'ожидается трёхбуквенный код валюты',vat_rate_out_of_range:'ставка вне диапазона 0–100',line_subtotal_mismatch:'не совпадает с количеством × ценой',line_vat_mismatch:'не совпадает с рассчитанным НДС',line_total_mismatch:'не совпадает с суммой и НДС строки',invoice_total_mismatch:'не совпадает с суммой и НДС накладной',line_sum_mismatch:'не совпадает с итогом позиций',unmatched:'код каталога ещё не выбран'};
function issuePath(path) {
  const match = /^items\[(\d+)\](?:\.(\w+))?$/.exec(path);
  if (match) return `Позиция ${Number(match[1]) + 1}${match[2] ? ` · ${ITEMS[match[2]] || match[2]}` : ''}`;
  return HEADERS[path] || (path === 'items' ? 'Позиции' : path);
}

export class SupplyView {
  constructor({ api, openCanvas, ask }) {
    this.api = api; this.openCanvas = openCanvas; this.ask = ask;
    this.panel = h('section', { class: 'supply-flow', 'aria-label': 'Этапы снабжения' });
    this.canvas = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Холст снабжения' });
    this.originalPane = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Оригинал накладной' });
    this.cardPane = h('section', { class: 'pane-section supply-flow', 'aria-label': 'Карточка документа' });
    this.queue = 'all'; this.exported = new Map(); this.rowIndex = 0;
    this.invoices = []; this.selected = 'overview'; this.message = ''; this.status = 'unknown';
    this.busy = false; this.dirty = false;
    this.batch = []; this.batchRunning = false; this.combine = false; this.scope = null; this.navigation = 0;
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
          this.dirty = false; this.invoices = []; this.exported.clear(); this.catalogLoaded = null;
        }
        if (!service?.configured) { this.status = 'unconfigured'; return; }
        if (this.api.readiness) {
          if (ready?.available !== true) throw new Error('Обработчик накладных пока не готов.');
          this.catalogLoaded = ready.catalog_loaded;
          this.ocrReadiness = ocrUnavailable(ready);
        }
        await this.list(); this.status = 'connected';
      }
      catch (error) { this.status = 'failed'; throw error; }
      if (this.card) {
        const latest = await this.api.card(this.card.id);
        if (latest?.id !== this.card.id) throw new Error('Не удалось обновить карточку.');
        if (!this.dirty) this.setCard(latest);
        else this.syncJobRecognition(latest);
      }
    });
  }

  async list() { this.invoices = (await this.api.list()).invoices; }

  hasCatalog() { return this.catalogLoaded ?? this.card?.catalog_configured ?? false; }

  stageCard() { return this.card && { ...this.card, catalog_configured: this.hasCatalog() }; }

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
    const states = stageStates(this.stageCard(), this.draft, this.validation, this.dirty, row => this.materialOf(row));
    this.canvas.querySelectorAll('[data-stage]').forEach((node, i) => { node.textContent = states[i]; });
    const table = this.cardPane.querySelector('.supply-table-wrap');
    if (table) table.replaceWith(this.rowTable());
    for (const view of [this.canvas, this.cardPane]) {
      const info = view.querySelector('.supply-revision');
      if (info) info.textContent = this.revisionText();
      const badge = view.querySelector('.supply-issues-count');
      if (badge) badge.textContent = this.issueSummary();
    }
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
    return this.batch.some(job => job.id === id && ['queued','recognizing'].includes(job.state));
  }

  async upload(files) {
    const photos = Array.from(files || []);
    if (!photos.length || this.batchRunning || this.status !== 'connected') return;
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
            update(job, 'failed', `${recognitionFailure(result.ocr_error)} ${recognitionRetry}`);
            continue;
          }
          this.rememberInvoice(result);
          if (this.card?.id === job.id && !this.dirty) this.setCard(result);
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
    const photoInput = h('input', { hidden: true, type: 'file', multiple: true, accept: imageTypes.join(','), disabled: unavailable || this.batchRunning,
      onchange: (event) => this.upload(event.target.files) });
    const filtered = queueInvoices(this.invoices, this.queue, this.exported);
    this.panel.replaceChildren(h('h2', { text: QUEUES[this.queue] }), h('p', { role: 'status', text: status }),
      !unavailable && this.ocrReadiness && text(this.ocrReadiness),
      btn(unavailable ? 'Проверить подключение' : 'Обновить список', () => this.refresh(), this.busy || this.batchRunning),
      this.queue === 'catalog' ? this.catalogPane(unavailable) : h('div', { class: 'supply-queue' },
        this.queue === 'all' && h('div', { class: 'supply-upload' }, btn('Загрузить фото', () => photoInput.click(), unavailable || this.batchRunning, 'primary'),
          h('label', {}, h('input', {type:'checkbox', checked:this.combine, disabled:unavailable || this.batchRunning,
            onchange:event => { this.combine = event.target.checked; }}), 'Объединить выбранные фото в один документ'),
          h('small', { text: 'JPEG / PNG до 8 МБ. По умолчанию одно фото — одна накладная.' }), photoInput),
        this.queue === 'all' && this.batchRows(),
        this.queue === 'exported' && text('Показаны выгрузки, выполненные в этом окне. История на сервере пока не ведётся.'),
        this.queue === 'all' && !filtered.length && !unavailable && h('div', { class: 'supply-surface supply-onboarding' },
          h('h3', { text: 'Добавьте первую накладную' }),
          text(this.ocrReadiness ? 'Можно загрузить фото и сохранить оригинал в карточке.' :
            'Загрузите фото: распознавание начнётся автоматически. После сверки и подтверждения сохранённой версии можно скачать файл.'),
          this.catalogLoaded !== true && text('Если каталог отдела ещё не загружен, добавьте книгу Excel в разделе «Номенклатура».'),
          btn('Открыть номенклатуру', () => { this.setQueue('catalog'); this.back(); }, false, 'outline')),
        filtered.length ? h('ul', {}, filtered.map(i => h('li', {}, btn(i.number ? `Накладная № ${i.number}` : `Накладная · ${String(i.id).slice(0, 8)}`,
          () => this.selectInvoice(i.id), unavailable || this.busy || this.pending(i.id))))) : text('В этом списке нет накладных.')),
      this.messageNode());
    return status;
  }

  render() {
    const status = this.renderPanel();
    const unavailable = this.status !== 'connected';
    const states = stageStates(this.stageCard(), this.draft, this.validation, this.dirty, row => this.materialOf(row));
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
    const unavailable = ocrUnavailable(this.card);
    return h('div', { class: 'supply-review-layout' }, this.original(true), h('div', { class: 'supply-data supply-surface' },
      h('div', { class: 'supply-cards', role: 'group', 'aria-label': 'Разделы карточки' },
        ...[['header','Реквизиты'],['items','Позиции'],['issues','Замечания']].map(([key,label]) => h('button', { class: 'supply-segment',
          type:'button', text:label, 'aria-pressed': String(key === active), onclick: () => this.open(key) }))),
      h('p', { class: 'supply-issues-count', text: this.issueSummary() }),
      unavailable && text(unavailable),
      this.card.review_status !== 'approved' && this.card.ocr_status === 'draft_ready' && text('Поля заполнены распознаванием. Сверьте значения со всеми страницами оригинала.'),
      (this.card.ocr_warnings || []).map(text),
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
      this.catalogLoaded = true;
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
    const query = h('input', { placeholder: 'Название или код', 'aria-label': 'Поиск по номенклатуре', maxlength: 300, disabled: unavailable || this.busy || this.catalogLoaded === false });
    const results = h('div', { class: 'supply-candidates', role: 'status' });
    return h('div', { class: 'supply-queue' }, h('div', { class: 'supply-surface supply-onboarding' },
      h('h3', { text: this.catalogLoaded === true ? 'Каталог отдела загружен' : this.catalogLoaded === false ? 'Каталог отдела ещё не загружен' : 'Каталог отдела' }),
      text('Выберите файл Excel (.xlsx, до 8 МБ) с кодами и наименованиями. Новый файл заменит каталог для отдела.'),
      btn(this.catalogLoaded === true ? 'Заменить каталог XLSX' : 'Загрузить каталог XLSX', () => this.importCatalog(), unavailable || this.busy || !this.api?.importCatalog, 'primary')),
      query,
      btn('Найти', async () => {
        if (!query.value.trim()) { results.replaceChildren(text('Введите запрос.')); return; }
        results.replaceChildren(text('Поиск…'));
        try { const list = candidateList(await this.api.catalog(query.value));
          results.replaceChildren(...(list.length ? list.map(c => this.candidate(c)) : [text('Совпадений нет.')]));
        } catch (error) { results.replaceChildren(text(error.message)); }
      }, unavailable || this.busy || this.catalogLoaded === false), results);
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
      form.append(h('div', { class: 'supply-fields' }, Object.entries(HEADERS).map(([key,label]) => this.field(label, this.draft, key, changed))));
    } else {
      if (!this.hasCatalog()) form.append(text('Каталог ещё не загружен. Добавьте файл XLSX в «Номенклатуре» или заполните строки вручную.'));
      if (!this.draft.items.length) form.append(text('Пока нет позиций.'));
      const i = this.rowIndex;
      if (this.draft.items[i]) form.append(this.item(this.draft.items[i], i, changed));
      form.append(btn('Добавить позицию', () => { this.draft.items.push({}); this.rowIndex = this.draft.items.length - 1; changed(); this.render(); }, this.draft.items.length >= 100));
    }
    form.append(actions);
    return form;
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
    const stale = Boolean(row.material_id || row.material_status) && !this.materialOf(row);
    holder.append(match, btn(stale ? 'Очистить устаревший выбор' : 'Снять совпадение', () => {
      clearMatch(row); this.catalogChoices.delete(row); changed(); this.render();
    }, !row.material_id && !row.material_status),
      btn('Удалить позицию', () => { this.draft.items.splice(i, 1); this.rowIndex = Math.max(0, Math.min(i, this.draft.items.length - 1)); changed(); this.render(); }));
    if (this.hasCatalog()) holder.append(query, btn('Найти в каталоге', async () => {
      if (!query.value.trim()) { results.replaceChildren(text('Введите запрос для поиска.')); return; }
      const current = ++generation;
      results.replaceChildren(text('Поиск…'));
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
    return h('div', {}, text(stageStates(doc, this.draft, this.validation, this.dirty, row => this.materialOf(row))[1]),
      this.dirty && text('Сохраните изменения перед распознаванием.'),
      unavailable && text(unavailable),
      job?.detail && job.state !== 'unavailable' && text(job.detail),
      retry && btn('Повторить распознавание', () => {
        if (job) return this.processBatch([job]);
        const recovery = {id:doc.id, names:[doc.draft?.number || doc.id], mode:doc.ocr_mode,
          enabled:doc.ocr_enabled, scope:this.scope, state:'queued'};
        this.batch.push(recovery);
        return this.processBatch([recovery]);
      }, this.busy || this.batchRunning || this.dirty || !(job ? job.enabled : doc.ocr_enabled)),
      doc.ocr_text && h('pre', { text: doc.ocr_text }),
      (doc.ocr_warnings || []).map(text),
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
