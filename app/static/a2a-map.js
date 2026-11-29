/* SYSAI · A2A — the constellation of the department. A black field; every agent of the department is a star in the
   middle, and from it the finest hairs go to everything it depends on, by name: each MCP tool it called (the server,
   the team, the hub, the files, the memory, Telegram) on the left, each model of the gateway, each bank of the memory,
   each skill of the hub, each folder of the storage on the right; the team's threads (leader → helper: tasks, statuses,
   reports) join the stars in the colour of their mission. An agent that runs its swarm wears an orange halo, its bees
   orbit in it on glowing orange rays and hang on their own hairs to the model they ask; the sub-agents (Hermes
   delegate_task) are small blue satellites with hairs of their own. Every hair breathes; a spark runs along it each
   time the exchange happens (the feed of the server), so the field shows what the department does right now.
   Hover — one agent or one dependency lights its hairs; click — the inspector. Repaints from /agents/a2a/live. */
(() => {
  'use strict';
  const scroll = document.getElementById('a2a-scroll');
  const canvas = document.getElementById('a2a-canvas');      // the HTML layer: names, labels (zoomed by CSS)
  const sky = document.getElementById('a2a-sky');            // the hairs, the stars, the sparks (drawn in screen space)
  const insp = document.getElementById('a2a-inspector');
  const toastEl = document.getElementById('a2a-toast');
  const feedEl = document.querySelector('[data-a2a-feed]');
  if (!scroll || !canvas || !sky) return;
  const ctx = sky.getContext('2d');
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
  const STILL = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;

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

  const MISSION_COLORS = ['#ff5d73', '#c98bff', '#58c4ff', '#4fe0b0', '#ffd166', '#f78fd0', '#9fd36a', '#7fa8ff'];
  // the hairs are white like the posters; each kind of dependency keeps a faint tint of its own
  const TINT = { sysai: [244, 241, 234], a2a: [255, 150, 160], hub: [255, 222, 160], files: [180, 222, 255], memory: [214, 190, 255],
    swarm: [255, 160, 80], telegram: [170, 230, 255], model: [255, 255, 255], bank: [214, 190, 255], skill: [255, 222, 160], folder: [180, 222, 255] };
  const ORANGE = [255, 138, 31];
  const BLUE = [110, 214, 255];
  const tintOf = (g) => TINT[g] || [240, 236, 228];
  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;
  const hex = (h) => { const v = parseInt(String(h).slice(1), 16); return [(v >> 16) & 255, (v >> 8) & 255, v & 255]; };
  const hash = (v) => { let h = 2166136261; for (const ch of String(v)) { h ^= ch.charCodeAt(0); h = Math.imul(h, 16777619); } return (h >>> 0) / 4294967295; };
  const skyOf = () => (board.flows || {}).map || { groups: [], nodes: [], uses: [], agents: {}, feed: [] };

  // Who stands on the field: every agent of the board, a mission's team together (the leader first, then its branch)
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
        // the membership the agent stands in: the work it holds wins over an approval that only waits
        const rank = (st) => (['leader', 'working', 'invited'].includes(st) ? 2 : st === 'approval' ? 1 : 0);
        const had = member.get(n.agent_id);
        if (!had || rank(n.state) > rank(had.node.state)) member.set(n.agent_id, { node: n, mission: m, color });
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

  /* ---------------- layout: the dependencies in columns of dots on both sides, the agents in the middle ---------------- */
  const W = 2600;
  const TOP = 230;           // under the title
  const ROW = 20;            // one dependency
  const HEAD = 28;           // a group's name
  const GAP = 26;
  const NODE_X = 560;        // the dots of the inner columns, from the edge
  const TALL = 980;          // a column longer than this splits in two

  function layout(m, sk) {
    const byGroup = new Map();
    for (const n of sk.nodes || []) { if (!byGroup.has(n.group)) byGroup.set(n.group, []); byGroup.get(n.group).push(n); }
    const sides = { left: [], right: [] };
    for (const g of sk.groups || []) { const list = byGroup.get(g.key); if (list && list.length) sides[g.side === 'right' ? 'right' : 'left'].push({ ...g, list }); }
    const nodes = new Map(); const heads = []; let bottom = TOP + 600;
    for (const side of ['left', 'right']) {
      const need = sides[side].reduce((s, g) => s + HEAD + g.list.length * ROW + GAP, 0);
      const cols = Math.min(3, Math.max(1, Math.ceil(need / TALL)));
      const cap = TOP + need / cols + ROW * 4;
      const xAt = (c) => (side === 'left' ? NODE_X - c * 270 : W - NODE_X + c * 270);
      let col = 0; let y = TOP;
      for (const g of sides[side]) {
        if (y > TOP && y + HEAD + g.list.length * ROW > cap && col < cols - 1) { col += 1; y = TOP; }
        heads.push({ key: g.key, name: g.name, hint: g.hint, side, x: xAt(col), y, n: g.list.length });
        y += HEAD;
        for (const n of g.list) { nodes.set(n.id, { ...n, side, x: xAt(col), y }); y += ROW; }
        y += GAP;
        bottom = Math.max(bottom, y);
      }
    }
    // the agents: a scattered field between the two lists, a mission's team side by side
    const n = m.order.length;
    const left = NODE_X + 300; const right = W - NODE_X - 300;
    const cols = Math.max(1, Math.min(5, Math.round(Math.sqrt(n * 1.1))));
    const rows = Math.max(1, Math.ceil(n / cols));
    const cw = (right - left) / cols;
    const rh = Math.max(190, Math.min(300, (bottom - TOP - 60) / rows));
    const top = TOP + 40 + Math.max(0, (bottom - TOP - 60 - rh * rows) / 2) + rh / 2;
    const agents = new Map();
    m.order.forEach((id, i) => {
      const r = Math.floor(i / cols); const c = r % 2 ? cols - 1 - (i % cols) : i % cols;   // a snake: the team stays together
      const shift = rows > 1 && r % 2 ? cw * 0.25 : -cw * 0.1;
      const x = left + cw * (c + 0.5) + shift + (hash(`x${id}`) - 0.5) * cw * 0.3;
      const y = top + r * rh + (hash(`y${id}`) - 0.5) * rh * 0.35;
      agents.set(id, { x: Math.round(x), y: Math.round(y) });
    });
    const height = Math.max(bottom + 40, top + rh * (rows - 1) + 200);
    return { width: W, height, agents, nodes, heads };
  }

  /* ---------------- the hairs ---------------- */
  // A cubic curve, as 8 numbers, and a point on it
  function pointOn(p, u) {
    const v = 1 - u; const a = v * v * v; const b = 3 * v * v * u; const c = 3 * v * u * u; const d = u * u * u;
    return [a * p[0] + b * p[2] + c * p[4] + d * p[6], a * p[1] + b * p[3] + c * p[5] + d * p[7]];
  }
  const agentOf = (key) => Number(String(key).split(':')[1]);

  function hairs(m, lay, sk) {
    const out = [];
    for (const u of sk.uses || []) {
      if (u.kind === 'via') continue;   // a bee's or a sub-agent's model: its hair starts at the bee, not at the agent
      const id = agentOf(u.a); const a = lay.agents.get(id); const b = lay.nodes.get(u.b);
      if (!a || !b) continue;
      const k = Math.max(1, Math.min(5, 1 + Math.floor(Math.log2(1 + (u.w || 0)) * 0.8)));
      const tint = tintOf(b.group);
      const strength = Math.min(0.32, 0.09 + Math.log2(1 + (u.w || 0)) * 0.035);
      const dx = b.x - a.x; const dy = b.y - a.y;
      for (let i = 0; i < k; i += 1) {
        const f = k === 1 ? 0 : i / (k - 1) - 0.5;
        const ax = a.x; const ay = a.y;
        const by = b.y + f * Math.min(6, k * 1.1);
        const jit = (hash(`${u.a}${u.b}${i}`) - 0.5) * 70;
        // out of the star straight towards the target, into the dot level — a fan, not a rope along the row
        out.push({ kind: 'use', agent: id, node: u.b, live: !!u.live, age: u.age, w: u.w || 0, tint, base: strength / Math.sqrt(k) * 1.25,
          main: i === Math.floor((k - 1) / 2), phase: hash(`${u.b}${id}`) * 6.28,
          p: [ax, ay, ax + dx * 0.32 + f * 14, ay + dy * 0.32 + jit * 0.5, b.x - dx * 0.38, by + jit * 0.25, b.x, by] });
      }
    }
    // agent ↔ agent: the team's threads, bending out of the column in the mission's colour
    for (const l of (board.flows || {}).links || []) {
      if (l.kind !== 'a2a') continue;
      const from = agentOf(l.a); const to = agentOf(l.b);
      const a = lay.agents.get(from); const b = lay.agents.get(to);
      if (!a || !b) continue;
      const mm = m.member.get(to) || m.member.get(from);
      const color = hex(mm ? mm.color : '#ff5d73');
      const dx = b.x - a.x; const dy = b.y - a.y; const len = Math.hypot(dx, dy) || 1;
      const side = (hash(`side${mm ? mm.mission.id : 0}`) > 0.5 ? 1 : -1);
      const nx = (-dy / len) * side; const ny = (dx / len) * side;
      const bend = 60 + len * 0.35;
      const st = (m.member.get(to) || {}).node ? m.member.get(to).node.state : 'working';
      for (let i = 0; i < 3; i += 1) {
        const f = i - 1; const bb = bend + f * 9;
        out.push({ kind: 'team', agent: from, other: to, live: !!l.live || st === 'invited', age: l.age, w: l.w || 0, tint: color,
          base: 0.42, main: i === 1, invited: st === 'invited', phase: hash(`${from}-${to}`) * 6.28,
          p: [a.x, a.y, a.x + nx * bb, a.y + ny * bb, b.x + nx * bb, b.y + ny * bb, b.x, b.y] });
      }
    }
    return out;
  }

  /* ---------------- the HTML layer: the names ---------------- */
  const STATE_CLS = { leader: 'lead', working: 'work', invited: 'invited', approval: 'approval', recalled: 'gone', left: 'gone', released: 'gone' };
  const STATE_RGB = { lead: [226, 194, 122], work: [127, 214, 170], invited: [143, 168, 216], approval: [224, 168, 90] };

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

  function agentHtml(m, lay, id, sk) {
    const p = m.who.get(id); const at = lay.agents.get(id);
    const mm = m.member.get(id);
    const n = mm && mm.node;
    const cls = n ? (STATE_CLS[n.state] || 'gone') : dotOf(p);
    const lead = n && n.state === 'leader';
    const own = (sk.agents || {})[String(id)] || {};
    const sw = own.swarm || {};
    const doing = n ? (n.doing || (n.state === 'invited' ? 'идёт на помощь…' : n.state === 'approval' ? 'ждёт одобрения' : n.state_ru || '')) : personLine(p);
    const tag = lead ? `<span class="a2a-mtag" style="--c:${mm.color}" title="${esc(mm.mission.goal || mm.mission.title)}"><b>миссия</b>${esc(mm.mission.title)}</span>` : '';
    const tasks = n && n.tasks && n.tasks.all ? `<em class="a2a-tasks" title="задачи: готово из всех">${n.tasks.done}/${n.tasks.all}</em>` : '';
    const asked = n && n.status_asked ? '<em class="a2a-asked">статус?</em>' : '';
    const bees = (sw.bees || []).filter((b) => b.live).length;
    const extra = [sw.on ? `<span class="a2a-k swarm" title="рой: сот ${sw.cells || 0}, разом ${sw.at || 0}">рой ${bees}/${sw.cells || 0}</span>` : '',
      (own.subs || []).length ? `<span class="a2a-k subs" title="субагенты за последние полчаса">субагенты ${(own.subs || []).length}</span>` : ''].join('');
    const key = n ? `data-member="${n.id}" data-mission="${mm.mission.id}"` : '';
    return `<div class="a2a-agent is-${cls}${lead ? ' is-leader' : ''}${sw.on ? ' is-swarm' : ''}" data-agent="${id}" ${key} style="left:${at.x - 130}px;top:${at.y - 18}px;--m:${mm ? mm.color : 'transparent'}" tabindex="0" role="button" aria-label="${esc(p.name)} — ${esc(doing)}">
      ${tag}<div class="a2a-name">${lead ? `<i class="a2a-crown">${CROWN}</i>` : ''}<b>${esc(p.name)}</b>${tasks}${asked}</div>
      <div class="a2a-sub">${esc(p.department || '')}${p.person ? ' · ' + esc(p.person) : ''}</div>
      <div class="a2a-doing" title="${esc(doing)}">${esc(doing)}</div>${extra ? `<div class="a2a-ks">${extra}</div>` : ''}
    </div>`;
  }

  function nodeHtml(n) {
    const pos = n.side === 'left' ? `left:${n.x - 236}px;text-align:right` : `left:${n.x + 10}px`;
    const role = n.group === 'model' && n.hint ? ` title="${esc(n.hint)}"` : ` title="${esc(n.name)}"`;
    return `<button type="button" class="a2a-node g-${n.group}${n.live ? ' is-live' : ''} s-${n.side}" data-node="${esc(n.id)}" style="${pos};top:${n.y - 9}px"${role}><span>${esc(n.name)}</span><small>${n.w}</small></button>`;
  }

  function headHtml(h) {
    const pos = h.side === 'left' ? `left:${h.x - 236}px;text-align:right` : `left:${h.x + 10}px`;
    return `<div class="a2a-ghead g-${h.key}" style="${pos};top:${h.y - 10}px" title="${esc(h.hint)}">${esc(h.name)} <small>${h.n}</small></div>`;
  }

  /* ---------------- the scene ---------------- */
  let scene = null;
  const seenFeed = new Set();
  let sparks = [];

  function draw() {
    const m = model();
    const sk = skyOf();
    const lay = layout(m, sk);
    const list = hairs(m, lay, sk);
    const nowS = performance.now() / 1000;
    for (const h of list) h.next = nowS + hash(h.phase) * 3;   // the first sparks come in their own time
    const flows = board.flows || {};
    const uses = (sk.uses || []).length; const nodesN = (sk.nodes || []).length;
    const liveN = (sk.uses || []).filter((u) => u.live).length + ((flows.links || []).filter((l) => l.kind === 'a2a' && l.live).length);
    const bees = Object.values(sk.agents || {}).reduce((s, a) => s + ((a.swarm || {}).bees || []).filter((b) => b.live).length, 0);
    const title = `<div class="a2a-poster-title" style="left:${W / 2 - 360}px;top:16px"><h3>Созвездие отдела</h3>
      <p>Каждая нить — настоящая зависимость за ${flows.hours || 24} ч: инструмент, модель, память, навык, папка, другой агент. Искра бежит, когда обмен идёт.</p>
      <p class="nums"><b>${m.order.length}</b> ${plural(m.order.length, 'агент', 'агента', 'агентов')} · <b>${nodesN}</b> ${plural(nodesN, 'зависимость', 'зависимости', 'зависимостей')} · <b>${uses}</b> ${plural(uses, 'нить', 'нити', 'нитей')} · <b>${liveN}</b> вживую · <b>${bees}</b> ${plural(bees, 'пчела', 'пчелы', 'пчёл')} роя</p></div>`;
    canvas.querySelectorAll('.a2a-agent,.a2a-node,.a2a-ghead,.a2a-poster-title,.a2a-empty').forEach((el) => el.remove());
    const empty = m.order.length ? '' : `<div class="a2a-empty" style="left:${W / 2 - 200}px;top:${TOP + 80}px">Агентов пока нет: подключите агента на странице «Агенты» — он загорится здесь со всеми своими нитями.</div>`;
    canvas.insertAdjacentHTML('beforeend', title + lay.heads.map(headHtml).join('') + [...lay.nodes.values()].map(nodeHtml).join('')
      + m.order.map((id) => agentHtml(m, lay, id, sk)).join('') + empty);
    canvas.style.width = `${lay.width}px`; canvas.style.height = `${lay.height}px`;
    canvas.dataset.w = lay.width; canvas.dataset.h = lay.height;
    canvas.classList.add('is-ready');
    scene = { m, sk, lay, list, byAgent: new Map(), modelByName: new Map() };
    for (const n of lay.nodes.values()) if (n.group === 'model') scene.modelByName.set(n.name, n);
    // the feed: a spark for every exchange the page has not seen yet (on the first paint — the last minute and a half)
    const first = !seenFeed.size;
    (sk.feed || []).slice().reverse().forEach((f, i) => {
      const key = `${f.at}|${f.agent}|${f.to}`;
      if (seenFeed.has(key)) return;
      seenFeed.add(key);
      if (!first || (f.age != null && f.age < 90)) spark(f, first ? i * 0.25 : i * 0.12);
    });
    if (seenFeed.size > 2000) { const keep = [...seenFeed].slice(-800); seenFeed.clear(); keep.forEach((k) => seenFeed.add(k)); }
    feed(m, sk);
    markSelected();
    focus(focusOn);
    stats();
    approvals();
    if (!fitted) { fit(); fitted = true; }
    paint(performance.now());
  }

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100; const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    return b === 1 ? one : many;
  }

  /* ---------------- the swarm and the sub-agents: positions that move with the time ---------------- */
  const HALO = 22;
  function bees(id, t) {
    const sw = (((scene.sk.agents || {})[String(id)] || {}).swarm) || {};
    if (!sw.on) return [];
    const live = (sw.bees || []);
    const cells = Math.max(sw.cells || 0, live.length, 6);
    const at = scene.lay.agents.get(id);
    const out = [];
    for (let j = 0; j < cells; j += 1) {
      const ang = (j / cells) * Math.PI * 2 + t * 0.14 + hash(`b${id}`) * 6.28;
      const r = 40 + (j % 3) * 8;
      const bee = live[j];
      out.push({ x: at.x + Math.cos(ang) * r, y: at.y + Math.sin(ang) * r, ix: at.x + Math.cos(ang) * HALO, iy: at.y + Math.sin(ang) * HALO,
        bee, live: bee && bee.live, j });
    }
    return out;
  }
  function subs(id) {
    const list = (((scene.sk.agents || {})[String(id)] || {}).subs) || [];
    const at = scene.lay.agents.get(id);
    return list.map((s, j) => {
      const ang = -Math.PI / 2 + (j - (list.length - 1) / 2) * 0.55;
      const r = 50 + (j % 2) * 12;
      return { ...s, x: at.x + Math.cos(ang) * r, y: at.y + Math.sin(ang) * r, j };
    });
  }

  /* ---------------- the sparks ---------------- */
  function spark(f, delay = 0, faint = false) {
    if (STILL || !scene) return;
    const start = performance.now() / 1000 + delay;
    const id = Number(f.agent);
    let path = null; let tint = [255, 255, 255];
    if (String(f.to).startsWith('agent:')) {
      const other = agentOf(f.to);
      const h = scene.list.find((x) => x.kind === 'team' && x.main && ((x.agent === id && x.other === other) || (x.agent === other && x.other === id)));
      if (h) { path = () => h.p; tint = h.tint; }
    } else if (/^(swarm|workers):/.test(String(f.to))) {
      const swarm = String(f.to).startsWith('swarm');
      tint = swarm ? ORANGE : BLUE;
      const pick = hash(`${f.at}${f.to}`);
      path = (t) => {
        const at = scene.lay.agents.get(id); if (!at) return null;
        const list = swarm ? bees(id, t).filter((b) => b.bee) : subs(id);
        const b = list.length ? list[Math.floor(pick * list.length) % list.length] : null;
        if (!b) return null;
        return [at.x, at.y, at.x + (b.x - at.x) * 0.3, at.y + (b.y - at.y) * 0.3, at.x + (b.x - at.x) * 0.7, at.y + (b.y - at.y) * 0.7, b.x, b.y];
      };
    } else {
      const h = scene.list.find((x) => x.kind === 'use' && x.main && x.agent === id && x.node === f.to);
      if (h) { path = () => h.p; tint = h.tint; }
    }
    if (!path) return;
    if (sparks.length > 500) sparks.shift();
    sparks.push({ path, tint, start, dur: faint ? 2.6 : 1.5 + hash(f.at) * 0.6, faint, back: !!f.back });
  }

  /* ---------------- painting ---------------- */
  let focusOn = null; let litAgents = null; let litNodes = null;
  function hairLit(h) {
    if (!focusOn) return null;
    if (focusOn.agent != null) return h.agent === focusOn.agent || h.other === focusOn.agent;
    if (focusOn.node) return h.node === focusOn.node;
    return false;
  }

  function stroke(p, color, width) {
    ctx.strokeStyle = color; ctx.lineWidth = width;
    ctx.beginPath(); ctx.moveTo(p[0], p[1]); ctx.bezierCurveTo(p[2], p[3], p[4], p[5], p[6], p[7]); ctx.stroke();
  }

  function glow(x, y, r, c, a) {
    const g = ctx.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, rgba(c, a)); g.addColorStop(1, rgba(c, 0));
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill();
  }

  function dot(x, y, r, c, a) { ctx.fillStyle = rgba(c, a); ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.fill(); }

  function paint(ms) {
    if (!scene) return;
    const dpr = window.devicePixelRatio || 1;
    const w = scroll.clientWidth; const h = scroll.clientHeight;
    if (sky.width !== Math.round(w * dpr) || sky.height !== Math.round(h * dpr)) {
      sky.width = Math.round(w * dpr); sky.height = Math.round(h * dpr); sky.style.width = `${w}px`; sky.style.height = `${h}px`;
    }
    const t = STILL ? 0 : ms / 1000;
    const k = view.k; const px = 1 / k;                    // one screen pixel in the field's units
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, sky.width, sky.height);
    ctx.setTransform(dpr * k, 0, 0, dpr * k, dpr * view.x, dpr * view.y);
    ctx.globalCompositeOperation = 'lighter';
    ctx.lineCap = 'round';
    const { lay, list, m } = scene;
    const focused = Boolean(focusOn);

    // 1. the hairs: every dependency, breathing; the fresh ones brighter and pulsing
    for (const hr of list) {
      const lit = hairLit(hr);
      const breathe = 0.78 + 0.22 * Math.sin(t * 0.7 + hr.phase);
      let a = hr.base * breathe;
      if (hr.live) a = Math.max(a, 0.36 + 0.22 * Math.sin(t * 3.1 + hr.phase));
      if (focused) a = lit ? Math.min(0.95, a * 2.4 + 0.12) : a * 0.1;
      if (hr.kind === 'team') {
        if (hr.invited) { ctx.setLineDash([5 * px, 7 * px]); ctx.lineDashOffset = -t * 24 * px; }
        stroke(hr.p, rgba(hr.tint, a), (hr.main ? 1.3 : 0.7) * px);
        if (hr.invited) ctx.setLineDash([]);
      } else {
        stroke(hr.p, rgba(hr.tint, a), (hr.live ? 0.85 : 0.6) * px);
      }
      // the living hairs fire a spark of their own every few seconds; the quieter ones of the day — now and then
      if (!STILL && hr.main && t >= hr.next) {
        const fresh = hr.live; const day = hr.age != null && hr.age < 3600;
        if (fresh || day) sparks.push({ path: () => hr.p, tint: hr.tint, start: t, dur: hr.kind === 'team' ? 2.2 : 1.6 + hash(hr.phase) * 0.8,
          faint: !fresh, back: hr.kind === 'team' && hash(t) > 0.5 });
        hr.next = t + (fresh ? 2.2 + hash(hr.phase + t) * 2.6 : 12 + hash(hr.phase + t) * 18);
        if (!fresh && !day) hr.next = Infinity;
      }
    }

    // 4. the sparks: a bright head and a fading tail running down the hair
    const now = t;
    sparks = sparks.filter((s) => now < s.start + s.dur);
    for (const s of sparks) {
      if (now < s.start) continue;
      const p = s.path(now); if (!p) continue;
      let u = (now - s.start) / s.dur; if (s.back) u = 1 - u;
      const head = pointOn(p, u);
      const a = s.faint ? 0.5 : 1;
      for (let j = 6; j >= 1; j -= 1) {
        const q = pointOn(p, Math.max(0, Math.min(1, u - (s.back ? -1 : 1) * j * 0.012)));
        dot(q[0], q[1], (1.6 - j * 0.15) * px, s.tint, a * (0.5 - j * 0.07));
      }
      glow(head[0], head[1], 7 * px, s.tint, 0.55 * a);
      dot(head[0], head[1], 1.7 * px, [255, 255, 255], 0.95 * a);
    }

    // a clear sky around every star, as on the posters: the hairs fade before they reach it
    ctx.globalCompositeOperation = 'source-over';
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const g = ctx.createRadialGradient(at.x, at.y, 0, at.x, at.y, 30);
      g.addColorStop(0, 'rgba(0,0,0,.92)'); g.addColorStop(0.55, 'rgba(0,0,0,.7)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(at.x, at.y, 30, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalCompositeOperation = 'lighter';

    // 2. the sub-agents: small blue satellites, a dashed hair to their agent and a hair of their own to their model
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const lit = !focused || (focusOn.agent === id);
      for (const s of subs(id)) {
        const pulse = s.live ? 0.6 + 0.4 * Math.sin(t * 4 + s.j) : 0.45;
        ctx.setLineDash([2 * px, 3 * px]);
        stroke([at.x, at.y, at.x, at.y, s.x, s.y, s.x, s.y], rgba(BLUE, (lit ? 0.55 : 0.08) * pulse), 0.8 * px);
        ctx.setLineDash([]);
        const mdl = scene.modelByName.get(s.model);
        if (mdl) stroke([s.x, s.y, s.x + (mdl.x - s.x) * 0.5, s.y, mdl.x + (s.x - mdl.x) * 0.3, mdl.y, mdl.x, mdl.y], rgba(BLUE, (lit ? 0.22 : 0.04) * pulse), 0.6 * px);
        glow(s.x, s.y, 9, BLUE, (lit ? 0.35 : 0.06) * pulse);
        ctx.save(); ctx.translate(s.x, s.y); ctx.rotate(Math.PI / 4);
        ctx.fillStyle = rgba(BLUE, lit ? 0.95 : 0.25); ctx.fillRect(-2.2, -2.2, 4.4, 4.4); ctx.restore();
      }
    }

    // 3. the swarm: an orange halo, rays to every cell, the bees on them, each bee's hair to the model it asks
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const list2 = bees(id, t); if (!list2.length) continue;
      const lit = !focused || focusOn.agent === id;
      const dim = lit ? 1 : 0.12;
      const beat = 0.65 + 0.35 * Math.sin(t * 2.4 + id);
      glow(at.x, at.y, HALO + 22, ORANGE, 0.26 * beat * dim);
      ctx.strokeStyle = rgba(ORANGE, 0.75 * beat * dim); ctx.lineWidth = 1.3 * px;
      ctx.beginPath(); ctx.arc(at.x, at.y, HALO, 0, Math.PI * 2); ctx.stroke();
      ctx.strokeStyle = rgba(ORANGE, 0.3 * beat * dim); ctx.lineWidth = 0.7 * px;
      ctx.beginPath(); ctx.arc(at.x, at.y, HALO + 5, 0, Math.PI * 2); ctx.stroke();
      for (const b of list2) {
        const ray = b.bee ? (b.live ? 0.55 + 0.4 * Math.sin(t * 5 + b.j * 1.7) : 0.4) : 0.13;
        ctx.strokeStyle = rgba(ORANGE, ray * dim); ctx.lineWidth = (b.bee ? 0.9 : 0.6) * px;
        ctx.beginPath(); ctx.moveTo(b.ix, b.iy); ctx.lineTo(b.x, b.y); ctx.stroke();
        if (b.bee) {
          glow(b.x, b.y, 8, ORANGE, 0.5 * ray * dim);
          dot(b.x, b.y, 2.1, [255, 196, 120], dim);
          const mdl = scene.modelByName.get(b.bee.model);
          if (mdl) stroke([b.x, b.y, b.x + (mdl.x - b.x) * 0.5, b.y - 20, mdl.x + (b.x - mdl.x) * 0.3, mdl.y, mdl.x, mdl.y], rgba(ORANGE, (b.live ? 0.2 : 0.08) * dim), 0.55 * px);
        } else dot(b.x, b.y, 1.1, ORANGE, 0.35 * dim);
      }
    }

    // 5. the dependencies: a dot each, the bigger the more it is used, a heartbeat while it is used now
    for (const n of lay.nodes.values()) {
      const lit = !focused || (litNodes && litNodes.has(n.id));
      const r = Math.min(4.2, 1.7 + Math.sqrt(n.w || 0) * 0.16);
      const c = tintOf(n.group);
      if (n.live) glow(n.x, n.y, 10 + 3 * Math.sin(t * 3 + n.x), c, lit ? 0.4 : 0.05);
      dot(n.x, n.y, r, c, lit ? 0.95 : 0.2);
    }

    // 6. the agents: a white star with its glow, the colour of its state around it
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const lit = !focused || (litAgents && litAgents.has(id));
      const p = m.who.get(id); const mm = m.member.get(id);
      const cls = mm ? (STATE_CLS[mm.node.state] || 'gone') : dotOf(p);
      const gone = ['gone', 'off', 'nolend'].includes(cls);
      const dim = lit ? (gone ? 0.5 : 1) : 0.15;
      glow(at.x, at.y, 22, [255, 255, 255], 0.28 * dim * (p && p.window ? 1 : 0.6));
      dot(at.x, at.y, 4, [255, 255, 255], dim);
      const sc = STATE_RGB[cls] || (cls === 'free' ? [120, 220, 140] : cls === 'own' ? [143, 168, 216] : null);
      if (sc) {
        const blink = cls === 'invited' ? 0.4 + 0.6 * Math.abs(Math.sin(t * 3)) : 0.9;
        ctx.strokeStyle = rgba(sc, blink * dim); ctx.lineWidth = 1.2 * px;
        ctx.beginPath(); ctx.arc(at.x, at.y, 8, 0, Math.PI * 2); ctx.stroke();
      }
      if (mm) { ctx.strokeStyle = rgba(hex(mm.color), 0.6 * dim); ctx.lineWidth = 0.8 * px; ctx.beginPath(); ctx.arc(at.x, at.y, 12, 0, Math.PI * 2); ctx.stroke(); }
    }
    ctx.globalCompositeOperation = 'source-over';
  }

  let lastFrame = 0;
  function loop(ms) {
    if (!document.hidden && ms - lastFrame > 30) { lastFrame = ms; paint(ms); }
    if (!STILL) requestAnimationFrame(loop);
  }

  /* ---------------- the feed: what the department does right now ---------------- */
  function ago(s) {
    if (s == null) return '';
    if (s < 60) return `${Math.max(1, s)} с`;
    if (s < 3600) return `${Math.floor(s / 60)} мин`;
    return `${Math.floor(s / 3600)} ч`;
  }
  function feed(m, sk) {
    if (!feedEl) return;
    const list = (sk.feed || []).slice(0, 8);
    const name = (id) => ((m.who.get(Number(id)) || {}).name || `агент ${id}`);
    feedEl.innerHTML = list.length ? `<b>Сейчас в отделе</b><ol>${list.map((f) => {
      const text = String(f.to).startsWith('agent:') ? `команда → ${name(agentOf(f.to))}` : f.text;
      return `<li data-agent="${f.agent}" class="${f.age != null && f.age < 120 ? 'is-fresh' : ''}"><time>${ago(f.age)}</time><span><em>${esc(name(f.agent))}</em> → ${esc(text)}</span></li>`;
    }).join('')}</ol>` : '<b>Сейчас в отделе</b><p>за сутки тихо</p>';
    feedEl.hidden = false;
  }
  if (feedEl) {
    feedEl.addEventListener('pointerover', (e) => { const li = e.target.closest('li[data-agent]'); if (li) focus({ agent: Number(li.dataset.agent) }); });
    feedEl.addEventListener('pointerleave', () => focus(pinned()));
  }

  /* ---------------- hover: one agent or one dependency lights its hairs, the rest goes dark ---------------- */
  function focus(target) {
    focusOn = target || null;
    litAgents = null; litNodes = null;
    if (focusOn && scene) {
      litAgents = new Set(); litNodes = new Set();
      for (const h of scene.list) {
        if (!hairLit(h)) continue;
        litAgents.add(h.agent); if (h.other != null) litAgents.add(h.other); if (h.node) litNodes.add(h.node);
      }
      if (focusOn.agent != null) litAgents.add(focusOn.agent);
      if (focusOn.node) litNodes.add(focusOn.node);
      if (focusOn.node && /^model:/.test(focusOn.node)) {   // the bees and the sub-agents that ask this model
        const n = scene.lay.nodes.get(focusOn.node);
        for (const [id, a] of Object.entries(scene.sk.agents || {})) {
          if ([...((a.swarm || {}).bees || []), ...(a.subs || [])].some((b) => n && b.model === n.name)) litAgents.add(Number(id));
        }
      }
    }
    canvas.classList.toggle('has-focus', Boolean(focusOn));
    canvas.querySelectorAll('.a2a-agent').forEach((el) => el.classList.toggle('is-lit', Boolean(litAgents && litAgents.has(Number(el.dataset.agent)))));
    canvas.querySelectorAll('.a2a-node').forEach((el) => el.classList.toggle('is-lit', Boolean(litNodes && litNodes.has(el.dataset.node))));
    if (STILL) paint(0);
  }
  canvas.addEventListener('pointerover', (e) => {
    const a = e.target.closest('.a2a-agent'); const n = e.target.closest('.a2a-node');
    if (a) focus({ agent: Number(a.dataset.agent) }); else if (n) focus({ node: n.dataset.node });
  });
  canvas.addEventListener('pointerout', (e) => {
    const from = e.target.closest('.a2a-agent,.a2a-node');
    if (from && !(e.relatedTarget && from.contains(e.relatedTarget))) focus(pinned());
  });
  // what the inspector shows stays lit while the mouse is elsewhere
  function pinned() {
    if (!selected || insp.hidden) return null;
    if (selected.kind === 'node') return { node: selected.id };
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
    if (STILL) paint(0);
  }

  function zoomAt(k, cx, cy) {
    const nk = Math.max(0.2, Math.min(3, k));
    view.x = cx - (cx - view.x) * (nk / view.k); view.y = cy - (cy - view.y) * (nk / view.k); view.k = nk; apply();
  }

  function fit() {
    const w = Number(canvas.dataset.w) || 800; const h = Number(canvas.dataset.h) || 600;
    const r = scroll.getBoundingClientRect();
    const room = r.width - (insp.hidden ? 0 : 430);
    const k = Math.max(0.2, Math.min(1.15, Math.min((room - 40) / w, (r.height - 40) / h)));
    view = { k, x: Math.max(16, (room - w * k) / 2), y: Math.max(12, (r.height - h * k) / 2) };
    apply();
  }

  scroll.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = scroll.getBoundingClientRect();
    zoomAt(view.k * (e.deltaY < 0 ? 1.1 : 1 / 1.1), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  let pan = null;
  scroll.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.a2a-agent,.a2a-node,button,a,form')) return;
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
      : selected.kind === 'node' ? `.a2a-node[data-node="${CSS.escape(selected.id)}"]` : `[data-agent="${selected.id}"]`;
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

  function agentSky(id) {
    const a = (skyOf().agents || {})[String(id)];
    if (!a) return '';
    const uses = (skyOf().uses || []).filter((u) => u.a === `agent:${id}` && u.w > 0).sort((x, y) => y.w - x.w);
    const nodes = new Map((skyOf().nodes || []).map((n) => [n.id, n]));
    const groups = new Map((skyOf().groups || []).map((g) => [g.key, g.name]));
    const rows = uses.slice(0, 24).map((u) => {
      const n = nodes.get(u.b) || { name: u.b, group: '' };
      return `<div class="org-insp-row"><i class="dot" style="background:${rgba(tintOf(n.group), 1)}"></i><div class="main"><b>${esc(n.name)}</b>
        <small>${esc(groups.get(n.group) || '')}${u.role ? ' · ' + esc(u.role) : ''} · ${u.w} ${plural(u.w, 'обмен', 'обмена', 'обменов')}${u.live ? ' · сейчас' : ''}</small></div></div>`;
    }).join('');
    const sw = a.swarm || {};
    const bee = (sw.bees || []);
    const swarm = sw.on ? `<section class="org-insp-section"><h4>Рой <span>сот ${sw.cells || 0} · разом ${sw.at || 0}</span></h4>
      ${bee.length ? `<div class="org-insp-list">${bee.map((b) => `<div class="org-insp-row"><i class="dot" style="background:#ff8a1f"></i><div class="main"><b>пчела · ${esc(b.model)}</b><small>${b.w} ${plural(b.w, 'запрос', 'запроса', 'запросов')}${b.live ? ' · работает сейчас' : ''}</small></div></div>`).join('')}</div>` : '<div class="org-insp-empty">рой включён, пчёлы сейчас не летают</div>'}</section>` : '';
    const sub = (a.subs || []).length ? `<section class="org-insp-section"><h4>Субагенты <span>за полчаса</span></h4><div class="org-insp-list">${a.subs.map((b) => `<div class="org-insp-row"><i class="dot" style="background:#6ed6ff"></i><div class="main"><b>исполнитель · ${esc(b.model)}</b><small>${b.w} ${plural(b.w, 'запрос', 'запроса', 'запросов')}${b.live ? ' · работает сейчас' : ''}</small></div></div>`).join('')}</div></section>` : '';
    return `<section class="org-insp-section"><h4>Зависимости <span>за сутки</span></h4>${rows ? `<div class="org-insp-list">${rows}</div>` : '<div class="org-insp-empty">за сутки обращений не было</div>'}</section>${swarm}${sub}`;
  }

  function open(sel) {
    selected = sel;
    const who = people();
    let html = '';
    if (sel.kind === 'node') {
      const sk = skyOf();
      const n = (sk.nodes || []).find((x) => x.id === sel.id);
      if (!n) return close();
      const g = (sk.groups || []).find((x) => x.key === n.group) || {};
      const links = (sk.uses || []).filter((l) => l.b === n.id && l.w > 0).sort((a, b) => b.w - a.w);
      const rows = links.length ? `<div class="org-insp-list">${links.map((l) => {
        const p = who.get(agentOf(l.a)) || {};
        return `<div class="org-insp-row"><i class="dot" style="background:${rgba(tintOf(n.group), 1)}"></i><div class="main"><b>${esc(p.name || l.a)}</b>
          <small>${l.role ? esc(l.role) + ' · ' : ''}${l.w} ${plural(l.w, 'обмен', 'обмена', 'обменов')}${l.live ? ' · идёт сейчас' : l.last ? ' · последний в ' + esc(String(l.last).slice(11, 16)) : ''}</small></div></div>`;
      }).join('')}</div>` : '<div class="org-insp-empty">за сутки обращений не было</div>';
      html = head(n.name, `${g.name || ''}${n.hint && n.hint !== n.name ? ' · ' + n.hint : ''}`, 3, [[n.live ? 'ok' : '', n.live ? 'обмен идёт сейчас' : 'тихо'], ['', `${n.w} за ${(board.flows || {}).hours || 24} ч`]], rgba(tintOf(n.group), 1))
        + `<div class="org-insp-body"><section class="org-insp-section"><h4>Кто от этого зависит <span>за сутки</span></h4>${rows}</section></div>`;
    } else if (sel.kind === 'agent') {
      const p = who.get(Number(sel.id));
      if (!p) return close();
      html = head(p.name, `${p.agent} · ${p.person} · ${p.department}`, p.agent_id, [p.free ? ['ok', 'свободен'] : ['', p.why]])
        + `<div class="org-insp-body">${agentSky(p.agent_id)}${personSection(p)}</div>`;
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
        ${n ? agentSky(n.agent_id) : ''}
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
    const nd = e.target.closest('.a2a-node');
    if (nd) return open({ kind: 'node', id: nd.dataset.node });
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
      // the age of a hair grows every second — it is not a change worth rebuilding the field for
      const sig = (b) => JSON.stringify(b, (k, v) => (k === 'age' ? undefined : v));
      const changed = sig(next) !== sig(board);
      board = next;
      if (liveChip) liveChip.classList.remove('is-off');
      if (changed) {
        const keep = { ...view };
        draw();
        view = keep; apply();
        // the inspector is rebuilt only when nobody is editing in it
        if (selected && !insp.hidden && !insp.contains(document.activeElement) && !insp.dataset.dirty) open(selected);
      } else feed(scene.m, skyOf());
    } catch (err) {
      if (liveChip) { liveChip.classList.add('is-off'); liveChip.title = `Связь с картой потеряна: ${err.message}`; }
    }
  }
  draw();
  if (selected) open({ kind: 'mission', id: selected.id, mission: selected.id });
  window.addEventListener('resize', () => { fit(); paint(performance.now()); });
  if (!STILL) requestAnimationFrame(loop);
  setInterval(refresh, 3000);
})();
