# Hindsight — общая память агентов

Сервис `sysai-memory` на Hostless собирается из этого Dockerfile (образ `hindsight-api:1.3.0-slim`, порт 8888).
Агенты к нему напрямую не ходят: только через SYSAI (`/v1/memory/*`), который проверяет токен агента,
ведёт журнал в своей базе и отвечает из журнала, если Hindsight недоступен.

Переменные окружения приложения на Hostless:

| Переменная | Значение |
|---|---|
| `HINDSIGHT_API_DATABASE_URL` | Neon, база `hindsight` (прямое подключение, без `-pooler`), расширения `vector`, `pg_trgm` |
| `HINDSIGHT_API_DB_POOL_MIN_SIZE` / `_MAX_SIZE` | `1` / `10` |
| `HINDSIGHT_API_LLM_PROVIDER` | `openai` |
| `HINDSIGHT_API_LLM_BASE_URL` | `https://<SYSAI>/v1` |
| `HINDSIGHT_API_LLM_API_KEY` | токен агента `sysai-memory` |
| `HINDSIGHT_API_LLM_MODEL` | `sysai/cheap` |
| `HINDSIGHT_API_LLM_EXTRA_BODY` | `{"sysai": {"role": "memory"}}` — расходы памяти отдельной строкой |
| `HINDSIGHT_API_LLM_MAX_CONCURRENT` | `2` |
| `HINDSIGHT_API_EMBEDDINGS_PROVIDER` | `openai`, `..._OPENAI_BASE_URL` / `_API_KEY` как у LLM, `..._OPENAI_MODEL` = `sysai/embed` |
| `HINDSIGHT_API_RERANKER_PROVIDER` | `rrf` |
| `HINDSIGHT_API_TENANT_EXTENSION` | `hindsight_api.extensions.builtin.tenant:ApiKeyTenantExtension` |
| `HINDSIGHT_API_TENANT_API_KEY` | общий секрет; в SYSAI он же — `SYSAI_MEMORY_KEY` |
| `HINDSIGHT_API_LLM_OUTPUT_LANGUAGE` | `Russian` |
