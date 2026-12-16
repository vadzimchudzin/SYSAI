// Панель «Тендеры»: ключевые слова через *|, переключатель «Рой», кнопка «Найти тендеры» и список найденного.
// Ищет главный процесс (icetrade.by, goszakupki.by открываются только с белорусских IP — ходит сам ПК).
import { h, icon } from './dom.js';
import { modelList, analyzePrompt } from './tenders-ai.mjs';

export { modelList, analyzePrompt };

const api = window.sysai;
const MODES = { fast: 'Быстрая — только списки', normal: 'Обычная — до 15 карточек',
  swarm: 'Рой — параллельно, до 60 карточек', deep: 'Глубокая — рой, все карточки (до 200)' };
const SOURCE_CLASS = { icetrade: 'ice', goszakupki: 'gos' };

export class TendersView {
  constructor({ toast = () => {}, models = () => [], analyze = null } = {}) {
    this.toast = toast;
    this.models = models;
    this.analyze = analyze;
    this.el = h('section', { class: 'pane-section tenders' });
    this.result = null;
    this.busy = false;
    this.progress = null;
    this.started = false;
    const ls = (k, d) => localStorage.getItem(`sysai.tenders.${k}`) ?? d;
    this.mode = ls('mode', localStorage.getItem('sysai.tenders.swarm') === '0' ? 'normal' : 'swarm');
    this.onlyFresh = false;
    this.words = h('textarea', { class: 'tenders-words', rows: '3', spellcheck: 'false',
      placeholder: 'насосы*|задвижки*|кабель силовой*|щит управления' });
    this.words.addEventListener('change', () => this.saveWords());
    this.words.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); this.search(); } });
    const num = (k, ph) => { const el = h('input', { type: 'number', min: '0', step: '1000', class: 'tenders-num', placeholder: ph });
      el.value = ls(k, ''); el.addEventListener('input', () => { localStorage.setItem(`sysai.tenders.${k}`, el.value); this.draw(); }); return el; };
    this.priceFrom = num('from', 'от, BYN'); this.priceTo = num('to', 'до, BYN');
    this.unpriced = h('input', { type: 'checkbox' }); this.unpriced.checked = ls('unpriced', '1') !== '0';
    this.unpriced.addEventListener('change', () => { localStorage.setItem('sysai.tenders.unpriced', this.unpriced.checked ? '1' : '0'); this.draw(); });
    this.modeSel = h('select', { class: 'tenders-mode' }, ...Object.entries(MODES).map(([k, label]) => h('option', { value: k, text: label })));
    this.modeSel.value = MODES[this.mode] ? this.mode : 'swarm';
    this.swarmBox = h('input', { type: 'checkbox' });
    const setMode = (m) => { this.mode = m; this.modeSel.value = m; this.swarmBox.checked = m === 'swarm' || m === 'deep';
      localStorage.setItem('sysai.tenders.mode', m); };
    this.modeSel.addEventListener('change', () => setMode(this.modeSel.value));
    this.swarmBox.addEventListener('change', () => setMode(this.swarmBox.checked ? 'swarm' : 'normal'));
    setMode(this.modeSel.value);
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
    this.list = h('div', { class: 'tenders-list' });
    this.profile = h('details', { class: 'tenders-profile', open: '' },
      h('summary', { text: 'Профиль поиска' }),
      h('label', { class: 'tenders-label', text: 'Ключевые слова — через *|' }), this.words,
      h('label', { class: 'tenders-label', text: 'Сумма' }),
      h('div', { class: 'tenders-row' }, this.priceFrom, h('span', { text: '—' }), this.priceTo),
      h('label', { class: 'tenders-check' }, this.unpriced, h('span', { text: 'Показывать тендеры без указанной цены' })),
      h('label', { class: 'tenders-label', text: 'Модель поиска — ИИ агента отдела' }), this.aiSel,
      h('label', { class: 'tenders-label', text: 'Глубина поиска по площадкам' }), this.modeSel);
    this.aiBtn = h('button', { class: 'btn outline', title: 'Отправить найденное агенту: какие тендеры брать, какие пропустить', onclick: () => this.analyzeVisible() },
      icon('spark', 'sm'), h('span', { text: 'Разобрать с ИИ' }));
    if (!this.analyze) this.aiBtn.hidden = true;
    this.el.append(
      h('div', { class: 'tenders-head' },
        h('h2', { text: 'Тендеры' }),
        h('span', { class: 'tenders-src' }, h('span', { class: 'tsrc ice', text: 'icetrade.by' }), h('span', { class: 'tsrc gos', text: 'goszakupki.by' }))),
      this.profile,
      h('div', { class: 'tenders-acts' }, this.btn,
        h('label', { class: 'tenders-swarm', title: 'Рой: запросы по всем словам и площадкам идут параллельно, карточки догружаются пачкой — заметно быстрее' },
          this.swarmBox, h('span', { text: 'Рой' })), h('span', { class: 'grow' }), this.aiBtn, this.exportBtn),
      this.status, this.list);
    if (api.tenders?.onProgress) api.tenders.onProgress((p) => { this.progress = p; this.drawStatus(); });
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
    const kw = this.words.value.trim().slice(0, 300);
    Promise.resolve(this.analyze(analyzePrompt(items, kw))).catch((err) => this.toast(err.message || String(err), 'err'));
  }

  async start() {
    this.fillModels();
    if (this.started) return;
    this.started = true;
    if (!api.tenders) { this.status.textContent = 'Поиск тендеров появится после обновления окна агента.'; return; }
    try {
      const k = await api.tenders.keywords();
      if (!this.words.value.trim()) this.words.value = k.text || '';
      const last = await api.tenders.last();
      if (last && !this.result) { this.result = last; this.draw(); }
    } catch (err) { this.status.textContent = err.message; }
  }

  async saveWords() {
    if (!api.tenders) return;
    try { const r = await api.tenders.setKeywords(this.words.value); this.words.value = r.text; }
    catch (err) { this.toast(err.message, 'err'); }
  }

  async search() {
    if (!api.tenders) { this.toast('Поиск тендеров появится после обновления окна агента.', 'warn'); return; }
    if (this.busy) return;
    await this.start();
    if (!this.words.value.trim()) {
      this.words.focus();
      this.status.textContent = 'Впишите ключевые слова через *| — например: насосы*|задвижки*|кабель';
      return;
    }
    await this.saveWords();
    this.busy = true;
    this.progress = null;
    this.btn.disabled = true;
    this.drawStatus();
    try {
      this.result = await api.tenders.search({ keywords: this.words.value, mode: this.mode, swarm: this.mode === 'swarm' || this.mode === 'deep' });
    } catch (err) {
      this.result = { error: err.message || String(err), items: [] };
    } finally {
      this.busy = false;
      this.btn.disabled = false;
    }
    this.draw();
    return this.result;
  }

  visible() {
    const lo = Number(this.priceFrom.value) || 0; const hi = Number(this.priceTo.value) || 0;
    return (this.result?.items || []).filter((it) => (!this.onlyFresh || it.fresh) &&
      (!it.price ? (!lo && !hi) || this.unpriced.checked : (!lo || it.price.amount >= lo) && (!hi || it.price.amount <= hi)));
  }

  openProfile() { this.fillModels(); this.profile.open = true; this.words.focus(); }

  async exportExcel() {
    const items = this.visible();
    if (!items.length) { this.toast('Нечего выгружать: сначала найдите тендеры', 'warn'); return; }
    if (!api.tenders?.exportExcel) { this.toast('Экспорт появится после обновления окна агента.', 'warn'); return; }
    try { const file = await api.tenders.exportExcel(JSON.parse(JSON.stringify(items)));
      if (file) this.toast(`Сохранено: ${file}`, 'ok'); } catch (err) { this.toast(err.message || String(err), 'err'); }
  }

  drawStatus() {
    if (!this.busy) return;
    const p = this.progress;
    const stage = !p ? 'Ищу…' : p.stage === 'details'
      ? `Догружаю цены и сроки из карточек: ${p.done} из ${p.total}` : `Запросы к площадкам: ${p.done} из ${p.total}`;
    this.status.replaceChildren(h('span', { class: 'spinner sm' }), h('span', { text: ` ${stage}${this.mode === 'swarm' || this.mode === 'deep' ? ' · рой' : ''}` }));
  }

  draw() {
    const r = this.result;
    if (!r) return;
    if (r.error) { this.status.replaceChildren(h('span', { class: 'tenders-err', text: r.error })); this.list.replaceChildren(); return; }
    const errs = Object.entries(r.errors || {}).map(([src, msg]) => h('div', { class: 'tenders-err' },
      h('span', { class: `tsrc ${SOURCE_CLASS[src] || ''}`, text: src === 'icetrade' ? 'icetrade.by' : 'goszakupki.by' }), h('span', { text: ` ${msg}` })));
    const when = r.at ? new Date(r.at).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
    const sec = r.ms ? ` за ${Math.max(1, Math.round(r.ms / 1000))} с` : '';
    const freshBtn = r.fresh && r.fresh < r.total ? h('button', { class: `btn sm ${this.onlyFresh ? 'primary' : 'outline'}`,
      text: this.onlyFresh ? 'Показать все' : 'Только новые', onclick: () => { this.onlyFresh = !this.onlyFresh; this.draw(); } }) : null;
    this.status.replaceChildren(h('div', { class: 'tenders-sum' },
      h('span', { text: `Найдено ${r.total || 0}${r.fresh ? `, новых ${r.fresh}` : ''}${sec}${when ? ` · ${when}` : ''}` }), freshBtn), ...errs);
    const items = this.visible();
    const hidden = (r.items || []).length - items.length;
    if (hidden > 0 && !this.onlyFresh) this.status.append(h('div', { class: 'tenders-note', text: `Фильтр по сумме скрыл ${hidden}` }));
    if (!items.length) {
      this.list.replaceChildren(h('div', { class: 'tenders-empty', text: Object.keys(r.errors || {}).length
        ? 'Площадки не ответили — см. сообщение выше.' : 'По этим словам действующих тендеров нет. Попробуйте другие слова или формы слова (насос / насосы).' }));
      return;
    }
    this.list.replaceChildren(...items.map((it) => card(it)));
  }
}

function card(it) {
  const cls = SOURCE_CLASS[it.source] || '';
  return h('article', { class: `tender ${cls}${it.fresh ? ' fresh' : ''}` },
    h('div', { class: 'tender-top' },
      h('span', { class: `tsrc ${cls}`, text: it.label || it.source }),
      ...(it.also || []).map((a) => h('a', { class: `tsrc ${SOURCE_CLASS[a.source] || ''} also`, href: a.url, title: 'Тот же тендер на другой площадке',
        text: a.source === 'icetrade' ? 'icetrade.by' : 'goszakupki.by' })),
      it.fresh ? h('span', { class: 'tender-new', text: 'новый' }) : null,
      h('span', { class: 'grow' }),
      h('span', { class: `tender-price${it.price ? '' : ' none'}`, text: it.price ? it.price.text : 'цена не указана' })),
    h('a', { class: 'tender-title', href: it.url, title: 'Открыть на площадке', text: it.title || it.url }),
    it.customer ? h('div', { class: 'tender-cust', text: it.customer }) : null,
    h('div', { class: 'tender-meta' },
      it.deadline ? h('span', { text: `Предложения до ${it.deadline.text}` }) : null,
      it.number ? h('span', { text: `№ ${it.number}` }) : null,
      it.status ? h('span', { text: it.status }) : null,
      (it.keywords || []).length ? h('span', { class: 'tender-kw', text: it.keywords.join(', ') }) : null));
}

// «найди (новые) тендеры», «поиск тендеров», «покажи тендеры» — открыть панель и запустить поиск
export function tenderRequest(text) {
  const t = String(text || '').toLowerCase().replace(/ё/g, 'е').trim();
  if (!t || t.length > 160) return false;
  return /(найд|найт|ищи|поищ|поиск|покаж|провер|обнов|подбер)\S*\s+(?:\S+\s+){0,3}тендер/.test(t) || /^тендер\S*[\s!.?]*$/.test(t);
}
