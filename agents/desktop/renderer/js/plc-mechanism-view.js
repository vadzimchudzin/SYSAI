import { h } from './dom.js';

const roles = { local_start: 'Местный пуск', local_stop: 'Местный стоп', emergency_stop: 'Аварийный стоп',
  mode: 'Режим', speed_feedback: 'Контроль скорости', position_feedback: 'Контроль положения',
  fault_feedback: 'Сигнал аварии', run_feedback: 'Подтверждение работы', run_command: 'Команда пуска',
  other_documented: 'Другое назначение по документу', reserve: 'Резерв', not_mechanism: 'Системный сигнал' };
const join = (...values) => values.filter(Boolean).join(' · ');
const signalLabel = (s) => join(s.caption, s.device, s.pin || s.channel, s.wire && `провод ${s.wire}`, s.group?.toUpperCase()) || 'Сигнал без подписи';
const mechanismLabel = (m) => join(`${m.kind === 'device_group_observation' ? 'Группа устройств' : 'Позиция'} ${m.position}`, m.family, m.variant);
function sources(item) {
  const rows = item?.sources || [];
  return h('details', { class: 'pj-intake-evidence' }, h('summary', { text: `Источники · ${rows.length}` }),
    h('ul', {}, rows.map((r) => h('li', { text: join(r.file, (r.pages?.length || r.page) && `л. ${r.pages?.join(', ') || r.page}`,
      r.sha256 && `SHA-256: ${r.sha256}`, r.literal) }))));
}
function group(title, values, render) {
  const details = h('details', { class: 'pj-intake-evidence' }, h('summary', { text: `${title} · ${values.length}` }));
  // Large drawings can contain thousands of rows and candidate choices. Build only the disclosure the user opens.
  const fill = () => {
    if (!details.open) return;
    details.removeEventListener('toggle', fill);
    details.append(values.length ? h('ul', {}, values.map((value) => h('li', {}, render(value))))
      : h('p', { class: 'sub', text: 'Нет подтверждённых записей в текущих источниках.' }));
  };
  details.addEventListener('toggle', fill);
  return details;
}
export function mechanismOwnership(view) {
  const graph = view.mechanism_ownership;
  if (!Array.isArray(graph?.signals) || !Array.isArray(graph.mechanisms)) return null;
  const signals = new Map(graph.signals.map((s) => [s.id, s]));
  const mechanisms = new Map(graph.mechanisms.map((m) => [m.id, m]));
  const units = new Map((view.units || []).map((u) => [u.id, u]));
  const behavior = graph.behaviors;
  const behaviorRows = new Map((behavior?.rows || []).map((row) => [row.source_mechanism_id, row]));
  const questionKeys = new Set([...(graph.questions || []), ...(behavior?.questions || [])].map((q) => q.key));
  const isQuestion = (q) => questionKeys.has(q.key);
  const signalItem = (s) => h('div', {}, h('span', { text: signalLabel(s) }), h('p', { class: 'sub', text: join(
    s.unit_basis === 'engineer_confirmation' ? 'PLC подтверждён инженером' : s.unit_basis === 'printed_owner' ? 'PLC указан в таблице схемы' : 'PLC не подтверждён',
    s.mechanism_id ? mechanismLabel(mechanisms.get(s.mechanism_id) || { position: 'неизвестна' })
      : ['reserve', 'not_mechanism'].includes(s.role) ? '' : 'связь с механизмом не подтверждена',
    s.role ? roles[s.role] || s.role : 'назначение не уточнено',
    s.ide_channel ? `Адрес IDE: ${s.ide_channel} (${s.channel_basis === 'engineer_confirmation'
      ? 'подтверждён инженером' : 'совпадает с контактом на схеме'})`
      : s.channel_program ? 'адрес IDE не подтверждён' : '',
    [s.mechanism_basis, s.role_basis].includes('engineer_confirmation') ? 'связь или назначение подтверждены инженером' : '') }), sources(s));
  const mechanismItem = (m) => h('div', {}, h('b', { text: mechanismLabel(m) }), sources(m),
    group('Связанные сигналы', (m.signal_ids || []).map((id) => signals.get(id)).filter(Boolean), signalItem));
  const behaviorItem = (row) => {
    const mechanism = mechanisms.get(row.source_mechanism_id);
    const contract = row.selection?.contract;
    const style = row.style?.record;
    return h('div', {}, mechanism ? h('b', { text: mechanismLabel(mechanism) }) : null,
      h('p', { text: contract
        ? `Выбор инженера: ${join(contract.family, contract.variant, `ревизия ${contract.revision}`)}`
        : 'Поведение не подтверждено.' }),
      h('p', { text: style
        ? `Стиль подтверждён инженером: ${join(style.family, style.variant, `ревизия ${style.revision}`)}`
        : 'Стиль не подтверждён.' }),
      h('p', { class: 'sub', text: 'Подтверждение выбора не означает готовность программы или оборудования.' }),
      row.issues?.length ? h('ul', {}, row.issues.map((issue) => h('li', { text: issue }))) : null,
      row.bindings?.length ? group('Назначения сигналов', row.bindings, (binding) => {
        const signal = signals.get(binding.signal);
        return h('p', { text: join(roles[binding.role] || binding.role, signal && signalLabel(signal), binding.channel,
          binding.polarity && `полярность: ${binding.polarity}${binding.polarity_provenance?.kind === 'pinned_operator_evidence'
            ? ' (по закреплённым данным проекта)' : ''}`) });
      }) : null,
      row.dependencies?.status === 'none_declared'
        ? h('p', { class: 'sub', text: 'Инженер подтвердил отсутствие зависимостей для этого PLC.' }) : null,
      row.dependencies?.edges?.length ? group('Подтверждённые зависимости', row.dependencies.edges, (edge) => {
        const target = mechanisms.get(edge.target);
        return h('div', {}, h('p', { text: join(edge.relationship, target && mechanismLabel(target)) }),
          h('p', { class: 'sub', text: 'Цель указана инженером; связь требует проверки по документации.' }),
          target ? sources(target) : null);
      }) : null,
      sources(row));
  };
  const choiceLabel = (c) => {
    const u = units.get(c.id);
    if (u) return join(u.id, u.controller_ref, u.cabinet_id);
    const m = mechanisms.get(c.id);
    const origin = m?.sources?.[0];
    return join(roles[c.id] || c.label, origin?.file, (origin?.pages?.length || origin?.page) && `л. ${origin.pages?.join(', ') || origin.page}`);
  };
  function review(q, choose, disabled) {
    const signal = signals.get(q.subject);
    const mechanism = mechanisms.get(q.subject);
    const subject = signal ? signalLabel(signal) : mechanism ? mechanismLabel(mechanism) : '';
    const title = h('b', { text: q.question });
    const item = h('div', { class: 'pj-intake-question pj-mechanism-review', dataset: { review: q.key } }, title,
      subject ? h('p', { text: subject }) : null, subject ? sources(signal || mechanism) : null);
    if (!q.choices?.length) {
      item.append(h('p', { class: 'sub', text: q.key.startsWith('signal-channel:')
        ? 'Нет подтверждаемого адреса IDE: уточните адрес контакта в исходных документах и повторите разбор.'
        : q.key.startsWith('behavior-dependency-conflict:')
          ? 'Исправьте или снимите подтверждение одной из зависимостей в этом PLC.'
          : 'Разрешить выбором нельзя: уточните документы и повторите разбор.' }));
      return item;
    }
    const set = (answer, label) => choose({ question: q.key, answer }, join(subject, label));
    const choices = h('select', { class: 'pj-mechanism-select', disabled, 'aria-label': `${q.question}: ${subject}` },
      h('option', { value: '', text: 'Выберите вариант' }), q.choices.map((c) => h('option', { value: c.id, text: choiceLabel(c) })));
    choices.value = q.answer || '';
    const save = h('button', { class: 'btn sm primary', type: 'button', disabled: true,
      text: q.answer ? 'Изменить подтверждение' : q.kind === 'mechanism_behavior' ? 'Подтвердить выбор' : 'Подтвердить связь',
      onclick: () => set(choices.value, choices.selectedOptions[0].textContent) });
    const evidence = h('div', {});
    const update = () => {
      save.disabled = disabled || !choices.value || choices.value === q.answer;
      const candidate = q.choices.find((c) => c.id === choices.value);
      evidence.replaceChildren(...(candidate?.sources?.length ? [sources(candidate)] : []));
    };
    choices.addEventListener('change', update);
    update();
    item.append(q.answer ? h('p', { class: 'sub', text: `Подтверждено инженером: ${choiceLabel(q.choices.find((c) => c.id === q.answer) || { id: q.answer, label: q.answer })}` }) : null,
      h('div', { class: 'pj-intake-controls' }, choices, save, q.answer ? h('button', { class: 'btn sm', type: 'button', disabled,
        text: 'Снять подтверждение', onclick: () => set(null, 'снять подтверждение') }) : null), evidence);
    return item;
  }
  return {
    isQuestion,
    card(unit, choose, disabled) {
      const ownedMechanisms = graph.mechanisms.filter((m) => m.unit === unit.id);
      const ownedSignals = graph.signals.filter((s) => s.unit === unit.id);
      const onCard = (q) => q.unit === unit.id;
      const open = (graph.questions || []).filter(onCard);
      const saved = (graph.reviews || []).filter(onCard);
      return h('div', { class: 'pj-intake-details pj-mechanism-ownership' },
        group('Механизмы этого PLC', ownedMechanisms, mechanismItem), group('Сигналы этого PLC', ownedSignals, signalItem),
        group('Неуточнённые связи', open, (q) => review(q, choose, disabled)),
        group('Подтверждённые связи', saved, (q) => review(q, choose, disabled)),
        behavior ? group('Поведение механизмов', ownedMechanisms.map((m) => behaviorRows.get(m.id)).filter(Boolean), behaviorItem) : null,
        behavior ? group('Уточнить поведение', (behavior.questions || []).filter(onCard), (q) => review(q, choose, disabled)) : null,
        behavior ? group('Подтверждения поведения', (behavior.reviews || []).filter(onCard), (q) => review(q, choose, disabled)) : null);
    },
    unresolved() {
      return h('div', { class: 'pj-intake-details pj-mechanism-ownership' },
        group('Механизмы без подтверждённого PLC', graph.mechanisms.filter((m) => !m.unit), mechanismItem),
        group('Сигналы без подтверждённого PLC', graph.signals.filter((s) => !s.unit), signalItem),
        (graph.questions || []).some((q) => !units.has(q.unit))
          ? group('Связи без доступной карточки PLC', graph.questions.filter((q) => !units.has(q.unit)),
            (q) => review({ ...q, choices: [] }, () => {}, true)) : null);
    },
  };
}
