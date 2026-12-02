// Тонкая строка «агент работает» над полем ввода и план агента (таскбар) из его инструмента todo.
// Hermes ведёт свой список дел инструментом `todo` и не всегда шлёт ACP «plan» — тогда план над полем пустовал.
// Без DOM: проверяет юнит-тест.

const STATUS = { pending: 'pending', in_progress: 'in_progress', completed: 'completed', cancelled: 'completed', done: 'completed' };

function parsed(v) {
  if (typeof v !== 'string') return v;
  try { return JSON.parse(v); } catch { return null; }
}

// Список дел из вызова todo: { todos: [{ content, status }] } во входе или в ответе. null — это не todo или он пуст.
export function planFromTool(data) {
  const d = data || {};
  const name = String(d.title || d.name || (d.rawInput && d.rawInput.name) || '').toLowerCase();
  const input = parsed(d.rawInput);
  // rawInput — не JSON или 'null': не план, и событие инструмента не должно оборваться
  if (!/(^|[^a-z])todo/.test(name) && !(input && Array.isArray(input.todos))) return null;
  for (const src of [d.rawOutput, d.rawInput]) {
    const v = parsed(src);
    const list = v && (Array.isArray(v.todos) ? v.todos : Array.isArray(v) ? v : null);
    if (list && list.length) {
      return list.filter((x) => x && (x.content || x.text)).map((x) => ({
        content: String(x.content || x.text).slice(0, 200),
        status: STATUS[String(x.status || 'pending')] || 'pending',
        priority: 'medium',
      }));
    }
  }
  return null;
}

// Что показать в строке: { on, text, step } — step «2/5» по плану, когда он есть.
// swarm — строка роя (swarmwatch.mjs): рой идёт в фоне и после конца хода, тогда строка не гаснет.
export function liveLine({ running, waiting, busyTool, writing, plan, swarm }) {
  if (!running) {
    if (swarm && swarm.text) return { on: true, text: String(swarm.text).slice(0, 160), step: swarm.step || '' };
    return { on: false, text: '', step: '' };
  }
  const entries = Array.isArray(plan) ? plan : [];
  const now = entries.find((e) => e.status === 'in_progress');
  const done = entries.filter((e) => e.status === 'completed').length;
  const step = entries.length ? `${Math.min(done + (now ? 1 : 0), entries.length)}/${entries.length}` : '';
  let text = 'Думает…';
  if (waiting) text = 'Ждёт вашего ответа';
  else if (busyTool) text = busyTool;
  else if (writing) text = 'Пишет ответ…';
  else if (swarm && swarm.text) text = swarm.text;
  else if (now) text = now.content;
  return { on: true, text: String(text).slice(0, 160), step: step || (swarm && swarm.step) || '' };
}
