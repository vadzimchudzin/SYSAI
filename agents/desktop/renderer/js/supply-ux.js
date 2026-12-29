// Карточка накладной: полоса «что дальше» с одной главной кнопкой и настройка видимых полей.
// Дополняет экран накладных (supply.js), не переписывая его, так же как supply-1c.js. Подключается после supply-1c*.js.
import { SupplyView } from './supply.js';
import { h } from './dom.js';
import { HEADERS, ITEMS, HEADER_GROUPS, ITEM_GROUPS, approved, pendingInitialRecognition } from './supply-model.mjs';
import { STEPS, nextStep, parseFieldSettings, emptyFieldSettings, fieldHidden } from './supply-ux-model.mjs';

const P = SupplyView.prototype;
const KEY = 'sysai.supply.fields';
const COLUMNS = { 2: ['quantity'], 3: ['unit'], 4: ['gross_mass', 'net_mass'], 5: ['total'] };

P.fieldSettings = function () {
  if (!this.fieldPrefs) {
    try { this.fieldPrefs = parseFieldSettings(window.localStorage.getItem(KEY)); }
    catch { this.fieldPrefs = emptyFieldSettings(); }
  }
  return this.fieldPrefs;
};

P.saveFieldSettings = function (patch) {
  this.fieldPrefs = { ...this.fieldSettings(), ...patch };
  try { window.localStorage.setItem(KEY, JSON.stringify(this.fieldPrefs)); } catch { /* держится до закрытия окна */ }
  this.render();
};

const field = P.field;
P.field = function (label, source, key, change) {
  const node = field.call(this, label, source, key, change);
  const scope = source === this.draft ? 'header' : 'items';
  node.hidden = fieldHidden(this.fieldSettings(), scope, key, source[key], !!node.dataset?.state);
  return node;
};

const rowTable = P.rowTable;
P.rowTable = function () {
  const node = rowTable.call(this);
  const hidden = this.fieldSettings().items;
  for (const row of node.querySelectorAll?.('tr') || []) {
    for (const [index, keys] of Object.entries(COLUMNS)) {
      if (row.children[index]) row.children[index].hidden = keys.every(key => hidden.includes(key));
    }
  }
  return node;
};

P.fieldSettingsPanel = function () {
  const settings = this.fieldSettings();
  const check = (text, checked, onchange) => h('label', { class: 'supply-ux-check' },
    h('input', { type: 'checkbox', checked, onchange: event => onchange(event.target.checked) }), h('span', { text }));
  const group = (title, scope, fields) => h('fieldset', {}, h('legend', { text: title }),
    Object.entries(fields).map(([key, label]) => check(label, !settings[scope].includes(key), on =>
      this.saveFieldSettings({ [scope]: on ? settings[scope].filter(k => k !== key) : [...settings[scope], key] }))));
  const count = settings.header.length + settings.items.length;
  return h('details', { class: 'supply-ux-settings', open: !!this.fieldsOpen,
    ontoggle: event => { this.fieldsOpen = event.target.open; } },
  h('summary', { text: count ? `Поля · скрыто ${count}` : 'Поля' }),
  h('p', { text: 'Скрытые поля не удаляются и попадают в выгрузку. Поле с ошибкой показывается всегда.' }),
  check('Показывать только заполненные', settings.onlyFilled, on => this.saveFieldSettings({ onlyFilled: on })),
  group('Шапка', 'header', HEADERS),
  Object.entries(HEADER_GROUPS).map(([title, fields]) => group(title, 'header', fields)),
  group('Позиции', 'items', ITEMS),
  Object.entries(ITEM_GROUPS).map(([title, fields]) => group(title, 'items', fields)),
  h('button', { class: 'btn outline', type: 'button', text: 'Показать все поля', onclick: () => this.saveFieldSettings(emptyFieldSettings()) }));
};

P.stepBar = function () {
  const card = this.card;
  const validation = pendingInitialRecognition(card) ? null : this.validation;
  const step = nextStep({ pending: this.pending(card.id), dirty: this.dirty, approved: !this.dirty && approved(card),
    validated: validation?.revision === card.revision, errors: (validation?.issues || []).filter(i => i.severity === 'error').length });
  const actions = {
    save: () => this.run(async () => {
      this.setCard(await this.api.save(card.id, card.revision, this.draft));
      this.message = 'Черновик сохранён.';
    }),
    validate: () => this.run(() => this.validate()),
    issues: () => this.open('issues'),
    approve: () => {
      if (!window.confirm('Подтверждаете, что сверили накладную с фото?')) return;
      this.run(async () => this.setCard(await this.api.approve(card.id, card.revision, true)));
    },
    export: () => this.open('export'),
  };
  let button = step.action && h('button', { class: 'btn primary', type: 'button', text: step.label, disabled: this.busy, onclick: actions[step.action] });
  let hint = step.hint;
  if (step.action === 'export') {
    // подключённая 1С — главная кнопка сразу ведёт в неё
    if (this.oneCReady?.()) button = this.oneCButton();
    else if (this.localOneCBlocker && !this.localOneCBlocker()) button = this.localOneCButton();
    else { button.textContent = 'Выгрузить файл'; hint = 'Накладная подтверждена. 1С не подключена.'; }
  }
  return h('div', { class: 'supply-ux-next' },
    h('ol', { 'aria-label': 'Этапы накладной' }, STEPS.map((name, i) => h('li', {
      dataset: { state: i < step.index ? 'done' : i === step.index ? 'now' : 'todo' }, 'aria-current': i === step.index ? 'step' : undefined, text: name }))),
    h('div', { class: 'supply-ux-action' }, h('p', { role: 'status', text: hint }), button));
};

const documentCard = P.documentCard;
P.documentCard = function () {
  const node = documentCard.call(this);
  const data = node.querySelector?.('.supply-data');
  if (!data) return node;
  if (this.saveButton) this.saveButton.hidden = true; // сохраняет кнопка в полосе «что дальше»
  const top = data.firstElementChild; // ряд с «Скрыть фото»
  top.classList.add('supply-ux-tools');
  top.append(this.fieldSettingsPanel());
  data.prepend(this.stepBar());
  return node;
};

// Правка не перерисовывает карточку, поэтому полосу обновляем отдельно.
const markDirty = P.markDirty;
P.markDirty = function () {
  markDirty.call(this);
  this.cardPane.querySelector?.('.supply-ux-next')?.replaceWith(this.stepBar());
};
