"""A demo board for the A2A map (the poster): a department ОПО of seven agents, one mission with a tree, real-looking
traffic to every service, some of it fresh — then the page is served on http://127.0.0.1:8765 (login sysai / pw).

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
    actions = ("mcp.files_read", "mcp.files_write", "mcp.hub_search", "mcp.hub_get", "mcp.notify_me", "mcp.whoami",
               "mcp.departments", "mcp.a2a_status")
    from app.net.models import NetEvent
    with SessionLocal() as s:
        for key, w in weights.items():
            aid = team[key]["id"]
            for _ in range(w * 6):
                at = stamp - dt.timedelta(minutes=rnd.randint(0, 60 * 20))
                s.add(NetEvent(action=rnd.choice(actions), actor=f"opo-{key}", actor_kind="agent", agent_id=aid, at=at))
            for _ in range(w * 9):
                at = stamp - dt.timedelta(minutes=rnd.randint(0, 60 * 20))
                s.add(NetSpend(day=at.strftime("%Y-%m-%d"), agent_id=aid, role="workers" if rnd.random() < 0.3 else "", cost=0.01, at=at))
            for _ in range(w):
                s.add(NetMemory(agent_id=aid, bank="sysai", text="заметка", digest=f"{aid}-{rnd.random()}",
                                at=stamp - dt.timedelta(minutes=rnd.randint(0, 600))))
        # fresh traffic: the threads that move now
        for key, action in (("vadim", "mcp.files_read"), ("irina", "mcp.hub_search"), ("algerd", "mcp.files_write"),
                            ("sergey", "mcp.notify_me")):
            s.add(NetEvent(action=action, actor=f"opo-{key}", actor_kind="agent", agent_id=team[key]["id"], at=stamp))
        s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=team["vadim"]["id"], role="", cost=0.02, at=stamp))
        s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=team["irina"]["id"], role="workers", cost=0.002, at=stamp))
        s.commit()
    journal.log("mcp.whoami", "", {}, actor="opo-pavel", actor_kind="agent", agent_id=team["pavel"]["id"])


def traffic(stop):
    """Keeps a few threads alive: every few seconds an agent of the team calls a service, as a working team does."""
    from app.db import SessionLocal, now
    from app.net.models import NetAgent, NetEvent, NetSpend
    rnd = random.Random(11)
    with SessionLocal() as s:
        ids = [(a.id, a.name) for a in s.query(NetAgent).order_by(NetAgent.id)][:5]
    while not stop.is_set():
        aid, name = rnd.choice(ids)
        with SessionLocal() as s:
            if rnd.random() < 0.5:
                s.add(NetEvent(action=rnd.choice(("mcp.files_read", "mcp.hub_search", "mcp.notify_me", "mcp.a2a_status")),
                               actor=name, actor_kind="agent", agent_id=aid, at=now()))
            else:
                stamp = now()
                s.add(NetSpend(day=stamp.strftime("%Y-%m-%d"), agent_id=aid, role="", cost=0.01, at=stamp))
            s.commit()
        stop.wait(6)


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


def shot(path, port=8765, width=1600, height=1000, hover=None, click=None):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(viewport={"width": width, "height": height}, device_scale_factor=1)
        page.goto(f"http://127.0.0.1:{port}/login")
        page.fill("input[name=username]", "sysai")
        page.fill("input[name=password]", "pw")
        page.click("button[type=submit]")
        page.goto(f"http://127.0.0.1:{port}/agents/a2a")
        page.wait_for_timeout(1800)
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
    threading.Thread(target=traffic, args=(stop,), daemon=True).start()
    if "--shot" in sys.argv:
        out = sys.argv[sys.argv.index("--shot") + 1]
        shot(out)
        shot(out.replace(".png", "-hover.png"), hover=".a2a-agent.is-leader")
        shot(out.replace(".png", "-service.png"), click='.a2a-col[data-svc="files"]')
        srv.should_exit = True
    else:
        print("A2A demo: http://127.0.0.1:8765/agents/a2a  (sysai / pw)")
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            srv.should_exit = True
