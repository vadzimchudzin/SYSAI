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
        id: String(x.id || ''),
        content: String(x.content || x.text).slice(0, 200),
        status: STATUS[String(x.status || 'pending')] || 'pending',
        priority: 'medium',
      }));
    }
  }
  return null;
}

// todo с merge:true присылает только изменённые пункты: план не должен сжиматься до них (обновить по id, новые — в конец)
export function mergePlan(prev, entries, merge) {
  if (!merge || !Array.isArray(prev) || !prev.length) return entries;
  const out = prev.map((x) => ({ ...x }));
  for (const e of entries) {
    const at = e.id ? out.findIndex((x) => x.id === e.id) : -1;
    if (at >= 0) out[at] = { ...out[at], ...e };
    else out.push(e);
  }
  return out;
}

// Ход проекта как план над полем (замечание владельца 02.12: «таскбаров не показывает»). Hermes переименовал
// инструмент todo в todo_list и перестал слать ACP «plan», а агент проекта часто вовсе не ведёт todo — план пустовал.
// Этапы проекта (pipeline.json) есть всегда: они и есть план, пока у агента нет своего списка.
const STAGE_STATUS = { done: 'completed', work: 'in_progress', problem: 'in_progress', todo: 'pending' };
export function planFromStages(pipeline) {
  const stages = pipeline && Array.isArray(pipeline.stages) ? pipeline.stages : [];
  const out = stages.filter((s) => s && !s.skipped && s.title).map((s) => ({
    id: `stage:${s.stage}`,
    content: `${s.title}${s.state === 'problem' ? ' — нужна помощь' : ''}`,
    status: STAGE_STATUS[s.state] || 'pending',
    priority: 'medium',
  }));
  return out.length ? out : null;
}

// Что показать в строке: { on, text, step, kind }. Строка — только для работы в фоне, когда хода агента нет, а работа
// идёт: рой (swarmwatch.mjs) или окно само вот-вот продолжит разговор (повтор после ошибки связи, толчок «продолжай»,
// подъём после перезапуска агента — conv.autoWait). Что агент думает или какой инструмент вызывает, уже видно в самом
// разговоре, и строка с «Думает…» лишь дублировала его. running и прочее оставлены в подписи, чтобы вызывающие не
// менялись. step — уже готовая подпись справа.
export function liveLine({ swarm, wait } = {}) {
  if (swarm && swarm.text) {
    return { on: true, kind: 'swarm', text: String(swarm.text).slice(0, 160), step: swarm.step ? `ответили ${swarm.step}` : '' };
  }
  if (wait && wait.text) {
    const at = Number(wait.at) || 0;
    const step = at ? `в ${new Date(at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}` : '';
    return { on: true, kind: 'wait', text: String(wait.text).slice(0, 160), step };
  }
  return { on: false, kind: '', text: '', step: '' };
}
