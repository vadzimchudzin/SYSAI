import { h } from './dom.js';
import { mechanismOwnership } from './plc-mechanism-view.js';

export function choiceTile(o, { picture, note, pick, panel = false, locked = false }) {
  return h('button', {
    class: `pj-tile${panel ? ' pj-env' : ''}${o.chosen ? ' on' : ''}${o.available ? '' : ' off'}${o.recommended ? ' rec' : ''}`,
    type: 'button', disabled: !o.available || locked, 'aria-pressed': String(!!o.chosen),
    title: o.available ? (o.chosen ? (o.badgeTitle || 'Выбрано') : 'Нажмите — выбрать') : o.why,
    onclick: pick,
  }, h('img', { src: picture, alt: '' }), h('span', { class: 'nm', text: o.title }),
  h('span', { class: 'sub', text: o.available ? note : o.why }),
  o.chosen ? h('i', { class: 'pj-rec ok', text: o.badge || (o.picked === false ? 'из материалов' : 'выбрано') })
    : o.recommended ? h('i', { class: 'pj-rec', text: 'рекомендую' }) : null);
}

const IDE = { machine_expert: ['Machine Expert', 'me'], haiwell_happy: ['Haiwell Happy', 'hawell'] };

function ideChoices(u, choose, locked) {
  const options = u.ide_options || [];
  return h('div', { class: 'pj-menu-row' }, h('span', { class: 'k', text: 'Среда разработки' }),
    h('div', { class: 'pj-tiles' }, ...Object.entries(IDE).map(([id, [title, icon]]) => {
      const option = options.find((o) => o.ide === id);
      const chosen = !!option && u.ide === id;
      return choiceTile({ title: option?.title || title, chosen, available: !!option,
        recommended: !!option && !chosen, badge: 'подтверждено', badgeTitle: 'Подтверждено инженером',
        why: options.length ? 'Недоступна для этого контроллера' : 'Совместимость не подтверждена' },
      { picture: `img/format-${icon}.svg`, note: chosen ? '' : 'По конфигурации контроллера — подтвердите',
        locked: locked || chosen, pick: () => option && !chosen && choose({ ide: id }) });
    })));
}

const text = (x) => typeof x === 'string' || typeof x === 'number' ? String(x) : '';
const join = (...x) => x.map(text).filter(Boolean).join(' · ');
const source = (r) => r?.file ? join(r.file, r.pages?.length ? `л. ${r.pages.join(', ')}` : '', r.sha256 ? `SHA-256: ${r.sha256}` : '')
  : r?.finding ? 'Уточнено инженером' : '';
function evidenceGroup(title, rows, label, empty) {
  return h('details', { class: 'pj-intake-evidence' }, h('summary', { text: `${title} · ${rows.length}` }),
    rows.length ? h('ul', {}, ...rows.map((r) => h('li', {}, h('span', { text: label(r) || 'Без обозначения' }),
      source(r.source) ? h('small', { text: source(r.source) }) : null))) : h('p', { class: 'sub', text: empty }));
}
const ioLabel = (r) => join(r.addr || r.address || r.channel, r.device, r.caption, r.module, r.wire,
  r.connected_element, r.explicit_reserve ? 'резерв по схеме' : '',
  r.association === 'printed_table' ? 'строка таблицы схемы' : 'привязка не подтверждена');
function cardEvidence(e = {}) {
  const groups = [
    evidenceGroup('Модули', e.modules || [], (r) => join(r.slot ? `Позиция ${r.slot}` : '', r.device, r.model), 'В материалах не найдены подтверждённые модули.'),
    evidenceGroup('Механизмы', e.mechanisms || [], (r) => join(r.mechanism || r.tag || r.device, r.name || r.caption,
      r.type, r.unscoped_devices ? 'привязка устройств не подтверждена' : (r.devices || [])
        .map((d) => typeof d === 'string' ? d : d.tag).filter(Boolean).join(', ')), 'В материалах не найдены.'),
    ...Object.entries({ di: 'DI — дискретные входы', do: 'DO — дискретные выходы', ai: 'AI — аналоговые входы', ao: 'AO — аналоговые выходы', unclassified: 'I/O — тип не уточнён' })
      .map(([key, title]) => evidenceGroup(title, e.io?.[key] || [], ioLabel, 'В материалах не найдены.')),
  ];
  if (e.module_observations?.length) groups.push(evidenceGroup('Ссылки на позиции модулей в схеме',
    [...e.module_observations].sort((a, b) => a.slot - b.slot), (r) => join(r.ref || (r.owner && r.slot ? `${r.owner}.${r.slot}` : ''), r.model)));
  if (e.module_references?.length) groups.push(evidenceGroup('Кандидаты: модули без подтверждённой привязки',
    e.module_references, (r) => join(r.ref, r.device, r.model)));
  if (e.io_candidates?.length) groups.push(evidenceGroup('Кандидаты: I/O без подтверждённой привязки', e.io_candidates, ioLabel));
  if (e.unassigned_pages?.length) groups.push(h('p', { class: 'sub', text: `Листы I/O без подтверждённой привязки: ${e.unassigned_pages.join(', ')}` }));
  return h('div', { class: 'pj-intake-details' }, ...groups);
}

function ownershipForm(unit, question, choose, disabled) {
  const field = (label, value) => {
    const input = h('input', { type: 'text', required: true, maxlength: '120', disabled, value: value || '' });
    return [h('label', {}, h('span', { text: label }), input), input];
  };
  const [cabinetField, cabinet] = field('Физический шкаф', unit.cabinet_id);
  const [lineField, line] = field('Линия', unit.line_id);
  const submit = h('button', { class: 'btn sm primary', type: 'submit', disabled, text: 'Подтвердить шкаф и линию' });
  const update = () => { submit.disabled = disabled || !cabinet.value.trim() || !line.value.trim(); };
  const form = h('form', { class: 'pj-intake-question pj-intake-ownership', oninput: update, onsubmit: (event) => {
    event.preventDefault();
    if (!submit.disabled) choose({ cabinet_id: cabinet.value.trim(), line_id: line.value.trim() });
  } }, h('b', { text: question }),
  h('p', { class: 'sub', text: 'Введите проверенные обозначения. Это подтверждение инженера, а не данные со схемы.' }),
  h('div', { class: 'pj-intake-controls' }, cabinetField, lineField), h('div', {}, submit));
  update();
  return form;
}

function questionRow(q, answer, disabled) {
  const row = h('div', { class: 'pj-intake-question' }, h('b', { text: q.question }));
  const submit = (value) => answer({ question: q.key, answer: value });
  if (q.key.startsWith('cpu-binding:') && typeof q.expected_cpu === 'string' && q.expected_cpu) {
    row.append(h('p', { class: 'sub', text: 'Сверьте модель-кандидат с указанным листом. Подтверждение относится только к этому контроллеру.' }),
      h('button', { class: 'btn sm primary', type: 'button', disabled, text: `Подтвердить модель: ${q.expected_cpu}`,
        onclick: () => submit(q.expected_cpu) }));
  } else if (Array.isArray(q.expected_models) && q.expected_models.length) {
    row.append(h('ol', {}, ...q.expected_models.map((model) => h('li', { text: model }))),
      h('button', { class: 'btn sm primary', type: 'button', disabled, text: 'Подтвердить порядок по схеме',
        onclick: () => submit([...q.expected_models]) }));
  } else if (q.allowed_answers?.length) {
    row.append(h('div', { class: 'pj-intake-controls' }, ...q.allowed_answers.map((n) => h('button', {
      class: 'btn sm', type: 'button', disabled, text: q.allowed_answers.length === 1 ? `Подтвердить: ${n}` : String(n),
      onclick: () => submit(n),
    }))));
  } else if (Array.isArray(q.allowed_models)) {
    const order = [];
    const chips = h('ol');
    const save = h('button', { class: 'btn sm primary', type: 'button', disabled: true, text: 'Сохранить порядок', onclick: () => submit([...order]) });
    const refresh = () => {
      chips.replaceChildren(...order.map((model, i) => h('li', {}, h('span', { text: model }),
        h('button', { class: 'btn sm', type: 'button', disabled, text: 'Убрать', 'aria-label': `Убрать ${model}, позиция ${i + 1}`,
          onclick: () => { order.splice(i, 1); refresh(); } }))));
      save.disabled = disabled || !order.length;
    };
    row.append(h('p', { class: 'sub', text: 'Добавляйте артикулы в порядке от контроллера. Повторяющиеся модули добавьте несколько раз.' }),
      h('div', { class: 'pj-intake-controls' }, ...q.allowed_models.map((model) => h('button', {
        class: 'btn sm', type: 'button', disabled, text: `+ ${model}`, onclick: () => { if (order.length < 64) order.push(model); refresh(); },
      }))), chips,
      h('div', { class: 'pj-intake-controls' }, save, h('button', { class: 'btn sm', type: 'button', disabled, text: 'Нет модулей', onclick: () => submit([]) })));
  } else {
    row.append(h('span', { class: 'sub', text: 'Уточните исходные материалы, затем повторите разбор.' }));
  }
  return row;
}

export function intakePanel(view, { hasMaterials, start, choose, picture, header, busy }) {
  const status = view.status;
  const locked = busy || status === 'working';
  const current = status === 'ready' || status === 'needs_clarification';
  const labels = {
    not_started: hasMaterials ? 'Документы загружены. Начните локальный разбор.' : 'Добавьте схемы, ТЗ и таблицы сигналов.',
    working: 'Читаем документы…', stale: 'Материалы изменились. Повторите разбор, чтобы получить актуальные карточки.',
    needs_clarification: 'Уточните данные, среду разработки и язык для каждого шкафа. Неподтверждённые данные не считаются готовыми. Это не подтверждение готовности программы или оборудования.',
    ready: 'Первичный разбор завершён. Это не подтверждение готовности программы или оборудования.',
    error: view.error || 'Не удалось прочитать разбор ПЛК.',
  };
  const box = h('section', { class: 'pj-menu pj-intake', dataset: { status }, 'aria-label': 'Первичный разбор ПЛК' },
    h('div', { class: 'pj-tree-hd' }, h('span', { text: 'Первичный разбор ПЛК' }), h('span', { text: 'Документы → карточки шкафов' })),
    h('div', { class: 'pj-intake-status' }, h('p', { role: 'status', text: locked ? labels.working : labels[status] }),
      h('button', { class: 'btn primary', type: 'button', disabled: locked || !hasMaterials,
        text: status === 'not_started' ? 'Начать' : 'Повторить разбор', onclick: start })));
  // A stale projection is useful to detect change, never to present old facts as current.
  if (!current) return box;
  const units = view.units || [];
  const ownershipView = mechanismOwnership(view);
  if (units.length) box.append(h('p', { class: 'sub pj-intake-source',
    text: 'Показаны только найденные записи. Пустые разделы не означают, что таких устройств или сигналов нет.' }));
  if (units.length) box.append(h('div', { class: 'pj-tree-hd' }, h('span', { text: `Карточки контроллеров · ${units.length}` }),
    h('span', { text: `Документы в снимке · ${Object.keys(view.sources || {}).length}` })));
  for (const u of units) {
    const questions = u.intake_questions || [];
    const ownership = u.evidence?.ownership?.kind === 'engineer_confirmation';
    const ownershipQuestion = questions.find((q) => q.accepts_ownership);
    const chooseUnit = (answers, summary) => choose(u, answers, summary);
    const languages = (u.languages || []).filter((o) => ['st', 'ld'].includes(o.language));
    const options = languages.map((o) => ({ ...o, available: true, chosen: u.language === o.language,
      badge: languages.length === 1 ? 'единственный вариант' : '' }));
    if (u.program === 'haiwell_happy' && !options.some((o) => o.language === 'st')) {
      options.push({ language: 'st', title: 'ST', available: false, why: 'Haiwell Happy поддерживает только LD' });
    }
    box.append(h('article', { class: 'pj-menu-unit', dataset: { unit: u.id }, 'aria-label': `${u.title || u.cabinet || 'Шкаф'} · ${u.id}` },
      header(u), h('p', { class: 'sub pj-intake-source', text: join(source(u.evidence?.controller), u.controller_ref ? `Позиция: ${u.controller_ref}` : '', !ownership && u.line_id ? `Линия: ${u.line_id}` : '', !ownership && u.cabinet_id ? `Шкаф: ${u.cabinet_id}` : '') }),
      u.evidence?.cabinets_as_drawn?.length && !u.cabinet_id ? h('p', { class: 'sub pj-intake-source',
        text: `Обозначения на схеме (принадлежность не подтверждена): ${u.evidence.cabinets_as_drawn.join(', ')}` }) : null,
      u.evidence?.controller_review?.kind === 'engineer_confirmation' ? h('p', { class: 'sub pj-intake-source',
        text: `Модель подтверждена инженером: ${u.evidence.controller_review.model}` }) : null,
      ownership ? h('p', { class: 'sub pj-intake-source',
        text: `Подтверждено инженером: шкаф ${u.cabinet_id} · линия ${u.line_id}` }) : null,
      ownershipQuestion ? ownershipForm(u, ownershipQuestion.question, chooseUnit, locked) : null,
      ideChoices(u, chooseUnit, locked),
      options.length ? h('div', { class: 'pj-menu-row' }, h('span', { class: 'k', text: 'Язык' }), h('div', { class: 'pj-tiles' },
        ...options.map((o) => choiceTile(o, { picture: picture(o.language), note: o.language === 'st' ? 'структурный текст' : 'релейные схемы', locked,
          pick: () => !o.chosen && o.available && chooseUnit({ language: o.language }) })))) : h('p', { class: 'sub', text: 'Язык не подтверждён документами.' }),
      u.evidence?.modules_reviewed === true ? h('p', { class: 'sub', text: 'Порядок модулей сверен со схемой.' }) : null,
      ...questions.filter((q) => !q.accepts_ownership && !ownershipView?.isQuestion(q)).map((q) => questionRow(q, chooseUnit, locked)), cardEvidence(u.evidence), ownershipView?.card(u, chooseUnit, locked)));
  }
  if (ownershipView) box.append(ownershipView.unresolved());
  const onCards = new Set(units.flatMap((u) => (u.intake_questions || []).map((q) => q.key)));
  const projectQuestions = (view.questions || []).filter((q) => !q.unit && !onCards.has(q.key) && !ownershipView?.isQuestion(q));
  const shown = new Set([...projectQuestions, ...units.flatMap((u) => u.intake_questions || [])].map((q) => q.question));
  const notes = [...new Set((view.problems || []).filter((p) => typeof p === 'string' && !shown.has(p)))];
  if (!units.length || projectQuestions.length || notes.length) box.append(h('div', { class: 'pj-intake-question' },
    !units.length ? h('b', { text: 'Контроллеры не подтверждены.' }) : null,
    ...projectQuestions.map((q) => h('p', { text: q.question })), ...notes.map((p) => h('p', { text: p }))));
  return box;
}
