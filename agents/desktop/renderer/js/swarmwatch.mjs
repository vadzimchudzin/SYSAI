// Рой идёт в фоне, а ход агента уже кончился («Рой запущен, проверю и принесу отчёт»). Раньше окно молчало:
// строка статуса гасла вместе с ходом, а агент ждал, пока человек его разбудит. Теперь, пока рой работает, строка
// над полем говорит, что делают соты, а когда рой закончил — окно само будит агента с итогом.
// Без DOM: проверяет юнит-тест.

export const BUSY = ['plan', 'work', 'merge'];
const ENDED = ['done', 'stopped', 'error'];
const STAGE_RU = { plan: 'планирует части', work: 'соты работают', merge: 'сводит ответы' };

export function swarmBusy(state) {
  return Boolean(state && BUSY.includes(state.stage));
}

// Рой закончил: был в работе — стал итогом. Один раз на рой (по id), чтобы повтор состояния не будил дважды.
export function swarmEnded(prev, next) {
  if (!next || !ENDED.includes(next.stage)) return false;
  if (prev && prev.id && next.id && prev.id !== next.id) return true;
  return swarmBusy(prev);
}

// Строка роя для строки статуса: { text, step } или null, когда рой не идёт.
export function swarmLine(state) {
  if (!swarmBusy(state)) return null;
  const c = state.counters || {};
  const cells = Number(c.cells) || (Array.isArray(state.cells) ? state.cells.length : 0);
  const done = (Number(c.done) || 0) + (Number(c.error) || 0) + (Number(c.timeout) || 0);
  const parts = [`Рой: ${STAGE_RU[state.stage] || state.stage}`];
  if (cells) parts.push(`${cells} сот`);
  if (c.found) parts.push(`находок ${c.found}`);
  return { text: parts.join(' · '), step: cells ? `${Math.min(done, cells)}/${cells}` : '' };
}

// Что сказать агенту, когда рой закончил: коротко итог и где отчёт — дальше он работает сам.
export function swarmWakeText(state) {
  const s = state || {};
  const c = s.counters || {};
  const how = s.stage === 'stopped' ? 'остановлен' : s.stage === 'error' ? `закончился ошибкой${s.error ? `: ${s.error}` : ''}` : 'закончил';
  const lines = [`Рой ${s.id || ''} ${how}. Ответили ${c.done || 0} из ${c.cells || 0}`
    + `${c.error ? `, с ошибкой ${c.error}` : ''}${c.timeout ? `, не успели ${c.timeout}` : ''}, находок ${c.found || 0}.`];
  const conflicts = s.result && Array.isArray(s.result.conflicts) ? s.result.conflicts.length : 0;
  if (conflicts) lines.push(`Спорных мест: ${conflicts} — проверь их сам.`);
  // почему соты упали — прямо в итоге: и агенту, и человеку в карточке видно причину, а не только «с ошибкой 4»
  const why = [...new Set((Array.isArray(s.cells) ? s.cells : []).filter((x) => x && (x.state === 'error' || x.state === 'timeout') && x.error)
    .map((x) => String(x.error).split('\n')[0].slice(0, 200)))].slice(0, 3);
  if (why.length) lines.push(`Причина: ${why.join('; ')}`);
  if (s.result && s.result.path) lines.push(`Отчёт роя: ${s.result.path}`);
  if ((c.cells || 0) > 0 && !(c.done || 0)) {
    // рой не дал ни одного ответа: читать пустой отчёт и ждать нечего — часть роя агент делает сам
    lines.push('Ни одна сота не ответила: сделай эту часть сам, по механизмам по очереди. Не запускай рой снова, пока причина та же.');
  } else lines.push('Прочитай отчёт и продолжай работу по задаче. Не жди человека и не опрашивай swarm_status.');
  return lines.join('\n');
}
