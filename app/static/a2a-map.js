/* SYSAI · «Команда агентов»: the team of a department as a living top-down scheme, in the style of the organisation
   map. On top — the team; under it every open mission is a tree (the leader with a crown, the helpers who came, their
   own helpers, the swarm as a comb under a card); aside — the bench: agents that are free, with their person, or not
   lent. The lines carry the work: a flowing line — works for the leader, dashed — on its way, faint — went back to
   its person. Click a card — the inspector: the character, what it does now, its tasks, the journal and the rights.
   The board repaints itself from /agents/a2a/live every few seconds. */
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
  const W = 236; const H = 128; const GAP_X = 34; const GAP_Y = 86;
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

  /* ---------------- the model: people by id, the tree to draw ---------------- */
  function people() {
    const out = new Map();
    for (const [dept, list] of Object.entries(board.groups || {})) for (const p of list) out.set(p.agent_id, { ...p, department: dept });
    return out;
  }

  function build() {
    const who = people();
    const depts = Object.keys(board.groups || {});
    const root = { key: 'root', kind: 'root', title: depts.length === 1 ? depts[0] : 'Команды отделов', depts, children: [] };
    const inMission = new Set();
    for (const m of board.missions || []) {
      const nodes = (m.nodes || []).filter((n) => !['declined'].includes(n.state));
      const byId = new Map(nodes.map((n) => [n.id, { key: `m${n.id}`, kind: 'member', mission: m, node: n, person: who.get(n.agent_id), children: [] }]));
      let top = null;
      for (const item of byId.values()) {
        const parent = item.node.parent && byId.get(item.node.parent);
        if (parent) parent.children.push(item);
        else if (item.node.state === 'leader') top = item;
      }
      // a member whose parent went away earlier (re-parented on the server) — under the leader, never lost
      for (const item of byId.values()) {
        if (item !== top && !(item.node.parent && byId.get(item.node.parent)) && top) top.children.push(item);
        if (['leader', 'working', 'invited', 'approval'].includes(item.node.state)) inMission.add(item.node.agent_id);
      }
      if (top) root.children.push({ ...top, missionTop: true });
    }
    const bench = [...who.values()].filter((p) => !inMission.has(p.agent_id));
    if (bench.length) root.children.push({ key: 'bench', kind: 'bench', list: bench, children: [] });
    return root;
  }

  /* ---------------- layout: a tidy top-down tree ---------------- */
  function size(n) {
    if (n.kind === 'bench') { n.w = W + 24; n.h = 62 + Math.min(n.list.length, 12) * 34; } else if (n.kind === 'root') { n.w = 320; n.h = 88; } else { n.w = W; n.h = H + (n.node.swarm ? 26 : 0); }
    for (const c of n.children) size(c);
    const kids = n.children.reduce((s, c) => s + c.span, 0) + Math.max(0, n.children.length - 1) * GAP_X;
    n.span = Math.max(n.w, kids);
  }

  function place(n, left, top) {
    n.y = top;
    if (!n.children.length) { n.x = left + (n.span - n.w) / 2; return; }
    let cur = left + (n.span - (n.children.reduce((s, c) => s + c.span, 0) + (n.children.length - 1) * GAP_X)) / 2;
    for (const c of n.children) { place(c, cur, top + n.h + GAP_Y); cur += c.span + GAP_X; }
    const first = n.children[0]; const last = n.children[n.children.length - 1];
    n.x = (first.x + first.w / 2 + last.x + last.w / 2) / 2 - n.w / 2;
  }

  function flat(n, out = []) { out.push(n); for (const c of n.children) flat(c, out); return out; }

  /* ---------------- drawing ---------------- */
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

  function memberCard(it) {
    const n = it.node; const p = it.person || {};
    const cls = STATE_CLS[n.state] || 'gone';
    const lead = n.state === 'leader';
    const tasks = n.tasks && n.tasks.all ? `<span class="a2a-tasks" title="задачи: готово из всех">${n.tasks.done}/${n.tasks.all}</span>` : '';
    const comb = n.swarm ? `<div class="a2a-comb" title="Включил рой">${'<i></i>'.repeat(7)}<span>рой</span></div>` : '';
    const doing = n.doing || (n.state === 'invited' ? 'идёт на помощь…' : n.state === 'approval' ? 'ждёт одобрения суперпользователя' : n.why || '');
    return `<div class="a2a-node org-map-node is-${cls}${lead ? ' is-leader' : ''}${it.missionTop ? ' is-top' : ''}" data-key="${it.key}" data-member="${n.id}" data-agent="${n.agent_id}" data-mission="${it.mission.id}" style="--accent:${accentOf(n.agent_id)};left:${it.x}px;top:${it.y}px;width:${it.w}px;min-height:${it.h}px" tabindex="0" role="button" aria-label="${esc(n.name)} — ${esc(n.state_ru)}">
      ${it.missionTop ? `<div class="a2a-mission-tag" title="${esc(it.mission.goal || it.mission.title)}"><b>Миссия</b> ${esc(it.mission.title)}</div>` : ''}
      <div class="a2a-node-head">
        <span class="a2a-ava">${esc(initials(n.name))}${lead ? `<i class="a2a-crown">${CROWN}</i>` : ''}</span>
        <div class="a2a-id"><strong>${esc(n.name)}</strong><small>${esc(n.agent)}${p.person ? ' · ' + esc(p.person) : ''}</small></div>
        ${tasks}
      </div>
      <div class="a2a-state"><i class="a2a-dot ${cls}"></i>${esc(lead ? 'лидер' : n.state_ru)}${n.status_asked ? '<em class="a2a-asked">статус?</em>' : ''}</div>
      <div class="a2a-doing" title="${esc(doing)}">${esc(doing)}</div>
      ${comb}
    </div>`;
  }

  function rootCard(n) {
    const c = board.counts || {};
    return `<div class="a2a-root org-map-root" data-key="root" style="left:${n.x}px;top:${n.y}px;width:${n.w}px">
      <i class="org-studio-tile is-root" aria-hidden="true"></i>
      <div class="org-map-root-copy"><span class="org-map-root-kicker">Команда агентов</span><strong>${esc(n.title)}</strong>
      <span class="a2a-root-stats">${c.agents || 0} агентов · ${c.free || 0} свободны · ${c.missions || 0} в работе</span></div></div>`;
  }

  function benchCard(n) {
    const rows = n.list.slice(0, 12).map((p) => `<button type="button" class="a2a-bench-row" data-agent="${p.agent_id}" style="--accent:${accentOf(p.agent_id)}">
      <span class="a2a-ava sm">${esc(initials(p.name))}</span><span class="main"><b>${esc(p.name)}</b><small>${esc(personLine(p))}</small></span><i class="a2a-dot ${dotOf(p)}"></i></button>`).join('');
    const more = n.list.length > 12 ? `<div class="a2a-more">и ещё ${n.list.length - 12}</div>` : '';
    return `<div class="a2a-bench org-map-node" data-key="bench" style="left:${n.x}px;top:${n.y}px;width:${n.w}px">
      <div class="a2a-bench-head"><span class="org-map-node-kicker">Не в миссиях</span><b>${n.list.length}</b></div>${rows}${more}</div>`;
  }

  function edge(a, b, cls) {
    const x1 = a.x + a.w / 2; const y1 = a.y + a.h; const x2 = b.x + b.w / 2; const y2 = b.y;
    const my = (y1 + y2) / 2;
    return `<path class="a2a-edge ${cls}" d="M${x1},${y1} C${x1},${my} ${x2},${my} ${x2},${y2}"/>`;
  }

  function draw() {
    const root = build();
    size(root);
    place(root, 0, 0);
    const all = flat(root);
    const html = all.map((n) => (n.kind === 'root' ? rootCard(n) : n.kind === 'bench' ? benchCard(n) : memberCard(n))).join('');
    const paths = [];
    for (const n of all) {
      for (const c of n.children) {
        const cls = c.kind === 'bench' ? 'bench' : n.kind === 'root' ? 'mission' : (STATE_CLS[c.node.state] || 'gone');
        paths.push(edge(n, c, cls));
      }
    }
    const maxX = Math.max(...all.map((n) => n.x + n.w)) + 60; const maxY = Math.max(...all.map((n) => n.y + n.h)) + 60;
    canvas.querySelectorAll('.a2a-node,.a2a-root,.a2a-bench').forEach((el) => el.remove());
    canvas.insertAdjacentHTML('beforeend', html);
    lines.setAttribute('width', maxX); lines.setAttribute('height', maxY);
    lines.style.width = `${maxX}px`; lines.style.height = `${maxY}px`;
    lines.innerHTML = paths.join('');
    canvas.style.width = `${maxX}px`; canvas.style.height = `${maxY}px`;
    canvas.dataset.w = maxX; canvas.dataset.h = maxY;
    canvas.classList.add('is-ready');
    markSelected();
    stats();
    approvals();
    if (!fitted) { fit(); fitted = true; }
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
    const room = r.width - (insp.hidden ? 0 : 430);
    const k = Math.max(0.35, Math.min(1.15, Math.min((room - 60) / w, (r.height - 120) / h)));
    view = { k, x: Math.max(20, (room - w * k) / 2), y: 40 };
    apply();
  }

  scroll.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = scroll.getBoundingClientRect();
    zoomAt(view.k * (e.deltaY < 0 ? 1.1 : 1 / 1.1), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  let pan = null;
  scroll.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.a2a-node,.a2a-bench-row,.a2a-root,button,a,form')) return;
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
    const sel = selected.kind === 'member' ? `[data-member="${selected.id}"]` : selected.kind === 'mission' ? `.is-top[data-mission="${selected.id}"]` : `[data-agent="${selected.id}"]`;
    canvas.querySelectorAll(sel).forEach((el) => el.classList.add('is-selected'));
  }

  function close() { selected = null; insp.hidden = true; markSelected(); }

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
    if (sel.kind === 'agent') {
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
    insp.hidden = false;
    insp.querySelector('.org-insp-close').addEventListener('click', close);
    markSelected();
  }

  function head(title, sub, id, badges) {
    return `<div class="org-insp-head" style="--accent:${accentOf(id)}"><button type="button" class="org-insp-close" aria-label="Закрыть">×</button>
      <div class="org-insp-id"><span class="a2a-ava lg">${esc(initials(title))}</span><div><span class="org-map-node-kicker">Команда агентов</span><h3>${esc(title)}</h3><p>${esc(sub)}</p></div></div>
      <div class="org-insp-badges">${badges.filter((b) => b[1]).map(([c, t]) => `<span class="org-insp-badge ${c}">${esc(t)}</span>`).join('')}</div></div>`;
  }

  canvas.addEventListener('click', (e) => {
    const row = e.target.closest('.a2a-bench-row');
    if (row) return open({ kind: 'agent', id: Number(row.dataset.agent) });
    const node = e.target.closest('.a2a-node');
    if (node) return open({ kind: 'member', id: Number(node.dataset.member), mission: Number(node.dataset.mission) });
    return undefined;
  });
  canvas.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.classList.contains('a2a-node')) e.target.click(); });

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
      const changed = JSON.stringify(next) !== JSON.stringify(board);
      board = next;
      if (liveChip) liveChip.classList.remove('is-off');
      if (changed) {
        const keep = { ...view };
        draw();
        view = keep; apply();
        if (selected && !insp.hidden && !insp.contains(document.activeElement)) open(selected);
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
