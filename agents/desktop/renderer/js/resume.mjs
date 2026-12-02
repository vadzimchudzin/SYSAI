// Агент отвалился посреди работы (Hermes упал и поднялся, окно обновилось): раньше разговор просто кончался
// красной строкой, и агент стоял, пока человек не напишет. Хуже — если Hermes уже не помнил сессию, следующее
// сообщение уходило в новую сессию без истории, и агент начинал проект с нуля. Теперь окно само будит прерванный
// разговор (не чаще раза в RESUME_GAP_MS на разговор — чтобы падающий Hermes не крутился) и, когда сессия новая,
// кладёт в первое сообщение короткую выжимку прежнего разговора и правило «готовое не переделывай».
// Без DOM: проверяет юнит-тест.

export const RESUME_GAP_MS = 10 * 60 * 1000;
export const RESUME_MAX_AGE_MS = 15 * 60 * 1000;
const BRIEF_LINES = 8;
const LINE_CHARS = 400;

// Будить ли прерванный разговор: прерван недавно и в последние RESUME_GAP_MS его уже не будили.
export function shouldResume({ interruptedAt, lastResumeAt = 0, now = Date.now() }) {
  if (!interruptedAt || now - interruptedAt > RESUME_MAX_AGE_MS) return false;
  return !lastResumeAt || now - lastResumeAt >= RESUME_GAP_MS;
}

function cut(text) {
  const s = String(text || '').replace(/\s+/g, ' ').trim();
  return s.length > LINE_CHARS ? `${s.slice(0, LINE_CHARS - 1)}…` : s;
}

// Выжимка разговора из его журнала (записи chat.js: user / agent / tool / notice): последние реплики и шаги.
export function briefOf(journal = [], { cwd = '', project = false } = {}) {
  const lines = [];
  for (const m of Array.isArray(journal) ? journal : []) {
    if (!m || typeof m !== 'object') continue;
    if (m.t === 'user' && m.text) lines.push(`Человек: ${cut(m.text)}`);
    else if (m.t === 'agent' && m.text) {
      // подряд идущие куски ответа агента — одна реплика
      const prev = lines[lines.length - 1];
      if (prev && prev.startsWith('Агент: ')) lines[lines.length - 1] = `Агент: ${cut(`${prev.slice(7)} ${m.text}`)}`;
      else lines.push(`Агент: ${cut(m.text)}`);
    } else if (m.t === 'tool' && m.title) {
      const prev = lines[lines.length - 1];
      if (prev && prev.startsWith('Шаги: ')) lines[lines.length - 1] = cut(`${prev}, ${m.title}`);
      else lines.push(`Шаги: ${cut(m.title)}`);
    }
  }
  const tail = lines.slice(-BRIEF_LINES);
  const head = 'Прежняя сессия агента потеряна (агент перезапустился). Это продолжение того же разговора, не новая задача.';
  const where = cwd ? `Папка: ${cwd}` : '';
  const rule = project
    ? 'Это проект: сначала прочитай project.md и ход (plc_stage_update с одной project_dir). Продолжай с этапа next. '
      + 'Готовые этапы (done) и уже сделанные файлы не переделывай.'
    : 'Сделанное не переделывай: продолжай с того места, где остановился.';
  return [head, where, tail.length ? `Последнее в разговоре:\n${tail.join('\n')}` : '', rule].filter(Boolean).join('\n');
}

// Что сказать агенту, когда окно само будит прерванный разговор.
export function resumeText({ project = false } = {}) {
  return 'Ты остановился посреди работы: агент перезапустился, ход оборвался. Продолжи с того места, где был, '
    + 'без вопросов «продолжать ли». '
    + (project
      ? 'Сначала plc_stage_update с одной project_dir — где ты; продолжай с этапа next, готовые этапы не трогай.'
      : 'Сделанное не переделывай.');
}
