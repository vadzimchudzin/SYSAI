// Панель «агент работает» над полем ввода. Подключается в index.html до app.js и дополняет разговор (chat.js) и поле
// ввода (composer.js), не переписывая их: разговор помнит начало хода и отдаёт шаги этого хода, поле рисует панель
// рядом с прежней строкой livebar. Данные и тексты панели — activity.mjs.
import { Conversation, describeTool, answeredError } from './chat.js';
import { Composer } from './composer.js';
import { h, icon, clear } from './dom.js';
import { activityView } from './activity.mjs';

const FOLDED = 'sysai.activityFolded';

// вид панели — activity.css; подключаем последним, чтобы он перекрывал прежние правила .activity в premium.css
if (!document.querySelector('link[data-activity-css]')) {
  document.head.append(h('link', { rel: 'stylesheet', href: new URL('../activity.css', import.meta.url).href, dataset: { activityCss: '1' } }));
}

// ---------- разговор: начало хода и шаги только этого хода
const start = Conversation.prototype.start;
Conversation.prototype.start = function (...args) {
  this.startedAt = Date.now();
  this.turnFrom = this.tools.size;
  return start.apply(this, args);
};

const liveState = Conversation.prototype.liveState;
Conversation.prototype.liveState = function (...args) {
  const state = liveState.apply(this, args);
  const steps = [...this.tools.values()].slice(this.turnFrom || 0).map((t) => {
    const d = describeTool(t.data);
    const st = t.data.status === 'completed' && answeredError(t.data) ? 'answered' : t.data.status;
    return { id: t.id, label: d.label, detail: d.detail, status: st };
  });
  return { ...state, startedAt: this.startedAt || 0, steps };
};

// ---------- поле ввода: панель над полем
const drawLive = Composer.prototype.drawLive;
Composer.prototype.drawLive = function (...args) {
  drawLive.apply(this, args);
  if (!this.activity) {
    this.activity = h('div', { class: 'activity', hidden: true, role: 'status', 'aria-live': 'polite' });
    this.activityFolded = localStorage.getItem(FOLDED) === '1';
    this.el.insertBefore(this.activity, this.live);
  }
  const conv = this.conv;
  drawActivity(this, conv && conv.liveState ? conv.liveState() : { running: false });
};

function build(c) {
  const p = {
    mark: h('span', { class: 'act-mark' }, h('i'), h('i'), h('i')),
    title: h('span', { class: 'act-title' }),
    time: h('span', { class: 'act-time' }),
    count: h('span', { class: 'act-count' }),
    chev: h('span', { class: 'act-chev' }),
    list: h('ul', { class: 'act-steps' }),
    sig: null,
  };
  p.head = h('button', { class: 'act-head' }, p.mark, p.title, p.time, p.count, p.chev);
  p.head.addEventListener('click', () => {
    c.activityFolded = !c.activityFolded;
    try { localStorage.setItem(FOLDED, c.activityFolded ? '1' : '0'); } catch { /* not kept */ }
    p.sig = null;
    c.drawLive();
  });
  c.activity.append(p.head, p.list);
  return p;
}

function drawActivity(c, state) {
  const v = activityView(state, Date.now(), c.hooks.supply && c.hooks.supply() ? 'supply' : '');
  c.activity.hidden = !v.on;
  if (!v.on) {
    if (c.activityTick) { clearInterval(c.activityTick); c.activityTick = null; }
    return;
  }
  // секунды идут и между событиями агента: без тика время замирало бы на длинном шаге
  if (!c.activityTick) c.activityTick = setInterval(() => c.drawLive(), 1000);
  const p = c.activityParts || (c.activityParts = build(c));
  // текст меняется на месте: анимации заголовка и шагов не начинаются заново каждую секунду
  c.activity.dataset.kind = v.kind;
  c.activity.classList.toggle('folded', c.activityFolded);
  if (p.title.textContent !== v.title) p.title.textContent = v.title;
  p.time.textContent = `· ${v.time}`;
  p.count.textContent = v.count;
  p.count.hidden = !v.count;
  p.head.title = c.activityFolded ? 'Показать шаги' : 'Свернуть шаги';
  const sig = JSON.stringify([c.activityFolded, v.more, v.steps]);
  if (sig === p.sig) return;
  p.sig = sig;
  if (!p.chev.firstChild) p.chev.append(icon('chevR', 'sm')); // поворот «›» при раскрытии — в activity.css
  const seen = new Set([...p.list.children].map((li) => li.dataset.id).filter(Boolean));
  const rows = c.activityFolded ? [] : [
    v.more ? h('li', { class: 'more', text: v.more }) : null,
    ...v.steps.map((s) => h('li', { class: `${s.status}${seen.has(s.id) ? '' : ' fresh'}`, dataset: { id: s.id } },
      h('span', { class: 'mk' }, s.status === 'running' ? h('span', { class: 'spinner' })
        : s.status === 'done' ? icon('check', 'sm') : s.status === 'failed' || s.status === 'warn' ? icon('alert', 'sm') : icon('dot', 'sm')),
      h('span', { class: 'lb', text: s.label }),
      s.detail ? h('span', { class: 'dt', text: s.detail, title: s.detail }) : null)),
  ].filter(Boolean);
  clear(p.list).append(...rows);
  p.list.hidden = !rows.length;
}
