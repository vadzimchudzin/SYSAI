// «Проекты» in the working pane: a folder per project on this computer. Into a project the engineer drops everything
// there is (the terms of reference, drawings, documentation, finished projects of the PLC and of the panel) and
// presses «Создать проект»: the agent goes through the stages — materials, decisions (controller, panel, link), the
// PLC program on ST, the build in Machine Expert, the panel screens — and marks each one; the strip of stages over
// the project shows where the work is. When the screens are done the window offers the documentation. A finished
// project of the past is turned into a style with «Разобрать пример». The agent works by the skills plc-project and
// project-docs.
import { choiceText } from './autotext.mjs';
import { h, icon, clear, size, when, basename, kindIcon } from './dom.js';
import { openMenu, toast } from './ui.js';
import { choiceTile, intakePanel } from './plc-intake-view.js';
import { decisions, compileCards, workBeforeDocs, hmiHandoffAllowed, uploadCards, finishCard, pipelineViewStamp, compiledAnswer, stageSaid } from './decisions.mjs';

const api = window.sysai;
const STATE_TEXT = { todo: 'не начат', work: 'идёт', done: 'готов', problem: 'нужен инженер' };
// the scope of a new project: the same keys as SCOPES of lib/projects.js and plcstage.py
const SCOPES = [
  ['full', 'Проект полностью', 'ПЛК → компиляция → экраны → документы'],
  ['plc', 'Только ПЛК', 'программа и компиляция'],
  ['hmi', 'Только экраны', 'по готовой программе ПЛК'],
];
const GROUPS = [['plc', 'Программа ПЛК', 'code'], ['hmi', 'Экраны панели', 'canvas'], ['scheme', 'Схемы', 'pdf'],
  ['doc', 'Документы', 'doc'], ['image', 'Картинки', 'image'], ['other', 'Прочее', 'file']];

function message(title, text) {
  return h('div', { class: 'ex-msg' }, h('b', { text: title }), text ? h('span', { text }) : null);
}

// what the chip above the message box says for each button of a project (the instruction itself goes to the agent)
const ASK_LABEL = { create: 'создать с нуля', analyze: 'разобрать готовый проект', build: 'собрать проект', docs: 'документация',
  compiled: 'скомпилировано без ошибок', compileErrors: 'ошибки компиляции', upload: 'загрузить в контроллер',
  finish: 'завершить: составить документацию', archive: 'архивировать проект' };

// картинки «Выбора»: контроллер по его модели, среда — по её логотипу, под вариантом — что он значит
const PROGRAM_IMG = { machine_expert: 'me', haiwell_happy: 'hawell' };
const PICK_NOTE = { st: 'структурный текст', ld: 'релейные схемы', opcua: 'теги по именам',
  modbus_tcp: 'Ethernet, регистры', modbus_rtu: 'RS-485, регистры', easybuilder: 'панели Weintek', oni: 'панели ONI' };
export function plcPicture(m) {
  const c = String((m && m.controller) || '');
  if (/^TM2[45]\d|^M2[45]\d/i.test(c)) return 'plc-m241';
  if ((m && m.program) === 'haiwell_happy' || /^(T|C|H)\d{2}S/i.test(c) || /haiwell/i.test(c)) return 'plc-haiwell';
  return 'plc';
}

function unitHeader(m, showProgram = true) {
  return h('div', { class: 'pj-unit-hd' }, h('img', { class: 'pj-plc', src: `img/pick/${plcPicture(m)}.svg`, alt: '' }),
    h('div', { class: 'pj-unit-tx' }, h('span', { class: 'k', text: m.title || m.cabinet || m.id }),
      h('b', { text: m.controller || 'Контроллер не подтверждён' }), m.place ? h('span', { class: 'sub', text: m.place }) : null,
      showProgram && m.program_title ? h('span', { class: 'pj-prog' }, PROGRAM_IMG[m.program] ? h('img', { src: `img/format-${PROGRAM_IMG[m.program]}.svg`, alt: '' }) : null,
        h('span', { text: m.program_title })) : null));
}

// Lookup provenance is informative only; this view never approves hardware or substitutions.
export function equipmentCards(groups) {
  if (!groups?.length) return h('div', { hidden: true });
  const lookup = { exact: 'точное совпадение', alias: 'алиас', unknown: 'артикул не найден', ambiguous: 'неоднозначный артикул' };
  const statuses = { needs_evidence: 'не хватает свидетельств', incompatible: 'проверка заблокирована', compatible: 'положительный результат снимка' };
  const reasons = (checks) => (checks || []).filter((c) => c.status !== 'pass').map((c) =>
    h('div', { class: 'sub', text: `${c.check} (${c.status}): ${c.reason}${c.claim_ids.length ? ` · ${c.claim_ids.join(', ')}` : ''}` }));
  const row = (r, module) => h('div', { class: 'pj-menu-unit' },
    h('b', { text: `${module ? 'Модуль' : 'Контроллер'}: ${r.model || 'артикул неизвестен'}` }),
    h('div', { class: 'sub', text: `${r.instance_id}${module ? ` · слот: ${r.slot ?? 'не подтверждён'}` : ''}` }),
    h('div', { class: 'sub', text: `По снимку: ${lookup[r.catalog_match] || 'проверка не выполнена'}${r.variant_id ? ` · ${r.variant_id}` : ''}` }),
    h('div', { class: 'sub', text: `Источник: ${r.source || 'не указан'} · Совместимость требует инженерной проверки` }),
    r.snapshot_status ? h('div', { class: 'sub', text: `Проверка по снимку: ${statuses[r.snapshot_status]}` }) : null,
    ...reasons(r.checks));
  return h('section', { class: 'pj-menu' },
    h('div', { class: 'pj-tree-hd' }, h('span', { text: 'Оборудование ПЛК' })),
    ...groups.map((g) => h('div', { class: 'pj-menu-unit' },
      h('b', { text: `${g.unit_id} · шкаф: ${g.cabinet || g.cabinet_id || 'не подтверждён'} · линия: ${g.line_id || 'не подтверждена'}` }),
      g.cabinet && g.cabinet_id ? h('div', { class: 'sub', text: `ID шкафа: ${g.cabinet_id}` }) : null,
      h('div', { class: 'sub', text: g.catalog_revision ? `Снимок каталога: ${g.catalog_revision} · актуальность не проверена` : 'Нет результата проверки по каталогу' }),
      g.claim_bundle_revision ? h('div', { class: 'sub', text: `Снимок свидетельств: ${g.claim_bundle_revision}` }) : null,
      g.snapshot_status ? h('div', { class: 'sub', text: `Проверка шкафа по снимку: ${statuses[g.snapshot_status]}` }) : null,
      ...reasons(g.physical_checks), row(g.controller, false), ...g.modules.map((r) => row(r, true)))));
}

export class ProjectsView {
  constructor(hooks = {}) {
    // open(path), ask(text, {name, path}) — put a request for the agent into the message box of a conversation
    // opened in the folder of the project
    this.hooks = hooks;
    this.el = h('div', { class: 'pane-section projects' });
    this.name = localStorage.getItem('sysai.project') || '';
    this.started = false;
    this.seq = 0;
    this.stamp = '';
    this.intakeBusy = new Set();
    this.intakeErrors = new Map();
    // the agent marks stages and writes files while the person looks: the open project follows it
    setInterval(() => this._watch(), 4000);
  }

  async _watch() {
    if (!this.name || !this.el.isConnected || document.hidden || this.el.querySelector('.pj-new')) return;
    const seq = this.seq;
    const info = await api.projects.info(this.name).catch(() => null);
    if (info && seq === this.seq && this._stamp(info) !== this.stamp) {
      const hadChoices = Boolean(this.info && this.info.pipeline && this.info.pipeline.menus && this.info.pipeline.menus.length);
      const hasChoices = Boolean(info.pipeline && info.pipeline.menus && info.pipeline.menus.length);
      this.open(this.name, true, !hadChoices && hasChoices);
    }
  }

  _stamp(info) {
    const files = [...info.materials, ...info.plc, ...info.hmi, ...info.docs].map((f) => `${f.rel}:${f.size}:${f.mtime}`);
    return JSON.stringify([pipelineViewStamp(info.pipeline), info.intake && [info.intake.status, info.intake.snapshot, info.intake.error], files, info.work.files, info.work.size,
      (info.sources || []).map((x) => [x.path, x.role]), (info.dialogs || []).map((d) => [d.id, d.messages]),
      (info.package || []).map((f) => `${f.rel}:${f.size}:${f.mtime}`)]);
  }

  start() {
    if (this.started) return;
    this.started = true;
    if (this.name) this.open(this.name);
    else this.list();
  }

  refresh() {
    if (this.name) this.open(this.name);
    else this.list();
  }

  // --- the list of projects
  async list() {
    const seq = ++this.seq;
    this.name = '';
    localStorage.removeItem('sysai.project');
    let data = null;
    let error = '';
    try {
      data = await api.projects.list();
    } catch (err) {
      error = err.message || String(err);
    }
    if (seq !== this.seq) return;
    const bar = h('div', { class: 'ex-bar' }, h('div', { class: 'pj-title' }, h('b', { text: 'Проекты' }),
      data ? h('span', { text: data.root, title: 'Папка проектов на этом компьютере' }) : null),
    data ? h('button', { class: 'icon-btn sm', title: 'Открыть папку проектов', onclick: () => api.shell.open(data.root).catch(() => toast('Папки проектов ещё нет: создайте первый проект', 'info')) }, icon('folderOpen', 'sm')) : null,
    h('button', { class: 'icon-btn sm', title: 'Обновить', onclick: () => this.list() }, icon('refresh', 'sm')),
    h('button', { class: 'btn sm primary', onclick: () => this.create() }, icon('plus', 'sm'), h('span', { text: 'Новый проект' })));
    const list = h('div', { class: 'ex-list' });
    clear(this.el).append(bar, list);
    if (error) {
      list.append(message('Проекты не открылись', error));
      return;
    }
    if (!data.projects.length) {
      list.append(h('div', { class: 'pv-empty pj-empty' }, h('div', { class: 'big' }, icon('folder', 'xl')), h('b', { text: 'Проектов пока нет' }),
        h('div', { text: 'Проект — папка, куда складывают всё по объекту: ТЗ, схемы, чертежи. По ней агент создаёт проект '
          + 'с нуля: программу ПЛК на ST, проект Machine Expert, экраны панели и документацию.' }),
        h('button', { class: 'btn primary', onclick: () => this.create() }, icon('plus', 'sm'), h('span', { text: 'Новый проект' }))));
      return;
    }
    for (const p of data.projects) {
      const tags = [p.style ? 'стиль' : '', p.plc ? 'ПЛК' : '', p.hmi ? 'экраны' : '', p.docs ? 'документы' : ''].filter(Boolean);
      list.append(h('button', { class: 'ex-row dir', title: p.path, onclick: () => this.open(p.name) },
        icon('folder', 'kind'), h('span', { class: 'nm', text: p.name }),
        h('span', { class: 'pj-dots', title: 'Этапы проекта' }, ...(p.stages || []).map((st) => h('i', { class: st }))),
        ...tags.map((t) => h('span', { class: 'tag', text: t })),
        h('span', { class: 'meta', text: `${p.materials} ф. · ${when(p.updated, { short: true })}` })));
    }
  }

  create() {
    const input = h('input', { type: 'text', placeholder: 'Название проекта, например «ЕФБШ-621 Достоево»', maxlength: '80', spellcheck: 'false' });
    // what to make: the whole project, only the PLC program or only the screens — chosen before the folder is made
    let scope = 'full';
    const scopes = h('div', { class: 'pj-scope', role: 'radiogroup', 'aria-label': 'Что делаем' }, ...SCOPES.map(([key, label, sub]) => {
      const b = h('button', { class: `pj-scope-b${key === scope ? ' on' : ''}`, type: 'button', role: 'radio', 'aria-checked': String(key === scope),
        onclick: () => {
          scope = key;
          for (const x of scopes.children) {
            const on = x === b;
            x.classList.toggle('on', on);
            x.setAttribute('aria-checked', String(on));
          }
          input.focus();
        } }, h('b', { text: label }), h('span', { text: sub }));
      return b;
    }));
    const go = async () => {
      const name = input.value.trim();
      if (!name) return;
      try {
        const info = await api.projects.create(name, scope);
        this.open(info.name);
      } catch (err) {
        toast(err.message, 'err');
      }
    };
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') go();
      else if (e.key === 'Escape') this.list();
    });
    const form = h('div', { class: 'pj-new' }, h('div', { class: 'pj-new-row' }, h('label', { class: 'field' }, icon('folder', 'sm'), input),
      h('button', { class: 'btn sm primary', onclick: go }, h('span', { text: 'Создать' })),
      h('button', { class: 'btn sm', onclick: () => this.list() }, h('span', { text: 'Отмена' }))), scopes);
    const list = this.el.querySelector('.ex-list');
    if (!list) return;
    const old = list.querySelector('.pj-new');
    if (old) old.remove();
    const empty = list.querySelector('.pj-empty');
    if (empty) empty.remove();
    list.prepend(form);
    input.focus();
  }

  // --- one project
  async open(name, quiet = false, revealChoices = false) {
    const seq = ++this.seq;
    let info = null;
    try {
      info = await api.projects.info(name);
    } catch (err) {
      if (seq !== this.seq) return;
      if (!quiet) toast(err.message, 'err');
      this.list();
      return;
    }
    if (seq !== this.seq) return;
    const scroll = quiet ? this.el.scrollTop : 0;
    this.name = info.name;
    this.info = info;
    this.stamp = this._stamp(info);
    localStorage.setItem('sysai.project', info.name);
    const bar = h('div', { class: 'ex-bar' },
      h('button', { class: 'icon-btn sm', title: 'К списку проектов', onclick: () => this.list() }, icon('chevL', 'sm')),
      h('div', { class: 'pj-title' }, h('b', { text: info.name }), h('span', { text: info.path, title: info.path })),
      h('button', { class: 'icon-btn sm', title: 'Добавить файлы в материалы', onclick: () => this.pick() }, icon('upload', 'sm')),
      h('button', { class: 'icon-btn sm', title: 'Добавить из Хранилища SYSAI: откроется Хранилище, у файла или папки нажмите «В материалы проекта»',
        onclick: () => this.hooks.storage && this.hooks.storage({ name: info.name }) }, icon('archive', 'sm')),
      h('button', { class: 'icon-btn sm', title: 'Открыть папку проекта', onclick: () => api.shell.open(info.path).catch((e) => toast(e.message, 'err')) }, icon('folderOpen', 'sm')),
      h('button', { class: 'icon-btn sm', title: 'Обновить', onclick: () => this.open(info.name) }, icon('refresh', 'sm')),
      h('button', { class: 'icon-btn sm danger', title: 'Удалить проект…', onclick: () => this.remove() }, icon('trash', 'sm')));
    const list = h('div', { class: 'ex-list' });
    const intake = info.intake;
    clear(this.el).append(bar);
    if (intake) {
      const error = this.intakeErrors.get(info.name);
      if (error) this.el.append(h('div', { class: 'ex-msg', role: 'alert', text: error }));
      this.el.append(intakePanel(intake, {
        hasMaterials: !!info.materials.length, busy: this.intakeBusy.has(info.name), header: (u) => unitHeader(u, false),
        picture: (language) => `img/pick/lang-${language}.svg`,
        start: () => this._runIntake(info), choose: (unit, answers, summary) => this._runIntake(info, unit, answers, summary),
      }));
    } else {
      const plan = api.apps.plan(info.path, info.pipeline.facts || {}).catch((err) => {
        toast(`Не удалось определить программы: ${err.message}`, 'err');
        return { error: err.message || String(err) };
      });
      this.el.append(this._pipeline(info), this._menu(info), equipmentCards(info.pipeline?.equipmentCards),
        this._decisions(info, plan), this._compile(info, plan), this._upload(info), this._where(info, plan), this._openers(info), this._actions(info));
    }
    this.el.append(list);
    this._drop(list);
    if (!info.materials.length) {
      list.append(message('Материалов пока нет', 'Перетащите сюда всё, что есть по объекту: ТЗ, схемы, чертежи, таблицы '
        + `сигналов, пример руководства — файлы и целые папки. Они скопируются в проект. Потом нажмите «${intake ? 'Начать' : 'Создать проект'}».`));
    }
    // the results first: what the engineer takes to the site — the Machine Expert project, the panel project, the
    // documents; what else lies among them is offered to be moved to _work; the drafts are one folded line
    const made = [['Память проекта', info.memory, 'fileText'], ['Стиль', info.style, 'fileText']].filter((x) => x[1]);
    if (info.results.length || info.extra.length) {
      list.append(h('div', { class: 'pj-group', text: info.results.length ? `Результат · ${info.results.length}` : 'Результат' }));
      for (const f of info.results) list.append(this._row(f));
      if (!info.results.length) list.append(h('div', { class: 'pj-hint', text: 'Готовых файлов пока нет: проект Machine Expert появится в plc, проект панели — в hmi, документы — в docs.' }));
      if (info.extra.length) {
        const where = [...new Set(info.extra.map((f) => f.rel.split('/')[0]))].join(', ');
        list.append(h('div', { class: 'pj-extra' }, icon('alert', 'sm'),
          h('span', { text: `Лишнее в ${where}: ${info.extra.length} — черновики среди результатов`, title: info.extra.slice(0, 40).map((f) => f.rel).join('\n') }),
          h('button', { class: 'btn sm', title: 'Перенести (не удалить) эти файлы в _work — там же по папкам', onclick: () => this.tidy() },
            h('span', { text: 'Убрать в _work' }))));
      }
    }
    if (made.length || info.work.files) {
      list.append(h('div', { class: 'pj-group', text: 'Рабочее' }));
      for (const [label, p, ico] of made) {
        list.append(h('button', { class: 'ex-row', title: p, onclick: () => this.hooks.open(p) }, icon(ico, 'kind'),
          h('span', { class: 'nm', text: `${label} — ${basename(p)}` })));
      }
      if (info.work.files) {
        list.append(h('button', { class: 'ex-row dir', title: `${info.work.path}\nЧерновики агента: исходники ST, шаблоны, таблицы, заметки. Нажмите — открыть папку.`,
          onclick: () => api.shell.open(info.work.path).catch((e) => toast(e.message, 'err')) }, icon('folder', 'kind'),
        h('span', { class: 'nm', text: '_work — черновики' }), h('span', { class: 'meta', text: `${info.work.files} ф. · ${size(info.work.size)}` })));
      }
    }
    // the conversations about this project, kept with it (.sysai/dialogs.json)
    if ((info.dialogs || []).length) {
      list.append(h('div', { class: 'pj-group', text: `Разговоры · ${info.dialogs.length}` }));
      // чат проекта — первым и зелёным: в нём идёт вся работа, туда пишут «Продолжить» и этапы
      const rows = [...info.dialogs.filter((d) => d.main), ...info.dialogs.filter((d) => !d.main)];
      for (const d of rows.slice(0, 8)) {
        list.append(h('button', { class: `ex-row${d.main ? ' pj-chat' : ''}`, title: `${d.main ? 'Чат проекта — сюда идут «Продолжить», этапы и документация\n' : ''}${d.title || 'Без названия'}\nНачат ${String(d.started || '').slice(0, 16).replace('T', ' ')} UTC · сообщений: ${d.messages || 0}`,
          onclick: () => this.hooks.dialog && this.hooks.dialog(d.id) }, icon('chat', 'kind'),
        h('span', { class: 'nm', text: d.main ? `Чат проекта · ${d.title || 'Без названия'}` : d.title || 'Без названия' }),
        h('span', { class: 'meta', text: when(Date.parse(d.updated), { short: true }) })));
      }
    }
    for (const [key, label] of GROUPS) {
      const files = info.materials.filter((f) => f.group === key);
      if (!files.length) continue;
      list.append(h('div', { class: 'pj-group', text: `${label} · ${files.length}` }));
      for (const f of files) list.append(this._row(f, 'materials/', this._source(info, f)));
    }
    if (info.truncated) list.append(message('Файлов очень много', 'Показаны первые 3000.'));
    if (revealChoices) this.el.scrollTop = 0;
    else if (scroll) this.el.scrollTop = scroll;
  }

  // «Открыть в программе»: кнопка на каждый формат, который уже есть в проекте. Нажатие открывает среду вендора на
  // этом компьютере и кладёт в неё наш результат — файл проекта (ONI, EasyBuilder, Machine Expert, Haiwell .gpc), а у формата
  // без файла — программу в буфер обмена. Нет ни одного результата — строки нет вовсе, чтобы не занимать место.
  // «Где и что будет»: контроллер → программа, панель → программа и разрешение — до начала работы, а не после
  // первого нажатия. Строки берутся из фактов проекта (pipeline.json) и из файлов, которые в нём есть.
  _where(info, planned) {
    const box = h('div', { class: 'pj-where', hidden: true });
    planned.then((plan) => {
      if (!plan) return;
      if (plan.error) {   // the main process could not say what opens where: say why, do not stay silent
        box.append(h('div', { class: 'pj-where-row' }, icon('alert', 'sm'),
          h('span', { class: 'what', text: `Программы не определить: ${plan.error}` }),
          h('button', { class: 'btn sm', text: 'Повторить', onclick: () => this.open(info.name) })));
        box.hidden = false;
        return;
      }
      const env = (plan && plan.environment) || {};
      const openers = (plan && plan.openers) || [];
      const row = (side) => h('div', { class: 'pj-where-row' },
        h('span', { class: 'w', text: side.what === 'ПЛК' ? 'ПЛК' : 'Экраны' }),
        h('span', { class: 'what', text: side.fact || 'не выбран' }),
        h('span', { class: 'arr', text: '→' }),
        side.ready
          ? h('button', { class: 'prog', title: `${side.vendor}: ${side.serves}\n${side.file}\nНажмите — открыть в программе`,
            onclick: () => this.openIn(side.open || { id: side.id, title: side.program, file: side.file }, info.name) },
          h('img', { src: `img/format-${side.id}.svg`, alt: '' }),
          h('span', { text: side.program }))
          : h('span', { class: 'prog none', text: 'программы пока нет' }),
        side.what === 'Экраны' && env.resolution ? h('span', { class: 'tail', text: env.resolution }) : null);
      const units = (info.pipeline && info.pipeline.units) || [];
      if (units.length > 1) {
        // several controllers: a line per controller — its program, its panel, its link (facts.units of pipeline.json)
        for (const u of units) {
          box.append(h('div', { class: 'pj-where-row' },
            h('span', { class: 'w', text: u.title_short }),
            h('span', { class: 'what', title: u.title || '', text: [u.controller || 'не выбран', u.panel].filter(Boolean).join(' · ') }),
            h('span', { class: 'arr', text: '→' }),
            h('span', { class: `prog${u.program_title ? '' : ' none'}`, text: u.program_title || 'программа не определена' }),
            u.link_title ? h('span', { class: 'tail', text: u.link_title }) : null));
        }
        box.hidden = false;
        return;
      }
      const ctl = info.controllerCards?.[0];
      box.append(row({ ...env.plc, what: 'ПЛК', ...ctl, ready: Boolean(ctl?.open), file: ctl?.open?.file }), row(env.hmi || { what: 'Экраны' }));
      if (env.link) box.append(h('div', { class: 'pj-where-note', text: `Связь: ${String(env.link).toUpperCase()}` }));
      if (!(env.plc && env.plc.fact) || !(env.hmi && env.hmi.fact)) {
        box.append(h('div', { class: 'pj-where-hint', text: 'Скажите агенту, что за железо: «контроллер M241, панель cMT3072X, 1024×768» — '
          + 'он запишет это в память проекта, и окно будет открывать проекты в нужной программе.' }));
      }
      box.hidden = false;
    }).catch(() => {});
    return box;
  }

  _openers(info) {
    const row = h('div', { class: 'pj-open' });
    row.append(h('span', { class: 'pj-open-hint', text: 'Открыть в программе' }));
    api.apps.detect(info.path).then((detected) => {
      const list = (detected || []).filter((a) => a.kind !== 'plc');
      if (!list.length) {
        row.remove();
        return;
      }
      for (const a of list) {
        const hint = a.open === 'paste'
          ? 'откроется среда, программа — в буфере обмена: F7 → Ctrl+V → F9'
          : 'проект откроется в среде';
        row.append(h('button', {
          class: 'open-app', title: `${a.title}\n${a.file}\n${hint}`, onclick: () => this.openIn(a),
        }, h('img', { src: `img/format-${a.id}.svg`, alt: '' }), h('span', { text: a.title })));
      }
    }).catch(() => row.remove());
    return row;
  }

  async openIn(a, projectName = this.info?.name) {
    try {
      const res = a.controllerRequest
        ? await api.projects.openController(projectName, a.controllerRequest)
        : await api.apps.open(a.id, a.file);
      if (res && res.clipboard) {
        toast(res.auto
          ? `${a.title} открыт, вставка отправлена. Если текст не появился — F7, Ctrl+V, F9.`
          : `${a.title} открыт, программа в буфере обмена: F7 (окно STL) → Ctrl+V → F9.`, res.auto ? 'ok' : 'update', 0);
      } else {
        toast(`${a.title}: проект открыт`, 'ok');
      }
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  // The strip of stages: a step per stage (done — a tick, in work — a pulse, a problem — an alert, left out by the
  // scope — a dash) and the note of the stage in hand. A click on a step asks the agent to take that stage; a skipped
  // step is not work to do and is not a button.
  _pipeline(info) {
    const pl = info.pipeline;
    // several controllers by turns: a step per controller (ПЛК 1, ПЛК 2…); together — the stages with a mark per controller
    const all = pl.steps || pl.stages;
    const live = all.filter((s) => !s.skipped);
    const isNext = (s) => (s.stage === 'unit' ? s.unit === pl.next_unit && ['plc', 'build', 'hmi'].includes(pl.next) : s.stage === pl.next);
    const current = live.find((s) => s.state === 'problem') || live.find((s) => s.state === 'work') || live.find(isNext);
    const permitted = (stage) => stage === 'hmi' ? hmiHandoffAllowed(pl) : stage !== 'docs' || workBeforeDocs(pl);
    const ask = (stage, unit, label) => {
      const text = unit ? info.prompts.unitStages?.[unit]?.[stage] : info.prompts.stages[stage];
      if (permitted(stage) && text) this.hooks.ask?.(text, { name: info.name, path: info.path, label });
    };
    const marks = (s) => (s.units && s.units.length ? h('span', { class: 'pj-units' }, ...s.units.map((u) => h('i', {
      class: `pj-unit ${u.state}`, title: `${u.title}${u.name ? ` · ${u.name}` : ''}: ${STATE_TEXT[u.state]}${stageSaid(u) ? `\n${stageSaid(u)}` : ''}`,
    }))) : null);
    let n = 0;
    const steps = h('div', { class: 'pj-steps' }, ...all.map((s) => {
      if (s.skipped) {
        return h('div', { class: 'pj-step skipped', title: `${s.title}: не делаем — объём проекта «${pl.facts.scope_title || ''}»` },
          h('span', { class: 'n' }, h('i', { text: '–' })), h('span', { class: 't', text: s.title }));
      }
      n += 1;
      const unitStep = s.stage === 'unit';
      // a step of a controller asks for its next stage not done yet; the parts are in the hint
      const part = unitStep ? (s.parts.find((p) => !p.skipped && p.state !== 'done') || s.parts.find((p) => !p.skipped) || s.parts[0]) : null;
      const hint = unitStep
        ? `${s.title}${s.goal ? ` · ${s.goal}` : ''}: ${STATE_TEXT[s.state]}.\n`
          + s.parts.map((p) => `${p.title}: ${p.skipped ? 'не делаем' : STATE_TEXT[p.state]}${stageSaid(p) ? ` — ${stageSaid(p)}` : ''}`).join('\n')
          + `\nНажмите — поручить агенту: «${part.title}» для ${s.title}.`
        : `${s.title}: ${STATE_TEXT[s.state]}. ${s.goal}.${stageSaid(s) ? `\n${stageSaid(s)}` : ''}\nНажмите — поручить этот этап агенту.`;
      return h('button', {
        class: `pj-step ${s.state}${current && current === s ? ' cur' : ''}${unitStep ? ' unit' : ''}`,
        title: hint,
        disabled: !permitted(unitStep ? part.stage : s.stage),
        onclick: () => (unitStep ? ask(part.stage, s.unit, `этап «${part.title}» · ${s.title}`) : ask(s.stage, '', `этап «${s.title}»`)),
      }, h('span', { class: 'n' }, s.state === 'done' ? icon('check', 'sm') : s.state === 'problem' ? icon('alert', 'sm') : h('i', { text: String(n) })),
      h('span', { class: 't', text: s.title }), marks(s));
    }));
    const noteOf = current && current.stage === 'unit'
      ? (current.parts.find((p) => p.state === 'problem') || current.parts.find((p) => p.state === 'work') || {}).note || ''
      : current && current.note;
    const note = current && (noteOf || pl.started) ? h('div', { class: `pj-note ${current.state}` },
      h('b', { text: `${current.title}: ${STATE_TEXT[current.state]}` }), noteOf ? h('span', { text: noteOf }) : null) : null;
    return h('div', { class: 'pj-pipe' }, steps, note);
  }

  // «Что выбрано»: the decisions of the project as a tree (decisions.mjs). A row that is not decided yet is a button: it
  // asks the agent to put that question to the person — a card, not a guess.
  _decisions(info, planned) {
    const box = h('div', { class: 'pj-tree', hidden: true });
    planned.then((plan) => {
      // The plan failed: the where-block below says why and offers to retry. An empty environment would draw
      // every row as «не выбран» — a lie about the project, not a state of it.
      if (!plan || plan.error) return;
      const pictures = (info.sources || []).filter((x) => x.role === 'picture-library').map((x) => basename(x.path));
      const root = decisions(info.pipeline, (plan && plan.environment) || {}, pictures);
      const decide = (info.prompts && info.prompts.decide) || {};
      let open = 0;
      const draw = (r) => {
        if (r.missing && r.ask) open += 1;
        const head = [h('span', { class: 'k', text: r.label }), h('span', { class: 'v', text: r.value }),
          r.why ? h('span', { class: 'why', text: r.why }) : null];
        const line = r.missing && r.ask && decide[r.ask]
          ? h('button', { class: 'pj-tree-row ask', type: 'button', title: 'Не решено. Нажмите — агент спросит карточкой',
            onclick: () => this.hooks.ask && this.hooks.ask(decide[r.ask], { name: info.name, path: info.path, label: `решить: ${r.label.toLowerCase()}` }) }, ...head)
          : h('div', { class: `pj-tree-row${r.missing ? ' none' : ''}` }, ...head);
        return h('li', {}, line, r.children.length ? h('ul', {}, ...r.children.map(draw)) : null);
      };
      const tree = h('ul', {}, draw(root));
      box.append(h('div', { class: 'pj-tree-hd' }, h('span', { text: 'Что выбрано' }),
        h('span', { text: open ? `не решено: ${open}` : 'всё решено' })), tree);
      box.hidden = false;
    });
    return box;
  }

  // «Компиляция»: the window does not compile. It opens the program of the controller with our project and asks the
  // person how it went; the answer goes to the agent — «да, окей», the next stage; errors, it goes through them.
  // Два шкафа и больше — карточка на каждый: лого его среды, его файл, и ответ называет шкаф (unit), иначе агент
  // гадал бы, какой шкаф скомпилирован (04.12). «Скомпилировалось» сначала пишет запись о чистой сборке рядом с
  // файлом проекта шкафа (источник — инженер), потом говорит агенту: этап закрывает запись, а не слово.
  _compile(info, planned) {
    const box = h('div', { class: 'pj-compile', hidden: true });
    planned.then((plan) => {
      // The plan failed: there is no environment to lean on. An empty one would claim the project file
      // does not exist yet — the reason lives in the where-block, with a way to retry.
      if (!plan || plan.error) return;
      const cards = compileCards(info.pipeline, { ...plan.environment, controllers: info.controllerCards });
      if (!cards.length) return;
      for (const card of cards) box.append(this._compileOne(info, card));
      box.hidden = false;
    });
    return box;
  }

  _compileOne(info, card) {
    const unitAsk = card.unit && info.prompts && info.prompts.units && info.prompts.units[card.unit];
    const send = (what, label) => {
      if (!card.unit) return this.ask(what);
      if (!unitAsk) return;
      if (!unitAsk[what] || !this.hooks.ask) return;
      this.hooks.ask(unitAsk[what], { name: info.name, path: info.path, label: `${card.title}: ${label}` });
    };
    // the record first, the request after it; the record did not get written — nothing goes to the agent
    const compiled = () => compiledAnswer(
      () => api.projects.confirmBuild(info.name, card.open?.controllerRequest),
      () => send('compiled', 'скомпилировано без ошибок'),
      (err) => toast(`Запись о сборке не сделана: ${err.message}. Агенту ничего не отправлено.`, 'err', 9000));
    const logo = card.id ? h('img', { class: 'pj-compile-logo', src: `img/format-${card.id}.svg`, alt: card.program }) : icon('code', 'sm');
    const head = card.unit
      ? (card.state === 'problem' ? `${card.title}: компиляция не прошла` : `${card.title}: компиляция в ${card.program}`)
      : (card.state === 'problem' ? 'Компиляция не прошла' : `Компиляция в ${card.program}`);
    const how = !card.open ? 'Файла проекта ещё нет: агент соберёт его, потом — компиляция в среде.'
      : card.id === 'hawell' ? 'Откройте проект в Haiwell Happy, скомпилируйте и скажите агенту, что вышло.'
        : 'Откройте среду, скомпилируйте и скажите агенту, что вышло.';
    // marked done before, and the record of the clean build does not stand now: the card says why it is back
    const hint = card.why ? `Компиляция не подтверждена: ${card.why}. ${how}` : how;
    return h('div', { class: `pj-compile-unit${card.unit ? ' multi' : ''}` },
      h('div', { class: 'pj-compile-q' },
        card.open ? h('button', { class: 'logo-btn', type: 'button', title: `Открыть в ${card.open.title}`, onclick: () => this.openIn(card.open, info.name) }, logo) : logo,
        h('div', {}, h('b', { text: head }), card.name ? h('span', { class: 'pj-compile-name', text: card.name }) : null,
          h('span', { text: hint }))),
      h('div', { class: 'pj-compile-acts' },
        card.open ? h('button', { class: 'open-app', onclick: () => this.openIn(card.open, info.name) },
          h('img', { src: `img/format-${card.open.id}.svg`, alt: '' }), h('span', { text: `Открыть ${card.open.title}` })) : null,
        unitAsk && unitAsk.compileHere ? h('button', { class: 'btn sm', onclick: () => send('compileHere', 'скомпилировать здесь') },
          icon('play', 'sm'), h('span', { text: 'Скомпилировать здесь' })) : null,
        h('button', { class: 'btn sm ok', title: 'Записать рядом с файлом проекта, что он скомпилирован без ошибок (подтвердил инженер), и сказать агенту',
          disabled: !card.open?.controllerRequest, onclick: compiled }, icon('check', 'sm'), h('span', { text: 'Скомпилировалось' })),
        h('button', { class: 'btn sm warn', onclick: () => send('compileErrors', 'ошибки компиляции') }, icon('alert', 'sm'), h('span', { text: 'Есть ошибки' }))));
  }

  // «Выбор»: the menu of every controller, built by the window from the first pass (plc_units → facts.units choices):
  // the languages its program accepts and the links both devices can do, «рекомендую» on the one to take. What cannot
  // be picked is shown greyed out with the reason (Haiwell Happy — ST), and the main process refuses it too.
  async _runIntake(info, unit, answers, summary) {
    const { name } = info;
    if (this.name !== name || this.intakeBusy.has(name)) return;
    if ((unit && (unit.language || answers.ide || answers.cabinet_id || answers.question)) || (!unit && ['needs_clarification', 'ready'].includes(info.intake.status))) {
      const title = unit ? 'Подтвердить выбор для шкафа' : 'Повторить разбор';
      const message = unit ? `${unit.title || unit.cabinet} · ${unit.id}: ${summary || answers.language?.toUpperCase()
        || (answers.cabinet_id ? `Шкаф: ${answers.cabinet_id} · Линия: ${answers.line_id}` : '')
        || unit.ide_options?.find((o) => o.ide === answers.ide)?.title
        || (Array.isArray(answers.answer) ? answers.answer.join(' → ') || 'нет модулей' : answers.answer)}`
        : 'Повторно прочитать материалы проекта?';
      const { response } = await api.ui.confirm({ kind: 'warning', title, message,
        buttons: ['Отмена', 'Подтвердить'], defaultId: 0, cancelId: 0 }).catch(() => ({ response: 0 }));
      if (response !== 1 || this.name !== name || this.info?.intake?.snapshot !== info.intake.snapshot || this.intakeBusy.has(name)) return;
    }
    this.intakeBusy.add(name);
    this.intakeErrors.delete(name);
    const panel = this.el.querySelector('.pj-intake');
    if (panel) {
      panel.querySelector('[role=status]').textContent = unit ? 'Сохраняем выбор…' : 'Читаем документы…';
      for (const button of panel.querySelectorAll('button, input, select')) button.disabled = true;
    }
    try {
      if (unit) await api.projects.intakeClarify(name, { unit: unit.id, snapshot: info.intake.snapshot, answers });
      else await api.projects.intakeStart(name);
    } catch (err) {
      this.intakeErrors.set(name, err.message);
    } finally {
      this.intakeBusy.delete(name);
      if (this.name === name) await this.open(name, true);
    }
  }

  _menu(info) {
    const menus = (info.pipeline && info.pipeline.menus) || [];
    if (!menus.length) return h('div', { hidden: true });
    const pick = async (m, key, o) => {
      if (!o.available || o.chosen) return;
      // the work already done for the old choice is not valid for the new one: the window says so first
      const done = (info.pipeline.stages || []).filter((s) => ['plc', 'build', 'hmi'].includes(s.stage) && s.state !== 'todo');
      const was = m[key].find((x) => x.chosen);
      if (was && done.length) {
        const ask = await api.ui.confirm({ kind: 'warning', title: 'Изменить выбор',
          message: `${m.title}: ${was.title} → ${o.title}?`,
          detail: 'Программа, компиляция и экраны этого контроллера, сделанные под прежний выбор, вернутся в работу — их нужно будет переделать.',
          buttons: ['Отмена', 'Изменить'], defaultId: 0, cancelId: 0 }).catch(() => ({ response: 0 }));
        if (ask.response !== 1) return;
      }
      try {
        const done = await api.projects.choose(info.name, m.id, key, o.value);
        const dropped = done.linkDropped ? (m.link.find((x) => x.value === done.linkDropped) || {}).title || done.linkDropped : '';
        toast(`${m.title}: ${{ language: 'язык', link: 'связь', style: 'стиль', panel: 'среда панели' }[key]} — ${done.title}`
          + `${done.reopened.length ? `. Переделать: ${done.reopened.join(', ')}` : ''}`
          + `${done.styleDropped ? `. Стиль ${done.styleDropped} снят — он на другом языке, выберите новый` : ''}`
          + `${dropped ? `. Связь ${dropped} снята — для панелей ${done.title} она не подтверждена, выберите новую` : ''}`,
          done.reopened.length || done.styleDropped || dropped ? 'warn' : 'ok', 5000);
        this.open(info.name, true);
      } catch (err) {
        toast(err.message, 'err', 6000);
      }
    };
    // стиль — маленькая карточка на каждый проект-образец: картинка языка, номер и язык, без названий объектов;
    // стиль на LD для ST недоступен и наоборот (просьба владельца 03.12)
    const styleLine = (m) => ((m.style || []).length ? h('div', { class: 'pj-menu-row' }, h('span', { class: 'k', text: 'Стиль' }),
      h('div', { class: 'pj-tiles pj-styles' }, ...m.style.map((o) => h('button', {
        class: `pj-tile pj-style${o.chosen ? ' on' : ''}${o.recommended ? ' rec' : ''}${o.available ? '' : ' off'}`, type: 'button',
        disabled: !o.available || undefined,
        title: !o.available ? o.why : o.chosen ? 'Выбрано: программа пишется в этом стиле' : `Писать в стиле ${o.value}`,
        onclick: () => o.available && pick(m, 'style', o),
      }, h('img', { src: `img/pick/lang-${o.language || 'st'}.svg`, alt: '' }),
      h('span', { class: 'nm', text: o.value }),
      h('span', { class: 'sub', text: `для ${(o.language || '').toUpperCase()}` }),
      o.chosen ? h('i', { class: 'pj-rec ok', text: 'выбрано' }) : o.recommended ? h('i', { class: 'pj-rec', text: 'рекомендую' }) : null)))) : null);
    // вариант — плитка с картинкой (что это и как выглядит), а не голая текстовая кнопка (просьба владельца 02.12).
    // Четвёртая группа — среда панели: плитка среды, в которой сделана панель из материалов, подписана «из материалов»
    // и стоит выбранной, пока инженер не выбрал другую; недоступная среда серая, причина — в подписи.
    const picture = (key, o) => (key === 'panel' ? `img/format-${o.value}.svg` : `img/pick/${key === 'language' ? 'lang' : 'link'}-${o.value}.svg`);
    const note = (o) => (o.materials ? `из материалов${o.model ? ` · ${o.model}` : ''}` : PICK_NOTE[o.value] || '');
    const line = (m, key, label) => ((m[key] || []).length ? h('div', { class: 'pj-menu-row' }, h('span', { class: 'k', text: label }),
      h('div', { class: 'pj-tiles' }, ...m[key].map((o) => choiceTile(o, {
        picture: picture(key, o), note: note(o), panel: key === 'panel', pick: () => pick(m, key, o),
      })))) : null);
    return h('div', { class: 'pj-menu' }, h('div', { class: 'pj-tree-hd' }, h('span', { text: 'Выбор' }),
      h('span', { text: 'по первому прогону: что умеют контроллер и панель' })),
    ...menus.map((m) => h('div', { class: 'pj-menu-unit' }, unitHeader(m),
      line(m, 'language', 'Язык'), line(m, 'link', 'Связь'), styleLine(m), line(m, 'panel', 'Панель'))),
    // «Далее»: выбор уходит агенту в чат проекта фоном, окно остаётся здесь (tellProject, app.js)
    h('div', { class: 'pj-menu-next' }, h('span', { class: 'sub', text: 'Выбрали — передайте агенту: он запишет и продолжит в чате проекта' }),
      h('button', { class: 'btn primary', type: 'button', disabled: !this.hooks.tell,
        onclick: async (e) => {
          const b = e.currentTarget;
          b.disabled = true;
          try { await this.hooks.tell(choiceText(info.name, menus), { name: info.name, path: info.path }); } finally { b.disabled = false; }
        } }, h('span', { text: 'Далее' }), icon('chevR', 'sm'))));
  }

  _upload(info) {
    const cards = uploadCards(info.pipeline, info.controllerCards);
    const box = h('div', { class: 'pj-compile', hidden: !cards.length });
    for (const card of cards) {
      const label = [card.title, card.name, card.program, card.language.toUpperCase()].filter(Boolean).join(' · ');
      box.append(h('div', { class: 'pj-compile-unit' },
        h('div', { class: 'pj-compile-q' }, icon('globe', 'sm'),
          h('div', {}, h('b', { text: label || 'Подключение к контроллеру' }), h('span', { text: card.why }))),
        card.open ? h('button', { class: 'open-app', onclick: () => this.openIn(card.open, info.name) },
          h('img', { src: `img/format-${card.open.id}.svg`, alt: '' }), h('span', { text: `Открыть в ${card.open.title}` })) : null));
    }
    return box;
  }

  _actions(info) {
    const pl = info.pipeline;
    const stage = (key) => pl.stages.find((s) => s.stage === key);
    const next = stage(pl.next);
    // the work before the documents is done: the last stage the scope has (the screens, or the build for «только ПЛК») —
    // decisions.mjs: workBeforeDocs, covered by a unit test
    const ready = workBeforeDocs(pl);
    const docsDone = ready && stage('docs').state === 'done';
    const acts = h('div', { class: 'pj-acts' });
    if (pl.plc_gate_error) acts.append(h('div', { class: 'pj-note problem', text: pl.plc_gate_error }));
    for (const gate of pl.plc_gates || []) {
      if (gate.binding) acts.append(h('details', { class: 'pj-note' },
        h('summary', { text: `Привязка результата проверки${gate.unit ? ` · ${gate.unit}` : ''}` }),
        h('pre', { text: JSON.stringify(gate.binding, null, 2) })));
      for (const issue of gate.issues || []) acts.append(h('div', { class: 'pj-note problem',
        text: [gate.unit, issue.note || issue.stage].filter(Boolean).join(' · ') }));
    }
    if ((pl.plc_gates || []).some((gate) => gate.binding)) {
      acts.append(h('button', { class: 'btn soft', text: 'Импортировать результат проверки ПЛК', onclick: async (e) => {
        const button = e.currentTarget;
        button.disabled = true;
        try { if (await api.projects.importPlcVerification(info.name)) await this.open(info.name, true); }
        catch (err) { toast(err.message, 'err'); }
        finally { button.disabled = false; }
      } }));
    }

    if (next?.stage === 'hmi' && hmiHandoffAllowed(pl) && !stage('build')?.skipped) {
      acts.append(h('button', { class: 'btn primary', onclick: () => this.ask('hmiHandoff') }, 'Приступить к HMI'));
    }
    // «Завершить» → «Составить документацию» → «Архивировать?» → the archive (decisions.mjs: finishCard)
    const fin = finishCard(pl, (info.package || []).map((f) => f.rel));
    if (fin && fin.step === 'finish') {
      const offer = h('div', { class: 'pj-offer' }, icon('check', 'lg'),
        h('div', {}, h('b', { text: 'Проект собран' }),
          h('span', { text: fin.docs === 'work' ? 'Документация составляется.' : 'Завершить: документация, потом архив для заказчика.' })));
      const docsBtn = h('button', { class: 'btn primary', onclick: () => this.ask('finish') }, icon('book', 'sm'), h('span', { text: 'Составить документацию' }));
      if (this.finishing === info.name || fin.docs !== 'todo') {
        offer.append(docsBtn);
      } else {
        offer.append(h('button', { class: 'btn primary', onclick: () => { this.finishing = info.name; this.open(info.name, true); } },
          icon('check', 'sm'), h('span', { text: 'Завершить' })));
      }
      acts.append(offer);
    } else if (fin && fin.step === 'archive') {
      acts.append(h('div', { class: 'pj-offer' }, icon('book', 'lg'),
        h('div', {}, h('b', { text: 'Документация готова. Архивировать?' }),
          h('span', { text: 'Программа, экраны, документы и отчёт о проверке — в один архив для заказчика.' })),
        h('button', { class: 'btn primary', onclick: () => this.ask('archive') }, h('span', { text: 'Архивировать' })),
        h('button', { class: 'btn soft', onclick: () => api.shell.reveal(info.docs[0] ? info.docs[0].path : info.path) },
          h('span', { text: 'Открыть папку' }))));
    } else if (fin && fin.step === 'archived') {
      const zip = (info.package || []).find((f) => f.rel === fin.file);
      acts.append(h('div', { class: 'pj-offer' }, icon('check', 'lg'),
        h('div', {}, h('b', { text: 'Проект в архиве' }), h('span', { text: fin.file })),
        zip ? h('button', { class: 'btn soft', onclick: () => api.shell.reveal(zip.path) }, h('span', { text: 'Показать архив' })) : null,
        h('button', { class: 'btn soft', title: 'Собрать архив заново, например после правок', onclick: () => this.ask('archive') },
          h('span', { text: 'Архивировать заново' }))));
    }
    const label = !pl.started ? 'Создать проект' : docsDone ? 'Проект готов — пройти ещё раз' : `Продолжить: ${next ? next.title.toLowerCase() : 'проект'}`;
    acts.append(h('button', { class: `btn ${ready && !docsDone ? 'soft' : 'primary'}`,
      title: 'По материалам: программа ПЛК на ST, проект Machine Expert с компиляцией, экраны панели — этап за этапом',
      disabled: !info.materials.length, onclick: () => this.ask('create') }, icon(pl.started ? 'play' : 'spark', 'sm'), h('span', { text: label })),
    h('button', { class: 'btn soft', title: 'Готовый проект прошлых лет (ПЛК + экраны) в материалах → стиль: как он построен',
      disabled: !info.materials.length, onclick: () => this.ask('analyze') }, icon('search', 'sm'), h('span', { text: 'Разобрать пример' })));
    if (docsDone || (ready && info.docs.length)) {
      acts.append(h('button', { class: 'btn soft', title: 'Руководство пользователя и технический паспорт', onclick: () => this.ask('docs') },
        icon('book', 'sm'), h('span', { text: 'Документация' })));
    }
    return acts;
  }

  // the material a file belongs to: the file or the folder lying right in materials/
  _source(info, f) {
    const top = f.rel.split('/').slice(0, 2).join('/');
    return (info.sources || []).find((x) => x.path === top) || null;
  }

  _role(info, f, src, anchor) {
    openMenu(anchor, [{ header: src.kind === 'folder' ? `Папка ${basename(src.path)} — для чего она` : 'Для чего этот файл' },
      ...(info.roles || []).map(([value, label, sub]) => ({ label, sub, value, checked: src.role === value }))], {
      minWidth: 260,
      onPick: (role) => api.projects.role(info.name, src.path, role).then(() => this.open(info.name, true))
        .catch((e) => toast(e.message, 'err')),
    });
  }

  _row(f, strip = '', src = null) {
    const rel = strip && f.rel.startsWith(strip) ? f.rel.slice(strip.length) : f.rel;
    const kind = f.rel.startsWith('docs/') ? 'doc' : f.group === 'plc' ? 'code' : f.group === 'hmi' ? 'image' : f.group === 'scheme' ? 'pdf' : f.group === 'doc' ? 'doc'
      : f.group === 'image' ? 'image' : 'file';
    const label = src && ((this.info && this.info.roles) || []).find(([key]) => key === src.role);
    const tag = src ? h('span', { class: `tag role${src.role === 'material' ? ' plain' : ''}`,
      title: `${src.origin === 'storage' ? `Из Хранилища: ${src.from || ''}\n` : ''}Нажмите — сказать, для чего это агенту`,
      text: `${label ? label[1] : 'Материал'}${src.origin === 'storage' ? ' · Хранилище' : ''}` }) : null;
    if (tag) tag.addEventListener('click', (e) => { e.stopPropagation(); this._role(this.info, f, src, tag); });
    return h('button', { class: 'ex-row', title: f.path, onclick: () => this.hooks.open(f.path) }, icon(kindIcon(kind), 'kind'),
      h('span', { class: 'nm', text: rel }), tag, h('span', { class: 'meta', text: `${size(f.size)} · ${when(f.mtime, { short: true })}` }));
  }

  // «Удалить проект»: a native question first, then the folder goes to the trash of the projects folder (it can be
  // brought back) or is erased with everything in it. The conversations about the project go with it.
  async remove() {
    const info = this.info;
    if (!this.name || !info) return;
    const parts = [`материалов ${info.materials.length}`, `результатов ${info.results.length}`];
    if (info.work && info.work.files) parts.push(`черновиков ${info.work.files}`);
    const ask = await api.ui.confirm({
      kind: 'warning',
      title: 'Удалить проект',
      message: `Удалить проект «${info.name}»?`,
      detail: `В проекте: ${parts.join(', ')}.\n\n`
        + '«В корзину» — папка переедет в скрытую .trash рядом с остальными проектами: место на диске освободится, '
        + 'вернуть можно, переименовав папку обратно.\n'
        + '«Удалить навсегда» — папка стирается вместе с материалами и результатами, вернуть нечем.',
      buttons: ['Отмена', 'В корзину', 'Удалить навсегда'],
      defaultId: 0,
      cancelId: 0,
    }).catch(() => ({ response: 0 }));
    if (!ask.response) return;
    const mode = ask.response === 1 ? 'trash' : 'erase';
    try {
      const done = await api.projects.delete(info.name, mode);
      toast(`Проект «${done.name}» ${done.mode === 'trash' ? `в корзине: ${done.path}` : 'удалён'}`
        + `${done.dialogs ? `, разговоров удалено: ${done.dialogs}` : ''}`, 'ok', 8000);
      this.name = '';
      this.info = null;
      if (this.hooks.deleted) this.hooks.deleted(info.name);
      this.list();
    } catch (err) {
      toast(`Проект не удалился: ${err.message}`, 'err', 9000);
    }
  }

  async tidy() {
    if (!this.name) return;
    try {
      const done = await api.projects.tidy(this.name);
      const bad = done.filter((d) => d.error);
      if (bad.length) toast(bad.map((d) => `${d.rel}: ${d.error}`).slice(0, 8).join('\n'), 'err', 9000);
      if (done.length > bad.length) toast(`Перенесено в _work: ${done.length - bad.length}`, 'ok', 3000);
    } catch (err) {
      toast(err.message, 'err');
    }
    this.open(this.name);
  }

  ask(what) {
    if (!this.info || !this.hooks.ask) return;
    // начатый проект кнопка продолжает: плашка говорит «продолжить», а не «создать с нуля» (регрессия 02.12)
    const pl = this.info.pipeline || {};
    const label = what === 'create' && pl.started ? `продолжить${pl.next ? `: ${String((pl.stages || []).find((s) => s.stage === pl.next)?.title || pl.next).toLowerCase()}` : ''}`
      : ASK_LABEL[what] || what;
    if (['finish', 'archive', 'docs'].includes(what) && !workBeforeDocs(pl)) return;
    if (what === 'hmiHandoff' && !hmiHandoffAllowed(pl)) return;
    const text = what === 'hmiHandoff'
      ? (pl.next_unit ? this.info.prompts.unitStages?.[pl.next_unit]?.hmi : this.info.prompts.stages.hmi)
      : this.info.prompts[what];
    if (text) this.hooks.ask(text, { name: this.info.name, path: this.info.path, label });
  }

  async pick() {
    const paths = await api.dialog.files({ title: `Добавить в проект «${this.name}»` }).catch(() => []);
    if (paths && paths.length) await this.add(paths);
  }

  async add(paths) {
    if (!this.name) return;
    const t = toast(`Копирую ${paths.length === 1 ? basename(paths[0]) : `${paths.length} шт.`}…`, 'info', 120000);
    try {
      const done = await api.projects.add(this.name, paths);
      t.remove();
      const bad = done.filter((d) => d.error);
      if (bad.length) toast(bad.map((d) => `${basename(d.path)}: ${d.error}`).join('\n'), 'err', 9000);
      if (done.length > bad.length) toast(`Добавлено в материалы: ${done.length - bad.length}`, 'ok', 3000);
    } catch (err) {
      t.remove();
      toast(err.message, 'err');
    }
    this.open(this.name);
  }

  _drop(list) {
    list.addEventListener('dragover', (e) => {
      if (e.dataTransfer && [...e.dataTransfer.types].includes('Files')) { e.preventDefault(); e.stopPropagation(); list.classList.add('drop'); }
    });
    list.addEventListener('dragleave', () => list.classList.remove('drop'));
    list.addEventListener('drop', (e) => {
      e.preventDefault();
      e.stopPropagation();
      list.classList.remove('drop');
      const paths = [...(e.dataTransfer.files || [])].map((f) => api.pathForFile(f)).filter(Boolean);
      if (paths.length) this.add(paths);
    });
  }
}
