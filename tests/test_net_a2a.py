"""A2A — the agents of a department as a team (docs/opo/A2A.md): who is free, the will, the leader and the tree, the
tasks and statuses, the person's recall with the hand-over, approvals across departments, MCP tools, the page."""
import datetime as dt

import pytest

from app.db import Department, SessionLocal, User, now


def _user(username: str, display: str) -> int:
    with SessionLocal() as s:
        u = User(username=username, display_name=display, password_hash="x", role="user", status="approved")
        s.add(u)
        s.commit()
        return u.id


@pytest.fixture
def team(client, net_on):
    """A department «ОПО» with four connected agents (Вадим, Ирина, Альгерд, Дмитрий) whose windows are open, their
    people away for an hour; and one agent of another department (Сергей). {name: {"id", "token", "headers", "ctx"}}."""
    from app.net import a2a, agents
    from app.net.models import NetA2APersona
    with SessionLocal() as s:
        opo, smr = Department(name="ОПО"), Department(name="СМР")
        s.add_all([opo, smr])
        s.commit()
        opo_id, smr_id = opo.id, smr.id
    out = {}
    for key, display, dept in (("vadim", "Вадим Чудин", opo_id), ("irina", "Ирина Ковалёва", opo_id),
                               ("algerd", "Альгерд Лис", opo_id), ("dmitry", "Дмитрий Орлов", opo_id),
                               ("sergey", "Сергей Белый", smr_id)):
        uid = _user(key, display)
        agent = agents.create(uid, f"opo-{key}", dept, None, "hermes", "", by="test")
        code = agents.issue_code(agent.id)
        _, token = agents.exchange(code, host=f"PC-{key}", harness="hermes", versions={})
        ctx = agents.authenticate(token)
        out[key] = {"id": agent.id, "token": token, "headers": {"Authorization": f"Bearer {token}"}, "ctx": ctx,
                    "user_id": uid}
    # every window open and ready, every person away; the characters fixed so that everyone wants to help
    for key, v in out.items():
        a2a.poll(v["ctx"], {"ready": True, "busy": False, "owner_idle": 3600})
    with SessionLocal() as s:
        for row in s.query(NetA2APersona):
            row.traits = {"helpful": 0.8, "curious": 0.6, "careful": 0.5, "social": 0.5, "stamina": 0.8}
        s.commit()
    return out


def _invited(team):
    """The key of the agent that was invited (who came is the agents' own decision)."""
    from app.net import a2a
    for key in ("irina", "algerd", "dmitry", "sergey"):
        box = a2a.poll(team[key]["ctx"], {"ready": True, "owner_idle": 3600})
        if box["member"] and box["member"]["state"] == "invited":
            return key, box["member"]
    raise AssertionError("никто не приглашён")


def _view(ctx):
    from app.net import a2a
    return a2a.status(ctx)


def test_traits_differ_but_stay_and_names_come_from_people(team):
    from app.net import a2a
    assert a2a.default_traits(1) == a2a.default_traits(1)
    assert a2a.default_traits(1) != a2a.default_traits(2)
    assert all(0.3 <= v <= 0.95 for v in a2a.default_traits(7).values())
    me = a2a.poll(team["irina"]["ctx"], {"ready": True, "owner_idle": 3600})["me"]
    assert me["name"] == "Ирина" and me["free"] is True


def test_willingness_is_its_own_decision():
    from app.net import a2a
    base = {"helpful": 0.5, "curious": 0.3, "careful": 0.5, "social": 0.5, "stamina": 0.5}
    plain, _ = a2a.willingness(base, skills=[], agent_skills=[], text="", helped_today=0, seed="1:2")
    skilled, why = a2a.willingness(base, skills=["haiwell-happy"], agent_skills=["haiwell-happy"], text="",
                                   helped_today=0, seed="1:2")
    tired, why_tired = a2a.willingness(base, skills=[], agent_skills=[], text="", helped_today=3, seed="1:2")
    assert skilled > plain > tired
    assert any("haiwell" in w for w in why) and any("за день" in w for w in why_tired)
    # the same call — the same answer (a will, not noise); another mission — may differ
    assert a2a.willingness(base, skills=[], agent_skills=[], text="", helped_today=0, seed="1:2")[0] == plain
    careful = {**base, "careful": 0.9}
    hurry, why_hurry = a2a.willingness(careful, skills=[], agent_skills=[], text="срочно без проверки", helped_today=0,
                                       seed="1:2")
    assert hurry < a2a.willingness(careful, skills=[], agent_skills=[], text="", helped_today=0, seed="1:2")[0]
    assert any("спешку" in w for w in why_hurry)


def test_ask_help_makes_the_caller_leader_and_only_free_ones_come(team):
    from app.net import a2a
    # Дмитрий's person is at the computer — he is not free; Сергей is of another department
    a2a.poll(team["dmitry"]["ctx"], {"ready": True, "owner_idle": 30})
    got = a2a.ask_help(team["vadim"]["ctx"], "Спецификация Благовещенска", "96 сигналов, 12 механизмов", count=3)
    came = {c["name"] for c in got["came"]}
    assert came == {"Ирина", "Альгерд"}
    refused = {r["name"]: r["why"] for r in got["refused"]}
    assert "хозяин за компьютером" in refused["Дмитрий"]
    assert "Сергей" not in came and "Сергей" not in refused  # not asked at all without anywhere
    view = _view(team["vadim"]["ctx"])
    leader = [n for n in view["nodes"] if n["state"] == "leader"]
    assert [n["name"] for n in leader] == ["Вадим"]
    assert {n["name"] for n in view["nodes"] if n["state"] == "invited"} == {"Ирина", "Альгерд"}


def test_invitation_join_tasks_status_and_report(team):
    from app.net import a2a
    got = a2a.ask_help(team["vadim"]["ctx"], "Экраны элеватора", count=3)
    box = a2a.poll(team["irina"]["ctx"], {"ready": True, "owner_idle": 3600})
    assert box["member"]["state"] == "invited" and box["member"]["leader"] == "Вадим"
    a2a.join(team["irina"]["ctx"], box["member"]["id"])
    task = a2a.assign(team["vadim"]["ctx"], "Ирина", "Окна механизмов 1–6", "по паку ОПО")
    box = a2a.poll(team["irina"]["ctx"], {"ready": True, "owner_idle": 3600})
    orders = [o for o in box["orders"] if o["kind"] == "task"]
    assert orders and orders[0]["title"] == "Окна механизмов 1–6" and orders[0]["from"] == "Вадим"
    a2a.seen(team["irina"]["ctx"], {"tasks": [task["task_id"]]})
    assert not [o for o in a2a.poll(team["irina"]["ctx"], {"owner_idle": 3600})["orders"] if o["kind"] == "task"]
    # the leader asks for a status — the helper gets the order, answers with a report
    a2a.status(team["vadim"]["ctx"], ask=True)
    assert any(o["kind"] == "status" for o in a2a.poll(team["irina"]["ctx"], {"owner_idle": 3600})["orders"])
    a2a.report(team["irina"]["ctx"], task["task_id"], "done", "6 окон готовы, hmi/Elevator.cmtp")
    assert not any(o["kind"] == "status" for o in a2a.poll(team["irina"]["ctx"], {"owner_idle": 3600})["orders"])
    view = _view(team["vadim"]["ctx"])
    t = next(t for t in view["tasks"] if t["id"] == task["task_id"])
    assert t["state"] == "done" and "Elevator.cmtp" in t["result"]
    # a helper does not give tasks to the leader, and not outside its branch
    with pytest.raises(a2a.A2AError):
        a2a.assign(team["irina"]["ctx"], "Вадим", "сделай сам")


def test_helper_calls_its_own_helpers_the_tree_grows(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Объект целиком", count=1)
    first = next(n for n in _view(team["vadim"]["ctx"])["nodes"] if n["state"] == "invited")
    helper = next(v for v in team.values() if v["id"] == first["agent_id"])
    a2a.join(helper["ctx"], first["id"])
    sub = a2a.ask_help(helper["ctx"], "Проверка сигналов", count=1)
    assert sub["mission_id"] == _view(team["vadim"]["ctx"])["id"]
    view = _view(team["vadim"]["ctx"])
    grand = next(n for n in view["nodes"] if n["state"] == "invited")
    assert grand["parent"] == first["id"]
    # the helper leads its branch: it may assign there
    grand_ctx = next(v for v in team.values() if v["id"] == grand["agent_id"])["ctx"]
    a2a.join(grand_ctx, grand["id"])
    a2a.assign(helper["ctx"], grand["name"], "Сверить Э3 с перечнем")
    # and the root leader may assign anywhere below
    a2a.assign(team["vadim"]["ctx"], grand["name"], "Ещё и DI/DO")


def test_owner_recall_hands_tasks_over_and_agent_goes_home(team):
    from app.net import a2a
    a2a.poll(team["dmitry"]["ctx"], {"owner_idle": 5})  # Дмитрий's person is at the computer
    a2a.ask_help(team["vadim"]["ctx"], "Спецификация", count=2)
    for key in ("irina", "algerd"):
        box = a2a.poll(team[key]["ctx"], {"owner_idle": 3600})
        a2a.join(team[key]["ctx"], box["member"]["id"])
    task = a2a.assign(team["vadim"]["ctx"], "Ирина", "Лист 3 Э3")
    a2a.report(team["irina"]["ctx"], task["task_id"], "work", "нашёл 14 сигналов из 20")
    # Ирина opened her PC and wrote to her agent: the window recalls it
    got = a2a.depart(team["irina"]["ctx"], "Ирина написала своему агенту", "recalled")
    assert got["handed"] and got["handed"][0]["to"] == "Альгерд"
    view = _view(team["vadim"]["ctx"])
    irina = next(n for n in view["nodes"] if n["name"] == "Ирина")
    assert irina["state"] == "recalled"
    t = next(t for t in view["tasks"] if t["id"] == task["task_id"])
    assert t["to"] == "Альгерд" and t["handed_from"] == "Ирина" and "14 сигналов" in t["details"]
    assert any(e["kind"] == "recalled" for e in view["events"])
    # back home: no mission in the inbox, and the new owner of the task gets it as an order
    assert a2a.poll(team["irina"]["ctx"], {"owner_idle": 0})["member"] is None
    orders = a2a.poll(team["algerd"]["ctx"], {"owner_idle": 3600})["orders"]
    assert any(o["kind"] == "task" and o["handed_from"] == "Ирина" for o in orders)


def test_recalled_branch_leader_gives_its_helpers_to_its_parent(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Объект", count=1)
    first = next(n for n in _view(team["vadim"]["ctx"])["nodes"] if n["state"] == "invited")
    helper = next(v for v in team.values() if v["id"] == first["agent_id"])
    a2a.join(helper["ctx"], first["id"])
    a2a.ask_help(helper["ctx"], "Подзадача", count=1)
    a2a.depart(helper["ctx"], "хозяин вернулся", "recalled")
    view = _view(team["vadim"]["ctx"])
    root = next(n for n in view["nodes"] if n["state"] == "leader")
    grand = next(n for n in view["nodes"] if n["state"] == "invited")
    assert grand["parent"] == root["id"]


def test_leader_leaving_passes_the_lead_or_stops(team):
    from app.net import a2a
    a2a.poll(team["dmitry"]["ctx"], {"owner_idle": 5})
    a2a.ask_help(team["vadim"]["ctx"], "Объект", count=2)
    for key in ("irina", "algerd"):
        box = a2a.poll(team[key]["ctx"], {"owner_idle": 3600})
        if box["member"]:
            a2a.join(team[key]["ctx"], box["member"]["id"])
    first_in = sorted((n for n in _view(team["vadim"]["ctx"])["nodes"] if n["state"] == "working"),
                      key=lambda n: (n["joined_at"], n["id"]))[0]
    a2a.depart(team["vadim"]["ctx"], "ушёл", "left")
    heir_ctx = next(v for v in team.values() if v["id"] == first_in["agent_id"])["ctx"]
    view = _view(heir_ctx)
    assert next(n for n in view["nodes"] if n["state"] == "leader")["agent_id"] == first_in["agent_id"]
    # alone: the mission stops when the last leader goes
    a2a.poll(team["dmitry"]["ctx"], {"owner_idle": 3600})
    lone = a2a.ask_help(team["dmitry"]["ctx"], "Одиночная", count=1)
    with SessionLocal() as s:
        from app.net.models import NetA2AMember
        for m in s.query(NetA2AMember).filter(NetA2AMember.mission_id == lone["mission_id"], NetA2AMember.state == "invited"):
            m.state = "declined"
        s.commit()
    a2a.depart(team["dmitry"]["ctx"], "", "left")
    with SessionLocal() as s:
        from app.net.models import NetA2AMission
        assert s.get(NetA2AMission, lone["mission_id"]).status == "stopped"


def test_close_releases_everyone_and_remembers(team):
    from app.net import a2a
    from app.net.models import NetMemory
    a2a.ask_help(team["vadim"]["ctx"], "Документация", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    a2a.note(team[who]["ctx"], "У Благовещенска датчики уровня — 4–20 мА, не 0–10 В")
    with pytest.raises(a2a.A2AError):
        a2a.close(team[who]["ctx"], "не мне")
    a2a.close(team["vadim"]["ctx"], "Пакет документации собран")
    assert a2a.poll(team[who]["ctx"], {"owner_idle": 3600})["member"] is None
    assert a2a.poll(team[who]["ctx"], {"owner_idle": 3600})["me"]["free"] is True
    with SessionLocal() as s:
        texts = [r.text for r in s.query(NetMemory).filter(NetMemory.bank == "sysai")]
    assert any("4–20 мА" in t for t in texts) and any("Пакет документации собран" in t for t in texts)


def test_not_lent_agent_never_comes_and_lend_off_recalls(team):
    from app.net import a2a
    with SessionLocal() as s:
        boss = s.query(User).filter(User.role == "superuser").first()
        boss_d = {"id": boss.id, "role": "superuser", "username": boss.username}
    a2a.set_lend(team["irina"]["id"], False, {"id": team["irina"]["user_id"], "role": "user", "username": "irina"})
    got = a2a.ask_help(team["vadim"]["ctx"], "Задача", count=3)
    assert "Ирина" not in {c["name"] for c in got["came"]}
    assert "не отпускает" in {r["name"]: r["why"] for r in got["refused"]}["Ирина"]
    # someone else's agent — refused for a plain user
    with pytest.raises(a2a.A2AError):
        a2a.set_lend(team["algerd"]["id"], False, {"id": team["irina"]["user_id"], "role": "user", "username": "irina"})
    # the superuser takes Альгерд out while he works: he goes back at once
    box = a2a.poll(team["algerd"]["ctx"], {"owner_idle": 3600})
    a2a.join(team["algerd"]["ctx"], box["member"]["id"])
    a2a.set_lend(team["algerd"]["id"], False, boss_d)
    view = _view(team["vadim"]["ctx"])
    assert next(n for n in view["nodes"] if n["name"] == "Альгерд")["state"] == "recalled"


def test_another_department_waits_for_the_superuser(team):
    from app.net import a2a
    for key in ("irina", "algerd", "dmitry"):
        a2a.poll(team[key]["ctx"], {"owner_idle": 5})  # the department is busy with its people
    got = a2a.ask_help(team["vadim"]["ctx"], "Смета", count=1, anywhere=True)
    assert [w["name"] for w in got["waiting_approval"]] == ["Сергей"] and not got["came"]
    assert a2a.poll(team["sergey"]["ctx"], {"owner_idle": 3600})["member"] is None  # not before the approval
    a2a.approve(got["waiting_approval"][0]["member_id"], True, by="sysai")
    assert a2a.poll(team["sergey"]["ctx"], {"owner_idle": 3600})["member"]["state"] == "invited"


def test_tired_agent_and_busy_window_are_not_free(team):
    from app.net import a2a
    from app.net.models import NetA2APersona
    a2a.poll(team["irina"]["ctx"], {"ready": True, "busy": True, "owner_idle": 3600})
    with SessionLocal() as s:
        row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == team["algerd"]["id"]).one()
        row.polled_at = now() - dt.timedelta(minutes=5)  # the window was closed five minutes ago
        s.commit()
    got = a2a.ask_help(team["vadim"]["ctx"], "Задача", count=3)
    refused = {r["name"]: r["why"] for r in got["refused"]}
    assert "занят задачей хозяина" in refused["Ирина"] and "окно агента закрыто" in refused["Альгерд"]


def test_low_will_declines_in_its_own_words(team):
    from app.net import a2a
    from app.net.models import NetA2APersona
    with SessionLocal() as s:
        for row in s.query(NetA2APersona):
            row.traits = {"helpful": 0.1, "curious": 0.1, "careful": 0.5, "social": 0.1, "stamina": 0.5}
        s.commit()
    got = a2a.ask_help(team["vadim"]["ctx"], "Скучная задача", count=2)
    assert not got["came"]
    assert any("пас" in r["why"] for r in got["refused"])
    assert any(e["kind"] == "decline" for e in _view(team["vadim"]["ctx"])["events"])


def test_agent_api_and_mcp_tools(team, client):
    vadim, irina = team["vadim"], team["irina"]
    r = client.post("/mcp", headers=vadim["headers"], json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = {t["name"] for t in r.json()["result"]["tools"]}
    assert {"a2a_ask_help", "a2a_assign", "a2a_status", "a2a_report", "a2a_note", "a2a_close", "a2a_leave"} <= names
    call = lambda h, name, args: client.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call",
                                                                      "params": {"name": name, "arguments": args}}).json()
    got = call(vadim["headers"], "a2a_ask_help", {"title": "Экраны", "count": 1})
    assert got["result"]["isError"] is False and got["result"]["structuredContent"]["came"]
    # the window of the helper: poll → join → doing → recall
    irina = team[_invited(team)[0]]
    box = client.post("/agents/api/a2a/poll", headers=irina["headers"], json={"ready": True, "owner_idle": 3600}).json()
    assert box["member"]["state"] == "invited"
    assert client.post("/agents/api/a2a/join", headers=irina["headers"], json={"member_id": box["member"]["id"]}).status_code == 200
    assert client.post("/agents/api/a2a/doing", headers=irina["headers"], json={"line": "читаю Э3 лист 2"}).status_code == 200
    st = call(vadim["headers"], "a2a_status", {})["result"]["structuredContent"]
    assert any(n["doing"] == "читаю Э3 лист 2" for n in st["nodes"])
    r = client.post("/agents/api/a2a/recall", headers=irina["headers"], json={"why": "хозяин написал"})
    assert r.status_code == 200 and r.json()["was"] == "working"
    # mistakes are answered, not thrown
    assert call(irina["headers"], "a2a_report", {"text": "x"})["result"]["isError"] is True
    assert client.post("/agents/api/a2a/nope", headers=irina["headers"], json={}).status_code == 404
    assert client.post("/agents/api/a2a/poll", json={}).status_code == 401


def test_page_scheme_and_rights(team, client):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Миссия на схеме", count=1)
    r = client.get("/agents/a2a")
    assert r.status_code == 200 and "Команда агентов" in r.text and "a2a-map.js" in r.text and 'id="a2a-board"' in r.text
    live = client.get("/agents/a2a/live").json()
    assert live["missions"][0]["title"] == "Миссия на схеме" and live["counts"]["agents"] == 5
    # the superuser edits a character and the settings
    r = client.post(f"/agents/a2a/persona/{team['irina']['id']}", data={"display": "Ира", "character": "дотошная",
                                                                         "helpful": "0.9"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get("/agents/a2a/live").json()["groups"]["ОПО"][1]["name"] in ("Ира", "Альгерд", "Вадим", "Дмитрий")
    assert any(p["name"] == "Ира" for p in client.get("/agents/a2a/live").json()["groups"]["ОПО"])
    client.post("/agents/a2a/settings", data={"on": "1", "idle": "20", "members": "6", "depth": "2"})
    assert a2a.idle_minutes() == 20 and a2a.max_members() == 6 and a2a.max_depth() == 2
    client.post("/agents/a2a/settings", data={"idle": "20", "members": "6", "depth": "2"})
    assert a2a.enabled() is False
    with pytest.raises(a2a.A2AError):
        a2a.ask_help(team["vadim"]["ctx"], "Ещё одна")
    mission = client.get("/agents/a2a/live").json()["missions"][0]["id"]
    assert client.post(f"/agents/a2a/stop/{mission}", follow_redirects=False).status_code == 303
    assert client.get("/agents/a2a/live").json()["missions"] == []
