// Сообщения, которые окно отправляет агенту само (итог роя, «продолжай», повтор после ошибки, продолжение после
// перезапуска). Человек их не писал, а в чате они выглядели его пузырями (замечание владельца 02.12). Теперь такой
// текст узнаётся здесь — и при отправке, и когда разговор поднимается из Hermes или из копии окна — и рисуется
// служебной карточкой: значок, короткая строка, полный текст по нажатию.
import { NUDGE_TEXT, RETRY_TEXT, CUT_TEXT } from './keepgoing.mjs';

const head = (t) => t.slice(0, 40);
const KINDS = [
  { kind: 'swarm', icon: 'comb', title: 'Итог роя', test: (t) => /^Рой swarm-\d+ (?:закончил|остановлен|закончился ошибкой)/.test(t) },
  { kind: 'nudge', icon: 'play', title: 'Окно: продолжай работу', test: (t) => t.startsWith(head(NUDGE_TEXT)) },
  { kind: 'retry', icon: 'refresh', title: 'Окно: повтор после ошибки связи', test: (t) => t.startsWith(head(RETRY_TEXT)) },
  { kind: 'cut', icon: 'play', title: 'Окно: продолжи оборванный ответ', test: (t) => t.startsWith(head(CUT_TEXT)) },
  { kind: 'choice', icon: 'check', title: 'Выбор по проекту', test: (t) => /^Выбор по проекту [^\n]+:/.test(t) },
  { kind: 'resume', icon: 'refresh', title: 'Окно: продолжение после перезапуска', test: (t) => t.startsWith('Ты остановился посреди работы') },
];

// «Далее» в карточке «Выбор» проекта: текст для агента (кнопка шлёт его в чат проекта, не открывая его)
// механизмы проекта-образца на карточке стиля — словами инженера
const MECH_RU = { noria: 'нории', conveyor: 'конвейеры', screw: 'шнеки', fan: 'вентиляторы', sluice: 'шлюзы',
  gate: 'шиберы', separator: 'сепараторы', level: 'уровни', dryer: 'сушилка', dosing: 'дозаторы', mixer: 'смесители',
  vfd: 'ПЧ', route: 'маршруты', motohours: 'моточасы' };
export function styleSub(o) {
  return [[o.controller, o.language].filter(Boolean).join(' · '), o.examples ? `${o.examples} образцов` : '',
    (o.mechanisms || []).map((x) => MECH_RU[x] || x).join(', ')].filter(Boolean).join(' · ');
}

export function choiceText(name, menus) {
  const pick = (list) => ((list || []).find((o) => o.chosen) || {}).title || 'не выбрано';
  const style = (m) => { const o = (m.style || []).find((x) => x.chosen); return o ? `, стиль ${o.value} ${o.title}` : ''; };
  const rows = (menus || []).map((m) => `- ${m.title}${m.controller ? ` (${m.controller})` : ''}: язык ${pick(m.language)}, связь ${pick(m.link)}${style(m)}`);
  const styled = (menus || []).some((m) => (m.style || []).some((x) => x.chosen));
  return [`Выбор по проекту ${name}:`, ...rows,
    ...(styled ? ['Стиль — проект-образец: механизмы пиши по его образцам (plc_refs_find со style = его номер, затем plc_refs_show).'] : []),
    'Это выбор инженера в карточке «Выбор». Запиши его в решения проекта и продолжай работу с текущего этапа. Готовое не переделывай.'].join('\n');
}

// Что это за служебное сообщение: { kind, icon, title, line } или null, если его написал человек
export function autoKind(text) {
  const t = String(text || '').replace(/^\s+/, '');
  if (!t) return null;
  const k = KINDS.find((x) => x.test(t));
  if (!k) return null;
  const first = t.split('\n')[0];
  // у роя первая строка — сам итог («Ответили 0 из 4…»), у остальных строк достаточно заголовка
  let line = '';
  if (k.kind === 'swarm') line = first.replace(/^Рой swarm-\d+ /, '').replace(/^закончил\. /, '');
  // у выбора — что выбрано: «ПЛК 1: ST, OPC UA · ПЛК 2: LD, Modbus RTU»
  if (k.kind === 'choice') line = t.split('\n').filter((x) => /^- /.test(x)).map((x) => x.slice(2)).join(' · ').slice(0, 160);
  return { kind: k.kind, icon: k.icon, title: k.title, line };
}
