'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const config = require('./config');
const run = promisify(execFile);

const STATE = path.join('_work', 'drawing', 'plc-intake.json');
const STATUSES = new Set(['not_started', 'stale', 'needs_clarification', 'ready']);
const own = (obj, key) => Object.prototype.hasOwnProperty.call(obj, key);

function hasIntake(dir) {
  return fs.existsSync(path.join(dir, STATE));
}

async function callIntake(home, command, project, args = [], executor = run) {
  const cwd = path.join(home, 'tools', 'plc-kit');
  const script = path.join(cwd, 'plcintake.py');
  const drawing = path.join(home, 'tools', 'drawing-kit', 'drawkit.py');
  if (!fs.existsSync(script) || !fs.existsSync(drawing)) {
    throw Error('Для разбора материалов обновите инструменты plc-kit и drawing-kit в Хабе.');
  }
  const desktop = config.readJson(path.join(home, 'desktop', 'desktop.json')) || {};
  const state = config.readJson(path.join(home, 'state.json')) || {};
  const drawingPython = state.tools?.['drawing-kit']?.python;
  if (command === 'start' && drawingPython && (!path.isAbsolute(drawingPython) || !fs.existsSync(drawingPython))) {
    throw Error('Окружение инструмента drawing-kit недоступно. Обновите его в Хабе.');
  }
  const desktopPython = desktop.python && path.isAbsolute(desktop.python) && fs.existsSync(desktop.python) && desktop.python;
  const python = (command === 'start' && drawingPython) || desktopPython || (config.WIN ? 'python' : 'python3');
  let result;
  try {
    result = await executor(python, ['-s', script, command, project, ...args], {
      cwd, timeout: command === 'start' ? 180000 : 30000, maxBuffer: 32 * 1024 * 1024, windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONPATH: '', PYTHONNOUSERSITE: '1', PYTHONDONTWRITEBYTECODE: '1' },
    });
  } catch (err) {
    let reply;
    try { reply = JSON.parse(err.stdout); } catch { /* process/transport error, not a tool reply */ }
    if (reply?.status === 'error' && typeof reply.error === 'string' && reply.error) {
      if (reply.error.includes('pypdfium2')) throw Error('Не установлен PDF-модуль drawing-kit (pypdfium2). Обновите drawing-kit в Хабе.');
      throw Error(reply.error.slice(0, 1000));
    }
    if (err.killed) throw Error('Разбор материалов занял слишком много времени. Обновите проект и попробуйте снова.');
    throw Error('Локальный разбор ПЛК недоступен. Проверьте инструменты plc-kit и drawing-kit.');
  }
  let view;
  try { view = JSON.parse(result.stdout); } catch { /* malformed tool reply */ }
  if (!STATUSES.has(view?.status) || typeof view.snapshot !== 'string'
    || !Array.isArray(view.units) || !Array.isArray(view.problems) || !Array.isArray(view.questions)
    || !view.sources || typeof view.sources !== 'object' || Array.isArray(view.sources)) {
    throw Error('Инструмент plc-kit вернул неизвестный формат разбора. Обновите его в Хабе.');
  }
  return view;
}

function clarifyArgs(request) {
  const { unit, snapshot, answers } = request || {};
  if (typeof unit !== 'string' || !/^[A-Za-z0-9_]{1,16}$/.test(unit)
    || typeof snapshot !== 'string' || !/^[a-f0-9]{64}$/.test(snapshot) || !answers || typeof answers !== 'object' || Array.isArray(answers)) {
    throw Error('Карточка изменилась. Обновите проект перед выбором.');
  }
  const n = Object.keys(answers).length;
  const language = n === 1 && own(answers, 'language') && ['ld', 'st'].includes(answers.language);
  const ide = n === 1 && own(answers, 'ide') && ['machine_expert', 'haiwell_happy'].includes(answers.ide);
  const ownership = n === 2 && ['cabinet_id', 'line_id'].every((key) => {
    const value = answers[key];
    return own(answers, key) && typeof value === 'string' && value.length <= 480 && !/\p{C}/u.test(value)
      && [...value.normalize('NFKC').trim().replace(/\s+/gu, ' ')].length <= 120 && !!value.trim();
  });
  const k = answers.question;
  const v = answers.answer;
  const ownershipQuestion = typeof k === 'string' && /^signal-/.test(k);
  const ownershipChoice = ownershipQuestion && /^signal-(unit|mechanism|role|channel):signal:[a-f0-9]{24}$/.test(k)
    && (v === null || (typeof v === 'string' && (
      (k.startsWith('signal-unit:') && /^[A-Za-z0-9_]{1,16}$/.test(v))
      || (k.startsWith('signal-mechanism:') && /^(?:mechanism:[a-f0-9]{24}|not_mechanism)$/.test(v))
      || (k.startsWith('signal-channel:') && /^(?:[XY][0-9]{1,4}|(?:DI|DQ|Module_[1-9][0-9]{0,3})\.[IQ][0-9]{1,4})$/.test(v))
      || (k.startsWith('signal-role:') && /^[a-z_]{1,32}$/.test(v)))));
  const behaviorQuestion = typeof k === 'string' && k.startsWith('behavior-');
  const behaviorKind = behaviorQuestion && /^behavior-(contract|dependencies|(?:role|dependency):[a-z][a-z0-9_]{0,63}):mechanism:[a-f0-9]{24}$/.exec(k)?.[1];
  const behaviorChoice = behaviorKind && (v === null || (typeof v === 'string' && (
    (behaviorKind === 'contract' && /^[a-z][a-z0-9-]{0,63}:[a-z][a-z0-9-]{0,63}:[1-9][0-9]{0,8}$/.test(v))
    || (behaviorKind === 'dependencies' && v === 'none')
    || (behaviorKind.startsWith('role:') && /^signal:[a-f0-9]{24}$/.test(v))
    || (behaviorKind.startsWith('dependency:') && /^mechanism:[a-f0-9]{24}$/.test(v)))));
  const clarification = n === 2 && own(answers, 'answer') && typeof answers.question === 'string'
    && answers.question.length > 0 && answers.question.length <= 4096
    && (behaviorQuestion ? behaviorChoice : ownershipQuestion ? ownershipChoice : (answers.question.startsWith('cpu-binding:') && typeof answers.answer === 'string'
      && /^[A-Z0-9][A-Z0-9_.-]{0,63}$/i.test(answers.answer)) || Number.isSafeInteger(answers.answer) || (Array.isArray(answers.answer) && answers.answer.length <= 64
      && answers.answer.every((a) => typeof a === 'string' && a.length > 0 && a.length <= 128)));
  if (!language && !ide && !ownership && !clarification) throw Error('Выберите язык, среду разработки, шкаф и линию или ответ из карточки ПЛК.');
  return ['--unit', unit, '--snapshot', snapshot, '--answers', JSON.stringify(answers)];
}

async function confined(projects, name) {
  if (typeof name !== 'string' || !name.trim()) throw Error('Выберите проект ПЛК.');
  const dir = projects.dir(name);
  const root = await fs.promises.realpath(projects.root);
  const expected = path.join(root, path.basename(dir));
  if (await fs.promises.realpath(dir) !== expected || (await fs.promises.lstat(dir)).isSymbolicLink()) {
    throw Error('Папка проекта должна находиться в настройках проектов без ссылки.');
  }
  for (const rel of ['materials', 'pipeline.json', 'pipeline.json.lock', '.sysai', '_work', '_work/drawing', '_work/drawing/cache', '_work/drawing/scheme.json', STATE]) {
    const item = await fs.promises.lstat(path.join(expected, rel)).catch((err) => { if (err.code !== 'ENOENT') throw err; });
    if (item?.isSymbolicLink()) throw Error('Разбор не работает с файловыми ссылками в проекте.');
  }
  const drawing = path.join(expected, '_work', 'drawing');
  for (const folder of [drawing, path.join(drawing, 'cache')]) {
    const entries = await fs.promises.readdir(folder, { withFileTypes: true }).catch((err) => {
      if (err.code === 'ENOENT') return [];
      throw err;
    });
    if (entries.some((entry) => entry.isSymbolicLink())) throw Error('Разбор не работает с файловыми ссылками в проекте.');
  }
  return expected;
}

function legacyProject(info) {
  // Do not hide the working tools of a PLC project that predates document intake.
  const p = info.pipeline;
  return !!(p.facts?.controller || p.units?.length || info.plc.length || p.stages.some((s) => !s.skipped && s.state !== 'todo'));
}

function registerPlcIntakeHandlers({ handle, projects, home, executor }) {
  const busy = new Set();
  const tool = (action, dir, args) => callIntake(home, action, dir, args, executor);
  async function write(name, action, args) {
    const dir = await confined(projects, name);
    const info = await projects.info(name);
    if (info.pipeline.scope !== 'plc') throw Error('Разбор доступен для проекта «Только ПЛК».');
    if (!hasIntake(dir) && legacyProject(info)) throw Error('Этот проект уже начат без первичного разбора.');
    if (action === 'start' && !info.materials.length) throw Error('Сначала добавьте материалы проекта.');
    if (busy.has(dir)) throw Error('Разбор ПЛК уже выполняется.');
    busy.add(dir);
    try {
      return await tool(action, dir, args);
    } finally { busy.delete(dir); }
  }
  handle('projects:intake-start', (name) => write(name, 'start'));
  handle('projects:intake-clarify', (name, request) => write(name, 'clarify', clarifyArgs(request)));
  return async function intakeView(info) {
    if (info.pipeline.scope !== 'plc') return null;
    try {
      const dir = await confined(projects, info.name);
      if (busy.has(dir)) return { status: 'working' };
      if (!hasIntake(dir)) return legacyProject(info) ? null : { status: 'not_started' };
      return await tool('read', dir);
    } catch (err) { return { status: 'error', error: err.message }; }
  };
}

module.exports = { hasIntake, registerPlcIntakeHandlers };
