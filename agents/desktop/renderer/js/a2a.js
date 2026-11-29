// Команда отдела (A2A) в окне — две вещи, которые видит человек:
//   · плашка над разговором, пока его агент помогает другим: мигающий индикатор, «Агент занят задачей · помогает
//     Вадиму», маленькое окно лога (что делает сессия помощника) и «Вернуть агента». Агент вернулся — плашка пропадает;
//   · у лидера сбоку — карточки пришедших на помощь (кто, что делает, задачи) и дерево миссии.
// Состояние приходит из главного процесса (lib/a2a.js); страница только рисует и просит «верни».
import { h, clear } from './dom.js';

const ACCENTS = ['#d98e8a', '#8fa8d8', '#7fb7a4', '#e0a85a', '#b59ad9', '#d7b46a', '#e39bb7', '#86b6cf'];
const accentOf = (id) => ACCENTS[Math.abs(Number(id) || 0) % ACCENTS.length];
const initials = (name) => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join('').toUpperCase();
const STATE_RU = { leader: 'лидер', working: 'работает', invited: 'идёт на помощь', approval: 'ждёт одобрения', recalled: 'вернулся к хозяину',
  left: 'ушёл', released: 'свободен', declined: 'отказался' };

function minutes(since, now = Date.now()) {
  const m = Math.max(0, Math.round((now - since) / 60000));
  return m < 1 ? 'только что' : `${m} мин`;
}

export class A2ABanner {
  constructor({ api, mount }) {
    this.api = api;
    this.state = null;
    this.el = h('section', { class: 'a2a-banner', hidden: true, role: 'status', 'aria-live': 'polite' });
    mount.prepend(this.el);
    this.timer = setInterval(() => { if (this.state && this.state.helping) this.drawHead(); }, 30000);
  }

  apply(state) {
    this.state = state;
    this.el.hidden = !(state && state.helping);
    if (!this.el.hidden) this.draw();
  }

  drawHead() {
    const head = this.el.querySelector('.a2a-b-sub');
    if (head) head.textContent = this.subText();
  }

  subText() {
    const m = (this.state && this.state.member) || {};
    const who = m.parent || m.leader || 'команде';
    const mission = m.mission ? `«${m.mission.title}»` : '';
    return `помогает ${who} · ${mission} · ${minutes(this.state.since || Date.now())}`;
  }

  draw() {
    const st = this.state;
    const m = st.member || {};
    clear(this.el);
    const lines = (st.log || []).slice(-6);
    const log = h('div', { class: 'a2a-b-log', 'aria-label': 'Что делает агент' },
      ...(lines.length ? lines.map((l) => h('div', { class: 'a2a-b-line' },
        h('time', { text: new Date(l.at).toTimeString().slice(0, 5) }), h('span', { text: l.text })))
        : [h('div', { class: 'a2a-b-line muted', text: 'агент читает задачу…' })]));
    const back = h('button', { class: 'a2a-b-back', text: 'Вернуть агента', title: 'Агент остановит помощь, передаст свою часть другим и вернётся к вам',
      onclick: async () => {
        back.disabled = true;
        back.textContent = 'Возвращаю…';
        try { await this.api.a2a.recall('хозяин вернул агента кнопкой'); } catch { back.disabled = false; back.textContent = 'Вернуть агента'; }
      } });
    const tasks = (m.tasks || []).filter((t) => t.state !== 'done');
    this.el.append(
      h('div', { class: 'a2a-b-head' },
        h('span', { class: 'a2a-b-pulse', 'aria-hidden': 'true' }, h('i')),
        h('div', { class: 'a2a-b-copy' },
          h('b', { text: 'Агент занят задачей' }),
          h('span', { class: 'a2a-b-sub', text: this.subText() })),
        back),
      tasks.length ? h('div', { class: 'a2a-b-tasks' }, ...tasks.slice(0, 3).map((t) => h('span', { class: `a2a-b-task t-${t.state}`, text: t.title }))) : null,
      log,
      h('div', { class: 'a2a-b-hint', text: 'Напишите агенту — он сразу вернётся к вам, его часть работы перейдёт другим агентам отдела.' }));
    const box = this.el.querySelector('.a2a-b-log');
    box.scrollTop = box.scrollHeight;
  }
}

export class TeamAside {
  constructor({ mount }) {
    this.el = h('aside', { class: 'a2a-aside', hidden: true, 'aria-label': 'Пришли на помощь' });
    this.folded = false;
    this.seen = new Set();
    mount.append(this.el);
  }

  apply(state) {
    const lead = (state && state.lead) || [];
    const mission = lead[0];
    // лидер видит всю команду; помощник с собственными помощниками — только свою ветку (её потомков)
    const me = (state && state.member) || {};
    const branch = new Set();
    if (mission && me.role !== 'leader' && me.id) {
      branch.add(me.id);
      let grew = true;
      while (grew) {
        grew = false;
        for (const n of mission.nodes) if (!branch.has(n.id) && branch.has(n.parent)) { branch.add(n.id); grew = true; }
      }
      branch.delete(me.id);
    }
    const helpers = mission ? mission.nodes.filter((n) => n.state !== 'leader' && n.state !== 'declined'
      && (me.role === 'leader' || !me.id || branch.has(n.id))) : [];
    this.el.hidden = !mission || !helpers.length;
    if (this.el.hidden) { this.seen.clear(); return; }
    this.draw(mission, helpers, state);
  }

  draw(mission, helpers, state) {
    clear(this.el);
    const me = state.member || {};
    const active = helpers.filter((n) => ['working', 'invited', 'approval'].includes(n.state));
    const toggle = h('button', { class: 'a2a-a-fold', title: this.folded ? 'Показать помощников' : 'Свернуть', text: this.folded ? '‹' : '›',
      onclick: () => { this.folded = !this.folded; this.draw(mission, helpers, state); } });
    this.el.classList.toggle('is-folded', this.folded);
    this.el.append(h('div', { class: 'a2a-a-head' },
      h('div', {}, h('span', { class: 'a2a-a-kicker', text: me.role === 'leader' ? 'Вы ведёте миссию' : 'Ваша ветка' }),
        h('b', { text: `Пришли на помощь · ${active.length}` })), toggle));
    if (this.folded) return;
    this.el.append(h('div', { class: 'a2a-a-mission', title: mission.goal || '', text: mission.title }));
    const tasksOf = (id) => mission.tasks.filter((t) => t.member_id === id);
    const list = h('div', { class: 'a2a-a-list' });
    for (const n of helpers) {
      const fresh = !this.seen.has(n.id);
      this.seen.add(n.id);
      const tasks = tasksOf(n.id);
      const depth = this.depth(mission, n);
      const card = h('div', { class: `a2a-a-card s-${n.state}${fresh ? ' is-new' : ''}`, style: { marginLeft: `${Math.min(depth - 1, 3) * 14}px` } },
        h('div', { class: 'a2a-a-row' },
          h('span', { class: 'a2a-a-ava', text: initials(n.name) }),
          h('div', { class: 'a2a-a-id' }, h('b', { text: n.name }), h('small', { text: STATE_RU[n.state] || n.state })),
          tasks.length ? h('span', { class: 'a2a-a-n', text: `${tasks.filter((t) => t.state === 'done').length}/${tasks.length}` }) : null,
          n.swarm ? h('span', { class: 'a2a-a-swarm', title: 'включил рой', text: '⬡' }) : null),
        n.doing ? h('div', { class: 'a2a-a-doing', text: n.doing }) : null,
        n.status_asked ? h('div', { class: 'a2a-a-asked', text: 'ждём статус…' }) : null);
      card.style.setProperty('--accent', accentOf(n.agent_id)); // a custom property: Object.assign(style) does not set it
      list.append(card);
    }
    this.el.append(list);
  }

  depth(mission, node) {
    let d = 0; let cur = node;
    const byId = new Map(mission.nodes.map((n) => [n.id, n]));
    while (cur && cur.parent && d < 6) { cur = byId.get(cur.parent); d += 1; }
    return d;
  }
}

export function initTeam(api) {
  if (!api.a2a) return null;
  const main = document.getElementById('main');
  const thread = document.getElementById('thread');
  const banner = new A2ABanner({ api, mount: main });
  main.insertBefore(banner.el, thread);
  const aside = new TeamAside({ mount: main });
  const apply = (s) => { banner.apply(s); aside.apply(s); document.body.classList.toggle('a2a-helping', Boolean(s && s.helping)); };
  api.a2a.state().then((s) => s && apply(s)).catch(() => {});
  api.a2a.onState(apply);
  // хозяин печатает — он за компьютером: команда не позовёт его агента (раз в 20 с, не на каждую клавишу)
  let last = 0;
  document.addEventListener('keydown', () => {
    const now = Date.now();
    if (now - last > 20000) { last = now; api.a2a.owner(null).catch(() => {}); }
  }, true);
  // «помогает» — и пока сессия помощника только поднимается (приглашён или уже вошёл): recall нужен и тогда
  const helping = () => {
    const st = banner.state;
    const m = st && st.member;
    return Boolean(st && (st.helping || (m && m.role === 'helper' && ['invited', 'working'].includes(m.state))));
  };
  return { banner, aside, helping };
}
