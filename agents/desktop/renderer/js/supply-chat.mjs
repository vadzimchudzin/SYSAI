export const NEW_INVOICE = 'Обработай фото и создай накладную';
export const batchId = value => typeof value === 'string' && /^[a-f0-9]{32}$/.test(value);

// Deliberately narrow: questions about invoices and ordinary photo messages
// still follow the usual agent attachment pipeline.
export function invoiceRequest(workspace, text, files) {
  if (workspace !== 'supply' || !files?.length) return false;
  const words = String(text).toLowerCase();
  if (/^(?:подскажи[, ]+)?как\s|^how\s/.test(words)) return false;
  if (invoicePhotoSelection(files) && /^(?:распозна(?:й|йте)|обработ(?:ай|айте)|(?:please\s+)?(?:recognize|process))(?:\s+(?:эти\s+)?(?:фото|снимки)|\s+(?:these\s+)?(?:photos|images))?[.!]?$/i.test(words.trim())) return true;
  return /накладн[а-яё]*|(?:^|[^а-яё])тт?н(?=$|[^а-яё])|\binvoices?\b/.test(words) &&
    /созда(?:й|ть|йте|дим|ние)|оформ(?:и|ить|ите|ление)|обработ(?:ай|ать|айте|ка)|распозна(?:й|ть|йте|вание)|сдела(?:й|ть|йте)|завед(?:и|ите)|заполн(?:и|ить|ите)|разбер(?:и|ите)|сформиру(?:й|йте)|\b(?:create|process|extract)\b/.test(words);
}

export function invoicePhotoSelection(files) {
  return files.length <= 20 && files.every(path => typeof path === 'string' && /\.(?:jpe?g|png)$/i.test(path));
}

// Keep retry state only in memory; the journal retains just the durable batch
// reference. A retry with an uncertain upload outcome sends the same key/order.
export function makeInvoiceJob(paths, uploadKey) {
  return { paths: [...paths], uploadKey, phase: 'queued', scope: null, id: '' };
}

export async function saveChatInvoice(view, job, changed) {
  if (job.active || job.id || !job.paths?.length) return;
  job.active = true;
  const phase = (value, detail = '') => {
    job.phase = value; job.detail = detail; changed();
  };
  try {
    phase('connecting');
    if (view.status !== 'connected') await view.refresh();
    if (view.status !== 'connected' || !view.scope || view.busy || view.batchRunning) {
      phase('upload_error', 'Проверьте подключение к накладным и повторите сохранение.'); return;
    }
    const scope = view.scope;
    if (job.scope && job.scope !== scope) {
      job.paths = null;
      phase('cancelled', 'Подключение изменилось. Прикрепите фото заново в нужном рабочем пространстве.'); return;
    }
    job.scope = scope;
    await view.saveChatPaths(job, phase, changed);
  } catch {
    phase('upload_error', 'Не удалось подтвердить сохранение. Повтор не создаст копию пакета.');
  } finally { job.active = false; changed(); }
}

export function cancelChatInvoice(job) {
  if (job.active || job.id || job.phase !== 'upload_error') return false;
  job.paths = null;
  job.phase = 'cancelled';
  job.detail = 'Повтор отменён. Если фото успели сохраниться, пакет останется в списке накладных.';
  return true;
}

// Decide at the point of dispatch, not at upload: retries, review and repeated
// polling all converge on the same in-memory continuation. Reopening a chat is
// a read-only operation and never automatically sends an older instruction.
export function invoiceTurnReady(job, batch, scope) {
  return !!(job?.instruction && !job.turn && job.scope && job.scope === scope &&
    job.id === batch?.batch_id && ['completed', 'partial', 'failed'].includes(batch.status));
}

// References only. Card fields, original images, and the service credentials
// stay outside the prompt. The tool server checks the agent's current access.
export function batchPromptContext(id) {
  return batchId(id) ? `SYSAI_INVOICE_BATCH_ID=${id}\nПакет фото накладных из этого разговора: ${id}. Если вопрос относится к пакету, проверь его состояние через batch_read({batch_id}) и карточку через draft_read({document_id}): document_id возьми из groups ответа batch_read, ревизию и номера строк — из draft_read. Каталог проверяй сам через catalog_status({}) и не спрашивай пользователя, есть ли он. При статусе ready сам вызови draft_catalog_match({document_id, revision, line_number}) для каждой несопоставленной строки каждой карточки и покажи всех предложенных кандидатов на выбор в карточке; не спрашивай у пользователя ID документа, номер строки или разрешение на сверку. Только явно запрошенные исправления: draft_edit({document_id, revision, header, lines: [{line_number, fields}], delete_lines: [номера], add_lines: [{name, ...}]}), включай только то, что меняется. Добавленной строке нужен выбор кода в карточке, иначе накладная не попадёт в 1С. Не подтверждай и не выгружай накладную. Не считай распознавание, выбор кода или сверку завершёнными без подтверждения; при недоступном инструменте сообщи об этом.` : '';
}
