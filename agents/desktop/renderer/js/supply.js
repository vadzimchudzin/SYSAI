import { h, icon } from './dom.js';
import { STAGES, CARDS, HEADERS, ITEMS, QUEUES, queueInvoices, approved, candidateList, canChoose, checkedSavedCard, catalogQuery, clearMatch, questionContext, selectedMaterial, validatedMaterial, stageStates } from './supply-model.mjs';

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
    this.warnUnsaved = (event) => { event.preventDefault(); event.returnValue = ''; };
    this.render();
  }

  screen(view) {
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

  setQueue(key) { this.queue = Object.hasOwn(QUEUES, key) ? key : 'all'; this.render(); }

  start() { if (this.status === 'unknown' && !this.busy) this.refresh(); }

  async run(fn) {
    if (this.busy) return;
    this.busy = true; this.message = ''; this.render();
    try { await fn(); }
    catch (error) { this.message = error?.message || 'Операцию не удалось выполнить.'; }
    finally { this.busy = false; this.render(); }
  }

  refresh() {
    return this.run(async () => {
      try {
        const service = await this.api?.status();
        if (!service?.configured) { this.status = 'unconfigured'; return; }
        if (this.api.readiness) {
          const ready = await this.api.readiness();
          if (ready?.available !== true) throw new Error('Обработчик накладных пока не готов.');
          this.catalogLoaded = ready.catalog_loaded;
        }
        await this.list(); this.status = 'connected';
      }
      catch (error) { this.status = 'failed'; throw error; }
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

  updateSavedStatus(card) {
    this.card = card;
    if (card.review_status !== 'approved' || (this.exported.has(card.id) && this.exported.get(card.id) !== card.revision)) this.exported.delete(card.id);
    const i = this.invoices.findIndex(item => item.id === card.id);
    const summary = { id: card.id, number: card.draft?.number, review_status: card.review_status };
    if (i < 0) this.invoices.push(summary);
    else this.invoices[i] = summary;
    this.validation = card.validation ? { ...card.validation, revision: card.revision } : null;
    if (!this.dirty) this.syncMaterialChoices();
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

  async fetchPhoto() {
    this.photoState = 'loading'; this.render();
    try { this.photo = await this.api.original(this.card.id); this.photoState = 'ready'; }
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
    if (!id || !this.mayReplace()) { this.render(); return; }
    return this.run(async () => {
      this.setCard(await this.api.card(id)); this.photo = null;
      // The current section may still be visible when returning to the canvas.
      this.selected = 'overview'; this.editSection = 'header'; this.openCanvas('supplyCard'); await this.fetchPhoto();
    });
  }

  upload(file) {
    if (!file || !this.mayReplace()) return;
    return this.run(async () => {
      if (!imageTypes.includes(file.type) || file.size > maxPhoto || !file.size) throw new Error('Выберите JPEG или PNG до 8 МБ.');
      this.setCard(await this.api.upload(file.type, new Uint8Array(await file.arrayBuffer())));
      this.photo = null;
      this.selected = this.card.ocr_enabled ? 'recognition' : 'overview'; this.editSection = 'header';
      this.openCanvas(this.card.ocr_enabled ? 'supplyCanvas' : 'supplyCard');
      if (!this.card.ocr_enabled) await this.fetchPhoto();
    });
  }

  render() {
    const unavailable = this.status !== 'connected';
    const states = stageStates(this.stageCard(), this.draft, this.validation, this.dirty, row => this.materialOf(row));
    const status = this.status === 'unconfigured' ? 'Подключение накладных пока недоступно. Убедитесь, что агент снабжения установлен и связан с SYS AI.' :
      this.status === 'failed' ? 'Не удалось связаться с обработчиком накладных. Проверьте интернет и повторите проверку.' :
        this.status === 'connected' ? 'Сервис накладных подключён. Адрес и токен вводить не нужно.' : this.busy ? 'Проверяем подключение…' : 'Подключение ещё не проверено.';
    const photoInput = h('input', { hidden: true, type: 'file', accept: imageTypes.join(','), disabled: unavailable || this.busy,
      onchange: (event) => this.upload(event.target.files[0]) });
    const filtered = queueInvoices(this.invoices, this.queue, this.exported);
    const targets = ['original', 'recognition', 'items', 'issues', 'export'];
    this.panel.replaceChildren(h('h2', { text: QUEUES[this.queue] }), h('p', { role: 'status', text: status }),
      btn(unavailable ? 'Проверить подключение' : 'Обновить список', () => this.refresh(), this.busy),
      this.queue === 'catalog' ? this.catalogPane(unavailable) : h('div', { class: 'supply-queue' },
        this.queue === 'all' && h('div', { class: 'supply-upload' }, btn('Загрузить фото', () => photoInput.click(), unavailable || this.busy, 'primary'),
          h('small', { text: 'JPEG / PNG до 8 МБ' }), photoInput),
        this.queue === 'exported' && text('Показаны выгрузки, выполненные в этом окне. История на сервере пока не ведётся.'),
        this.queue === 'all' && !filtered.length && !unavailable && h('div', { class: 'supply-surface supply-onboarding' },
          h('h3', { text: 'Добавьте первую накладную' }),
          text('Загрузите фото, распознайте данные или заполните карточку вручную. После сверки и подтверждения сохранённой версии можно скачать файл.'),
          this.catalogLoaded !== true && text('Если каталог отдела ещё не загружен, добавьте книгу Excel в разделе «Номенклатура».'),
          btn('Открыть номенклатуру', () => { this.setQueue('catalog'); this.back(); }, false, 'outline')),
        filtered.length ? h('ul', {}, filtered.map(i => h('li', {}, btn(i.number ? `Накладная № ${i.number}` : `Накладная · ${String(i.id).slice(0, 8)}`,
          () => this.selectInvoice(i.id), unavailable || this.busy)))) : text('В этом списке нет накладных.')),
      this.messageNode());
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
    return h('div', { class: 'supply-original supply-surface' }, h('div', { class: 'supply-preview-title' }, icon('image', 'sm'), h('h3', { text: 'Фото накладной' })),
      this.photo ? h('div', { class: 'supply-preview' }, h('img', { class: 'supply-photo', alt: 'Оригинал накладной', src: `data:${this.photo.mime};base64,${this.photo.base64}` })) :
        h('div', { class: 'supply-preview supply-preview-empty', role: 'status' }, icon('fileText'), text(placeholder)),
      !this.photo && this.card && this.photoState !== 'loading' && btn(this.photoState === 'error' ? 'Повторить загрузку' : 'Показать оригинал', () => this.loadPhoto(), this.busy, 'outline'),
      !compact && this.card && this.question('original'));
  }

  issueSummary() {
    const issues = this.validation?.issues;
    if (!issues || this.dirty) return this.dirty ? 'Есть несохранённые правки' : 'Ещё не проверено';
    const errors = issues.filter(issue => issue.severity === 'error').length;
    return `Ошибки: ${errors} · Предупреждения: ${issues.length - errors}`;
  }

  documentCard() {
    const active = this.editSection || 'header';
    return h('div', { class: 'supply-review-layout' }, this.original(true), h('div', { class: 'supply-data supply-surface' },
      h('div', { class: 'supply-cards', role: 'group', 'aria-label': 'Разделы карточки' },
        ...[['header','Реквизиты'],['items','Позиции'],['issues','Замечания']].map(([key,label]) => h('button', { class: 'supply-segment',
          type:'button', text:label, 'aria-pressed': String(key === active), onclick: () => this.open(key) }))),
      h('p', { class: 'supply-issues-count', text: this.issueSummary() }),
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
    return h('label', { class: 'supply-field' }, h('span', { text: label }), input);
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
    const external = doc.ocr_mode === 'openrouter';
    return h('div', {}, text(stageStates(doc, this.draft, this.validation, this.dirty, row => this.materialOf(row))[1]),
      this.dirty && text('Сохраните изменения перед распознаванием.'),
      btn(external ? 'Распознать через OpenRouter' : 'Распознать локально', () => {
        if (external && !window.confirm('Отправить фото этой накладной в OpenRouter на распознавание?')) return;
        this.run(async () => this.setCard(await this.api.recognize(doc.id, external)));
      }, this.busy || this.dirty || !doc.ocr_enabled || !['ready','failed'].includes(doc.ocr_status)),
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
    const validation = this.validation;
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
