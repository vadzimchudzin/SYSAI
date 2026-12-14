export const STAGES = Object.freeze([
  ['document', 'Документ'], ['recognition', 'Распознавание'],
  ['catalog', 'Сопоставление с каталогом'], ['review', 'Проверка'], ['export', 'Экспорт'],
]);
export const CARDS = Object.freeze({original: 'Оригинал', header: 'Реквизиты', items: 'Позиции', issues: 'Замечания'});
export const HEADERS = Object.freeze({number: 'Номер', date: 'Дата', supplier: 'Поставщик', supplier_tax_id: 'УНП / ИНН', currency: 'Валюта', subtotal: 'Без НДС', vat: 'НДС', total: 'С НДС'});
export const ITEMS = Object.freeze({name: 'Наименование', country: 'Страна', code: 'Код из документа', unit: 'Ед. изм.', quantity: 'Количество', unit_price: 'Цена без НДС', subtotal: 'Без НДС', vat_rate: 'Ставка НДС, %', vat: 'НДС', total: 'С НДС'});
export const RECOGNITION = Object.freeze({unavailable:'Распознавание не настроено', ready:'Готово к распознаванию', draft_ready:'Есть предложенные поля', text_ready:'Распознан текст без готовых полей', empty:'Читаемые данные не найдены', failed:'Распознавание не удалось'});
// A freshly uploaded card has backend validation for its empty draft, but that
// validation is not useful until the first automatic recognition attempt settles.
export const pendingInitialRecognition = (doc) => doc?.ocr_status === 'ready' && doc.revision === 1;
export const uncertainField = (doc, path, value) => {
  if (typeof value === 'string' && /\[(?:неразборчиво|unreadable)\]/i.test(value)) return true;
  const paths = doc?.ocr_quality?.uncertain_fields;
  return Array.isArray(paths) && paths.includes(path);
};
export const approved = (doc) => Boolean(doc && doc.review_status === 'approved' && Number.isInteger(doc.revision) && doc.approved_revision === doc.revision);
export const selectedMaterial = (row) => row?.material_status === 'confirmed' && typeof row.material_id === 'string' ? row.material_id.trim() : '';
export const validatedMaterial = (row, item) => {
  const code = selectedMaterial(row);
  return code && item?.material_status === 'confirmed' && item.material_id === code ? code : '';
};
export const clearMatch = (row) => { delete row.material_id; delete row.material_status; };
export const canChoose = (candidate) => Boolean(candidate && typeof candidate.code === 'string' && candidate.code && candidate.code_status !== 'conflicting_code');
export const candidateList = (result) => Array.isArray(result?.candidates) ? result.candidates.slice(0, 4) : [];
export const catalogQuery = (row) => String(row?.name || row?.code || '').trim();
export function stageStates(doc, draft, validation, dirty, materialOf = selectedMaterial) {
  if (!doc) return ['Нет документа', 'Ожидает документа', 'Ожидает документа', 'Ожидает документа', 'Недоступен'];
  const rows = draft?.items || [];
  const matched = rows.filter(materialOf).length;
  const currentApproval = !dirty && approved(doc);
  const validationCurrent = !dirty && validation?.revision === doc.revision;
  return ['Загружен', RECOGNITION[doc.ocr_status] || 'Статус неизвестен',
    !doc.catalog_configured ? 'Каталог не подключён' : rows.length ? `Выбрано ${matched} из ${rows.length}${dirty ? ' · не сохранено' : ''}` : 'Нет позиций',
    currentApproval ? 'Подтверждено' : dirty ? 'Сохраните изменения' : validationCurrent ? 'Проверка выполнена' : 'Ожидает проверки',
    currentApproval ? 'Доступен для этой версии' : 'Нужно подтверждение'];
}
export function questionContext(id, card, row) {
  const topic = Object.hasOwn(CARDS, card) ? CARDS[card] : 'Карточка';
  // Explicitly do not copy OCR, image bytes, invoice fields or catalog data into chat.
  const ref = typeof id === 'string' && /^[a-f0-9]{32}$/.test(id) ? `, ID ${id}` : '';
  const position = Number.isSafeInteger(row) && row >= 0 ? `, позиция ${row + 1}` : '';
  return `Режим: Снабжение. Накладная${ref}; раздел: ${topic}${position}. Содержимое документа не приложено. Не предполагай доступ к сервису накладных и не выполняй операции без указания пользователя.`;
}

export const QUEUES = Object.freeze({ all:'Все накладные', review:'Требуют проверки', ready:'Готовы к выгрузке', exported:'Выгружено в этом сеансе', catalog:'Номенклатура' });
export function queueInvoices(invoices, key, exported) {
  if (key === 'catalog') return [];
  if (key === 'review') return invoices.filter(i => i.review_status === 'needs_review');
  if (key === 'ready') return invoices.filter(i => i.review_status === 'approved' && !exported.has(i.id));
  if (key === 'exported') return invoices.filter(i => i.review_status === 'approved' && exported.has(i.id));
  return invoices;
}

// Refresh metadata for the same saved revision without replacing the editable draft.
export function checkedSavedCard(current, latest) {
  if (latest?.id !== current.id || latest.revision !== current.revision || !Array.isArray(latest.validation?.issues)) {
    return { ...current, review_status: 'needs_review', exchange1c_ready: false, validation: null };
  }
  const invalid = latest.validation.issues.some(issue => issue.severity === 'error');
  return { ...current, validation: latest.validation, catalog_configured: latest.catalog_configured,
    approved_revision: latest.approved_revision, review_status: invalid ? 'needs_review' : latest.review_status,
    exchange1c_ready: !invalid && approved(latest) && latest.exchange1c_ready === true };
}

// A partition is valid only when each original is explicitly assigned exactly
// once. Preserve the operator's order inside each document.
export function explicitPagePartition(pageIds, groups) {
  if (!Array.isArray(pageIds) || !pageIds.length || !Array.isArray(groups) || !groups.length) return null;
  const remaining = new Set(pageIds);
  if (remaining.size !== pageIds.length || pageIds.some(id => id == null || id === '')) return null;
  for (const group of groups) {
    if (!Array.isArray(group) || !group.length) return null;
    for (const id of group) if (!remaining.delete(id)) return null;
  }
  return remaining.size ? null : groups.map(group => [...group]);
}
