// Агент ходит кругами: тот же инструмент падает той же ошибкой снова и снова (сотни раз — просьба владельца 04.12),
// или окно само толкает его «продолжай» без конца. Раньше каждый такой ход считался «работой» (инструменты
// вызывались), счёт толчков обнулялся, и круг не кончался. Здесь — предохранитель на разговор:
//   - одна и та же ошибка (инструмент + текст ошибки без чисел и путей) SAME_FAIL раз подряд → ход останавливается,
//     агенту уходит одна поправка: «эту ошибку ты уже получил N раз, не повторяй, смени подход или спроси инженера»;
//   - после поправки та же ошибка ещё STOP_FAIL раз → агент останавливается совсем и ждёт человека;
//   - окно само пишет агенту не больше AUTO_LIMIT раз подряд — дальше ждёт человека; закрытый этап проекта
//     (plc_stage_update … done) — настоящий шаг вперёд, счёт заново: долгий проект идёт сам.
// Человек написал сам — всё заново. Без DOM: проверяет юнит-тест.
import { answeredError, describeTool } from './toolname.mjs';

export const SAME_FAIL = 3;
export const STOP_FAIL = 2;
export const AUTO_LIMIT = 10;

function texts(d) {
  const out = [];
  for (const c of (d && d.content) || []) {
    const x = c && c.type === 'content' ? c.content : null;
    if (x && typeof x === 'object' && typeof x.text === 'string') out.push(x.text);
    else if (typeof x === 'string') out.push(x);
  }
  if (d && typeof d.rawOutput === 'string') out.push(d.rawOutput);
  else if (d && d.rawOutput && typeof d.rawOutput === 'object') out.push(String(d.rawOutput.result || d.rawOutput.error || ''));
  return out.join('\n');
}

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

function stageDone(d) {
  if (describeTool(d).tool !== 'plc_stage_update') return false;
  let input = d.rawInput;
  if (input && typeof input === 'object' && input.arguments) input = input.arguments;
  if (typeof input === 'string') { try { input = JSON.parse(input); } catch { input = null; } }
  return Boolean(input && input.state === 'done');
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
  }

  // one finished tool call → what to do: none | steer (stop the turn, send the correction) | stop (wait for the person)
  onTool(d) {
    if (!d || (d.status !== 'completed' && d.status !== 'failed')) return { action: 'none' };
    const sig = failSig(d);
    if (!sig) {
      // a call that went fine breaks the chain (the agent moved on)
      this.sig = '';
      this.count = 0;
      if (stageDone(d)) this.autos = 0;
      return { action: 'none' };
    }
    if (sig === this.sig) this.count += 1;
    else { this.sig = sig; this.count = 1; if (this.steered) { this.steered = false; this.afterSteer = 0; } }
    if (this.steered) {
      this.afterSteer += 1;
      if (this.afterSteer >= STOP_FAIL) { this.stopped = true; return { action: 'stop', sig, count: this.count }; }
      return { action: 'none' };
    }
    if (this.count >= SAME_FAIL) {
      this.steered = true;
      this.afterSteer = 0;
      return { action: 'steer', sig, count: this.count };
    }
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

export function autoLimitNotice() {
  return `Окно само написало агенту ${AUTO_LIMIT} раз подряд без вашего ответа — больше не толкаю, чтобы не ходить по кругу. `
    + 'Напишите агенту, что делать дальше.';
}
