// Панель «агент работает» над полем ввода: что агент делает прямо сейчас, сколько идёт ход и последние шаги
// (вызовы инструментов) с отметками. Здесь только данные для панели, без DOM: composer.js рисует, тесты проверяют.

// Глаголы для заголовка, пока агент думает между шагами. Меняются раз в несколько секунд, чтобы было видно:
// окно живое, ход идёт. Когда идёт инструмент, заголовок — сам инструмент.
export const VERBS = Object.freeze([
  'Разбирается', 'Изучает документ', 'Сверяет данные', 'Обдумывает ответ', 'Собирает картину',
  'Проверяет детали', 'Ищет закономерности', 'Наводит порядок',
]);
const SUPPLY_VERBS = Object.freeze([
  'Разбирает накладную', 'Сверяет позиции', 'Ищет в номенклатуре', 'Проверяет реквизиты', 'Считает суммы',
  'Сопоставляет с каталогом',
]);
export const VERB_EVERY_MS = 4000;
export const STEPS_SHOWN = 6;

// 0:07, 1:32, 12:05, 1:02:09
export function elapsed(ms) {
  const total = Math.max(0, Math.floor((Number(ms) || 0) / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = String(total % 60).padStart(2, '0');
  return h ? `${h}:${String(m).padStart(2, '0')}:${s}` : `${m}:${s}`;
}

export function verbAt(ms, workspace = '') {
  const list = workspace === 'supply' ? SUPPLY_VERBS : VERBS;
  const i = Math.floor(Math.max(0, Number(ms) || 0) / VERB_EVERY_MS) % list.length;
  return list[i];
}

const STATUS = { pending: 'pending', in_progress: 'running', completed: 'done', failed: 'failed' };

// steps: [{ id, label, detail, status }] в порядке вызова. Показываем последние STEPS_SHOWN; сколько ушло выше —
// в hidden, чтобы панель могла написать «ещё N шагов».
export function activityView(state = {}, now = Date.now(), workspace = '') {
  const steps = Array.isArray(state.steps) ? state.steps : [];
  const started = Number(state.startedAt) || 0;
  const ms = started ? now - started : 0;
  const shown = steps.slice(-STEPS_SHOWN).map((s) => ({
    id: String(s.id || ''),
    label: String(s.label || 'Инструмент'),
    detail: String(s.detail || ''),
    status: STATUS[s.status] || (s.status === 'answered' ? 'warn' : 'pending'),
  }));
  const done = steps.filter((s) => s.status === 'completed').length;
  let title = verbAt(ms, workspace);
  let kind = 'think';
  if (state.waiting) { title = 'Ждёт вашего ответа'; kind = 'ask'; }
  else if (state.busyTool) { title = state.busyTool; kind = 'tool'; }
  else if (state.writing) { title = 'Пишет ответ'; kind = 'write'; }
  return {
    on: Boolean(state.running),
    title,
    kind,
    time: elapsed(ms),
    count: steps.length ? `${done} из ${steps.length} ${plural(steps.length)}` : '',
    hidden: Math.max(0, steps.length - shown.length),
    more: steps.length > shown.length ? `ещё ${steps.length - shown.length} ${stepWord(steps.length - shown.length)} выше, в разговоре` : '',
    steps: shown,
  };
}

function plural(n) {
  const a = n % 10; const b = n % 100;
  if (a === 1 && b !== 11) return 'шага';
  return 'шагов';
}

// 1 шаг, 2 шага, 5 шагов, 21 шаг
export function stepWord(n) {
  const a = n % 10; const b = n % 100;
  if (a === 1 && b !== 11) return 'шаг';
  if (a >= 2 && a <= 4 && (b < 12 || b > 14)) return 'шага';
  return 'шагов';
}
