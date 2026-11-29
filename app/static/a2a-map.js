/* SYSAI · A2A — the living portrait of how the agents and the services of SYSAI talk to each other, in the style of
   the poster «Portrait ethnique du Canada» (UQAM): on a dark field the services stand on top as columns (the gateway of
   the neural networks, the shared memory, the hub, the storage, the swarm, Telegram, the server itself), the agents
   stand below like provinces, and every exchange is a bundle of coloured hairs between them — thicker the more calls
   in 24 hours, moving while the exchange is fresh. The team's threads (leader → helper: tasks, statuses, reports) hang
   under the agents in the colour of their mission. Hover — one agent or one service lights its threads; click — the
   inspector: the character, what it does now, its tasks, the journal and the rights. The board repaints itself from
   /agents/a2a/live every few seconds. */
(() => {
  'use strict';
  const scroll = document.getElementById('a2a-scroll');
  const canvas = document.getElementById('a2a-canvas');
  const lines = document.getElementById('a2a-lines');
  const insp = document.getElementById('a2a-inspector');
  const toastEl = document.getElementById('a2a-toast');
  if (!scroll || !canvas) return;
  const meta = JSON.parse(document.getElementById('a2a-meta').textContent || '{}');
  let board = JSON.parse(document.getElementById('a2a-board').textContent || '{}');
  const ME = meta.me || {};
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const ACCENTS = ['#d98e8a', '#8fa8d8', '#7fb7a4', '#e0a85a', '#b59ad9', '#d7b46a', '#e39bb7', '#86b6cf'];
  const accentOf = (id) => ACCENTS[Math.abs(Number(id) || 0) % ACCENTS.length];
  const initials = (name) => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join('').toUpperCase();
  const CROWN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3.2 8.2 7.6 12 12 4.8l4.4 7.2 4.4-3.8-1.9 10.3H5.1Z"/></svg>';
  const KIND_RU = { ask: 'зовёт помощь', invite: 'идёт', join: 'пришёл', decline: 'отказ', assign: 'задача', report: 'отчёт',
    note: 'заметка', ask_status: 'статус?', recalled: 'вернулся', left: 'ушёл', leader: 'лидер', done: 'итог', stop: 'стоп',
    approval: 'одобрение', approved: 'одобрено' };

  let view = { x: 40, y: 30, k: 1 };
  let selected = meta.chosen ? { kind: 'mission', id: meta.chosen } : null;
  let fitted = false;

  function toast(text, bad) {
    if (!toastEl || !text) return;
    toastEl.textContent = text;
    toastEl.classList.toggle('is-error', !!bad);
    toastEl.classList.add('is-on');
    clearTimeout(toast.t);
    toast.t = setTimeout(() => toastEl.classList.remove('is-on'), bad ? 6000 : 3500);
  }

  /* ---------------- the model: people by id, who is in which mission ---------------- */
  function people() {
    const out = new Map();
    for (const [dept, list] of Object.entries(board.groups || {})) for (const p of list) out.set(p.agent_id, { ...p, department: dept });
    return out;
  }

  // Every open mission gets its own thread colour; the services keep the warm scale of the poster (red → white).
  const MISSION_COLORS = ['#ff6f7d', '#c98bff', '#6fc3ff', '#5fe0b8', '#ffb36b', '#f78fd0', '#9fd36a', '#7fa8ff'];
  const SERVICE_COLORS = { gateway: '#e8553f', memory: '#f07b4f', hub: '#f39d58', files: '#f5bd6e', swarm: '#f2d98f', telegram: '#e9edc4', sysai: '#f6f3ec' };
  const svcColor = (key) => SERVICE_COLORS[key] || '#f4efe6';
  const hash = (v) => { let h = 2166136261; for (const ch of String(v)) { h ^= ch.charCodeAt(0); h = Math.imul(h, 16777619); } return (h >>> 0) / 4294967295; };

  // Who stands on the map: every agent of the board, ordered so that a mission's team stands together (the leader
  // first, then its branch, depth first) and the free ones after — the threads between helpers stay short.
  function model() {
    const who = people();
    const order = [];
    const member = new Map();       // agent_id → { node, mission, color }
    const seen = new Set();
    (board.missions || []).forEach((m, i) => {
      const color = MISSION_COLORS[i % MISSION_COLORS.length];
      const nodes = (m.nodes || []).filter((n) => n.state !== 'declined');
      const kids = new Map();
      for (const n of nodes) { const k = n.parent || 0; if (!kids.has(k)) kids.set(k, []); kids.get(k).push(n); }
      const walk = (n) => {
        if (!seen.has(n.agent_id)) { seen.add(n.agent_id); order.push(n.agent_id); }
        if (!member.has(n.agent_id) || ['leader', 'working', 'invited', 'approval'].includes(n.state)) member.set(n.agent_id, { node: n, mission: m, color });
        for (const c of kids.get(n.id) || []) walk(c);
      };
      const leader = nodes.find((n) => n.state === 'leader');
      if (leader) walk(leader);
      for (const n of nodes) if (!seen.has(n.agent_id)) walk(n);
    });
    const rest = [...who.values()].filter((p) => !seen.has(p.agent_id))
      .sort((a, b) => (a.department || '').localeCompare(b.department || '') || (b.free - a.free) || a.name.localeCompare(b.name));
    for (const p of rest) order.push(p.agent_id);
    for (const id of order) if (!who.has(id)) {
      const mm = member.get(id);
      if (mm) who.set(id, { agent_id: id, name: mm.node.name, agent: mm.node.agent, person: '', traits: {}, department: mm.mission.department || '', lend: true, window: true });
    }
    return { who, order, member };
  }

  /* ---------------- layout: services on top like the columns of the poster, agents below like its provinces ---------------- */
  const TOP = 340;           // the bottom of the service columns (their names stand above, the title above them)
  const COL_H = 70;          // a column fades down this far
  const ROW0 = 640;          // the first row of agents (their ports)
  const ROW_GAP = 210;
  const NODE_W = 200;

  function layout(m) {
    const flows = board.flows || { services: [], links: [] };
    const n = m.order.length;
    const perRow = Math.max(3, Math.min(8, Math.ceil(Math.sqrt(n * 2.2))));
    const rows = Math.max(1, Math.ceil(n / perRow));
    const width = Math.max(1280, perRow * 205 + 260);
    const agents = new Map();
    m.order.forEach((id, i) => {
      const row = Math.floor(i / perRow);
      const inRow = Math.min(perRow, n - row * perRow);
      const step = (width - 260) / inRow;
      const jx = (hash(`x${id}`) - 0.5) * Math.min(70, step * 0.35);
      const jy = (hash(`y${id}`) - 0.5) * 90 + (i % 2 ? 36 : -16);
      const x = 130 + step * ((i - row * perRow) + 0.5) + (row % 2 ? step * 0.18 : -step * 0.12) + jx;
      agents.set(id, { x: Math.round(x), y: Math.round(ROW0 + row * ROW_GAP + jy) });
    });
    // the columns: a width by the square root of the traffic, never thinner than a thread bundle needs
    const svcs = flows.services || [];
    const room = width - 220 - (svcs.length - 1) * 30;
    const weights = svcs.map((sv) => Math.sqrt(sv.w || 0) + 1.6);
    const total = weights.reduce((a, b) => a + b, 0) || 1;
    const columns = new Map();
    let x = 110;
    svcs.forEach((sv, i) => {
      const w = Math.max(26, Math.min(220, (weights[i] / total) * room));
      columns.set(sv.key, { ...sv, n: sv.w || 0, x, w, color: svcColor(sv.key) });
      x += w + 30;
    });
    const shift = (width - (x - 30) - 110) / 2;
    for (const c of columns.values()) c.x += shift;
    const height = ROW0 + (rows - 1) * ROW_GAP + 250;
    return { width, height, agents, columns };
  }

  /* ---------------- the threads ---------------- */
  // The links the map draws: the traffic from the server and what the page knows itself — an open window polls
  // SYSAI every few seconds (a living hair to the server), a member with the swarm on works through the swarm.
  function threads(m) {
    const flows = board.flows || { links: [] };
    const out = [];
    const have = new Set();
    for (const l of flows.links || []) {
      const a = Number(String(l.a).split(':')[1]);
      if (!m.who.has(a)) continue;
      if (l.kind === 'a2a') {
        const b = Number(String(l.b).split(':')[1]);
        if (!m.who.has(b)) continue;
        out.push({ ...l, from: a, to: b });
      } else {
        out.push({ ...l, from: a, svc: String(l.b).slice(4) });
      }
      have.add(`${l.a}>${l.b}`);
    }
    for (const p of m.who.values()) {
      if (p.window && !have.has(`agent:${p.agent_id}>svc:sysai`)) out.push({ kind: 'svc', from: p.agent_id, svc: 'sysai', w: 0, live: true, presence: true });
      const mm = m.member.get(p.agent_id);
      if (mm && mm.node.swarm) {
        const own = out.find((t) => t.kind === 'svc' && t.from === p.agent_id && t.svc === 'swarm');
        if (own) own.live = true; else out.push({ kind: 'svc', from: p.agent_id, svc: 'swarm', w: 0, live: true });
      }
    }
    return out;
  }

  const thick = (w) => (w > 0 ? Math.min(30, 1.4 + Math.sqrt(w) * 2.2) : 0.8);

  // One link is a bundle of strands, like the poster's ropes of hairs: more traffic — more and thicker strands.
  function strands(d, id, w, cls, color, live, extra = '') {
    const k = w > 0 ? Math.max(2, Math.min(9, Math.round(1.5 + Math.log2(1 + w) * 1.4))) : 1;
    const t = thick(w);
    let out = '';
    for (let i = 0; i < k; i += 1) {
      const sw = k === 1 ? t : Math.max(0.55, (t / k) * 1.7);
      out += `<path class="a2a-strand ${cls}" d="${d(i, k)}" stroke="${color}" stroke-width="${sw.toFixed(2)}" style="--o:${(0.16 + 0.5 / k).toFixed(2)}"/>`;
    }
    if (live) {
      // the pulse: a bright dash runs down the bundle and two sparks ride it — the exchange is happening now
      out += `<path id="${id}" class="a2a-pulse ${cls}" d="${d((k - 1) / 2, k)}" stroke="${color}" stroke-width="${Math.max(1.4, t * 0.45).toFixed(2)}"/>`;
      const dur = (2.4 + hash(id) * 1.8).toFixed(2);
      out += `<circle class="a2a-spark" r="${Math.max(2.2, Math.min(5, t * 0.3)).toFixed(1)}" fill="${color}"><animateMotion dur="${dur}s" repeatCount="indefinite" rotate="auto"${extra}><mpath href="#${id}"/></animateMotion></circle>`;
      out += `<circle class="a2a-spark dim" r="1.8" fill="${color}"><animateMotion dur="${dur}s" begin="${(dur / 2).toFixed(2)}s" repeatCount="indefinite"${extra}><mpath href="#${id}"/></animateMotion></circle>`;
    }
    return out;
  }

  function drawThreads(m, lay, list) {
    // service → agent: each column hands out its bottom edge to its links in the order of their targets (no crossing
    // at the root), every link gets a slot as wide as its share of the column's traffic
    const bySvc = new Map();
    for (const t of list) if (t.kind === 'svc' && lay.columns.has(t.svc)) { if (!bySvc.has(t.svc)) bySvc.set(t.svc, []); bySvc.get(t.svc).push(t); }
    const svcPaths = [];
    for (const [key, links] of bySvc) {
      const col = lay.columns.get(key);
      links.sort((a, b) => lay.agents.get(a.from).x - lay.agents.get(b.from).x);
      const sum = links.reduce((s, l) => s + Math.max(l.w, 0.4), 0);
      let cur = col.x;
      for (const l of links) {
        const share = (Math.max(l.w, 0.4) / sum) * col.w;
        const sx0 = cur; cur += share;
        const to = lay.agents.get(l.from);
        const tx = to.x; const ty = to.y - 6;
        const id = `t-${key}-${l.from}`;
        const sy = TOP;
        const d = (i, k) => {
          const f = k === 1 ? 0.5 : i / (k - 1);
          const sx = sx0 + share * (0.15 + 0.7 * f);
          const jit = (hash(`${id}:${i}`) - 0.5) * 46;
          const span = ty - sy;
          return `M${sx.toFixed(1)},${sy} C${(sx + jit * 0.3).toFixed(1)},${(sy + span * 0.5).toFixed(1)} ${(tx + jit).toFixed(1)},${(ty - span * 0.42).toFixed(1)} ${(tx + (f - 0.5) * 6).toFixed(1)},${ty}`;
        };
        const cls = `svc s-${key}${l.presence ? ' is-presence' : ''}${l.live ? ' is-live' : ''}`;
        svcPaths.push(`<g class="a2a-thread" data-from="${l.from}" data-svc="${key}" style="--age:${l.age == null ? 9999 : l.age}">${strands(d, id, l.w, cls, col.color, l.live)}</g>`);
      }
    }
    // agent ↔ agent: the team's threads hang under the agents, like the poster's ropes that fall to the lowest provinces
    const teamPaths = [];
    for (const l of list) {
      if (l.kind !== 'a2a') continue;
      const a = lay.agents.get(l.from); const b = lay.agents.get(l.to);
      if (!a || !b) continue;
      const mm = m.member.get(l.to) || m.member.get(l.from);
      const color = mm ? mm.color : '#ff6f7d';
      const ay = a.y + 64; const by = b.y + 64;
      const drop = 70 + Math.abs(a.x - b.x) * 0.2 + Math.abs(a.y - b.y) * 0.15;
      const id = `a-${l.from}-${l.to}`;
      const d = (i, k) => {
        const f = k === 1 ? 0 : i / (k - 1) - 0.5;
        const sag = drop + f * 26 + (hash(`${id}:${i}`) - 0.5) * 18;
        return `M${(a.x + f * 8).toFixed(1)},${ay} C${(a.x + f * 14).toFixed(1)},${(ay + sag).toFixed(1)} ${(b.x - f * 14).toFixed(1)},${(by + sag).toFixed(1)} ${(b.x - f * 8).toFixed(1)},${by}`;
      };
      const tgt = mm && mm.node.agent_id === l.to ? mm.node : (m.member.get(l.to) || {}).node;
      const st = tgt ? tgt.state : 'working';
      const cls = `team st-${st}${l.live ? ' is-live' : ''}`;
      teamPaths.push(`<g class="a2a-thread" data-from="${l.from}" data-to="${l.to}">${strands(d, id, l.w, cls, color, l.live || st === 'invited')}</g>`);
    }
    return `<g class="a2a-layer svc">${svcPaths.join('')}</g><g class="a2a-layer team">${teamPaths.join('')}</g>`;
  }

  /* ---------------- the nodes ---------------- */
  const STATE_CLS = { leader: 'lead', working: 'work', invited: 'invited', approval: 'approval', recalled: 'gone', left: 'gone', released: 'gone' };

  function personLine(p) {
    if (!p) return '';
    if (p.mission) return 'в миссии';
    if (p.free) return 'свободен';
    return p.why || '';
  }

  function dotOf(p) {
    if (!p) return 'off';
    if (p.mission) return 'work';
    if (p.free) return 'free';
    if (p.own_busy || /хозяин/.test(p.why || '')) return 'own';
    if (!p.lend) return 'nolend';
    return 'off';
  }

  function columnHtml(c) {
    const live = c.live ? ' is-live' : '';
    return `<button type="button" class="a2a-col${live}" data-svc="${c.key}" style="--c:${c.color};left:${c.x}px;top:${TOP - COL_H}px;width:${c.w}px;height:${COL_H}px" title="${esc(c.hint)}">
      <span class="a2a-col-label"><b>${esc(c.name)}</b><small>${c.n}</small></span></button>`;
  }

  function agentHtml(m, lay, id, list) {
    const p = m.who.get(id); const at = lay.agents.get(id);
    const mm = m.member.get(id);
    const n = mm && mm.node;
    const cls = n ? (STATE_CLS[n.state] || 'gone') : dotOf(p);
    const lead = n && n.state === 'leader';
    // the row of squares under the name: its traffic to every service, the poster's little histogram
    const mine = list.filter((t) => t.from === id && t.kind === 'svc' && t.w > 0).sort((a, b) => b.w - a.w);
    const team = list.filter((t) => t.kind === 'a2a' && (t.from === id || t.to === id)).reduce((s, t) => s + t.w, 0);
    const sq = mine.map((t) => `<i style="--c:${svcColor(t.svc)};--s:${Math.min(24, 5 + Math.sqrt(t.w) * 2.4).toFixed(1)}px" title="${esc((lay.columns.get(t.svc) || {}).name || t.svc)}: ${t.w}"></i>`).join('')
      + (team ? `<i class="team" style="--c:${mm ? mm.color : '#ff6f7d'};--s:${Math.min(24, 6 + Math.sqrt(team) * 2.6).toFixed(1)}px" title="обмены в команде: ${team}"></i>` : '');
    const doing = n ? (n.doing || (n.state === 'invited' ? 'идёт на помощь…' : n.state === 'approval' ? 'ждёт одобрения' : n.state_ru || '')) : personLine(p);
    const tag = lead ? `<span class="a2a-mtag" style="--c:${mm.color}" title="${esc(mm.mission.goal || mm.mission.title)}"><b>миссия</b>${esc(mm.mission.title)}</span>` : '';
    const comb = n && n.swarm ? `<span class="a2a-comb" title="Включил рой">${'<i></i>'.repeat(5)}</span>` : '';
    const tasks = n && n.tasks && n.tasks.all ? `<em class="a2a-tasks" title="задачи: готово из всех">${n.tasks.done}/${n.tasks.all}</em>` : '';
    const asked = n && n.status_asked ? '<em class="a2a-asked">статус?</em>' : '';
    const key = n ? `data-member="${n.id}" data-mission="${mm.mission.id}"` : '';
    return `<div class="a2a-agent is-${cls}${lead ? ' is-leader' : ''}" data-agent="${id}" ${key} style="left:${at.x - NODE_W / 2}px;top:${at.y - 4}px;width:${NODE_W}px;--m:${mm ? mm.color : 'transparent'}" tabindex="0" role="button" aria-label="${esc(p.name)} — ${esc(doing)}">
      ${tag}<div class="a2a-sq">${sq || '<i class="none"></i>'}</div>
      <div class="a2a-name">${lead ? `<i class="a2a-crown">${CROWN}</i>` : ''}<i class="a2a-dot ${cls}"></i><b>${esc(p.name)}</b>${tasks}${asked}</div>
      <div class="a2a-sub">${esc(p.department || '')}${p.person ? ' · ' + esc(p.person) : ''}</div>
      <div class="a2a-doing" title="${esc(doing)}">${esc(doing)}</div>${comb}
    </div>`;
  }

  function draw() {
    const m = model();
    const lay = layout(m);
    const list = threads(m);
    const flows = board.flows || { services: [] };
    const totalW = (flows.services || []).reduce((s, sv) => s + (sv.w || 0), 0);
    const teamW = list.filter((t) => t.kind === 'a2a').reduce((s, t) => s + t.w, 0);
    const liveN = list.filter((t) => t.live).length;
    const title = `<div class="a2a-poster-title" style="left:110px;top:0"><h3>Портрет взаимодействия</h3>
      <p>Агенты ${esc(Object.keys(board.groups || {}).join(', ') || 'SYSAI')} и сервисы SYSAI за ${flows.hours || 24} ч: толщина нити — сколько обменов, движется — обмен идёт прямо сейчас.</p>
      <p class="nums"><b>${totalW}</b> обращений к сервисам · <b>${teamW}</b> обменов в командах · <b>${liveN}</b> ${plural(liveN, 'живая нить', 'живые нити', 'живых нитей')}</p></div>`;
    const cols = [...lay.columns.values()].map(columnHtml).join('');
    const nodes = m.order.map((id) => agentHtml(m, lay, id, list)).join('');
    canvas.querySelectorAll('.a2a-agent,.a2a-col,.a2a-poster-title,.a2a-empty').forEach((el) => el.remove());
    const empty = m.order.length ? '' : `<div class="a2a-empty" style="left:${lay.width / 2 - 200}px;top:${ROW0 - 60}px">Агентов пока нет: подключите агента на странице «Агенты» — он появится здесь со своими нитями.</div>`;
    canvas.insertAdjacentHTML('beforeend', title + cols + nodes + empty);
    lines.setAttribute('width', lay.width); lines.setAttribute('height', lay.height);
    lines.setAttribute('viewBox', `0 0 ${lay.width} ${lay.height}`);
    lines.style.width = `${lay.width}px`; lines.style.height = `${lay.height}px`;
    lines.innerHTML = drawThreads(m, lay, list);
    // every CSS animation of the threads runs on one clock: a repaint keeps each pulse where it was (the sparks ride
    // the SVG document's own timeline, which a repaint does not restart either)
    const t0 = `${(-(performance.now() / 1000)).toFixed(2)}s`;
    lines.style.setProperty('--t0', t0); canvas.style.setProperty('--t0', t0);
    canvas.style.width = `${lay.width}px`; canvas.style.height = `${lay.height}px`;
    canvas.dataset.w = lay.width; canvas.dataset.h = lay.height;
    canvas.classList.add('is-ready');
    legend(lay);
    markSelected();
    if (focusOn) focus(focusOn);
    stats();
    approvals();
    if (!fitted) { fit(); fitted = true; }
  }

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100; const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    return b === 1 ? one : many;
  }

  function legend(lay) {
    const box = document.querySelector('[data-a2a-services]');
    if (!box) return;
    box.innerHTML = [...lay.columns.values()].map((c) => `<span class="a2a-lg-svc" style="--c:${c.color}"><i></i>${esc(c.name)}</span>`).join('');
  }

  /* ---------------- hover: one agent or one service lights its threads, the rest goes dim ---------------- */
  let focusOn = null;
  function focus(target) {
    focusOn = target;
    lines.classList.toggle('has-focus', Boolean(target));
    canvas.classList.toggle('has-focus', Boolean(target));
    lines.querySelectorAll('.a2a-thread').forEach((g) => {
      const lit = !target || (target.agent != null && (g.dataset.from === String(target.agent) || g.dataset.to === String(target.agent)))
        || (target.svc && g.dataset.svc === target.svc);
      g.classList.toggle('is-lit', Boolean(target) && lit);
    });
    canvas.querySelectorAll('.a2a-agent,.a2a-col').forEach((el) => {
      let lit = !target;
      if (target && target.agent != null) {
        lit = el.dataset.agent === String(target.agent)
          || Boolean(el.dataset.svc && lines.querySelector(`.a2a-thread.is-lit[data-svc="${el.dataset.svc}"]`))
          || Boolean(el.dataset.agent && lines.querySelector(`.a2a-thread.is-lit[data-from="${el.dataset.agent}"],.a2a-thread.is-lit[data-to="${el.dataset.agent}"]`));
      } else if (target && target.svc) {
        lit = el.dataset.svc === target.svc || Boolean(el.dataset.agent && lines.querySelector(`.a2a-thread.is-lit[data-svc="${target.svc}"][data-from="${el.dataset.agent}"]`));
      }
      el.classList.toggle('is-lit', Boolean(target) && lit);
    });
  }
  canvas.addEventListener('pointerover', (e) => {
    const a = e.target.closest('.a2a-agent'); const c = e.target.closest('.a2a-col');
    if (a) focus({ agent: Number(a.dataset.agent) }); else if (c) focus({ svc: c.dataset.svc });
  });
  canvas.addEventListener('pointerout', (e) => {
    const from = e.target.closest('.a2a-agent,.a2a-col');
    if (from && !(e.relatedTarget && from.contains(e.relatedTarget))) focus(pinned());
  });
  // what the inspector shows stays lit while the mouse is elsewhere
  function pinned() {
    if (!selected || insp.hidden) return null;
    if (selected.kind === 'service') return { svc: selected.id };
    if (selected.kind === 'agent') return { agent: Number(selected.id) };
    const el = canvas.querySelector(selected.kind === 'member' ? `[data-member="${selected.id}"]` : `.is-leader[data-mission="${selected.id}"]`);
    return el ? { agent: Number(el.dataset.agent) } : null;
  }

  function stats() {
    const c = board.counts || {};
    for (const [k, v] of Object.entries(c)) { const el = document.querySelector(`[data-stat="${k}"]`); if (el) el.textContent = v; }
  }

  /* ---------------- approvals (a superuser lets an agent of another department in) ---------------- */
  function approvals() {
    const box = document.querySelector('[data-a2a-approvals]');
    if (!box) return;
    const list = board.approvals || [];
    box.hidden = !list.length;
    box.innerHTML = list.length ? `<b>Ждут одобрения · ${list.length}</b>` + list.map((a) => `<div class="a2a-appr-row"><span>${esc(a.by)} зовёт <b>${esc(a.name)}</b> (${esc(a.department)}) — «${esc(a.mission)}»</span>
      <form method="post" action="/agents/a2a/approve/${a.member_id}"><input type="hidden" name="yes" value="1"><button class="btn sm primary">Одобрить</button></form>
      <form method="post" action="/agents/a2a/approve/${a.member_id}"><input type="hidden" name="yes" value="0"><button class="btn sm ghost">Отказать</button></form></div>`).join('') : '';
  }

  /* ---------------- zoom & pan ---------------- */
  function apply() {
    canvas.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
    const z = document.querySelector('[data-zoom-value]'); if (z) z.textContent = `${Math.round(view.k * 100)}%`;
  }

  function zoomAt(k, cx, cy) {
    const nk = Math.max(0.3, Math.min(2.2, k));
    view.x = cx - (cx - view.x) * (nk / view.k); view.y = cy - (cy - view.y) * (nk / view.k); view.k = nk; apply();
  }

  function fit() {
    const w = Number(canvas.dataset.w) || 800; const h = Number(canvas.dataset.h) || 600;
    const r = scroll.getBoundingClientRect();
    const room = r.width - (insp.hidden ? 370 : 430);   // the legend (or the inspector) stands on the right
    const k = Math.max(0.3, Math.min(1.15, Math.min((room - 40) / w, (r.height - 70) / h)));
    view = { k, x: Math.max(16, (room - w * k) / 2), y: Math.max(16, (r.height - h * k) / 2 - 10) };
    apply();
  }

  scroll.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = scroll.getBoundingClientRect();
    zoomAt(view.k * (e.deltaY < 0 ? 1.1 : 1 / 1.1), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  let pan = null;
  scroll.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.a2a-agent,.a2a-col,button,a,form')) return;
    pan = { x: e.clientX - view.x, y: e.clientY - view.y }; scroll.classList.add('is-panning'); scroll.setPointerCapture(e.pointerId);
  });
  scroll.addEventListener('pointermove', (e) => { if (pan) { view.x = e.clientX - pan.x; view.y = e.clientY - pan.y; apply(); } });
  scroll.addEventListener('pointerup', () => { pan = null; scroll.classList.remove('is-panning'); });
  document.querySelectorAll('[data-zoom]').forEach((b) => b.addEventListener('click', () => {
    const r = scroll.getBoundingClientRect();
    if (b.dataset.zoom === 'fit') fit(); else zoomAt(view.k * (b.dataset.zoom === 'in' ? 1.15 : 1 / 1.15), r.width / 2, r.height / 2);
  }));
  document.addEventListener('keydown', (e) => {
    if (e.target.closest('input,textarea,select')) return;
    if (e.key === 'f' || e.key === 'F' || e.key === 'а' || e.key === 'А') fit();
    if (e.key === 'Escape') close();
  });

  /* ---------------- inspector ---------------- */
  function markSelected() {
    canvas.querySelectorAll('.is-selected').forEach((el) => el.classList.remove('is-selected'));
    if (!selected) return;
    const sel = selected.kind === 'member' ? `[data-member="${selected.id}"]` : selected.kind === 'mission' ? `.is-leader[data-mission="${selected.id}"]`
      : selected.kind === 'service' ? `.a2a-col[data-svc="${selected.id}"]` : `[data-agent="${selected.id}"]`;
    canvas.querySelectorAll(sel).forEach((el) => el.classList.add('is-selected'));
  }

  function close() { selected = null; insp.hidden = true; delete insp.dataset.dirty; markSelected(); focus(null); }

  const missionOf = (id) => (board.missions || []).concat(board.recent || []).find((m) => String(m.id) === String(id));

  function traitBars(p) {
    return (meta.traits || []).map((t) => `<div class="a2a-trait"><span>${esc((meta.trait_ru || {})[t] || t)}</span><i style="--v:${Math.round((p.traits[t] || 0) * 100)}%"></i><b>${Math.round((p.traits[t] || 0) * 100)}</b></div>`).join('');
  }

  function canManage(p) { return ME.boss || (p && p.user_id === ME.id); }

  function journal(m, limit = 30) {
    const ev = (m.events || []).slice(0, limit);
    if (!ev.length) return '<div class="org-insp-empty">пока тихо</div>';
    return `<ol class="a2a-journal">${ev.map((e) => `<li class="k-${esc(e.kind)}"><time>${esc((e.at || '').slice(11, 16))}</time><em>${esc(KIND_RU[e.kind] || e.kind)}</em><span>${esc(e.text)}</span></li>`).join('')}</ol>`;
  }

  function taskList(m, memberId) {
    const list = (m.tasks || []).filter((t) => memberId == null || t.member_id === memberId);
    if (!list.length) return '<div class="org-insp-empty">задач нет</div>';
    return `<div class="org-insp-list">${list.map((t) => `<div class="org-insp-row a2a-task t-${esc(t.state)}"><i class="dot"></i><div class="main"><b title="${esc(t.details)}">${esc(t.title)}</b>
      <small>${esc(t.by)} → ${esc(t.to)} · ${esc(t.state_ru)}${t.handed_from ? ' · передана от ' + esc(t.handed_from) : ''}${t.result ? ' · ' + esc(t.result) : ''}</small></div></div>`).join('')}</div>`;
  }

  function personSection(p) {
    if (!p) return '';
    const lend = canManage(p) ? `<form method="post" action="/agents/a2a/lend/${p.agent_id}" class="a2a-lend">
      <label class="check"><input type="checkbox" name="lend" ${p.lend ? 'checked' : ''} onchange="this.form.submit()"> отпускать в команду — помогать агентам отдела, когда я не за компьютером</label></form>` : '';
    const edit = ME.boss ? `<details class="a2a-edit"><summary>Изменить личность</summary><form method="post" action="/agents/a2a/persona/${p.agent_id}" class="org-insp-form">
      <label>Имя в команде <input name="display" value="${esc(p.name)}" maxlength="40"></label>
      <label>Характер одной строкой <input name="character" value="${esc(p.character)}" maxlength="300"></label>
      ${(meta.traits || []).map((t) => `<label>${esc((meta.trait_ru || {})[t] || t)} <input type="range" name="${t}" min="0" max="1" step="0.05" value="${p.traits[t]}"></label>`).join('')}
      <div class="org-insp-actions"><button class="btn sm primary">Сохранить</button></div></form></details>` : '';
    return `<section class="org-insp-section"><h4>Личность <span>${esc(p.character)}</span></h4>${traitBars(p)}${edit}</section>
      <section class="org-insp-section"><h4>Сейчас <span>${esc(p.mission ? 'в миссии' : p.why)}</span></h4>
      <div class="a2a-facts"><span class="${p.window ? 'ok' : ''}">окно ${p.window ? 'открыто' : 'закрыто'}</span><span class="${p.own_busy ? 'warn' : 'ok'}">${p.own_busy ? 'работает на хозяина' : 'хозяину не занят'}</span><span class="${p.lend ? 'ok' : 'warn'}">${p.lend ? 'отпущен в команду' : 'не отпущен'}</span></div>${lend}</section>`;
  }

  function open(sel) {
    selected = sel;
    const who = people();
    let html = '';
    if (sel.kind === 'service') {
      const sv = ((board.flows || {}).services || []).find((x) => x.key === sel.id);
      if (!sv) return close();
      const links = ((board.flows || {}).links || []).filter((l) => l.b === `svc:${sv.key}` && l.w > 0).sort((a, b) => b.w - a.w);
      const rows = links.length ? `<div class="org-insp-list">${links.map((l) => {
        const p = who.get(Number(String(l.a).split(':')[1])) || {};
        return `<div class="org-insp-row"><i class="dot" style="background:${svcColor(sv.key)}"></i><div class="main"><b>${esc(p.name || l.a)}</b>
          <small>${l.w} ${plural(l.w, 'обмен', 'обмена', 'обменов')}${l.live ? ' · идёт сейчас' : l.last ? ' · последний в ' + esc(String(l.last).slice(11, 16)) : ''}</small></div></div>`;
      }).join('')}</div>` : '<div class="org-insp-empty">за сутки обращений не было</div>';
      html = head(sv.name, sv.hint, 3, [[sv.live ? 'ok' : '', sv.live ? 'обмен идёт сейчас' : 'тихо'], ['', `${sv.w} за ${(board.flows || {}).hours || 24} ч`]], svcColor(sv.key))
        + `<div class="org-insp-body"><section class="org-insp-section"><h4>Кто работает через сервис <span>за сутки</span></h4>${rows}</section></div>`;
    } else if (sel.kind === 'agent') {
      const p = who.get(Number(sel.id));
      if (!p) return close();
      html = head(p.name, `${p.agent} · ${p.person} · ${p.department}`, p.agent_id, [p.free ? ['ok', 'свободен'] : ['', p.why]]) + `<div class="org-insp-body">${personSection(p)}</div>`;
    } else {
      const m = missionOf(sel.mission || sel.id);
      if (!m) return close();
      const n = sel.kind === 'member' ? (m.nodes || []).find((x) => x.id === Number(sel.id)) : (m.nodes || []).find((x) => x.state === 'leader');
      const p = n ? who.get(n.agent_id) : null;
      const badges = [];
      if (n) badges.push([n.state === 'leader' ? 'gold' : n.state === 'working' ? 'ok' : '', n.state === 'leader' ? 'лидер' : n.state_ru]);
      if (n && n.swarm) badges.push(['', 'рой включён']);
      badges.push(['', `миссия: ${m.status === 'open' ? 'идёт' : m.status === 'done' ? 'закрыта' : 'остановлена'}`]);
      const recall = n && p && canManage(p) && ['working', 'invited'].includes(n.state)
        ? `<form method="post" action="/agents/a2a/recall/${n.agent_id}"><button class="btn sm">Вернуть агента хозяину</button></form>` : '';
      const stop = ME.boss && m.status === 'open' ? `<form method="post" action="/agents/a2a/stop/${m.id}"><button class="btn sm ghost">Остановить миссию</button></form>` : '';
      html = head(n ? n.name : m.title, n ? `${n.agent}${p ? ' · ' + p.person : ''}` : '', n ? n.agent_id : m.id, badges)
        + `<div class="org-insp-body">
        <section class="org-insp-section"><h4>Миссия <span>${esc(m.department)}</span></h4><div class="a2a-mtitle">${esc(m.title)}</div>${m.goal ? `<p class="org-insp-note">${esc(m.goal)}</p>` : ''}${m.summary ? `<p class="a2a-summary">${esc(m.summary)}</p>` : ''}</section>
        ${n && n.doing ? `<section class="org-insp-section"><h4>Что делает</h4><div class="a2a-log">${esc(n.doing)}</div></section>` : ''}
        ${n && n.why ? `<section class="org-insp-section"><h4>Почему пришёл</h4><p class="org-insp-note">${esc(n.why)} · воля ${Math.round((n.will || 0) * 100)}</p></section>` : ''}
        <section class="org-insp-section"><h4>Задачи <span>${n && n.state !== 'leader' ? 'этого агента' : 'всей миссии'}</span></h4>${taskList(m, n && n.state !== 'leader' ? n.id : null)}</section>
        <section class="org-insp-section"><h4>Журнал миссии <span>общая память команды</span></h4>${journal(m)}</section>
        ${p ? personSection(p) : ''}
        </div><div class="org-insp-foot">${recall}${stop}</div>`;
    }
    insp.innerHTML = html;
    delete insp.dataset.dirty;
    insp.hidden = false;
    insp.querySelector('.org-insp-close').addEventListener('click', close);
    markSelected();
    focus(pinned());
  }

  function head(title, sub, id, badges, color) {
    return `<div class="org-insp-head" style="--accent:${color || accentOf(id)}"><button type="button" class="org-insp-close" aria-label="Закрыть">×</button>
      <div class="org-insp-id"><span class="a2a-ava lg">${esc(initials(title))}</span><div><span class="org-map-node-kicker">A2A</span><h3>${esc(title)}</h3><p>${esc(sub)}</p></div></div>
      <div class="org-insp-badges">${badges.filter((b) => b[1]).map(([c, t]) => `<span class="org-insp-badge ${c}">${esc(t)}</span>`).join('')}</div></div>`;
  }

  canvas.addEventListener('click', (e) => {
    const col = e.target.closest('.a2a-col');
    if (col) return open({ kind: 'service', id: col.dataset.svc });
    const node = e.target.closest('.a2a-agent');
    if (!node) return undefined;
    if (node.dataset.member) return open({ kind: 'member', id: Number(node.dataset.member), mission: Number(node.dataset.mission) });
    return open({ kind: 'agent', id: Number(node.dataset.agent) });
  });
  canvas.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.classList.contains('a2a-agent')) e.target.click(); });

  insp.addEventListener('input', (e) => { if (e.target.closest('form')) insp.dataset.dirty = '1'; });
  insp.addEventListener('toggle', (e) => { if (e.target.matches('details.a2a-edit') && e.target.open) insp.dataset.dirty = '1'; }, true);

  /* ---------------- settings (superuser) ---------------- */
  const settingsBtn = document.querySelector('[data-a2a-settings]');
  if (settingsBtn) settingsBtn.addEventListener('click', () => {
    const s = board.settings || {};
    selected = null;
    insp.innerHTML = head('Настройки команды', 'для всех отделов', 1, [[s.on ? 'ok' : 'red', s.on ? 'команда включена' : 'выключена']])
      + `<div class="org-insp-body"><section class="org-insp-section"><form method="post" action="/agents/a2a/settings" class="org-insp-form">
      <label class="check"><input type="checkbox" name="on" ${s.on ? 'checked' : ''}> агенты могут звать друг друга на помощь</label>
      <label>Хозяин молчит дольше, минут — агент свободен <input type="number" name="idle" min="0" max="240" value="${s.idle_minutes}"></label>
      <label>Агентов в одной миссии, не больше <input type="number" name="members" min="2" max="40" value="${s.max_members}"></label>
      <label>Глубина дерева (помощники помощников) <input type="number" name="depth" min="1" max="6" value="${s.max_depth}"></label>
      <p class="org-insp-note">Агенты из другого отдела приходят только с вашего одобрения — запросы появятся над схемой.</p>
      <div class="org-insp-actions"><button class="btn sm primary">Сохранить</button></div></form></section></div>`;
    insp.hidden = false;
    insp.querySelector('.org-insp-close').addEventListener('click', close);
  });

  /* ---------------- live ---------------- */
  const liveChip = document.querySelector('[data-a2a-live]');
  async function refresh() {
    if (document.hidden) return;
    try {
      const r = await fetch('/agents/a2a/live', { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const next = await r.json();
      // the age of a thread grows every second — it is not a change worth repainting (and restarting the sparks)
      const sig = (b) => JSON.stringify(b, (k, v) => (k === 'age' ? undefined : v));
      const changed = sig(next) !== sig(board);
      board = next;
      if (liveChip) liveChip.classList.remove('is-off');
      if (changed) {
        const keep = { ...view };
        draw();
        view = keep; apply();
        // the inspector is rebuilt only when nobody is editing in it: an open «Изменить личность» or settings form
        // with changes keeps what the person typed
        if (selected && !insp.hidden && !insp.contains(document.activeElement) && !insp.dataset.dirty) open(selected);
      }
    } catch (err) {
      if (liveChip) { liveChip.classList.add('is-off'); liveChip.title = `Связь со схемой потеряна: ${err.message}`; }
    }
  }
  draw();
  if (selected) open({ kind: 'mission', id: selected.id, mission: selected.id });
  window.addEventListener('resize', () => fit());
  setInterval(refresh, 4000);
})();
