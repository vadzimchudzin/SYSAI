// «Что выбрано»: the decisions of a project as one tree — the scope, under it the controller (its program, the
// language of the program, the style), the panel (its program and the pictures of the screens), the link, the
// compilation and the documents. Every value comes from pipeline.json (what the agent wrote down) or from the
// environment the window worked out of it (apps.environment): the tree never makes a value up. A decision not written
// down yet is «не выбран» and names the question to ask (`ask` — a key of prompts.decide). Pure: the tests import it.

const STATE = { todo: 'не начата', work: 'идёт', done: 'готова', problem: 'нужен инженер' };
const DOCS = { todo: 'не начаты', work: 'идут', done: 'готовы', problem: 'нужен инженер' };

// The project pane polls pipeline.json. Include every pipeline field that can change a visible decision tile,
// the step in hand, or its status, so new choices are not lost behind an unchanged stage summary.
export function pipelineViewStamp(pl) {
  pl = pl || {};
  return JSON.stringify({ stages: pl.stages, steps: pl.steps, facts: pl.facts, scope: pl.scope, order: pl.order,
    units: pl.units, menus: pl.menus, next: pl.next, next_unit: pl.next_unit, model: pl.model });
}
const SCOPE_WHY = {
  full: 'ПЛК → компиляция → экраны → документы',
  plc: 'программа контроллера и компиляция, экранов нет',
  hmi: 'экраны по готовой программе ПЛК',
};

function row(key, label, value, why = '', ask = '', children = []) {
  const missing = !value;
  return { key, label, value: missing ? (ask ? 'не выбран' : '') : String(value), missing, why, ask: missing ? ask : '', children };
}

// pl — pipeline as the window has it (stages with `skipped`, facts with *_title, scope); env — apps.environment;
// pictures — paths of the picture libraries the person named among the materials.
// the level of the model for the next stage and why (plc_stage_update wrote it): [] — nothing chosen yet
function modelRows(pl) {
  const m = pl && pl.model;
  if (!m) return [];
  return [row('model', 'Модель', m.tier ? `sysai/${m.tier}${m.pinned ? ' · закреплена' : ''}` : 'не меняется', m.reason)];
}

export function decisions(pl, env = {}, pictures = []) {
  const facts = (pl && pl.facts) || {};
  const stages = (pl && pl.stages) || [];
  const stage = (key) => stages.find((s) => s.stage === key) || { state: 'todo', skipped: false };
  const scope = (pl && pl.scope) || 'full';
  const plc = env.plc || {};
  const hmi = env.hmi || {};
  const withPlc = !stage('plc').skipped;
  const withHmi = !stage('hmi').skipped;

  // the controller: its program follows from the brand; the language — from what the program accepts and what the
  // generator writes; the style — from a project of the past taken apart
  const program = facts.controller && plc.program
    ? row('plc_program', 'Программа', plc.program, [plc.vendor, plc.serves].filter(Boolean).join(': '))
    : row('plc_program', 'Программа', '', 'определится по марке контроллера');
  const only = plc.languages && plc.languages.length === 1 && plc.writes && plc.writes.length === 1 ? plc.writes[0] : '';
  const language = row('language', 'Язык', facts.language_title || (only ? only.toUpperCase() : ''),
    plc.languageNote || '', 'language');
  const one = ((pl && pl.menus) || [])[0];
  const chosenStyle = one && (one.style || []).find((o) => o.chosen);
  const style = row('style', 'Стиль', chosenStyle ? chosenStyle.value : facts.style,
    facts.style ? 'программа пишется в этом стиле' : '', 'style');
  const controller = row('controller', 'Контроллер', facts.controller, plc.serves && facts.controller ? plc.serves : '', 'controller',
    withPlc ? [program, language, style] : [program]);

  // the panel: its program follows from the brand — unless the engineer picked another one in «Выбор» (then the row
  // names the pick, not the brand of the model in the materials); the screens are drawn from the indexed picture pack
  const pickedEnv = one && (one.panel || []).find((o) => o.chosen && o.picked);
  const screens = pickedEnv ? row('hmi_program', 'Экраны', pickedEnv.title, 'среда панели выбрана в «Выборе»')
    : facts.panel && hmi.program
    ? row('hmi_program', 'Экраны', hmi.program, [hmi.vendor, hmi.serves].filter(Boolean).join(': '))
    : row('hmi_program', 'Экраны', '', 'определится по марке панели');
  const pics = row('pictures', 'Картинки', pictures.length ? pictures.join(', ') : 'Хранилище SYSAI · «ОПО»',
    'картинки механизмов по состояниям — из проиндексированного пака');
  const panelValue = facts.panel ? [facts.panel, facts.resolution].filter(Boolean).join(' · ') : '';
  const panel = row('panel', 'Панель', panelValue, hmi.serves && facts.panel ? hmi.serves : '', 'panel', withHmi ? [screens, pics] : []);

  const link = row('link', 'Связь', facts.link_title, env.linkWhy || 'по моделям контроллера и панели', 'link');
  // several controllers (two lines, two cabinets): a row per controller with its program, language, panel and link —
  // what the agent wrote down in facts.units; what is not written stays «не выбран»
  const units = (pl && pl.units) || [];
  if (units.length > 1) {
    const unitRows = units.map((u) => row(`unit_${u.id}`, u.title_short || u.id,
      [u.title, u.controller].filter(Boolean).join(' · '), '', 'controller', [
        row(`unit_${u.id}_program`, 'Программа', u.program_title, u.program_title ? '' : 'определится по марке контроллера'),
        row(`unit_${u.id}_language`, 'Язык', u.language_title, u.program === 'haiwell_happy' ? 'Haiwell Happy — только LD' : '', 'language'),
        row(`unit_${u.id}_panel`, 'Панель', u.panel, '', withHmi ? 'panel' : ''),
        ...(u.panel_program_title ? [row(`unit_${u.id}_panel_program`, 'Среда панели', u.panel_program_title, 'выбрана в «Выборе»')] : []),
        row(`unit_${u.id}_link`, 'Связь', u.link_title, '', 'link'),
        ...(((u.menu && u.menu.style) || []).length || u.style ? [row(`unit_${u.id}_style`, 'Стиль',
          u.style || '', 'программа пишется в этом стиле', 'style')] : []),
      ]));
    const order = pl.order === 'sequential' ? 'по очереди: ПЛК 1, потом ПЛК 2…' : 'все сразу, этап за этапом';
    const children = [row('units', 'Контроллеры', `${units.length}`, order, '', unitRows)];
    if (withPlc && !stage('build').skipped) {
      children.push(row('build', 'Компиляция', STATE[stage('build').state], 'для каждого контроллера в его среде'));
    }
    children.push(row('docs', 'Документы', DOCS[stage('docs').state], 'руководство и паспорт со снимками экранов'), ...modelRows(pl));
    return row('scope', 'Объём', facts.scope_title, SCOPE_WHY[scope] || '', 'scope', children);
  }
  const children = [controller, panel, link];
  if (withPlc && !stage('build').skipped) {
    children.push(row('build', 'Компиляция', STATE[stage('build').state], plc.program ? `в ${plc.program}` : 'в среде контроллера'));
  }
  children.push(row('docs', 'Документы', DOCS[stage('docs').state], 'руководство и паспорт со снимками экранов'), ...modelRows(pl));
  return row('scope', 'Объём', facts.scope_title, SCOPE_WHY[scope] || '', 'scope', children);
}

// The card of the stage «Компиляция»: shown while it is the stage in hand (next, in work or waiting for the engineer)
// and the scope has it. -> null | {state, program, open: {id, title, file} | null}
export function compileCard(pl, env = {}) {
  const stages = (pl && pl.stages) || [];
  const build = stages.find((s) => s.stage === 'build');
  if (!build || build.skipped || build.state === 'done') return null;
  if (!(build.state === 'work' || build.state === 'problem' || (pl && pl.next === 'build'))) return null;
  const plc = env.plc || {};
  return {
    state: build.state,
    program: plc.program || 'среда контроллера',
    open: plc.ready && plc.id ? { id: plc.id, title: plc.program, file: plc.file } : null,
  };
}

// «Компиляция» по шкафам: у двух и более шкафов — карточка на каждый, со своей средой (лого Machine Expert или
// Haiwell Happy) и своим файлом (env.units — apps.unitsEnvironment). Карточка шкафа видна, пока его «Компиляция»
// не готова и до неё дошло: она в работе или с ошибками, программа шкафа готова, или следующий шаг — его сборка.
// Один шкаф — прежняя одна карточка без unit. -> [{unit, title, name, state, program, id, open}]
export function compileCards(pl, env = {}) {
  const stages = (pl && pl.stages) || [];
  const build = stages.find((s) => s.stage === 'build');
  const units = (pl && pl.units) || [];
  if (units.length < 2) {
    const one = compileCard(pl, env);
    if (!one) return [];
    const plc = env.plc || {};
    return [{ unit: '', title: '', name: '', id: plc.id || '', ...one }];
  }
  if (!build || build.skipped) return [];
  const plcStage = stages.find((s) => s.stage === 'plc');
  const seen = Array.isArray(env.units) ? env.units : [];
  const out = [];
  for (const u of units) {
    const row = (build.units || []).find((x) => x.unit === u.id) || { state: 'todo' };
    if (row.state === 'done') continue;
    const prog = plcStage && !plcStage.skipped ? ((plcStage.units || []).find((x) => x.unit === u.id) || {}).state : 'done';
    const reached = row.state === 'work' || row.state === 'problem' || prog === 'done'
      || (pl.next === 'build' && pl.next_unit === u.id);
    if (!reached) continue;
    const e = seen.find((x) => x.unit === u.id) || {};
    const id = e.id || (u.program === 'haiwell_happy' ? 'hawell' : u.program === 'machine_expert' ? 'me' : '');
    const program = e.program || (id === 'hawell' ? 'Haiwell Happy' : id === 'me' ? 'EcoStruxure Machine Expert' : u.program_title || 'среда контроллера');
    out.push({ unit: u.id, title: u.title_short || u.id, name: [u.title, u.controller].filter(Boolean).join(' · '),
      state: row.state, program, id, open: e.ready && e.file && id ? { id, title: program, file: e.file } : null });
  }
  return out;
}

// «Работа до документов сделана»: у объёма «только ПЛК» это компиляция, у полного и «только экраны» — экраны.
// Считаем по последнему не пропущенному объёмом этапу до документов: так «только ПЛК» предлагает документы после
// сборки, а не ждёт экранов, которых в этом объёме нет.
export function workBeforeDocs(pl) {
  const stages = (pl && pl.stages) || [];
  const made = stages.filter((s) => s.stage !== 'docs' && !s.skipped);
  return made.length > 0 && made[made.length - 1].state === 'done';
}

// «Загрузить в контроллер»: after the compilation is done (stage build — done) and the scope has it. Machine Expert
// loads through the agent (me_online download, after the engineer's yes in the window); Haiwell Happy has no script
// to load with — the card says to load from the program itself. -> null | {can, program, why, open}
export function uploadCard(pl, env = {}) {
  const stages = (pl && pl.stages) || [];
  const build = stages.find((s) => s.stage === 'build');
  if (!build || build.skipped || build.state !== 'done') return null;
  const plc = env.plc || {};
  const units = (pl && pl.units) || [];
  const programs = units.length ? units.map((u) => u.program).filter(Boolean)
    : (pl && pl.facts && Array.isArray(pl.facts.units) ? pl.facts.units.map((u) => u.program).filter(Boolean) : []);
  const me = plc.id === 'me' || programs.includes('machine_expert');
  const hh = plc.id === 'hawell' || programs.includes('haiwell_happy');
  const open = plc.ready && plc.id ? { id: plc.id, title: plc.program, file: plc.file } : null;
  if (me) {
    return { can: true, program: 'Machine Expert', open,
      why: hh ? 'Machine Expert — через агента; Haiwell — из самой Haiwell Happy' : 'агент найдёт контроллер и загрузит после вашего «да»' };
  }
  return { can: false, program: plc.program || (hh ? 'Haiwell Happy' : 'среда контроллера'), open,
    why: hh ? 'Haiwell Happy: окно и агент пока не загружают — откройте проект в Happy и загрузите оттуда'
      : 'загрузите из среды контроллера' };
}

// «Завершить»: the work before the documents is done. Then the documents («Составить документацию»), then the
// question «Архивировать?», then the archive. -> null | {step: 'finish' | 'archive' | 'archived'}
export function finishCard(pl, packages = []) {
  if (!workBeforeDocs(pl)) return null;
  const docs = ((pl && pl.stages) || []).find((s) => s.stage === 'docs');
  if (!docs || docs.state !== 'done') return { step: 'finish', docs: docs ? docs.state : 'todo' };
  return packages.length ? { step: 'archived', file: packages[packages.length - 1] } : { step: 'archive' };
}
