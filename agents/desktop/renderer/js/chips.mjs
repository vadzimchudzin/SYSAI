// Плашки задач: кнопка («Проект ПЛК с нуля», этап проекта, нерешённое решение) кладёт над полем ввода плашку, а не
// простыню текста. Агенту уходит полное поручение, обёрнутое в метки; в чате — и сразу, и когда разговор открыт снова
// из истории Hermes — вместо поручения видна та же плашка. Pure: the tests import it.

const OPEN = '[[sysai-task: ';
const CLOSE = '[[/sysai-task]]';
const BLOCK = /\[\[sysai-task: ([^\]\n]{1,120})\]\]\n?([\s\S]*?)\n?\[\[\/sysai-task\]\]\n*/g;

function clean(label) {
  return String(label || '').replace(/[\]\n\r]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 120) || 'Задача';
}

// chips — [{label, text}], text — what the person typed: what the agent gets
export function wrap(chips, text = '') {
  const blocks = (chips || []).filter((c) => c && String(c.text || '').trim())
    .map((c) => `${OPEN}${clean(c.label)}]]\n${String(c.text).trim()}\n${CLOSE}`);
  const typed = String(text || '').trim();
  return [...blocks, typed].filter(Boolean).join('\n\n');
}

// what the chat shows for a message: the labels of its chips and what the person typed themselves
export function split(text) {
  const labels = [];
  const rest = String(text || '').replace(BLOCK, (_, label) => { labels.push(label.trim()); return ''; });
  return { labels, text: rest.trim() };
}

// one chip per instruction: the same button pressed twice does not stack it
export function add(chips, chip) {
  const next = { label: clean(chip && chip.label), text: String((chip && chip.text) || '').trim() };
  if (!next.text) return [...(chips || [])];
  return [...(chips || []).filter((c) => c.text !== next.text && c.label !== next.label), next];
}
