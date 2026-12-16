// Коммерческий отдел: ИИ-модель агента и разбор найденных тендеров (без DOM — проверяется node --test)

// ИИ-модели агента приходят из настроек разговора Hermes (опция model): плоский список, группы — по провайдеру
export function modelList(options) {
  const out = [];
  for (const o of options || []) {
    if (o && Array.isArray(o.options)) { for (const x of o.options) if (x && x.value) out.push({ value: String(x.value), name: String(x.name || x.value), group: String(o.name || o.group || '') }); }
    else if (o && o.value) out.push({ value: String(o.value), name: String(o.name || o.value), group: String(o.group || '') });
  }
  return out;
}

// Текст для агента: видимые тендеры (до 30) с просьбой оценить, какие стоит брать
export function analyzePrompt(items, keywords = '') {
  const list = (items || []).slice(0, 30);
  const lines = list.map((it, i) => [`${i + 1}. [${it.label || it.source}] ${it.title || ''}`,
    it.customer ? `заказчик: ${it.customer}` : '', it.price ? `сумма: ${it.price.text}` : 'сумма не указана',
    it.deadline ? `предложения до ${it.deadline.text}` : '', it.url || ''].filter(Boolean).join(' · '));
  const more = (items || []).length > list.length ? `\n(показаны первые ${list.length} из ${items.length})` : '';
  return `Разбери найденные тендеры для коммерческого отдела${keywords ? ` (ключевые слова: ${keywords})` : ''}. `
    + 'Для каждого оцени, стоит ли участвовать: соответствие нашему профилю, сумма, срок подачи, риски. '
    + 'В конце — короткий список «брать / посмотреть / пропустить» с номерами.\n\n' + lines.join('\n') + more;
}
