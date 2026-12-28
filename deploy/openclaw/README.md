# OpenClaw для Сияй на Railway

Сборка шаблона [arjunkomath/openclaw-railway-template](https://github.com/arjunkomath/openclaw-railway-template) (MIT,
`LICENSE.upstream`) на закреплённом коммите с двумя изменениями:

- `patch.mjs` — закрывает дыру: шаблон добавлял токен шлюза к любому запросу из интернета и отдавал ссылку с токеном
  без пароля. Если исходник шаблона изменится, сборка упадёт.
- `configure-siyai.mjs` — при каждом старте добавляет агентов `siyai` и `siyai-staff` и MCP-сервер `sysai`.

## Запуск

1. Сервис Railway из этого репозитория, Root Directory `deploy/openclaw`, том `/data`, переменные `SETUP_PASSWORD` и
   `OPENCLAW_GATEWAY_TOKEN`.
2. `/setup` — ключ OpenRouter. Telegram здесь не подключать: аккаунтом Сияй управляет SYSAI.
3. Переменные `SYSAI_URL` и `SYSAI_AGENT_TOKEN` (токен агента из раздела «Агенты» SYSAI), перезапуск.
4. В SYSAI: вкладка «Сияй» → «Мозг: OpenClaw» — адрес сервиса, токен шлюза, агент SYSAI для MCP.

Для изменения кода нужен отдельный токен GitHub на сервере OpenClaw. Компьютеры офиса подключаются отдельно.
