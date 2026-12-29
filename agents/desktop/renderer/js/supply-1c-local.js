// Второй вариант подключения: «1С на этом компьютере», без веб-сервера (lib/onec-local.js). Дополняет экран накладных,
// не переписывая его, так же как supply-1c.js.
import { SupplyView } from './supply.js';
import { h } from './dom.js';
import { approved } from './supply-model.mjs';

const P = SupplyView.prototype;

P.localOneCApi = function () {
  return this.localApi || globalThis.window?.sysai?.onecLocal || null;
};

P.localOneCBlocker = function (card = this.card) {
  const local = this.localOneC;
  if (!local?.supported) return 'Открыть 1С с этого компьютера можно только на Windows.';
  if (!local.version) return '1С:Предприятие 8 на этом компьютере не найдено.';
  if (!local.base) return 'Выберите базу 1С.';
  if (!local.processing) return 'Укажите файл обработки SYSAI (.epf).';
  if (!card) return 'Откройте накладную.';
  if (this.dirty) return 'Сохраните исправления и подтвердите новую версию.';
  if (this.pending(card.id)) return 'Дождитесь завершения распознавания.';
  if (!approved(card)) return 'Сверьте сохранённую версию с оригиналом и подтвердите её.';
  if (card.exchange1c_ready !== true) return 'Подтвердите код каталога по каждой позиции и подтвердите исправленную версию.';
  return '';
};

// Состояние 1С на компьютере читается один раз при первой отрисовке и после каждого выбора.
P.loadLocalOneC = function (call) {
  const api = this.localOneCApi();
  if (!api) return undefined;
  this.localLoading = true;
  return Promise.resolve().then(() => call ? call(api) : api.state())
    .then(state => { if (state?.bases) this.localOneC = state; })
    .catch(error => { this.message = error?.message || 'Не удалось проверить 1С на этом компьютере.'; this.localOneC ||= { supported: false, bases: [] }; })
    .then(() => { this.localLoading = false; this.render(); });
};

P.openLocalOneC = async function () {
  const card = this.card, scope = this.scope;
  if (this.busy || this.localOpening || this.localOneCBlocker(card)) return;
  this.localOpening = true;
  this.render();
  try {
    const { base } = await this.localOneCApi().open(card.id, card.revision, scope ?? undefined);
    this.message = `1С запускается с базой «${base}». Накладная передана в обработку SYSAI.`;
  } catch (error) {
    this.message = error?.message || 'Не удалось открыть 1С.';
  }
  this.localOpening = false;
  this.render();
};

P.localOneCButton = function () {
  const blocker = this.localOneCBlocker();
  return h('button', { class: 'btn primary', type: 'button', text: 'Открыть в 1С на этом компьютере',
    title: blocker || 'Запустить 1С и передать в неё накладную', dataset: { focusKey: 'supply-open-local-1c' },
    disabled: this.busy || this.localOpening || !!blocker, onclick: () => this.openLocalOneC() });
};

P.localOneCBlock = function () {
  if (this.localOneC === undefined && !this.localLoading) this.loadLocalOneC();
  const local = this.localOneC;
  if (!local?.supported) return null;
  const blocker = this.localOneCBlocker();
  return h('div', { class: 'supply-1c-local' },
    h('strong', { text: '1С на этом компьютере (без сервера)' }),
    h('label', {}, h('span', { text: 'База 1С' }),
      h('select', { disabled: this.busy || !local.bases.length, dataset: { focusKey: 'supply-local-1c-base' },
        onchange: event => this.loadLocalOneC(api => api.setBase(event.target.value)) },
        h('option', { value: '', disabled: true, selected: !local.base, text: local.bases.length ? 'Выберите базу' : 'Баз в списке 1С нет' }),
        local.bases.map(base => h('option', { value: base.name, selected: base.name === local.base, text: base.name })))),
    h('div', { class: 'supply-1c-actions' },
      h('button', { class: 'btn outline', type: 'button', disabled: this.busy,
        text: local.processing ? `Обработка: ${local.processing}` : 'Указать обработку (.epf)',
        onclick: () => this.loadLocalOneC(api => api.chooseProcessing()) }),
      this.localOneCButton()),
    blocker && h('small', { text: blocker }));
};

const exportControls = P.exportControls;
P.exportControls = function (...args) {
  const node = exportControls.apply(this, args);
  const block = this.localOneCBlock();
  if (block) node?.append?.(block);
  return node;
};

// Настроенный локальный вариант становится главной кнопкой подтверждённой накладной, если сервер 1С не подключён.
const nextAction = P.nextAction;
P.nextAction = function (...args) {
  if (this.localOneC === undefined && !this.localLoading) this.loadLocalOneC();
  if (this.card && this.card.one_c?.configured !== true && !this.localOneCBlocker()) return this.localOneCButton();
  return nextAction.apply(this, args);
};
