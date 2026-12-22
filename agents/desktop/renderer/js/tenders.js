// Панель «Тендеры»: профиль поиска, переключатель «Рой», кнопка «Найти тендеры» и список найденного.
// Ищет главный процесс (icetrade.by, goszakupki.by открываются только с белорусских IP — ходит сам ПК).
import { h, icon } from './dom.js';
import { modelList, analyzePrompt, tenderRequest, visibleTenders } from './tenders-ai.mjs';

export { modelList, analyzePrompt, tenderRequest };

const api = window.sysai;
const keywordExample = 'насосы, задвижки ~ кабель 2,5 мм; щит управления';

const sourceLabels = {};
function sourceBadge(source, url, label) {
  return h(url ? 'a' : 'span', { class: 'tsrc', 'data-source': source, href: url, text: label || sourceLabels[source] || `${source}.by` });
}

function freshBadge() {
  return h('b', { class: 'tender-new', text: 'Новый' });
}

export class TendersView {
  constructor({ toast = () => {}, models = () => [], analyze = null } = {}) {
    this.toast = toast;
    this.models = models;
    this.analyze = analyze;
    this.el = h('section', { class: 'pane-section tenders' });
    this.result = null;
    this.busy = false;
    this.loading = null;
    const ls = (k, d) => localStorage.getItem(`sysai.tenders.${k}`) ?? d;
    this.mode = ls('mode', localStorage.getItem('sysai.tenders.swarm') === '0' ? 'normal' : 'swarm');
    this.onlyFresh = false;
    this.words = h('textarea', { class: 'tenders-words', rows: '3', spellcheck: 'false',
      placeholder: keywordExample });
    this.words.addEventListener('change', () => this.saveWords());
    this.words.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); this.search(); } });
    const num = (k, ph) => { const el = h('input', { type: 'number', min: '0', step: '1000', class: 'tenders-num', placeholder: ph });
      el.value = ls(k, ''); el.addEventListener('input', () => { localStorage.setItem(`sysai.tenders.${k}`, el.value); this.draw(); }); return el; };
    this.priceFrom = num('from', 'от'); this.priceTo = num('to', 'до');
    this.unpriced = h('input', { type: 'checkbox' }); this.unpriced.checked = ls('unpriced', '1') !== '0';
    this.unpriced.addEventListener('change', () => { localStorage.setItem('sysai.tenders.unpriced', this.unpriced.checked ? '1' : '0'); this.draw(); });
    // Рой меняет параллелизм, а не число результатов.
    this.swarmBox = h('input', { type: 'checkbox' });
    this.swarmBox.checked = this.mode !== 'normal';
    this.swarmBox.addEventListener('change', () => { this.mode = this.swarmBox.checked ? 'swarm' : 'normal';
      localStorage.setItem('sysai.tenders.mode', this.mode); });
    // ИИ-модель коммерческого отдела: ставится в разговоре агента перед отправкой сообщения (app.js → salesModel)
    this.aiModel = ls('aiModel', '');
    this.aiSel = h('select', { class: 'tenders-mode tenders-ai', title: 'Нейросеть, на которой работает агент коммерческого отдела' });
    this.aiSel.addEventListener('change', () => {
      this.aiModel = this.aiSel.value;
      localStorage.setItem('sysai.tenders.aiModel', this.aiModel);
      const name = this.aiSel.selectedOptions[0]?.textContent || this.aiModel;
      this.toast(this.aiModel ? `ИИ-модель отдела: ${name} — со следующего сообщения агенту` : 'ИИ-модель отдела: как у агента по умолчанию', 'ok', 3500);
    });
    this.fillModels();
    this.btn = h('button', { class: 'btn primary', onclick: () => this.search() }, icon('search', 'sm'), h('span', { text: 'Найти тендеры' }));
    this.exportBtn = h('button', { class: 'btn outline', title: 'Выгрузить найденное (с учётом фильтров) в Excel', onclick: () => this.exportExcel() },
      icon('download', 'sm'), h('span', { text: 'Экспорт в Excel' }));
    this.status = h('div', { class: 'tenders-status' });
    this.list = h('div', { class: 'tenders-list', tabindex: 0, role: 'region', 'aria-label': 'Результаты поиска' });
    this.profile = h('details', { class: 'tenders-profile', open: '' },
      h('summary', { text: 'Профиль поиска' }),
      h('label', { class: 'tenders-label', text: 'Ключевые слова — по одному на строку или через запятую, «;», «~», «*|»' }), this.words,
      h('label', { class: 'tenders-label', text: 'Сумма в валюте закупки' }),
      h('div', { class: 'tenders-row' }, this.priceFrom, h('span', { text: '—' }), this.priceTo),
      h('label', { class: 'tenders-check' }, this.unpriced, h('span', { text: 'Показывать тендеры без указанной цены' })),
      h('label', { class: 'tenders-label', text: 'Площадки' }), this.srcPick = h('div', { class: 'tenders-row tenders-sources' }),
      h('label', { class: 'tenders-label', text: 'Модель поиска — ИИ агента отдела' }), this.aiSel);
    this.aiBtn = h('button', { class: 'btn outline', title: 'Отправить найденное агенту: какие тендеры брать, какие пропустить', onclick: () => this.analyzeVisible() },
      icon('spark', 'sm'), h('span', { text: 'Разобрать с ИИ' }));
    if (!this.analyze) this.aiBtn.hidden = true;
    this.batch = h('select', { class: 'tenders-mode', hidden: true, 'aria-label': 'Тендеры для разбора с ИИ' });
    this.el.append(
      h('div', { class: 'tenders-head' },
        h('h2', { text: 'Тендеры' }),
        this.srcBox = h('span', { class: 'tenders-src' }, sourceBadge('icetrade'), sourceBadge('goszakupki'))),
      this.profile,
      h('div', { class: 'tenders-acts' }, this.btn,
        h('label', { class: 'tenders-swarm', title: 'Рой: включён — роевые агенты параллельно обходят страницы и карточки (быстрее); выключен — по одному запросу. Проверяются обе площадки' },
          this.swarmBox, h('span', { text: 'Рой' })), h('span', { class: 'grow' }), this.aiBtn, this.exportBtn),
      this.batch, this.status, this.list);
    if (api.tenders?.onProgress) api.tenders.onProgress((p) => { if (this.busy) this.drawStatus(p); });
  }

  // список моделей — из настроек разговора; пока разговора нет — последний известный (localStorage)
  fillModels() {
    let list = [];
    try { list = modelList(this.models() || []); } catch { list = []; }
    if (list.length) localStorage.setItem('sysai.tenders.aiModels', JSON.stringify(list));
    else { try { list = JSON.parse(localStorage.getItem('sysai.tenders.aiModels') || '[]'); } catch { list = []; } }
    const opts = [h('option', { value: '', text: 'По умолчанию — как у агента' })];
    const groups = new Map();
    for (const m of list) {
      const o = h('option', { value: m.value, text: m.name });
      if (!m.group) { opts.push(o); continue; }
      if (!groups.has(m.group)) { const g = h('optgroup', { label: m.group }); groups.set(m.group, g); opts.push(g); }
      groups.get(m.group).append(o);
    }
    if (this.aiModel && !list.some((m) => m.value === this.aiModel)) opts.push(h('option', { value: this.aiModel, text: `${this.aiModel} (нет в списке агента)` }));
    this.aiSel.replaceChildren(...opts);
    this.aiSel.value = this.aiModel;
    return list;
  }

  model() { return this.aiModel; }

  analyzeVisible() {
    const items = this.visible();
    if (!items.length) { this.toast('Нечего разбирать: сначала найдите тендеры', 'warn'); return; }
    if (!this.analyze) return;
    const kw = this.result.keywords?.join(', ') || this.words.value.trim();
    const offset = Number(this.batch.value) || 0;
    Promise.resolve(this.analyze(analyzePrompt(items.slice(offset, offset + 30), kw))).catch((err) => this.toast(err.message || String(err), 'err'));
  }

  start() {
    this.fillModels();
    // Открытие вкладки и первый клик из чата должны дождаться одного чтения профиля.
    if (!this.loading) this.loading = this.load().catch((err) => {
      this.loading = null;
      this.status.textContent = err.message;
    });
    return this.loading;
  }

  async load() {
    if (!api.tenders) throw new Error('Поиск тендеров появится после обновления окна агента.');
    const [k, last, list] = await Promise.all([api.tenders.keywords(), api.tenders.last(),
      api.tenders.sources ? api.tenders.sources().catch(() => null) : null]);
    if (Array.isArray(list) && list.length) this.drawSources(list);
    if (!this.words.value.trim()) this.words.value = k.text || '';
    if (last && !this.result) { this.result = last; this.draw(); }
  }

  // Площадки — модули главного процесса: галочки профиля и значки в заголовке по выбранным.
  drawSources(list) {
    this.sources = list;
    for (const s of list) sourceLabels[s.id] = s.label;
    this.srcBox.replaceChildren(...list.filter((s) => s.on).map((s) => sourceBadge(s.id)));
    this.srcPick.replaceChildren(...list.map((s) => {
      const box = h('input', { type: 'checkbox' });
      box.checked = s.on;
      box.addEventListener('change', () => this.saveSources());
      box.dataset.source = s.id;
      return h('label', { class: 'tenders-check' }, box, h('span', { text: s.label }));
    }));
  }

  async saveSources() {
    if (!api.tenders?.setSources || this.busy) return;
    const on = [...this.srcPick.querySelectorAll('input[data-source]')].filter((b) => b.checked).map((b) => b.dataset.source);
    try { this.drawSources(await api.tenders.setSources(on.length === this.sources.length ? [] : on)); }
    catch (err) { this.toast(err.message, 'err'); }
  }

  async saveWords() {
    if (!api.tenders || this.busy) return;
    const text = this.words.value;
    try {
      const r = await api.tenders.setKeywords(text);
      if (!this.busy && this.words.value === text) this.words.value = r.text;
    } catch (err) { this.toast(err.message, 'err'); }
  }

  async search(keywords) {
    await this.start();
    if (!api.tenders || this.busy) return;
    const query = keywords || this.words.value;
    if (!query.trim()) {
      this.openProfile();
      this.status.textContent = 'Впишите ключевые слова, например: ' + keywordExample;
      return;
    }
    this.busy = true;
    const controls = [this.words, this.swarmBox, ...this.srcPick.querySelectorAll('input'), this.priceFrom, this.priceTo, this.unpriced, this.btn, this.aiBtn, this.exportBtn];
    controls.forEach(el => { el.disabled = true; });
    this.profile.open = false;
    this.onlyFresh = false;
    this.list.replaceChildren();
    this.batch.hidden = true;
    this.el.scrollTop = 0;
    this.beginProgress();
    try {
      const next = await api.tenders.search({ keywords: query, swarm: this.swarmBox.checked, keepProfile: Boolean(keywords) });
      if (next.items.length || !Object.keys(next.errors || {}).length || !this.result?.items?.length) this.result = next;
      else this.failure = Object.values(next.errors).join(' · ');
      return next;
    } catch (err) {
      this.failure = err.message || String(err);
    } finally {
      clearInterval(this.clock);
      this.live.remove();
      this.busy = false;
      controls.forEach(el => { el.disabled = false; });
      this.draw();
    }
  }

  beginProgress() {
    this.failure = '';
    const start = Date.now();
    const line = () => h('span', { class: 'tender-live' },
      h('span', { class: 'tender-motion', 'aria-hidden': 'true' }, icon('search'), icon('fileText'), icon('sheet')),
      h('em', { text: 'Ищу тендеры' }), h('time', { text: '0:00' }));
    this.live = line();
    document.getElementById('composer-wrap')?.before(this.live);
    this.indicator = line();
    this.log = h('div', { class: 'tender-log' });
    this.status.replaceChildren(this.indicator, this.log);
    this.clock = setInterval(() => {
      const s = Math.floor((Date.now() - start) / 1000);
      for (const el of [this.live, this.indicator]) el.querySelector('time').textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
    }, 1000);
  }

  drawStatus(p) {
    const stage = p.stage === 'details' ? 'Проверяю карточки' : 'Ищу на площадках';
    for (const el of [this.live, this.indicator]) el.querySelector('em').textContent = `${stage} · ${p.done}/${p.total}`;
    if (!p.source) return;
    const detail = [p.keyword, p.page && `стр. ${p.page}`].filter(Boolean).join(' · ');
    const line = h('div', {}, sourceBadge(p.source), detail ? ` · ${detail}` : '');
    if (this.log.lastChild?.textContent === line.textContent) return;
    this.log.append(line);
    if (this.log.childElementCount > 3) this.log.firstChild.remove();
  }

  visible() {
    return visibleTenders(this.result?.items || [], { from: this.priceFrom.value, to: this.priceTo.value,
      unpriced: this.unpriced.checked, onlyFresh: this.onlyFresh });
  }

  openProfile() { this.fillModels(); this.profile.open = true; this.words.focus(); }

  async exportExcel() {
    await this.start();
    if (this.busy) { this.toast('Поиск ещё идёт', 'warn'); return; }
    const items = this.visible();
    if (!items.length) { this.toast('Нет тендеров для выгрузки. Проверьте фильтры и поиск.', 'warn'); return; }
    try {
      const file = await api.tenders.exportExcel(items, { at: this.result.at, total: this.result.total,
        partial: Boolean(Object.keys(this.result.errors || {}).length), previous: Boolean(this.failure) });
      if (file) this.toast(`Сохранено: ${file}`, 'ok');
    } catch (err) { this.toast(err.message || String(err), 'err'); }
  }

  draw() {
    if (this.busy) return;
    const r = this.result;
    const warning = this.failure ? h('div', { class: 'tenders-err', role: 'alert',
      text: `Поиск не завершён: ${this.failure}${r ? ' Показана предыдущая выдача.' : ''}` }) : null;
    this.status.replaceChildren(...(warning ? [warning] : []));
    if (!r) return;
    const items = this.visible();
    const errors = Object.entries(r.errors || {});
    if (errors.length) this.status.append(h('div', { class: 'tenders-err', role: 'alert' },
      h('strong', { text: 'Неполная выдача' }), errors.map(([src, msg]) => h('div', { text: `${sourceLabels[src] || `${src}.by`} · ${msg}` }))));
    const when = r.at ? new Date(r.at).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
    const freshBtn = r.fresh && r.fresh < r.total ? h('button', { class: `btn sm ${this.onlyFresh ? 'primary' : 'outline'}`,
      text: this.onlyFresh ? 'Показать все' : 'Только новые', onclick: () => { this.onlyFresh = !this.onlyFresh; this.draw(); } }) : null;
    this.status.append(h('div', { class: 'tenders-sum' },
      h('span', { text: [when, r.keywords?.join(', ')].filter(Boolean).join(' · ') }), freshBtn),
      h('div', { class: 'tender-metrics' }, [['Найдено', r.items.length], ['Новые', r.fresh || 0], ['В таблице', items.length]]
        .map(([name, value]) => h('div', {}, h('strong', { text: value }), name))));
    this.batch.hidden = !this.analyze || items.length <= 30;
    this.batch.replaceChildren(...Array.from({ length: Math.ceil(items.length / 30) }, (_, i) =>
      h('option', { value: i * 30, text: `Для разбора с ИИ: ${i * 30 + 1}–${Math.min((i + 1) * 30, items.length)} из ${items.length}` })));
    if (items.length < r.items.length) this.status.append(h('button', { class: 'btn outline sm',
      text: `Сбросить фильтры · скрыто ${r.items.length - items.length}`, onclick: () => {
        this.onlyFresh = false;
        this.priceFrom.value = this.priceTo.value = '';
        this.unpriced.checked = true;
        for (const key of ['from', 'to', 'unpriced']) localStorage.removeItem(`sysai.tenders.${key}`);
        this.draw();
      } }));
    this.list.scrollTop = 0;
    if (!items.length) {
      this.list.replaceChildren(h('div', { class: 'tenders-empty', text: r.items.length ? 'По фильтрам нет совпадений.'
        : errors.length ? 'Проверьте площадки и повторите поиск.' : 'По этим словам действующих тендеров нет. Попробуйте другую форму слова.' }));
      return;
    }
    const body = h('tbody');
    const table = h('table', { class: 'tender-table', 'aria-label': 'Тендеры' },
      h('thead', {}, h('tr', {}, ['Закупка / заказчик', 'Сумма', 'Подать до'].map(text => h('th', { scope: 'col', text })))), body);
    this.list.replaceChildren(table);
    // В DOM — порциями, фильтры и Excel всегда работают со всей выборкой.
    let offset = 0;
    const more = h('button', { class: 'btn outline', onclick: append });
    const list = this.list;
    function append() {
      const stop = Math.min(offset + 100, items.length);
      for (; offset < stop; offset++) {
        const i = offset, it = items[i];
        body.append(h('tr', {},
          h('td', {}, h('button', { class: 'tender-title', onclick: () => details(items, i), text: it.title || it.number || it.url }),
            h('small', { text: it.customer || 'Заказчик не указан' }),
            sourceBadge(it.source, it.url, it.label), it.fresh ? freshBadge() : null),
          h('td', { text: it.price?.text || '—' }), h('td', { text: it.deadline?.text || '—' })));
      }
      if (offset < items.length) { more.textContent = `Показать ещё · осталось ${items.length - offset}`; list.append(more); }
      else more.remove();
    }
    append();
  }
}

function details(items, index) {
  const dialog = h('dialog', { class: 'tender-dialog', 'aria-labelledby': 'tender-subject' });
  const close = h('button', { class: 'icon-btn', 'aria-label': 'Закрыть', onclick: () => dialog.close() }, icon('x'));
  const prev = h('button', { class: 'icon-btn', 'aria-label': 'Предыдущий', onclick: () => show(index - 1) }, icon('chevL'));
  const next = h('button', { class: 'icon-btn', 'aria-label': 'Следующий', onclick: () => show(index + 1) }, icon('chevR'));
  const count = h('span'), content = h('section', { class: 'selectable' });
  dialog.append(h('header', {}, prev, count, next, close), content);
  function show(i) {
    if (!items[i]) return;
    index = i;
    const it = items[i];
    prev.disabled = !i; next.disabled = i === items.length - 1;
    count.textContent = `${i + 1} из ${items.length}`;
    dialog.dataset.source = it.source;
    content.replaceChildren(h('h2', { id: 'tender-subject', text: it.title || it.number || it.url }),
      h('dl', {}, [['Сумма', it.price?.text], ['Подать до', it.deadline?.text], ['Заказчик', it.customer],
        ['Номер', it.number || it.id], ['Статус', it.status], ['Слова', it.keywords?.join(', ')]]
        .map(([key, value]) => [h('dt', { text: key }), h('dd', { text: value || '—' })])),
      ...[it, ...(it.also || [])].map(a => sourceBadge(a.source, a.url, `${sourceLabels[a.source] || `${a.source}.by`} ↗`)),
      it.fresh ? freshBadge() : null);
    content.scrollTop = 0;
  }
  dialog.addEventListener('keydown', e => {
    if (e.key === 'ArrowLeft') show(index - 1);
    if (e.key === 'ArrowRight') show(index + 1);
  });
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  // Ссылки обрабатывает штатный обработчик панели.
  document.querySelector('.tenders').append(dialog);
  show(index);
  dialog.showModal();
}
