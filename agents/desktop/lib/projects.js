'use strict';
// «Проекты» of the window: one folder per project on this computer. A project holds everything the engineer gives
// (materials/: the terms of reference, drawings, documentation, finished projects of the PLC and of the panel) and
// the results the agent makes — and only the results: plc/ holds the Machine Expert project, hmi/ the panel project,
// docs/ the manual and the passport. Everything on the way to them (ST sources, templates, tables, scripts, notes,
// pictures) lives in _work/, which the window shows folded. project.md is the memory of the project, style.md the
// style it is made in, pipeline.json where the work is — the agent marks the stages with the tool plc_stage_update of
// plc-kit, the window shows them. Materials are copied in, never moved; nothing is deleted from here — «Убрать в
// _work» only moves what does not belong among the results.
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const crypto = require('node:crypto');
const buildrecord = require('./buildrecord');
const equipment = require('./equipment');

const PARTS = ['materials', 'plc', 'hmi', 'docs', '_work'];
const WORK = '_work';
// What a folder of results holds — the same as hub/seed/plc-kit/plcstage.py RESULTS (a test compares); the rest of
// what lies there is a draft and belongs to _work/.
const RESULTS = { plc: ['.project', '.projectarchive'], hmi: ['.cmtp', '.emtp', '.cxob', '.exob'], docs: ['.docx', '.pdf'] };

// What Machine Expert and EasyBuilder keep next to a project themselves (the lock of an open project, the options of
// the user, the caches of a compilation, backups) — the same as plcstage.py SERVICE: not a result and not a draft, it
// stays where the program put it. `.build.json` — the record of a clean build: it is read next to the project file.
const SERVICE = ['.~u', '.opt', '.precompilecache', '.bootinfo', '.bootinfo_guids', '.compileinfo', '.map', '.settings.conf', '.backup', '.bak', '.build.json'];

function isResult(rel) {
  const part = rel.split('/')[0];
  const low = rel.toLowerCase();
  return Boolean(RESULTS[part]) && RESULTS[part].some((e) => low.endsWith(e));
}

function isService(rel) {
  const low = rel.toLowerCase();
  return Boolean(RESULTS[rel.split('/')[0]]) && SERVICE.some((e) => low.endsWith(e));
}

// Where «Убрать в _work» puts a draft: the same path under _work/ — but the sources of the program lying right in
// plc/ (the layout before _work: *.st and project.json) go to _work/st, where the skill and plc_project_build look
// for them. Only when _work/st holds no program yet: two programs in one folder would be built as one.
function workPlace(rel, stFree) {
  const parts = rel.split('/');
  const name = parts[parts.length - 1].toLowerCase();
  if (stFree && parts.length === 2 && parts[0] === 'plc' && (name.endsWith('.st') || name === 'project.json')) return ['st'];
  return parts.slice(0, -1);
}
// What a material is for — kept in <project>/.sysai/sources.json, one record per file or folder lying right in
// materials/. The agent reads the roles from the request of a button (see prompts), the indexers — from the file.
const SOURCES = path.join('.sysai', 'sources.json');
// The conversations of a project, kept with the project: who talked about it and when — also when Hermes on this
// computer no longer has them (another computer, a profile made anew).
const DIALOGS = path.join('.sysai', 'dialogs.json');
const ROLES = [['material', 'Материал', 'ТЗ, схемы, перечни — по ним делается проект'],
  ['template', 'Шаблон', 'готовый .project или проект панели: из него берут контроллер, модули, окна'],
  ['example', 'Пример', 'проект или документ, по образцу которого делать (стиль)'],
  ['picture-library', 'Картинки', 'библиотека картинок оборудования для экранов']];
const ROLE_KEYS = ROLES.map(([key]) => key);

function guessRole(name, isDir) {
  const g = isDir ? '' : groupOf(name);
  return g === 'image' ? 'picture-library' : 'material';
}

// The stages of a project «с нуля под ключ», in order — the same as hub/seed/plc-kit/plcstage.py (a test compares).
const STAGES = [
  ['materials', 'Материалы', 'ТЗ и схемы прочитаны, механизмы и сигналы выписаны'],
  ['decisions', 'Решения', 'Контроллер, панель, связь, стиль'],
  ['plc', 'Программа ПЛК', 'Программа на ST написана и проверена'],
  ['build', 'Компиляция', 'Проект Machine Expert компилируется без ошибок'],
  ['hmi', 'Экраны', 'Экраны панели собраны, теги привязаны'],
  ['docs', 'Документы', 'Руководство пользователя и паспорт'],
];
const STATES = ['todo', 'work', 'done', 'problem'];
const FACTS = ['scope', 'controller', 'panel', 'resolution', 'link', 'language', 'style', 'machine_expert', 'project_file', 'hmi_file', 'doc_file', 'units', 'order'];
// Several controllers on one object (the same as UNIT_STAGES and ORDERS of plcstage.py: a test compares): facts.units
// lists them, these stages go once per controller; order sequential — a step per controller on the strip (ПЛК 1, ПЛК 2…).
const UNIT_STAGES = ['plc', 'build', 'hmi'];
const ORDERS = ['parallel', 'sequential'];
const PROGRAM_TITLE = { machine_expert: 'Machine Expert', haiwell_happy: 'Haiwell Happy' };
// The languages a program accepts when plc_units wrote no menu (the same as PROGRAMS of plcunits.py: a test compares).
const PROGRAM_LANGUAGES = { machine_expert: ['st', 'ld'], haiwell_happy: ['ld'] };
const PROGRAM_RECOMMEND = { machine_expert: 'st', haiwell_happy: 'ld' };
// The programs a panel is made in — the fourth group of «Выбор» (the same as PANEL_PROGRAMS of plcunits.py: a test
// compares). The pick is kept in `panel_program` of the controller: `panel` stays the model the materials name.
const PANEL_PROGRAMS = { easybuilder: 'EasyBuilder Pro', oni: 'ONI Visual Studio' };
// One writer of pipeline.json at a time across processes: the agent's plc_stage_update (plcstage.locked) and the
// window hold pipeline.json.lock from the read to the rename. A lock older than 30 s was left by a crash.
async function withPipelineLock(dir, fn, wait = 10000) {
  const lock = path.join(dir, 'pipeline.json.lock');
  const end = Date.now() + wait;
  for (;;) {
    try {
      await fsp.writeFile(lock, `${process.pid} window`, { flag: 'wx' });
      break;
    } catch (err) {
      if (err.code !== 'EEXIST') throw err;
      const st = await fsp.stat(lock).catch(() => null);
      if (st && Date.now() - st.mtimeMs > 30000) {
        await fsp.rm(lock, { force: true });
        continue;
      }
      if (Date.now() > end) throw new ProjectsError('агент сейчас пишет ход проекта — выберите ещё раз через секунду');
      await new Promise((r) => setTimeout(r, 50));
    }
  }
  try {
    return await fn();
  } finally {
    await fsp.rm(lock, { force: true });
  }
}

// What a changed choice sends back to work: the language — the program and its compilation; the link — the screens too;
// the program of the panel — the screens (and, when the link was taken off with it, what a changed link sends back).
const REOPEN = { language: ['plc', 'build'], link: ['plc', 'build', 'hmi'], style: ['plc', 'build'], panel: ['hmi'] };
// The scope of a project, chosen when it is created (the same as SCOPES and SKIP of plcstage.py: a test compares).
// The stages a scope leaves out are skipped: not work to do. No scope written down — the whole project.
const SCOPES = [
  ['full', 'Проект полностью', 'ПЛК → компиляция → экраны → документы'],
  ['plc', 'Только ПЛК', 'программа контроллера и компиляция, без экранов'],
  ['hmi', 'Только экраны', 'экраны панели по готовой программе ПЛК'],
];
const SKIP = { full: [], plc: ['hmi'], hmi: ['plc', 'build'] };
// a scope is one of SKIP's own keys — never a name inherited from Object.prototype («constructor», «__proto__»…)
const isScope = (scope) => typeof scope === 'string' && Object.prototype.hasOwnProperty.call(SKIP, scope);
const LANGUAGES = { st: 'ST', ld: 'LD' };
const LINKS = { opcua: 'OPC UA', modbus_tcp: 'Modbus TCP', modbus_rtu: 'Modbus RTU' };
const MAX_COPY = 2 * 1024 * 1024 * 1024; // one file
const MAX_FILES = 3000;
const GROUPS = {
  plc: 'export project xml st gpc projectarchive smbp library',
  hmi: 'cmtp emtp cxob exob mtp fsprj',
  scheme: 'pdf dwg dxf',
  doc: 'docx doc xlsx xls xlsm csv txt md rtf odt',
  image: 'png jpg jpeg bmp gif webp svg',
};
const EXT_GROUP = {};
for (const [g, list] of Object.entries(GROUPS)) for (const e of list.split(' ')) EXT_GROUP[e] = g;
const BAD_NAME = /[<>:"/\\|?*\u0000-\u001f]/;
const RESERVED = /^(con|prn|aux|nul|com\d|lpt\d)$/i;

class ProjectsError extends Error {}

function groupOf(name) {
  const e = path.extname(name).slice(1).toLowerCase();
  return EXT_GROUP[e] || 'other';
}

function cleanName(name) {
  const n = String(name || '').trim().replace(/\s+/g, ' ').replace(/[. ]+$/, '');
  if (!n) throw new ProjectsError('у проекта нужно название');
  if (n.length > 80) throw new ProjectsError('название длиннее 80 знаков');
  if (BAD_NAME.test(n) || RESERVED.test(n) || n === '.' || n === '..') {
    throw new ProjectsError('в названии нельзя: \\ / : * ? " < > |');
  }
  return n;
}

function template(name) {
  return `# ${name}\n\n`
    + 'Память проекта: её ведёт агент и читает в начале каждой работы. Коротко и по фактам.\n\n'
    + '## Объект\n\n_Что за объект, заказчик, шифр._\n\n'
    + '## Оборудование и сигналы\n\n_Перечень механизмов и их сигналов по схемам — с каналами модулей._\n\n'
    + '## Среда\n\n_Что за железо и чем оно открывается: контроллер → программа (Machine Expert, Haiwell Happy), '
    + 'панель → программа (EasyBuilder Pro для Weintek, ONI Visual Studio для Flexem) и разрешение панели._\n\n'
    + '## Решения\n\n_Контроллер, панель, связь (Modbus / OPC UA), стиль._\n\n'
    + '## Сделано и проверено\n\n_Что готово, чем проверено, что должен проверить инженер._\n';
}

// The menu of one controller, built from what plc_units wrote (choices) or, without it, from its program: every
// language and link with `available`, the recommended one marked, and `why` on what cannot be picked. The window draws
// it and the person picks; a choice outside it is refused (choose). Haiwell Happy has no ST, so ST is shown greyed out
// with the reason — never offered. Links come only from the catalog (plc_units): no list — no link menu, the agent asks.
// The fourth group is the program of the panel (choices.panels): EasyBuilder Pro and ONI Visual Studio. Nothing picked —
// the program of the panel the materials name stands, marked «из материалов». The links are those of the program that
// stands; a link the catalog says nothing about for it is greyed out as unknown, never as «cannot».
function menuOf(u, scope) {
  const ch = u && typeof u.choices === 'object' && u.choices ? u.choices : {};
  const program = u && u.program;
  const advertised = Array.isArray(ch.languages) && ch.languages.length ? ch.languages.filter((x) => LANGUAGES[x])
    : PROGRAM_LANGUAGES[program] || [];
  const langs = (PROGRAM_LANGUAGES[program] || []).filter((x) => advertised.includes(x));
  const langRec = langs.includes(ch.language_recommended) ? ch.language_recommended
    : langs.length > 1 && langs.includes(PROGRAM_RECOMMEND[program]) ? PROGRAM_RECOMMEND[program] : '';
  const prog = PROGRAM_TITLE[program] || 'среда контроллера';
  const language = !langs.length ? [] : Object.keys(LANGUAGES).map((value) => ({
    value, title: LANGUAGES[value], available: langs.includes(value), recommended: value === langRec,
    chosen: langs.includes(value) && u.language === value,
    why: langs.includes(value) ? '' : `${prog} — только ${langs.map((x) => LANGUAGES[x]).join(', ')}`,
  }));
  const envs = (Array.isArray(ch.panels) ? ch.panels : []).filter((x) => x && typeof x === 'object' && PANEL_PROGRAMS[x.id]);
  const named = envs.find((x) => x.materials === true);
  const standing = envs.some((x) => x.id === u.panel_program) ? u.panel_program : named ? named.id : '';
  const panel = scope === 'plc' ? [] : envs.map((x) => {
    const ok = x.available !== false;
    return {
      // `chosen` — the program that stands; `picked` — the engineer picked it (it may stand by the materials alone)
      value: x.id, title: PANEL_PROGRAMS[x.id], available: ok, recommended: false, chosen: standing === x.id,
      picked: u.panel_program === x.id,
      materials: x.materials === true, model: x.materials === true ? String(x.model || '') : '',
      why: ok ? '' : String(x.why || `ни одна панель ${PANEL_PROGRAMS[x.id]} не умеет связь с этим контроллером`),
    };
  });
  const env = envs.find((x) => x.id === standing && x.available !== false);
  const listed = (list) => (Array.isArray(list) ? list.filter((x) => LINKS[x]) : []);
  // PLC scope never derives a protocol from a panel-program family.
  const links = scope === 'plc' ? (u.panel && !u.panel_program ? listed(ch.links) : [])
    : env ? listed(env.links) : listed(ch.links);
  const unknown = env ? listed(env.links_unknown) : [];
  const wanted = scope !== 'plc' && env ? env.link_recommended : ch.link_recommended;
  const linkRec = links.includes(wanted) ? wanted : '';
  const link = !links.length && scope !== 'plc' ? [] : Object.keys(LINKS).map((value) => ({
    value, title: LINKS[value], available: links.includes(value), recommended: value === linkRec,
    chosen: links.includes(value) && u.link === value,
    unconfirmed: !links.includes(value) && (scope === 'plc' || unknown.includes(value)),
    why: links.includes(value) ? '' : scope === 'plc' ? 'совместимость для этого шкафа не подтверждена' : unknown.includes(value)
      ? `в каталоге не сказано, умеют ли панели ${PANEL_PROGRAMS[env.id]} ${LINKS[value]}`
      : 'не умеют контроллер и панель вместе',
  }));
  // the style: a card per reference project of the company (plc_units → choices.styles from the library plc_refs_build):
  // only its number and the language it is written in, no object names (просьба владельца 03.12). A style is the
  // manner of one language: an LD style is not offered for an ST program and the other way round.
  const styles = Array.isArray(ch.styles) ? ch.styles.filter((x) => x && typeof x === 'object' && typeof x.id === 'string'
    && /^[\w.-]{1,40}$/.test(x.id)) : [];
  const lang = String(u.language || (langs.length === 1 ? langs[0] : '') || '').toLowerCase();
  const style = styles.map((x) => {
    const sl = styleLanguage(x);
    const ok = !lang || !sl || sl === lang;
    return {
      value: x.id, title: x.id, language: sl, available: ok, recommended: ok && x.id === ch.style_recommended,
      chosen: u.style === x.id, why: ok ? '' : `стиль на ${sl.toUpperCase()} — для ${lang.toUpperCase()} недоступен`,
    };
  });
  return { language, link, style, panel };
}

// the language of a style: what the library says, else the end of its number («630-01-LD» → ld)
function styleLanguage(x) {
  const l = String((x && x.language) || '').toLowerCase();
  if (l === 'ld' || l === 'st') return l;
  const m = /-(LD|ST)$/i.exec(String((x && x.id) || ''));
  return m ? m[1].toLowerCase() : '';
}

// The level of the model plc_stage_update chose for the next stage and why (the fields of plcstage._model); null —
// nothing chosen. The window sets the model of the conversation by it (renderer/js/stagemodel.mjs).
function modelOf(value) {
  const v = value && typeof value === 'object' ? value : {};
  const reason = String(v.reason || '').trim().slice(0, 500);
  if (!reason) return null;
  const tier = (key) => (typeof v[key] === 'string' && /^[a-z]{1,16}$/.test(v[key]) ? v[key] : '');
  const [stage = '', stageTitle = ''] = STAGES.find(([k]) => k === v.stage) || [];
  return { tier: tier('tier'), stage, stage_title: stageTitle, pinned: v.pinned === true, reason, wanted: tier('wanted'),
    updated: String(v.updated || '') };
}

// pipeline.json of a project as the window shows it: every stage with its title, state and note; the facts the
// agent wrote down (controller, panel, link…); the stage to do next. A missing or broken file — nothing started.
function pipeline(dir) {
  let data = {};
  try {
    data = JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8').replace(/^\uFEFF/, ''));
  } catch { /* not started */ }
  const src = data && typeof data.stages === 'object' && data.stages ? data.stages : {};
  const one = (s) => {
    const x = s && typeof s === 'object' ? s : {};
    return { state: STATES.includes(x.state) ? x.state : 'todo', note: String(x.note || '').slice(0, 500), updated: String(x.updated || '') };
  };
  const stages = STAGES.map(([stage, title, goal]) => ({ stage, title, goal, ...one(src[stage]) }));
  const facts = {};
  const f = data && typeof data.facts === 'object' && data.facts ? data.facts : {};
  for (const k of FACTS) if (f[k] !== undefined && f[k] !== null && f[k] !== '') facts[k] = f[k];
  if (typeof facts.link === 'string') facts.link_title = LINKS[facts.link] || facts.link;
  if (Array.isArray(facts.resolution)) facts.resolution = facts.resolution.join('×');
  if (typeof facts.language === 'string') facts.language_title = LANGUAGES[facts.language] || facts.language;
  const scope = isScope(facts.scope) ? facts.scope : 'full';
  facts.scope_title = SCOPES.find(([k]) => k === scope)[1];
  for (const s of stages) s.skipped = SKIP[scope].includes(s.stage);
  // the controllers of the object: a list of objects with an id each; anything else is not read (one controller)
  const units = (Array.isArray(facts.units) ? facts.units : [])
    .filter((u) => u && typeof u === 'object' && typeof u.id === 'string' && /^[A-Za-z0-9_]{1,16}$/.test(u.id))
    .map((u, i) => ({ ...u, n: i + 1, title_short: `ПЛК ${i + 1}`, program_title: PROGRAM_TITLE[u.program] || '',
      link_title: LINKS[u.link] || u.link || '', language_title: LANGUAGES[u.language] || u.language || '',
      panel_program_title: PANEL_PROGRAMS[u.panel_program] || '' }))
    .map((u) => {
      const menu = menuOf(u, scope);
      return { ...u, menu, ...(scope === 'plc' ? { panel_program_title: '',
        link_title: (menu.link.find((x) => x.chosen) || {}).title || '',
        language_title: (menu.language.find((x) => x.chosen) || {}).title || '' } : {}) };
    });
  if (scope === 'plc' && units.length) {
    facts.link_title = units.length === 1 ? units[0].link_title : '';
    facts.language_title = units.length === 1 ? units[0].language_title : '';
  }
  if (units.length) facts.units = units; else delete facts.units;
  const order = ORDERS.includes(facts.order) ? facts.order : 'parallel';
  const multi = units.length > 1 ? units : [];
  const per = {};
  const saved = data && typeof data.units === 'object' && data.units ? data.units : {};
  for (const u of multi) {
    const row = saved[u.id] && typeof saved[u.id] === 'object' ? saved[u.id] : {};
    per[u.id] = Object.fromEntries(UNIT_STAGES.map((k) => [k, one(row[k])]));
  }
  // «Компиляция» written as done is done only while the record of a clean build of the cabinet's project file stands
  // (lib/buildrecord.js; the same rule as plcstage.seen of plc-kit): without a fresh one — the file was changed after
  // the compilation, the record is gone — it is shown as not begun, the reason in its note. A confirmed one carries
  // who confirmed it and when (`evidence`). Nothing is written back: the state is computed when read.
  if (!SKIP[scope].includes('build')) {
    const rows = multi.length ? multi.map((u) => [u.id, per[u.id].build]) : [['', stages.find((s) => s.stage === 'build')]];
    for (const [uid, row] of rows) {
      if (row.state !== 'done') continue;
      const ev = buildrecord.evidence(dir, f, uid);
      if (ev.fresh) row.evidence = { state: 'fresh', file: ev.file, source: ev.source, source_title: ev.source_title, at: ev.at };
      else Object.assign(row, { state: 'todo', note: ev.short, evidence: { state: ev.state, file: ev.file, reason: ev.reason } });
    }
  }
  const together = (rows) => {
    const states = rows.map((r) => r.state);
    const state = states.every((x) => x === 'done') ? 'done' : states.includes('problem') ? 'problem'
      : states.some((x) => x === 'work' || x === 'done') ? 'work' : 'todo';
    const last = rows.reduce((a, r) => (!a || (r.updated || '') > (a.updated || '') ? r : a), null) || { note: '', updated: '' };
    return { state, note: last.note, updated: last.updated };
  };
  let next = '';
  let nextUnit = '';
  if (multi.length) {
    for (const s of stages) {
      if (!UNIT_STAGES.includes(s.stage)) continue;
      Object.assign(s, together(multi.map((u) => per[u.id][s.stage])));
      s.units = multi.map((u) => ({ unit: u.id, title: u.title_short, name: u.title || '', ...per[u.id][s.stage] }));
    }
    const body = order === 'sequential'
      ? multi.flatMap((u) => UNIT_STAGES.map((k) => [k, u.id]))
      : UNIT_STAGES.flatMap((k) => multi.map((u) => [k, u.id]));
    const work = [['materials', ''], ['decisions', ''], ...body, ['docs', '']].filter(([k]) => !SKIP[scope].includes(k));
    const stateOf = ([k, id]) => (id ? per[id][k] : stages.find((s) => s.stage === k)).state;
    // a build waiting for the engineer (problem) does not hold the next controller up: the work goes on past it
    const open = work.filter((w) => stateOf(w) !== 'done');
    const pending = open.find((w) => !(w[0] === 'build' && stateOf(w) === 'problem')) || open[0];
    if (pending) [next, nextUnit] = pending;
  } else {
    const first = stages.find((s) => s.state !== 'done' && !s.skipped);
    next = first ? first.stage : '';
  }
  // the strip the window draws: for «по очереди» a step per controller between the decisions and the documents
  let steps = stages;
  if (multi.length && order === 'sequential') {
    steps = stages.filter((s) => s.stage === 'materials' || s.stage === 'decisions');
    for (const u of multi) {
      const parts = STAGES.filter(([k]) => UNIT_STAGES.includes(k))
        .map(([k, title]) => ({ stage: k, title, ...per[u.id][k], skipped: SKIP[scope].includes(k) }));
      const live = parts.filter((p) => !p.skipped);
      steps.push({ stage: 'unit', unit: u.id, title: u.title_short, goal: [u.title, u.controller, u.program_title].filter(Boolean).join(' · '),
        ...together(live.length ? live : parts), skipped: false, parts });
    }
    steps.push(...stages.filter((s) => s.stage === 'docs'));
  }
  // the menu of every controller (one controller too: facts.units of one); the documents done — the project can go
  // to the archive (finish)
  const menus = units.map((u) => ({ id: u.id, title: units.length > 1 ? u.title_short : 'Контроллер',
    name: [u.title, u.controller].filter(Boolean).join(' · '), program_title: u.program_title,
    controller: String(u.controller || ''), program: String(u.program || ''), place: String(u.title || ''), ...u.menu }))
    .filter((m) => m.language.length || m.link.length || m.style.length || m.panel.length);
  const reviews = scope === 'plc' ? equipment.readReview(dir) : [];
  const equipmentCards = scope === 'plc' ? units.map((u) => equipment.equipmentFor(u, reviews)) : [];
  const model = modelOf(data && data.model);
  return { stages, steps, facts, scope, order, units: multi, menus, equipmentCards, next, next_unit: nextUnit, ...(model ? { model } : {}),
    done: stages.filter((s) => s.state === 'done').length,
    started: stages.some((s) => s.state !== 'todo') || Object.values(per).some((r) => Object.values(r).some((x) => x.state !== 'todo')) };
}

class Projects {
  constructor(root) {
    this.root = path.resolve(root);
  }

  dir(name) {
    const p = path.join(this.root, cleanName(name));
    if (path.dirname(p) !== this.root) throw new ProjectsError('нет такого проекта');
    return p;
  }

  async _walk(dir, rel, out, depth = 0) {
    let entries = [];
    try {
      entries = await fsp.readdir(dir, { withFileTypes: true });
    } catch {
      return;
    }
    entries.sort((a, b) => a.name.localeCompare(b.name, 'ru', { numeric: true }));
    for (const e of entries) {
      if (out.length >= MAX_FILES) return;
      if (e.name.startsWith('.') || e.name.startsWith('~$')) continue;
      const p = path.join(dir, e.name);
      const r = rel ? `${rel}/${e.name}` : e.name;
      if (e.isDirectory()) {
        if (depth < 6) await this._walk(p, r, out, depth + 1);
      } else if (e.isFile()) {
        const st = await fsp.stat(p).catch(() => null);
        if (st) out.push({ name: e.name, rel: r, path: p, size: st.size, mtime: st.mtimeMs, group: groupOf(e.name) });
      }
    }
  }

  async list() {
    let entries = [];
    try {
      entries = await fsp.readdir(this.root, { withFileTypes: true });
    } catch (err) {
      if (err.code !== 'ENOENT') throw new ProjectsError(`папка проектов не читается: ${err.message}`);
    }
    const out = [];
    for (const e of entries) {
      if (!e.isDirectory() || e.name.startsWith('.')) continue;
      const dir = path.join(this.root, e.name);
      const files = [];
      await this._walk(dir, '', files);
      const st = await fsp.stat(dir).catch(() => null);
      out.push({ name: e.name, path: dir, files: files.length,
        materials: files.filter((f) => f.rel.startsWith('materials/')).length,
        updated: Math.max(st ? st.mtimeMs : 0, ...files.map((f) => f.mtime)),
        style: fs.existsSync(path.join(dir, 'style.md')),
        plc: files.some((f) => f.rel.startsWith('plc/')), hmi: files.some((f) => f.rel.startsWith('hmi/')),
        docs: files.some((f) => f.rel.startsWith('docs/')),
        // a stage the scope leaves out is not a dot in the list: it is not work to do
        stages: pipeline(dir).stages.map((s) => (s.skipped ? 'skip' : s.state)),
        chat: await this.chat(e.name),
        // разговоры проекта, которые завело окно: сессия в папке проекта, которой тут нет, — сота роя, не разговор
        dialogs: (await this._dialogsFile(e.name)).dialogs.map((d) => d.id) });
    }
    out.sort((a, b) => b.updated - a.updated);
    return { root: this.root, projects: out };
  }

  // «Удалить проект»: the folder goes to the trash of the projects folder (.trash, not shown in the list) or is
  // erased together with the materials and the results. The window asks first and names what is inside.
  async remove(name, mode = 'trash') {
    const dir = this.dir(name);
    let st = null;
    try {
      st = await fsp.stat(dir);
    } catch {
      throw new ProjectsError('нет такого проекта');
    }
    if (!st.isDirectory()) throw new ProjectsError('это не папка проекта');
    const clean = cleanName(name);
    if (mode === 'erase') {
      await fsp.rm(dir, { recursive: true, force: true });
      return { name: clean, mode: 'erase' };
    }
    const stamp = new Date().toISOString().replace(/[:]/g, '-').slice(0, 19).replace('T', ' ');
    const trash = path.join(this.root, '.trash');
    await fsp.mkdir(trash, { recursive: true });
    const to = path.join(trash, `${clean} ${stamp}`);
    await fsp.rename(dir, to);
    return { name: clean, mode: 'trash', path: to };
  }

  // A new project: the folders, the memory and the scope the person chose — the fact `scope` in pipeline.json, where
  // the agent's plc_stage_update reads it and keeps it. The whole project needs no file: no scope means the whole one.
  async create(name, scope = 'full') {
    const dir = this.dir(name);
    if (!isScope(scope)) throw new ProjectsError(`нет такого объёма проекта: ${scope}`);
    if (fs.existsSync(dir)) throw new ProjectsError(`проект «${cleanName(name)}» уже есть`);
    for (const part of PARTS) await fsp.mkdir(path.join(dir, part), { recursive: true });
    await fsp.writeFile(path.join(dir, 'project.md'), template(cleanName(name)), 'utf8');
    if (scope !== 'full') {
      await fsp.writeFile(path.join(dir, 'pipeline.json'), `${JSON.stringify({ version: 1, stages: {}, facts: { scope } }, null, 2)}\n`, 'utf8');
    }
    return this.info(name);
  }

  async info(name) {
    const dir = this.dir(name);
    const st = await fsp.stat(dir).catch(() => null);
    if (!st || !st.isDirectory()) throw new ProjectsError(`нет проекта «${cleanName(name)}»`);
    const files = [];
    await this._walk(dir, '', files);
    const part = (p) => files.filter((f) => f.rel.startsWith(`${p}/`));
    const made = [...part('plc'), ...part('hmi'), ...part('docs')];
    const work = part(WORK);
    const sources = await this.sources(name);
    return { name: path.basename(dir), path: dir, materials: part('materials'), plc: part('plc'), hmi: part('hmi'),
      docs: part('docs'), pipeline: pipeline(dir), sources, roles: ROLES, dialogs: await this.dialogs(name), chat: await this.chat(name),
      // the results (what the engineer takes to the site), what lies among them but is not one, and the drafts
      results: made.filter((f) => isResult(f.rel)), extra: made.filter((f) => !isResult(f.rel) && !isService(f.rel)),
      work: { path: path.join(dir, WORK), files: work.length, size: work.reduce((n, f) => n + f.size, 0) },
      memory: fs.existsSync(path.join(dir, 'project.md')) ? path.join(dir, 'project.md') : '',
      style: fs.existsSync(path.join(dir, 'style.md')) ? path.join(dir, 'style.md') : '',
      // the archive for the customer (plc_package): _package/<name>.zip
      package: files.filter((f) => /^_package\/[^/]+\.zip$/i.test(f.rel)),
      other: files.filter((f) => !/^(materials|plc|hmi|docs|_work|_package)\//.test(f.rel) && !/^(project\.md|style\.md|pipeline\.json)$/.test(f.rel)),
      truncated: files.length >= MAX_FILES };
  }

  // «Скомпилировалось»: the engineer compiled the program of the cabinet in the vendor's program and says there are
  // no errors. The window writes the record of a clean build next to the project file of that cabinet (source
  // `engineer`, the hash of the file as it lies now) — before the request goes to the agent: the stage is closed by
  // the record, the agent only marks it. No file of the cabinet, or several fitting — refused with the reason, and
  // nothing is sent. -> {file, sha256, at, source, project, path}
  async confirmBuild(name, unit) {
    const dir = this.dir(name);
    let facts = {};
    try {
      const data = JSON.parse((await fsp.readFile(path.join(dir, 'pipeline.json'), 'utf8')).replace(/^\uFEFF/, ''));
      if (data && typeof data.facts === 'object' && data.facts) facts = data.facts;
    } catch (err) {
      if (err.code !== 'ENOENT') throw new ProjectsError(`pipeline.json проекта не читается: ${err.message}`);
    }
    try {
      return buildrecord.confirm(dir, facts, String(unit || ''));
    } catch (err) {
      throw new ProjectsError(err instanceof buildrecord.RecordError ? err.message : `запись о сборке не записалась: ${err.message}`);
    }
  }

  // A choice from the menu of the window (menuOf): the language or the link of one controller goes into
  // pipeline.json — facts.units[i] and, for a project of one controller, the fact itself, where the agent reads it.
  // What the menu does not offer (ST for Haiwell, a link one of the devices cannot do) is refused, not written.
  // One choice at a time per project: two quick clicks never read the same pipeline.json and lose one another.
  // A changed choice sends back what was made under the old one (REOPEN): the program, its compilation and, for the
  // link, the screens — so an old OPC UA build is never uploaded or packaged as ready after the link became Modbus.
  choose(name, unit, key, value) {
    const dir = this.dir(name);
    this.locks = this.locks || new Map();
    const before = this.locks.get(dir) || Promise.resolve();
    const run = before.catch(() => {}).then(() => withPipelineLock(dir, () => this._choose(dir, unit, key, value)));
    const tail = run.catch(() => {});
    this.locks.set(dir, tail);
    tail.then(() => { if (this.locks.get(dir) === tail) this.locks.delete(dir); });
    return run;
  }

  async _choose(dir, unit, key, value, attempt = 0) {
    if (!['language', 'link', 'style', 'panel'].includes(key)) throw new ProjectsError('выбрать можно язык, связь, стиль или среду панели');
    const file = path.join(dir, 'pipeline.json');
    let data;
    let raw = '';
    try {
      raw = await fsp.readFile(file, 'utf8');
      data = JSON.parse(raw.replace(/^\uFEFF/, ''));
    } catch {
      throw new ProjectsError('в проекте ещё нет первого прогона: пусть агент разберёт материалы (plc_units)');
    }
    const facts = data && typeof data.facts === 'object' && data.facts ? data.facts : null;
    const units = facts && Array.isArray(facts.units) ? facts.units : [];
    const i = units.findIndex((u) => u && typeof u === 'object' && String(u.id).toLowerCase() === String(unit || '').toLowerCase());
    if (i < 0) throw new ProjectsError(`нет контроллера ${unit} в решениях проекта`);
    if (key === 'panel' && facts.scope === 'plc') throw new ProjectsError('выбор среды панели не входит в PLC-этап');
    const menu = menuOf(units[i], facts.scope);
    const item = menu[key].find((o) => o.value === value);
    if (!item) {
      throw new ProjectsError({ language: 'для этого контроллера меню языков ещё нет', link: 'такой связи в меню нет',
        style: 'такого проекта-образца в меню нет', panel: 'такой среды панели в меню нет' }[key]);
    }
    if (!item.available) throw new ProjectsError(`${item.title} нельзя: ${item.why}`);
    // the program of the panel is kept in `panel_program` of the controller only: `panel` (and the fact `panel`) is the
    // model the materials name. Nothing picked yet — the program of that model stands, and leaving it is a change too.
    const isPanel = key === 'panel';
    const was = isPanel ? (menu.panel.find((o) => o.chosen) || {}).value : units[i][key];
    units[i] = { ...units[i], [isPanel ? 'panel_program' : key]: value };
    if (units.length === 1 && !isPanel) facts[key] = value;
    // a new language: a style written in the other one does not fit any more — it is taken off, the engineer picks again
    let styleDropped = '';
    if (key === 'language' && units[i].style) {
      const st = menuOf(units[i]).style.find((o) => o.value === units[i].style);
      if (st && !st.available) {
        styleDropped = units[i].style;
        units[i] = { ...units[i], style: '' };
        if (units.length === 1) delete facts.style;
      }
    }
    // another program of the panel: the links are counted again by it. A link its panels are not known to do is taken
    // off — the engineer picks again — and what was made under that link goes back to work as after a changed link.
    let linkDropped = '';
    if (isPanel && units[i].link) {
      const lk = menuOf(units[i]).link.find((o) => o.value === units[i].link);
      if (!lk || !lk.available) {
        linkDropped = units[i].link;
        units[i] = { ...units[i], link: '' };
        if (units.length === 1) delete facts.link;
      }
    }
    const reopened = [];
    if ((was && was !== value) || linkDropped) {
      const now = new Date().toISOString().slice(0, 19);
      const what = { language: 'язык', link: 'связь', style: 'стиль', panel: 'среда панели' }[key];
      const titles = { language: LANGUAGES, link: LINKS, panel: PANEL_PROGRAMS }[key] || {};
      const note = `выбор изменён: ${what} ${was ? `${titles[was] || was} → ` : ''}${item.title}`
        + `${linkDropped ? `, связь ${LINKS[linkDropped] || linkDropped} снята` : ''} — переделать`;
      // several controllers keep the stages per unit, one controller — in stages
      const multi = units.length > 1;
      if (multi) data.units = data.units && typeof data.units === 'object' ? data.units : {};
      const rows = multi ? (data.units[units[i].id] = data.units[units[i].id] && typeof data.units[units[i].id] === 'object' ? data.units[units[i].id] : {})
        : (data.stages = data.stages && typeof data.stages === 'object' ? data.stages : {});
      for (const stage of linkDropped ? REOPEN.link : REOPEN[key]) {
        const row = rows[stage];
        if (row && typeof row === 'object' && row.state && row.state !== 'todo') {
          rows[stage] = { ...row, state: 'todo', note, updated: now };
          reopened.push(STAGES.find(([k]) => k === stage)[1]);
        }
      }
      if ((key === 'link' || isPanel) && !multi) delete facts.hmi_compiled;
    }
    // the agent (plc_stage_update) writes the same file from another process: if it saved while we worked, start
    // again from its version instead of writing over its progress
    const now = await fsp.readFile(file, 'utf8').catch(() => '');
    if (now !== raw) {
      if ((attempt || 0) >= 3) throw new ProjectsError('агент сейчас пишет ход проекта — выберите ещё раз через секунду');
      return this._choose(dir, unit, key, value, (attempt || 0) + 1);
    }
    const tmp = `${file}.${process.pid}.${Date.now()}.tmp`;
    await fsp.writeFile(tmp, `${JSON.stringify(data, null, 2)}\n`, 'utf8');
    await fsp.rename(tmp, file);
    // an archive made under the old choice is not the project any more: moved (never deleted) to _package/old
    const archived = [];
    if (reopened.length) {
      const pk = path.join(dir, '_package');
      const zips = (await fsp.readdir(pk).catch(() => [])).filter((f) => /\.zip$/i.test(f));
      if (zips.length) await fsp.mkdir(path.join(pk, 'old'), { recursive: true });
      for (const z of zips) {
        const to = path.join(pk, 'old', `${path.basename(z, path.extname(z))}.${Date.now()}.zip`);
        await fsp.rename(path.join(pk, z), to);
        archived.push(path.relative(dir, to).split(path.sep).join('/'));
      }
    }
    return { unit: units[i].id, key, value, title: item.title, reopened, archived, styleDropped, linkDropped };
  }

  // «Убрать в _work»: what lies in plc/, hmi/, docs/ and is not a result is moved (never deleted) to
  // _work/<the same path> (the program from plc/ — to _work/st, see workPlace); a name that is taken there gets
  // « (2)»; what Machine Expert and EasyBuilder keep themselves stays. -> [{rel, to} | {rel, error}]
  async tidy(name) {
    const dir = this.dir(name);
    const info = await this.info(name);
    const done = [];
    const stFree = !(await fsp.readdir(path.join(dir, WORK, 'st')).catch(() => [])).some((n) => n.toLowerCase().endsWith('.st'));
    for (const f of info.extra) {
      try {
        const target = path.join(dir, WORK, ...workPlace(f.rel, stFree));
        await fsp.mkdir(target, { recursive: true });
        const to = await this._free(target, f.name);
        await fsp.rename(f.path, to);
        done.push({ rel: f.rel, to: path.relative(dir, to).split(path.sep).join('/') });
      } catch (err) {
        done.push({ rel: f.rel, error: err.code === 'EBUSY' || err.code === 'EPERM' ? 'файл занят программой' : err.message });
      }
    }
    for (const part of Object.keys(RESULTS)) await this._prune(path.join(dir, part), false);
    return done;
  }

  // Folders left empty after the move go; the folder of results itself stays.
  async _prune(dir, self = true) {
    let entries = [];
    try {
      entries = await fsp.readdir(dir, { withFileTypes: true });
    } catch {
      return;
    }
    for (const e of entries) if (e.isDirectory()) await this._prune(path.join(dir, e.name));
    if (self) await fsp.rmdir(dir).catch(() => {});
  }

  // Copies files and whole folders into materials/; a name that is taken gets « (2)», « (3)»…
  async add(name, paths, meta = {}) {
    const target = path.join(this.dir(name), 'materials');
    await fsp.mkdir(target, { recursive: true });
    const done = [];
    const notes = [];
    for (const src of (Array.isArray(paths) ? paths : []).slice(0, 500)) {
      const from = path.resolve(String(src));
      try {
        const st = await fsp.stat(from);
        if (from === target || target.startsWith(from + path.sep)) throw new ProjectsError('это папка самого проекта');
        const to = await this._free(target, path.basename(from));
        if (st.isDirectory()) {
          await fsp.cp(from, to, { recursive: true, errorOnExist: true, force: false,
            filter: (p) => !path.basename(p).startsWith('~$') });
        } else {
          if (st.size > MAX_COPY) throw new ProjectsError('файл больше 2 ГБ');
          await fsp.copyFile(from, to, fs.constants.COPYFILE_EXCL);
        }
        done.push({ path: from, to });
        notes.push({ to, from, isDir: st.isDirectory(), ...(meta[src] || {}) });
      } catch (err) {
        done.push({ path: from, error: err instanceof ProjectsError ? err.message : err.code === 'ENOENT' ? 'нет такого файла' : err.message });
      }
    }
    await this._note(name, notes).catch(() => {}); // the copy is what matters; the record is made again by sources()
    return done;
  }

  // ---- the conversations of a project: <project>/.sysai/dialogs.json
  async _dialogsFile(name) {
    try {
      const data = JSON.parse(await fsp.readFile(path.join(this.dir(name), DIALOGS), 'utf8'));
      return { main: typeof data.main === 'string' ? data.main : '',
        dialogs: (Array.isArray(data.dialogs) ? data.dialogs : []).filter((d) => d && typeof d.id === 'string') };
    } catch {
      return { main: '', dialogs: [] };
    }
  }

  async dialogs(name) {
    const { main, dialogs } = await this._dialogsFile(name);
    return dialogs.map((d) => (d.id === main ? { ...d, main: true } : d))
      .sort((a, b) => String(b.updated || '').localeCompare(String(a.updated || '')));
  }

  // Чат проекта — один разговор, в котором идёт вся работа над проектом: «Продолжить», этапы и «Документация»
  // пишут в него, а не открывают новый разговор на каждую просьбу (просьба владельца 02.12). Первый разговор
  // проекта становится его чатом сам; у старых проектов без отметки — самый свежий разговор.
  async chat(name) {
    const { main, dialogs } = await this._dialogsFile(name);
    if (main && dialogs.some((d) => d.id === main)) return main;
    const last = dialogs.slice().sort((a, b) => String(b.updated || '').localeCompare(String(a.updated || '')))[0];
    return last ? last.id : '';
  }

  // Человек удалил чат проекта или выбрал другой: отметка переходит (id пустой — следующий разговор станет чатом)
  async setChat(name, id = '') {
    const st = await fsp.stat(this.dir(name)).catch(() => null);
    if (!st || !st.isDirectory()) return null;
    const data = await this._dialogsFile(name);
    await this._writeDialogs(name, { main: String(id || ''), dialogs: data.dialogs });
    return String(id || '');
  }

  // Разговор удалён — он уходит и из проекта; если это был чат проекта, отметка снимается
  async forgetDialog(name, id) {
    const st = await fsp.stat(this.dir(name)).catch(() => null);
    if (!st || !st.isDirectory() || !id) return false;
    const data = await this._dialogsFile(name);
    const was = data.dialogs.length + (data.main ? 1 : 0);
    data.dialogs = data.dialogs.filter((d) => d.id !== String(id));
    if (data.main === String(id)) data.main = '';
    if (data.dialogs.length + (data.main ? 1 : 0) === was) return false;
    await this._writeDialogs(name, data);
    return true;
  }

  async _writeDialogs(name, { main, dialogs }) {
    const file = path.join(this.dir(name), DIALOGS);
    await fsp.mkdir(path.dirname(file), { recursive: true });
    const tmp = `${file}.${process.pid}.tmp`;
    await fsp.writeFile(tmp, `${JSON.stringify({ schema: 1, main: main || '', dialogs: dialogs.slice(-200) }, null, 1)}\n`, 'utf8');
    await fsp.rename(tmp, file);
  }

  // A conversation said something in the project: it is added, or its title and time are brought up to date.
  async noteDialog(name, { id, title = '', stage = '' } = {}) {
    if (!id) return null;
    const st = await fsp.stat(this.dir(name)).catch(() => null);
    if (!st || !st.isDirectory()) return null;
    const data = await this._dialogsFile(name);
    const all = data.dialogs;
    const at = new Date().toISOString();
    let row = all.find((d) => d.id === String(id));
    if (!row) {
      row = { id: String(id), title: '', started: at, updated: at, messages: 0 };
      all.push(row);
    }
    if (title && !row.title) row.title = String(title).slice(0, 120);
    if (stage) row.stage = String(stage).slice(0, 40);
    row.updated = at;
    row.messages = (row.messages || 0) + 1;
    // первый разговор проекта — его чат; у старого проекта без отметки чатом становится тот, где сейчас пишут
    if (!data.main || !all.some((d) => d.id === data.main)) data.main = row.id;
    await this._writeDialogs(name, data);
    return { ...row, main: data.main === row.id };
  }

  // ---- what each material is for: <project>/.sysai/sources.json
  async _readSources(name) {
    try {
      const data = JSON.parse(await fsp.readFile(path.join(this.dir(name), SOURCES), 'utf8'));
      return Array.isArray(data.inputs) ? data.inputs.filter((x) => x && typeof x.path === 'string') : [];
    } catch {
      return [];
    }
  }

  async _writeSources(name, inputs) {
    const file = path.join(this.dir(name), SOURCES);
    await fsp.mkdir(path.dirname(file), { recursive: true });
    const tmp = `${file}.${process.pid}.tmp`;
    await fsp.writeFile(tmp, `${JSON.stringify({ schema: 1, inputs }, null, 1)}\n`, 'utf8');
    await fsp.rename(tmp, file);
  }

  async _hash(file) {
    const hash = crypto.createHash('sha256');
    await new Promise((resolve, reject) => {
      fs.createReadStream(file).on('data', (d) => hash.update(d)).on('end', resolve).on('error', reject);
    });
    return hash.digest('hex');
  }

  async _note(name, notes) {
    if (!notes.length) return;
    const dir = this.dir(name);
    const inputs = await this._readSources(name);
    for (const n of notes) {
      const rel = path.relative(dir, n.to).split(path.sep).join('/');
      const st = await fsp.stat(n.to);
      const row = { path: rel, kind: n.isDir ? 'folder' : 'file', role: ROLE_KEYS.includes(n.role) ? n.role : guessRole(path.basename(n.to), n.isDir),
        origin: n.origin === 'storage' ? 'storage' : 'local', from: String(n.source || n.from || ''), added: new Date().toISOString() };
      if (n.version) row.version = n.version;
      if (!n.isDir) {
        row.bytes = st.size;
        if (st.size <= 200 * 1024 * 1024) row.sha256 = n.sha256 || await this._hash(n.to);
      }
      const at = inputs.findIndex((x) => x.path === rel);
      if (at >= 0) inputs[at] = row; else inputs.push(row);
    }
    await this._writeSources(name, inputs);
  }

  // Every file and folder lying right in materials/ with its role: recorded ones as recorded, the rest (put there by
  // hand, or before this file existed) with a guessed role; records of what is gone are left out.
  async sources(name) {
    const dir = this.dir(name);
    const known = new Map((await this._readSources(name)).map((x) => [x.path, x]));
    let entries = [];
    try {
      entries = await fsp.readdir(path.join(dir, 'materials'), { withFileTypes: true });
    } catch { /* no materials yet */ }
    const out = [];
    for (const e of entries.sort((a, b) => a.name.localeCompare(b.name, 'ru', { numeric: true }))) {
      if (e.name.startsWith('.') || e.name.startsWith('~$') || !(e.isDirectory() || e.isFile())) continue;
      const rel = `materials/${e.name}`;
      const row = known.get(rel);
      out.push(row ? { ...row, role: ROLE_KEYS.includes(row.role) ? row.role : 'material' }
        : { path: rel, kind: e.isDirectory() ? 'folder' : 'file', role: guessRole(e.name, e.isDirectory()), origin: 'local', guessed: true });
    }
    return out;
  }

  async setRole(name, rel, role) {
    if (!ROLE_KEYS.includes(role)) throw new ProjectsError('нет такой роли материала');
    const all = await this.sources(name);
    const row = all.find((x) => x.path === rel);
    if (!row) throw new ProjectsError('нет такого материала');
    row.role = role;
    delete row.guessed;
    if (!row.added) row.added = new Date().toISOString();
    await this._writeSources(name, all.filter((x) => !x.guessed));
    return row;
  }

  // «Добавить из Хранилища»: files already fetched into the cache of the window (each {path — the local copy, source —
  // where it lies in the storage, version, sha256, under — a folder of the storage they came with}) are copied into
  // materials/ and recorded as taken from the storage. A folder of the storage becomes one material.
  async attach(name, files, role = '') {
    const list = (Array.isArray(files) ? files : []).filter((f) => f && typeof f.path === 'string').slice(0, 3000);
    const target = path.join(this.dir(name), 'materials');
    await fsp.mkdir(target, { recursive: true });
    const done = [];
    const notes = [];
    const folders = new Map(); // a folder of the storage -> its folder in materials/
    for (const f of list) {
      try {
        const st = await fsp.stat(f.path);
        if (st.size > MAX_COPY) throw new ProjectsError('файл больше 2 ГБ');
        const under = String(f.under || '').split('/').filter((x) => x && x !== '.' && x !== '..');
        let to;
        if (under.length) {
          const top = under[0];
          if (!folders.has(top)) {
            const made = await this._free(target, top);
            await fsp.mkdir(made, { recursive: true });
            folders.set(top, made);
            notes.push({ to: made, isDir: true, origin: 'storage', source: String(f.root || top), role });
          }
          const inside = path.join(folders.get(top), ...under.slice(1));
          await fsp.mkdir(inside, { recursive: true });
          to = path.join(inside, path.basename(f.path));
          await fsp.copyFile(f.path, to);
        } else {
          to = await this._free(target, path.basename(f.path));
          await fsp.copyFile(f.path, to, fs.constants.COPYFILE_EXCL);
          notes.push({ to, isDir: false, origin: 'storage', source: String(f.source || ''), version: f.version, sha256: f.sha256, role });
        }
        done.push({ path: f.source || f.path, to });
      } catch (err) {
        done.push({ path: f.source || f.path, error: err instanceof ProjectsError ? err.message : err.message });
      }
    }
    await this._note(name, notes);
    return done;
  }

  async _free(dir, base) {
    const ext = path.extname(base);
    const stem = base.slice(0, base.length - ext.length);
    for (let i = 1; i < 1000; i++) {
      const p = path.join(dir, i === 1 ? base : `${stem} (${i})${ext}`);
      if (!fs.existsSync(p)) return p;
    }
    throw new ProjectsError('слишком много файлов с таким именем');
  }
}

// The files of what was picked in the storage: the file itself, or every file of a folder (not deeper than 6 folders,
// not more than `limit` files). `list(folder)` is the storage listing. -> [{item, source, version, sha256, under, root}]
async function storageFiles(cfg, item, list, limit = 3000) {
  const isFolder = (x) => Boolean(x.is_folder || x.kind === 'section' || x.kind === 'folder');
  const file = (x, under, root) => ({ item: x, source: x.path, version: x.version, sha256: x.sha256 || '', under, root });
  if (!isFolder(item)) return [file(item, '', '')];
  const out = [];
  const top = String(item.name || item.path.split('/').pop() || 'Хранилище');
  const walk = async (folder, under, depth) => {
    const data = await list(folder);
    for (const x of (data && data.items) || []) {
      if (out.length >= limit) throw new ProjectsError(`в папке больше ${limit} файлов: возьмите её частями`);
      if (isFolder(x)) {
        if (depth < 6) await walk(x.path, `${under}/${x.name}`, depth + 1);
      } else out.push(file(x, under, item.path));
    }
  };
  await walk(item.path, top, 0);
  return out;
}

// What the person sends to the agent with the buttons of a project. The work itself is the agent's (the skills
// plc-project and project-docs with the tools plc-kit, machine-expert, ebpro-cmtp, pic-index, doc-kit); the folder
// must be open to it for writing in SYSAI.
// чем шкаф открывается и где его файлы: Machine Expert — _work/st/<id> и plc/<имя>-<id>.project, Haiwell — hawell/<id>/<имя>.gpc
function unitCompile(name, where, u) {
  const hw = u.program === 'haiwell_happy';
  const who = `Шкаф ${u.title_short || u.id} (unit ${u.id}${u.title ? `, ${u.title}` : ''}${u.controller ? `, ${u.controller}` : ''}). `;
  const files = hw
    ? `Его проект Haiwell — hawell/${u.id}/*.gpc (hawell_export {spec_file: _work/spec/${u.id}.spec.json, out_dir: <папка проекта>, unit: "${u.id}"}). `
    : `Его программа — _work/st/${u.id}, файл проекта — plc/<имя>-${u.id}.project. `;
  const mark = `Этап отмечай только для этого шкафа: plc_stage_update {stage: build, unit: "${u.id}"}; другие шкафы не трогай. `;
  const head = `Проект «${name}», навык plc-project. ${where}\n${who}${files}`;
  return {
    compiled: `${head}Да, окей: я скомпилировал программу этого шкафа в ${hw ? 'Haiwell Happy' : 'среде'} — ошибок нет. `
      + (hw ? '' : `Если я что-то правил в среде и сохранил — сначала перечитай его файл проекта и перенеси правки в _work/st/${u.id}. `)
      + `${mark}Отметь «Компиляцию» этого шкафа готовой (state done) и переходи к этапу next.`,
    compileErrors: `${head}Компиляция программы этого шкафа не прошла — есть ошибки. ${mark}`
      + 'Отметь его «Компиляцию» как problem, спроси меня текст ошибок'
      + (hw ? ' (Haiwell Happy скриптом не компилируется; сам файл проверь hawell_check)'
        : ` (или прочитай их me_build по его файлу с src_dir: _work/st/${u.id}, если Machine Expert на этом ПК есть)`)
      + ', разбери каждую, исправь программу этого шкафа и собери его файл заново; потом я скомпилирую ещё раз.',
    compileHere: hw ? '' : `${head}Скомпилируй программу этого шкафа сам: me_find — есть ли Machine Expert на этом ПК; `
      + `есть — me_build {file: plc/<имя>-${u.id}.project, src_dir: _work/st/${u.id}}, ошибки разбери по файлу и строке, `
      + `исправь, собери его файл заново и компилируй снова до нуля ошибок. ${mark}Ноль — отметь «Компиляцию» этого шкафа `
      + 'готовой. Machine Expert нет — скажи мне, я скомпилирую в самой программе.',
  };
}

function prompts(info) {
  // what each material is for, when somebody said so: the agent need not guess which file is the template
  const said = (info.sources || []).filter((x) => x.role !== 'material');
  const by = (role) => said.filter((x) => x.role === role).map((x) => x.path).slice(0, 12).join(', ');
  const roles = [['template', 'Шаблон'], ['example', 'Пример (образец стиля)'], ['picture-library', 'Библиотека картинок']]
    .filter(([role]) => by(role)).map(([role, label]) => `${label}: ${by(role)}.`).join(' ');
  const where = `Папка проекта: ${info.path}${roles ? `\n${roles}` : ''}`;
  const pl = info.pipeline || pipeline(info.path);
  const next = pl.stages.find((s) => s.stage === pl.next);
  const nextUnit = pl.next_unit && (pl.units || []).find((u) => u.id === pl.next_unit);
  const resume = pl.started && next
    ? `Работа уже начата: продолжай с этапа «${next.title}»${nextUnit ? ` для ${nextUnit.title_short} (unit ${nextUnit.id})` : ''} `
      + '(ход — в pipeline.json, решения — в project.md).'
    : 'Начни с материалов.';
  const scope = isScope(pl.scope) ? pl.scope : 'full';
  const head = scope === 'plc' ? `Сделай для проекта «${info.name}» только программу ПЛК, с нуля, по навыку plc-project.`
    : scope === 'hmi' ? `Сделай для проекта «${info.name}» только экраны панели, по навыку plc-project.`
      : `Создай проект «${info.name}» полностью, с нуля, по навыку plc-project.`;
  // what the scope leaves out is said in the request too: the agent does not start a stage nobody asked for
  const route = scope === 'plc'
    ? 'Объём — только ПЛК (факт scope: plc): этап «Экраны» пропущен, после компиляции предложи мне документацию. '
    : scope === 'hmi'
      ? 'Объём — только экраны (факт scope: hmi): этапы «Программа ПЛК» и «Компиляция» пропущены — программа ПЛК уже '
        + 'есть в materials или plc, теги для экранов бери из неё (plc_hmi_tags). '
      : '';
  // the stages of the request, only those the scope has: an agent following the list never starts a skipped stage
  const steps = [
    ['materials', 'материалы'],
    ['decisions', 'решения (контроллер, панель и связь OPC UA или Modbus — plc_link по ТЗ; шаблон проекта)'],
    ['plc', 'программа ПЛК на ST'],
    ['build', 'файл проекта Machine Expert (plc_project_build по шаблону; компиляция — me_build, без шаблона — '
      + 'me_create; исправляй ошибки до нуля)'],
    ['hmi', 'экраны панели (картинки — pic-index, теги — plc_hmi_tags)'],
  ].filter(([key]) => !SKIP[scope].includes(key)).map(([, text]) => text).join(' → ');
  // a decision not recorded yet: the window asks the agent to put the question to the person — a card, not a guess
  const ask = (what, how) => `Проект «${info.name}», навык plc-project. ${where}
В решениях проекта не записано: ${what}. `
    + `Спроси меня карточкой (${how}), запиши ответ в факты pipeline (plc_stage_update) и в project.md, ничего не додумывай. `
    // 04.12 «нажал на связь — он всё сбросил и начал заново»: the question is one decision, not a new first pass
    + 'Это одно решение в начатом проекте, не новый проект: plc_units заново не запускай, спецификации и готовое не '
    + 'переделывай. Контроллеров несколько (facts.units) — спроси, для какого, и запиши facts {units: [{id, …}]} только '
    + 'с ним: остальные останутся как есть. Язык, связь и стиль из меню «Выбор» окна не спрашивай — скажи, что выбор там. '
    + 'После ответа продолжи с этапа next.';
  const review = scope === 'plc' ? 'Оборудование ПЛК: если доступен навык plc-equipment-engineering, следуй ему. '
    + 'Сохрани исходный BOM. Если MCP plc-equipment доступен, используй plc_equipment_lookup для каждого точного артикула '
    + 'и plc_equipment_review_bom для каждого документированного состава шкафа (линия, шкаф, ПЛК, экземпляры модулей '
    + 'и явные слоты; не выводи слот из позиции в списке). Если данных не хватает, спроси карточкой по этому шкафу. '
    + 'Если MCP недоступен или ответ не получен, не имитируй его: проверка не выполнена. Совпадение артикула не подтверждает '
    + 'совместимость; hw_modules — не доказательство. Не рекомендуй замену или экономию по количеству каналов. '
    + 'По запросу инженера проверяй замену через plc_equipment_compare_substitution; при неизвестных или конфликтующих данных '
    + 'не рекомендуй и не меняй BOM. Запиши сведения для карточек в ' + equipment.FILE + ' отдельно от pipeline.json: '
    + '{version: 1, units: [{unit_id, line_id, cabinet_id, basis: {controller, cabinet, src, program, language}, '
    + 'catalog_revision, claim_bundle_revision, controller: {instance_id, model, source, catalog_match, variant_id}, '
    + 'modules: [{instance_id, model, slot, source, catalog_match, variant_id}]}]}. '
    + 'unit_id — существующий id из facts.units; basis — исходные строки соответствующего шкафа из сохранённого pipeline '
    + '(если поля нет, пустая строка). ID линии, шкафа и экземпляров сохраняй между прогонами; исходные артикулы сохраняй '
    + 'дословно, модель ПЛК — без списка модулей. Различай повторные экземпляры, source — строка/лист с подтверждением '
    + 'экземпляра и слота. Неизвестная линия/шкаф — пустая строка, неизвестный слот — null, каталог без ответа — '
    + 'пустые ревизия, catalog_match и variant_id. Переноси catalog_match и variant_id только из результата MCP; '
    + 'не записывай собственных утверждений о производителе или совместимости. После уточнения обнови только затронутый '
    + 'шкаф и его карточки, без повторного чтения уже разобранных схем. ' : '';
  const doneList = pl.stages.filter((s) => s.state === 'done' && !s.skipped).map((s) => `«${s.title}»`).join(', ');
  const continueText = pl.started && next
    ? `Продолжи проект «${info.name}» по навыку plc-project — это продолжение, не новый проект. ${where}\n${route}`
      + `${resume} Сначала plc_stage_update с одной project_dir (где ты, этап next) и project.md. `
      + `${doneList ? `Готово и не переделывается: ${doneList}. ` : ''}`
      + 'Готовые файлы в _work, plc, hmi не создавай заново — дополняй и исправляй. '
      + 'Схемы уже прочитаны одним прогоном в _work/drawing: заново по листам не ходи — бери сигналы из его таблиц '
      + '(draw_project повторно ничего не читает). Что уже выяснено — в plc_findings {project_dir}: он же даёт следующие листы для уточнения и открытые вопросы; найденное записывай туда, выясненное заново не ищи. '
      + 'Спецификация в _work/spec (plc_spec_new) — начатая работа: plc_spec_new заново не вызывай и overwrite не ставь, '
      + 'дописывай этот файл с того места, где остановился (чего не хватает — plc_spec_check). '
      + `Иди по этапам и отмечай каждый (plc_stage_update): ${steps} → в конце предложи мне документацию. `
      + review + 'Среда — уже в решениях (project.md, факты pipeline): не выбирай её заново. '
      + 'Работай до конца этапа сам, не останавливайся на «сообщу результат» и не спрашивай «делать остальное?». '
      + 'Ошибку правь точечно, файл целиком не переписывай (только крайней мерой). Чего нет в материалах и в решениях — '
      + 'спроси карточкой, не додумывай.'
    : '';
  return {
    analyze: `Проанализируй проект «${info.name}» по навыку plc-project. ${where}\n`
      + 'В materials лежит готовый проект: программа ПЛК и экраны панели. Разбери, как он устроен (plc_style, plc_check, '
      + 'экраны — ebpro-cmtp), запиши стиль в style.md, что сделано неудачно — отдельным разделом, и предложи стиль в Хаб.',
    // «Продолжить: …»: проект начат — только продолжение. Прежде здесь тоже стояло «с нуля» и «сначала быстрый
    // первый прогон по схемам», и агент на каждом «Продолжить» начинал проект заново, переделывая готовые этапы.
    create: pl.started && next ? continueText : `${head} ${where}\n${route}`
      + 'В materials — всё, что есть: ТЗ, схемы, чертежи. Схемы читай один раз: draw_project {project_dir} — всё '
      + 'по всем PDF (механизмы, каналы с устройствами, модели) ляжет в _work/drawing таблицами; все виды сигналов бери '
      + 'оттуда за раз, новый проход по листам на каждый вид сигнала запрещён. Сразу за ним plc_units {project_dir}: '
      + 'шкафы объекта (контроллер и панель каждого) по этому прогону, среда, языки и связь с '
      + '«рекомендую»; сверь с ТЗ, его facts (units с choices) сразу запиши в pipeline — окно само покажет мне меню «Выбор» языка и '
      + 'связи, я выберу там, а ты читай выбор из pipeline.json и карточкой не переспрашивай. ' + review + 'Контроллеров '
      + 'больше одного — спроси меня карточкой: делать все сразу или по очереди, запиши facts units и order; тогда '
      + 'этапы программы, компиляции и экранов отмечай для каждого (unit); спецификация и программа — у каждого шкафа '
      + 'своя (plc_spec_new, plc_spec_check, plc_generate с unit), общей на два шкафа нет; id шкафов (PLC1, PLC2) не меняй. '
      + 'Уточняй по кругу через plc_findings {project_dir}: он даёт только сомнительные листы, которых ещё нет в памяти; найденное — add и checked, непонятное — ask и карточка мне, мой ответ — answer; второй раз не спрашивай и не перечитывай. '
      + `Иди по этапам и отмечай каждый (plc_stage_update): ${steps} → `
      + 'в конце предложи мне документацию. В plc, hmi и docs — только готовые файлы (.project, проект панели, .docx); '
      + 'Среда — часть решений, а не догадка: назови контроллер и панель по ТЗ (марка, серия), чем каждый открывается '
      + '(Schneider M2xx/M5xx — Machine Expert; Haiwell — Haiwell Happy; панели Weintek cMT/eMT — EasyBuilder Pro; '
      + 'ONI/Flexem — ONI Visual Studio) и разрешение панели, запиши это в project.md (раздел «Среда») и в факты '
      + 'pipeline (controller, panel, resolution) — окно возьмёт их, чтобы открывать проекты в нужной программе. '
      + `исходники ST, таблицы, скрипты и заметки — в _work. Чего нет в материалах — спроси, не додумывай. ${resume}\nСтиль, язык программы, контроллер и панель, если их нет в материалах и в моём сообщении, — спроси меня карточкой с вариантами, не додумывай.`,
    build: `Собери проект «${info.name}» по навыку plc-project. ${where}\n`
      + 'Схемы — один прогон draw_project {project_dir}, дальше только его таблицы в _work/drawing. '
      + 'По материалам в materials: выпиши в project.md все механизмы и сигналы (ничего не пропусти), напиши программу '
      + 'ПЛК на ST в _work/st, проверь (plc_check) и собери проект в plc, затем собери экраны панели в hmi с адресами из '
      + 'plc_hmi_tags; картинки — из Хранилища SYSAI, раздел «ОПО». В plc, hmi и docs — только готовые файлы, всё '
      + 'остальное — в _work. Стиль, язык программы, контроллер и панель, если их нет в материалах и в моём сообщении, — спроси меня карточкой с вариантами, не додумывай.',
    docs: `Создай техническую документацию проекта «${info.name}» по навыку project-docs. ${where}\n`
      + 'Руководство пользователя (оператора) и технический паспорт — по материалам, программе в plc и экранам в hmi; '
      + 'снимки экранов — cmtp_render. Если в materials есть пример руководства (.docx) — сделай по нему (doc_outline, '
      + 'style_from); если нет — спроси меня, по какому образцу. Готовые .docx — в docs, текст и рисунки к ним — в '
      + '_work/docs; этап docs отметь (plc_stage_update).',
    // «Компиляция»: the person compiled in the vendor's program and says how it went
    compiled: `Проект «${info.name}», навык plc-project. ${where}\nДа, окей: я скомпилировал программу ПЛК в среде — ошибок нет. `
      + 'Если я что-то правил в среде и сохранил — сначала перечитай проект из plc (plc_pous / plc_export_st) и перенеси '
      + 'правки в _work/st, чтобы следующая сборка их не потеряла. '
      + 'Отметь этап «Компиляция» готовым (plc_stage_update build done) и переходи к следующему этапу.',
    compileErrors: `Проект «${info.name}», навык plc-project. ${where}\nКомпиляция в среде не прошла — есть ошибки. `
      + 'Отметь этап «Компиляция» как problem, спроси меня текст ошибок (или прочитай их me_build, если Machine Expert на этом '
      + 'ПК есть), разбери каждую, исправь программу и собери проект заново; потом я скомпилирую ещё раз.',
    // «Скомпилировать здесь»: Machine Expert на этом ПК компилирует проект скриптом (инструмент machine-expert)
    compileHere: `Проект «${info.name}», навык plc-project. ${where}\nСкомпилируй программу ПЛК сам: me_find — есть ли `
      + 'Machine Expert на этом ПК; есть — me_build по файлу проекта из plc (src_dir: _work/st), ошибки разбери по файлу и '
      + 'строке, исправь, собери проект заново и компилируй снова до нуля ошибок; ноль — отметь этап «Компиляция» '
      + 'готовым. Machine Expert нет — скажи мне, я скомпилирую в самой программе.',
    // «Подключиться к контроллеру»: только смотреть — найти и прочитать, ничего не загружать
    connect: `Проект «${info.name}», навык plc-project. ${where}\nПодключись к контроллеру этого проекта только на `
      + 'чтение: найди его в сети (me_scan, если есть Machine Expert, иначе plc_scan), покажи, что отвечает, и прочитай '
      + 'переменные панели (plc_read по _work/hmi/tags.csv или me_online с read). Ничего не загружай, не пускай и не '
      + 'останавливай; адреса нет — спроси меня.',
    // «Загрузить в контроллер» (Machine Expert): the engineer pressed the button and said yes in the window's own
    // question — that is the explicit «загружай» me_online asks for before confirm: true. Only this download.
    upload: `Проект «${info.name}», навык plc-project. ${where}\nЗагрузи программу ПЛК в контроллер на стенде. Я, инженер, `
      + 'нажал «Загрузить в контроллер» и подтвердил загрузку в окне: это моё «загружай» для одной загрузки этого проекта. '
      + 'Порядок: me_find — есть ли Machine Expert на этом ПК (нет — скажи, я загружу из самой программы: Online → Login → '
      + 'загрузка); me_scan — найди контроллер, покажи мне имя, адрес и модель и сверь модель с контроллером проекта '
      + '(не та — ничего не загружай, спроси); me_online {file: проект из plc, download: true, confirm: true}; запускать '
      + '(start) — только если я скажу отдельно. После загрузки прочитай переменные панели (read по plc_hmi_tags) и '
      + 'запиши итог в pipeline (plc_stage_update build, note: куда загружено и когда).',
    // «Завершить»: the work is done — the documents first, then the question about the archive (the window asks it)
    finish: `Проект «${info.name}», навык plc-project. ${where}\nЯ завершаю проект: составь документацию по навыку `
      + 'project-docs — руководство пользователя и технический паспорт по образцу из materials (нет образца — спроси меня, '
      + 'по какому), снимки экранов — cmtp_render; готовые .docx — в docs, этап docs отметь (plc_stage_update docs done). '
      + 'Об архиве не спрашивай: когда документы готовы, окно само спросит меня «Архивировать?».',
    // «Архивировать»: the package for the customer, its zip in _package/
    archive: `Проект «${info.name}», навык plc-project. ${where}\nАрхивируй проект для заказчика: plc_package по папке `
      + 'проекта. Скажи мне, где лежит архив, его статус (готов к отправке или черновик) и что из PACKAGE.md я должен '
      + 'проверить руками. Черновик — назови, чего не хватает, ничего не дописывай без меня.',
    // «Компиляция экранов»: the same card after the screens — EasyBuilder Pro or ONI compiles the panel project
    hmiCompiled: `Проект «${info.name}», навык plc-project. ${where}\nДа, окей: я скомпилировал экраны панели в среде — ошибок нет. `
      + 'Запиши это (plc_stage_update hmi done, facts {hmi_compiled: "да"}) и переходи дальше: предложи мне документацию.',
    hmiCompileErrors: `Проект «${info.name}», навык plc-project. ${where}\nКомпиляция экранов в среде панели не прошла — есть ошибки. `
      + 'Отметь этап «Экраны» как problem, спроси меня текст ошибок, разбери каждую (cmtp_check / oni_check, теги — '
      + 'plc_tag_check), исправь экраны и собери заново; потом я скомпилирую ещё раз.',
    decide: {
      scope: ask('объём проекта', 'полностью / только ПЛК / только экраны'),
      controller: ask('контроллер (марка и серия)', 'по ТЗ; не нашёл — спроси'),
      panel: ask('панель оператора (марка, серия, разрешение)', 'по ТЗ; формат экранов — plc_formats {kind: "hmi"} с лого x-icons'),
      link: ask('связь панели и контроллера', 'plc_link по моделям: OPC UA или Modbus TCP/RTU'),
      language: ask('язык программы ПЛК', 'если в pipeline у контроллера есть choices — не спрашивай, а скажи, что выбор в меню «Выбор» окна; иначе варианты с лого x-icons, только те, что умеет среда контроллера (plc_formats {kind: "plc"}); '
        + 'Machine Expert: генератор пишет ST, LD для него пока не генерируется — так и скажи; Haiwell: только LD, hawell_export пишет проект .gpc'),
      style: ask('стиль проекта', 'навыки style-… в Хабе: hub_search; нет — предложи разобрать готовый проект'),
    },
    // «Компиляция» шкафа: карточка у каждого шкафа своя, и ответ называет шкаф, его папку программы и файл проекта.
    // Общее «скомпилировалось» при двух шкафах не годится: plc_stage_update без unit его отклонит (04.12).
    units: Object.fromEntries((pl.units || []).map((u) => [u.id, unitCompile(info.name, where, u)])),
    stage: (stage, unit = '') => {
      const s = pl.stages.find((x) => x.stage === stage);
      if (!s) return '';
      const u = unit && (pl.units || []).find((x) => x.id === unit);
      const of = u ? (s.units || []).find((x) => x.unit === u.id) || {} : s;
      const who = u ? ` для ${u.title_short} (${[u.title, u.controller, u.program_title].filter(Boolean).join(', ')}; `
        + `отмечай plc_stage_update с unit: «${u.id}»)` : '';
      const goal = u && (u.language === 'ld' || u.program === 'haiwell_happy') ? s.goal.replace(/\bST\b/g, 'LD') : s.goal;
      return `Проект «${info.name}», навык plc-project. ${where}\nЗаймись этапом «${s.title}»${who} (${goal.toLowerCase()})`
        + `${of.note ? `. Сейчас о нём записано: ${of.note}` : ''}. Предыдущие этапы и решения — в pipeline.json и project.md.`;
    },
  };
}

module.exports = { Projects, ProjectsError, prompts, pipeline, menuOf, PROGRAM_LANGUAGES, PROGRAM_RECOMMEND, PANEL_PROGRAMS, groupOf, cleanName, storageFiles, isResult, isService, workPlace, guessRole, PARTS, STAGES, RESULTS, SERVICE, WORK,
  ROLES, SOURCES, DIALOGS, SCOPES, SKIP, UNIT_STAGES, ORDERS };
