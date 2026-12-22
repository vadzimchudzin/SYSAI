export const STAGES = Object.freeze([
  ['document', 'Документ'], ['recognition', 'Распознавание'],
  ['catalog', 'Сопоставление с каталогом'], ['review', 'Проверка'], ['export', 'Экспорт'],
]);
export const CARDS = Object.freeze({original: 'Оригинал', header: 'Реквизиты', items: 'Позиции', issues: 'Замечания'});
export const HEADERS = Object.freeze({number: 'Номер', date: 'Дата', supplier: 'Поставщик', supplier_tax_id: 'УНП / ИНН', currency: 'Валюта', subtotal: 'Без НДС', vat: 'НДС', total: 'С НДС'});
export const ITEMS = Object.freeze({name: 'Наименование', country: 'Страна', code: 'Код из документа', unit: 'Ед. изм.', quantity: 'Количество', unit_price: 'Цена без НДС', subtotal: 'Без НДС', vat_rate: 'Ставка НДС, %', vat: 'НДС', total: 'С НДС'});
export const HEADER_GROUPS = Object.freeze({
  'Участники и адреса': Object.freeze({document_type:'Вид документа', supplier_address:'Адрес поставщика', supplier_bank_details:'Банковские реквизиты поставщика',
    consignee:'Грузополучатель', consignee_tax_id:'УНП / ИНН получателя', consignee_address:'Адрес получателя', consignee_bank_details:'Банковские реквизиты получателя',
    payer:'Плательщик', payer_tax_id:'УНП / ИНН плательщика', payer_address:'Адрес плательщика', payer_bank_details:'Банковские реквизиты плательщика'}),
  'Перевозка': Object.freeze({carrier:'Перевозчик', carrier_tax_id:'УНП / ИНН перевозчика', carrier_address:'Адрес перевозчика', driver:'Водитель',
    vehicle:'Автомобиль', vehicle_registration:'Регистрационный номер автомобиля', trailer_registration:'Регистрационный номер прицепа',
    waybill_number:'Номер путевого листа', waybill_date:'Дата путевого листа', transport_customer:'Заказчик перевозки',
    transport_contract:'Договор перевозки', shipment_basis:'Основание отпуска', loading_address:'Адрес погрузки', unloading_address:'Адрес разгрузки'}),
  'Масса и грузовые места': Object.freeze({gross_mass:'Масса брутто', gross_mass_unit:'Ед. массы брутто', net_mass:'Масса нетто', net_mass_unit:'Ед. массы нетто',
    cargo_places:'Количество грузовых мест', cargo_places_in_words:'Количество грузовых мест прописью', gross_mass_in_words:'Масса брутто прописью'}),
  'Документы, подписи и прочие реквизиты': Object.freeze({accompanying_documents:'Сопроводительные документы', dispatch_authorized_by:'Отпуск разрешил',
    dispatched_by:'Груз сдал', accepted_by:'Груз принял', received_by:'Груз получил', additional_requisites:'Дополнительные реквизиты'}),
});
export const ITEM_GROUPS = Object.freeze({
  'Масса, грузовые места и упаковка': Object.freeze({gross_mass:'Масса брутто', gross_mass_unit:'Ед. массы брутто', net_mass:'Масса нетто', net_mass_unit:'Ед. массы нетто',
    cargo_places:'Количество грузовых мест', packaging:'Упаковка', additional_requisites:'Дополнительные реквизиты'}),
});
export const HEADER_LABELS = Object.freeze({...HEADERS, ...Object.assign({}, ...Object.values(HEADER_GROUPS))});
export const ITEM_LABELS = Object.freeze({...ITEMS, ...Object.assign({}, ...Object.values(ITEM_GROUPS))});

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
  return `Режим: Снабжение. Накладная${ref}; раздел: ${topic}${position}. Поля и исходные фото не вложены в сообщение. Если подключён авторизованный инструмент снабжения, прочитай сохранённую карточку через draft_read по document_id (ID — из контекста или draft_list). Для номенклатуры сам проверь catalog_status и вызови draft_catalog_match по текущей версии и номеру строки для каждой несопоставленной строки; не спрашивай у пользователя ID документа, номер строки или разрешение на сверку. draft_edit — только для прямо указанных пользователем правок черновика. Не подтверждай сверку, не выбирай неоднозначный код и не выгружай документ по этому контексту. Если доступа нет, сообщи об этом.${ref ? `\nSYSAI_INVOICE_DOCUMENT_ID=${id}` : ''}`;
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
  return { ...current, validation: latest.validation, catalog_configured: latest.catalog_configured, catalog_matching: latest.catalog_matching,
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

// Label only explicit evidence returned by the current catalog endpoint.
// A search hit (exact or otherwise) never changes the draft's selected code.
export function catalogMatchKind(candidate) {
  if (!canChoose(candidate)) return 'conflict';
  const reasons = Array.isArray(candidate.reasons) ? candidate.reasons : [];
  if (reasons.includes('previously_confirmed_selection')) return 'remembered';
  return !reasons.includes('technical_dimension_conflict') &&
    ['exact_code', 'exact_article', 'normalized_name_exact'].some(reason => reasons.includes(reason)) ? 'exact' : 'approximate';
}

export function invoiceAmount({total, currency} = {}) {
  if (total === undefined || total === null || String(total).trim() === '') return 'Сумма не указана';
  // Preserve the value read from the draft, including its precision and any
  // unrecognized currency. Never turn an empty amount into zero.
  return `${String(total).trim()}${currency ? ` ${currency}` : ''}`;
}

export function catalogSuggestionFor(card, row, index) {
  if (card?.catalog_matching?.status !== 'ready' || !Number.isInteger(index) || index < 0) return null;
  const saved = card.draft?.items?.[index];
  if (!saved || !['name','code','unit'].every(key => (saved[key] ?? '') === (row?.[key] ?? ''))) return null;
  const suggestion = card.catalog_matching.rows?.find?.(item => item?.line === index + 1);
  const query = String(row?.name ?? '');
  return suggestion?.query === query && ['exact','approximate','ambiguous','no_match','remembered'].includes(suggestion.status) ? suggestion : null;
}
export function massNumber(value) {
  if (value === null || value === undefined || typeof value === 'boolean') return null;
  const raw = String(value).trim().replace(',', '.');
  if (!raw) return null;
  const number = Number(raw);
  return Number.isFinite(number) && number > 0 ? number : null;
}
export function formatMass(value) {
  const number = massNumber(value);
  return number === null ? '' : String(Number(number.toFixed(3))).replace('.', ',');
}
export function catalogRecordFor(card, row, index, code) {
  if (!code) return null;
  const matched = card?.catalog_matching?.status === 'ready'
    ? card.catalog_matching.rows?.find?.(item => item?.line === index + 1) : null;
  if (matched?.selected?.code === code) return matched.selected;
  return candidateList(catalogSuggestionFor(card, row, index)).find(c => c.code === code) || null;
}
export function catalogMassLabel(record) {
  const gross = massNumber(record?.gross_mass);
  const net = massNumber(record?.net_mass);
  if (gross === null && net === null) return '';
  if (gross !== null && net !== null && gross !== net) return `брутто ${formatMass(gross)} кг / нетто ${formatMass(net)} кг`;
  return `${formatMass(gross ?? net)} кг`;
}
