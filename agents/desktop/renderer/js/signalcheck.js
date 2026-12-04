import { h, icon, clear } from './dom.js';
import { normalizeSignalMap, signalsFromSpec, DEMO_PULSE_MS } from './signal-map.mjs';

const api = window.sysai;
const DEMO = [
  { id: 'demo-start', label: 'Пуск механизма', address: 'пример · выход ПЛК', direction: 'out', durationMs: DEMO_PULSE_MS, timed: false },
  { id: 'demo-sensor', label: 'Датчик скорости', address: 'пример · вход ПЛК', direction: 'in', durationMs: 2400, timed: true },
  { id: 'demo-alarm', label: 'Аварийный сигнал', address: 'пример · вход ПЛК', direction: 'in', durationMs: 900, timed: true },
];
const cleanPath = (base, child) => `${String(base || '').replace(/[\\/]+$/, '')}/${child}`;

export class SignalCheckView {
  constructor() {
    this.el = h('div', { class: 'pane-section signal-check' });
    this.projects = [];
    this.project = localStorage.getItem('sysai.signalProject') || '';
    this.map = null;
    this.signals = [];
    this.error = '';
    this.demo = false;
    this.seq = 0;
    this.timers = new Map();
    this.started = false;
    this.render();
  }

  start() {
    if (this.started) return;
    this.started = true;
    this.refresh();
  }

  async refresh() {
    const seq = ++this.seq;
    let result;
    try { result = await api.projects.list(); }
    catch (err) { this.error = err.message || String(err); this.render(); return; }
    if (seq !== this.seq) return;
    this.projects = (result && result.projects) || [];
    if (!this.projects.some((p) => p.name === this.project)) this.project = (this.projects[0] && this.projects[0].name) || '';
    if (this.project) await this.loadProject(this.project);
    else { this.error = ''; this.map = null; this.signals = []; this.render(); }
  }

  async loadProject(name) {
    const seq = ++this.seq;
    this.project = name;
    this.demo = false;
    this.error = '';
    this.map = null;
    this.signals = [];
    localStorage.setItem('sysai.signalProject', name);
    this.render();
    try {
      const info = await api.projects.info(name);
      if (seq !== this.seq) return;
      const file = await api.fs.text(cleanPath(info.path, '.sysai/signal-check.json')).catch(() => null);
      if (file && file.text) {
        this.map = normalizeSignalMap(JSON.parse(file.text));
        this.signals = this.map.signals;
      } else {
        const specFile = await api.fs.text(cleanPath(info.path, '_work/spec/project.spec.json')).catch(() => null);
        if (specFile && specFile.text) {
          const spec = JSON.parse(specFile.text);
          this.map = { plc: spec.project && spec.project.controller || 'ПЛК',
            controller: spec.project && spec.project.controller || 'Контроллер',
            hmi: spec.project && spec.project.panel || 'HMI',
            protocol: spec.project && spec.project.link || 'не задан', signals: signalsFromSpec(spec) };
          this.signals = this.map.signals;
        } else this.error = 'Карта сигналов не найдена. Можно открыть локальную демонстрацию.';
      }
    } catch (err) {
      if (seq !== this.seq) return;
      this.error = `Не удалось прочитать карту проекта: ${err.message || err}`;
    }
    if (seq === this.seq) this.render();
  }

  showDemo() {
    this.seq += 1;
    this.demo = true;
    this.map = { plc: 'PLC · пример', controller: 'Контроллер · симуляция', hmi: 'HMI · пример', protocol: 'локальная симуляция' };
    this.signals = DEMO;
    this.error = '';
    this.render();
  }

  _pulse(signal, row, side) {
    const old = this.timers.get(signal.id);
    if (old) clearTimeout(old);
    row.classList.add('active');
    row.dataset.direction = side === 'left' ? 'forward' : 'reverse';
    const source = row.querySelector(`.sc-${side} .sc-test`);
    const target = row.querySelector(`.sc-${side === 'left' ? 'right' : 'left'} .sc-test`);
    source.classList.add('pressed');
    target.classList.add('received');
    const timeout = setTimeout(() => {
      row.classList.remove('active');
      source.classList.remove('pressed');
      target.classList.remove('received');
      this.timers.delete(signal.id);
    }, Math.max(100, Math.min(30000, Number(signal.durationMs) || DEMO_PULSE_MS)));
    this.timers.set(signal.id, timeout);
  }

  render() {
    const projectOptions = this.projects.map((p) => h('option', { value: p.name, text: p.name }));
    const select = h('select', { class: 'sc-project', 'aria-label': 'Проект для проверки' },
      h('option', { value: '', text: 'Выберите проект' }), ...projectOptions);
    select.value = this.project;
    select.addEventListener('change', () => this.loadProject(select.value));
    const header = h('div', { class: 'sc-head' },
      h('div', {}, h('b', { text: 'Проверка связи' }), h('span', { text: 'Локальная проверка пути сигналов' })),
      h('div', { class: 'sc-actions' }, select,
        h('button', { class: 'icon-btn sm', title: 'Обновить список проектов', onclick: () => this.refresh() }, icon('refresh', 'sm')),
        h('button', { class: 'btn sm', onclick: () => this.showDemo() }, h('span', { text: 'Демо' }))));
    const status = h('div', { class: 'sc-status', role: 'status', 'aria-live': 'polite' },
      h('i'), h('span', { text: 'Реальное соединение не подтверждено · выходы ПЛК не переключаются' }));
    const names = this.map || { plc: 'ПЛК', controller: 'Контроллер', hmi: 'HMI', protocol: 'не задан' };
    const board = h('div', { class: `sc-board${this.signals.length ? '' : ' empty'}` },
      h('div', { class: 'sc-nodes' },
        h('div', { class: 'sc-node plc' }, h('span', { text: 'PLC' }), h('b', { text: names.plc || 'ПЛК' })),
        h('div', { class: 'sc-node controller' }, h('span', { text: names.protocol || 'контроллер' }), h('b', { text: names.controller || 'Контроллер' })),
        h('div', { class: 'sc-node hmi' }, h('span', { text: 'HMI' }), h('b', { text: names.hmi || 'HMI' }))));
    if (this.error) board.append(h('div', { class: 'sc-empty', text: this.error }));
    else if (!this.signals.length) board.append(h('div', { class: 'sc-empty', text: 'В проекте пока нет карты входов и выходов.' }));
    else {
      const grid = h('div', { class: 'sc-grid' });
      for (const signal of this.signals.slice(0, 80)) {
        const row = h('div', { class: 'sc-row', dataset: { id: signal.id } });
        const left = h('button', { class: 'sc-test', title: 'Подать локальный тестовый импульс от ПЛК',
          onclick: () => this._pulse(signal, row, 'left') }, h('span', { class: 'sc-lamp' }), h('span', { class: 'sc-end-label', text: signal.label }));
        const duration = Math.max(100, Math.min(30000, Number(signal.durationMs) || DEMO_PULSE_MS));
        const center = h('div', { class: 'sc-mid' }, h('span', { class: 'sc-wire' }, h('i')),
          h('span', { class: 'sc-address', text: signal.address || 'адрес не задан', title: signal.address || '' }),
          h('span', { class: 'sc-timing', text: `${signal.timed ? 'таймер' : 'демо'} · ${(duration / 1000).toFixed(1)} с` }));
        const right = h('button', { class: 'sc-test', title: 'Подать локальный тестовый импульс от HMI',
          onclick: () => this._pulse(signal, row, 'right') }, h('span', { class: 'sc-lamp' }), h('span', { class: 'sc-end-label', text: signal.label }));
        row.append(h('div', { class: 'sc-left sc-end' }, left), center, h('div', { class: 'sc-right sc-end' }, right));
        grid.append(row);
      }
      board.append(grid);
    }
    const timing = this.signals.length ? 'Длительность указана рядом с каждым сигналом.'
      : 'Выберите проект или нажмите «Демо». ';
    const footer = h('div', { class: 'sc-foot' }, icon('info', 'sm'),
      h('span', { text: this.demo ? 'Демо: сигнал только рисуется в окне. Контроллер не получает команд.'
        : `${timing} · Для реального обмена нужны подтверждённая карта адресов и драйвер связи.` }));
    clear(this.el).append(header, status, board, footer);
  }
}
