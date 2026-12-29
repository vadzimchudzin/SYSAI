// Что показать на карточке накладной: следующий шаг и какие поля скрыты. Без DOM, чтобы проверять тестами.
export const STEPS = Object.freeze(['Загружено', 'Сверить', 'Подтвердить', 'В 1С']);

// Один следующий шаг: index — где человек сейчас (STEPS), action — что делает главная кнопка (null — кнопки нет).
export function nextStep({ pending, dirty, approved, validated, errors }) {
  if (pending) return { index: 0, action: null, label: '', hint: 'Идёт распознавание, подождите.' };
  if (dirty) return { index: 1, action: 'save', label: 'Сохранить исправления', hint: 'Есть несохранённые правки.' };
  if (approved) return { index: 3, action: 'export', label: 'Выгрузить', hint: 'Накладная подтверждена.' };
  if (!validated) return { index: 1, action: 'validate', label: 'Проверить', hint: 'Накладная ещё не проверена.' };
  if (errors) return { index: 1, action: 'issues', label: `Показать ошибки (${errors})`, hint: 'Исправьте ошибки по фото.' };
  return { index: 2, action: 'approve', label: 'Всё верно, подтвердить', hint: 'Сверьте поля с фото.' };
}

export const emptyFieldSettings = () => ({ header: [], items: [], onlyFilled: false });

export function parseFieldSettings(value) {
  try {
    const data = JSON.parse(value);
    const list = (v) => Array.isArray(v) ? v.filter(k => typeof k === 'string') : [];
    return { header: list(data.header), items: list(data.items), onlyFilled: data.onlyFilled === true };
  } catch { return emptyFieldSettings(); }
}

// Поле с ошибкой или сомнительным значением не прячется никогда.
export function fieldHidden(settings, scope, key, value, flagged) {
  if (flagged) return false;
  if (settings[scope].includes(key)) return true;
  return settings.onlyFilled && (value === undefined || value === null || String(value).trim() === '');
}
