"""A demo board for the A2A map: a department ОПО of seven agents, one joint work with a tree, real-looking traffic to
every service, some of it fresh — then the page is served on http://127.0.0.1:8765 (login sysai / pw).

    python tests/manual/a2a_poster_demo.py            # serve until Ctrl+C
    python tests/manual/a2a_poster_demo.py --shot out.png   # serve, take a screenshot with Playwright, exit

Only for looking at the page: it builds a throwaway SQLite base in a temporary folder."""
import datetime as dt
import os
import random
import sys
import tempfile
import threading
import time

_tmp = tempfile.mkdtemp(prefix="sysai_a2a_demo_")
os.environ.update(SYSAI_TESTING="1", DATA_DIR=_tmp, DATABASE_URL=f"sqlite:///{_tmp}/demo.db", ADMIN_USERNAME="SYSAI",
                  ADMIN_PASSWORD="pw", SECRET_KEY="demo", OPENROUTER_API_KEY="", TELEGRAM_BOT_TOKEN="",
                  TELEGRAM_WEBHOOK_SECRET="hook")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app import db, settings_store  # noqa: E402

PEOPLE = (("vadim", "Вадим Чудин"), ("irina", "Ирина Ковалёва"), ("algerd", "Альгерд Лис"), ("sergey", "Сергей Белый"),
          ("dmitry", "Дмитрий Орлов"), ("olga", "Ольга Миронова"), ("pavel", "Павел Гринь"))


def seed():
    from app.db import Department, SessionLocal, User, now
    from app.net import a2a, agents, journal
    from app.net.models import NetA2APersona, NetMemory, NetSpend
    db.init_db()
    settings_store.set_many({"agents_on": True, "openrouter_api_key": "demo"})
    with SessionLocal() as s:
        opo = Department(name="ОПО")
        s.add(opo)
        s.commit()
        dept = opo.id
    team = {}
    for key, display in PEOPLE:
        with SessionLocal() as s:
            u = User(username=key, display_name=display, password_hash="x", role="user", status="approved")
            s.add(u)
            s.commit()
            uid = u.id
        agent = agents.create(uid, f"opo-{key}", dept, None, "hermes", "", by="demo")
        _, token = agents.exchange(agents.issue_code(agent.id), host=f"PC-{key}", harness="hermes", versions={})
        team[key] = {"id": agent.id, "ctx": agents.authenticate(token)}
    for key, v in team.items():
        a2a.poll(v["ctx"], {"ready": True, "busy": False, "owner_idle": 5 if key in ("olga",) else 3600})
    with SessionLocal() as s:
        for row in s.query(NetA2APersona):
            row.traits = {"helpful": 0.85, "curious": 0.7, "careful": 0.5, "social": 0.6, "stamina": 0.9}
        s.commit()
    got = a2a.ask_help(team["vadim"]["ctx"], "Проект элеватора Благовещенск целиком",
                       "ТЗ и Э3 → спецификация → Machine Expert → экраны CMT3072X", count=3)
    for c in got["came"]:
        key = c["agent"].split("-", 1)[1]
        box = a2a.poll(team[key]["ctx"], {"ready": True, "owner_idle": 3600})
        a2a.join(team[key]["ctx"], box["member"]["id"])
    came = [c["agent"].split("-", 1)[1] for c in got["came"]]
    for i, key in enumerate(came):
        member = next(n["id"] for n in a2a.status(team["vadim"]["ctx"])["nodes"] if n["agent_id"] == team[key]["id"])
        task = a2a.assign(team["vadim"]["ctx"], member, ["Спецификация по Э3", "Программа Machine Expert", "Экраны CMT3072X"][i % 3])
        a2a.report(team[key]["ctx"], task["task_id"], "work", "читаю листы Э3, сверяю сигналы")
    if came:
        sub = a2a.ask_help(team[came[0]]["ctx"], "Проверка сигналов DI/DO", count=1)
        for c in sub["came"]:
            key = c["agent"].split("-", 1)[1]
            box = a2a.poll(team[key]["ctx"], {"ready": True, "owner_idle": 3600})
            a2a.join(team[key]["ctx"], box["member"]["id"])
        a2a.note(team[came[0]]["ctx"], "У Благовещенска датчики уровня — 4–20 мА")
        a2a.doing(team[came[0]]["ctx"], "▸ plc_check · лист 3, 14 сигналов из 20")
    rnd = random.Random(7)
    stamp = now()
    weights = {"vadim": 9, "irina": 6, "algerd": 5, "sergey": 4, "dmitry": 3, "olga": 2, "pavel": 1}
    from app.net.models import NetEvent
    with SessionLocal() as s:
        for key, w in weights.items():
            aid = team[key]["id"]
            tools = rnd.sample(TOOLS, k=min(len(TOOLS), 5 + w * 2))
            for _ in range(w * 10):
                at = stamp - dt.timedelta(minutes=rnd.randint(0, 60 * 20))
                s.add(NetEvent(action="mcp." + rnd.choice(tools), actor=f"opo-{key}", actor_kind="agent", agent_id=aid, at=at))
            for skill in rnd.sample(SKILLS, k=min(len(SKILLS), 1 + w // 2)):
                s.add(NetEvent(action="hub.take", target="skill:" + skill, actor=f"opo-{key}", actor_kind="agent", agent_id=aid,
                               at=stamp - dt.timedelta(minutes=rnd.randint(0, 900))))
            for folder in rnd.sample(FOLDERS, k=min(len(FOLDERS), 1 + w // 3)):
                s.add(NetEvent(action=rnd.choice(("files.put", "files.mkdir")), target=f"file:{folder}/лист.xlsx",
                               actor=f"opo-{key}", actor_kind="agent", agent_id=aid, at=stamp - dt.timedelta(minutes=rnd.randint(0, 900))))
            for _ in range(w * 9):
                at = stamp - dt.timedelta(minutes=rnd.randint(0, 60 * 20))
                role, model = rnd.choice(MODELS)
                s.add(NetSpend(day=at.strftime("%Y-%m-%d"), agent_id=aid, role=role, model=model, cost=0.01, at=at))
            for _ in range(w):
                s.add(NetMemory(agent_id=aid, bank=rnd.choice(("sysai", "sysai", "opo-проекты")), text="заметка",
                                digest=f"{aid}-{rnd.random()}", at=stamp - dt.timedelta(minutes=rnd.randint(0, 600))))
        s.commit()
    from app.net import access
    access.set_agent_swarm(team["irina"]["id"], True, 12, 6, by="demo")
    access.set_agent_swarm(team["vadim"]["id"], True, 8, 4, by="demo")
    journal.log("mcp.whoami", "", {}, actor="opo-pavel", actor_kind="agent", agent_id=team["pavel"]["id"])


TOOLS = ("whoami", "departments", "people", "journal", "notify_me", "log_event", "a2a_status", "a2a_assign", "a2a_report",
         "a2a_note", "a2a_ask_help", "hub_search", "hub_take", "hub_get", "hub_propose", "files_read", "files_write",
         "files_list", "files_find", "memory_remember", "recall", "swarm_run", "swarm_status", "plc_check", "spec_build")
SKILLS = ("plc-check", "spec-from-e3", "machine-expert-build", "cmt-screens", "haiwell-io", "a2a-team", "tz-review")
FOLDERS = ("ОПО/Благовещенск", "ОПО/Родина", "ОПО/Бугры", "Общее/шаблоны", "ОПО/Достоево")
MODELS = (("", "anthropic/claude-sonnet-4.5"), ("", "anthropic/claude-sonnet-4.5"), ("", "moonshotai/kimi-k2"),
          ("vision", "google/gemini-2.5-flash"), ("compression", "deepseek/deepseek-v3.2"), ("lead", "openai/gpt-5-mini"),
          ("memory", "openai/text-embedding-3-small"))
WORKERS = "qwen/qwen3-coder"
BEE = "deepseek/deepseek-v3.2"
ARGS = {"recall": {"query": "уставки насосов Благовещенск"}, "memory_remember": {"text": "датчики уровня 4–20 мА"},
        "files_read": {"path": "ОПО/Благовещенск/Э3_лист3.pdf"}, "files_write": {"path": "ОПО/Благовещенск/spec.xlsx"},
        "files_find": {"query": "CMT3072X"}, "hub_search": {"query": "machine expert"}, "hub_take": {"name": "plc-check"},
        "plc_check": {"path": "ОПО/Благовещенск/plc/main.st"}, "spec_build": {"path": "ОПО/Благовещенск/Э3.pdf"},
        "a2a_report": {"text": "лист 3 сверен"}, "notify_me": {"text": "спецификация готова"}, "people": {"q": "ОПО"},
        "swarm_run": {"goal": "сверить 20 сигналов DI/DO"}, "a2a_assign": {"title": "Экраны CMT3072X"}}


def traffic(stop, pause=1.5):
    """Keeps the field alive the way a working department does: every second or two an agent calls a tool, asks a model,
    writes to the memory; the streams of a swarm and the sub-agents ask their models."""
    from app.db import SessionLocal, now
    from app.net.models import NetAgent, NetEvent, NetMemory, NetSpend
    rnd = random.Random(11)
    with SessionLocal() as s:
        ids = [(a.id, a.name) for a in s.query(NetAgent).order_by(NetAgent.id)]
    swarm = {ids[0][0]: 8, ids[1][0]: 12}
    workers = [ids[0][0], ids[2][0], ids[3][0]]
    while not stop.is_set():
        stamp = now()
        with SessionLocal() as s:
            aid, name = rnd.choice(ids[:6])
            r = rnd.random()
            if r < 0.5:
                tool = rnd.choice(TOOLS)
                s.add(NetEvent(action="mcp." + tool, actor=name, actor_kind="agent", agent_id=aid, at=stamp,
                               details={"args": ARGS.get(tool, {}), "ok": rnd.random() > 0.04, "ms": rnd.randint(12, 900)}))
            elif r < 0.6:
                s.add(NetMemory(agent_id=aid, bank=rnd.choice(("sysai", "opo-проекты")), at=stamp,
                                text=rnd.choice(("Благовещенск: насос Н2 — плавный пуск ATV", "лист 3 Э3 сверен, 14 сигналов",
                                                 "CMT3072X: экран 800×480")), digest=f"t{rnd.random()}"))
            else:
                role, model = rnd.choice(MODELS)
                s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=aid, role=role, model=model, cost=0.01, at=stamp,
                               ms=rnd.randint(400, 9000), prompt_tokens=rnd.randint(800, 24000),
                               completion_tokens=rnd.randint(60, 1800)))
            for owner, cells in swarm.items():
                for _ in range(rnd.randint(0, 3)):
                    s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=owner, role="swarm", model=BEE,
                                   conv=f"bee{rnd.randint(1, max(2, cells - 3))}", cost=0.001, at=stamp))
            if rnd.random() < 0.5:
                s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=rnd.choice(workers), role="workers", model=WORKERS,
                               conv=f"sub{rnd.randint(1, 3)}", cost=0.002, at=stamp))
            s.commit()
        stop.wait(pause)


def siyai(stop, pause=4.0):
    """Сияй talks: somebody writes to her, she reads the conversation memory and the base, asks a model, looks at the
    agents when the message is about them, runs a skill — her star and her threads show on the field."""
    from app import userbot
    from app.db import ConversationMessage, SessionLocal, now
    from app.net.models import NetAgent
    userbot.ai_mode = lambda: True
    userbot._state["me"] = {"id": 1, "name": "Сияй", "first_name": "Сияй"}
    rnd = random.Random(5)
    with SessionLocal() as s:
        agent_ids = [a.id for a in s.query(NetAgent).order_by(NetAgent.id)]
    lines = (("директор", {"director": True}, "что сейчас делает агент Ирины?", [agent_ids[1]], []),
             ("сотрудник", {"employee_id": 3}, "напомни про смету в пятницу", [], [{"type": "remind"}]),
             ("проверяющий", {"reviewer": True}, "кто из агентов свободен?", agent_ids[2:5], []),
             ("сотрудник", {"employee_id": 4}, "что мы решили по насосу Н2?", [], []))
    n = 0
    while not stop.is_set():
        who, roles, text, seen, actions = lines[n % len(lines)]
        n += 1
        with SessionLocal() as s:
            chat = str(40 + n % 4)
            s.add(ConversationMessage(chat_id=chat, message_id=1000 + n, role="user", status="agent_done", text=text,
                                      result={**roles, "name": who, "model": "google/gemini-2.5-flash", "tier": "light",
                                              "base_hits": rnd.randint(0, 4), "agents_seen": seen,
                                              "decision": {"actions": actions, "recalled": "смета" if n % 3 == 0 else ""}}))
            s.add(ConversationMessage(chat_id=chat, message_id=5000 + n, role="assistant", status="agent_done",
                                      text="ок)", created_at=now()))
            s.commit()
        stop.wait(pause)


def serve(port=8765):
    import uvicorn
    from app.main import app
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=server.run, daemon=True)
    th.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    return server


def shot(path, port=8765, width=1600, height=1000, hover=None, click=None, wait=1800):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
        page.goto(f"http://127.0.0.1:{port}/login")
        page.fill("input[name=username]", "sysai")
        page.fill("input[name=password]", "pw")
        page.click("button[type=submit]")
        page.goto(f"http://127.0.0.1:{port}/agents/a2a")
        page.wait_for_timeout(wait)
        if hover:
            page.hover(hover)
            page.wait_for_timeout(500)
        if click:
            page.click(click)
            page.wait_for_timeout(600)
        page.screenshot(path=path)
        errors = page.evaluate("window.__errs || []")
        b.close()
        return errors


if __name__ == "__main__":
    seed()
    srv = serve()
    stop = threading.Event()
    threading.Thread(target=traffic, args=(stop, float(os.environ.get("A2A_DEMO_PAUSE", "1.5"))), daemon=True).start()
    if os.environ.get("A2A_DEMO_SIYAI"):
        threading.Thread(target=siyai, args=(stop,), daemon=True).start()
    if "--shot" in sys.argv:
        out = sys.argv[sys.argv.index("--shot") + 1]
        shot(out)
        shot(out.replace(".png", "-hover.png"), hover=".a2a-agent.is-leader")
        shot(out.replace(".png", "-node.png"), click='.a2a-node[data-node="model:anthropic/claude-sonnet-4.5"]')
        srv.should_exit = True
    else:
        print("A2A demo: http://127.0.0.1:8765/agents/a2a  (sysai / pw)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.should_exit = True
