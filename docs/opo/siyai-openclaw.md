# Сияй с мозгом OpenClaw

OpenClaw думает за Сияй на своём сервере. SYSAI остаётся её телом: Telegram-аккаунт, права людей, проверки и
одобрения действий, тихие часы. Если OpenClaw не ответил, отвечает встроенный мозг — она не замолкает.

## Как идёт сообщение

1. Человек пишет Сияй в Telegram → `agent.py` собирает контекст (права, день, недоделанное, портрет, разговор).
2. Включён «Мозг: OpenClaw» → SYSAI открывает билет сообщения (15 минут) и шлёт в шлюз OpenClaw
   `POST /v1/chat/completions` (`model: openclaw/<агент>`, `user: sysai-<чат>` — своя сессия на каждый чат).
3. OpenClaw ходит в MCP-сервер SYSAI (`/mcp`) с этим билетом:
   - `siyai_context` — контекст, `siyai_skills` — что можно этому человеку;
   - `siyai_act` — заказать действие: проверяется как действие встроенного мозга и выполняется после ответа;
   - `siyai_recall` — старое в переписке, `siyai_remember` — портрет человека;
   - `siyai_say` — написать сотруднику первой (тихие часы и лимит соблюдаются);
   - и все обычные инструменты сети: люди, отделы, файлы, хаб, команда агентов (a2a_*).
4. Текст ответа OpenClaw уходит человеку как её сообщение; заказанные действия выполняет SYSAI.

Права: инструменты о человеке работают только с билетом его сообщения, поэтому у мозга не больше прав, чем у того,
кто пишет. Инструменты `siyai_*` видит только один агент SYSAI — выбранный на вкладке Сияй.

## Настройка

На сервере OpenClaw (`openclaw.json`):

```json5
{
  gateway: {
    auth: { mode: "token", token: "${OPENCLAW_GATEWAY_TOKEN}" },
    http: { endpoints: { chatCompletions: { enabled: true } } },
  },
  agents: { entries: { siyai: {}, "siyai-staff": { tools: { allow: ["sysai__siyai_context", "sysai__siyai_skills",
    "sysai__siyai_act", "sysai__siyai_recall", "sysai__siyai_remember"] } } } },
  tools: { toolSearch: false },
  mcp: {
    servers: {
      sysai: {
        url: "https://<адрес SYSAI>/mcp",
        transport: "streamable-http",
        headers: { Authorization: "Bearer ${SYSAI_AGENT_TOKEN}" },
        requestTimeoutMs: 60000,
      },
    },
  },
}
```

В SYSAI:

1. «Агенты» → новый агент (например `siyai-brain`, harness `openclaw`), код подключения → токен агента
   (`SYSAI_AGENT_TOKEN` на сервере OpenClaw).
2. Вкладка «Сияй» → «Мозг: OpenClaw»: адрес шлюза, агент OpenClaw (`siyai`), токен шлюза, агент SYSAI для MCP,
   «Включён» → «Сохранить».

Токен шлюза хранится зашифрованным и в браузер не уходит. Шлюз держите за HTTPS: токен OpenClaw — это права владельца.

## Два мозга и права

| Кто пишет | Агент OpenClaw | Что у него есть |
|---|---|---|
| Директор, админ, проверяющий | `siyai` | все инструменты OpenClaw и SYSAI |
| Все остальные | `siyai-staff` | только `siyai_context`, `siyai_skills`, `siyai_act`, `siyai_recall`, `siyai_remember` |

Галочка «Проверяющий — полный доступ, как у директора» (вкладка «Сияй», выключена) даёт проверяющему права директора.

## Что она делает из чата (`app/siyai_admin.py`)

- директор и проверяющий: добавить сотрудника, дать доступ, выложить историю (до трёх в сутки);
- только директор: включить или выключить навык, завести вход в кабинет (пароль уходит сотруднику в Telegram, мимо
  модели), сменить модель уровня;
- сотрудник: попросить доступ себе или документ из библиотеки — решает проверяющий.

Готовый сервер OpenClaw для Railway — [deploy/openclaw](../../deploy/openclaw/README.md).
