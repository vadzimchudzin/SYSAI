// Кнопка «Импорт в 1С» с миниатюрным логотипом. Подключается в index.html до app.js и дополняет экран накладных
// (supply.js), не переписывая его, так же как activity-panel.js дополняет разговор.
// Цикл: фото -> распознавание -> позиции из каталога -> сверка и подтверждение -> «Импорт в 1С» одним нажатием ->
// SYSAI отправляет подтверждённую версию в HTTP-сервис 1С -> окно открывает созданный документ в 1С, где его можно поправить.
// Ссылку на документ отдаёт сама 1С в ответе (document.link, контракт в integrations/1c/README.md).
import { SupplyView } from './supply.js';
import { h } from './dom.js';
import { approved } from './supply-model.mjs';

export const oneCLink = (link) => {
  const url = typeof link === 'string' ? link.trim() : '';
  return url.length <= 1000 && /^https?:\/\/[^\s]+$/i.test(url) ? url : '';
};

const logo = () => h('img', { class: 'onec-logo', src: 'img/logo-1c.svg', alt: '', 'aria-hidden': 'true', width: 16, height: 16 });
const findButton = (root, pattern) => [...(root?.querySelectorAll?.('button') || [])].find(b => pattern.test(b.textContent || ''));
const P = SupplyView.prototype;

// Готова ли карточка к импорту одной кнопкой.
P.oneCReady = function (card = this.card) {
  return !this.oneCBlocker(card);
};

P.oneCBlocker = function (card = this.card) {
  if (!card) return 'Откройте накладную.';
  if (this.dirty) return 'Сохраните исправления и подтвердите новую версию.';
  if (this.pending(card.id)) return 'Дождитесь завершения распознавания.';
  if (!approved(card)) return 'Сверьте сохранённую версию с оригиналом и подтвердите её.';
  if (card.exchange1c_ready !== true) return card.exchange1c_ready === false ?
    'Подтвердите код каталога по каждой позиции и подтвердите исправленную версию.' : 'Сервис не подтвердил готовность пакета для 1С.';
  if (card.one_c?.configured !== true) return 'Чтобы импортировать в 1С, укажите адрес и токен 1С в настройках.';
  if (typeof this.api?.sendOneC !== 'function') return 'Эта версия окна не умеет отправлять в 1С.';
  return '';
};

P.oneCButton = function (card = this.card) {
  const sent = card?.exchange_1c;
  const label = sent && sent.status !== 'failed' ? 'Импорт в 1С повторно' : 'Импорт в 1С';
  const blocker = this.oneCBlocker(card);
  return h('button', { class: 'btn primary btn-1c', type: 'button', 'aria-label': label,
    title: blocker || 'Отправить накладную в 1С и открыть документ', dataset: { focusKey: 'supply-import-1c' },
    onclick: () => this.importOneC(), disabled: this.busy || !!blocker || card !== this.card }, logo(), h('span', { text: label }));
};

P.openOneC = async function (link) {
  const url = oneCLink(link);
  if (!url) return false;
  const open = this.openExternal || globalThis.window?.sysai?.shell?.external;
  if (typeof open !== 'function') throw new Error(`Откройте документ в 1С по ссылке: ${url}`);
  await open(url);
  return true;
};

// Одно нажатие: отправка подтверждённой версии (прежний sendOneC со всеми его проверками) и переход в 1С.
P.importOneC = async function () {
  const card = this.card;
  if (this.oneCBlocker(card)) return;
  await this.sendOneC();
  const sent = this.card?.exchange_1c;
  if (this.card?.id !== card.id || !sent || sent.status === 'failed' || !/отправлена в 1С|уже есть в 1С/.test(this.message)) return;
  const url = oneCLink(sent.document?.link);
  if (!url) {
    this.message += ' 1С не вернула ссылку на документ, найдите его в 1С по номеру.';
  } else {
    try {
      await this.openOneC(url);
      this.message += ' Документ открыт в 1С, там его можно поправить.';
    } catch (error) {
      this.message += ` Не удалось открыть 1С: ${error?.message || 'ошибка'}. Ссылка: ${url}`;
    }
  }
  this.render();
};

// Карточка: после подтверждения главная кнопка сразу «Импорт в 1С», если 1С подключена.
const nextAction = P.nextAction;
P.nextAction = function (...args) {
  if (this.card && !this.pending(this.card.id) && this.oneCReady()) return this.oneCButton();
  return nextAction.apply(this, args);
};

// Проверка: рядом с экспортом файла после подтверждения.
const review = P.review;
P.review = function (...args) {
  const node = review.apply(this, args);
  if (this.card && !this.dirty && approved(this.card) && node?.append) {
    node.append(h('div', { class: 'supply-export-formats supply-1c-actions' }, this.oneCButton()));
  }
  return node;
};

// Выгрузка: прежняя кнопка «Отправить в 1С» заменяется на «Импорт в 1С» и «Открыть в 1С».
const exportControls = P.exportControls;
P.exportControls = function (...args) {
  const node = exportControls.apply(this, args);
  const old = findButton(node, /^Отправить в 1С/);
  const sent = this.card?.exchange_1c;
  const link = sent && sent.status !== 'failed' ? oneCLink(sent.document?.link) : '';
  const actions = h('div', { class: 'supply-export-formats supply-1c-actions' }, this.oneCButton(),
    link && h('button', { class: 'btn outline', type: 'button', text: 'Открыть в 1С', disabled: this.busy,
      onclick: () => this.openOneC(link).catch(error => { this.message = `Не удалось открыть 1С: ${error?.message || 'ошибка'}`; this.render(); }) }));
  if (old) old.replaceWith(actions);
  else node?.append?.(actions);
  return node;
};
