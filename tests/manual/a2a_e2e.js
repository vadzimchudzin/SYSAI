// Сквозная проверка команды агентов (A2A) по-настоящему: живой SYSAI, настоящие токены агентов, HTTP — ровно тот
// контракт, которым пользуется окно агента (agents/desktop/lib/a2a.js). Проверяет: приглашение → join → задача
// «от лидера» → seen (задача не повторяется) → doing → отчёт → отзыв хозяином → закрытие миссии. Повторяемо:
// в начале лидеры закрывают свои миссии, поэтому остатков не остаётся.
//
//   A2A_DEMO_BARE=1 python tests/manual/a2a_demo.py &        # сервер :8099, токены — в его каталоге данных
//   A2A_TOKENS=/tmp/.../tokens.json node tests/manual/a2a_e2e.js
const fs = require('fs');
const path = require('path');
const { A2A } = require(path.join(__dirname, '../../agents/desktop/lib/a2a.js'));

const BASE = process.env.A2A_BASE || 'http://127.0.0.1:8099';
const TOKENS = process.env.A2A_TOKENS;
if (!TOKENS) {
  console.error('Нужен A2A_TOKENS — путь к tokens.json, который печатает tests/manual/a2a_demo.py');
  process.exit(2);
}
const tokens = JSON.parse(fs.readFileSync(TOKENS, 'utf8'));
const AGENTS = Object.keys(tokens).map((k) => `opo-${k}`);
const tokenOf = (name) => tokens[String(name).replace(/^opo-/, '')];
const ok = [];
const check = (cond, what) => {
  if (!cond) throw new Error(`ПРОВАЛ: ${what}`);
  ok.push(what);
  trace({ kind: 'check', what });
};

// A2A_TRACE=1 — каждый запрос одной строкой `TRACE {json}`: кто, куда (адрес), чем (инструмент/действие), с кем,
// ответ и время. Так фоновый цикл (ops/recursion/loop.py) показывает в live.txt, что происходит внутри команды.
const TRACE = process.env.A2A_TRACE === '1';
const NAMES = { vadim: 'Вадим', irina: 'Ирина', algerd: 'Альгерд', dmitry: 'Дмитрий', sergey: 'Сергей', olga: 'Ольга', pavel: 'Павел' };
const nameOf = (agent) => NAMES[String(agent).replace(/^opo-/, '')] || String(agent);
function trace(row) { if (TRACE) console.log(`TRACE ${JSON.stringify({ at: Date.now(), ...row })}`); }
function short(v, n = 70) { const s = typeof v === 'string' ? v : JSON.stringify(v); return s.length > n ? `${s.slice(0, n - 1)}…` : s; }
function peers(args, res) {
  if (res && Array.isArray(res.came)) return res.came.map((c) => c.name).join(', ') || 'никто не пришёл';
  if (args && args.to) return args.to;
  return '';
}

async function api(agent, action, body) {
  const t0 = Date.now();
  const url = `${BASE}/agents/api/a2a/${action}`;
  const r = await fetch(url, {
    method: 'POST',
    headers: { Authorization: `Bearer ${tokenOf(agent)}`, 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
  });
  const text = await r.text();
  let json = text;
  try { json = JSON.parse(text); } catch { /* остаётся текстом */ }
  trace({ kind: 'http', who: nameOf(agent), via: 'окно', method: 'POST', url, what: action,
    args: body && Object.keys(body).length ? short(body, 60) : '', status: r.status, ms: Date.now() - t0,
    note: json && json.member ? `миссия «${short(json.member.mission && json.member.mission.title, 40)}», ${json.member.state}`
      : json && json.me ? (json.me.free ? 'свободен' : `занят: ${json.me.why || ''}`) : '' });
  if (!r.ok) throw new Error(`${action} → HTTP ${r.status}: ${typeof json === 'string' ? json : JSON.stringify(json)}`);
  return json;
}

async function mcp(agent, name, args) {
  const t0 = Date.now();
  const r = await fetch(`${BASE}/mcp`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${tokenOf(agent)}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({ jsonrpc: '2.0', id: 1, method: 'tools/call', params: { name, arguments: args } }),
  });
  const json = await r.json();
  const res = json.result && json.result.structuredContent;
  const failed = json.result && json.result.isError;
  trace({ kind: 'mcp', who: nameOf(agent), via: 'MCP', method: 'POST', url: `${BASE}/mcp`, what: name,
    args: args && Object.keys(args).length ? short(args, 70) : '', to: failed ? '' : peers(args, res), status: r.status,
    ms: Date.now() - t0, note: failed ? `отказ: ${short(json.result.content && json.result.content[0] && json.result.content[0].text, 60)}`
      : res && res.task_id ? `задача #${res.task_id}` : res && res.mission_id ? `миссия #${res.mission_id}` : '' });
  if (failed) throw new Error(`${name}: ${JSON.stringify(json.result.content)}`);
  return res;
}

// страница кабинета — за входом человека, как и должно быть
async function login() {
  trace({ kind: 'http', who: 'человек sysai', via: 'браузер', method: 'POST', url: `${BASE}/login`, what: 'вход в кабинет' });
  const r = await fetch(`${BASE}/login`, {
    method: 'POST', body: new URLSearchParams({ username: 'sysai', password: 'pw' }), redirect: 'manual',
  });
  const raw = r.headers.getSetCookie ? r.headers.getSetCookie() : [r.headers.get('set-cookie')].filter(Boolean);
  const jar = raw.map((c) => String(c).split(';')[0]).join('; ');
  if (!jar) throw new Error(`вход в кабинет не дал сессию (HTTP ${r.status})`);
  return jar;
}

(async () => {
  // исходное состояние: лидеры закрывают свои миссии — все снова свободны
  for (const who of AGENTS) {
    try {
      const st = await mcp(who, 'a2a_status', {});
      if (st.me && st.me.role === 'leader') await mcp(who, 'a2a_close', { summary: 'закрыто перед проверкой' });
    } catch { /* не в миссии — и хорошо */ }
  }
  // каждое «окно» говорит, что открыто и хозяин ушёл
  for (const who of AGENTS) await api(who, 'poll', { ready: true, busy: false, owner_idle: 3600 });

  const leader = 'opo-vadim';
  const ask = await mcp(leader, 'a2a_ask_help', {
    title: 'Проверка: окна панели cMT3072X', goal: 'собрать экраны по перечню сигналов', skills: ['ebpro-project'], count: 2,
  });
  check(Array.isArray(ask.came) && ask.came.length > 0, `a2a_ask_help позвал свободных: ${ask.came.map((c) => c.name).join(', ')}`);
  const helper = ask.came[0].agent;

  let box = await api(helper, 'poll', { ready: true, busy: false, owner_idle: 3600 });
  check(box.member && box.member.state === 'invited', 'помощник видит приглашение в опросе');
  check(box.member.role === 'helper' && box.member.leader === 'Вадим', 'в приглашении: роль помощника и кто лидер');
  check(box.member.mission.title.includes('Проверка'), 'в приглашении есть миссия');

  const joined = await api(helper, 'join', { member_id: box.member.id });
  check(joined.ok && joined.mission_id === ask.mission_id, 'join принял приглашение');
  box = await api(helper, 'poll', { ready: true, busy: false, owner_idle: 3600 });
  check(box.member.state === 'working', 'после join помощник работает');

  const t = await mcp(leader, 'a2a_assign', { to: ask.came[0].name, title: 'Экран 1: насосы', details: 'Н1–Н4, по 2 DI' });
  check(t.task_id > 0, 'лидер дал задачу');
  box = await api(helper, 'poll', { ready: true, busy: false, owner_idle: 3600 });
  const order = (box.orders || []).find((o) => o.kind === 'task');
  check(order && order.task_id === t.task_id && order.from === 'Вадим', 'задача пришла помощнику приказом «от Вадима»');
  await api(helper, 'seen', { tasks: [t.task_id] });
  box = await api(helper, 'poll', { ready: true, busy: false, owner_idle: 3600 });
  check(!(box.orders || []).some((o) => o.kind === 'task' && o.task_id === t.task_id), 'после «seen» задача не приходит второй раз');

  await api(helper, 'doing', { line: '▸ ebpro-project: окно насосов' });
  const st = await mcp(leader, 'a2a_status', {});
  const node = st.nodes.find((n) => n.agent === helper);
  check(node && node.doing === '▸ ebpro-project: окно насосов', 'лидер видит строку «что делает» помощника');

  await mcp(helper, 'a2a_report', { task_id: t.task_id, state: 'done', text: 'Экран готов, hmi/Elevator.cmtp' });
  const st2 = await mcp(leader, 'a2a_status', {});
  const task2 = st2.tasks.find((x) => x.id === t.task_id);
  check(task2.state === 'done' && task2.result.includes('Elevator.cmtp'), 'отчёт дошёл до лидера с результатом');

  // хозяин помощника вернулся: его окно шлёт recall — помощник выходит из миссии
  const rec = await api(helper, 'recall', { why: 'хозяин написал агенту' });
  check(rec.was === 'working', 'отзыв: помощник был в работе');
  const st3 = await mcp(leader, 'a2a_status', {});
  check(st3.nodes.find((n) => n.agent === helper).state === 'recalled', 'на схеме помощник — «вернулся к хозяину»');
  box = await api(helper, 'poll', { ready: true, busy: true, owner_idle: 0 });
  check(box.member === null, 'после отзыва миссии в опросе нет');
  check(box.me.free === false && /занят задачей хозяина/.test(box.me.why), 'агент снова у хозяина и не свободен');

  const closed = await mcp(leader, 'a2a_close', { summary: 'Проверка: экран собран' });
  check(closed.ok && closed.mission_id === ask.mission_id, 'миссия закрыта лидером');
  const cookie = await login();
  const t0 = Date.now();
  const liveRes = await fetch(`${BASE}/agents/a2a/live`, { headers: { Cookie: cookie } });
  const live = await liveRes.json();
  trace({ kind: 'http', who: 'человек sysai', via: 'вкладка «Команда агентов»', method: 'GET', url: `${BASE}/agents/a2a/live`,
    what: 'живая схема', status: liveRes.status, ms: Date.now() - t0, note: `миссий в работе: ${live.missions.length}` });
  check(!live.missions.some((m) => m.id === ask.mission_id), 'в живом состоянии страницы миссии больше нет');

  // то, что читает окно (lib/a2a.js): состояние приходит через настоящий HTTP
  const a2a = new A2A({
    request: (action, body) => api(leader, action, body),
    session: { start: async () => 's1', prompt: async () => {}, cancel: async () => {} },
  });
  a2a.setReady(true);
  a2a.ownerAt = Date.now() - 3600 * 1000;
  const snap = await a2a.tick();
  check(snap && snap.on === true && snap.me && typeof snap.me.name === 'string', 'окно (lib/a2a.js) получает состояние через настоящий HTTP');

  console.log(`OK ${ok.length}/${ok.length}`);
  ok.forEach((x, i) => console.log(`  ${i + 1}. ${x}`));
})().catch((err) => { console.error(String(err.message || err)); process.exit(1); });
