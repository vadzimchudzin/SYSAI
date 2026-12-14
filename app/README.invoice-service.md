# Supplier invoice workspace

## Штатная установка через SYSAI

Агент «Снабжение» использует обработчик накладных на сервере, на котором зарегистрирован агент, если на этом сервере обработчик включён. Адрес и токен вводить не нужно. Отдельный запуск FastAPI для сотрудника не требуется. Нужна актуальная версия приложения. Состояние подключения видно в разделе «Накладные» в приложении.

«Установить» → открыть агент → «Все накладные» → «Загрузить фото» → выбрать смешанную пачку фото → дождаться автоматической группировки и распознавания → сверить накладные → подтвердить каждую → скачать выгрузку. При неоднозначности сначала подтвердите состав страниц. См. [работу с пачкой фото](../docs/supply-invoice-prototype.md#пачка-фото-и-несколько-страниц). Для загрузки выгрузки JSON в 1С нужна отдельная настроенная обработка 1С.

## Optional standalone service

The instructions below are for the separate FastAPI application, not for
onboarding an employee on a registered SYSAI server.
It stores originals and review cards in a private directory, reads an optional
catalog workbook, and produces generic CSV/JSON and a separate versioned JSON
package for configured 1C external processing. It does not update the catalog
or connect to 1C. None of these downloads is a ready-to-import 1C file.

## Run on this machine

From the repository root, install the invoice service dependencies in your Python environment:

```bash
python -m pip install -r requirements-invoice.txt
install -d -m 700 "$HOME/.sysai-invoice-workspace"
export INVOICE_STORAGE="$HOME/.sysai-invoice-workspace"
export INVOICE_CATALOG=/absolute/path/to/catalog.xlsx  # optional; original read-only
export INVOICE_LOCAL_DEV=1
python -m uvicorn app.invoice_service:create_from_env --factory \
  --host 127.0.0.1 --port 8085 --no-proxy-headers
```

Open `http://127.0.0.1:8085/`. The workspace accepts one JPEG or PNG per card
(up to 8 MiB and 20 megapixels). PDF and HEIC uploads are not supported. Keep the
storage directory outside the checkout; do not copy real photos into the repo.

`INVOICE_LOCAL_DEV=1` only allows unauthenticated access from a loopback peer
using a loopback hostname. Do not put this mode behind a proxy. For authenticated
access, unset `INVOICE_LOCAL_DEV` and provide a strong `INVOICE_TOKEN` through
your secret manager. The UI uses HTTP Basic (user `invoice`, password the token);
MCP uses that token as a Bearer credential. Use TLS off loopback. The token
protects one shared workspace; there are no separate user roles or tenants.

## Recognition modes

- **Default: off.** Upload and review work without recognition. Manually enter
  fields and line items in the review card.
- **Configured OpenRouter mode:** set `INVOICE_OCR_ENABLED=1` (or
  `INVOICE_OCR_MODE=openrouter`) and `INVOICE_SETTINGS_DATABASE_URL`.
  Recognition uses `vision_model` from the existing SYSAI settings, not a
  hard-coded model. Use a read-only PostgreSQL account with the permissions
  needed for settings and budget reads, or a read-only SQLite URI such as
  `sqlite:///file:/absolute/path/to/sysai.db?mode=ro&uri=true`. Provide
  `OPENROUTER_API_KEY` if the existing settings do not provide the key. The
  isolated worker reads the existing settings/budget but does not write usage
  records into SYSAI. Use a provider-side spend limit for this prototype.
- **Local alternative:** set `INVOICE_OCR_MODE=local` and install Tesseract
  with `rus` and `eng` language data (e.g. `tesseract-ocr-rus` and
  `tesseract-ocr-eng` on Debian). Local recognition returns unreviewed text and
  confidence warnings, not structured fields, and sends nothing off-machine.

Uploading alone never calls either recognizer. In OpenRouter mode the operator
must explicitly consent to sending the photos being recognized to OpenRouter.
Do not approve that transfer for documents you are not authorized to share.
An initial structured result may prefill and save a **new, unconfirmed** draft
with validation messages; it never overwrites a saved manual draft. Read the
original to verify every line and amount. Choose catalog matches manually from
up to four candidates. Save corrections, fix blocking validation errors, and
explicitly approve the saved revision before downloading. Every edit revokes
that revision’s approval. A selected catalog code must still exist and not be
conflicting at validation, approval, and export. If the selected code becomes
invalid, reselect a valid code or clear the selection and approve the corrected
revision. Unmatched lines can be exported without a catalog code. Selecting a
code confirms only the match; it does not establish the item's type as Material.

API clients send `material_id` with `material_status: "confirmed"` only after
an explicit selection. Omit both (or send null values) for unmatched lines;
`"needs_confirmation"` is also accepted without an ID. On read, use the
`validation.items` entries and `validation.issues` to distinguish currently
valid selections from raw saved values that need correction.

## API пакетов фото

Ниже пути сервиса относительно `/api/invoices`. Для штатного агента запросы идут через SYSAI с проверкой доступа; отдельный сервис сотруднику настраивать не нужно. В автономном режиме для автоматической группировки требуется OpenRouter: локальный Tesseract не группирует страницы и не формирует структурированные товарные строки.

1. **Сохранить оригиналы:** `POST /batches` с `multipart/form-data`, по одной файловой части `pages` на фото в порядке выбора. Допускается 1–20 фото JPEG/PNG, до 8 МиБ на фото и 64 МиБ на пакет. Ответ `201` для нового пакета содержит `batch_id`, `status: "uploaded"` и метаданные страниц. Загрузка не вызывает провайдера. Необязательный `Idempotency-Key` позволяет повторить ту же загрузку; другое содержимое с тем же ключом даёт `409`.
2. **Запустить обработку:** `POST /batches/{batch_id}/recognize` с `{"recognize":true,"allow_external":true}`. `allow_external: true` обязателен при внешнем распознавании и передаётся только после согласия оператора. Принятая фоновая работа возвращает `202`. Повтор запроса для уже выполняющейся обработки не запускает вторую работу; для `completed` или `needs_confirmation` возвращается текущее состояние (`200`).
3. **Опросить состояние:** `GET /batches/{batch_id}`. Помимо `uploaded` и `running`, возможны `needs_confirmation`, `completed`, `partial` и `failed`. `groups` содержит состав и состояние групп; `invoice_id` у завершённой группы указывает на карточку для сверки. `GET /batches/{batch_id}/original/{page_index}` отдаёт оригинал по индексу с нуля. Список: `GET /batches`, пагинация через `after_batch_id` из `next_after_batch_id`.
4. **Подтвердить неоднозначный состав:** при `needs_confirmation` проверьте `groups`, `uncertain`, `duplicates` и оригиналы. Отправьте `POST /batches/{batch_id}/confirm` с полным распределением, например `{"groups":[[0,2],[1]]}`. Каждая страница входит только в одну группу; пропустить можно только отмеченный дубликат, если его исходная страница включена. Лимит группы — 5 страниц и 24 МиБ. Подтверждение возвращает `uploaded` и само не запускает обработку: снова отправьте `/recognize` с согласия оператора и продолжите опрос.
5. **Сверить результат:** повтор `/recognize` для незавершённого пакета сохраняет готовые группы и повторяет незавершённую работу без загрузки фото. `completed` означает готовность черновиков к сверке, а не одобрение для выгрузки. Исправьте ошибки в каждой карточке и отдельно подтвердите её сохранённую версию перед скачиванием.

### Повторная сверка чисел по оригиналам

В штатном сервисе с OpenRouter для одно- или многостраничной группы из пакета возможен не более чем один дополнительный запрос после первого распознавания. Он выполняется только при подходящих блокирующих арифметических расхождениях (например, в сумме строки, НДС или итогах) и наличии привязки строк к страницам. Модель перечитывает существующие числовые ячейки с оригиналов, а не подставляет вычисленные или отсутствующие значения. Исправления принимаются, только если устраняют часть блокирующих ошибок без появления новых. Иначе используется первый результат.

Карточка сохраняет исходные `ocr_original_suggestion` и `ocr_original_validation`, если предпринята перепроверка. Для принятых изменений `ocr_recheck.changes` содержит поле, строку, страницу, предыдущее значение и `printed` — строку, которую модель прочитала на фото. Это не подтверждение точности. Даже после исправлений черновик остаётся непроверенным и не одобряется автоматически: перед выгрузкой оператор сверяет его с оригиналами и подтверждает сохранённую версию.

## Package for 1C external processing (setup required)

After verifying and explicitly approving a saved revision, choose **Скачать пакет
для обработки 1С (.json)**. The `exchange1c` download is separate from generic
JSON/CSV. Its exchange ID identifies the document and the approved revision and
is unchanged when the same revision is downloaded again. Editing the draft
requires a new approval and creates a different exchange ID. When a catalog
selection no longer validates, the package cannot be downloaded until every
line has a valid selected catalog code and the corrected draft is approved.
An approved draft with unmatched lines can still use generic JSON/CSV.

The package is input for a separately built and configured external 1C
processing module. It is not an `.epf`, not a native 1C import, and does not
create, update, or post documents. For the integration sources and hand-off
instructions, see [`integrations/1c`](../integrations/1c). Build the external
processor and map and verify fields and reference data for the intended 1C
configuration in a test database before any operational use. A selected catalog
code is not a confirmation of item type or a guarantee of a match in that 1C
configuration.

## MCP and tests

The stateless `/mcp` endpoint accepts JSON-RPC POSTs (`initialize`, `tools/list`,
`tools/call`). The tools are `catalog_lookup(query)`, `draft_read(document_id)`,
`draft_validate(document_id)`, and `draft_export(document_id, revision, format)`.
Export supports `json`, `csv`, or `exchange1c` and returns UTF-8 contents of an
already approved revision. The HTTP download uses the same format values in
`GET /api/invoices/{document_id}/export?revision=…&format=…`. Upload, recognition, correcting and approving are workspace actions.

```bash
python -m pytest -q tests/test_invoice_service.py
```

Service tests generate synthetic photos/catalogs and use mocked recognition.
They do not call OpenRouter or use production data.
