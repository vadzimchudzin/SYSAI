// Агент ходит кругами: тот же инструмент падает той же ошибкой снова и снова (сотни раз — просьба владельца 04.12),
// или окно само толкает его «продолжай» без конца. Раньше каждый такой ход считался «работой» (инструменты
// вызывались), счёт толчков обнулялся, и круг не кончался. Здесь — предохранитель на разговор:
//   - одна и та же ошибка (инструмент + текст ошибки без чисел и путей) SAME_FAIL раз подряд → ход останавливается,
//     агенту уходит одна поправка: «эту ошибку ты уже получил N раз, не повторяй, смени подход или спроси инженера»;
//   - после поправки та же ошибка ещё STOP_FAIL раз → агент останавливается совсем и ждёт человека;
//   - окно само пишет агенту не больше AUTO_LIMIT раз подряд — дальше ждёт человека; закрытый этап проекта
//     (plc_stage_update … done) — настоящий шаг вперёд, счёт заново: долгий проект идёт сам.
// Круг бывает и без ошибок (07.12, агент ПЛК): сборка каждый раз «проходит» и каждый раз пишет в ответе одно и то же
// «ОШИБКА: не поставлены на каналы: …». Вызов удачный, счёт ошибок обнулялся, агент пересобирал до общего предела.
//   - тот же инструмент хаба с теми же по смыслу аргументами дал тот же плохой итог (строки «ОШИБКА…» ответа и его
//     счётчики «N из M») SAME_BAD раз → поправка; STOP_BAD раз → стоп, и окно говорит инженеру, что не выходит и что
//     агент пробовал между вызовами. Другие вызовы между ними (правка, генерация) круг НЕ рвут — в этом он и состоит;
//     рвёт его другой итог: стало лучше, стало иначе или ошибок в ответе нет.
// Человек написал сам — всё заново. Без DOM: проверяет юнит-тест.
import { answeredError, describeTool, toolWords } from './toolname.mjs';

export const SAME_FAIL = 3;
export const STOP_FAIL = 2;
export const SAME_BAD = 2;
export const STOP_BAD = 3;
export const AUTO_LIMIT = 10;
const CALLS_KEPT = 16;   // how many different calls with a bad result are remembered at once

function pieces(d) {
  const out = [];
  for (const c of (d && d.content) || []) {
    const x = c && c.type === 'content' ? c.content : null;
    if (x && typeof x === 'object' && typeof x.text === 'string') out.push(x.text);
    else if (typeof x === 'string') out.push(x);
  }
  if (d && typeof d.rawOutput === 'string') out.push(d.rawOutput);
  else if (d && d.rawOutput && typeof d.rawOutput === 'object') out.push(String(d.rawOutput.result || d.rawOutput.error || ''));
  return out;
}

function texts(d) { return pieces(d).join('\n'); }

// the error as a fingerprint: the first meaningful line, numbers, quotes and paths taken out — «канал DI.I7 занят»
// and «канал DI.I9 занят» are the same mistake made again
export function normError(text) {
  const line = String(text || '').split(/\n+/).map((s) => s.trim())
    .find((s) => s && !/^\[SYSAI:/.test(s)) || '';
  return line
    .replace(/[A-Za-z]:\\[^\s"'«»,;)]+|\/[^\s"'«»,;)]*\/[^\s"'«»,;)]+/g, '<путь>')
    .replace(/«[^»]{0,80}»|"[^"]{0,80}"|'[^']{0,80}'/g, '<…>')
    .replace(/\d+/g, '#')
    .replace(/\s+/g, ' ')
    .toLowerCase()
    .slice(0, 200);
}

// '' — call went fine (or is not finished); otherwise «tool|error»
export function failSig(d) {
  if (!d) return '';
  const failed = d.status === 'failed' || (d.status === 'completed' && answeredError(d));
  if (!failed) return '';
  const desc = describeTool(d);
  const tool = desc.tool || desc.name || desc.label || 'инструмент';
  return `${tool}|${normError(texts(d)) || 'ошибка без текста'}`;
}

// the arguments of the call as an object (through Tool Search they sit in «arguments»); null — not given
function inputOf(d) {
  const parsed = (v) => {
    if (typeof v !== 'string') return v;
    try { return JSON.parse(v); } catch { return null; }
  };
  let input = parsed(d.rawInput);
  if (input && typeof input === 'object' && input.arguments) input = parsed(input.arguments);
  return input && typeof input === 'object' ? input : null;
}

function stageDone(d) {
  if (describeTool(d).tool !== 'plc_stage_update') return false;
  const input = inputOf(d);
  return Boolean(input && input.state === 'done');
}

// «D:\P\_work\st\» and «d:/p/_work/st» are one folder: Windows tells neither the slash nor the case apart
function samePath(s) {
  if (!/^([A-Za-z]:[\\/]|\\\\|\/)/.test(s)) return s;
  const p = s.replace(/\\/g, '/').replace(/(?!^)\/{2,}/g, '/').replace(/(.)\/$/, '$1');
  return /^([A-Za-z]:|\/\/)/.test(p) ? p.toLowerCase() : p;
}

// the arguments by their meaning: the order of the keys, spaces around, empty fields and the way a path is written
// do not make a call a different one
function meaning(v) {
  if (v === null || v === undefined) return undefined;
  if (typeof v === 'string') return v.trim() ? samePath(v.trim()) : undefined;
  if (Array.isArray(v)) return v.map((x) => { const m = meaning(x); return m === undefined ? null : m; });
  if (typeof v === 'object') {
    const out = {};
    for (const k of Object.keys(v).sort()) { const m = meaning(v[k]); if (m !== undefined) out[k] = m; }
    return out;
  }
  return v;
}

// «server/tool|arguments»: which call this is. Without rawInput — by the preview Hermes puts into the title.
export function callKey(d) {
  const desc = describeTool(d || {});
  const input = inputOf(d || {});
  // no arguments came with the call (or an empty object): the preview is all that tells two calls apart
  const args = input && Object.keys(input).length ? JSON.stringify(meaning(input))
    : String((d && d.title) || '').replace(/^[^:]*:\s*/, '').trim();
  return `${desc.server || ''}/${desc.tool || desc.name || desc.label}|${args}`;
}

// The lines of the answer. Hermes may hand a result over as JSON ({"result": "…"}): the lines are inside the string.
function answerLines(d) {
  const out = [];
  for (let piece of pieces(d)) {
    if (/^\s*\{/.test(piece)) {
      try {
        const got = JSON.parse(piece);
        if (got && typeof got.result === 'string') piece = got.result;
      } catch { piece = piece.replace(/\\n/g, '\n'); }
    }
    for (const line of piece.split(/\n+/)) if (line.trim()) out.push(line.trim().replace(/\s+/g, ' '));
  }
  return out;
}

// A call that went through and still says the work is not done: a hub tool writes such things into its answer as
// lines «ОШИБКА…» (plc_project_build: «ОШИБКА: не поставлены на каналы: …», me_build: «ОШИБКА Main.st:14 — …»).
// null — the answer has none (or it is not a hub tool: a file that was read or a command may print the word too).
// `sig` keeps the numbers, unlike normError: «поставлены на каналы: 4 из 12» → «8 из 12» is progress, not a circle;
// the counters «N из M» of the whole answer go in because a long list in an «ОШИБКА» line is cut (the build shows the
// first 20 channels) and the progress then shows only in the count.
export function badResult(d) {
  if (!d || d.status !== 'completed' || answeredError(d)) return null;
  const desc = describeTool(d);
  if (!desc.server) return null;
  const lines = answerLines(d);
  const said = lines.filter((s) => /^ОШИБКА/.test(s));
  if (!said.length) return null;
  // «Круг 2 из 6» of me_build numbers the attempt, not the result: it grows on its own and is left out
  const counters = lines.filter((s) => !/^Круг \d+/.test(s)).join('\n').match(/\d+ из \d+/g) || [];
  return { tool: desc.tool, words: toolWords(d), said, sig: [...said, ...counters].join('\n').toLowerCase() };
}

export class LoopGuard {
  constructor() { this.reset(); }

  // the person wrote: a clean slate
  reset() {
    this.sig = '';
    this.count = 0;
    this.steered = false;
    this.afterSteer = 0;
    this.autos = 0;
    this.stopped = false;
    this.results = new Map();   // callKey → { sig, count, tried: Map(what was called in between → times) }
  }

  // one finished tool call → what to do: none | steer (stop the turn, send the correction) | stop (wait for the person)
  onTool(d) {
    if (!d || (d.status !== 'completed' && d.status !== 'failed')) return { action: 'none' };
    const sig = failSig(d);
    const key = callKey(d);
    // what the agent did between two same bad results of a call is what it tried
    for (const [k, st] of this.results) if (k !== key) st.tried.set(toolWords(d), (st.tried.get(toolWords(d)) || 0) + 1);
    if (!sig) {
      // a call that went fine breaks the chain of errors (the agent moved on)
      this.sig = '';
      this.count = 0;
      if (stageDone(d)) this.autos = 0;
      return this._onResult(key, badResult(d));
    }
    if (sig === this.sig) this.count += 1;
    else { this.sig = sig; this.count = 1; if (this.steered) { this.steered = false; this.afterSteer = 0; } }
    if (this.steered) {
      this.afterSteer += 1;
      if (this.afterSteer >= STOP_FAIL) { this.stopped = true; return { action: 'stop', kind: 'error', sig, count: this.count }; }
      return { action: 'none' };
    }
    if (this.count >= SAME_FAIL) {
      this.steered = true;
      this.afterSteer = 0;
      return { action: 'steer', kind: 'error', sig, count: this.count };
    }
    return { action: 'none' };
  }

  // a call that went through: the same bad result of the same call again → steer, once more → stop
  _onResult(key, bad) {
    if (!bad) {
      this.results.delete(key);   // this call is fine now
      return { action: 'none' };
    }
    let st = this.results.get(key);
    if (!st || st.sig !== bad.sig) {
      // the first time, or the result changed (better or just different): the agent's last step did something
      st = { sig: bad.sig, count: 0, tried: new Map() };
      this.results.delete(key);
      this.results.set(key, st);
      if (this.results.size > CALLS_KEPT) this.results.delete(this.results.keys().next().value);
    }
    st.count += 1;
    const r = { kind: 'result', tool: bad.tool, words: bad.words, said: bad.said, count: st.count, tried: [...st.tried] };
    if (st.count >= STOP_BAD) { this.stopped = true; return { action: 'stop', ...r }; }
    if (st.count === SAME_BAD) return { action: 'steer', ...r };
    return { action: 'none' };
  }

  // may the window write to the agent by itself once more (nudge, retry, swarm result)
  autoAllowed() { return !this.stopped && this.autos < AUTO_LIMIT; }

  noteAuto() { this.autos += 1; }
}

export function steerText(sig, count) {
  const [tool, err] = String(sig || '').split('|');
  return `Стоп: инструмент ${tool} ${count} раза подряд ответил одной и той же ошибкой («${err}»). Не вызывай его снова `
    + 'с теми же данными — это круг. Прочитай ошибку, найди причину (аргументы, файл, спецификация, другой инструмент) '
    + 'и сделай другой шаг. Если без инженера не решить — задай ему один конкретный вопрос и отметь этап problem.';
}

export function stopNotice(sig) {
  const [tool, err] = String(sig || '').split('|');
  return `Агент остановлен: ${tool} снова и снова отвечает одной ошибкой («${err}»), поправка не помогла. `
    + 'Напишите агенту, что делать дальше.';
}

// «не поставлены на каналы: Module_1.I0 …» — what does not come out, short enough for one message
function saidShort(said, limit) {
  const text = (said || []).join(' · ');
  return text.length > limit ? `${text.slice(0, limit).trimEnd()}…` : text;
}

// «пишет программу ×2, правит» — what was called between the same results
function triedShort(tried) {
  return (tried || []).slice(0, 6).map(([what, times]) => `«${what}»${times > 1 ? ` ×${times}` : ''}`).join(', ')
    + ((tried || []).length > 6 ? ' и другое' : '');
}

export function resultSteerText(r) {
  const tried = triedShort(r.tried);
  return `Стоп: инструмент ${r.tool} ${r.count} раза с теми же данными дал один и тот же итог: «${saidShort(r.said, 600)}». `
    + 'Вызов проходит, но результат не меняется — это круг. '
    + (tried ? `Твои действия между этими вызовами (${tried}) на итог не повлияли. ` : 'Между этими вызовами ты ничего не менял. ')
    + `Не вызывай ${r.tool} снова с теми же данными. Найди причину в том, что он получает на вход (спецификация, состав `
    + 'контроллера и модулей, файлы программы, другой инструмент), и устрани её. Если без инженера причину не убрать — '
    + 'напиши ему, что именно не выходит и что ты уже пробовал, задай один конкретный вопрос и отметь этап problem.';
}

export function resultSteerNotice(r) {
  return `Агент ${r.count} раза получил один и тот же итог («${r.words}») — останавливаю ход и говорю сменить подход.`;
}

// the window says it to the engineer itself: the agent is stopped, and its own account of the circle is not relied on
export function resultStopNotice(r) {
  const tried = triedShort(r.tried);
  return `Агент остановлен: ${r.tool} («${r.words}») ${r.count} раза с теми же данными дал один и тот же итог, поправка `
    + `не помогла. Не выходит: «${saidShort(r.said, 400)}». `
    + (tried ? `Что агент пробовал между этими вызовами: ${tried}. ` : 'Между этими вызовами агент ничего не пробовал. ')
    + 'Напишите агенту, что делать дальше.';
}

export function autoLimitNotice() {
  return `Окно само написало агенту ${AUTO_LIMIT} раз подряд без вашего ответа — больше не толкаю, чтобы не ходить по кругу. `
    + 'Напишите агенту, что делать дальше.';
}
