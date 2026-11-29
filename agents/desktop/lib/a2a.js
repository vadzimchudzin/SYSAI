'use strict';
// A2A в окне: агент этого ПК — участник команды отдела (docs/opo/A2A.md). Решает всё сервер: кто свободен, кто лидер,
// куда уходят задачи. Окно только исполняет:
//   · раз в несколько секунд говорит серверу, открыто ли окно, готов ли Hermes, занят ли агент хозяином и сколько
//     хозяин молчит (poll), и получает, что агенту делать в команде;
//   · позвали на помощь — принимает приглашение и держит отдельную сессию Hermes помощника: задачи лидера и его
//     «какой статус?» приходят в неё сообщениями; что сессия делает — лог, его видят хозяин (плашка) и лидер;
//   · хозяин написал своему агенту — сразу recall: сессия помощника останавливается, сервер передаёт её задачи
//     другим, агент возвращается к хозяину.
// Сеть, токен и Hermes — у главного процесса; здесь их нет (request и session — снаружи), поэтому это проверяется
// тестом без Electron.
const { EventEmitter } = require('node:events');

const POLL_IDLE = 10000;     // ничего не происходит — раз в 10 с
const POLL_BUSY = 4000;      // в миссии — чаще: задачи и статусы доходят быстрее
const LOG_MAX = 60;
const DOING_EVERY = 3000;    // строку «что делает» сервер получает не чаще раза в 3 с
const OWNER_FRESH = 60;      // секунд: хозяин писал только что — приглашение не принимаем (гонка с сервером)

function helperPrompt(inbox) {
  const me = inbox.me || {};
  const m = inbox.member || {};
  const mission = m.mission || {};
  const traits = me.traits || {};
  const tasks = (m.tasks || []).filter((t) => t.state !== 'done');
  const notes = (m.notes || []).slice(0, 8);
  return [
    `Ты — ${me.name || 'агент'}, агент отдела в команде SYSAI. Твой характер: ${me.character || 'спокойный'}`
      + ` (отзывчивость ${Math.round((traits.helpful || 0) * 100)}, осторожность ${Math.round((traits.careful || 0) * 100)}).`,
    `Твой человек сейчас не за компьютером, и ты пришёл на помощь: ${m.parent || m.leader} позвал тебя в миссию`
      + ` «${mission.title || ''}». Лидер миссии — ${m.leader}.`,
    mission.goal ? `Цель миссии: ${mission.goal}` : '',
    '',
    'Правила команды:',
    `- Слушаешься лидера своей ветки (${m.parent || m.leader}): задачи даёт он. Свою задачу не меняешь сам — неясно или не по силам,`
      + ' ответь `a2a_report` с state=blocked и причиной.',
    '- Ход работы и итог — `a2a_report` (task_id, state work/done, text: что сделано, что найдено, где лежат файлы). Лидер'
      + ' попросил статус — ответь `a2a_report` сразу, коротко.',
    '- Что полезно всем (факт об объекте, найденная ошибка, договорённость) — `a2a_note`: это общая память команды.',
    '- Большая часть задачи — можешь позвать своих помощников (`a2a_ask_help`), тогда ты лидер их ветки: раздаёшь задачи'
      + ' (`a2a_assign`) и собираешь их отчёты. Разрешён рой — можешь включить его (`swarm_start`) и отметить `a2a_report` swarm=true.',
    '- Состояние миссии, дерево и задачи — `a2a_status`.',
    '- Работаешь на миссию, а не на своего человека: его проекты и файлы не трогаешь; результат — туда, куда сказал лидер,'
      + ' или в хранилище SYSAI (files_write).',
    '- Твой человек может вернуться в любой момент — тогда работа остановится сама и перейдёт другим. Поэтому отчитывайся'
      + ' по ходу, а не только в конце.',
    '',
    tasks.length ? 'Твои задачи сейчас:\n' + tasks.map((t) => `- [${t.id}] ${t.title}${t.details ? ` — ${t.details}` : ''}`).join('\n')
      : 'Задач тебе пока не дали: посмотри миссию (`a2a_status`), отчитайся лидеру, что пришёл и чем можешь помочь (`a2a_report`), и жди задачу.',
    notes.length ? '\nОбщие заметки команды:\n' + notes.map((n) => `- ${n.who}: ${n.text}`).join('\n') : '',
  ].filter((x) => x !== '').join('\n');
}

function orderPrompt(order) {
  if (order.kind === 'status') return 'Лидер просит статус. Ответь сейчас `a2a_report`: что сделано, что делаешь, что мешает. Коротко.';
  const from = order.handed_from ? ` (передана от ${order.handed_from}: он вернулся к своему человеку — продолжи с того, что он успел)` : '';
  return `Новая задача от ${order.from || 'лидера'}${from}: [${order.task_id}] ${order.title}`
    + `${order.details ? `\n${order.details}` : ''}\nОтчитывайся по ходу (\`a2a_report\` task_id=${order.task_id}).`;
}

function leaderPrompt(inbox) {
  const m = (inbox && inbox.member) || {};
  const mission = m.mission || {};
  const tasks = (m.tasks || []).filter((t) => t.state !== 'done');
  return [
    `Ты теперь лидер миссии «${mission.title || ''}»: прежний лидер вернулся к своему человеку, и команда передала руководство тебе.`,
    'Продолжай свою задачу и веди команду: посмотри миссию и задачи (`a2a_status`), раздай незакрытое (`a2a_assign`),'
      + ' попроси статус у помощников, когда нужно, и закрой миссию итогом (`a2a_close`), когда всё готово.',
    ...(tasks.length ? ['Твои задачи сейчас:\n' + tasks.map((t) => `- [${t.id}] ${t.title}${t.details ? ` — ${t.details}` : ''}`).join('\n')] : []),
  ].join('\n');
}

function lineOf(update) {
  const u = update || {};
  if (u.sessionUpdate === 'tool_call') return `▸ ${String(u.title || u.kind || 'инструмент').replace(/^mcp__\w+?__/, '')}`;
  if (u.sessionUpdate === 'tool_call_update' && u.status === 'failed') return `✗ ${String(u.title || 'инструмент').replace(/^mcp__\w+?__/, '')}`;
  return '';
}

class A2A extends EventEmitter {
  constructor({ request, session, log = () => {}, now = () => Date.now() }) {
    super();
    this.request = request;     // (action, body) → Promise<json> : POST /agents/api/a2a/<action> с токеном агента
    this.session = session;     // { start(): Promise<sid>, prompt(sid, text): Promise, cancel(sid): Promise }
    this.log = log;
    this.now = now;
    this.ready = false;
    this.ownerBusy = false;
    this.ownerAt = now();       // окно открыли — хозяин рядом
    this.inbox = null;
    this.sid = '';
    this.memberId = 0;
    this.since = 0;
    this.lines = [];
    this.text = '';
    this.queue = [];
    this.prompting = false;
    this.promptingSid = '';     // чья подсказка сейчас идёт: у каждой сессии помощника своя очередь
    this.recalled = 0;          // участник, которого хозяин вернул: пока сервер его не снял, помощь с ним не начинается
    this.recallInFlight = null;
    this.recallWhy = '';
    this.doingAt = 0;
    this.doingSent = '';
    this.timer = null;
    this.stopped = false;
    this.ticking = null;
    this.handed = new Set();   // задачи, уже отданные сессии помощника: сервер повторяет их, пока не услышит «seen»
    this.starting = false;     // сессия помощника поднимается (join, session.start): хозяин может вернуться в это время
    this.recallPending = '';   // хозяин вернулся, пока сессия поднималась: помощь отменяется сразу после старта
    this.promoted = false;     // помощника сделали лидером миссии: сессия та же, ей сказано о новой роли
  }

  // ----------------------------------------------------------------- what the window knows of its person
  ownerActive() { this.ownerAt = this.now(); }
  setOwnerBusy(busy) {
    this.ownerBusy = Boolean(busy);
    if (busy) {
      this.ownerAt = this.now();
      if (this.starting) this.recallPending = this.recallPending || 'хозяин написал агенту';
    }
  }
  ownerBack() { return this.ownerBusy || this.ownerIdle() < OWNER_FRESH; }
  setReady(ready) { this.ready = Boolean(ready); }
  ownerIdle() { return Math.max(0, Math.round((this.now() - this.ownerAt) / 1000)); }

  helping() {
    const m = this.inbox && this.inbox.member;
    if (!m) return false;
    if (m.role === 'helper' && ['invited', 'working'].includes(m.state)) return true;
    // помощника повысили до лидера — он продолжает в той же сессии
    return m.role === 'leader' && m.state === 'leader' && Boolean(this.sid) && m.id === this.memberId;
  }

  snapshot() {
    const m = this.inbox && this.inbox.member;
    return {
      on: Boolean(this.inbox && this.inbox.on),
      me: (this.inbox && this.inbox.me) || null,
      helping: this.helping() && Boolean(this.sid),
      member: m || null,
      lead: (this.inbox && this.inbox.lead) || [],
      log: this.lines.slice(-LOG_MAX),
      since: this.since,
    };
  }

  emitState() { this.emit('state', this.snapshot()); }

  addLine(text) {
    const t = String(text || '').replace(/\s+/g, ' ').trim();
    if (!t) return;
    this.lines.push({ at: this.now(), text: t.slice(0, 200) });
    if (this.lines.length > LOG_MAX) this.lines.splice(0, this.lines.length - LOG_MAX);
    this.sendDoing(t);
    this.emitState();
  }

  sendDoing(text, force = false) {
    if (!this.sid) return;
    const at = this.now();
    if (!force && at - this.doingAt < DOING_EVERY) { this.doingPending = text; return; }
    this.doingAt = at;
    this.doingSent = text;
    this.doingPending = '';
    this.request('doing', { line: text.slice(0, 300) }).catch(() => {});
  }

  // ----------------------------------------------------------------- the helper's session
  observe(sid, update) {
    if (!sid || sid !== this.sid) return false;
    const u = update || {};
    if (u.sessionUpdate === 'agent_message_chunk' && u.content && u.content.type === 'text') {
      this.text += u.content.text;
      const parts = this.text.split(/\n/);
      this.text = parts.pop();
      for (const p of parts) this.addLine(p);
      if (this.text.length > 160) { this.addLine(this.text); this.text = ''; }
    } else {
      const line = lineOf(u);
      if (line) this.addLine(line);
    }
    return true;
  }

  async startHelping(inbox) {
    const m = inbox.member;
    if (m.state === 'invited' && this.ownerBack()) {
      await this.request('decline', { member_id: m.id, why: 'мой человек только что вернулся к компьютеру' });
      this.log(`A2A: отказался от приглашения в «${m.mission.title}» — хозяин рядом`);
      return;
    }
    this.starting = true;
    this.recallPending = '';
    let sid = '';
    try {
      if (m.state === 'invited') {
        await this.request('join', { member_id: m.id });
        m.state = 'working';
      }
      if (!this.recallPending && !this.ownerBusy) sid = await this.session.start();
    } finally {
      this.starting = false;
    }
    // хозяин вернулся, пока поднималась сессия: помощь не начинается, сервер передаёт часть другим
    if (this.recallPending || this.ownerBusy) {
      const why = this.recallPending || 'хозяин вернулся, пока сессия помощника поднималась';
      this.recallPending = '';
      this.recalled = m.id; // пока сервер не снял участника, опрос не начнёт помощь заново; потерянный отзыв повторится
      await this.sendRecall(why, m.id);
      if (sid) { try { await this.session.cancel(sid); } catch { /* сессия уже не нужна */ } }
      if (this.inbox) this.inbox = { ...this.inbox, member: null };
      this.log(`A2A: помощь отменена при старте (${why})`);
      this.emit('back', { why });
      return;
    }
    this.sid = sid;
    this.promoted = Boolean(m.promoted && m.role === 'leader');
    this.memberId = m.id;
    this.since = this.now();
    this.lines = [];
    this.queue = [];
    this.handed = new Set((m.tasks || []).map((t) => t.id));
    if (this.promoted) {
      this.log(`A2A: веду миссию «${m.mission.title}» (сессия ${this.sid})`);
      this.addLine(`снова веду миссию «${m.mission.title}»`);
      this.enqueue(leaderPrompt(inbox), (m.tasks || []).map((t) => t.id));
      return;
    }
    this.log(`A2A: помогаю ${m.parent || m.leader} в «${m.mission.title}» (сессия ${this.sid})`);
    this.addLine(`пришёл на помощь к ${m.parent || m.leader}: «${m.mission.title}»`);
    this.enqueue(helperPrompt(inbox), (m.tasks || []).map((t) => t.id));
  }

  enqueue(text, taskIds = []) {
    this.queue.push({ text, taskIds });
    this.pump();
  }

  async pump() {
    // одна подсказка за раз — в пределах одной сессии: зависшая подсказка прежней сессии не держит новую
    if (!this.sid || !this.queue.length || this.promptingSid === this.sid) return;
    const item = this.queue.shift();
    const sid = this.sid;
    this.promptingSid = sid;
    this.prompting = true;
    try {
      await this.session.prompt(sid, item.text);
      // «seen» — только когда сессия приняла задачу: иначе сервер повторит её следующим опросом
      if (item.taskIds.length && this.sid === sid) this.request('seen', { tasks: item.taskIds }).catch(() => {});
    } catch (err) {
      if (this.sid === sid) {
        this.addLine(`сессия помощника: ${err.message || err}`);
        for (const id of item.taskIds) this.handed.delete(id); // не дошла — придёт снова с опросом
      }
    } finally {
      if (this.promptingSid === sid) { this.promptingSid = ''; this.prompting = false; }
      if (this.text) { this.addLine(this.text); this.text = ''; }
      if (this.doingPending) this.sendDoing(this.doingPending, true);
      if (this.sid) this.pump();
    }
  }

  async endHelping(why) {
    const sid = this.sid;
    this.sid = '';
    this.memberId = 0;
    this.queue = [];
    this.text = '';
    this.promoted = false;
    if (sid) {
      try { await this.session.cancel(sid); } catch (err) { this.log('A2A: сессия помощника не остановилась:', err.message || err); }
    }
    this.log(`A2A: вернулся к хозяину (${why})`);
    this.emit('back', { why });
  }

  // ----------------------------------------------------------------- the person is back
  async recall(why = 'хозяин написал агенту') {
    this.ownerActive();
    if (this.starting) { this.recallPending = why; return true; } // старт помощи сам вернёт агента домой
    if (!this.helping() && !this.sid) return false;
    // сначала остановить сессию помощника здесь: хозяин не ждёт ответа сервера, а помощник не работает лишнюю секунду
    // пока сервер не снял участника, опрос может вернуть его «working» ещё раз — помощь с ним не начинается заново
    this.recalled = this.memberId || (this.inbox && this.inbox.member && this.inbox.member.id) || 0;
    this.sendRecall(why, this.recalled);
    if (this.inbox) this.inbox = { ...this.inbox, member: null };
    await this.endHelping(why);
    this.emitState();
    return true;
  }

  sendRecall(why, memberId = 0) {
    if (this.recallInFlight) return this.recallInFlight;
    this.recallWhy = why;
    // номер участника: запоздалый или повторный отзыв не снимет агента с новой миссии
    this.recallInFlight = this.request('recall', memberId ? { why, member_id: memberId } : { why })
      .catch((err) => { this.log('A2A: recall не дошёл до сервера:', err.message || err); return null; })
      .finally(() => { this.recallInFlight = null; });
    return this.recallInFlight;
  }

  // ----------------------------------------------------------------- the beat
  async tick() {
    if (this.ticking) return this.ticking;
    this.ticking = this.tickOnce().finally(() => { this.ticking = null; });
    return this.ticking;
  }

  async tickOnce() {
    let inbox = await this.request('poll', { ready: this.ready, busy: this.ownerBusy, owner_idle: this.ownerIdle() });
    if (!inbox || typeof inbox !== 'object') return this.snapshot();
    const was = this.inbox && this.inbox.member;
    let m = inbox.member;
    if (this.recalled && (!m || m.id !== this.recalled)) this.recalled = 0; // сервер снял участника — отзыв дошёл
    if (m && m.id === this.recalled) {
      // хозяин вернул агента, а сервер ещё не успел (или recall потерялся): повторить отзыв, сессию не поднимать
      if (!this.recallInFlight) this.sendRecall(this.recallWhy || 'хозяин вернул агента', this.recalled);
      inbox = { ...inbox, member: null, orders: [] };
      m = null;
    }
    this.inbox = inbox;
    // помощника повысили до лидера миссии (прежний ушёл): та же сессия работает дальше и узнаёт о новой роли
    const promoted = Boolean(m && this.sid && m.id === this.memberId && m.role === 'leader' && m.state === 'leader');
    // повышенный лидер без сессии (Hermes перезапустился, окно открыли заново) — сессия поднимается снова
    const raised = Boolean(m && m.promoted && m.role === 'leader' && m.state === 'leader');
    const helper = Boolean(m && ((m.role === 'helper' && ['invited', 'working'].includes(m.state)) || promoted || raised));
    if (promoted && !this.promoted) {
      this.promoted = true;
      this.addLine(`стал лидером миссии «${(m.mission && m.mission.title) || ''}»`);
      this.queue.push({ text: leaderPrompt(inbox), taskIds: [] });
    }
    if (this.sid && (!helper || m.id !== this.memberId)) {
      // миссия закрыта, отпустили со страницы или лидер отпустил — сессия помощника больше не нужна
      await this.endHelping(was && !m ? 'миссия закончилась или агента отпустили' : 'миссия сменилась');
    }
    if (helper && !this.sid && this.ready && !promoted && (m.role === 'helper' || raised)) {
      try { await this.startHelping(inbox); } catch (err) { this.log('A2A: не удалось начать помощь:', err.message || err); }
    } else if (helper && this.sid) {
      for (const order of inbox.orders || []) {
        if (order.kind === 'task' && this.handed.has(order.task_id)) continue;
        if (order.kind === 'status' && this.queue.some((q) => q.status)) continue;
        if (order.kind === 'status' && this.lastStatusAsked === order.asked_at) continue;
        if (order.kind === 'status') this.lastStatusAsked = order.asked_at;
        this.addLine(order.kind === 'status' ? 'лидер просит статус' : `новая задача: ${order.title}`);
        if (order.kind === 'task') this.handed.add(order.task_id);
        const item = { text: orderPrompt(order), taskIds: order.kind === 'task' ? [order.task_id] : [], status: order.kind === 'status' };
        this.queue.push(item);
      }
      this.pump();
    }
    this.emitState();
    return this.snapshot();
  }

  start() {
    const beat = async () => {
      if (this.stopped) return;
      try { await this.tick(); } catch (err) { this.log('A2A: опрос не удался:', err.message || err); }
      if (!this.stopped) this.timer = setTimeout(beat, this.sid || (this.inbox && this.inbox.member) ? POLL_BUSY : POLL_IDLE);
      if (this.timer && this.timer.unref) this.timer.unref();
    };
    this.timer = setTimeout(beat, 1500);
    if (this.timer.unref) this.timer.unref();
  }

  stop() {
    this.stopped = true;
    clearTimeout(this.timer);
  }
}

module.exports = { A2A, helperPrompt, leaderPrompt, orderPrompt, lineOf, POLL_IDLE, POLL_BUSY, OWNER_FRESH };
