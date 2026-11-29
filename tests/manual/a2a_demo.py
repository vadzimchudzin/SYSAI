"""ДемоСИ для сквозной проверки команды агентов (A2A): временная база, отдел ОПО с семью агентами и одна миссия в
работе. Для `tests/manual/a2a_e2e.js` (пустая база — `A2A_DEMO_BARE=1`) и для скринов страницы и окна.

    SYSAI_TESTING=1 ... python tests/manual/a2a_demo.py          # http://127.0.0.1:8099, логин sysai / pw
    A2A_DEMO_BARE=1 python tests/manual/a2a_demo.py              # только люди и агенты, без миссии (для E2E)

Каталог данных — временный (DATA_DIR), база — `demo.db` в нём, токены агентов — `A2A_TOKENS` (по умолчанию
`<каталог>/tokens.json`). Настоящий SYSAI не затрагивается."""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, ROOT)

tmp = tempfile.mkdtemp(prefix="a2a_demo_")
os.environ.update(SYSAI_TESTING="1", DATA_DIR=tmp, DATABASE_URL=f"sqlite:///{tmp}/demo.db", ADMIN_USERNAME="sysai",
                  ADMIN_PASSWORD="pw", SECRET_KEY="demo-secret", OPENROUTER_API_KEY="", TELEGRAM_BOT_TOKEN="",
                  TELEGRAM_WEBHOOK_SECRET="hook")

from app import db, settings_store  # noqa: E402

db.init_db()
from app.main import app  # noqa: E402,F401  (создаёт администратора)
from app.db import Department, SessionLocal, User  # noqa: E402
from app.net import a2a, agents  # noqa: E402
from app.net.models import NetA2APersona  # noqa: E402

settings_store.set_many({"agents_on": True, "openrouter_api_key": "demo"})
with SessionLocal() as s:
    opo = Department(name="ОПО")
    s.add(opo)
    s.commit()
    dept = opo.id

people = [("vadim", "Вадим Чудин"), ("irina", "Ирина Ковалёва"), ("algerd", "Альгерд Лис"), ("dmitry", "Дмитрий Орлов"),
          ("sergey", "Сергей Белый"), ("olga", "Ольга Ветрова"), ("pavel", "Павел Громов")]
ctx, tokens = {}, {}
for key, display in people:
    with SessionLocal() as s:
        u = User(username=key, display_name=display, password_hash="x", role="user", status="approved")
        s.add(u)
        s.commit()
        uid = u.id
    agent = agents.create(uid, f"opo-{key}", dept, None, "hermes", "", by="demo")
    code = agents.issue_code(agent.id)
    _, token = agents.exchange(code, host=f"PC-{key}", harness="hermes", versions={})
    ctx[key] = agents.authenticate(token)
    tokens[key] = token
    a2a.poll(ctx[key], {"ready": True, "owner_idle": 3600})

with SessionLocal() as s:
    for row in s.query(NetA2APersona):
        row.traits = {**a2a.default_traits(row.agent_id), "helpful": 0.85}
    s.commit()
# Ольга за компьютером, Павла хозяин не отпускает в команду — на схеме видно оба состояния
a2a.poll(ctx["olga"], {"ready": True, "owner_idle": 20, "busy": True})
with SessionLocal() as s:
    row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == ctx["pavel"].agent_id).one()
    row.lend = False
    s.commit()

if not os.environ.get("A2A_DEMO_BARE"):
    got = a2a.ask_help(ctx["vadim"], "Проект элеватора Благовещенск целиком",
                       "ТЗ и Э3 → спецификация → программа Machine Expert → экраны cMT3072X",
                       ["plc-kit", "ebpro-project"], count=3)
    names = {"irina": "Ирина", "algerd": "Альгерд", "dmitry": "Дмитрий", "sergey": "Сергей"}
    for key in names:
        box = a2a.poll(ctx[key], {"ready": True, "owner_idle": 3600})
        if box["member"] and box["member"]["state"] == "invited":
            a2a.join(ctx[key], box["member"]["id"])
    working = [k for k in names if a2a.poll(ctx[k], {"owner_idle": 3600})["member"]]
    if len(working) >= 2:
        first, second = working[0], working[1]
        t1 = a2a.assign(ctx["vadim"], names[first], "Спецификация по Э3, листы 1–7",
                        "96 сигналов, сверка с перечнем механизмов")
        t2 = a2a.assign(ctx["vadim"], names[second], "FB насосов и задвижек", "по паку ОПО")
        a2a.report(ctx[first], t1["task_id"], "work",
                   "Листы 1–3 готовы: 41 сигнал. У Н3 нет «авария ПЧ» — в ТЗ п.4.2 он есть")
        a2a.doing(ctx[first], "▸ files_read: Э3 лист 4 — задвижки З1–З6")
        a2a.note(ctx[first], "Датчики уровня на объекте — 4–20 мА, не 0–10 В (ТЗ п.3.1)")
        a2a.ask_help(ctx[second], "Проверить адреса модулей TM3", count=1)
        for key in names:
            box = a2a.poll(ctx[key], {"owner_idle": 3600})
            if box["member"] and box["member"]["state"] == "invited":
                a2a.join(ctx[key], box["member"]["id"])
                a2a.assign(ctx[second], names[key], "Адреса TM3 по Э3 лист 7")
                a2a.doing(ctx[key], "Сверяю TM3DI16 / TM3DQ16 с перечнем")
        a2a.report(ctx[second], t2["task_id"], "work", "FB_Pump готов, FB_Valve в работе", swarm=True)
        a2a.doing(ctx[second], "▸ plc_project_build: FB_Valve")
        a2a.status(ctx["vadim"], ask=True)

port = int(os.environ.get("A2A_DEMO_PORT") or 8099)
tokens_path = os.environ.get("A2A_TOKENS") or os.path.join(tmp, "tokens.json")
open(tokens_path, "w").write(json.dumps(tokens))
print(f"demo ready {tmp}\ntokens {tokens_path}\nhttp://127.0.0.1:{port}/  (sysai / pw)", flush=True)

import uvicorn  # noqa: E402

uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
