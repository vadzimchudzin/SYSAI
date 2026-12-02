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
  { kind: 'resume', icon: 'refresh', title: 'Окно: продолжение после перезапуска', test: (t) => t.startsWith('Ты остановился посреди работы') },
];

// Что это за служебное сообщение: { kind, icon, title, line } или null, если его написал человек
export function autoKind(text) {
  const t = String(text || '').replace(/^\s+/, '');
  if (!t) return null;
  const k = KINDS.find((x) => x.test(t));
  if (!k) return null;
  const first = t.split('\n')[0];
  // у роя первая строка — сам итог («Ответили 0 из 4…»), у остальных строк достаточно заголовка
  const line = k.kind === 'swarm' ? first.replace(/^Рой swarm-\d+ /, '').replace(/^закончил\. /, '') : '';
  return { kind: k.kind, icon: k.icon, title: k.title, line };
}
