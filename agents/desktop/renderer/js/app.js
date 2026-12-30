import { invoiceRequest, invoicePhotoSelection, makeInvoiceJob, saveChatInvoice, cancelChatInvoice, batchId, batchPromptContext, invoiceTurnReady } from './supply-chat.mjs';
// The window: conversations with the agent on the left, the conversation in the middle, the working pane (a file,
// this computer's folders, SYSAI's storage) on the right, the state of the agent at the bottom. Hermes is reached
// through the main process (ACP over stdio); everything here is drawing and the person's choices.
import { h, icon, clear, when, group, basename, debounce } from './dom.js';
import { Conversation } from './chat.js';
import { Preview } from './preview.js';
import { Explorer, StorageView } from './explorer.js';
import { ProjectsView } from './projects.js';
import { SupplyView, incompleteExtractionWarning } from './supply.js';
import { QUEUES } from './supply-model.mjs';
import { chatStarters } from './chat-starters.mjs';
import { normalizeWorkspace, defaultTab, tabAllowed } from './workspace.mjs';
import { TendersView, tenderRequest } from './tenders.js';
import { compileCards, compiledAnswer, traceSeen } from './decisions.mjs';
import { SignalCheckView } from './signalcheck.js';
import { CanvasView, isProject } from './canvas.js';
import { Composer } from './composer.js';
import { openMenu, toast } from './ui.js';
import { SwarmPanel } from './swarm.js';
import { initTeam } from './a2a.js';
import { ensureLoaded } from './session-load.mjs';
import { reserveSend, releaseSend } from './send-lock.mjs';
import { split as splitChips, wrap } from './chips.mjs';
import { enqueue, dequeue, next as nextQueued, release as releaseQueue, hold, restore, heldReport, forget, messagesWaiting } from './queue.mjs';
import { applyAllowed, liveLine } from './combs.mjs';
import { LoopGuard, steerText, stopNotice, autoLimitNotice, resultSteerText, resultSteerNotice, resultStopNotice } from './loopguard.mjs';
import { failedTurn, shouldNudge, nudgesAfterTurn, projectInWork, shouldRetry, sessionLost, MAX_NUDGES, MAX_RETRIES, RETRY_DELAYS_MS, NUDGE_TEXT, RETRY_TEXT, CUT_TEXT } from './keepgoing.mjs';
import { shouldResume, briefOf, resumeText } from './resume.mjs';
import { planFromStages } from './livebar.mjs';
import { MODEL_OPTION, modelPlan, stageUpdated, handsOver, handoffNotice, handoffText } from './stagemodel.mjs';
import { swarmBusy, swarmEnded, swarmLine, swarmWakeText } from './swarmwatch.mjs';

const api = window.sysai;
const $ = (id) => document.getElementById(id);
const THEME_KEY = 'sysai.theme';

// Тема окна: тёмная — «кабинет вечером», светлая — «кабинет днём». Выбор помнится; в первый раз — как в системе.
function themeChoice() {
  const saved = localStorage.getItem(THEME_KEY);
  if (saved === 'light' || saved === 'dark') return saved;
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}
function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  localStorage.setItem(THEME_KEY, theme);
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) meta.setAttribute('content', theme);
}
applyTheme(themeChoice());
const BG = '#121210';
const BG2 = '#181816';

const S = {
  info: {},
  acp: { state: 'starting' },
  readyGen: -1,
  sessions: [],
  cursor: null,
  listing: false,
  listError: '',
  convs: new Map(),
  current: '',
  draft: '',
  creating: null,
  askKind: new Map(),
  stuck: true,
  upd: null, // {ok, update, why, error, offered, local, log} — «Проверить обновление» и плашка в окне
  updHidden: false,
  // Разговоры, которые окно держит само (<SYSAI>\chats): переживают перезапуск, обновление и новый профиль агента
  stored: new Map(), // id → {id, title, project, cwd, updated, messages}
  deleted: new Set(), // что человек удалил: Hermes может всё ещё перечислять эту сессию
  projectChat: new Map(), // имя проекта → id его чата (один разговор на проект, .sysai/dialogs.json)
  projectDialogs: new Map(), // имя проекта → Set id разговоров, которые окно вело в нём
  alias: new Map(), // id сессии Hermes → id разговора окна (когда Hermes завёл новую для восстановленной истории)
  job: null, // {stage, at, offered, note, base, status} — «Установить»: что делает синхронизатор прямо сейчас
  busy: false, // идёт ли хоть один ход: главный процесс держит ПК без сна (lib/awake.js)
  // агент упал посреди хода: какие разговоры прервались и когда, итоги роя, ждущие выкинутый разговор, когда будили
  interrupted: new Map(), // id → когда прервался
  pendingWake: new Map(), // id → текст итога роя
  resumedAt: new Map(), // id → когда окно последний раз будило его само
};

const SAVE_MS = 500;
const saveTimers = new Map();

// Очереди разговоров, застигнутые падением агента, живут в renderer/js/queue.mjs (hold/restore/heldReport/
// forget): сам агент не может их отправить (ход кончился ошибкой), а объекты разговоров `afterReady` выкидывает.
// Сообщение, написанное человеком, не должно пропадать молча; запись живёт 15 минут и снимается удалением разговора.

let composer;
let swarmPanel = null;
// Рой, который агент запустил сам: прошлое состояние и разговор, чей агент его запустил (ему строка статуса и итог)
let swarmPrev = null;
let swarmOwner = '';
let team = null; // команда отдела (A2A): плашка «Агент занят задачей» и помощники сбоку
// Сколько отправок хозяина сейчас в работе (во всех разговорах). Агент «занят хозяином», пока это число > 0:
// флаг снимается на любом выходе из send — и при ошибке загрузки разговора или вложений тоже.
let ownerRuns = 0;
function ownerRun(delta) {
  ownerRuns = Math.max(0, ownerRuns + delta);
  if (api.a2a) api.a2a.owner(ownerRuns > 0).catch(() => {});
}
let pane;

// ---------------------------------------------------------------------------------------------- conversations
function current() {
  return S.convs.get(S.current) || null;
}

function makeConv(id) {
  const conv = new Conversation(id, {
    onGrow: (c) => { if (c.id === S.current) stick(); },
    onChange: onConvChange,
    openPath: (p, line) => openPath(p, line),
    respond: async (reqId, result) => {
      S.askKind.delete(reqId);
      await api.acp.respond(reqId, result);
    },
    copy: (text) => api.clipboard.write(text).then(() => toast('Скопировано', 'ok', 1500)),
    onRecord: () => saveConv(conv),
    compileCard: (kind) => compileInChat(conv, kind),
    onToolDone: (c, data) => onToolDone(c, data),
  });
  conv.guard = new LoopGuard();
  // очередь, застигнутая падением агента: вернулась в тот же разговор и ждёт человека, а не уходит сама
  const held = restore(id);
  if (held && held.length) {
    conv.queue = [...held];
    conv.queueHeld = true;
  }
  S.convs.set(id, conv);
  return conv;
}

function onConvChange(conv, what) {
  const here = conv.id === S.current;
  if (what === 'title') {
    const s = S.sessions.find((x) => x.sessionId === conv.id);
    if (s) s.title = conv.title;
    drawSessions();
    if (here) drawTop();
  } else if (what === 'config' || what === 'commands') {
    if (here) { composer.update(); drawStatus(); }
  } else if (what === 'usage') {
    if (here) drawStatus();
  } else if (what === 'plan') {
    if (here) { composer.drawPlan(); composer.drawLive(); }
  } else if (what === 'stages') {
    stagePlan(conv);
  } else if (what === 'live') {
    if (here) composer.drawLive();
  } else if (what === 'running' || what === 'ask') {
    drawSessions();
    if (here) {
      if (what === 'ask' && S.info.workspace === 'supply') drawThread();
      composer.update(); composer.drawPlan(); composer.drawLive();
    }
    drawStatus();
    const busy = [...S.convs.values()].some((c) => c.running);
    $('brand-tile').classList.toggle('live', busy);
    // пока идёт ход, ПК не засыпает (lib/awake.js); говорим главному процессу только о перемене
    if (busy !== S.busy) { S.busy = busy; if (api.busy) api.busy(busy).catch(() => {}); }
  }
}

// ------------------------------------------------------------------- разговоры на этом компьютере (lib/chats.js)
// What the window keeps of a conversation, and when: the person's message and each finished answer are written at
// once (the window can be closed mid-answer), the growing text — half a second after it stops changing.
function docOf(conv) {
  const s = S.sessions.find((x) => x.sessionId === conv.id);
  const project = projectOf(conv.cwd || (s && s.cwd) || '');
  return conv.doc({ project: project ? project.name : '', title: conv.title || (s && s.title) || '' });
}

function saveConv(conv, now = false) {
  if (conv.draft && conv.empty) return;
  const timer = saveTimers.get(conv.id);
  if (timer) clearTimeout(timer);
  saveTimers.delete(conv.id);
  const go = () => {
    api.chats.write(docOf(conv)).then((sum) => { if (sum) S.stored.set(sum.id, sum); }).catch(() => {});
  };
  if (now) go();
  else saveTimers.set(conv.id, setTimeout(go, SAVE_MS));
}

async function loadStored() {
  const got = await api.chats.list().catch(() => null);
  if (!got) return;
  S.stored = new Map((got.dialogs || []).map((d) => [d.id, d]));
  S.deleted = new Set(got.deleted || []);
  mergeStored();
  drawSessions();
}

// A conversation Hermes does not list (another profile, another computer, a made-anew profile after an update) is
// still here: it is shown in the list and opens from our copy. The ones the person deleted are not.
function mergeStored() {
  const seen = new Set(S.sessions.map((s) => s.sessionId));
  for (const d of S.stored.values()) {
    if (S.deleted.has(d.id) || seen.has(d.id)) continue;
    S.sessions.push({ sessionId: d.id, title: d.title || '', updatedAt: d.updated || '', cwd: d.cwd || '',
      local: true, stored: true });
  }
  S.sessions.sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
}

// «Удалить разговор»: a native question first — the history of this computer goes, the files and the projects the
// conversation was about stay where they are.
async function deleteConv(id) {
  const conv = S.convs.get(id);
  const s = S.sessions.find((x) => x.sessionId === id);
  const title = (conv && conv.title) || (s && s.title) || 'Без названия';
  const ask = await api.ui.confirm({
    kind: 'warning',
    title: 'Удалить разговор',
    message: `Удалить разговор «${title}»?`,
    detail: 'История разговора будет удалена с этого компьютера. Файлы, проекты и всё, что агент сделал в них, останутся.',
    buttons: ['Отмена', 'Удалить'],
    defaultId: 0,
    cancelId: 0,
  }).catch(() => ({ response: 0 }));
  if (ask.response !== 1) return;
  saveTimers.delete(id);
  try {
    await api.chats.delete(id);
  } catch (err) {
    toast(`Разговор не удалился: ${err.message}`, 'err', 8000);
    return;
  }
  const inProject = projectOfSession(id);
  if (inProject) {
    api.projects.forgetDialog(inProject.name, id).catch(() => {});
    if (S.projectChat.get(inProject.name) === id) S.projectChat.delete(inProject.name);
  }
  S.deleted.add(id);
  S.stored.delete(id);
  forget(id); // удержанная очередь удалённого разговора не вернётся и не посчитается в плашке
  S.sessions = S.sessions.filter((x) => x.sessionId !== id);
  S.convs.delete(id);
  if (S.current === id) {
    S.current = '';
    localStorage.removeItem('sysai.session.last');
    drawThread();
    drawTop();
    try { await newDraft(); } catch { /* агент ещё не запустился: пустой экран скажет об этом сам */ }
  }
  drawSessions();
  toast('Разговор удалён.', 'ok', 3000);
}

// The project a folder belongs to: «SYSAI Проекты/<проект>/…» → {name, path}; null — not a project.
function projectOf(cwd) {
  if (S.info?.workspace !== 'plc') return null;
  const root = String((S.auto && S.auto.root) || '');
  const dir = String(cwd || '');
  if (!root || dir.length <= root.length + 1 || dir.slice(0, root.length).toLowerCase() !== root.toLowerCase() || !/[\\/]/.test(dir[root.length])) return null;
  const name = dir.slice(root.length + 1).split(/[\\/]/)[0];
  return name ? { name, path: `${root}${dir[root.length]}${name}` } : null;
}

// План над полем для разговора проекта: этапы из pipeline.json (livebar.planFromStages), пока у агента нет своего todo
async function stagePlan(conv) {
  const project = projectOf(conv && conv.cwd);
  if (!project) return;
  const info = await api.projects.info(project.name).catch(() => null);
  conv.stagePlan = planFromStages(info && info.pipeline);
  if (conv.id === S.current) { composer.drawPlan(); composer.drawLive(); }
}

function projectOfSession(id) {
  const conv = S.convs.get(id);
  const s = S.sessions.find((x) => x.sessionId === id);
  return projectOf((conv && conv.cwd) || (s && s.cwd) || '');
}

// A request from «Проекты» («Продолжить», a stage, «Создать проект», «Документация») goes into the project's chat:
// one conversation per project, where all the work on it is (просьба владельца 02.12: раньше каждая кнопка
// открывала новый разговор, и список зарастал разговорами одного проекта). Чата у проекта ещё нет, или он остался
// на другом компьютере — новый разговор в папке проекта становится его чатом с первого сообщения.
function chatHere(id) {
  return Boolean(id) && !S.deleted.has(id) && (S.convs.has(id) || S.stored.has(id) || S.sessions.some((s) => s.sessionId === id));
}

async function askInProject(text, project) {
  if (project) {
    const conv = current();
    const chat = await api.projects.chat(project.name).catch(() => '');
    if (chat) S.projectChat.set(project.name, chat);
    if (chatHere(chat)) {
      if (!conv || conv.id !== chat) selectConv(chat);
    } else if (!(conv && conv.empty && !conv.running && conv.cwd === project.path)) {
      try {
        const d = await newDraft({ cwd: project.path });
        d.claimChat = project.name;
      } catch (err) {
        toast(`Разговор в проекте не начался: ${err.message}`, 'err');
      }
    } else {
      conv.claimChat = project.name;
    }
  }
  // кнопка — плашка над полем, а не простыня текста: поручение уходит агенту при отправке (chips.mjs)
  composer.chip(project && project.label ? `${project.name} · ${project.label}` : (project && project.name) || 'Задача', text);
}

// «Далее» в карточке «Выбор»: выбор уходит агенту в чат проекта, а окно человека остаётся где было — ни нового
// разговора, ни перехода (просьба владельца 02.12: «чтобы ему улетала эта инфа, минуя моё окно»). Агент занят —
// сообщение встаёт в очередь чата проекта и уйдёт по концу хода. Чата проекта на этом ПК нет — заводится тихо.
async function tellProject(text, project) {
  let chat = await api.projects.chat(project.name).catch(() => '');
  let conv = null;
  if (chatHere(chat)) {
    conv = S.convs.get(chat);
    if (!conv) {
      conv = makeConv(chat);
      conv.draft = false;
      const s = S.sessions.find((x) => x.sessionId === chat);
      if (s) { conv.title = conv.title || s.title || ''; conv.cwd = conv.cwd || s.cwd || ''; }
      if (!conv.cwd) conv.cwd = project.path;
    }
  } else {
    conv = await newDraft({ select: false, cwd: project.path });
    conv.claimChat = project.name;
    chat = conv.id;
  }
  S.projectChat.set(project.name, chat);
  if (conv.running || (conv.queue || []).length) {
    enqueue(conv, { text, files: [] });
    if (conv.id === S.current) composer.update();
    toast(`Выбор передан агенту: уйдёт, как только он закончит текущий шаг (${project.name})`, 'ok', 4000);
    return true;
  }
  const ok = await send({ text, files: [] }, conv, { auto: true });
  if (ok !== false) toast(`Выбор передан агенту в чат проекта ${project.name}`, 'ok', 3500);
  drawSessions();
  return ok !== false;
}

// Агент собрал файл проекта — в диалоге, под вызовом, плашка компиляции: лого среды из решений проекта, «Открыть в …»
// (pane.projects.openIn — как на странице проекта), «Скомпилировалось» / «Есть ошибки» уходят агенту плашкой сразу.
// «Скомпилировалось» о программе шкафа сначала пишет запись о чистой сборке рядом с его файлом проекта (источник —
// инженер), потом говорит агенту: этап закрывает запись. След компиляции (.compileinfo) только подсказывает.
// Этап «Компиляция» уже закрыт (разговор поднят из истории) — плашки нет.
const COMPILE_LOGO = { me: 'Machine Expert', hawell: 'Haiwell Happy', easybuilder: 'EasyBuilder Pro', oni: 'ONI Visual Studio' };
function compileInChat(conv, kind) {
  const project = projectOf(conv.cwd || '');
  if (!project) return null;
  const sameFile = (a, b) => {
    const norm = (x) => String(x || '').replace(/\\/g, '/').toLowerCase();
    const x = norm(a); const y = norm(b);
    if (!x || !y) return false;
    return x === y || x.endsWith('/' + y) || y.endsWith('/' + x);
  };
  const hmi = kind === 'hmi';
  const outer = h('div', { class: 'chat-compile-units', hidden: true });
  // одна карточка: side — среда и файл, ask(what) — текст агенту, title — шкаф («ПЛК 1») или '', unit — его id или ''
  const card = (info, side, ask, title, name, unit = '') => {
    const box = h('div', { class: 'pj-compile-q chat-compile' });
    const open = !hmi ? side.open : side.ready && side.id ? { id: side.id, title: side.program, file: side.file } : null;
    const program = side.program || COMPILE_LOGO[side.id] || (hmi ? 'среде панели' : 'среде контроллера');
    const say = (what, label) => {
      const text = ask(what);
      if (!text) return;
      for (const b of box.querySelectorAll('button')) b.disabled = true;
      send({ text: wrap([{ label: `${info.name} · ${title ? `${title}: ` : ''}${label}`, text }], ''), files: [] }, conv);
    };
    // программа шкафа: сначала запись о чистой сборке, потом поручение; запись не сделана — агенту ничего не уходит.
    // Экраны записи о сборке не имеют (порог стоит перед ними, а не за ними) — их ответ уходит как раньше.
    const compiled = () => (hmi ? say('hmiCompiled', 'экраны скомпилированы') : compiledAnswer(
      () => api.projects.confirmBuild(info.name, open?.controllerRequest),
      () => say('compiled', 'скомпилировано без ошибок'),
      (err) => toast(`Запись о сборке не сделана: ${err.message}. Агенту ничего не отправлено.`, 'err', 9000)));
    const openApp = () => pane.projects.openIn(open, info.name);
    // лого — тоже кнопка «открыть в программе»; скомпилировали там — окно увидит след компиляции. След программы ПЛК
    // (.compileinfo) — подсказка, а не слово инженера: карточка пишет «похоже, скомпилировано» и ждёт кнопку.
    const seen = h('span', { class: 'compile-seen', hidden: true });
    if (open && api.apps.onCompiled) {
      const off = api.apps.onCompiled((ev) => {
        // тот же формат — ещё не тот проект: у двух проектов (и у двух шкафов) может быть одна программа
        if (!ev || ev.id !== open.id || !box.isConnected || !sameFile(ev.file, open.file)) return;
        if (off) off();
        const trace = traceSeen(hmi, open.title, ev.at);
        seen.textContent = trace.text;
        seen.classList.toggle('hint', !trace.send);
        seen.hidden = false;
        if (trace.send) say(trace.send, trace.label);
      });
    }
    const what = hmi ? `Экраны собраны — скомпилируйте в ${program}`
      : title ? `${title}: проект собран — скомпилируйте в ${program}` : `Проект собран — скомпилируйте в ${program}`;
    const here = !hmi && (!open || open.id === 'me') && side.id !== 'hawell' && ask('compileHere');
    box.append(open ? h('button', { class: 'logo-btn', title: `Открыть в ${open.title}`, onclick: openApp },
      h('img', { class: 'logo', src: `img/format-${open.id}.svg`, alt: open.title }))
      : side.id ? h('img', { class: 'logo', src: `img/format-${side.id}.svg`, alt: program }) : icon('code', 'sm'),
    h('div', {}, h('b', { text: what }), name ? h('span', { text: name }) : null,
      h('span', { text: !open ? 'Файл для среды не найден в проекте: откройте его вручную и скажите, что вышло.'
        : hmi ? 'Откройте, скомпилируйте и скажите, что вышло. Загрузить на панель можно прямо из среды.'
          : open.id === 'me' ? 'Скомпилируйте здесь — или откройте (лого), скомпилируйте в Machine Expert и нажмите «Скомпилировалось».'
            : 'Откройте, скомпилируйте и скажите, что вышло. Подключиться к контроллеру можно прямо из среды.' }), seen),
    h('div', { class: 'pj-compile-acts' },
      here ? h('button', { class: 'btn sm', onclick: () => say('compileHere', 'скомпилировать здесь') },
        icon('play', 'sm'), h('span', { text: 'Скомпилировать здесь' })) : null,
      open ? h('button', { class: 'open-app', onclick: openApp },
        h('img', { src: `img/format-${open.id}.svg`, alt: '' }), h('span', { text: `Открыть в ${open.title}` })) : null,
      h('button', { class: 'btn sm ok', disabled: !hmi && !open?.controllerRequest, onclick: compiled }, icon('check', 'sm'), h('span', { text: 'Скомпилировалось' })),
      h('button', { class: 'btn sm warn', onclick: () => say(hmi ? 'hmiCompileErrors' : 'compileErrors', 'ошибки компиляции') }, icon('alert', 'sm'), h('span', { text: 'Есть ошибки' }))));
    return box;
  };
  (async () => {
    const info = await api.projects.info(project.name);
    const pl = info.pipeline || {};
    const stage = (pl.stages || []).find((x) => x.stage === (hmi ? 'hmi' : 'build'));
    // экраны агент сам отмечает готовыми до компиляции инженером — для них карточка уходит по ответу (hmi_compiled)
    const settled = hmi ? Boolean((pl.facts || {}).hmi_compiled) : stage && stage.state === 'done';
    if (!stage || stage.skipped || settled) { outer.remove(); return; }
    const plan = await api.apps.plan(info.path, pl.facts || {}).catch(() => null);
    const env = { ...plan?.environment, controllers: info.controllerCards || [] };
    if (!hmi) {
      for (const c of compileCards(pl, env)) {
        const asks = c.unit ? (info.prompts.units || {})[c.unit] || {} : info.prompts;
        outer.append(card(info, c, (what) => asks[what] || '', c.title, c.name, c.unit));
      }
      if (!outer.childElementCount) { outer.remove(); return; }
    } else {
      outer.append(card(info, env.hmi || {}, (what) => info.prompts[what] || '', '', ''));
    }
    outer.hidden = false;
    if (conv.id === S.current) stick();
  })().catch(() => outer.remove());
  return outer;
}

async function newChat() {
  const conv = current();
  if (conv && conv.draft && conv.empty) { composer.focus(); return; }
  try {
    const project = conv && projectOf(conv.cwd); // «новый разговор» from a project's conversation stays in the project
    await newDraft(project ? { cwd: project.path } : {});
  } catch (err) {
    toast(`Новый разговор не начался: ${err.message}`, 'err');
  }
}

// cwd — the folder the conversation works in (a project); without it — the person's home folder.
async function newDraft({ select = true, cwd = '' } = {}) {
  const ready = S.convs.get(S.draft);
  if (ready && ready.draft && ready.empty && (ready.cwd || '') === cwd) {
    if (select) selectConv(ready.id);
    return ready;
  }
  if (S.creating && S.creatingCwd !== cwd) await S.creating.catch(() => {});
  if (!S.creating) {
    S.creatingCwd = cwd;
    S.creating = (async () => {
      const res = await api.acp.request('session/new', cwd ? { cwd } : {});
      const conv = makeConv(res.sessionId);
      conv.loaded = true;
      conv.cwd = cwd;
      conv.config = res.configOptions || [];
      S.draft = conv.id;
      return conv;
    })().finally(() => { S.creating = null; });
  }
  const conv = await S.creating;
  if (select) selectConv(conv.id);
  return conv;
}

function selectConv(id) {
  saveScroll();
  S.current = id;
  let conv = S.convs.get(id);
  if (!conv) {
    conv = makeConv(id);
    conv.draft = false;
  }
  const s = S.sessions.find((x) => x.sessionId === id);
  if (s && !conv.title && s.title) conv.title = s.title;
  if (s && s.cwd && !conv.cwd) conv.cwd = s.cwd;
  if (!conv.draft) localStorage.setItem('sysai.session.last', id); // opened again when the window starts
  drawThread();
  drawSessions();
  drawTop();
  drawStatus();
  composer.setConversation(conv);
  if (!conv.loaded && !conv.loading && S.acp.state === 'ready') loadConv(conv);
  composer.focus();
}

async function loadConv(conv) {
  if (conv.loaded) return true;
  conv.loading = true;
  const pending = ensureLoaded(conv, async () => {
    // Local batch turns are not present in Hermes' replay. Keep the complete
    // local journal; a later ordinary question can start a fresh Hermes turn.
    if (S.stored.has(conv.id) || conv.id.startsWith('invoice-chat-')) {
      const kept = await api.chats.read(conv.id).catch(() => null);
      if (kept?.messages?.some(message => message.t === 'supply_batch')) {
        conv.restore(kept.messages);
        conv.hermes = kept.hermes || '';
        conv.cwd = conv.cwd || kept.cwd || '';
        conv.title ||= kept.title || '';
        return true;
      }
    }
    try {
      const res = await api.acp.request('session/load', conv.cwd ? { sessionId: conv.id, cwd: conv.cwd } : { sessionId: conv.id });
      if (res && Array.isArray(res.configOptions)) conv.config = res.configOptions;
      conv.loaded = true;
      // Hermes knows the session but said nothing about what was in it (a profile that keeps titles only, a build
      // that stopped replaying history): the conversation is drawn from our copy, and the next message goes into
      // the same session. The wait gives a Hermes that does replay time to send the first chunks.
      if (conv.empty) {
        await new Promise((done) => setTimeout(done, 1500));
        if (conv.empty) {
          const kept = await api.chats.read(conv.id).catch(() => null);
          if (kept && Array.isArray(kept.messages) && kept.messages.length) conv.restore(kept.messages, { archived: false });
        }
      }
      return true;
    } catch (err) {
      // Hermes no longer knows it (a profile made anew, another computer, an update): the history is on this
      // computer, so the conversation opens anyway — the next message continues it in a new session.
      const kept = await api.chats.read(conv.id).catch(() => null);
      if (kept && Array.isArray(kept.messages) && kept.messages.length) {
        conv.restore(kept.messages);
        conv.hermes = kept.hermes || '';
        conv.cwd = conv.cwd || kept.cwd || '';
        if (!conv.title && kept.title) conv.title = kept.title;
        toast('Агент не помнит этот разговор — история показана с этого компьютера. Следующее сообщение продолжит её в новой сессии агента.', 'info', 9000);
        return true;
      }
      conv.notice(`Разговор не открылся: ${err.message}`, 'err');
      return false;
    }
  });
  drawThread();
  const loaded = await pending;
  conv.loading = false;
  if (S.current === conv.id) {
    drawThread();
    composer.setConversation(conv);
    drawStatus();
    S.stuck = true;
    stick();
  }
  return loaded;
}

// `target` — разговор, куда отправлять: сообщение из очереди уходит туда, где его написали, даже если открыт другой.
// «Рой: вкл» в настройках агента: каждый ход напоминает агенту, что рой можно подключить к задаче (swarm_start). Плашкой — человек
// видит в чате, что рой был предложен; соты только читают и сверяют, пишет файлы сам агент.
function withSwarm(text) {
  const p = composer && composer.swarmPrefs;
  if (!composer || !composer.swarmCap || !p || !p.on) return text;
  const n = composer._swarmCells();
  return wrap([{ label: `Рой · до ${n} сот`, text: `Рой включён: до ${n} сот. Если в этой задаче есть независимые части — `
    + 'прочитать и сверить ТЗ и схемы, проверить сигналы, механизмы, программу или экраны по частям, много файлов — подключи '
    + 'рой: swarm_start (части — в items), ход — swarm_status, отчёт рой кладёт в папку проекта. Соты только читают и '
    + 'сверяют; пишешь и правишь файлы ты сам по их отчёту. Мелкую задачу делай без роя.' }], text);
}

// One queue for chat attachments. The Supply view already signals when its
// initial readiness check or another operation finishes; do not poll or start
// a competing refresh while that operation is running.
function chatInvoiceQueue(isCurrent, save) {
  const waiting = new Map();
  let draining = false, scheduled = false;
  const deferRetry = (job, changed) => {
    waiting.delete(job);
    job.phase = 'upload_error';
    job.detail = 'Проверьте подключение к накладным и повторите сохранение.';
    changed();
  };
  const wake = () => {
    if (draining || scheduled || !waiting.size) return;
    scheduled = true;
    queueMicrotask(async () => {
      scheduled = false;
      draining = true;
      try {
        for (const [job, {view, current, changed}] of waiting) {
          if (job.id || !job.paths?.length) {
            waiting.delete(job);
            continue;
          }
          if (!isCurrent(view, current)) { deferRetry(job, changed); continue; }
          if (view.busy || view.batchRunning) break;
          if (view.status !== 'connected' && (!job.scope || job.scope === view.scope)) {
            try { await view.refresh(); } catch { /* Keep the attachment available for explicit retry. */ }
            if (!isCurrent(view, current)) { deferRetry(job, changed); continue; }
            if (view.busy || view.batchRunning) break;
          }
          waiting.delete(job);
          // A job bound to a known registration must not follow a scope change.
          // Keep the instruction in chat, but release its stale attachment paths.
          if (job.scope && job.scope !== view.scope) {
            job.paths = null;
            job.phase = 'cancelled';
            job.detail = 'Подключение изменилось. Прикрепите фото заново в нужном рабочем пространстве.';
            changed();
            continue;
          }
          if (view.status !== 'connected' || !view.scope) {
            deferRetry(job, changed);
            continue;
          }
          // Initial startup jobs had no scope when queued. Bind the whole
          // waiting cohort now, before another registration can become active.
          for (const [next, queued] of waiting) if (queued.view === view) next.scope ||= view.scope;
          job.scope ||= view.scope;
          await save(view, job, changed);
        }
      } finally { draining = false; }
    });
  };
  return { wake, enqueue(view, current, job, changed) {
    if (waiting.has(job) || job.active || job.id || !job.paths?.length) return;
    job.scope ||= view.scope;
    job.phase = 'connecting';
    job.detail = '';
    waiting.set(job, {view, current, changed});
    changed();
    wake();
  } };
}

const chatInvoiceUploads = chatInvoiceQueue((view, conv) => S.info.workspace === 'supply' &&
  pane?.supply === view && S.convs.get(conv.id) === conv && !S.deleted.has(conv.id), saveChatInvoice);

function drawInvoiceBatch(conv, block) {
  if (block.type !== 'supply_batch') return;
  const view = pane?.supply;
  const job = block.job;
  const id = block.rec.id;
  const enabled = S.info.workspace === 'supply' && !!view;
  const scopeValid = !job?.scope || job.scope === view?.scope;
  const batch = enabled && scopeValid && view.status === 'connected' && batchId(id) ? view.durable.get(id) : null;
  if (batch && invoiceTurnReady(job, batch, view.scope)) scheduleInvoiceTurn(conv, block);
  const busy = Boolean(view?.busy || view?.batchRunning || job?.active);
  const retryBlocked = !!batch && view.batchHasUnsavedCard(id);
  const signature = JSON.stringify([enabled, scopeValid, busy, batch, job?.phase, job?.detail, view?.ocrReadiness, id, retryBlocked, block.error, job?.turn, S.acp.state]);
  if (block.signature === signature) return;
  block.signature = signature;
  const statuses = { uploaded:'Фото сохранены', running:batch?.groups?.length ? 'Распознаём накладные…' : 'Группируем страницы…',
    needs_confirmation:'Подтвердите распределение страниц', completed:'Накладные готовы к сверке',
    partial:'Не все документы готовы', failed:'Обработка не завершилась' };
  const phases = { connecting:'Проверяем подключение…', uploading:'Сохраняем фото…', starting:'Запускаем распознавание…',
    upload_error:'Фото не подтверждены', cancelled:'Повтор отменён', recognition_error:'Запуск не подтверждён' };
  const detail = enabled && scopeValid && (!batch || batch.status === 'uploaded') ? job?.detail : '';
  const status = !enabled ? 'Доступно в рабочем пространстве «Снабжение».' : !scopeValid && id ? 'Доступ к сохранённым фото изменился.' :
    phases[job?.phase] && (!batch || batch.status === 'uploaded') ? phases[job.phase] : batch ? (statuses[batch.status] || 'Состояние не подтверждено') :
    id ? 'Проверить состояние сохранённых фото можно в накладных.' : 'Сохранение фото не подтверждено. Уже сохранённые снимки доступны в накладных.';
  const action = (label, onClick, disabled = busy) => h('button', {class:'btn', type:'button', text:label, disabled, onclick:onClick});
  const groups = batch?.groups || [];
  const ready = groups.filter(group => group.status === 'completed' && batchId(group.invoice_id));
  const partial = batch && batch.status !== 'running' ? groups.filter(group => group.error === 'extraction_incomplete' && batchId(group.invoice_id)) : [];
  const changed = () => updateInvoiceBlock(conv, block);
  const showResults = batch?.status === 'needs_confirmation' ? 'Проверить распределение страниц' :
    batch?.status === 'completed' && ready.length === 1 ? 'Открыть накладную' : 'Показать накладные';
  block.card.replaceChildren(h('strong', {text:'Обработка накладных'}), h('p', {role:'status', text:status}),
    ...[detail && h('p', {text:detail}), batch && ['completed','partial','failed'].includes(batch.status) && job?.instruction &&
      (job.turn === 'error' ? h('p', {text:'Запрос агенту не подтверждён. При необходимости задайте его повторно отдельным сообщением.'}) :
        !job.turn && S.acp.state !== 'ready' ? h('p', {text:'Запрос будет отправлен, когда агент подключится.'}) : null), enabled && batch && block.error && h('p', {text:block.error}),
      partial.length > 0 && h('p', {text:incompleteExtractionWarning}),
      retryBlocked && h('p', {text:'Сохраните правки открытого черновика перед повторным распознаванием.'}), groups.length > 0 && h('p', {text:`Карточек готово: ${ready.length} из ${groups.length}`}),
      enabled && !id && job?.paths && job.phase === 'upload_error' && action('Повторить сохранение', () => chatInvoiceUploads.enqueue(view, conv, job, changed)),
      enabled && !id && job?.paths && job.phase === 'upload_error' && action('Отменить повтор', () => { if (cancelChatInvoice(job)) changed(); }),
      enabled && id && !batch && scopeValid && action('Обновить состояние', () => view.refresh()),
      enabled && id && !batch && scopeValid && action('Открыть список накладных', () => view.showChatBatch(id)),
      batch && action(showResults, () => view.showChatBatch(id)),
      batch && (batch.status === 'running' || job?.phase === 'recognition_error') && action('Обновить состояние', () => view.refresh()),
      batch && ['uploaded','partial','failed'].includes(batch.status) && action(batch.status === 'uploaded' ? 'Распознать фото' : 'Повторить обработку',
        async () => {
          block.error = await view.actOnBatch(id) || '';
          drawInvoiceBatch(conv, block);
        }, busy || retryBlocked || !!view.ocrReadiness),
    ].filter(Boolean));
}

function scheduleInvoiceTurn(conv, block) {
  const job = block.job;
  if (job.timer) return;
  job.timer = setTimeout(async () => {
    job.timer = null;
    const view = pane.supply;
    if (S.convs.get(conv.id) !== conv || S.deleted.has(conv.id) || S.info.workspace !== 'supply' || view.status !== 'connected' ||
        !invoiceTurnReady(job, view.durable.get(job.id), view.scope)) return;
    if (S.acp.state !== 'ready' || conv.running || conv.sending) {
      scheduleInvoiceTurn(conv, block);
      return;
    }
    job.turn = 'sending';
    const sent = await send({text: job.instruction, files: []}, conv, { invoiceJob: job });
    job.turn = sent ? 'sent' : 'error';
    drawInvoiceBatch(conv, block);
  }, 500);
}

function updateInvoiceBlock(conv, block) {
  if (block.job?.id && block.rec.id !== block.job.id) {
    block.rec.id = block.job.id;
    if (!S.deleted.has(conv.id)) saveConv(conv, true);
  }
  drawInvoiceBatch(conv, block);
  if (conv === current()) stick();
}

async function sendInvoice(text, files, conv) {
  if (!invoicePhotoSelection(files)) {
    toast('Для накладной прикрепите только фото JPEG или PNG — не больше 20. Остальные файлы отправьте отдельным сообщением.', 'warn');
    return false;
  }
  if (typeof api.supply?.batchUploadPaths !== 'function') {
    toast('Загрузка накладных из чата недоступна в этой версии окна.', 'err');
    return false;
  }
  if (!conv) {
    conv = makeConv(`invoice-chat-${globalThis.crypto.randomUUID()}`);
    conv.loaded = true;
    conv.archived = true;
    selectConv(conv.id);
  } else if (!conv.loaded && !await loadConv(conv)) return false;
  if (S.info.workspace !== 'supply') return false;
  const wasDraft = conv.draft;
  conv.addUser(text, files.map(path => ({name:basename(path), path})));
  const block = conv.addSupplyBatch();
  block.job = makeInvoiceJob(files, `chat:${globalThis.crypto.randomUUID()}`);
  block.job.instruction = splitChips(text).text;
  if (wasDraft) {
    if (S.draft === conv.id) S.draft = '';
    conv.title ||= 'Обработка накладных';
    S.sessions.unshift({sessionId:conv.id, title:conv.title, updatedAt:new Date().toISOString(), local:true, cwd:conv.cwd || ''});
  }
  if (conv === current()) localStorage.setItem('sysai.session.last', conv.id);
  touch(conv.id);
  drawThread(); drawTop(); saveConv(conv, true);
  chatInvoiceUploads.enqueue(pane.supply, conv, block.job, () => updateInvoiceBlock(conv, block));
  return true;
}

// «Найди новые тендеры» — не ход агента: панель «Тендеры» справа сама ищет на icetrade.by и goszakupki.by
function findTenders(keywords) {
  if (pane.tenders.busy) { toast('Поиск уже идёт. Дождитесь результата перед новым запросом.', 'warn'); return false; }
  pane.show('tenders');
  pane.tenders.search(keywords).then((r) => {
    if (!r || r.error || S.info.workspace !== 'sales') return;
    if (Object.keys(r.errors || {}).length) return toast('Поиск неполный — подробности справа', 'warn', 5000);
    toast(r.total ? `Тендеры: найдено ${r.total}${r.fresh ? `, новых ${r.fresh}` : ''} — список справа` : 'Тендеры: по ключевым словам ничего действующего', r.total ? 'ok' : 'info', 4000);
  }).catch((err) => toast(err.message, 'err'));
  return true;
}

async function send({ text, files }, target = null, { auto = false, invoiceJob = null } = {}) {
  let conv = target || current();
  if (!auto && invoiceRequest(S.info.workspace, splitChips(text).text, files)) return sendInvoice(text, files, conv);
  if (!auto && S.info.workspace === 'sales' && !files?.length) {
    const request = tenderRequest(splitChips(text).text);
    if (request) return findTenders(request.keywords);
  }
  if (conv && !auto) {
    // человек написал сам: счёт толчков и повторов заново, а отложенное «продолжу сам» снимается — он уже здесь
    conv.nudges = 0;
    conv.retries = 0;
    conv.autoGen = (conv.autoGen || 0) + 1;
    conv.autoWait = null;
    conv.loopSteer = '';
    conv.loopNoticed = false;
    if (conv.guard) conv.guard.reset();
  }
  // Хозяин пишет своему агенту: если агент сейчас помогает команде — сразу назад к хозяину. Сессия помощника
  // останавливается, сервер передаёт его часть другим агентам отдела; затем сообщение уходит как обычно.
  if (team && api.a2a) {
    if (team.helping()) {
      try { await api.a2a.recall('хозяин написал своему агенту'); } catch { /* сообщение важнее: уходит всё равно */ }
    }
  }
  ownerRun(+1);
  try {
    return await sendOwned({ text, files }, conv, invoiceJob);
  } finally {
    ownerRun(-1);
  }
}

async function sendOwned({ text, files }, conv, invoiceJob = null) {
  try {
    if (!conv) conv = await newDraft();
  } catch (err) {
    toast(`Сообщение не отправлено: ${err.message}`, 'err');
    return false;
  }

  // Reserve the conversation before the first await. Otherwise two sends waiting for session/load or
  // attachment preparation can both pass the running check and start overlapping prompts.
  if (!reserveSend(conv)) return false;
  let started = false;
  try {
    if (!conv.draft && !conv.loaded) {
      const loaded = await loadConv(conv);
      if (!loaded) {
        toast('Сообщение не отправлено: не удалось восстановить историю разговора. Повторите отправку после повторного открытия.', 'err');
        return false;
      }
    }

    // Hermes потерял сессию: новая сессия не знает, что было, — первое сообщение несёт выжимку разговора, иначе
    // агент начинает работу с нуля (resume.mjs)
    let lost = '';
    if (conv.archived) {
      if (!(invoiceJob && conv.id.startsWith('invoice-chat-') && conv.journal.filter(record => record.t === 'user').length === 1))
        lost = briefOf(conv.journal, { cwd: conv.cwd || '', project: Boolean(projectOf(conv.cwd)) });
      // the conversation was restored from our copy: Hermes has no such session, so one is made for the new message
      const res = await api.acp.request('session/new', conv.cwd ? { cwd: conv.cwd } : {});
      conv.hermes = String(res?.sessionId || '');
      if (!conv.hermes) throw new Error('Не удалось открыть сессию агента.');
      S.alias.set(conv.hermes, conv.id);
      if (res && Array.isArray(res.configOptions)) conv.config = res.configOptions;
      conv.archived = false;
      conv.loaded = true;
      conv.modelApplied = ''; // новая сессия Hermes стоит на модели по умолчанию: уровень этапа ставится заново
    }
    await applyStageModel(conv);
    await applySalesModel(conv);
    const wasDraft = conv.draft;
    // a big text file is named by its path, not linked: linked, its whole text would go into every next request
    const attached = files.length ? await api.fs.attachments(files) : { items: [], text: '' };
    const linked = attached.items.filter((x) => x.link).map((x) => x.path);
    const urls = await Promise.all(linked.map((p) => api.fs.url(p)));
    const said0 = attached.text ? `${text}${text ? '\\n\\n' : ''}${attached.text}` : text;
    const view = pane.supply;
    const allowedJob = !invoiceJob || (S.info.workspace === 'supply' && view.status === 'connected' &&
      invoiceJob.scope === view.scope && view.durable.has(invoiceJob.id) && !S.deleted.has(conv.id));
    if (!allowedJob) return false;
    const context = [];
    if (lost) context.push({label:'Контекст разговора', text:lost});
    if (invoiceJob) context.push({label:'Пакет накладных', text:batchPromptContext(invoiceJob.id)});
    else if (S.info.workspace === 'supply' && view.status === 'connected') {
      const last = conv.blocks.findLast(block => block.type === 'supply_batch' &&
        (!block.job?.scope || block.job.scope === view.scope) && view.durable.has(block.rec.id));
      if (last) context.push({label:'Пакет накладных', text:batchPromptContext(last.rec.id)});
    }
    const said = withSwarm(context.length ? wrap(context, said0) : said0);
    const shown = splitChips(text); // для названия разговора — плашка, а не начало поручения
    const titleOf = (shown.text || shown.labels.join(' · ')).slice(0, 80);
    const prompt = [{ type: 'text', text: said }, ...linked.map((p, i) => ({ type: 'resource_link', uri: urls[i], name: basename(p) }))];
    if (!invoiceJob) conv.addUser(text, files.map((p) => ({ name: basename(p), path: p })));
    conv.invoiceTurn = !!invoiceJob;
    conv.start();
    stagePlan(conv);
    started = true;
    releaseSend(conv);
    releaseQueue(conv); // человек снова пишет агенту: если очередь ждала после «Остановить», она снова идёт сама

    if (wasDraft) {
      S.draft = '';
      S.sessions.unshift({ sessionId: conv.id, title: titleOf || basename(files[0] || ''), updatedAt: new Date().toISOString(), local: true,
        cwd: conv.cwd || '' });
      if (!conv.title) conv.title = '';
      localStorage.setItem('sysai.session.last', conv.id);
    }
    touch(conv.id);
    const inProject = projectOf(conv.cwd);
    if (inProject) {
      api.projects.dialog(inProject.name, { id: conv.id, title: titleOf || basename(files[0] || '') }).then((row) => {
        if (row && row.main) { S.projectChat.set(inProject.name, conv.id); drawSessions(); }
      }).catch(() => {});
      // разговор открыт кнопкой проекта, а прежний чат проекта на этом ПК не найден — этот становится чатом проекта
      if (conv.claimChat === inProject.name) {
        conv.claimChat = '';
        api.projects.setChat(inProject.name, conv.id).then(() => { S.projectChat.set(inProject.name, conv.id); drawSessions(); }).catch(() => {});
      }
    }
    S.stuck = true;
    drawThread();
    drawTop();
    saveConv(conv, true);
    let stopReason = null;
    const toolsBefore = conv.tools.size;
    const invoiceScope = S.info.workspace === 'supply' ? view.scope : null;
    try {
      const res = await api.acp.request('session/prompt', { sessionId: conv.key, prompt });
      stopReason = res && res.stopReason;
      conv.finish(stopReason);
    } catch (err) {
      stopReason = 'error';
      conv.lastError = err.message || String(err);
      conv.finish(null, conv.lastError);
    }
    touch(conv.id);
    saveConv(conv, true);
    // A tool can save before a turn fails, and not every bridge emits tool updates.
    if (invoiceScope && S.info.workspace === 'supply') void view.refreshAfterChat(invoiceScope);
    // ход с действием (инструменты работали) — не пустой круг: счёт толчков «продолжай» заново
    const acted = conv.tools.size > toolsBefore;
    // ход кончился ошибкой (или текстом Hermes об ошибке) — помним когда: ПК проснулся — продолжаем его (onWake)
    conv.lastErrorAt = stopReason === 'error' || (stopReason === 'end_turn' && failedTurn(lastAgentText(conv))) ? Date.now() : 0;
    conv.nudges = nudgesAfterTurn(conv.nudges, acted);
    // ход прошёл (или успел поработать) — счёт повторов после ошибок заново
    if (acted || (stopReason !== 'error' && !failedTurn(lastAgentText(conv)))) conv.retries = 0;
    if (stopReason === 'end_turn' || acted) conv.sessionRetried = false;
    const handoff = conv.modelHandoff || '';
    conv.modelHandoff = '';
    if (invoiceJob) {
      conv.lastErrorAt = 0; // an uncertain invoice turn is never paid for twice by wake/restart
      drainQueue(conv, stopReason);
      return stopReason === 'end_turn';
    }
    if (conv.loopSteer) {
      // круг одинаковых ошибок: вместо «продолжай» — одна поправка (очередь человека важнее — она уходит первой)
      const steer = conv.loopSteer;
      conv.loopSteer = '';
      if ((conv.queue || []).length) drainQueue(conv, 'end_turn');
      else autoSend(conv, steer, 800);
      return true;
    }
    if (handoff && !(conv.guard && conv.guard.stopped)) {
      // ход остановлен окном ради модели следующего этапа: она ставится перед сообщением (applyStageModel), и работа
      // идёт дальше сама; сообщение человека из очереди важнее и уходит первым
      if ((conv.queue || []).length) drainQueue(conv, 'end_turn');
      else autoSend(conv, handoff, 800);
      return true;
    }
    drainQueue(conv, stopReason);
    if (conv.guard && conv.guard.stopped) return true;
    if (!wakeAfterSwarm(conv, stopReason)) keepGoing(conv, stopReason);
    return true;
  } catch (err) {
    toast(err.message, 'err');
    return false;
  } finally {
    if (!started) releaseSend(conv);
    if (invoiceJob && started) conv.invoiceTurn = false;
  }
}
// Агент написал «работаю» и встал (keepgoing.mjs): окно само говорит ему продолжать, не больше трёх раз подряд.
function lastAgentText(conv) {
  const last = conv.lastSaid && conv.lastSaid();
  return last && last.type === 'agent' ? last.text : '';
}

// Окно само продолжает разговор. Пока ждёт, строка над полем говорит, что и когда (livebar.mjs: wait) — не тишина.
function autoSend(conv, text, delay = 600, why = '') {
  if (!autoAllowed(conv)) return;
  const gen = conv.autoGen || 0;
  if (why) {
    conv.autoWait = { text: why, at: Date.now() + delay };
    if (conv.id === S.current && composer) composer.drawLive();
  }
  // разговор удалили или перезапуск агента выкинул его за это время — не толкаем: он не должен снова запускать инструменты
  setTimeout(() => {
    if ((conv.autoGen || 0) !== gen) return; // человек написал за это время — его сообщение важнее
    conv.autoWait = null;
    if (conv.id === S.current && composer) composer.drawLive();
    if (conv.running || S.convs.get(conv.id) !== conv || (conv.queue || []).length) return;
    if (!autoAllowed(conv)) return;
    if (conv.guard) conv.guard.noteAuto();
    send({ text, files: [] }, conv, { auto: true });
  }, delay);
}

// Предохранитель от кругов (loopguard.mjs): окно само пишет агенту не бесконечно, и не после остановки за круг.
function autoAllowed(conv) {
  if (!conv.guard || conv.guard.autoAllowed()) return true;
  if (!conv.loopNoticed) {
    conv.loopNoticed = true;
    conv.notice(conv.guard.stopped ? 'Агент ждёт вас: остановлен за хождение по кругу.' : autoLimitNotice(), 'warn');
  }
  return false;
}

// Инструмент кончил работу: та же ошибка подряд или тот же плохой итог удачного вызова (kind: result) — ход
// останавливается, агенту уходит поправка; не помогла — стоп, и инженер читает, что не выходит.
function onToolDone(conv, data) {
  if (!conv.running) return;
  if (stageUpdated(data)) handOverModel(conv).catch((err) => toast(`Модель этапа не прочитана: ${err.message}`, 'err'));
  if (!conv.guard) return;
  const r = conv.guard.onTool(data);
  if (r.action === 'none') return;
  const sameResult = r.kind === 'result';
  if (r.action === 'steer') {
    conv.loopSteer = sameResult ? resultSteerText(r) : steerText(r.sig, r.count);
    conv.notice(sameResult ? resultSteerNotice(r)
      : `Агент ${r.count} раза подряд получил одну ошибку — останавливаю ход и говорю сменить подход.`, 'warn');
  } else {
    conv.loopSteer = '';
    conv.loopNoticed = true;
    conv.notice(sameResult ? resultStopNotice(r) : stopNotice(r.sig), 'warn');
  }
  cancelTurn(conv);
}

// Уровень модели под этап проекта (stagemodel.mjs): plc_stage_update пишет его в pipeline.json с причиной, окно
// ставит модель разговора. Hermes меняет модель только между сообщениями, поэтому — перед отправкой сообщения.
async function stageModel(conv) {
  const project = projectOf(conv && conv.cwd);
  if (!project) return null;
  const info = await api.projects.info(project.name).catch(() => null);
  const model = info && info.pipeline && info.pipeline.model;
  return model ? { model, plan: modelPlan({ config: conv.config, model, applied: conv.modelApplied || '' }) } : null;
}

// ИИ-модель коммерческого отдела (Тендеры → Профиль поиска): только в рабочей области sales, ставится перед сообщением
function modelOptions() {
  const has = (c) => c && (c.config || []).some((o) => o && o.id === MODEL_OPTION);
  let conv = current();
  if (!has(conv)) conv = [...S.convs.values()].find(has) || null;
  const opt = conv && conv.config.find((o) => o.id === MODEL_OPTION);
  return opt ? opt.options || [] : [];
}

async function applySalesModel(conv) {
  if (S.info.workspace !== 'sales' || !pane || !pane.tenders) return;
  if (conv.modelApplied) return; // разговор проекта: модель ведёт этап (applyStageModel)
  const want = pane.tenders.model();
  const opt = (conv.config || []).find((o) => o && o.id === MODEL_OPTION);
  if (!want || !opt || opt.currentValue === want) return;
  const known = (opt.options || []).flatMap((o) => (o && Array.isArray(o.options) ? o.options : [o])).some((o) => o && o.value === want);
  if (!known) return;
  try {
    await requestConfig(conv, MODEL_OPTION, want);
  } catch (err) {
    conv.notice(`ИИ-модель коммерческого отдела не включилась: ${err.message}. Разговор идёт на прежней модели.`);
  }
}

// «Разобрать с ИИ» в панели «Тендеры»: список найденного уходит агенту сообщением (занят — в очередь разговора)
async function analyzeTenders(text) {
  if (S.info.workspace !== 'sales') return false;
  const conv = current();
  if (conv && (conv.running || (conv.queue || []).length)) {
    if (enqueue(conv, { text, files: [] })) { composer.update(); toast('Агент занят — разбор тендеров встал в очередь разговора', 'info', 3500); return true; }
  }
  const ok = await send({ text, files: [] });
  if (ok === false) toast('Разбор не отправлен: агент не готов. Попробуйте ещё раз через минуту.', 'warn');
  return ok;
}

async function applyStageModel(conv) {
  const got = await stageModel(conv);
  if (!got || got.plan.action === 'none') return;
  const { plan } = got;
  conv.modelApplied = plan.key; // один раз на уровень: не вышло — не повторяем перед каждым сообщением
  if (plan.action === 'set') {
    try {
      await requestConfig(conv, MODEL_OPTION, plan.value);
    } catch (err) {
      conv.notice(`Модель разговора не сменилась на ${plan.name}: ${err.message}. Разговор идёт на прежней модели.`);
      return;
    }
  }
  if (plan.notice) conv.notice(plan.notice);
}

// Этап закрыт посреди хода, а следующий идёт на другом уровне: ход останавливается здесь, после него окно ставит
// модель и само пишет агенту продолжать (sendOwned). Нет такой модели в списке Hermes — ход не трогаем.
async function handOverModel(conv) {
  const got = await stageModel(conv);
  if (!got || !handsOver(got.plan, got.model) || !conv.running || conv.modelHandoff) return;
  // предохранитель остановил агента или автосообщения кончились: окно не продолжит само — ход не трогаем
  if (conv.guard && !conv.guard.autoAllowed()) return;
  conv.modelHandoff = handoffText(got.plan, got.model);
  conv.notice(handoffNotice(got.plan, got.model));
  cancelTurn(conv);
}

function cancelTurn(conv) {
  for (const reqId of [...conv.asks.keys()]) {
    const kind = S.askKind.get(reqId);
    S.askKind.delete(reqId);
    api.acp.respond(reqId, kind === 'elicitation/create' ? { action: 'cancel' } : { outcome: { outcome: 'cancelled' } }).catch(() => {});
    conv.dropAsk(reqId, 'Остановлено');
  }
  api.acp.notify('session/cancel', { sessionId: conv.key }).catch(() => {});
}

async function keepGoing(conv, stopReason) {
  // агент ждёт свой рой — это не «встал»: окно само разбудит его итогом роя (wakeAfterSwarm)
  if (swarmBusy(swarmPrev) && swarmOwner === conv.id) return;
  const queued = (conv.queue || []).length;
  // ошибка связи или модели, которая проходит сама: ход повторяется (не больше MAX_RETRIES подряд)
  const last = conv.lastSaid && conv.lastSaid();
  const lastText = last && last.type === 'agent' ? last.text : '';
  // Hermes не знает сессию (перезапуск, новый профиль) — продолжаем в новой, с выжимкой разговора
  if (sessionLost({ stopReason, lastType: last && last.type, tried: conv.sessionRetried }) && !queued) {
    conv.sessionRetried = true;
    conv.archived = true;
    conv.hermes = '';
    autoSend(conv, RETRY_TEXT);
    return;
  }
  if (shouldRetry({ stopReason, error: conv.lastError, lastText, retries: conv.retries || 0, queued })) {
    const delay = RETRY_DELAYS_MS[conv.retries || 0] || 20000;
    conv.retries = (conv.retries || 0) + 1;
    const why = `Ход оборвался ошибкой связи или модели — продолжу сам (попытка ${conv.retries} из ${MAX_RETRIES})`;
    conv.notice(`${why}, через ${Math.round(delay / 1000)} с.`, 'warn');
    autoSend(conv, RETRY_TEXT, delay, why);
    return;
  }
  // ответ упёрся в предел длины: продолжить с места обрыва (в счёт тех же толчков)
  if (stopReason === 'max_tokens' && !queued && (conv.nudges || 0) < MAX_NUDGES) {
    conv.nudges = (conv.nudges || 0) + 1;
    autoSend(conv, CUT_TEXT);
    return;
  }
  if (stopReason !== 'end_turn') return;
  // этап проекта остался «в работе», а агент не спросил и не поставил problem — работа не кончена
  let projectWork = false;
  const project = projectOf(conv.cwd);
  if (project) {
    const info = await api.projects.info(project.name).catch(() => null);
    projectWork = projectInWork(info && info.pipeline);
  }
  const asking = Boolean(conv.asks && conv.asks.size);
  if (!shouldNudge({ stopReason, lastText, nudges: conv.nudges || 0, queued, asking, projectWork })) {
    // толчки кончились, а этап так и стоит «в работе» — человек видит это прямо, а не догадывается по тишине
    if (projectWork && !asking && !queued && (conv.nudges || 0) >= MAX_NUDGES) {
      conv.notice('Агент остановился, хотя этап проекта в работе: три толчка подряд без действия. Напишите ему или нажмите «Продолжить» в проекте.', 'warn');
    }
    return;
  }
  conv.nudges = (conv.nudges || 0) + 1;
  autoSend(conv, NUDGE_TEXT);
}

// Рой идёт в фоне, ход агента кончился: строка над полем говорит, что делают соты, а итог роя окно само отдаёт
// агенту разговора, который рой запустил (swarmwatch.mjs). Раньше агент писал «проверю и принесу отчёт» и молчал,
// пока человек его не разбудит.
function swarmOwnerNow() {
  const cur = current();
  if (cur && cur.running) return cur.id;
  const running = [...S.convs.values()].find((c) => c.running);
  return running ? running.id : (cur ? cur.id : '');
}

function onSwarmState(state) {
  const busy = swarmBusy(state);
  if (busy && (!swarmBusy(swarmPrev) || (swarmPrev && swarmPrev.id !== state.id))) swarmOwner = swarmOwnerNow();
  const ended = swarmEnded(swarmPrev, state);
  swarmPrev = state;
  if (composer) {
    composer.swarmLive = busy ? { convId: swarmOwner, line: swarmLine(state) } : null;
    composer.drawLive();
  }
  if (!ended) return;
  const conv = S.convs.get(swarmOwner);
  if (!conv) {
    // разговор выкинут перезапуском агента: итог роя ждёт его и уходит, когда окно поднимет разговор (afterReady)
    if (swarmOwner) S.pendingWake.set(swarmOwner, swarmWakeText(state));
    return;
  }
  conv.swarmWake = swarmWakeText(state);
  wakeAfterSwarm(conv, 'end_turn');
}

// Отдать агенту итог роя: сразу, если его ход кончился; иначе — после хода. Человек нажал «Остановить» — ждём его.
function wakeAfterSwarm(conv, stopReason) {
  if (!conv || !conv.swarmWake || stopReason === 'cancelled' || stopReason === 'error') return false;
  setTimeout(() => {
    if (!conv.swarmWake || conv.running || S.convs.get(conv.id) !== conv) return;
    const text = conv.swarmWake;
    conv.swarmWake = '';
    if (!autoAllowed(conv)) return;
    conv.nudges = 0; // новое знание от роя: счёт толчков «продолжай» заново
    if (conv.guard) conv.guard.noteAuto();
    send({ text, files: [] }, conv, { auto: true });
  }, 600);
  return true;
}

// Ход кончился: первое из очереди этого разговора уходит само (после «Остановить» и ошибки — нет, ждёт человека).
function drainQueue(conv, stopReason) {
  const item = nextQueued(conv, stopReason === 'error' ? 'cancelled' : stopReason);
  if (conv.id === S.current) composer.update();
  if (!item) return;
  send({ text: item.text.trim(), files: item.files }, conv).then((ok) => {
    if (ok !== false) return;
    // не ушло: сообщение возвращается в начало очереди, и она ждёт — иначе оно пропало бы молча
    conv.queue.unshift(item);
    conv.queueHeld = true;
    if (conv.id === S.current) composer.update();
  });
}

function queueHooks() {
  return {
    enqueue: (msg) => { const conv = current(); return Boolean(conv && enqueue(conv, msg)); },
    unqueue: (id) => { const conv = current(); if (conv) dequeue(conv, id); composer.update(); },
    resume: () => { const conv = current(); if (conv) { releaseQueue(conv); drainQueue(conv, null); } },
  };
}

function stop() {
  const conv = current();
  if (!conv || !conv.running) return;
  conv.modelHandoff = ''; // человек остановил сам: окно после этого хода не продолжает
  for (const reqId of [...conv.asks.keys()]) {
    const kind = S.askKind.get(reqId);
    S.askKind.delete(reqId);
    api.acp.respond(reqId, kind === 'elicitation/create' ? { action: 'cancel' } : { outcome: { outcome: 'cancelled' } }).catch(() => {});
    conv.dropAsk(reqId, 'Остановлено');
  }
  api.acp.notify('session/cancel', { sessionId: conv.key }).catch((err) => toast(err.message, 'err'));
}

async function requestConfig(conv, configId, value) {
  const res = await api.acp.request('session/set_config_option', { sessionId: conv.key, configId, value });
  if (res && Array.isArray(res.configOptions)) conv.config = res.configOptions;
  else {
    const opt = conv.config.find((o) => o.id === configId);
    if (opt) opt.currentValue = value;
  }
  if (conv.id === S.current) { composer.update(); drawStatus(); }
}

async function setConfig(conv, configId, value) {
  try {
    await requestConfig(conv, configId, value);
  } catch (err) {
    toast(`Не переключилось: ${err.message}`, 'err');
  }
}

function touch(id) {
  const s = S.sessions.find((x) => x.sessionId === id);
  if (s) {
    s.updatedAt = new Date().toISOString();
    S.sessions = [s, ...S.sessions.filter((x) => x !== s)];
  }
  drawSessions();
}

// ---------------------------------------------------------------------------------------------- Hermes (ACP)
function onAcpState(st) {
  S.acp = st || { state: 'stopped' };
  if (S.acp.state === 'ready' && S.acp.generation !== S.readyGen) {
    const restarted = S.readyGen !== -1;
    S.readyGen = S.acp.generation;
    afterReady(restarted);
  } else if (S.acp.state !== 'ready') {
    for (const conv of S.convs.values()) {
      for (const reqId of [...conv.asks.keys()]) conv.dropAsk(reqId, 'Агент перезапускается — вопрос снят');
      if (conv.running) {
        conv.finish(null, conv.invoiceTurn ? 'Агент остановился. Запрос по накладной не будет повторён автоматически.' :
          'Агент остановился посреди работы — окно продолжит разговор само, когда агент поднимется.');
        if (!conv.invoiceTurn) S.interrupted.set(conv.id, Date.now());
      }
      if (conv.swarmWake) S.pendingWake.set(conv.id, conv.swarmWake);
      // очередь этого разговора переживает выкидывание разговоров при перезапуске — иначе она пропадает молча
      hold(conv);
    }
  }
  drawThread();
  drawStatus();
  composer.update();
}

const LAST_WAIT_MS = 4000;

async function afterReady(restarted) {
  const keep = S.current && !S.convs.get(S.current)?.draft ? S.current : '';
  if (restarted) {
    S.convs.clear();
    S.askKind.clear();
    S.draft = '';
    S.current = '';
  }
  const listed = loadSessions();
  // плашка считает сообщения, не разговоры (queue.mjs: heldReport); просроченные записи не считаются и убираются
  const waiting = heldReport((id) => { const s = S.sessions.find((x) => x.sessionId === id); return s && s.title ? s.title : ''; });
  if (restarted && waiting.count) {
    // очередь не уходит сама: агент упал — человек решает, отправлять ли её; в каком разговоре она ждала — видно тут же
    toast(`Агент перезапустился — ${messagesWaiting(waiting.count)} в ${waiting.names.join(', ')}: отправьте или уберите`, 'warn', 9000);
  }
  if (restarted) resumeInterrupted(listed);
  if (keep && restarted) selectConv(keep);
  else if (!current()) {
    // the window opens where the person left: the last conversation, when Hermes still has it; otherwise a new one
    const last = localStorage.getItem('sysai.session.last') || '';
    // the list is waited for a few seconds only: a Hermes that is slow with it must not keep the window empty
    if (last) await Promise.race([listed, new Promise((done) => setTimeout(done, LAST_WAIT_MS))]);
    if (current()) return;
    if (last && S.sessions.some((s) => s.sessionId === last)) {
      selectConv(last);
      return;
    }
    try {
      await newDraft();
    } catch (err) {
      drawThread(`Разговор не начался: ${err.message}`);
    }
  }
}

// ПК проснулся. Сон рвёт связь с моделью: ход, который шёл, кончился ошибкой, а повторы окна могли сгореть, пока
// сети ещё не было. Разговоры, оборванные ошибкой за последние два часа, продолжаются сами, когда связь вернулась.
const WAKE_WINDOW_MS = 2 * 60 * 60 * 1000;
function onWake() {
  const now = Date.now();
  for (const conv of S.convs.values()) {
    if (conv.running || conv.waiting || !conv.lastErrorAt || now - conv.lastErrorAt > WAKE_WINDOW_MS) continue;
    if ((conv.queue || []).length) continue;
    conv.retries = 0;
    conv.lastErrorAt = 0;
    autoSend(conv, RETRY_TEXT, 20000, 'Компьютер проснулся — продолжу оборванный разговор, когда вернётся связь');
  }
}

// Агент поднялся после падения: прерванные разговоры и итоги роя, которые их ждали, уходят сами (resume.mjs).
async function resumeInterrupted(listed) {
  await Promise.race([listed, new Promise((done) => setTimeout(done, LAST_WAIT_MS))]);
  const now = Date.now();
  const ids = new Set([...S.interrupted.keys(), ...S.pendingWake.keys()]);
  for (const id of ids) {
    const interruptedAt = S.interrupted.get(id) || 0;
    const wake = S.pendingWake.get(id) || '';
    S.interrupted.delete(id);
    S.pendingWake.delete(id);
    if (!wake && !shouldResume({ interruptedAt, lastResumeAt: S.resumedAt.get(id) || 0, now })) continue;
    if (S.deleted && S.deleted.has(id)) continue;
    S.resumedAt.set(id, now);
    let conv = S.convs.get(id);
    if (!conv) {
      conv = makeConv(id);
      conv.draft = false; // сказанное есть у Hermes или в копии окна: sendOwned поднимет его (loadConv), а не начнёт пустым
    }
    const s = S.sessions.find((x) => x.sessionId === id);
    if (s && s.cwd && !conv.cwd) conv.cwd = s.cwd;
    if (s && s.title && !conv.title) conv.title = s.title;
    const project = Boolean(projectOf(conv.cwd));
    const text = wake ? `${wake}\n${resumeText({ project })}` : resumeText({ project });
    send({ text, files: [] }, conv, { auto: true }).then((ok) => {
      if (ok !== false && S.current === id) { drawThread(); composer.setConversation(conv); }
    });
  }
}

async function loadSessions(more = false) {
  if (S.listing) return;
  S.listing = true;
  try {
    const res = await api.acp.request('session/list', more && S.cursor ? { cursor: S.cursor } : {});
    const got = ((res && res.sessions) || []).filter((s) => s && s.sessionId);
    if (more) {
      const seen = new Set(S.sessions.map((s) => s.sessionId));
      S.sessions.push(...got.filter((s) => !seen.has(s.sessionId)));
    } else {
      const local = S.sessions.filter((s) => s.local && !got.some((g) => g.sessionId === s.sessionId));
      for (const g of got) {
        const conv = S.convs.get(g.sessionId);
        if (conv && conv.title && !g.title) g.title = conv.title;
        if (conv && conv.cwd && !g.cwd) g.cwd = conv.cwd;
      }
      S.sessions = [...local, ...got];
    }
    S.sessions = S.sessions.filter((s) => !S.deleted.has(s.sessionId));
    mergeStored();
    S.sessions.sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
    S.cursor = (res && res.nextCursor) || null;
    S.listError = '';
    loadProjectChats();
  } catch (err) {
    S.listError = err.message || String(err);
  } finally {
    S.listing = false;
  }
  drawSessions();
}

// Какой разговор — чат какого проекта: список выделяет их цветом. Один запрос на список проектов, не на каждый.
let chatsAsked = 0;
function loadProjectChats() {
  if (S.info.workspace !== 'plc' || !api.projects || Date.now() - chatsAsked < 5000) return;
  chatsAsked = Date.now();
  api.projects.list().then((got) => {
    for (const p of (got && got.projects) || []) {
      if (p.chat) S.projectChat.set(p.name, p.chat);
      S.projectDialogs.set(p.name, new Set(p.dialogs || []));
    }
    drawSessions();
  }).catch(() => {});
}

function onNotification({ method, params }) {
  if (method !== 'session/update' || !params) return;
  const conv = S.convs.get(params.sessionId) || S.convs.get(S.alias.get(params.sessionId));
  const u = params.update || {};
  if (!conv) {
    if (u.sessionUpdate === 'session_info_update' && u.title) {
      const s = S.sessions.find((x) => x.sessionId === params.sessionId);
      if (s) { s.title = u.title; drawSessions(); }
    }
    return;
  }
  if (u.sessionUpdate === 'agent_message_chunk' && u.content && /^Attached to the gateway's existing session policy/.test(u.content.text || '')) return;
  conv.apply(u);
  if (u.sessionUpdate === 'tool_call_update' && u.status === 'completed') {
    const t = conv.tools.get(u.toolCallId);
    const d = t ? t.data : u;
    const paths = [...(d.locations || []).map((l) => l.path), ...(d.content || []).filter((c) => c.type === 'diff').map((c) => c.path)];
    if (paths.length) pane.preview.refreshIf(paths);
  }
}

// «Правки без вопросов» (lib/autoapprove.js of the main process): on — the window allows edits inside the project
// folders itself.
// folders itself; project — only inside that project (the profile of SYSAI may allow nothing wider).
async function setAuto(on, project = '') {
  try {
    if (on && !project && S.auto && S.auto.policy === 'project') {
      const here = current() && projectOf(current().cwd);
      project = here ? here.name : '';
    }
    S.auto = await api.auto.set(on, project);
    composer.update();
    toast(!on ? 'Агент снова спрашивает перед каждой правкой файла.'
      : `Правки ${project ? `в проекте «${project}»` : 'в папках проектов'} — без вопросов. Материалы, секреты, удаление и `
        + `файлы ${project ? 'других проектов и ' : ''}вне проектов агент по-прежнему спросит.`, on ? 'ok' : 'info', 7000);
  } catch (err) {
    toast(err.message, 'err');
  }
}

// «Вернуть»: an edit allowed without a question is taken back from the copy the window made before it.
async function undoEdit(id) {
  try {
    const done = await api.auto.undo(id);
    toast(`Возвращено: ${[...done.restored, ...done.removed.map((n) => `${n} (убран)`)].join(', ') || 'нечего возвращать'}`, 'ok', 6000);
    if (pane && pane.projects && pane.projects.name) pane.projects.open(pane.projects.name, true);
  } catch (err) {
    toast(`Не возвращено: ${err.message}`, 'err', 8000);
  }
}

function onRequest({ id, method, params }) {
  const conv = S.convs.get(params && params.sessionId) || S.convs.get(S.alias.get(params && params.sessionId));
  if (!conv) {
    api.acp.respond(id, method === 'elicitation/create' ? { action: 'cancel' } : { outcome: { outcome: 'cancelled' } }).catch(() => {});
    return;
  }
  if (conv.asks.has(id)) return; // sent again after a reload of the page
  S.askKind.set(id, method);
  if (method === 'session/request_permission') conv.addPermission(id, params);
  else if (method === 'elicitation/create') conv.addQuestion(id, params);
  if (conv.id !== S.current) {
    const t = toast(`Агент ждёт ответа в разговоре «${conv.title || 'без названия'}» — нажмите, чтобы перейти`, 'info', 12000);
    t.addEventListener('click', () => selectConv(conv.id));
  }
}

function onRequestGone({ id, why }) {
  S.askKind.delete(id);
  for (const conv of S.convs.values()) if (conv.asks.has(id)) conv.dropAsk(id, why || 'Вопрос снят');
}

// ---------------------------------------------------------------------------------------------- files
async function openPath(p, line) {
  if (!p) return;
  let info;
  try {
    info = await api.fs.info(p);
  } catch (err) {
    toast(err.message, 'err');
    return;
  }
  if (!info.exists) {
    toast(`Нет такого файла: ${p}`, 'err');
    return;
  }
  if (info.dir) {
    pane.show('files');
    pane.explorer.go(info.path);
    return;
  }
  if (S.info.workspace === 'plc' && isProject(info.path)) { // проект EasyBuilder — на холст
    pane.showPlcCanvas();
    pane.canvas.open(info.path);
    return;
  }
  pane.show('preview');
  pane.preview.show({ path: info.path, line });
}

class Pane {
  constructor() {
    this.el = $('pane');
    this.head = $('pane-head');
    this.body = $('pane-body');
    this.workspace = normalizeWorkspace(S.info.workspace);
    this.tab = defaultTab(this.workspace);
    this.opened = false;
    this.max = false;
    this.preview = new Preview({
      attach: (p) => composer.attach(p),
      openFolder: (p) => { this.show('files'); this.explorer.go(p); },
    });
    this.explorer = new Explorer({ open: (p) => openPath(p), attach: (p) => composer.attach(p) });
    this.storage = new StorageView({
      open: (p, item) => { this.show('preview'); this.preview.show({ path: p, stored: item }); },
      attach: (p) => composer.attach(p),
      project: () => this.workspace === 'plc' ? this.projects?.name || '' : '', // «В материалы проекта» of a row of the storage
      attached: (name) => { if (this.projects.name === name && this.projects.info) this.projects.open(name, true); },
    });
    this.canvas = null;
    this.initPlcCanvas();
    this.supply = new SupplyView({ api: api.supply, openCanvas: (section) => this.show(section),
      ask: (context) => composer.chip('Вопрос по накладной', context) });
    this.supply.onBatchViewChange = () => {
      chatInvoiceUploads.wake();
      for (const conv of S.convs.values()) for (const block of conv.blocks) {
        if (conv === current() || (block.job?.instruction && !block.job.turn)) drawInvoiceBatch(conv, block);
      }
    };
    this.supply.back = () => this.show('supplyQueue');
    this.signalCheck = new SignalCheckView();
    this.tenders = new TendersView({ toast, models: () => modelOptions(), analyze: (text) => analyzeTenders(text) });
    this.projects = new ProjectsView({ open: (p) => openPath(p), ask: (t, project) => askInProject(t, project), tell: (t, project) => tellProject(t, project),
      // проект удалён — его разговоры ушли вместе с ним (главный процесс их тоже убрал)
      deleted: (name) => {
        for (const s of [...S.sessions]) {
          const p = projectOfSession(s.sessionId);
          if (!p || p.name !== name) continue;
          S.sessions = S.sessions.filter((x) => x !== s);
          S.convs.delete(s.sessionId);
          S.stored.delete(s.sessionId);
          if (S.current === s.sessionId) { S.current = ''; localStorage.removeItem('sysai.session.last'); loadStored(); drawThread(); drawTop(); }
        }
        if (S.current === '') newDraft().catch(() => {});
        loadStored();
        drawSessions();
      },
      dialog: (id) => {
        if (S.sessions.some((s) => s.sessionId === id) || S.convs.has(id) || S.stored.has(id)) selectConv(id);
        else toast('Этого разговора у агента на этом компьютере нет: он шёл на другом компьютере или профиль агента создан заново.', 'info', 7000);
      },
      storage: (project) => {
        this.show('storage');
        this.storage.refresh();
        toast(`Хранилище: у файла или папки нажмите «В материалы проекта «${project.name}»» — они скопируются в проект.`, 'info', 7000);
      } });
    this.sections = { preview: this.preview, canvas: this.canvas, files: this.explorer, storage: this.storage,
      projects: this.projects, signalcheck: this.signalCheck, tenders: this.tenders };
    this.tabs = {};
    for (const [key, label, ico] of [['preview', 'Просмотр', 'eye'], ['canvas', 'Холст', 'canvas'], ['files', 'Файлы', 'monitor'],
      ['storage', 'Хранилище', 'cloud'], ['tenders', 'Тендеры', 'search'], ['projects', 'Проекты', 'folder'], ['signalcheck', 'Проверка связи', 'panel']]) {
      const shortLabel = key === 'signalcheck' ? 'Связь' : label;
      this.tabs[key] = h('button', { class: 'tab', title: label, 'aria-label': label, onclick: () => this.show(key) }, icon(ico, 'sm'), h('span', { text: shortLabel }));
    }
    this.maxBtn = h('button', { class: 'icon-btn sm', title: 'Развернуть', onclick: () => this.setMax(!this.max) }, icon('max', 'sm'));
    for (const [key, label, ico] of [['supplyOriginal','Оригинал','eye'], ['supplyCard','Карточка документа','fileText'], ['supplyCanvas','Холст','canvas']]) {
      this.tabs[key] = h('button', { class: 'tab supply-tab', title: label, 'aria-label': label, onclick: () => this.show(key) },
        icon(ico, 'sm'), h('span', { text: label }));
    }
    this.settings = h('section', { class: 'pane-section supply-flow' }, h('h2', { text: 'Настройки агента' }),
      h('h3', { text: 'Рой агентов' }), h('p', { text: 'Запуск роя и число сот доступны согласно настройкам профиля.' }),
      h('div', { class: 'agent-swarm-settings' }, composer.swarmCtl, composer.combBtn));
    this.drawWorkspace();
    this.head.append(...Object.values(this.tabs), h('span', { class: 'grow' }), this.maxBtn,
      h('button', { class: 'icon-btn sm', title: 'Закрыть панель (Ctrl+B)', onclick: () => this.close() }, icon('x', 'sm')));
    this.body.addEventListener('click', linkClicks);
    const w = Number(localStorage.getItem('sysai.pane.w') || 0);
    if (w) document.documentElement.style.setProperty('--pane-w', `${w}px`);
  }

  drawWorkspace() {
    for (const [key, tab] of Object.entries(this.tabs)) tab.hidden = !tabAllowed(this.workspace, key);
    $('nav-projects').hidden = this.workspace !== 'plc';
    if (this.supplySidebar) this.supplySidebar.hidden = this.workspace !== 'supply';
    if (this.salesSidebar) this.salesSidebar.hidden = this.workspace !== 'sales';
    document.body.classList.toggle('ws-sales', this.workspace === 'sales');
    document.body.classList.toggle('ws-supply', this.workspace === 'supply');
  }

  initPlcCanvas() {
    if (this.workspace !== 'plc' || this.canvas) return;
    this.canvas = new CanvasView({ focus: () => this.showPlcCanvas(), mention: (t) => composer.fill(t) });
    if (this.sections) this.sections.canvas = this.canvas;
  }

  updateWorkspace(value) {
    const workspace = normalizeWorkspace(value);
    if (workspace === this.workspace) return;
    this.workspace = workspace;
    const canvas = this.canvas;
    this.initPlcCanvas();
    if (workspace === 'plc' && canvas) api.canvas.state().then((state) => canvas.update(state)).catch(() => {});
    this.drawWorkspace();
    if (!tabAllowed(this.workspace, this.tab)) {
      this.tab = defaultTab(this.workspace);
      if (this.opened) this.show();
    }
  }

  showPlcCanvas() {
    if (this.workspace === 'plc') this.show('canvas');
  }

  show(tab = this.tab) {
    if (!tabAllowed(this.workspace, tab)) return;
    this.tab = tab;
    for (const [k, b] of Object.entries(this.tabs)) b.classList.toggle('on', k === tab);
    const supply = tab.startsWith('supply');
    const target = tab === 'settings' ? this.settings : supply ? this.supply.screen(tab) : this.sections[tab].el;
    if (this.body.firstChild !== target) this.body.replaceChildren(target);
    if (supply) this.supply.start();
    if (tab === 'files') this.explorer.start();
    if (tab === 'storage') this.storage.start();
    if (tab === 'canvas') this.canvas.start();
    if (tab === 'projects') this.projects.start();
    if (tab === 'signalcheck') this.signalCheck.start();
    if (tab === 'tenders') this.tenders.start();
    if (!this.opened) {
      this.opened = true;
      this.el.hidden = false;
      $('pane-resizer').hidden = false;
      $('app').classList.add('pane-open');
      overlay();
    }
    localStorage.setItem('sysai.pane.open', tab);
    this.nav();
    drawTop();
  }

  nav() { // the sidebar shows which part of the pane is open
    for (const el of document.querySelectorAll('.nav-item[data-tab]')) el.classList.toggle('on', this.opened && el.dataset.tab === this.tab);
    for (const el of this.supplySidebar?.querySelectorAll('[data-supply-queue]') || []) {
      const active = this.opened && this.tab.startsWith('supply') && el.dataset.supplyQueue === this.supply.queue;
      el.classList.toggle('on', active);
      if (active) el.setAttribute('aria-current', 'page');
      else el.removeAttribute('aria-current');
    }
  }

  close() {
    this.opened = false;
    this.setMax(false);
    this.el.hidden = true;
    $('pane-resizer').hidden = true;
    $('app').classList.remove('pane-open');
    overlay();
    localStorage.removeItem('sysai.pane.open');
    this.nav();
    drawTop();
  }

  toggle(tab) {
    if (this.opened && (!tab || tab === this.tab)) this.close();
    else this.show(tab || this.tab);
  }

  setMax(v) {
    this.max = v;
    $('app').classList.toggle('pane-max', v);
    this.maxBtn.replaceChildren(icon(v ? 'min' : 'max', 'sm'));
    this.maxBtn.title = v ? 'Вернуть разговор' : 'Развернуть';
    overlay();
  }
}

function overlay() {
  api.win.overlay(pane && pane.opened ? BG2 : BG).catch(() => {});
}

// ---------------------------------------------------------------------------------------------- drawing
function firstName(person) {
  const p = String(person || '').trim();
  if (!p) return '';
  const parts = p.split(/\s+/);
  return parts.length >= 2 && /^[А-ЯЁA-Z][а-яёa-z]+$/.test(parts[1]) && parts.length === 3 ? parts[1] : parts[0];
}

function initials(person, agent) {
  const p = String(person || agent || 'A').trim().split(/\s+/);
  return ((p[0] || 'A')[0] + (p[1] ? p[1][0] : '')).toUpperCase();
}

// ---------------------------------------------------------------------------------------------- обновление
// «Проверить обновление»: сам запрос к SYSAI делает главный процесс (странице сеть запрещена, а токен агента не
// должен попадать в неё). Здесь только ответ: красная точка на «…» и полоса над разговором. Ставит обновление
// синхронизатор — окно просит его и перезапускается, когда тот поставит.
let updBar = null;

function updateBar() {
  if (!updBar) {
    updBar = h('div', { class: 'upd-bar', hidden: true });
    $('topbar').after(updBar);
  }
  return updBar;
}

function drawUpdate() {
  const u = S.upd;
  const bad = Boolean(u && u.error);
  const show = Boolean(u) && !S.updHidden && (u.update || bad);
  const more = $('side-more');
  if (more) more.classList.toggle('has-upd', show);
  const bar = updateBar();
  clear(bar);
  bar.hidden = !show;
  if (!show) return;
  bar.classList.toggle('bad', bad);
  const act = bad
    ? [h('button', { class: 'btn soft sm', text: 'Журнал',
      onclick: () => api.shell.open(`${S.info.home}/logs/sync.log`).catch((e) => toast(e.message, 'err')) }),
    h('button', { class: 'btn soft sm', text: 'Проверить снова', onclick: () => checkUpdates(true) })]
    : [h('button', { class: 'btn primary sm', text: 'Установить', onclick: installUpdate }),
      h('button', { class: 'btn soft sm', text: 'Позже', onclick: () => { S.updHidden = true; drawUpdate(); } })];
  bar.append(h('span', { class: 'upd-dot' }),
    h('div', { class: 'upd-text' },
      h('b', { text: bad ? 'Компьютер не связан с SYSAI' : `Есть обновление ${(u.offered || {}).version || ''}`.trim() }),
      h('span', { text: bad ? u.error : u.why })),
    h('div', { class: 'upd-act' }, act));
}

async function checkUpdates(verbose) {
  const u = await api.updates.check().catch((e) => ({ ok: false, error: e.message || String(e) }));
  S.upd = u;
  if (u.update) S.updHidden = false;
  drawUpdate();
  if (verbose) {
    if (u.error) toast(u.error, 'err', 15000);
    else if (u.update) toast(`${u.why} — нажмите «Установить».`, 'update', 12000);
    else toast(u.why || 'Обновление не нужно', 'ok', 8000);
  }
  return u;
}

// «Установить»: the synchronizer installs in the background, so the window shows the job as it goes — a strip with
// the stage and a moving line, not a toast that says «ставится» and then nothing. The person must see either the new
// version or where it stopped, with the journal one click away.
let jobTimer = null;
let jobBar = null;

function jobStrip() {
  if (!jobBar) {
    jobBar = h('div', { class: 'upd-bar job', hidden: true });
    updateBar().after(jobBar);
  }
  return jobBar;
}

const JOB_TEXT = {
  asked: ['Синхронизатор получил просьбу', 'Скачивает новую сборку и ставит её — окно перезапустится само.'],
  installing: ['Ставит обновление', 'Уже скачал и раскладывает файлы: агент и окно подхватят новую сборку.'],
  done: ['Обновление установлено', 'Новая сборка на месте. Перезапустите окно — оно откроется уже новым.'],
  stuck: ['Обновление не движется', 'Пять минут без изменений: посмотрите журнал обновления — там причина.'],
  dead: ['Синхронизатор не запущен', 'Обновлять некому: запустите SYSAI-агент (sysai-agent run) или переустановите со страницы агента.'],
};

function drawJob() {
  const j = S.job;
  const bar = jobStrip();
  if (!j) { bar.hidden = true; return; }
  const [title, sub] = JOB_TEXT[j.stage] || JOB_TEXT.asked;
  const version = (j.offered || {}).version || '';
  const secs = Math.max(1, Math.round((Date.now() - j.at) / 1000));
  const running = j.stage === 'asked' || j.stage === 'installing';
  const act = j.stage === 'done'
    ? [h('button', { class: 'btn primary sm', text: 'Перезапустить окно', onclick: () => api.win.relaunch().catch((e) => toast(e.message, 'err')) })]
    : j.stage === 'dead' || j.stage === 'stuck'
      ? [h('button', { class: 'btn soft sm', text: 'Журнал', onclick: () => api.shell.open(`${S.info.home}/logs/update.log`).catch((e) => toast(e.message, 'err')) }),
        h('button', { class: 'btn soft sm', text: 'Повторить', onclick: () => installUpdate() })]
      : [];
  bar.hidden = false;
  bar.classList.toggle('bad', j.stage === 'dead' || j.stage === 'stuck');
  bar.classList.toggle('ok', j.stage === 'done');
  clear(bar);
  bar.append(
    h('span', { class: 'upd-dot' }),
    h('div', { class: 'upd-text' },
      h('b', { text: `${title}${version ? ` ${version}` : ''}` }),
      h('span', { text: j.stage === 'asked' || j.stage === 'installing' ? `${sub} · ${secs} с` : j.note || sub })),
    h('div', { class: 'upd-act' }, ...act,
      h('button', { class: 'icon-btn sm', title: 'Скрыть', onclick: () => { S.job = null; if (jobTimer) { clearInterval(jobTimer); jobTimer = null; } drawJob(); drawStatus(); } }, icon('x', 'sm'))),
    ...(running ? [h('div', { class: 'upd-line' })] : []));
  drawStatus();
}

async function installUpdate() {
  const offered = (S.upd && S.upd.offered) || {};
  const res = await api.updates.now().catch((e) => ({ asking: false, note: e.message || String(e) }));
  S.job = { stage: res.asking ? 'asked' : 'dead', at: Date.now(), offered, note: res.note || '', base: null };
  S.updHidden = true;
  drawJob();
  drawUpdate();
  if (!res.asking) return;
  if (!jobTimer) jobTimer = setInterval(pollJob, 2500);
}

// Every couple of seconds: did the version change (done), is the journal growing (installing), is the loop running at
// all? Nothing is installed by the window — it only watches what the synchronizer is doing.
async function pollJob() {
  const j = S.job;
  if (!j) {
    if (jobTimer) { clearInterval(jobTimer); jobTimer = null; }
    return;
  }
  const st = await api.updates.status().catch(() => null);
  if (!st) return;
  const age = Date.now() - j.at;
  if (!j.base) j.base = { version: st.version, logAt: st.logAt };
  const offered = String((j.offered || {}).version || '');
  if (age > 240000 && (j.stage === 'asked' || j.stage === 'installing')) j.stage = 'stuck';
  else if (offered && st.version && st.version === offered && st.version !== j.base.version) j.stage = 'done';
  else if (!st.running) j.stage = 'dead';
  else if (st.logAt && st.logAt !== j.base.logAt) j.stage = 'installing';
  j.status = st;
  drawJob();
  if (j.stage === 'done' || j.stage === 'dead' || j.stage === 'stuck') {
    if (jobTimer) { clearInterval(jobTimer); jobTimer = null; }
    if (j.stage === 'done') checkUpdates(false);
  }
}

let profilePhoto = null;
let photoPending = false;
function profileAvatar(small = false) {
  if (profilePhoto) return h('img', { class: small ? 'hero-photo' : 'avatar', src: profilePhoto.src, alt: '' });
  return small ? h('span', { class: 'dot ready' })
    : h('span', { class: 'avatar', text: initials(S.info.person, S.info.agent) });
}

async function refreshPhoto() {
  if (!api.employeePhoto || !S.info.connected || photoPending) return;
  photoPending = true;
  try {
    const next = await api.employeePhoto(profilePhoto?.version);
    if (next?.unchanged || (!next && !profilePhoto)) return;
    if (next) {
      const image = new Image();
      image.src = next.src;
      await image.decode();
    }
    profilePhoto = next;
  } catch {
    profilePhoto = null;
  } finally {
    photoPending = false;
  }
  document.querySelector('#side-foot .avatar')?.replaceWith(profileAvatar());
  document.querySelector('.hero-who')?.firstElementChild?.replaceWith(profileAvatar(true));
}

function drawSidebar() {
  const nc = $('new-chat');
  nc.replaceChildren(icon('plus'), h('span', { text: 'Новый разговор' }), h('kbd', { text: 'Ctrl N' }));
  nc.onclick = newChat;
  $('nav-files').replaceChildren(icon('monitor'), h('span', { text: 'Файлы компьютера' }));
  $('nav-files').onclick = () => pane.toggle('files');
  $('nav-storage').replaceChildren(icon('cloud'), h('span', { text: 'Хранилище SYSAI' }));
  $('nav-storage').onclick = () => pane.toggle('storage');
  $('nav-projects').replaceChildren(icon('folder'), h('span', { text: 'Проекты' }));
  $('nav-projects').onclick = () => pane.toggle('projects');
  pane.supplySidebar = h('nav', { class: 'supply-sidebar', 'aria-label': 'Снабжение' },
    Object.entries(QUEUES).map(([key, label]) => h('button', { class: 'nav-item', type: 'button', text: label, dataset: { supplyQueue: key },
      onclick: () => { pane.supply.setQueue(key); pane.show('supplyQueue'); } })));
  $('nav-projects').after(pane.supplySidebar);
  pane.salesSidebar = h('nav', { class: 'supply-sidebar sales-sidebar', 'aria-label': 'Коммерческий отдел' },
    h('button', { class: 'nav-item', type: 'button', onclick: () => { pane.show('tenders'); pane.tenders.openProfile(); } },
      icon('search'), h('span', { text: 'Профиль поиска' })),
    h('button', { class: 'nav-item', type: 'button', onclick: () => findTenders() }, icon('spark'), h('span', { text: 'Найти новые тендеры' })),
    h('button', { class: 'nav-item', type: 'button', onclick: () => { pane.show('tenders'); pane.tenders.exportExcel(); } },
      icon('download'), h('span', { text: 'Экспорт в Excel' })));
  pane.supplySidebar.after(pane.salesSidebar);
  pane.drawWorkspace();
  $('search-field').prepend(icon('search', 'sm'));
  $('search').addEventListener('input', debounce(drawSessions, 120));
  const more = h('button', { class: 'icon-btn', title: 'Ещё', id: 'side-more' }, icon('dots'),
    h('span', { class: 'upd-badge' }));
  // Живой канал (websocket): держится ли он — и почему нет. Синхронизатор пишет это в state.json, окно читает
  // при открытии меню: «почему не мгновенно» видно здесь, а не только в журнале.
  more.addEventListener('click', async () => {
    const live = await api.updates.status().catch((e) => {
      console.error('состояние живого канала не прочитано:', e && e.message ? e.message : e);
      return null;
    });
    S.live = live && typeof live === 'object' ? live : null;
    openMenu(more, [
    { label: S.upd && S.upd.update ? `Установить обновление ${(S.upd.offered || {}).version || ''}`.trim()
      : 'Проверить обновление',
      sub: S.upd && S.upd.error ? String(S.upd.error).slice(0, 90)
        : (S.upd && S.upd.update ? S.upd.why : 'что предлагает SYSAI для этого компьютера') + liveWhy(),
      value: 'update', icon: 'download' },
    { label: 'Настройки агента', value: 'settings', icon: 'comb' },
    { label: 'Перезапустить агента', sub: 'Hermes на этом компьютере', value: 'restart', icon: 'refresh' },
    { label: 'Журнал окна', value: 'logs', icon: 'fileText' },
    { label: 'Папка SYSAI', sub: S.info.home || '', value: 'home', icon: 'folder' },
    { sep: true },
    { label: `Окно ${S.info.version || ''}`, sub: `Electron ${S.info.electron || ''} · Hermes ${(S.acp.agentInfo && S.acp.agentInfo.version) || '—'}`, value: 'about', icon: 'info' },
  ], { above: true, onPick: (v) => {
    if (v === 'update') {
      if (S.upd && S.upd.update) installUpdate();
      else checkUpdates(true);
    } else if (v === 'settings') pane.show('settings');
    else if (v === 'restart') restartAcp();
    else if (v === 'logs') api.win.logs().then((p) => openPath(p)).catch((e) => toast(e.message, 'err'));
    else if (v === 'home') api.shell.open(S.info.home).catch((e) => toast(e.message, 'err'));
  } });
  });
  $('side-foot').replaceChildren(profileAvatar(),
    h('div', { class: 'who' }, h('b', { text: S.info.person || S.info.agent || 'Агент SYSAI' }),
      h('span', { text: S.info.agent ? `агент ${S.info.agent}` : 'компьютер не подключён' })), more);
  drawUpdate();
}

// Сессия соты роя (старые, до того как окно стало прятать их сразу): в папке проекта, но окно её не вело — ни в
// разговорах проекта, ни в своей копии. Или Hermes назвал её по первой строке задания соты.
function swarmCell(s) {
  if (/^(Сота роя|Координатор роя)/.test(String(s.title || ''))) return true;
  const project = projectOfSession(s.sessionId);
  const known = project && S.projectDialogs.get(project.name);
  return Boolean(known) && !known.has(s.sessionId) && !S.stored.has(s.sessionId) && !S.convs.has(s.sessionId);
}

function drawSessions() {
  const el = $('sessions');
  const q = $('search').value.trim().toLowerCase();
  const items = S.sessions.filter((s) => !swarmCell(s)).filter((s) => !q || String(s.title || '').toLowerCase().includes(q)
    || ((projectOfSession(s.sessionId) || {}).name || '').toLowerCase().includes(q));
  clear(el);
  if (!items.length) {
    el.append(h('div', { class: 's-empty', text: q ? 'Ничего не нашлось.' : S.listError ? `Список разговоров не загрузился: ${S.listError}`
      : S.acp.state !== 'ready' ? 'Разговоры появятся, когда агент запустится.' : 'Здесь будут ваши разговоры с агентом.' }));
    return;
  }
  // by time (today, yesterday…) or by project: the conversations of a project together, the newest project first
  const byProject = S.info.workspace === 'plc' && localStorage.getItem('sysai.sessions.by') === 'project';
  const nameOf = (s) => (projectOfSession(s.sessionId) || {}).name || '';
  if (byProject) {
    const newest = new Map();
    for (const s of items) if (!newest.has(nameOf(s))) newest.set(nameOf(s), String(s.updatedAt || ''));
    const order = [...newest.keys()].sort((x, y) => (x === '' ? 1 : y === '' ? -1 : newest.get(y).localeCompare(newest.get(x))));
    items.sort((x, y) => order.indexOf(nameOf(x)) - order.indexOf(nameOf(y)));
  }
  const some = S.sessions.some((s) => nameOf(s));
  if (some && !q) {
    el.append(h('button', { class: 's-by', title: 'Как сложить список разговоров',
      onclick: () => { localStorage.setItem('sysai.sessions.by', byProject ? 'time' : 'project'); drawSessions(); } },
    icon(byProject ? 'folder' : 'clock', 'sm'), h('span', { text: byProject ? 'По проектам' : 'По времени' })));
  }
  let last = '';
  for (const s of items) {
    const g = byProject ? (nameOf(s) || 'Без проекта') : group(s.updatedAt);
    if (g !== last) { el.append(h('div', { class: 's-group', text: g })); last = g; }
    const conv = S.convs.get(s.sessionId);
    const busy = conv && (conv.running || conv.waiting);
    const title = (conv && conv.title) || s.title || 'Без названия';
    const project = projectOfSession(s.sessionId);
    const kept = S.stored.has(s.sessionId);
    const isChat = Boolean(project) && S.projectChat.get(project.name) === s.sessionId;
    const del = h('span', { class: 's-del', role: 'button', tabindex: '0', title: 'Удалить разговор', onclick: (e) => { e.stopPropagation(); deleteConv(s.sessionId); } }, icon('trash', 'sm'));
    el.append(h('button', { class: `s-item${s.sessionId === S.current ? ' on' : ''}${conv && conv.waiting ? ' waits' : ''}${kept ? ' kept' : ''}${isChat ? ' pj-chat' : ''}`,
      title: `${project ? `${title}\n${isChat ? 'Чат проекта' : 'Проект'}: ${project.name}` : title}${kept ? '\nИстория хранится на этом компьютере' : ''}`,
      onclick: () => selectConv(s.sessionId) },
    h('span', { class: 't' }, project ? h('i', { class: 's-project', text: project.name }) : null, title), busy ? h('span', { class: 'busy', title: conv.waiting ? 'Ждёт вашего ответа' : 'Работает' })
      : h('span', { class: 'when', text: when(s.updatedAt, { short: true }) }), del));
  }
  if (S.cursor && !q) el.append(h('button', { class: 's-more', text: 'Показать ещё', onclick: () => loadSessions(true) }));
}

// «Сохранить разговор»: a Markdown file of what was asked and answered — into the project of the conversation or into
// the person's documents.
async function exportConv() {
  const conv = current();
  if (!conv || conv.empty) return;
  const s = S.sessions.find((x) => x.sessionId === conv.id);
  const project = projectOf(conv.cwd || (s && s.cwd));
  try {
    const file = await api.conv.export({ title: conv.title || (s && s.title) || 'Разговор', project: project ? project.name : '',
      agent: S.info.agent || '', blocks: conv.plain() });
    toast(`Разговор сохранён: ${file}`, 'ok', 7000);
    if (project && pane.projects.name === project.name) pane.projects.open(project.name, true);
  } catch (err) {
    toast(`Разговор не сохранён: ${err.message}`, 'err');
  }
}

function drawTop() {
  const conv = current();
  const s = conv && S.sessions.find((x) => x.sessionId === conv.id);
  const project = conv && projectOf(conv.cwd || (s && s.cwd));
  $('top-title').textContent = conv ? `${project ? `${project.name} · ` : ''}${conv.title || (s && s.title) || (conv.draft ? 'Новый разговор' : 'Разговор')}` : '';
  const acts = $('top-actions');
  // a native replaceChildren writes null as the text «null»: only real nodes go in
  acts.replaceChildren(...[
    conv && !conv.empty ? h('button', { class: 'icon-btn', title: project ? `Сохранить разговор в проект «${project.name}» (_work/notes)`
      : 'Сохранить разговор файлом (Документы → SYSAI Разговоры)', onclick: () => exportConv() }, icon('download')) : null,
    S.info.workspace !== 'sales' ? null : h('button', { class: `icon-btn${pane && pane.opened && pane.tab === 'tenders' ? ' on' : ''}`, title: 'Тендеры: icetrade.by и goszakupki.by',
      onclick: () => pane.toggle('tenders') }, icon('search')),
    h('button', { class: `icon-btn${pane && pane.opened ? ' on' : ''}`, title: 'Файлы и просмотр (Ctrl+B)',
      onclick: () => pane.toggle() }, icon('panel')),
  ].filter(Boolean));
}

function bootScreen() {
  const st = S.acp;
  const tile = h('span', { class: `tile${st.state === 'starting' ? ' live' : ''}` }, h('i'), h('i'), h('i'));
  if (!S.info.connected) {
    return h('div', { class: 'boot' }, tile, h('h2', { text: 'Компьютер не подключён к SYSAI' }),
      h('div', { text: 'Запустите установщик со страницы агента в SYSAI (Сеть агентов → агент → «Подключить ПК») — он подключит этот компьютер, и здесь появится ваш агент.' }));
  }
  if (st.state === 'starting' || !st.state) {
    return h('div', { class: 'boot' }, tile, h('h2', { text: 'Запускаю агента…' }),
      h('div', { text: st.message || 'Hermes поднимается на этом компьютере — обычно это несколько секунд.' }));
  }
  const title = st.state === 'missing' ? 'Hermes не найден' : st.state === 'stopped' ? 'Агент остановился' : 'Агент не запустился';
  const acts = h('div', { class: 'boot-acts' },
    h('button', { class: 'btn primary', onclick: restartAcp }, icon('refresh', 'sm'), 'Перезапустить'),
    h('button', { class: 'btn outline', onclick: () => api.win.logs().then((p) => openPath(p)).catch((e) => toast(e.message, 'err')) }, icon('fileText', 'sm'), 'Журнал'));
  return h('div', { class: 'boot' }, tile, h('h2', { text: title }), h('div', { class: 'selectable', text: st.message || '' }),
    st.stderr ? h('pre', { text: st.stderr }) : null, acts);
}

function emptyState() {
  const name = firstName(S.info.person);
  const who = [S.info.agent, S.info.person].filter(Boolean).join(' · ');
  return h('div', { class: 'empty' },
    h('div', { class: 'hero-glow', 'aria-hidden': 'true' }),
    h('span', { class: 'tile hero-tile' }, h('i'), h('i'), h('i')),
    h('h1', {}, 'Агент ', h('span', { class: 's', text: 'SYS' }), h('span', { class: 'a', text: 'AI' })),
    h('p', { class: 'hero-lead', text: `${name ? `${name}, чем` : 'Чем'} помочь? Работаю на этом компьютере: файлы, программы, Хранилище SYSAI.` }),
    who ? h('div', { class: 'hero-who' }, profileAvatar(true), h('span', { text: who })) : null,
    h('div', { class: 'suggest' }, chatStarters(S.info.workspace).map(([ico, title, sub, prompt, action]) =>
      h('button', { class: 'sug', onclick: () => action === 'tenders' ? findTenders() : composer.chip(title, prompt) },
        h('span', { class: 'sug-ico' }, icon(ico, 'sm')),
        h('span', { class: 'sug-txt' }, h('b', { text: title }), h('small', { text: sub }))))));
}

function drawThread(error = '') {
  const thread = $('thread');
  const conv = current();
  let content;
  if (!S.info.connected || (S.acp.state !== 'ready' && (!conv || conv.empty))) content = bootScreen();
  else if (error && !conv) content = h('div', { class: 'boot' }, h('h2', { text: 'Что-то пошло не так' }), h('div', { text: error }),
    h('button', { class: 'btn primary', onclick: () => newChat() }, 'Попробовать снова'));
  else if (!conv) content = h('div', { class: 'boot' }, h('span', { class: 'spinner' }));
  else if (conv.loading && conv.empty) content = h('div', { class: 'boot' }, h('span', { class: 'spinner' }), h('div', { text: 'Открываю разговор…' }));
  else if (conv.empty && conv.draft) content = emptyState();
  else {
    for (const block of conv.blocks) drawInvoiceBatch(conv, block);
    content = conv.root;
  }
  if (thread.firstChild !== content || thread.childElementCount !== 1) thread.replaceChildren(content);
  if (conv && content === conv.root && conv.scroll !== undefined && !S.stuck) thread.scrollTop = conv.scroll;
  onScroll();
}

function drawStatus() {
  const bar = $('statusbar');
  const st = S.acp.state || 'stopped';
  const conv = current();
  const running = [...S.convs.values()].some((c) => c.running);
  const label = !S.info.connected ? 'Не подключён к SYSAI' : { ready: running ? 'Агент работает' : 'Агент готов',
    starting: 'Агент запускается…', stopped: 'Агент остановлен', error: 'Агент не запустился', missing: 'Hermes не найден' }[st] || st;
  const state = h('button', { class: 'item', title: S.acp.message || 'Hermes по ACP на этом компьютере' },
    h('span', { class: `dot ${st === 'ready' && running ? 'busy' : st}` }), h('span', { text: label }));
  state.addEventListener('click', () => openMenu(state, [
    { header: S.acp.agentInfo ? `Hermes ${S.acp.agentInfo.version || ''}` : 'Hermes' },
    { label: 'Настройки агента', value: 'settings', icon: 'comb' },
    { label: 'Перезапустить агента', value: 'restart', icon: 'refresh' },
    { label: 'Журнал окна', value: 'logs', icon: 'fileText' },
  ], { above: true, onPick: (v) => (v === 'restart' ? restartAcp() : api.win.logs().then((p) => openPath(p))) }));
  const items = [state];
  if (S.job && S.job.stage !== 'done') {
    const [title] = JOB_TEXT[S.job.stage] || JOB_TEXT.asked;
    const chip = h('button', { class: `item job${S.job.stage === 'dead' || S.job.stage === 'stuck' ? ' bad' : ''}`,
      title: 'Обновление: нажмите — подробности' }, h('span', { class: 'job-spin' }), h('span', { text: title.toLowerCase() }));
    chip.addEventListener('click', () => drawJob());
    items.push(chip);
  }
  if (S.info.agent) items.push(h('span', { class: 'item', title: 'Агент SYSAI этого компьютера' }, icon('users', 'sm'), h('span', { text: S.info.agent })));
  const model = conv && (conv.config || []).find((o) => o.id === 'model');
  if (model) {
    const all = [];
    for (const o of model.options || []) { if (Array.isArray(o.options)) all.push(...o.options); else all.push(o); }
    const cur = all.find((o) => o.value === model.currentValue);
    items.push(h('span', { class: 'item', title: 'Модель разговора' }, icon('cube', 'sm'), h('span', { text: (cur && cur.name) || model.currentValue || '' })));
  }
  if (conv && conv.usage && conv.usage.size) {
    const pct = Math.max(0, Math.min(100, Math.round((conv.usage.used / conv.usage.size) * 100)));
    const k = (n) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
    items.push(h('span', { class: 'item', title: `Контекст: ${conv.usage.used} из ${conv.usage.size} токенов` },
      h('span', { class: 'meter' }, h('i', { style: { width: `${pct}%` } })), h('span', { text: `${k(conv.usage.used)} / ${k(conv.usage.size)}` })));
  }
  items.push(h('span', { class: 'grow' }));
  if (S.info.server) {
    let host = S.info.server;
    try { host = new URL(S.info.server).host; } catch { /* as is */ }
    items.push(h('span', { class: 'item', title: `Сервер SYSAI: ${S.info.server}` }, icon('cloud', 'sm'), h('span', { text: host })));
  }
  items.push(h('span', { class: 'item', title: 'Версия окна' }, h('span', { text: `окно ${S.info.version || ''}` })));
  const dark = document.documentElement.dataset.theme !== 'light';
  const tog = h('button', { class: 'item theme-tog', title: dark ? 'Светлая тема' : 'Тёмная тема',
    'aria-label': dark ? 'Включить светлую тему' : 'Включить тёмную тему' }, icon(dark ? 'sun' : 'moon', 'sm'));
  tog.addEventListener('click', () => { applyTheme(dark ? 'light' : 'dark'); drawStatus(); });
  items.push(tog);
  bar.replaceChildren(...items);
}

// ---------------------------------------------------------------------------------------------- scrolling
function saveScroll() {
  const conv = current();
  if (conv) conv.scroll = $('thread').scrollTop;
}

function stick() {
  if (!S.stuck) { onScroll(); return; }
  const thread = $('thread');
  requestAnimationFrame(() => { thread.scrollTop = thread.scrollHeight; });
}

function onScroll() {
  const thread = $('thread');
  const gap = thread.scrollHeight - thread.scrollTop - thread.clientHeight;
  S.stuck = gap < 80;
  $('to-bottom').hidden = S.stuck || !current() || current().empty;
  $('topbar').classList.toggle('scrolled', thread.scrollTop > 4);
}

// ---------------------------------------------------------------------------------------------- the rest
function linkClicks(e) {
  const copy = e.target.closest('[data-copy]');
  if (copy) {
    const code = copy.closest('pre') && copy.closest('pre').querySelector('code');
    if (code) api.clipboard.write(code.textContent).then(() => toast('Код скопирован', 'ok', 1500));
    return;
  }
  const p = e.target.closest('[data-path]');
  if (p) {
    e.preventDefault();
    openPath(p.dataset.path);
    return;
  }
  const a = e.target.closest('a[href]');
  if (a) {
    e.preventDefault();
    const href = a.getAttribute('href') || '';
    if (/^(https?:|mailto:)/i.test(href)) api.shell.external(href).catch((err) => toast(err.message, 'err'));
  }
}

async function restartAcp() {
  try {
    await api.acp.restart();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function resizer(el, { varName, min, max, from, key }) {
  el.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    el.setPointerCapture(e.pointerId);
    el.classList.add('dragging');
    document.body.classList.add('resizing');
    let w = 0;
    const move = (ev) => {
      w = Math.round(Math.max(min, Math.min(max(), from(ev))));
      document.documentElement.style.setProperty(varName, `${w}px`);
    };
    const up = () => {
      el.classList.remove('dragging');
      document.body.classList.remove('resizing');
      el.removeEventListener('pointermove', move);
      el.removeEventListener('pointerup', up);
      el.removeEventListener('pointercancel', up);
      if (w) localStorage.setItem(key, String(w));
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerup', up);
    el.addEventListener('pointercancel', up);
  });
}

function wire() {
  const thread = $('thread');
  thread.addEventListener('scroll', onScroll, { passive: true });
  thread.addEventListener('click', linkClicks);
  $('to-bottom').append(icon('chevD'));
  $('to-bottom').addEventListener('click', () => { S.stuck = true; stick(); });
  const side = Number(localStorage.getItem('sysai.side.w') || 0);
  if (side) document.documentElement.style.setProperty('--side-w', `${side}px`);
  resizer($('side-resizer'), { varName: '--side-w', min: 200, max: () => 420, from: (e) => e.clientX, key: 'sysai.side.w' });
  resizer($('pane-resizer'), { varName: '--pane-w', min: 320, max: () => Math.max(320, window.innerWidth - $('sidebar').offsetWidth - 380),
    from: (e) => window.innerWidth - e.clientX, key: 'sysai.pane.w' });
  document.addEventListener('keydown', (e) => {
    const k = e.key.toLowerCase();
    if (e.ctrlKey && !e.shiftKey && !e.altKey && (k === 'n' || k === 'т')) { e.preventDefault(); newChat(); }
    else if (e.ctrlKey && !e.shiftKey && (k === 'b' || k === 'и')) { e.preventDefault(); pane.toggle(); }
    else if (e.ctrlKey && (k === 'k' || k === 'л')) { e.preventDefault(); $('search').focus(); }
    else if (e.ctrlKey && (k === 'l' || k === 'д')) { e.preventDefault(); composer.focus(); }
    else if (e.key === 'Escape' && !document.querySelector('.menu') && current() && current().running &&
             (document.activeElement === document.body || document.activeElement === composer.input)) { e.preventDefault(); stop(); }
  });
  // files dropped anywhere become attachments; the page itself never navigates to a dropped file
  let depth = 0;
  const hasFiles = (e) => e.dataTransfer && [...e.dataTransfer.types].includes('Files');
  document.addEventListener('dragenter', (e) => { if (hasFiles(e)) { depth++; composer.box.classList.add('drop'); } });
  document.addEventListener('dragleave', () => { depth = Math.max(0, depth - 1); if (!depth) composer.box.classList.remove('drop'); });
  document.addEventListener('dragover', (e) => { e.preventDefault(); if (e.dataTransfer) e.dataTransfer.dropEffect = hasFiles(e) ? 'copy' : 'none'; });
  document.addEventListener('drop', (e) => {
    e.preventDefault();
    depth = 0;
    composer.box.classList.remove('drop');
    const paths = [...((e.dataTransfer && e.dataTransfer.files) || [])].map((f) => api.pathForFile(f)).filter(Boolean);
    if (paths.length) composer.attachMany(paths);
  });
}

// Соты: спросить разрешение заново и выставить значок в композере. Спрашивается при запуске и когда синхронизатор
// принёс новый документ доступов (`swarm:changed`), чтобы включённые соты появлялись без перезапуска окна.
function refreshSwarm() {
  return api.swarm.allowed().then((allowed) => {
    // новое разрешение: панель, число сот под новый предел (выбор человека цел), значок и перерисовка — combs.mjs
    applyAllowed(swarmPanel, composer, allowed);
    composer.setSwarmLimit(allowed); // «Рой: вкл» и число сот в настройках — не больше предела доступов
  }).catch((e) => {
    // не молча: непрочитанный документ доступов иначе выглядит ровно как «соты выключены» (страница → журнал окна)
    console.error('разрешение на соты не прочитано:', e && e.message ? e.message : e);
    composer.updateSwarm({ on: false });
    composer.setSwarmLimit(null);
  });
}

// Живой канал для меню «Ещё»: строку считает combs.mjs (liveLine), здесь — только разделитель.
function liveWhy() {
  const line = liveLine(S.live);
  return line ? ` · ${line}` : '';
}

async function setSupplyPermissions(on) {
  try {
    S.supplyPermissions = await api.supply.setPermissions(on);
    composer.update();
  } catch (err) { toast(err.message, 'err'); }
}

let workspaceRefresh = 0;
async function refreshWorkspace() {
  const seq = ++workspaceRefresh;
  const workspace = normalizeWorkspace(await api.workspace().catch(() => null));
  const permissions = workspace === 'supply' ? await api.supply.permissions?.().catch(() => null) : null;
  if (seq !== workspaceRefresh) return;
  S.supplyPermissions = permissions;
  if (workspace === S.info.workspace) { composer.update(); return; }
  S.info.workspace = workspace;
  S.auto = { on: false, count: 0 };
  pane.updateWorkspace(workspace);
  composer.autoBtn.hidden = workspace !== 'plc';
  composer.update();
  drawSessions();
  drawThread();
  drawTop();
  if (workspace === 'plc') {
    loadProjectChats();
    const state = await api.auto.get().catch(() => null);
    if (state && seq === workspaceRefresh && S.info.workspace === 'plc') { S.auto = state; composer.update(); }
  }
}

async function main() {
  S.info = await api.info().catch(() => ({}));
  document.title = S.info.agent ? `Агент SYSAI — ${S.info.agent}` : 'Агент SYSAI';
  S.info.workspace = normalizeWorkspace(S.info.workspace);
  S.supplyPermissions = S.info.workspace === 'supply' ? await api.supply.permissions?.().catch(() => null) : null;
  S.auto = S.info.workspace === 'plc' ? await api.auto.get().catch(() => ({ on: false, count: 0 })) : { on: false, count: 0 };
  swarmPanel = new SwarmPanel({ api,
    // рой проверяет то, что человек как раз пишет; проект — папка текущего разговора
    question: () => (composer && composer.input ? composer.input.value : ''),
    project: () => { const c = current(); return S.info.workspace === 'plc' && c?.cwd ? c.cwd : ''; } });
  swarmPanel.onState = (state) => {
    if (composer) composer.updateSwarm({ on: swarmPanel.allowed.on, busy: swarmBusy(state) });
    onSwarmState(state);
  };
  composer = new Composer({ send, stop, setConfig, auto: () => S.auto, setAuto, undoEdit, recentEdits: () => api.auto.recent(),
    swarm: () => swarmPanel.open(), ...queueHooks(),
    supply: () => S.info.workspace === 'supply',
    permissionMode: () => S.supplyPermissions, setPermissionMode: setSupplyPermissions,
    permissionRequests: (conv) => S.info.workspace === 'supply' && conv ? [...conv.asks]
      .filter(([id]) => S.askKind.get(id) === 'session/request_permission')
      .map(([, block]) => block.el) : [],
    invoice: (text, files) => invoiceRequest(S.info.workspace, text, files),
    project: () => { const c = current(); const p = c && projectOf(c.cwd); return p ? p.name : ''; }, ready: () => S.acp.state === 'ready' && Boolean(current()),
    idle: () => (!S.info.connected ? 'Компьютер не подключён к SYSAI' : S.acp.state === 'ready' ? 'Открываю разговор…'
      : !S.acp.state || S.acp.state === 'starting' ? 'Агент запускается…' : 'Агент не запущен — нажмите «Перезапустить»') });
  $('composer-wrap').append(composer.el);
  pane = new Pane();
  drawSidebar();
  refreshPhoto();
  setInterval(refreshPhoto, 5 * 60 * 1000);
  drawTop();
  wire();
  team = initTeam(api);
  api.acp.onState(onAcpState);
  // сота роя — не разговор: её сессия не попадает в список слева
  if (api.chats.onHidden) api.chats.onHidden((id) => { S.deleted.add(id); S.sessions = S.sessions.filter((s) => s.sessionId !== id); drawSessions(); });
  if (api.onWake) api.onWake(onWake);
  api.acp.onNotification(onNotification);
  api.acp.onRequest(onRequest);
  api.acp.onRequestGone(onRequestGone);
  api.auto.onState((state) => { if (S.info.workspace === 'plc') { S.auto = state; composer.update(); } });
  // Соты: значок появляется, только если профиль это разрешает (подписанный документ доступов, а не окно)
  swarmPanel.init().then(() => refreshSwarm()).catch(() => composer.updateSwarm({ on: false }));
  // Синхронизатор принёс новый документ доступов (администратор включил соты): переспрашиваем разрешение сейчас,
  // а не только при запуске окна — иначе значок сот не появлялся до перезапуска.
  if (api.updates.onAccess) api.updates.onAccess(() => { refreshSwarm(); refreshWorkspace(); refreshPhoto(); });
  api.auto.onToggle(() => { if (S.info.workspace === 'plc') setAuto(!S.auto.on); });
  api.win.onShow(({ path, line }) => openPath(path, line));
  api.win.onNotice(({ text, kind }) => {
    if (kind === 'update') {
      toast(text, 'update', 0, { label: 'Перезапустить', onClick: () => api.win.relaunch().catch((e) => {
        // Новая копия не открылась — говорим, что делать: сборка уже установлена, окно подхватит её при следующем
        // запуске. Молчание здесь и есть то «перезапустилось и ничего», на которое жалуются.
        toast(`${e.message}. Новая версия уже установлена — закройте окно и откройте «Агент SYSAI».`, 'err', 20000);
      }) });
      return;
    }
    toast(text, kind || 'info', 15000);
  });
  loadStored();
  const reopen = localStorage.getItem('sysai.pane.open');
  if (['files', 'storage', 'canvas', 'supplyQueue', 'supplyOriginal', 'supplyCanvas', 'supplyCard'].includes(reopen) &&
      tabAllowed(pane.workspace, reopen)) pane.show(reopen);
  else if (pane.workspace === 'supply') pane.show('supplyQueue');
  composer.autoBtn.hidden = pane.workspace !== 'plc';
  // «Ничего не прилетало» больше не должно быть молчаливым: спрашиваем SYSAI при запуске и раз в полчаса.
  checkUpdates(false);
  setInterval(() => checkUpdates(false), 30 * 60 * 1000);
  // а когда новую сборку услышал синхронизатор (пульс или живой канал) — сразу, не дожидаясь получаса
  if (api.updates.onOffered) api.updates.onOffered(() => checkUpdates(false));
  onAcpState(await api.acp.state().catch(() => ({ state: 'error', message: 'нет связи с основным процессом окна' })));
  api.ready();
}

main().catch((err) => {
  document.body.replaceChildren(h('div', { class: 'boot' }, h('h2', { text: 'Окно не запустилось' }), h('pre', { text: err.stack || String(err) })));
});
