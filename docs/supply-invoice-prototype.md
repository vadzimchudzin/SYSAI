# Supply department invoice prototype

## What changes in SYS AI

The desktop agent has a separate **Supply** workspace, selected from the installed department’s signed capabilities.
Supply replaces Projects with invoice queues and a nomenclature lookup. The
right pane offers Original, Document card and Canvas. Chat stays in the center;
the document pane can be expanded deliberately. Contextual question buttons
insert the selected document/line into the composer rather than claiming an
agent has already processed it.

The Swarm controls move out of the composer into agent settings for all
permitted profiles. This does not remove Swarm functionality.

## Standalone backend

The optional standalone deployment runs `app.invoice_service` as a separate
FastAPI application. It does not create departments or change existing
organization, PLC or Siyai data. The hosted SYSAI integration is described below.

It provides private JPEG/PNG originals, revision-bound draft editing, catalog
lookup (up to four candidates), arithmetic checks, explicit approval, and
generic JSON/CSV downloads and a versioned JSON handoff for a separately configured 1C processor. Changes revoke approval. Saved catalog selections
require an explicit confirmed status and an unambiguous existing catalog code.
Confirming a catalog match does not establish the separate Material type flag.

Photo recognition starts automatically after desktop upload. Before the first external recognition, the desktop asks for consent scoped to the installed agent and workspace. Each external recognition request still explicitly carries that permission. OpenRouter reads the existing `vision_model` setting. The optional Tesseract adapter is text-only. Neither
recognizer makes a draft approved. Real model accuracy has not been measured.

The optional standalone service has its own authenticated MCP endpoint. The
registered Supply agent instead receives the hosted department tools through
its signed configuration; the employee does not configure MCP separately.

## Штатная установка через SYSAI

Для агента «Снабжение», зарегистрированного на сервере SYSAI с включённым обработчиком накладных, подключение автоматическое: сотруднику не нужно указывать адрес сервиса, токен или переменные окружения. Сервер проверяет доступ агента. Если обработчик недоступен, обратитесь к администратору. Нужна актуальная версия приложения. Состояние подключения видно в разделе «Накладные» в приложении.

### Основной сценарий: из чата

1. В строке ввода нажмите **«Новая накладная»**. Выберите фотографии: окно подставит запрос на обработку, который можно дополнить перед отправкой. Можно также прикрепить фото к обычному сообщению и написать, например: «Создай накладную и сопоставь товары с каталогом».
2. Отправьте сообщение. Окно сохранит фото и, если распознавание настроено, запустит его автоматически после согласия. В чате видны ход обработки и ссылки на пакет и карточки. Если программа не уверена, к какой накладной относится страница, проверьте и подтвердите группы.
3. Откройте карточку из чата, чтобы сверить результат с оригиналами. В блоке **«Масса и грузовые места»** раскрываются масса брутто и нетто с исходными единицами, без пересчёта, и количество мест. Другие раскрывающиеся блоки показывают, например, перевозчика, водителя, адреса и подписи. Отсутствующие данные не нужно додумывать.
4. После распознавания агент может прочитать черновик, ответить в том же чате и предложить коды из каталога отдела. Даже единственного точного кандидата нужно **подтвердить в карточке**. Если каталог не подключён или совпадения нет, код остаётся невыбранным. Можно попросить явно исправить поле существующего неутверждённого черновика, например указать новую массу и водителя. Правки применяются к актуальной сохранённой версии; агент не утверждает и не выгружает накладную за пользователя.

**«Все накладные» → «Загрузить фото»** остаётся альтернативой для загрузки вне чата. Перед выгрузкой сверяйте и подтверждайте сохранённые карточки вручную.

### Пачка фото и несколько страниц

Выберите вместе фото разных ТТН/ТН и их приложений. Заранее сортировать страницы или включать объединение не нужно: ИИ предлагает состав каждой накладной. При неоднозначности откройте оригиналы, проверьте и при необходимости измените распределение страниц, затем подтвердите состав. Это отдельный шаг, не заменяющий подтверждение накладной перед выгрузкой.

Фото сначала сохраняются без обращения к OpenRouter. Перед первой внешней отправкой агент запрашивает согласие и запоминает его для текущего подключения, если доступно локальное хранилище. Если согласие не дано, фото остаются в пакете. При доступном распознавании отдельный запуск после обычной загрузки не нужен.

Для каждой группы формируется черновик с единой таблицей фактических товаров из накладной и приложений. Сводные строки вроде «Товары согласно приложению» и итоги не должны учитываться как позиции. Сверьте таблицу, суммы и предупреждения с оригиналами: распознавание может ошибаться. Исправьте блокирующие ошибки и подтвердите сохранённый черновик перед выгрузкой.

Если проверка черновика из пакета выявит арифметические расхождения, штатный сервис может один раз перечитать спорные числа по исходным фото. Если ошибок не стало меньше или перепроверка не удалась, остаётся результат первого прохода. Даже исправленный черновик нужно сверить с оригиналом и подтвердить вручную.

Лимиты: JPEG/PNG, до 20 фото и 64 МиБ на пакет, до 8 МиБ на фото; до 5 страниц и 24 МиБ на одну накладную. При частичном результате готовые карточки доступны для сверки. Если извлечение данных неполное, черновик и оригиналы остаются доступны, но такая карточка не считается готовой. Обработку незавершённых групп можно повторить без повторной загрузки; повтор не должен перезаписывать ручные правки. [Контракт API пакетов](../app/README.invoice-service.md#api-пакетов-фото).

## Optional standalone setup

The standalone prototype is for local development or an isolated deployment,
not a prerequisite for installing the registered department agent. See
[standalone service setup](../app/README.invoice-service.md).

## Boundaries

- JSON/CSV are generic exports, **not verified 1C import files**.
- No live 1C connection, posting, or production deployment is included. The 1C processing source is a fail-closed scaffold, not a compiled `.epf`.
- JPEG/PNG only. PDF and HEIC ingestion are not implemented in the service.
- Export history is current-window only and labeled accordingly.
- Catalog and invoice originals are external private files, not included here.
- The standalone service token protects one shared workspace, not a multi-tenant role model.
- Phone capture, duplicate-invoice detection, persistent mapping memory and a full edit audit are future work, not features of this prototype.

## Verification

For the schema checks, install `pip install -r requirements-invoice-dev.txt`.

Root independently ran:

```sh
python -m pytest -q tests/test_invoice_catalog.py tests/test_invoice_draft.py \
  tests/test_invoice_ocr.py tests/test_invoice_vision.py \
  tests/test_invoice_service.py tests/test_invoice_exchange.py \
  tests/test_invoice_exchange_audit.py tests/test_doc_intake.py
# 117 passed
node --test agents/desktop/test/*.test.js
# 192 passed, 7 skipped
```

Native Electron exercised synthetic upload, mocked recognition, editing,
manual catalog selection, approval, JSON/CSV export and reopening against the
authenticated local service. No production account or real document was sent to
OpenRouter. Live OpenRouter, PostgreSQL settings access and actual 1C imports
remain unverified.

## Synthetic local previews

These screenshots show test documents, not production data or live 1C.

![Sidebar, chat and document card together (local agent offline)](images/supply/chat-and-document.png)

![Original alongside the editable document card](images/supply/document-card.png)

![Supply processing canvas](images/supply/workflow-canvas.png)

## External 1C processing handoff

After approval and confirmed, valid catalog selections on every line, download
**«Для обработки 1С»**. This is `sysai.invoice.exchange` v1 JSON, not a compiled
processing file or a native import format. Same-revision retries share an
exchange ID; the source document identity stays stable across revisions.

[1C source and build instructions](../integrations/1c/README.md) include managed
form/object BSL modules, a schema and a synthetic example. They need a 1C
specialist to map the actual configuration, implement persistent duplicate
protection and Material-type checks, compile an `.epf`, and test it on a copy of
the target base. Creation is deliberately blocked until that work is complete.
No guessed configuration names, automatic writes on opening, posting, or direct
base-file edits are included. Changed revisions require manual review, not a
second document.
