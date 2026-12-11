# Проверка пакета Сияй

## Финальная проверка

На окончательном локальном коде выполнен единый прогон **762 автоматических тестов в 41 файле**: все прошли. Единственное предупреждение — устаревающий alias AnyIO в зависимости Starlette TestClient, не ошибка продукта.

Проверялись:

- модельные проверки и детерминированное подтверждение поручений, контекст подразделений и права;
- настройки характера, роль ИИ-сотрудницы, аудит, актуальность форм и повторное открытие;
- очередь, пустые ответы, отдельные реакции, повторные попытки, длинные Unicode-сообщения и вложения;
- память чатов, ограничение контекста и принадлежность метрик;
- уведомления кабинета, подтверждения и защита от дублей;
- инициативные диалоги, отказ получателя, тихие часы, лимиты, валидация и известная отсрочка до отправки;
- истории SYSAT.BY, фильтрация источника, долговечная защита от дублей, остановка и быстрый перезапуск;
- извлечение и проверка задач совещаний, расшифровка, сроки и дубли;
- смежные проверки голоса, стиля и сетевого агента.

Среда: Python 3.13, временная SQLite, фиктивные внешние сервисы. Прогон не выполнял реальные Telegram-рассылки, истории или вызовы модели.

## Воспроизведение

Из корня репозитория с установленными зависимостями:

```bash
python -m pytest -q \
 tests/test_agent_checks.py tests/test_agent_department_context.py tests/test_agent_skills.py \
 tests/test_ai_employee_v2.py tests/test_ai_mode.py tests/test_ai_profile_qa.py \
 tests/test_ai_reports.py tests/test_ai_runtime.py tests/test_ai_runtime_delivery.py \
 tests/test_dialog_memory.py tests/test_communication_metrics.py tests/test_memory.py \
 tests/test_net_agent_update.py tests/test_net_agents.py tests/test_net_memory.py \
 tests/test_panel_notifications.py tests/test_review_drafts.py tests/test_siyai_autonomy_ui.py \
 tests/test_siyai_brain.py tests/test_siyai_confirm.py tests/test_siyai_needs.py \
 tests/test_siyai_openclaw.py tests/test_siyai_proactive.py tests/test_siyai_stories.py \
 tests/test_siyai_talk.py tests/test_voice_memory.py tests/test_analysis.py \
 tests/test_chat_orders.py tests/test_meeting_evidence_guard.py \
 tests/test_hub_seed_plc_choice_style.py tests/test_hub_seed_plc_style.py \
 tests/test_llm_transcription.py tests/test_report_style_options.py tests/test_silence_style.py \
 tests/test_transcribe_accuracy.py tests/test_transcribe_alignment.py tests/test_transcribe_merge.py \
 tests/test_transcribe_stt.py tests/test_transcript_edit.py tests/test_transcript_sections.py \
 tests/test_transcription.py
```

Также прошли компиляция Python-модулей и `git diff --check`. Проверка файлов пакета не обнаружила переданных секретов или ключей из файла доступов.

## Ограничения

Это не полный прогон всех модулей SYSAI и не проверка production. Не проверены конкурентные блокировки PostgreSQL, реальные Stories, инициативные сообщения и скорость внешней модели. Локальные автоматические тесты не доказывают безошибочное семантическое понимание произвольных совещаний и мемов.

В действовавшем сервисе пользователь отдельно подтвердил доставку двух обычных ответов Вадиму после исправления Telegram-контакта. Это не проверка развёртывания данного пакета.
