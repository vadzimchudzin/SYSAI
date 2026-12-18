/* SYSAI · A2A — the live map of the department. A black field; every agent of the department stands in the middle, and
   from it the finest hairlines go to everything it depends on, by name: each MCP tool it called (the server, the team,
   the hub, the files, the memory, Telegram) on the left; each model of the gateway, each bank of the memory, each skill
   of the hub, each folder of the storage on the right; agent ↔ agent threads (tasks, statuses, reports) join the agents
   in red. An agent that runs its swarm wears an orange contour, its parallel streams sit on thin orange rays and hang on
   their own lines to the model they ask; the sub-agents (Hermes delegate_task) are small satellites with lines of their
   own. A thread pulses each time the exchange happens: the page asks /agents/a2a/pulse every second for the new lines
   of the journal, and repaints the whole field from /agents/a2a/live every few seconds.
   Hover an agent — its threads brighten, the rest dims, and its log opens; click — the inspector. */
(() => {
  'use strict';
  const scroll = document.getElementById('a2a-scroll');
  const canvas = document.getElementById('a2a-canvas');      // the HTML layer: names, labels (zoomed by CSS)
  const sky = document.getElementById('a2a-sky');            // the lines, the agents, the pulses (drawn in screen space)
  const insp = document.getElementById('a2a-inspector');
  const toastEl = document.getElementById('a2a-toast');
  const feedEl = document.querySelector('[data-a2a-feed]');
  const logEl = document.querySelector('[data-a2a-hover-log]');
  if (!scroll || !canvas || !sky) return;
  const ctx = sky.getContext('2d');
  const meta = JSON.parse(document.getElementById('a2a-meta').textContent || '{}');
  let board = JSON.parse(document.getElementById('a2a-board').textContent || '{}');
  const ME = meta.me || {};
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  const initials = (name) => String(name || '?').split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0]).join('').toUpperCase();
  function avatar(name, photo, large = false) {
    const image = photo ? `<img src="${esc(photo)}" alt="" draggable="false">` : '';
    return `<span class="a2a-ava${large ? ' lg' : ''}" aria-hidden="true">${esc(initials(name))}${image}</span>`;
  }
  // The map and the inspector are both rebuilt live. Leave the initials if a photo is no longer available.
  document.addEventListener('error', (e) => {
    if (e.target.matches?.('.a2a-ava img')) e.target.remove();
  }, true);
  const KIND_RU = { ask: 'запрос помощи', invite: 'приглашение', join: 'подключение', decline: 'отказ', assign: 'поручение', report: 'отчёт',
    note: 'заметка', ask_status: 'запрос статуса', recalled: 'отозван', left: 'выход', leave: 'выход', leader: 'ведущий', done: 'завершено',
    stop: 'остановка', approval: 'одобрение', approved: 'одобрено' };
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

  /* ---------------- the palette: signal colours, one per kind of dependency ---------------- */
  const COLOR = { sysai: [168, 172, 178], a2a: [255, 59, 48], hub: [52, 199, 89], skill: [52, 199, 89], files: [10, 132, 255],
    folder: [10, 132, 255], memory: [255, 214, 10], bank: [255, 214, 10], swarm: [255, 122, 0], telegram: [42, 171, 238],
    model: [228, 230, 235], sub: [200, 200, 200] };
  const RED = COLOR.a2a; const ORANGE = COLOR.swarm; const SUBC = COLOR.sub;
  const colorOf = (g) => COLOR[g] || [220, 220, 220];
  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${Math.max(0, Math.min(1, a)).toFixed(3)})`;
  const css = (g) => rgba(colorOf(g), 1);
  const hash = (v) => { let h = 2166136261; for (const ch of String(v)) { h ^= ch.charCodeAt(0); h = Math.imul(h, 16777619); } return (h >>> 0) / 4294967295; };
  const skyOf = () => (board.flows || {}).map || { groups: [], nodes: [], uses: [], agents: {}, feed: [], logs: {} };

  /* ---------------- the marks: minimal line icons (16×16, stroke) ---------------- */
  const ICON_PATH = {
    sysai: '<rect x="2.5" y="2.5" width="11" height="4.5" rx="1"/><rect x="2.5" y="9" width="11" height="4.5" rx="1"/><path d="M5 4.75h.01M5 11.25h.01"/>',
    a2a: '<circle cx="4" cy="8" r="2.2"/><circle cx="12" cy="8" r="2.2"/><path d="M6.2 8h3.6"/>',
    hub: '<rect x="2.5" y="2.5" width="4.5" height="4.5"/><rect x="9" y="2.5" width="4.5" height="4.5"/><rect x="2.5" y="9" width="4.5" height="4.5"/><rect x="9" y="9" width="4.5" height="4.5"/>',
    skill: '<path d="M9.2 1.8 4 9h4l-1.2 5.2L12 7H8z"/>',
    files: '<path d="M4 1.8h5l3 3v9.4H4z"/><path d="M9 1.8v3h3"/>',
    folder: '<path d="M1.8 4h4.6l1.5 1.6h6.3v7.6H1.8z"/>',
    memory: '<ellipse cx="8" cy="3.6" rx="5" ry="1.8"/><path d="M3 3.6v8.8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8V3.6"/><path d="M3 8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8"/>',
    bank: '<ellipse cx="8" cy="3.6" rx="5" ry="1.8"/><path d="M3 3.6v8.8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8V3.6"/><path d="M3 8c0 1 2.2 1.8 5 1.8s5-.8 5-1.8"/>',
    swarm: '<path d="M8 1.8l5.4 3.1v6.2L8 14.2l-5.4-3.1V4.9z"/><circle cx="8" cy="8" r="1.4"/>',
    telegram: '<path d="M14.2 2.2 1.8 7.1l4.3 1.6 6.1-4.3-4.8 5.3.3 4.1 2.1-2.8 3 2.2z"/>',
    model: '<rect x="4" y="4" width="8" height="8" rx="1"/><path d="M6.3 1.8V4M9.7 1.8V4M6.3 12v2.2M9.7 12v2.2M1.8 6.3H4M1.8 9.7H4M12 6.3h2.2M12 9.7h2.2"/>',
    sub: '<rect x="5.3" y="5.3" width="5.4" height="5.4"/><path d="M8 1.8v3.5M8 10.7v3.5"/>',
  };
  const icon = (g, cls = 'a2a-ico') => `<svg class="${cls}" viewBox="0 0 16 16" style="color:${css(g)}" aria-hidden="true">${ICON_PATH[g] || ICON_PATH.sysai}</svg>`;
  const groupOfNode = (id) => { const n = scene && scene.lay.nodes.get(id); return n ? n.group : null; };

  /* ---------------- the model: people by id, who works with whom ---------------- */
  function people() {
    const out = new Map();
    for (const [dept, list] of Object.entries(board.groups || {})) for (const p of list) out.set(p.agent_id, { ...p, department: dept });
    return out;
  }

  // Who stands on the field: every agent of the board, a team together (the leading agent first, then its branch)
  function model() {
    const who = people();
    const order = [];
    const member = new Map();       // agent_id → { node, mission }
    const seen = new Set();
    (board.missions || []).forEach((m) => {
      const nodes = (m.nodes || []).filter((n) => n.state !== 'declined');
      const kids = new Map();
      for (const n of nodes) { const k = n.parent || 0; if (!kids.has(k)) kids.set(k, []); kids.get(k).push(n); }
      const walk = (n) => {
        if (!seen.has(n.agent_id)) { seen.add(n.agent_id); order.push(n.agent_id); }
        // the membership the agent stands in: the work it holds wins over an approval that only waits
        const rank = (st) => (['leader', 'working', 'invited'].includes(st) ? 2 : st === 'approval' ? 1 : 0);
        const had = member.get(n.agent_id);
        if (!had || rank(n.state) > rank(had.node.state)) member.set(n.agent_id, { node: n, mission: m });
        for (const c of kids.get(n.id) || []) walk(c);
      };
      const leader = nodes.find((n) => n.state === 'leader');
      if (leader) walk(leader);
      for (const n of nodes) if (!seen.has(n.agent_id)) walk(n);
    });
    const rest = [...who.values()].filter((p) => !seen.has(p.agent_id))
      .sort((a, b) => (Boolean(b.ai) - Boolean(a.ai)) || (a.department || '').localeCompare(b.department || '') || (b.free - a.free) || a.name.localeCompare(b.name));
    for (const p of rest) order.push(p.agent_id);
    for (const id of order) if (!who.has(id)) {
      const mm = member.get(id);
      if (mm) who.set(id, { agent_id: id, name: mm.node.name, agent: mm.node.agent, person: '', traits: {}, department: mm.mission.department || '', lend: true, window: true });
    }
    return { who, order, member };
  }

  /* ---------------- layout: the dependencies in columns on both sides, the agents in the middle ---------------- */
  const W = 2600;
  const TOP = 70;
  const ROW = 20;            // one dependency
  const HEAD = 30;           // a group's name
  const GAP = 24;
  const NODE_X = 560;        // the marks of the inner columns, from the edge
  const TALL = 1000;         // a column longer than this splits in two

  function layout(m, sk) {
    const byGroup = new Map();
    for (const n of sk.nodes || []) { if (!byGroup.has(n.group)) byGroup.set(n.group, []); byGroup.get(n.group).push(n); }
    const sides = { left: [], right: [] };
    for (const g of sk.groups || []) { const list = byGroup.get(g.key); if (list && list.length) sides[g.side === 'right' ? 'right' : 'left'].push({ ...g, list }); }
    const nodes = new Map(); const heads = []; let bottom = TOP + 640;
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
    // the agents: a calm grid between the two lists, a team side by side
    const n = m.order.length;
    const left = NODE_X + 320; const right = W - NODE_X - 320;
    const cols = Math.max(1, Math.min(4, Math.round(Math.sqrt(n * 0.9))));
    const rows = Math.max(1, Math.ceil(n / cols));
    const cw = (right - left) / cols;
    const rh = Math.max(200, Math.min(300, (bottom - TOP - 40) / rows));
    const top = TOP + Math.max(20, (bottom - TOP - rh * rows) / 2) + rh / 2;
    const agents = new Map();
    m.order.forEach((id, i) => {
      const r = Math.floor(i / cols); const c = r % 2 ? cols - 1 - (i % cols) : i % cols;   // a snake: the team stays together
      const shift = rows > 1 && r % 2 ? cw * 0.18 : 0;
      const x = left + cw * (c + 0.5) + shift + (hash(`x${id}`) - 0.5) * cw * 0.16;
      const y = top + r * rh + (hash(`y${id}`) - 0.5) * rh * 0.18;
      agents.set(id, { x: Math.round(x), y: Math.round(y) });
    });
    const height = Math.max(bottom + 40, top + rh * (rows - 1) + 200);
    return { width: W, height, agents, nodes, heads };
  }

  /* ---------------- the lines ---------------- */
  function pointOn(p, u) {
    const v = 1 - u; const a = v * v * v; const b = 3 * v * v * u; const c = 3 * v * u * u; const d = u * u * u;
    return [a * p[0] + b * p[2] + c * p[4] + d * p[6], a * p[1] + b * p[3] + c * p[5] + d * p[7]];
  }
  const agentOf = (key) => Number(String(key).split(':')[1]);
  const pairKey = (a, b) => `${a}|${b}`;

  // One dependency is a bundle of hairlines: they leave the agent as one, part in the middle and arrive level into the
  // list — the more exchanges, the more hairs (1…6).
  function hairs(m, lay, sk) {
    const out = [];
    for (const u of sk.uses || []) {
      if (u.kind === 'via') continue;   // a stream's or a sub-agent's model: its line starts at it, not at the agent
      const id = agentOf(u.a); const a = lay.agents.get(id); const b = lay.nodes.get(u.b);
      if (!a || !b) continue;
      const k = Math.max(1, Math.min(5, 1 + Math.floor(Math.log2(1 + (u.w || 0)) * 0.7)));
      const color = colorOf(b.group);
      const base = Math.min(0.3, 0.11 + Math.log2(1 + (u.w || 0)) * 0.03) * (b.group === 'model' ? 0.75 : 1);   // white adds up fastest
      const dx = b.x - a.x; const dy = b.y - a.y;
      const into = b.side === 'left' ? 1 : -1;     // the hair arrives level from the field's side
      for (let i = 0; i < k; i += 1) {
        const f = k === 1 ? 0 : i / (k - 1) - 0.5;
        const spread = f * Math.min(26, 6 + k * 3.5) + (hash(`${u.a}${u.b}${i}`) - 0.5) * 8;
        out.push({ kind: 'use', agent: id, node: u.b, key: pairKey(id, u.b), live: !!u.live, w: u.w || 0, color, base: base / Math.sqrt(k) * 1.15,
          main: i === Math.floor((k - 1) / 2), phase: hash(`${u.b}${id}${i}`) * 6.28,
          p: [a.x, a.y, a.x + dx * 0.42, a.y + dy * 0.12 + spread, b.x + into * Math.max(60, Math.abs(dx) * 0.38), b.y + f * 1.2, b.x, b.y + f * 1.2] });
      }
    }
    // agent ↔ agent: the team's threads, a gentle arc in red
    for (const l of (board.flows || {}).links || []) {
      if (l.kind !== 'a2a') continue;
      const from = agentOf(l.a); const to = agentOf(l.b);
      const a = lay.agents.get(from); const b = lay.agents.get(to);
      if (!a || !b) continue;
      const dx = b.x - a.x; const dy = b.y - a.y; const len = Math.hypot(dx, dy) || 1;
      const nx = -dy / len; const ny = dx / len;
      const bend = 30 + len * 0.18;
      const st = (m.member.get(to) || {}).node ? m.member.get(to).node.state : 'working';
      const k = Math.max(2, Math.min(4, 1 + Math.floor(Math.log2(1 + (l.w || 0)))));
      for (let i = 0; i < k; i += 1) {
        const f = i / (k - 1) - 0.5; const bb = bend + f * 10;
        out.push({ kind: 'team', agent: from, other: to, key: pairKey(from, `agent:${to}`), live: !!l.live || st === 'invited', w: l.w || 0,
          color: RED, base: 0.34, main: i === Math.floor((k - 1) / 2), invited: st === 'invited', phase: hash(`${from}-${to}${i}`) * 6.28,
          p: [a.x, a.y, a.x + dx * 0.25 + nx * bb, a.y + dy * 0.25 + ny * bb, b.x - dx * 0.25 + nx * bb, b.y - dy * 0.25 + ny * bb, b.x, b.y] });
      }
    }
    return out;
  }

  /* ---------------- the HTML layer: the names ---------------- */
  const STATE_CLS = { leader: 'lead', working: 'work', invited: 'invited', approval: 'approval', recalled: 'gone', left: 'gone', released: 'gone' };
  const STATE_RGB = { lead: [255, 255, 255], work: [52, 199, 89], invited: [255, 255, 255], approval: [255, 159, 10], free: [52, 199, 89] };
  const SALES_RGB = [91, 141, 239];
  const TENDERS_LABEL = 'Коммерческий отдел · Тендеры';
  const agentLabel = (p, doing) => `${p.name}${p.tenders ? ' · ' + TENDERS_LABEL : ''}: ${doing}`;
  const agentBadges = (p) => p && p.tenders ? [['tenders', 'Тендеры']] : [];

  function personLine(p) {
    if (!p) return '';
    if (p.mission) return 'в совместной работе';
    if (p.free) return 'свободен';
    return p.why || '';
  }

  function dotOf(p) {
    if (!p) return 'off';
    if (p.mission) return 'work';
    if (p.free) return 'free';
    if (p.own_busy || /владел/.test(p.why || '')) return 'own';
    if (!p.lend) return 'nolend';
    return 'off';
  }

  // What the agent does now: the line of its team, or the last line of its log
  function doingOf(id, n, p) {
    if (n && n.doing) return n.doing;
    const last = (logs.get(id) || []).find((f) => !STREAM.has(f.group));
    if (last && ageNow(last) < 300) return last.text;
    if (n) return n.state === 'invited' ? 'приглашён' : n.state === 'approval' ? 'ждёт одобрения' : (n.state_ru || '');
    return personLine(p);
  }

  function agentHtml(m, lay, id, sk) {
    const p = m.who.get(id); const at = lay.agents.get(id);
    const mm = m.member.get(id);
    const n = mm && mm.node;
    const cls = n ? (STATE_CLS[n.state] || 'gone') : dotOf(p);
    const lead = n && n.state === 'leader';
    const own = (sk.agents || {})[String(id)] || {};
    const sw = own.swarm || {};
    const doing = doingOf(id, n, p);
    const tasks = n && n.tasks && n.tasks.all ? `<em class="a2a-k" title="задачи: выполнено из всех">задачи ${n.tasks.done}/${n.tasks.all}</em>` : '';
    const asked = n && n.status_asked ? '<em class="a2a-k warn">запрос статуса</em>' : '';
    const streams = (sw.bees || []).filter((b) => b.live).length;
    const extra = [lead ? '<em class="a2a-k">ведущий</em>' : '', tasks, asked,
      sw.on ? `<em class="a2a-k swarm" title="рой: потоков сейчас / ячеек, одновременно ${sw.at || 0}">рой ${streams}/${sw.cells || 0}</em>` : '',
      (own.subs || []).length ? `<em class="a2a-k" title="субагенты за последние 30 минут">субагенты ${(own.subs || []).length}</em>` : ''].join('');
    const key = n ? `data-member="${n.id}" data-mission="${mm.mission.id}"` : '';
    if (p.ai) {   // Сияй: her picture in the star, the line of what she does, the model she thinks with
      const pic = p.photo ? `<img src="${esc(p.photo)}" alt="">` : `<span>${esc(p.initials || 'С')}</span>`;
      return `<div class="a2a-agent is-ai is-work" data-agent="${id}" style="left:${at.x - 130}px;top:${at.y - 18}px" tabindex="0" role="button" aria-label="${esc(p.name)}: ${esc(p.doing)}">
      <div class="a2a-ai-star">${pic}</div>
      <div class="a2a-name"><b>${esc(p.name)}</b></div>
      <div class="a2a-sub">ИИ-сотрудница${p.tier_ru ? ' · ' + esc(p.tier_ru) : ''}</div>
      <div class="a2a-doing" data-doing title="${esc(p.doing)}">${esc(p.doing)}</div>
    </div>`;
    }
    const badge = p.tenders ? `<em class="a2a-k tenders" title="${TENDERS_LABEL}">Тендеры</em>` : '';
    return `<div class="a2a-agent is-${cls}${lead ? ' is-leader' : ''}${sw.on ? ' is-swarm' : ''}" data-agent="${id}" ${key} style="left:${at.x - 130}px;top:${at.y - 18}px" tabindex="0" role="button" aria-label="${esc(agentLabel(p, doing))}">
      <div class="a2a-name">${avatar(p.name, p.photo)}<b>${esc(p.name)}</b>${badge}</div>
      <div class="a2a-sub">${esc(p.department || '')}${p.person ? ' · ' + esc(p.person) : ''}</div>
      <div class="a2a-doing" data-doing title="${esc(doing)}">${esc(doing)}</div>${extra ? `<div class="a2a-ks">${extra}</div>` : ''}
    </div>`;
  }

  function nodeHtml(n) {
    const left = n.side === 'left';
    const pos = left ? `left:${n.x - 240}px` : `left:${n.x + 8}px`;
    const title = n.group === 'model' && n.hint ? n.hint : n.name;
    return `<button type="button" class="a2a-node g-${n.group}${n.live ? ' is-live' : ''} s-${n.side}" data-node="${esc(n.id)}" style="${pos};top:${n.y - 9}px;--c:${css(n.group)}" title="${esc(title)}">${left ? `<small>${n.w}</small><span>${esc(n.name)}</span>${icon(n.group)}` : `${icon(n.group)}<span>${esc(n.name)}</span><small>${n.w}</small>`}</button>`;
  }

  function headHtml(h) {
    const left = h.side === 'left';
    const pos = left ? `left:${h.x - 240}px;justify-content:flex-end` : `left:${h.x + 8}px`;
    return `<div class="a2a-ghead g-${h.key}" style="${pos};top:${h.y - 12}px;--c:${css(h.key)}" title="${esc(h.hint)}">${left ? `<small>${h.n}</small>${esc(h.name)}${icon(h.key)}` : `${icon(h.key)}${esc(h.name)}<small>${h.n}</small>`}</div>`;
  }

  /* ---------------- the activity: the logs of the agents, kept between the repaints ---------------- */
  const logs = new Map();            // agent_id → [item] newest first
  const seenItems = new Set();
  let cursor = null;
  let fetchedAt = performance.now();
  const STREAM = new Set(['swarm', 'sub']);
  // the streams of a swarm and the sub-agents speak many times a second: one row each, with how many times
  function collapse(list, n) {
    const out = []; const at = new Map();
    for (const f of list) {
      if (STREAM.has(f.group)) {
        const k = `${f.agent}|${f.group}|${f.to}|${f.text}`;
        if (at.has(k)) { at.get(k).n += 1; continue; }
        const row = { ...f, n: 1 }; at.set(k, row); out.push(row);
      } else out.push({ ...f, n: 1 });
      if (out.length >= n) break;
    }
    return out;
  }
  const times = (f) => (f.n > 1 ? ` ×${f.n}` : '');
  const ageNow = (it) => (it.age || 0) + (performance.now() - (it.seen || fetchedAt)) / 1000;

  function takeLogs(sk) {
    for (const [id, list] of Object.entries(sk.logs || {})) {
      const mine = logs.get(Number(id)) || [];
      const keys = new Set(mine.map((x) => x.key));
      const merged = list.filter((x) => !keys.has(x.key)).map((x) => ({ ...x, seen: performance.now() })).concat(mine)
        .sort((a, b) => String(b.at).localeCompare(String(a.at)) || String(b.key).localeCompare(String(a.key))).slice(0, 48);
      logs.set(Number(id), merged);
      for (const x of list) seenItems.add(x.key);
    }
  }

  /* ---------------- the scene ---------------- */
  let scene = null;
  const pulses = new Map();          // key of a bundle (agent|node) → the time of its last pulse
  const agentPulse = new Map();      // agent_id → the time of its last exchange
  let rayPulses = [];                // a stream's or a sub-agent's line: { agent, swarm, pick, start }

  function draw() {
    const m = model();
    const sk = skyOf();
    takeLogs(sk);
    if (!cursor && sk.cursor) cursor = sk.cursor;
    const lay = layout(m, sk);
    const list = hairs(m, lay, sk);
    canvas.querySelectorAll('.a2a-agent,.a2a-node,.a2a-ghead,.a2a-empty').forEach((el) => el.remove());
    const empty = m.order.length ? '' : `<div class="a2a-empty" style="left:${W / 2 - 200}px;top:${TOP + 200}px">Агентов пока нет. Подключите агента на странице «Агенты», и он появится здесь со всеми своими связями.</div>`;
    canvas.insertAdjacentHTML('beforeend', lay.heads.map(headHtml).join('') + [...lay.nodes.values()].map(nodeHtml).join('')
      + m.order.map((id) => agentHtml(m, lay, id, sk)).join('') + empty);
    canvas.style.width = `${lay.width}px`; canvas.style.height = `${lay.height}px`;
    canvas.dataset.w = lay.width; canvas.dataset.h = lay.height;
    canvas.classList.add('is-ready');
    scene = { m, sk, lay, list, modelByName: new Map() };
    for (const n of lay.nodes.values()) if (n.group === 'model') scene.modelByName.set(n.name, n);
    if (!draw.once) {   // the first paint: the exchanges of the last seconds pulse at once
      draw.once = true;
      (sk.feed || []).filter((f) => f.age != null && f.age < 8).reverse().forEach((f, i) => setTimeout(() => pulseOf(f), i * 120));
    }
    feed();
    markSelected();
    focus(focusOn);
    stats();
    approvals();
    aiPresence();
    if (!fitted) { fit(); fitted = true; }
    if (logFor != null) showLog(logFor);
    paint(performance.now());
  }

  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100; const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b > 1 && b < 5) return few;
    return b === 1 ? one : many;
  }

  /* ---------------- the swarm and the sub-agents: fixed places around the agent ---------------- */
  const HALO = 20;
  function streams(id) {
    const sw = (((scene.sk.agents || {})[String(id)] || {}).swarm) || {};
    if (!sw.on) return [];
    const live = (sw.bees || []);
    const cells = Math.max(sw.cells || 0, live.length, 6);
    const at = scene.lay.agents.get(id);
    const out = [];
    const turn = hash(`b${id}`) * 6.28;
    for (let j = 0; j < cells; j += 1) {
      const ang = (j / cells) * Math.PI * 2 + turn;
      const r = 38 + (j % 2) * 7;
      const s = live[j];
      out.push({ x: at.x + Math.cos(ang) * r, y: at.y + Math.sin(ang) * r, ix: at.x + Math.cos(ang) * HALO, iy: at.y + Math.sin(ang) * HALO,
        s, live: s && s.live, j });
    }
    return out;
  }
  function subs(id) {
    const list = (((scene.sk.agents || {})[String(id)] || {}).subs) || [];
    const at = scene.lay.agents.get(id);
    return list.map((s, j) => {
      const ang = -Math.PI / 2 + (j - (list.length - 1) / 2) * 0.5;
      const r = 52 + (j % 2) * 10;
      return { ...s, x: at.x + Math.cos(ang) * r, y: at.y + Math.sin(ang) * r, j };
    });
  }

  /* ---------------- a pulse: the thread of an exchange lights up and fades ---------------- */
  function pulseOf(f) {
    if (!scene) return;
    const t = performance.now() / 1000;
    const id = Number(f.agent);
    agentPulse.set(id, t);
    const to = String(f.to || '');
    if (/^(swarm|workers):/.test(to)) rayPulses.push({ agent: id, swarm: to.startsWith('swarm'), pick: hash(f.key || f.at), start: t });
    else if (to) {
      pulses.set(pairKey(id, to), t);
      if (to.startsWith('agent:')) pulses.set(pairKey(agentOf(to), `agent:${id}`), t);
    }
    if (rayPulses.length > 200) rayPulses = rayPulses.slice(-120);
    pop(id, f.group || groupOfNode(to));
  }

  // the mark of what the agent reached for, next to it, for a moment
  function pop(id, group) {
    if (STILL || !scene || !group) return;
    const at = scene.lay.agents.get(id); if (!at) return;
    const busy = canvas.querySelectorAll(`.a2a-pop[data-a="${id}"]`).length;
    if (busy > 3) return;
    const el = document.createElement('div');
    el.className = 'a2a-pop'; el.dataset.a = id;
    el.style.left = `${at.x + 16 + busy * 17}px`; el.style.top = `${at.y - 26}px`;
    el.innerHTML = icon(group === 'sub' ? 'sub' : group);
    canvas.appendChild(el);
    setTimeout(() => el.remove(), 1800);
  }

  const decay = (start, t, len = 2.4) => {
    if (start == null) return 0;
    const d = t - start;
    if (d < 0 || d > len) return 0;
    return Math.exp(-d * 2.2) * (0.7 + 0.3 * Math.cos(d * 9));   // a beat: bright, a second smaller beat, gone
  };

  /* ---------------- painting ---------------- */
  let focusOn = null; let litAgents = null; let litNodes = null;
  let stale = false;          // the board changed while someone worked in the inspector: rebuild it once they leave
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

  function ring(x, y, r, c, a, w) { ctx.strokeStyle = rgba(c, a); ctx.lineWidth = w; ctx.beginPath(); ctx.arc(x, y, r, 0, Math.PI * 2); ctx.stroke(); }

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
    const HAIR = 0.55 * px;                                 // a hairline on any zoom

    // 1. the threads: every dependency, still; a pulse runs through the whole bundle when the exchange happens
    for (const hr of list) {
      const lit = hairLit(hr);
      let a = hr.base * (hr.live ? 1.35 : 1);
      const beat = decay(pulses.get(hr.key), t);
      a += beat * 0.85;
      if (focused) a = lit ? Math.min(1, a * 2.1 + 0.14) : a * 0.32;
      const width = HAIR * (1 + beat * 1.6) * (hr.kind === 'team' && hr.main ? 1.25 : 1);
      if (hr.invited) { ctx.setLineDash([4 * px, 6 * px]); ctx.lineDashOffset = -t * 18 * px; }
      stroke(hr.p, rgba(hr.color, a), width);
      if (hr.invited) ctx.setLineDash([]);
      if (beat > 0.05 && hr.main) {   // where it arrives: a short ring on the mark of the dependency
        const end = pointOn(hr.p, 1);
        ring(end[0], end[1], (3 + (1 - beat) * 9) * px, hr.color, beat * 0.8, 0.8 * px);
      }
    }

    // a clear field around every agent: the lines fade before they reach it
    ctx.globalCompositeOperation = 'source-over';
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const g = ctx.createRadialGradient(at.x, at.y, 0, at.x, at.y, 24);
      g.addColorStop(0, 'rgba(0,0,0,.95)'); g.addColorStop(0.6, 'rgba(0,0,0,.6)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.fillStyle = g; ctx.beginPath(); ctx.arc(at.x, at.y, 24, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalCompositeOperation = 'lighter';
    rayPulses = rayPulses.filter((r) => t - r.start < 2.6);

    // 2. the sub-agents: small squares above the agent, a dashed line to it and a line of their own to their model
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const lit = !focused || (litAgents && litAgents.has(id));
      const list2 = subs(id); if (!list2.length) continue;
      const beats = rayPulses.filter((r) => r.agent === id && !r.swarm);
      for (const s of list2) {
        const beat = beats.reduce((mx, r) => (Math.floor(r.pick * list2.length) % list2.length === s.j ? Math.max(mx, decay(r.start, t)) : mx), 0);
        const base = (s.live ? 0.5 : 0.28) + beat * 0.6;
        const dim = lit ? 1 : 0.3;
        ctx.setLineDash([2 * px, 3 * px]);
        stroke([at.x, at.y, at.x, at.y, s.x, s.y, s.x, s.y], rgba(SUBC, base * dim), HAIR * (1 + beat));
        ctx.setLineDash([]);
        const mdl = scene.modelByName.get(s.model);
        if (mdl) stroke([s.x, s.y, s.x + (mdl.x - s.x) * 0.45, s.y, mdl.x - Math.max(60, Math.abs(mdl.x - s.x) * 0.38), mdl.y, mdl.x, mdl.y], rgba(SUBC, (0.12 + beat * 0.6) * dim), HAIR * (1 + beat));
        ctx.fillStyle = rgba(SUBC, (0.8 + beat * 0.2) * dim); ctx.fillRect(s.x - 2, s.y - 2, 4, 4);
      }
    }

    // 3. the swarm: an orange contour that breathes, thin rays to every cell, a line from each working stream to its model
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const cells = streams(id); if (!cells.length) continue;
      const lit = !focused || (litAgents && litAgents.has(id));    // a hovered model lights the streams that ask it
      const dim = lit ? 1 : 0.3;
      const breathe = 0.7 + 0.3 * Math.sin(t * 2.2 + id);
      const beats = rayPulses.filter((r) => r.agent === id && r.swarm);
      glow(at.x, at.y, HALO + 18, ORANGE, 0.22 * breathe * dim);
      ring(at.x, at.y, HALO, ORANGE, 0.85 * breathe * dim, 0.9 * px);
      ring(at.x, at.y, HALO + 4, ORANGE, 0.25 * breathe * dim, 0.5 * px);
      const working = cells.filter((c) => c.s);
      for (const c of cells) {
        const beat = c.s ? beats.reduce((mx, r) => (working.length && working[Math.floor(r.pick * working.length) % working.length] === c ? Math.max(mx, decay(r.start, t)) : mx), 0) : 0;
        const ray = c.s ? (c.live ? 0.5 + 0.25 * Math.sin(t * 3 + c.j) : 0.32) + beat * 0.5 : 0.12;
        ctx.strokeStyle = rgba(ORANGE, ray * dim); ctx.lineWidth = HAIR * (1 + beat * 1.4);
        ctx.beginPath(); ctx.moveTo(c.ix, c.iy); ctx.lineTo(c.x, c.y); ctx.stroke();
        if (c.s) {
          glow(c.x, c.y, 6, ORANGE, (0.35 + beat * 0.5) * dim);
          dot(c.x, c.y, 1.8, [255, 190, 120], dim);
          const mdl = scene.modelByName.get(c.s.model);
          if (mdl) stroke([c.x, c.y, c.x + (mdl.x - c.x) * 0.45, c.y, mdl.x - Math.max(60, Math.abs(mdl.x - c.x) * 0.38), mdl.y, mdl.x, mdl.y],
            rgba(ORANGE, ((c.live ? 0.2 : 0.08) + beat * 0.6) * dim), HAIR * (1 + beat));
        } else dot(c.x, c.y, 1, ORANGE, 0.3 * dim);
      }
    }

    // 4. the dependencies: a mark each, a short glow while it is used now
    for (const n of lay.nodes.values()) {
      const lit = !focused || (litNodes && litNodes.has(n.id));
      const c = colorOf(n.group);
      const r = Math.min(3.2, 1.5 + Math.sqrt(n.w || 0) * 0.12);
      if (n.live) glow(n.x, n.y, 7, c, lit ? 0.35 : 0.06);
      dot(n.x, n.y, r, c, lit ? 0.95 : 0.3);
    }

    // 5. the agents: a point with a soft glow, the state as a thin ring, a beat when it exchanges
    for (const id of m.order) {
      const at = lay.agents.get(id); if (!at) continue;
      const lit = !focused || (litAgents && litAgents.has(id));
      const p = m.who.get(id); const mm = m.member.get(id);
      const cls = mm ? (STATE_CLS[mm.node.state] || 'gone') : dotOf(p);
      const gone = ['gone', 'off', 'nolend'].includes(cls);
      const dim = lit ? (gone ? 0.5 : 1) : 0.3;
      const beat = decay(agentPulse.get(id), t);
      const accent = p && p.tenders ? SALES_RGB : [255, 255, 255];
      glow(at.x, at.y, 16 + beat * 10, accent, (0.22 + beat * 0.35) * dim * (p && p.window ? 1 : 0.6));
      dot(at.x, at.y, 3.2, accent, dim);
      const sc = STATE_RGB[cls];
      if (sc && cls !== 'free') {
        if (cls === 'invited') { ctx.setLineDash([2 * px, 2.5 * px]); }
        ring(at.x, at.y, 7.5, sc, 0.85 * dim, 0.8 * px);
        ctx.setLineDash([]);
        if (cls === 'lead') ring(at.x, at.y, 10.5, sc, 0.4 * dim, 0.6 * px);
      }
      if (beat > 0.05) ring(at.x, at.y, 8 + (1 - beat) * 14, [255, 255, 255], beat * 0.6, 0.7 * px);
    }
    ctx.globalCompositeOperation = 'source-over';
  }

  let lastFrame = 0;
  function loop(ms) {
    if (!document.hidden && ms - lastFrame > 30) { lastFrame = ms; paint(ms); }
    if (!STILL) requestAnimationFrame(loop);
  }

  /* ---------------- the feed: the last exchanges of the department ---------------- */
  function ago(s) {
    if (s == null) return '';
    if (s < 60) return `${Math.max(1, Math.round(s))} с`;
    if (s < 3600) return `${Math.floor(s / 60)} мин`;
    return `${Math.floor(s / 3600)} ч`;
  }
  const nameOf = (id) => ((scene && scene.m.who.get(Number(id))) || {}).name || `агент ${id}`;
  function lastItems(n) {
    const all = [];
    for (const list of logs.values()) all.push(...list);
    return all.sort((a, b) => String(b.at).localeCompare(String(a.at)) || String(b.key).localeCompare(String(a.key))).slice(0, n);
  }
  function feed() {
    if (!feedEl) return;
    const list = collapse(lastItems(60), 7);
    feedEl.innerHTML = `<b>Активность</b>${list.length ? `<ol>${list.map((f) => {
      const age = ageNow(f);
      return `<li data-agent="${f.agent}" class="${age < 20 ? 'is-fresh' : ''}${f.ok === false ? ' is-err' : ''}"><time>${ago(age)}</time>${icon(f.group === 'sub' ? 'sub' : f.group)}<span><em>${esc(nameOf(f.agent))}</em> · ${esc(f.text)}${times(f)}</span></li>`;
    }).join('')}</ol>` : '<p>За сутки обращений не было</p>'}`;
    feedEl.hidden = false;
  }
  if (feedEl) {
    feedEl.addEventListener('pointerover', (e) => { const li = e.target.closest('li[data-agent]'); if (li) focus({ agent: Number(li.dataset.agent) }); });
    feedEl.addEventListener('pointerleave', () => focus(pinned()));
  }

  /* ---------------- the log of an agent: opens on hover, next to it ---------------- */
  let logFor = null;
  const clock = (iso) => { const d = new Date(iso); return Number.isNaN(d.getTime()) ? '' : d.toLocaleTimeString('ru-RU', { hour12: false }); };
  function showLog(id) {
    if (!logEl || !scene) return;
    const at = scene.lay.agents.get(id); const p = scene.m.who.get(id);
    if (!at || !p) return hideLog();
    logFor = id;
    const mm = scene.m.member.get(id); const n = mm && mm.node;
    const list = collapse(logs.get(id) || [], 14);
    const state = n ? (n.state_ru || '') : personLine(p);
    logEl.innerHTML = `<header><b>${esc(p.name)}</b><span>${esc(p.agent || '')}${p.department ? ' · ' + esc(p.department) : ''}</span><em>${esc(state)}</em></header>
      ${list.length ? `<ol>${list.map((f) => `<li class="${f.ok === false ? 'is-err' : ''}${ageNow(f) < 20 ? ' is-fresh' : ''}"><time>${esc(clock(f.at))}</time>${icon(f.group === 'sub' ? 'sub' : f.group)}<span>${esc(f.text)}${times(f)}</span>${f.ms ? `<small>${f.ms < 1000 ? f.ms + ' мс' : (f.ms / 1000).toFixed(1) + ' с'}</small>` : '<small></small>'}</li>`).join('')}</ol>`
        : '<p>За сутки обращений не было</p>'}`;
    logEl.hidden = false;
    placeLog();
  }
  function placeLog() {
    if (!logEl || logFor == null || logEl.hidden || !scene) return;
    const at = scene.lay.agents.get(logFor); if (!at) return;
    const r = scroll.getBoundingClientRect();
    const x = view.x + at.x * view.k; const y = view.y + at.y * view.k;
    const w = logEl.offsetWidth || 420; const h = logEl.offsetHeight || 300;
    let left = x + 36; if (left + w > r.width - 12) left = x - 36 - w;
    const top = Math.max(12, Math.min(r.height - h - 12, y - 40));
    logEl.style.left = `${Math.max(12, left)}px`; logEl.style.top = `${top}px`;
  }
  function hideLog() { logFor = null; if (logEl) logEl.hidden = true; }

  /* ---------------- hover: one agent or one dependency brightens its threads, the rest dims ---------------- */
  function focus(target) {
    focusOn = target || null;
    litAgents = null; litNodes = null;
    if (focusOn && scene) {
      litAgents = new Set(); litNodes = new Set();
      for (const h of scene.list) {
        if (!hairLit(h)) continue;
        litAgents.add(h.agent); if (h.other != null) litAgents.add(h.other); if (h.node) litNodes.add(h.node);
      }
      if (focusOn.agent != null) {
        litAgents.add(focusOn.agent);
        const a = (scene.sk.agents || {})[String(focusOn.agent)] || {};   // the models of its streams and sub-agents
        for (const b of [...((a.swarm || {}).bees || []), ...(a.subs || [])]) { const n = scene.modelByName.get(b.model); if (n) litNodes.add(n.id); }
      }
      if (focusOn.node) litNodes.add(focusOn.node);
      if (focusOn.node && /^model:/.test(focusOn.node)) {   // the streams and the sub-agents that ask this model
        const n = scene.lay.nodes.get(focusOn.node);
        for (const [id, a] of Object.entries(scene.sk.agents || {})) {
          if ([...((a.swarm || {}).bees || []), ...(a.subs || [])].some((b) => n && b.model === n.name)) litAgents.add(Number(id));
        }
      }
    }
    canvas.classList.toggle('has-focus', Boolean(focusOn));
    canvas.querySelectorAll('.a2a-agent').forEach((el) => el.classList.toggle('is-lit', Boolean(litAgents && litAgents.has(Number(el.dataset.agent)))));
    canvas.querySelectorAll('.a2a-node').forEach((el) => el.classList.toggle('is-lit', Boolean(litNodes && litNodes.has(el.dataset.node))));
    canvas.querySelectorAll('.a2a-ghead').forEach((el) => el.classList.toggle('is-lit', Boolean(litNodes && [...litNodes].some((id) => groupOfNode(id) === el.className.match(/g-(\w+)/)[1]))));
    if (STILL) paint(0);
  }
  canvas.addEventListener('pointerover', (e) => {
    const a = e.target.closest('.a2a-agent'); const n = e.target.closest('.a2a-node');
    if (a) { focus({ agent: Number(a.dataset.agent) }); showLog(Number(a.dataset.agent)); } else if (n) focus({ node: n.dataset.node });
  });
  canvas.addEventListener('pointerout', (e) => {
    const from = e.target.closest('.a2a-agent,.a2a-node');
    if (from && !(e.relatedTarget && from.contains(e.relatedTarget))) { focus(pinned()); if (from.classList.contains('a2a-agent')) hideLog(); }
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

  /* ---------------- the AI employee: a circle with her Telegram picture, only while she works ---------------- */
  function aiPresence() {
    const box = document.querySelector('[data-a2a-ai]');
    if (!box) return;
    const ai = board.ai || {};
    box.hidden = !ai.active;
    if (!ai.active) return;
    const pic = box.querySelector('[data-ai-pic]');
    if (pic) {
      pic.innerHTML = ai.photo ? `<img src="${esc(ai.photo)}" alt="">` : `<span>${esc(ai.initials || 'ИИ')}</span>`;
    }
    const name = box.querySelector('[data-ai-name]'); if (name) name.textContent = ai.name || 'Сияй';
    const what = box.querySelector('[data-ai-what]'); if (what) what.textContent = ai.doing || 'работает';
    const tier = box.querySelector('[data-ai-tier]'); if (tier) tier.textContent = ai.tier_ru ? `модель: ${ai.tier_ru}` : '';
  }

  /* ---------------- approvals (a superuser lets an agent of another department in) ---------------- */
  function approvals() {
    const box = document.querySelector('[data-a2a-approvals]');
    if (!box) return;
    const list = board.approvals || [];
    box.hidden = !list.length;
    box.innerHTML = list.length ? `<b>Ждут одобрения · ${list.length}</b>` + list.map((a) => `<div class="a2a-appr-row"><span>${esc(a.by)} запрашивает <b>${esc(a.name)}</b> (${esc(a.department)}): «${esc(a.mission)}»</span>
      <form method="post" action="/agents/a2a/approve/${a.member_id}"><input type="hidden" name="yes" value="1"><button class="btn sm primary">Одобрить</button></form>
      <form method="post" action="/agents/a2a/approve/${a.member_id}"><input type="hidden" name="yes" value="0"><button class="btn sm ghost">Отказать</button></form></div>`).join('') : '';
  }

  /* ---------------- zoom & pan ---------------- */
  function apply() {
    canvas.style.transform = `translate(${view.x}px, ${view.y}px) scale(${view.k})`;
    const z = document.querySelector('[data-zoom-value]'); if (z) z.textContent = `${Math.round(view.k * 100)}%`;
    placeLog();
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
    const legend = document.querySelector('.a2a-legend');   // the activity and the legend stay clear of the map
    const below = Math.min(r.height * 0.3, Math.max(feedEl && !feedEl.hidden ? feedEl.offsetHeight + 16 : 0, legend ? legend.offsetHeight + 16 : 0));
    const k = Math.max(0.2, Math.min(1.15, Math.min((room - 40) / w, (r.height - below - 30) / h)));
    view = { k, x: Math.max(16, (room - w * k) / 2), y: Math.max(12, (r.height - below - h * k) / 2) };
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
    if (!ev.length) return '<div class="org-insp-empty">Записей пока нет</div>';
    return `<ol class="a2a-journal">${ev.map((e) => `<li class="k-${esc(e.kind)}"><time>${esc((e.at || '').slice(11, 16))}</time><em>${esc(KIND_RU[e.kind] || e.kind)}</em><span>${esc(e.text)}</span></li>`).join('')}</ol>`;
  }

  function taskList(m, memberId) {
    const list = (m.tasks || []).filter((t) => memberId == null || t.member_id === memberId);
    if (!list.length) return '<div class="org-insp-empty">Задач нет</div>';
    return `<div class="org-insp-list">${list.map((t) => `<div class="org-insp-row a2a-task t-${esc(t.state)}"><i class="dot"></i><div class="main"><b title="${esc(t.details)}">${esc(t.title)}</b>
      <small>${esc(t.by)} → ${esc(t.to)} · ${esc(t.state_ru)}${t.handed_from ? ' · передана от ' + esc(t.handed_from) : ''}${t.result ? ' · ' + esc(t.result) : ''}</small></div></div>`).join('')}</div>`;
  }

  function logSection(id) {
    const list = collapse(logs.get(Number(id)) || [], 20);
    return `<section class="org-insp-section"><h4>Журнал агента <span>последние ${list.length}</span></h4>${list.length ? `<ol class="a2a-journal a2a-alog">${list.map((f) => `<li class="${f.ok === false ? 'is-err' : ''}"><time>${esc(clock(f.at).slice(0, 8))}</time>${icon(f.group === 'sub' ? 'sub' : f.group)}<span>${esc(f.text)}${times(f)}</span></li>`).join('')}</ol>` : '<div class="org-insp-empty">За сутки обращений не было</div>'}</section>`;
  }

  function personSection(p) {
    if (!p) return '';
    const lend = canManage(p) ? `<form method="post" action="/agents/a2a/lend/${p.agent_id}" class="a2a-lend">
      <label class="check"><input type="checkbox" name="lend" ${p.lend ? 'checked' : ''} onchange="this.form.submit()"> разрешить участие в работе отдела, когда я не за компьютером</label></form>` : '';
    const edit = ME.boss ? `<details class="a2a-edit"><summary>Изменить профиль</summary><form method="post" action="/agents/a2a/persona/${p.agent_id}" class="org-insp-form">
      <label>Имя в отделе <input name="display" value="${esc(p.name)}" maxlength="40"></label>
      <label>Описание одной строкой <input name="character" value="${esc(p.character)}" maxlength="300"></label>
      ${(meta.traits || []).map((t) => `<label>${esc((meta.trait_ru || {})[t] || t)} <input type="range" name="${t}" min="0" max="1" step="0.05" value="${p.traits[t]}"></label>`).join('')}
      <div class="org-insp-actions"><button class="btn sm primary">Сохранить</button></div></form></details>` : '';
    return `<section class="org-insp-section"><h4>Профиль <span>${esc(p.character)}</span></h4>${traitBars(p)}${edit}</section>
      <section class="org-insp-section"><h4>Сейчас <span>${esc(p.mission ? 'в совместной работе' : p.why)}</span></h4>
      <div class="a2a-facts"><span class="${p.window ? 'ok' : ''}">окно ${p.window ? 'открыто' : 'закрыто'}</span><span class="${p.own_busy ? 'warn' : 'ok'}">${p.own_busy ? 'работает на владельца' : 'владельцем не занят'}</span><span class="${p.lend ? 'ok' : 'warn'}">${p.lend ? 'участие разрешено' : 'участие не разрешено'}</span></div>${lend}</section>`;
  }

  function agentSky(id) {
    const a = (skyOf().agents || {})[String(id)];
    if (!a) return '';
    const uses = (skyOf().uses || []).filter((u) => u.a === `agent:${id}` && u.w > 0).sort((x, y) => y.w - x.w);
    const nodes = new Map((skyOf().nodes || []).map((n) => [n.id, n]));
    const groups = new Map((skyOf().groups || []).map((g) => [g.key, g.name]));
    const rows = uses.slice(0, 24).map((u) => {
      const n = nodes.get(u.b) || { name: u.b, group: '' };
      return `<div class="org-insp-row">${icon(n.group)}<div class="main"><b>${esc(n.name)}</b>
        <small>${esc(groups.get(n.group) || '')}${u.role ? ' · ' + esc(u.role) : ''} · ${u.w} ${plural(u.w, 'обращение', 'обращения', 'обращений')}${u.live ? ' · сейчас' : ''}</small></div></div>`;
    }).join('');
    const sw = a.swarm || {};
    const list = (sw.bees || []);
    const swarm = sw.on ? `<section class="org-insp-section"><h4>Рой <span>ячеек ${sw.cells || 0} · одновременно ${sw.at || 0}</span></h4>
      ${list.length ? `<div class="org-insp-list">${list.map((b) => `<div class="org-insp-row">${icon('swarm')}<div class="main"><b>поток роя · ${esc(b.model)}</b><small>${b.w} ${plural(b.w, 'запрос', 'запроса', 'запросов')}${b.live ? ' · работает сейчас' : ''}</small></div></div>`).join('')}</div>` : '<div class="org-insp-empty">Рой включён, потоков сейчас нет</div>'}</section>` : '';
    const sub = (a.subs || []).length ? `<section class="org-insp-section"><h4>Субагенты <span>за 30 минут</span></h4><div class="org-insp-list">${a.subs.map((b) => `<div class="org-insp-row">${icon('sub')}<div class="main"><b>субагент · ${esc(b.model)}</b><small>${b.w} ${plural(b.w, 'запрос', 'запроса', 'запросов')}${b.live ? ' · работает сейчас' : ''}</small></div></div>`).join('')}</div></section>` : '';
    return `${logSection(id)}<section class="org-insp-section"><h4>Зависимости <span>за сутки</span></h4>${rows ? `<div class="org-insp-list">${rows}</div>` : '<div class="org-insp-empty">За сутки обращений не было</div>'}</section>${swarm}${sub}`;
  }

  function open(sel) {
    selected = sel;
    hideLog();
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
        return `<div class="org-insp-row">${icon(n.group)}<div class="main"><b>${esc(p.name || l.a)}</b>
          <small>${l.role ? esc(l.role) + ' · ' : ''}${l.w} ${plural(l.w, 'обращение', 'обращения', 'обращений')}${l.live ? ' · идёт сейчас' : l.last ? ' · последнее в ' + esc(clock(l.last).slice(0, 5)) : ''}</small></div></div>`;
      }).join('')}</div>` : '<div class="org-insp-empty">За сутки обращений не было</div>';
      html = head(n.name, `${g.name || ''}${n.hint && n.hint !== n.name ? ' · ' + n.hint : ''}`, [[n.live ? 'ok' : '', n.live ? 'обмен идёт сейчас' : 'нет обмена'], ['', `${n.w} за ${(board.flows || {}).hours || 24} ч`]], { color: css(n.group) })
        + `<div class="org-insp-body"><section class="org-insp-section"><h4>Кто обращается <span>за сутки</span></h4>${rows}</section></div>`;
    } else if (sel.kind === 'agent') {
      const p = who.get(Number(sel.id));
      if (!p) return close();
      if (p.ai) {
        html = head(p.name, `ИИ-сотрудница · ${p.doing || ''}`, [['ok', 'на связи'], ['', p.tier_ru ? `модель: ${p.tier_ru}` : '']])
          + `<div class="org-insp-body">${agentSky(p.agent_id).replace('Журнал агента', 'Цепочка Сияй').replace('за сутки', 'за 30 минут')}
          <section class="org-insp-section"><p class="org-insp-note">Кто ей пишет, к какой памяти и базе она обращается, каких агентов спрашивает и какие навыки запускает.</p><a class="btn sm ghost" href="/ai">Её настройки →</a></section></div>`;
        insp.innerHTML = html; delete insp.dataset.dirty; insp.hidden = false;
        insp.querySelector('.org-insp-close').addEventListener('click', close);
        markSelected(); focus(pinned());
        return;
      }
      html = head(p.name, `${p.agent} · ${p.person} · ${p.department}`, [...agentBadges(p), p.free ? ['ok', 'свободен'] : ['', p.why]], { photo: p.photo })
        + `<div class="org-insp-body">${agentSky(p.agent_id)}${personSection(p)}</div>`;
    } else {
      const m = missionOf(sel.mission || sel.id);
      if (!m) return close();
      const n = sel.kind === 'member' ? (m.nodes || []).find((x) => x.id === Number(sel.id)) : (m.nodes || []).find((x) => x.state === 'leader');
      const p = n ? who.get(n.agent_id) : null;
      const badges = agentBadges(p);
      if (n) badges.push([n.state === 'working' ? 'ok' : '', n.state_ru]);
      if (n && n.swarm) badges.push(['', 'рой включён']);
      badges.push(['', `работа: ${m.status === 'open' ? 'идёт' : m.status === 'done' ? 'завершена' : 'остановлена'}`]);
      const recall = n && p && canManage(p) && ['working', 'invited'].includes(n.state)
        ? `<form method="post" action="/agents/a2a/recall/${n.agent_id}"><button class="btn sm">Отозвать агента</button></form>` : '';
      const stop = ME.boss && m.status === 'open' ? `<form method="post" action="/agents/a2a/stop/${m.id}"><button class="btn sm ghost">Остановить работу</button></form>` : '';
      html = head(n ? n.name : m.title, n ? `${n.agent}${p ? ' · ' + p.person : ''}` : '', badges, { photo: p?.photo })
        + `<div class="org-insp-body">
        <section class="org-insp-section"><h4>Совместная работа <span>${esc(m.department)}</span></h4><div class="a2a-mtitle">${esc(m.title)}</div>${m.goal ? `<p class="org-insp-note">${esc(m.goal)}</p>` : ''}${m.summary ? `<p class="a2a-summary">${esc(m.summary)}</p>` : ''}</section>
        ${n && n.doing ? `<section class="org-insp-section"><h4>Что делает</h4><div class="a2a-log">${esc(n.doing)}</div></section>` : ''}
        ${n && n.why ? `<section class="org-insp-section"><h4>Причина участия</h4><p class="org-insp-note">${esc(n.why)} · готовность ${Math.round((n.will || 0) * 100)}</p></section>` : ''}
        <section class="org-insp-section"><h4>Задачи <span>${n && n.state !== 'leader' ? 'этого агента' : 'все'}</span></h4>${taskList(m, n && n.state !== 'leader' ? n.id : null)}</section>
        ${n ? agentSky(n.agent_id) : ''}
        <section class="org-insp-section"><h4>Журнал работы <span>общая память участников</span></h4>${journal(m)}</section>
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

  function head(title, sub, badges, { color, photo } = {}) {
    return `<div class="org-insp-head" style="--accent:${color || '#f5f5f5'}"><button type="button" class="org-insp-close" aria-label="Закрыть">×</button>
      <div class="org-insp-id">${avatar(title, photo, true)}<div><span class="org-map-node-kicker">A2A</span><h3>${esc(title)}</h3><p>${esc(sub)}</p></div></div>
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
    insp.innerHTML = head('Настройки A2A', 'для всех отделов', [[s.on ? 'ok' : 'red', s.on ? 'включено' : 'выключено']])
      + `<div class="org-insp-body"><section class="org-insp-section"><form method="post" action="/agents/a2a/settings" class="org-insp-form">
      <label class="check"><input type="checkbox" name="on" ${s.on ? 'checked' : ''}> агенты могут запрашивать помощь друг у друга</label>
      <label>Владелец неактивен дольше, минут: агент свободен <input type="number" name="idle" min="0" max="240" value="${s.idle_minutes}"></label>
      <label>Агентов в одной совместной работе, не больше <input type="number" name="members" min="2" max="40" value="${s.max_members}"></label>
      <label>Глубина дерева (помощники помощников) <input type="number" name="depth" min="1" max="6" value="${s.max_depth}"></label>
      <p class="org-insp-note">Агенты из другого отдела подключаются только с вашего одобрения. Запросы появятся над картой.</p>
      <div class="org-insp-actions"><button class="btn sm primary">Сохранить</button></div></form></section></div>`;
    insp.hidden = false;
    insp.querySelector('.org-insp-close').addEventListener('click', close);
  });

  /* ---------------- live: a pulse every second, the whole field every few seconds ---------------- */
  const liveChip = document.querySelector('[data-a2a-live]');
  const lost = (err) => { if (liveChip) { liveChip.classList.add('is-off'); liveChip.title = `Нет связи с сервером: ${err.message}`; } };
  async function refresh() {
    if (document.hidden) return;
    try {
      const r = await fetch('/agents/a2a/live', { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const next = await r.json();
      // the ages grow every second; the logs come with the pulse — neither is a change worth rebuilding the field for
      const sig = (b) => JSON.stringify(b, (k, v) => (['age', 'feed', 'logs', 'cursor'].includes(k) ? undefined : v));
      const changed = sig(next) !== sig(board);
      const aiSeen = new Set((logs.get(-1) || []).map((x) => x.key));
      board = next;
      fetchedAt = performance.now();
      const aiNew = ((skyOf().logs || {})['-1'] || []).filter((f) => !aiSeen.has(f.key) && f.age != null && f.age < 12);
      if (liveChip) liveChip.classList.remove('is-off');
      if (changed) {
        const keep = { ...view };
        draw();
        view = keep; apply();
        // the inspector is rebuilt only when nobody is editing in it; otherwise as soon as the focus leaves it
        stale = Boolean(selected && !insp.hidden);
        freshInspector();
      } else { takeLogs(skyOf()); feed(); freshInspector(); }
      aiNew.reverse().forEach((f, i) => setTimeout(() => pulseOf(f), i * 140));   // her chain lights up step by step
      aiPresence();
    } catch (err) { lost(err); }
  }
  function freshInspector() {
    if (!stale) return;
    if (!selected || insp.hidden) { stale = false; return; }
    if (insp.contains(document.activeElement) || insp.dataset.dirty) return;
    stale = false;
    open(selected);
  }
  insp.addEventListener('focusout', () => setTimeout(freshInspector, 0));
  let pulsing = false;
  async function beat() {
    if (document.hidden || pulsing || !cursor) return;
    pulsing = true;
    try {
      const r = await fetch(`/agents/a2a/pulse?${new URLSearchParams(cursor)}`, { headers: { Accept: 'application/json' }, cache: 'no-store' });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const got = await r.json();
      cursor = got.cursor || cursor;
      const fresh = (got.items || []).filter((it) => !seenItems.has(it.key));
      fresh.reverse().forEach((it, i) => {
        seenItems.add(it.key);
        const item = { ...it, seen: performance.now() };
        const list = logs.get(Number(it.agent)) || [];
        logs.set(Number(it.agent), [item, ...list].slice(0, 48));
        setTimeout(() => pulseOf(item), Math.min(800, i * 90));
      });
      if (fresh.length) {
        feed();
        if (logFor != null) showLog(logFor);
        for (const id of new Set(fresh.map((f) => Number(f.agent)))) {   // the line «what it does now»
          const el = canvas.querySelector(`.a2a-agent[data-agent="${id}"] [data-doing]`);
          const mm = scene && scene.m.member.get(id);
          const last = logs.get(id).find((f) => !STREAM.has(f.group));
          if (el && last && !(mm && mm.node.doing)) {
            el.textContent = last.text; el.title = last.text;
            const p = scene && scene.m.who.get(id);
            if (p && p.tenders) el.closest('.a2a-agent').setAttribute('aria-label', agentLabel(p, last.text));
          }
        }
      }
      if (seenItems.size > 4000) { const keep = [...seenItems].slice(-1500); seenItems.clear(); keep.forEach((k) => seenItems.add(k)); }
      if (liveChip) liveChip.classList.remove('is-off');
    } catch (err) { lost(err); } finally { pulsing = false; }
  }
  draw();
  if (selected) open({ kind: 'mission', id: selected.id, mission: selected.id });
  window.addEventListener('resize', () => { fit(); paint(performance.now()); });
  if (!STILL) requestAnimationFrame(loop);
  setInterval(beat, 1000);
  setInterval(refresh, 5000);
  setInterval(() => feed(), 5000);
})();
