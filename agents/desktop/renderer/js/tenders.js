// Панель «Тендеры»: ключевые слова через *|, переключатель «Рой», кнопка «Найти тендеры» и список найденного.
// Ищет главный процесс (icetrade.by, goszakupki.by открываются только с белорусских IP — ходит сам ПК).
import { h, icon } from './dom.js';

const api = window.sysai;
const SOURCE_CLASS = { icetrade: 'ice', goszakupki: 'gos' };

export class TendersView {
  constructor({ toast = () => {} } = {}) {
    this.toast = toast;
    this.el = h('section', { class: 'pane-section tenders' });
    this.result = null;
    this.busy = false;
    this.progress = null;
    this.started = false;
    this.swarm = localStorage.getItem('sysai.tenders.swarm') !== '0';
    this.onlyFresh = false;
    this.words = h('textarea', { class: 'tenders-words', rows: '3', spellcheck: 'false',
      placeholder: 'насосы*|задвижки*|кабель силовой*|щит управления' });
    this.words.addEventListener('change', () => this.saveWords());
    this.words.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); this.search(); } });
    this.swarmBox = h('input', { type: 'checkbox' });
    this.swarmBox.checked = this.swarm;
    this.swarmBox.addEventListener('change', () => { this.swarm = this.swarmBox.checked; localStorage.setItem('sysai.tenders.swarm', this.swarm ? '1' : '0'); });
    this.btn = h('button', { class: 'btn primary', onclick: () => this.search() }, icon('search', 'sm'), h('span', { text: 'Найти тендеры' }));
    this.status = h('div', { class: 'tenders-status' });
    this.list = h('div', { class: 'tenders-list' });
    this.el.append(
      h('div', { class: 'tenders-head' },
        h('h2', { text: 'Тендеры' }),
        h('span', { class: 'tenders-src' }, h('span', { class: 'tsrc ice', text: 'icetrade.by' }), h('span', { class: 'tsrc gos', text: 'goszakupki.by' }))),
      h('label', { class: 'tenders-label', text: 'Ключевые слова — через *|' }),
      this.words,
      h('div', { class: 'tenders-acts' }, this.btn,
        h('label', { class: 'tenders-swarm', title: 'Рой: запросы по всем словам и площадкам идут параллельно, карточки догружаются пачкой — заметно быстрее' },
          this.swarmBox, h('span', { text: 'Рой' }))),
      this.status, this.list);
    if (api.tenders?.onProgress) api.tenders.onProgress((p) => { this.progress = p; this.drawStatus(); });
  }

  async start() {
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
      this.result = await api.tenders.search({ keywords: this.words.value, swarm: this.swarm });
    } catch (err) {
      this.result = { error: err.message || String(err), items: [] };
    } finally {
      this.busy = false;
      this.btn.disabled = false;
    }
    this.draw();
    return this.result;
  }

  drawStatus() {
    if (!this.busy) return;
    const p = this.progress;
    const stage = !p ? 'Ищу…' : p.stage === 'details'
      ? `Догружаю цены и сроки из карточек: ${p.done} из ${p.total}` : `Запросы к площадкам: ${p.done} из ${p.total}`;
    this.status.replaceChildren(h('span', { class: 'spinner sm' }), h('span', { text: ` ${stage}${this.swarm ? ' · рой' : ''}` }));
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
    const items = (r.items || []).filter((it) => !this.onlyFresh || it.fresh);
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
