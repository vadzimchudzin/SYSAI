import { NEW_INVOICE } from './supply-chat.mjs';
// The message box under the conversation: text (Enter sends, Shift+Enter — a new line), files (the paperclip,
// dragging, pasting a picture), «правки без вопросов» (the window allows the agent's edits inside the project
// folders itself — lib/autoapprove.js), the session reasoning picker, «/» commands, send and stop;
// above it the agent's plan while it works and the messages waiting for the turn to end (the queue: writing while the
// agent works does not stop it).
import { h, icon, clear, basename } from './dom.js';
import { openMenu, menuOpenFor, closeMenu, toast } from './ui.js';
import { agentSwarmCap } from './combs.mjs';
import { add as addChip, wrap } from './chips.mjs';
import { liveLine } from './livebar.mjs';

const api = window.sysai;
const PLAN_HIDDEN = 'sysai.planHidden';

const EFFORT_RU = { default: 'обычно', none: 'без размышлений', minimal: 'минимально', low: 'немного', medium: 'средне',
  high: 'глубоко', xhigh: 'очень глубоко', max: 'максимум', ultra: 'ультра' };
const AUTO_OFF = 'Агент спросит перед каждой правкой файла';
const AUTO_ON = 'Правки в папках проектов — сразу. Материалы (materials/), секреты, удаление и файлы вне проектов — с вопросом';
const PICKERS = [
  { id: 'reasoning_effort', icon: 'spark', title: 'Глубина размышлений', label: (o) => `Мышление: ${EFFORT_RU[o.currentValue] || o.currentValue}`,
    name: (v) => (EFFORT_RU[v.value] ? EFFORT_RU[v.value][0].toUpperCase() + EFFORT_RU[v.value].slice(1) : v.name || v.value) },
];

function flat(options) {
  const out = [];
  for (const o of options || []) {
    if (o && Array.isArray(o.options)) for (const x of o.options) out.push({ ...x, group: o.name || o.group || '' });
    else if (o) out.push(o);
  }
  return out;
}

export class Composer {
  constructor(hooks = {}) {
    // send({text, files}) → Promise<bool>, stop(), setConfig(conv, id, value), ready() → bool,
    // auto() → {on, count} of «правки без вопросов», setAuto(on)
    this.hooks = hooks;
    this.conv = null;
    this.files = [];
    this.chips = []; // плашки задач от кнопок (chips.mjs): поручение уходит агенту, в поле — только плашка
    this.drafts = new Map();
    // what was typed and not sent survives a restart of the window: by the conversation, and for a conversation
    // not started yet — by its folder
    try {
      this.kept = JSON.parse(localStorage.getItem('sysai.drafts') || '{}') || {};
    } catch {
      this.kept = {};
    }
    this.slashHot = 0;
    this.plan = h('div', { class: 'plan', hidden: true });
    // тонкая строка «агент работает» прямо над полем: видно, что он реально что-то делает (livebar.mjs)
    this.liveText = h('span', { class: 't' });
    this.liveStep = h('span', { class: 'n' });
    this.live = h('div', { class: 'live-strip', hidden: true, role: 'status', 'aria-live': 'polite' },
      h('span', { class: 'eq' }, h('i'), h('i'), h('i')), this.liveText, this.liveStep);
    this.planFolded = false;
    // «Скрыть» убирает панель плана совсем (выбор помнится); прогресс остаётся пилюлей «План N/M» в подсказке
    this.planHidden = localStorage.getItem(PLAN_HIDDEN) === '1';
    this.planPill = h('button', { class: 'plan-pill', hidden: true, title: 'Показать план агента' });
    this.planPill.addEventListener('click', () => this.setPlanHidden(false));
    this.queueEl = h('div', { class: 'queue', hidden: true });
    this.list = h('div', { class: 'attach-list', hidden: true });
    this.input = h('textarea', { rows: '1', placeholder: 'Напишите агенту…', spellcheck: 'true', 'aria-label': 'Сообщение агенту' });
    this.attachBtn = h('button', { class: 'icon-btn', title: 'Прикрепить файлы' }, icon('paperclip'));
    this.invoiceBtn = h('button', {class:'picker', type:'button', hidden:true, text:'Новая накладная',
      title:'Прикрепить фото и подготовить запрос на распознавание'});
    this.invoiceBtn.addEventListener('click', async () => {
      const conv = this.conv;
      if (!this.files.length) {
        const paths = await api.dialog.files({title:'Выберите фото накладной'}).catch(() => []);
        if (!paths?.length || conv !== this.conv || !this.hooks.supply?.()) return;
        this.attachMany(paths);
      }
      const previous = this.input.value.trim();
      if (!previous.includes(NEW_INVOICE)) this.fill(previous ? `${NEW_INVOICE}\n${previous}` : NEW_INVOICE);
      else this.focus();
    });
    this.autoText = h('span');
    this.autoBtn = h('button', { class: 'picker auto-toggle' }, icon('shield', 'sm'), this.autoText);
    this.permissionText = h('span', { text: 'Разрешения' });
    this.permissionBtn = h('button', { class: 'picker', type: 'button', hidden: true, 'aria-haspopup': 'menu',
      title: 'Просмотреть запросы на разрешение в этом разговоре' }, icon('shield', 'sm'), this.permissionText);
    this.permissionBtn.addEventListener('click', () => {
      if (menuOpenFor(this.permissionBtn)) { closeMenu(); return; }
      const requests = this.hooks.permissionRequests?.(this.conv) || [];
      const items = requests.length ? requests.map((request, i) => ({
        label: request.querySelector('.q span')?.textContent || `Запрос ${i + 1}`, value: request,
      })) : [{ header: 'Нет запросов на разрешение в этом разговоре' }];
      const mode = this.hooks.permissionMode?.();
      if (mode?.available) items.unshift({
        label: mode.on ? 'Выключить полный доступ' : 'Включить полный доступ по правилам', value: 'toggle-full-access',
        sub: `Без подтверждения для разрешённых чтений и правок в ${mode.folder} и для команд из короткого списка профиля. Остальное по-прежнему требует ответа.`,
      });
      else items.push({ header: 'Полный доступ недоступен в текущем профиле' });
      openMenu(this.permissionBtn, items, { above: true, onPick: (request) => {
        if (request === 'toggle-full-access') { this.hooks.setPermissionMode?.(!mode.on); return; }
        if (!(this.hooks.permissionRequests?.(this.conv) || []).includes(request)) return;
        request.scrollIntoView({ block: 'center' });
        request.querySelector('.opts button')?.focus({ preventScroll: true });
      } });
    });
    this.pickers = h('div', { class: 'pickers' });
    // Соты: значка нет, пока в настройках профиля соты не включены; мигает, когда рой идёт
    this.combBtn = h('button', { class: 'icon-btn comb-btn', title: 'Соты: рой агентов', hidden: true }, icon('comb'));
    this.combBtn.addEventListener('click', () => { if (this.hooks.swarm) this.hooks.swarm(); });
    // Рой, который агент запускает сам (swarm_start): включён ли и сколько сот. Нет разрешения в доступах — нет и кнопки.
    this.swarmPrefs = { on: false, cells: 0 };
    this.swarmCap = 0;
    this.swarmToggle = h('button', { class: 'sw-toggle', title: 'Разрешить агенту запускать рой самому' });
    this.swarmLess = h('button', { class: 'sw-step', title: 'Меньше сот', text: '−' });
    this.swarmCount = h('b', { class: 'sw-n' });
    this.swarmMore = h('button', { class: 'sw-step', title: 'Больше сот', text: '+' });
    this.swarmCtl = h('span', { class: 'swarm-ctl', hidden: true }, this.swarmToggle, this.swarmLess, this.swarmCount, this.swarmMore);
    this.swarmToggle.addEventListener('click', () => this._setSwarm({ on: !this.swarmPrefs.on }));
    this.swarmLess.addEventListener('click', () => this._setSwarm({ cells: this._swarmCells() - 1 }));
    this.swarmMore.addEventListener('click', () => this._setSwarm({ cells: this._swarmCells() + 1 }));
    if (api && api.swarm && api.swarm.prefs) {
      api.swarm.prefs().then((p) => { if (p) { this.swarmPrefs = p; this._drawSwarm(); } })
        // не молча: непрочитанный выбор иначе выглядит ровно как «Рой: выкл» (страница → журнал окна)
        .catch((e) => console.error('выбор роя не прочитан:', e && e.message ? e.message : e));
    }
    this.sendBtn = h('button', { class: 'send', title: 'Отправить (Enter)' }, icon('up'));
    // пока агент работает, основная кнопка — «Остановить», а написанное встаёт в очередь этой кнопкой или Enter
    this.queueBtn = h('button', { class: 'send', title: 'В очередь: уйдёт после этого хода (Enter)', hidden: true }, icon('up'));
    this.queueBtn.addEventListener('click', () => this.submit());
    this.slash = null;
    this.box = h('div', { class: 'composer' }, this.list, this.input,
      h('div', { class: 'bar' }, this.attachBtn, this.invoiceBtn, this.autoBtn, this.permissionBtn, this.pickers, h('span', { class: 'grow' }), this.sendBtn,
        this.queueBtn));
    this.hint = h('div', { class: 'hint' }, h('span', { text: 'Enter — отправить · Shift+Enter — новая строка' }),
      h('span', { class: 'more', text: ' · агент работает в пределах доступов SYSAI' }), this.planPill);
    this.hintText = this.hint.firstChild;
    this.el = h('div', { class: 'composer-inner' }, this.queueEl, this.plan, this.live, this.box, this.hint);
    this._wire();
  }

  _wire() {
    const input = this.input;
    input.addEventListener('input', () => { this._size(); this._slash(); this.update(); this._keep(); });
    input.addEventListener('keydown', (e) => {
      if (this.slash && this._slashKey(e)) return;
      if (e.key === 'Enter' && !e.shiftKey && !e.ctrlKey && !e.altKey && !e.isComposing) {
        e.preventDefault();
        this.submit();
      } else if (e.key === 'Escape' && this.conv && this.conv.running) {
        e.preventDefault();
        this.hooks.stop();
      }
    });
    input.addEventListener('blur', () => setTimeout(() => this._closeSlash(), 150));
    input.addEventListener('paste', (e) => this._paste(e));
    this.attachBtn.addEventListener('click', async () => {
      const paths = await api.dialog.files({ title: 'Прикрепить к сообщению' }).catch(() => []);
      this.attachMany(paths || []);
    });
    this.autoBtn.addEventListener('click', async () => {
      if (menuOpenFor(this.autoBtn)) { closeMenu(); return; }
      const { on, project, policy } = this._auto();
      const here = (this.hooks.project && this.hooks.project()) || '';
      const items = [{ header: 'Правки файлов' }, { label: 'Спрашивать', sub: AUTO_OFF, value: 'off', checked: !on }];
      if (policy === 'off') items.push({ header: 'Профиль доступов SYSAI не разрешает правки без вопросов' });
      else {
        const one = here || project;
        if (one) {
          items.push({ label: `Без вопросов · ${one}`, sub: 'Только в папке этого проекта; остальное — с вопросом. Старый файл копируется',
            value: `one:${one}`, checked: on && project === one });
        }
        if (policy !== 'project') {
          items.push({ label: 'Без вопросов во всех проектах', sub: `${AUTO_ON}. Старый файл копируется, правка пишется в журнал`,
            value: 'all', checked: on && !project });
        } else if (!one) items.push({ header: 'Профиль разрешает только в одном проекте: откройте разговор проекта' });
      }
      // the last edits allowed without a question: each can be taken back from the copy made before it
      const recent = this.hooks.recentEdits ? await this.hooks.recentEdits().catch(() => []) : [];
      const fresh = recent.filter((e) => !e.undone).slice(0, 6);
      if (fresh.length) {
        items.push({ sep: true }, { header: 'Вернуть правку (файл станет каким был)' });
        for (const e of fresh) {
          items.push({ label: `${e.files.slice(0, 2).join(', ')}${e.files.length > 2 ? ` и ещё ${e.files.length - 2}` : ''}`,
            sub: `${String(e.at).slice(11, 16)} UTC${e.project ? ` · ${e.project}` : ''}${e.title ? ` · ${e.title.slice(0, 60)}` : ''}`, value: `undo:${e.id}` });
        }
      }
      openMenu(this.autoBtn, items, { above: true, minWidth: 340, onPick: (value) => {
        if (value === 'off') { if (on) this.hooks.setAuto(false); }
        else if (value === 'all') { if (!on || project) this.hooks.setAuto(true, ''); }
        else if (String(value).startsWith('one:')) { if (!on || project !== value.slice(4)) this.hooks.setAuto(true, value.slice(4)); }
        else if (String(value).startsWith('undo:') && this.hooks.undoEdit) this.hooks.undoEdit(value.slice(5));
      } });
    });
    this.sendBtn.addEventListener('click', () => (this.conv && this.conv.running ? this.hooks.stop() : this.submit()));
  }

  get text() {
    return this.input.value;
  }

  _auto() {
    return (this.hooks.auto && this.hooks.auto()) || { on: false, count: 0 };
  }

  _drawAuto() {
    const { on, count, project } = this._auto();
    this.autoBtn.classList.toggle('on', on);
    this.box.classList.toggle('auto', on);
    this.autoText.textContent = on ? `Правки: без вопросов${project ? ` · ${project}` : ''}${count ? ` · ${count}` : ''}` : 'Правки: спрашивать';
    this.autoBtn.title = on ? `${AUTO_ON}.${count ? ` Разрешено без вопроса: ${count}.` : ''} Ctrl+Shift+A — выключить`
      : `${AUTO_OFF}. Нажмите, чтобы разрешить правки в папках проектов без вопросов (Ctrl+Shift+A)`;
  }

  focus() {
    this.input.focus();
  }

  // a button of the window («Проект ПЛК с нуля», a stage, an open decision): a chip above the box, not a page of text
  chip(label, text) {
    this.chips = addChip(this.chips, { label, text });
    this._drawFiles();
    this.update();
    this.focus();
  }

  fill(text) {
    this.input.value = text;
    this._size();
    this.update();
    this._keep();
    this.focus();
    this.input.setSelectionRange(text.length, text.length);
  }

  _key(conv) {
    return conv ? (conv.draft ? `new:${conv.cwd || ''}` : conv.id) : '';
  }

  _keep() {
    const key = this._key(this.conv);
    if (!key) return;
    const text = this.input.value;
    if (text.trim()) this.kept[key] = text.slice(0, 20000);
    else delete this.kept[key];
    const keys = Object.keys(this.kept);
    for (const k of keys.slice(0, Math.max(0, keys.length - 50))) delete this.kept[k]; // the oldest go
    clearTimeout(this.keepTimer);
    this.keepTimer = setTimeout(() => {
      try { localStorage.setItem('sysai.drafts', JSON.stringify(this.kept)); } catch { /* not kept */ }
    }, 400);
  }

  setConversation(conv) {
    if (this.conv === conv) { this.update(); this.drawPlan(); this.drawLive(); return; }
    if (menuOpenFor(this.permissionBtn)) closeMenu();
    if (this.conv) this.drafts.set(this.conv.id, { text: this.input.value, files: this.files, chips: this.chips });
    this.conv = conv;
    const d = (conv && this.drafts.get(conv.id)) || { text: (conv && this.kept[this._key(conv)]) || '', files: [], chips: [] };
    this.input.value = d.text;
    this.files = [...d.files];
    this.chips = [...(d.chips || [])];
    this._size();
    this._drawFiles();
    this.update();
    this.drawPlan();
    this.drawLive();
  }

  attach(path) {
    this.attachMany([path]);
  }

  attachMany(paths) {
    let added = 0;
    for (const p of paths || []) {
      if (p && !this.files.includes(p)) { this.files.push(p); added++; }
    }
    if (added) { this._drawFiles(); this.update(); this.focus(); }
  }

  _drawFiles() {
    clear(this.list);
    this.chips.forEach((c, i) => {
      const x = h('span', { class: 'x', title: 'Убрать' }, icon('x', 'sm'));
      x.addEventListener('click', (e) => { e.stopPropagation(); this.chips.splice(i, 1); this._drawFiles(); this.update(); });
      this.list.append(h('span', { class: 'file-chip task-chip', title: c.text.slice(0, 600) }, icon('spark', 'sm'), h('span', { text: c.label }), x));
    });
    this.files.forEach((p, i) => {
      const x = h('span', { class: 'x', title: 'Убрать' }, icon('x', 'sm'));
      x.addEventListener('click', (e) => { e.stopPropagation(); this.files.splice(i, 1); this._drawFiles(); this.update(); });
      this.list.append(h('span', { class: 'file-chip', title: p }, icon('paperclip', 'sm'), h('span', { text: basename(p) }), x));
    });
    this.list.hidden = !this.files.length && !this.chips.length;
  }

  _size() {
    const el = this.input;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, Math.round(window.innerHeight * 0.38))}px`;
  }

  async submit() {
    const typed = this.input.value.trim();
    const invoice = this.hooks.invoice?.(typed, this.files);
    if ((!typed && !this.files.length && !this.chips.length) || (!invoice && !this.hooks.ready())) return;
    const chips = this.chips;
    const text = wrap(chips, typed);
    if (!invoice && this.conv && this.conv.running) { // агент работает: сообщение ждёт конца хода, ход не прерывается
      if (!this.hooks.enqueue || !this.hooks.enqueue({ text, files: [...this.files] })) return;
      this.input.value = '';
      delete this.kept[this._key(this.conv)];
      this._keep();
      this.files = [];
      this.chips = [];
      this._size();
      this._drawFiles();
      this._closeSlash();
      this.update();
      return;
    }
    const files = [...this.files];
    const sent = { text: this.input.value, files, chips };
    const key = this._key(this.conv);
    this.input.value = '';
    delete this.kept[key];
    this._keep();
    this.files = [];
    this.chips = [];
    this._size();
    this._drawFiles();
    this._closeSlash();
    this.update();
    const ok = await this.hooks.send({ text, files });
    if (ok === false && key === this._key(this.conv) && !this.input.value && !this.files.length && !this.chips.length) { // not sent: the text comes back
      this.input.value = sent.text;
      this.files = sent.files;
      this.chips = sent.chips;
      this._size();
      this._drawFiles();
      this.update();
    }
  }

  // Рой агента: предел из доступов (0 — рой не разрешён, переключателя нет)
  setSwarmLimit(allowed) {
    // предел меньше четырёх — роя нет (окно всё равно откажет агенту): combs.mjs, agentSwarmCap
    this.swarmCap = agentSwarmCap(allowed);
    this._drawSwarm();
  }

  _swarmCells() {
    return Math.max(4, Math.min(this.swarmPrefs.cells || this.swarmCap, this.swarmCap || 40));
  }

  _setSwarm(change) {
    const next = { ...this.swarmPrefs, ...change };
    if (change.cells !== undefined) next.cells = Math.max(4, Math.min(change.cells, this.swarmCap || 40));
    this.swarmPrefs = next;
    this._drawSwarm();
    if (api && api.swarm && api.swarm.prefs) {
      api.swarm.prefs(next).then((p) => { if (p) { this.swarmPrefs = p; this._drawSwarm(); } })
        .catch((err) => toast(`Выбор роя не сохранился: ${err.message}`, 'err'));
    }
  }

  _drawSwarm() {
    this.swarmCtl.hidden = !this.swarmCap;
    if (!this.swarmCap) return;
    const on = Boolean(this.swarmPrefs.on);
    const n = this._swarmCells();
    this.swarmCtl.classList.toggle('on', on);
    this.swarmToggle.replaceChildren(icon('comb', 'sm'), h('span', { text: on ? 'Рой: вкл' : 'Рой: выкл' }));
    this.swarmToggle.title = on ? `Агент может сам запустить рой до ${n} сот. Нажмите, чтобы запретить`
      : 'Разрешить агенту запускать рой самому';
    this.swarmCount.textContent = String(n);
    this.swarmCount.title = `Сот: ${n} (не больше ${this.swarmCap} по доступам)`;
    this.swarmLess.disabled = !on || n <= 4;
    this.swarmMore.disabled = !on || n >= this.swarmCap;
    this.swarmCount.hidden = !on;
    this.swarmLess.hidden = !on;
    this.swarmMore.hidden = !on;
  }

  // ---------- очередь: что ждёт конца хода (renderer/js/queue.mjs), каждое можно убрать
  drawQueue() {
    const items = (this.conv && this.conv.queue) || [];
    clear(this.queueEl);
    this.queueEl.hidden = !items.length;
    const held = Boolean(this.conv && this.conv.queueHeld && !this.conv.running);
    for (const item of items) {
      const x = h('button', { class: 'x', title: 'Убрать из очереди' }, icon('x', 'sm'));
      x.addEventListener('click', () => this.hooks.unqueue && this.hooks.unqueue(item.id));
      const said = item.text || item.files.map((p) => basename(p)).join(', ');
      this.queueEl.append(h('div', { class: 'q' }, h('span', { class: 'tag', text: held ? 'ждёт' : 'в очереди' }),
        h('span', { class: 'qt', text: said, title: said }), item.files.length && item.text ? h('span', { class: 'qf', text: `+${item.files.length}` }) : null, x));
    }
    if (held && items.length) {
      const go = h('button', { class: 'q-go', text: 'Отправить очередь' });
      go.addEventListener('click', () => this.hooks.resume && this.hooks.resume());
      this.queueEl.append(h('div', { class: 'q-held' }, h('span', { text: 'Агента остановили — очередь сама не уйдёт.' }), go));
    }
  }

  setPlanHidden(hidden) {
    this.planHidden = Boolean(hidden);
    try { localStorage.setItem(PLAN_HIDDEN, this.planHidden ? '1' : '0'); } catch { /* not kept */ }
    this.drawPlan();
  }

  // Соты: включены ли они для профиля (тогда значок есть) и идёт ли рой сейчас (тогда он светится)
  updateSwarm({ on = false, busy = false } = {}) {
    // Кнопка в настройках открывает рой, если профиль это разрешает.
    this.combBtn.hidden = !on;
    this.combBtn.classList.toggle('busy', Boolean(on && busy));
    this.combBtn.title = busy ? 'Соты: рой работает — посмотреть ход' : 'Открыть окно роя';
    this.combBtn.setAttribute('aria-label', this.combBtn.title);
  }

  update() {
    const conv = this.conv;
    const running = Boolean(conv && conv.running);
    const invoice = this.hooks.invoice?.(this.input.value.trim(), this.files);
    const supply = this.hooks.supply?.();
    const ready = invoice || this.hooks.ready();
    this.invoiceBtn.hidden = !supply;
    this.permissionBtn.hidden = !supply;
    const permissionCount = supply ? (this.hooks.permissionRequests?.(conv) || []).length : 0;
    const modeLabel = supply && this.hooks.permissionMode?.()?.on ? 'Полный доступ · по правилам' : 'Разрешения';
    const permissionLabel = permissionCount ? `${modeLabel} · ${permissionCount}` : modeLabel;
    if ((!supply || permissionLabel !== this.permissionText.textContent) && menuOpenFor(this.permissionBtn)) closeMenu();
    this.permissionText.textContent = permissionLabel;
    this.sendBtn.classList.toggle('stop', running);
    this.sendBtn.replaceChildren(icon(running ? 'stop' : 'up'));
    this.sendBtn.title = running ? 'Остановить (Esc)' : 'Отправить (Enter)';
    const typed = Boolean(this.input.value.trim() || this.files.length || this.chips.length);
    this.sendBtn.disabled = running ? false : !ready || !typed;
    this.queueBtn.hidden = !(running && typed);
    this.queueBtn.title = invoice ? 'Обработать фото накладной (Enter)' : 'В очередь: уйдёт после этого хода (Enter)';
    this.input.placeholder = !ready ? (this.hooks.idle ? this.hooks.idle() : 'Агент запускается…') : running && !invoice ? 'Агент работает — напишите, сообщение встанет в очередь' : supply ? 'Прикрепите фото и попросите создать накладную…' : 'Напишите агенту…';
    if (this.hintText) this.hintText.textContent = running && !invoice ? 'Enter — в очередь, уйдёт после этого хода · Esc — остановить'
      : 'Enter — отправить · Shift+Enter — новая строка';
    this.drawQueue();
    this._drawAuto();
    this._pickers();
  }

  _pickers() {
    const conv = this.conv;
    clear(this.pickers);
    if (!conv) return;
    for (const spec of PICKERS) {
      const opt = (conv.config || []).find((o) => o.id === spec.id);
      if (!opt) continue;
      const values = flat(opt.options);
      if (values.length < 2) continue;
      const cur = values.find((v) => v.value === opt.currentValue);
      const b = h('button', { class: 'picker', title: spec.title }, icon(spec.icon, 'sm'), h('span', { text: spec.label(opt, cur) }), icon('chevD', 'sm'));
      b.addEventListener('click', () => {
        if (menuOpenFor(b)) { closeMenu(); return; }
        const items = [{ header: spec.title }];
        let group = '';
        for (const v of values) {
          if (v.group && v.group !== group) { group = v.group; items.push({ header: group }); }
          items.push({ label: spec.name ? spec.name(v) : v.name || v.value, sub: spec.sub ? spec.sub(v) : v.description || '',
            value: v.value, checked: v.value === opt.currentValue });
        }
        openMenu(b, items, { above: true, minWidth: 240, onPick: (value) => {
          if (value !== opt.currentValue) this.hooks.setConfig(conv, spec.id, value);
        } });
      });
      this.pickers.append(b);
    }
  }

  // ---------- «/» commands of the agent
  _slash() {
    const m = /^\/(\S*)$/.exec(this.input.value);
    const cmds = (this.conv && this.conv.commands) || [];
    if (!m || !cmds.length) { this._closeSlash(); return; }
    const q = m[1].toLowerCase();
    const found = cmds.filter((c) => String(c.name || '').toLowerCase().startsWith(q)).slice(0, 30);
    if (!found.length) { this._closeSlash(); return; }
    if (!this.slash) {
      this.slash = h('div', { class: 'menu slash', role: 'listbox' });
      this.box.append(this.slash);
    }
    this.slashItems = found;
    this.slashHot = Math.min(this.slashHot, found.length - 1);
    clear(this.slash);
    found.forEach((c, i) => {
      const b = h('button', { class: `mi${i === this.slashHot ? ' hot' : ''}` },
        h('span', { class: 'txt' }, `/${c.name}`, c.description ? h('small', { text: c.description }) : null));
      b.addEventListener('mousedown', (e) => { e.preventDefault(); this._pickSlash(c); });
      this.slash.append(b);
    });
  }

  _slashKey(e) {
    const n = this.slashItems ? this.slashItems.length : 0;
    if (!n) return false;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      this.slashHot = (this.slashHot + (e.key === 'ArrowDown' ? 1 : -1) + n) % n;
      this._slash();
      return true;
    }
    if (e.key === 'Tab' || (e.key === 'Enter' && !e.shiftKey)) {
      e.preventDefault();
      this._pickSlash(this.slashItems[this.slashHot]);
      return true;
    }
    if (e.key === 'Escape') { e.preventDefault(); this._closeSlash(); return true; }
    return false;
  }

  _pickSlash(c) {
    this.input.value = `/${c.name} `;
    this._closeSlash();
    this._size();
    this.update();
    this.focus();
  }

  _closeSlash() {
    if (this.slash) this.slash.remove();
    this.slash = null;
    this.slashItems = null;
    this.slashHot = 0;
  }

  // ---------- a picture pasted from the clipboard becomes a file the agent can open
  async _paste(e) {
    const files = [...((e.clipboardData && e.clipboardData.files) || [])];
    if (!files.length) return;
    const withPath = files.map((f) => api.pathForFile(f)).filter(Boolean);
    if (withPath.length) { e.preventDefault(); this.attachMany(withPath); return; }
    e.preventDefault();
    for (const f of files) {
      try {
        const bytes = new Uint8Array(await f.arrayBuffer());
        const name = f.name && f.name !== 'image.png' ? f.name : `вставка-${new Date().toISOString().slice(0, 19).replace(/[T:]/g, '-')}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`;
        this.attach(await api.fs.paste(name, bytes));
      } catch (err) {
        toast(`Вставка не удалась: ${err.message}`, 'err');
      }
    }
  }

  drawLive() {
    const conv = this.conv;
    // рой, который запустил агент этого разговора, держит строку и после конца хода (swarmwatch.mjs)
    const swarm = this.swarmLive && conv && this.swarmLive.convId === conv.id ? this.swarmLive.line : null;
    // окно само вот-вот продолжит этот разговор (повтор после ошибки, подъём после перезапуска агента)
    const wait = conv && !conv.running && conv.autoWait ? conv.autoWait : null;
    const l = liveLine({ ...(conv && conv.liveState ? conv.liveState() : { running: false }), swarm, wait });
    this.live.hidden = !l.on;
    if (!l.on) return;
    this.live.dataset.kind = l.kind;
    this.liveText.textContent = l.text;
    this.liveStep.textContent = l.step;
  }

  // ---------- the plan of the agent (ACP «plan»): above the box while there is something to do
  drawPlan() {
    const conv = this.conv;
    // свой список дел агента важнее; нет его — ход проекта (stagePlan, app.js)
    const entries = (conv && ((conv.plan && conv.plan.length && conv.plan) || (conv.running && conv.stagePlan))) || [];
    const open = entries.some((e) => e.status !== 'completed');
    if (!entries.length || (!open && !(conv && conv.running))) { this.plan.hidden = true; this.planPill.hidden = true; return; }
    const done = entries.filter((e) => e.status === 'completed').length;
    this.planPill.replaceChildren(icon('list', 'sm'), h('span', { text: `План ${done}/${entries.length}` }));
    this.planPill.hidden = !this.planHidden;
    if (this.planHidden) { this.plan.hidden = true; return; }
    const hide = h('button', { class: 'plan-hide', title: 'Скрыть план: останется пилюлей под полем', text: 'Скрыть' });
    hide.addEventListener('click', (e) => { e.stopPropagation(); this.setPlanHidden(true); });
    const head = h('h4', {}, icon('list', 'sm'), 'План', h('span', { class: 'n', text: `${done} из ${entries.length}` }), hide,
      icon(this.planFolded ? 'chevR' : 'chevD', 'sm'));
    head.addEventListener('click', () => { this.planFolded = !this.planFolded; this.drawPlan(); });
    const ul = h('ul', { hidden: this.planFolded }, entries.map((e) => h('li', { class: e.status || 'pending' }, h('span', { class: 'dot' }),
      h('span', { text: e.content || '' }))));
    clear(this.plan).append(head, ul);
    this.plan.hidden = false;
  }
}
