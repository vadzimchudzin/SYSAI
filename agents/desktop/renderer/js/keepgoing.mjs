// Агент написал «работаю / потом сообщу результат» — и ход кончился: модель описала шаг словами, но не вызвала
// инструмент, и Hermes закрыл ход (end_turn). Человек видит «Работаю», а агент стоит. Окно само толкает его дальше.
// Предел — MAX_NUDGES толчков подряд, после которых агент так и не сделал ни одного действия: пустой круг не крутим.
// Толчок, после которого агент работал инструментами, счёт обнуляет — долгий проект идёт сам, этап за этапом.
// Без DOM: проверяет юнит-тест.

export const MAX_NUDGES = 3;

// обещание продолжить в последних строках ответа (в конце — там, где модель «уходит работать»)
const PROMISE = new RegExp([
  'работаю', 'продолжаю', 'продолжу', 'приступаю', 'запускаю', 'запустил', 'перехожу', 'начинаю', 'делаю', 'займусь',
  'занимаюсь', 'пишу', 'собираю', 'проверяю', 'исправляю',
  // будущее от первого лица: «дальше соберу экраны», «потом проверю»
  'соберу', 'напишу', 'допишу', 'сделаю', 'проверю', 'запущу', 'исправлю', 'доделаю', 'закончу',
  // «потом сообщу результат», «пришлю», «вернусь с результатом», «отпишусь», «доложу»
  'сообщу', 'пришлю', 'принесу', 'вернусь', 'отпишусь', 'доложу', 'покажу результат', 'дам знать',
  'жду (?:результат|окончани|завершени|отч[её]т|ответ(?:а)? (?:роя|сот))',
  'сейчас (?:сделаю|запущу|проверю|заполню|исправлю|соберу|напишу)', 'займ[её]т (?:ещё|еще|время|некоторое)',
  'не останавлива', 'следующ(?:ий|им) (?:шаг|этап)', 'дальше\\s*[:.,—-]', 'дальше\\s*$', 'далее\\s*[:.,—-]',
].join('|'), 'i');
// это вопрос человеку, его выбор, проблема для инженера или итог — тогда ждать правильно
const WAITS = /(\?\s*["»)]?\s*$|подтверд\w*|выберите|выбери\b|ответьте|ответь\b|жду ваш\w*|жду тво\w*|нужно ваше|нужен ваш|нужно твоё|(?:^|\n)\s*готово[.!]?\s*$|этап\w* .*(завершён|выполнен)|итог:|если (?:скажете|хотите|нужно|надо|понадобится)|скажите|хотите|могу (?:сделать|собрать|начать|подготовить)|по вашей команде|проект готов|всё сделано|все этапы (?:готовы|закрыты))/i;

function tailOf(text) {
  return String(text || '').trim().split(/\n+/).slice(-3).join('\n').slice(-400);
}

// человек должен ответить: вопрос, выбор, «нужен инженер», итог
export function waitsForPerson(text) {
  return WAITS.test(tailOf(text));
}

export function promisedToGoOn(text) {
  const tail = tailOf(text);
  if (!tail) return false;
  if (WAITS.test(tail)) return false;
  return PROMISE.test(tail);
}

// Этап проекта остался «в работе» (pipeline.json), а агент не спросил и не поставил problem — работа не кончена.
export function projectInWork(pipeline) {
  const stages = pipeline && Array.isArray(pipeline.stages) ? pipeline.stages : [];
  if (stages.some((s) => s && s.state === 'problem')) return false;
  const units = stages.flatMap((s) => (s && Array.isArray(s.units) ? s.units : []));
  if (units.some((u) => u && u.state === 'problem')) return false;
  return stages.some((s) => s && !s.skipped && s.state === 'work') || units.some((u) => u && u.state === 'work');
}

// Толкнуть ли агента: ход закончился сам (end_turn), очередь пуста, никто не ждёт ответа на вопрос, а агент
// обещал продолжить или оставил этап проекта в работе; пустых толчков подряд меньше предела.
export function shouldNudge({ stopReason, lastText, nudges = 0, queued = 0, asking = false, projectWork = false }) {
  if (stopReason !== 'end_turn') return false;
  if (queued > 0 || asking) return false;
  if (nudges >= MAX_NUDGES) return false;
  if (waitsForPerson(lastText)) return false;
  return projectWork || promisedToGoOn(lastText);
}

// Сколько пустых толчков подряд: ход с действием (инструменты работали) обнуляет счёт.
export function nudgesAfterTurn(nudges, toolsRan) {
  return toolsRan ? 0 : (nudges || 0);
}

export const NUDGE_TEXT = 'Ты написал, что продолжаешь, но ход закончился без действия. Сделай следующий шаг прямо сейчас '
  + 'вызовом инструмента, не описывай его словами и не говори «сообщу потом» — работай, пока этап не готов. '
  + 'Не начинай заново и не переделывай готовое: в проекте сначала plc_stage_update с одной project_dir — '
  + 'продолжай с этапа next, этапы done не трогай. Не заполняй «для примера» и не работай в «демонстрационном '
  + 'режиме»: нужны все данные. Если нужен ответ инженера — задай один конкретный вопрос и отметь этап problem.';

// Ход оборвался ошибкой связи или модели (шлюз 502/503/504, «перегружено», лимит запросов, обрыв сети, таймаут).
// Hermes сам повторяет запрос несколько раз, а потом закрывает ход ОБЫЧНЫМ end_turn с текстом вроде «… returned a
// server error on all 3 attempts — Wait a minute and send /retry» или «Error: …». Окно принимало это за ответ, и
// агент вставал: это и было «отваливается». Теперь такой ход повторяется сам, не больше MAX_RETRIES раз подряд,
// с паузой. Падение самого Hermes сюда не входит: его поднимает main.js, а разговор будит resume.mjs.
export const MAX_RETRIES = 3;
export const RETRY_DELAYS_MS = [15000, 60000, 180000];
const TRANSIENT = /(\b50[0234]\b|bad gateway|service unavailable|gateway time-?out|overload|перегруж|rate.?limit|\b429\b|too many requests|timed? ?out|timeout|did(?:n't| not) respond in time|did(?:n't| not) answer after|on all \d+ attempts|every one of \d+ attempts|server error|internal error|temporarily unavailable|send \/retry|send `?continue`? to try again|didn't produce a reply|отправьте `?continue`?|не дала ответа|empty response|econnreset|econnrefused|etimedout|enotfound|socket hang up|network|fetch failed|connection (?:reset|closed|error|aborted|refused)|обрыв|нет связи|временно недоступ|upstream|stream (?:ended|closed)|premature)/i;
const NOT_TRANSIENT = /(hermes остановился|hermes не запущен|не удалось запустить hermes|\b40[13]\b|unauthori[sz]ed|forbidden|sign-?in|budget|бюджет|лимит (?:расход|бюджет|в день)|quota|credit|usage limit|insufficient|context length|grew too large|too long|слишком длин|safety filter|content policy|not found at)/i;
// так начинается ход, закрытый ошибкой Hermes, а не ответ модели
const FAILED_TURN = /^(?:\s*(?:⚠️|❌)?\s*)(?:error:|ошибка:|api call failed|.{0,80}(?:attempts|didn't answer|did not respond|temporarily unavailable|rate-limit))/i;

export function retryableError(message) {
  const m = String(message || '');
  return Boolean(m) && TRANSIENT.test(m) && !NOT_TRANSIENT.test(m);
}

// Ответ агента — это сообщение Hermes об упавшем ходе (а не текст модели), и ошибка проходящая
export function failedTurn(text) {
  const t = String(text || '').trim();
  if (!t) return false;
  const head = t.split(/\n+/)[0].slice(0, 400);
  return (FAILED_TURN.test(head) || /send \/retry|send `?continue`? to try again|отправьте `?continue`?|on all \d+ attempts|every one of \d+ attempts/i.test(t))
    && retryableError(t);
}

export function shouldRetry({ stopReason, error, lastText = '', retries = 0, queued = 0 }) {
  if (queued > 0 || retries >= MAX_RETRIES) return false;
  if (stopReason === 'error') return retryableError(error);
  if (stopReason === 'end_turn') return failedTurn(lastText);
  return false;
}

export const RETRY_TEXT = 'Прошлый ход оборвался ошибкой связи или модели. Продолжи с того места, где остановился: '
  + 'сделанное не переделывай, в проекте сначала plc_stage_update с одной project_dir.';
export const CUT_TEXT = 'Ответ оборвался на пределе длины. Продолжи с места обрыва: не повторяй уже написанное, '
  + 'большие файлы пиши по частям инструментом, а не текстом в ответе.';

// Hermes не нашёл сессию разговора (после перезапуска её нет ни в памяти, ни в базе) и закрыл ход «refusal», не
// сказав ни слова. Раньше окно писало «Модель отказалась отвечать» и вставало; теперь разговор продолжается в новой
// сессии с выжимкой прежнего (resume.mjs), один раз.
export function sessionLost({ stopReason, lastType, tried = false }) {
  return stopReason === 'refusal' && lastType === 'user' && !tried;
}
