"""A2A — the agents of a department as a team (docs/opo/A2A.md): who is free, the will, the leader and the tree, the
tasks and statuses, the person's recall with the hand-over, approvals across departments, MCP tools, the page."""
import datetime as dt

import pytest

from app.db import Department, SessionLocal, User, now


def _user(username: str, display: str, department_id: int) -> int:
    with SessionLocal() as s:
        u = User(username=username, display_name=display, password_hash="x", role="user", status="approved", department_id=department_id)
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
        uid = _user(key, display, dept)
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
    assert "владелец за компьютером" in refused["Дмитрий"]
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
    assert "не разрешил участие" in {r["name"]: r["why"] for r in got["refused"]}["Ирина"]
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
    assert "занят задачей владельца" in refused["Ирина"] and "окно агента закрыто" in refused["Альгерд"]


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
    assert r.status_code == 200 and "A2A" in r.text and "Команда агентов" not in r.text and "a2a-map.js" in r.text and 'id="a2a-board"' in r.text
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


def _link_photo(member, name):
    from app.db import Employee
    from app.net.models import NetAgent
    with SessionLocal() as s:
        employee = Employee(name=name, photo_key=f"avatars/private-{member['id']}.jpg")
        s.add(employee)
        s.flush()
        s.get(NetAgent, member["id"]).employee_id = employee.id
        s.commit()
        return employee.id


def test_owner_photos_only_for_visible_agents_not_cross_department_mission_nodes(team, client):
    from app.db import Employee
    from app.net import a2a
    irina = _link_photo(team["irina"], "Ирина Ковалёва")
    sergey = _link_photo(team["sergey"], "Сергей Белый")
    a2a.ask_help(team["vadim"]["ctx"], "Общая работа", count=4, anywhere=True)
    viewer = {"id": team["vadim"]["user_id"], "role": "user"}

    def photos(board):
        return {p["agent_id"]: p["photo"] for group in board["groups"].values() for p in group if p.get("photo")}

    board = a2a.board(viewer)
    assert any(n["agent_id"] == team["sergey"]["id"] for n in board["missions"][0]["nodes"])
    visible = photos(board)
    assert set(visible) == {team["irina"]["id"]}
    assert visible[team["irina"]["id"]].startswith(f"/avatars/employee/{irina}?v=")
    assert f"/avatars/employee/{sergey}?" not in str(board) and "avatars/private-" not in str(board)
    admin = client.get("/agents/a2a/live").json()
    assert photos(admin)[team["sergey"]["id"]].startswith(f"/avatars/employee/{sergey}?v=")
    with SessionLocal() as s:
        s.get(Employee, irina).photo_key = "avatars/replaced.jpg"
        s.commit()
    assert photos(a2a.board(viewer))[team["irina"]["id"]] != visible[team["irina"]["id"]]
    with SessionLocal() as s:
        s.get(Employee, irina).photo_key = ""
        s.commit()
    assert not photos(a2a.board(viewer))


def test_tender_marker_uses_the_authorized_workspace_not_names(team, client):
    from app.net import a2a
    seller = team["sergey"]
    with SessionLocal() as s:
        # An explicit workspace wins over both a misleading department name and the agent's opo- prefix.
        other = s.get(Department, team["vadim"]["ctx"].department_id)
        other.name, other.agent_workspace = "Коммерческий отдел", "general"
        s.get(Department, seller["ctx"].department_id).agent_workspace = "sales"
        s.commit()

    def marked(board):
        return {p["agent_id"] for group in board["groups"].values() for p in group if p.get("tenders")}

    assert marked(client.get("/agents/a2a/live").json()) == {seller["id"]}
    assert marked(a2a.board({"id": seller["user_id"], "role": "user"})) == {seller["id"]}
    outsider = a2a.board({"id": team["vadim"]["user_id"], "role": "user"})
    assert not marked(outsider) and "СМР" not in outsider["groups"]
    with SessionLocal() as s:
        # The admin still sees an obsolete registration after a transfer, but it no longer has access.
        s.get(User, seller["user_id"]).department_id = team["vadim"]["ctx"].department_id
        s.commit()
    assert not marked(client.get("/agents/a2a/live").json())


def test_tender_agent_on_the_map_and_in_the_inspector(team, client):
    pw = pytest.importorskip("playwright.sync_api")
    eid = _link_photo(team["sergey"], "Сергей Белый")
    _link_photo(team["irina"], "Ирина Ковалёва")
    with SessionLocal() as s:
        s.get(Department, team["sergey"]["ctx"].department_id).name = "Отдел продаж"
        s.commit()

    def dispatch(route):
        if not route.request.url.startswith("http://testserver/"):
            return route.abort()
        if route.request.url.startswith(f"http://testserver/avatars/employee/{eid}?v="):
            return route.fulfill(content_type="image/svg+xml", body='<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"/>')
        if "/avatars/employee/" in route.request.url:
            return route.fulfill(status=404)
        response = client.get(route.request.url)
        route.fulfill(status=response.status_code, body=response.content, content_type=response.headers.get("content-type"))

    with pw.sync_playwright() as runtime:
        try:
            browser = runtime.chromium.launch()
        except pw.Error as exc:
            if "Executable doesn't exist" in str(exc):
                pytest.skip("Playwright Chromium is not installed")
            raise
        page = browser.new_page(reduced_motion="reduce")
        page.route("**/*", dispatch)
        page.goto("http://testserver/agents/a2a")
        seller = page.locator(f'.a2a-agent[data-agent="{team["sergey"]["id"]}"]')
        assert "Коммерческий отдел · Тендеры" in seller.get_attribute("aria-label")
        assert page.locator(".a2a-agent .tenders").all_text_contents() == ["Тендеры"]
        pw.expect(seller.locator(".a2a-ava img")).to_have_js_property("naturalWidth", 20)
        broken = page.locator(f'.a2a-agent[data-agent="{team["irina"]["id"]}"] .a2a-ava')
        pw.expect(broken).to_have_text("И")
        pw.expect(broken.locator("img")).to_have_count(0)
        seller.press("Enter")
        pw.expect(page.locator("#a2a-inspector .tenders")).to_have_text("Тендеры")
        pw.expect(page.locator("#a2a-inspector .a2a-ava img")).to_have_js_property("naturalWidth", 20)
        browser.close()


# ----------------------------------------------------------------------------- review of PR #57: regressions
def test_caller_without_department_needs_approval_for_anyone(team):
    """A caller without a department used to invite agents of every department directly (anywhere=true)."""
    from app.net import a2a
    from app.net.models import NetAgent
    with SessionLocal() as s:
        s.get(NetAgent, team["vadim"]["id"]).department_id = None
        s.commit()
    got = a2a.ask_help(team["vadim"]["ctx"], "Смета без отдела", count=3, anywhere=True)
    assert not got["came"] and got["waiting_approval"]
    assert a2a.poll(team["irina"]["ctx"], {"owner_idle": 3600})["member"] is None


def test_two_teams_cannot_claim_the_same_helper(team):
    """The claim is a compare-and-set: a team that saw the agent free before another took it does not invite it."""
    from app.net import a2a
    from app.net.models import NetA2APersona
    with SessionLocal() as s:
        row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == team["irina"]["id"]).one()
        seen = row.claim_seq or 0
        assert a2a._claim(s, row, seen) is True
        s.commit()
    with SessionLocal() as s:
        row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == team["irina"]["id"]).one()
        assert a2a._claim(s, row, seen) is False  # the second team saw the old value
        s.rollback()
    # end to end: whoever came to one leader is not invited by another one
    first = a2a.ask_help(team["vadim"]["ctx"], "Первая", count=1)
    taken = {c["agent"] for c in first["came"]}
    caller = next(k for k in ("irina", "algerd", "dmitry") if f"opo-{k}" not in taken)
    second = a2a.ask_help(team[caller]["ctx"], "Вторая", count=3)
    assert taken and not (taken & {c["agent"] for c in second["came"]})


def test_stale_claim_in_ask_help_skips_the_agent(team, monkeypatch):
    """Between reading «free» and inviting, another team took the agent: ask_help must not invite it too."""
    from app.net import a2a
    real = a2a._claim
    monkeypatch.setattr(a2a, "_claim", lambda s, row, seen: False if row.agent_id == team["irina"]["id"] else real(s, row, seen))
    got = a2a.ask_help(team["vadim"]["ctx"], "Гонка", count=3)
    assert "Ирина" not in {c["name"] for c in got["came"]}
    assert "уже позвали" in {r["name"]: r["why"] for r in got["refused"]}["Ирина"]


def test_the_caller_is_claimed_too(team, monkeypatch):
    """A caller that starts a new joint work is taken atomically like an invitee: invited elsewhere at the same moment,
    it does not end up in two works."""
    from app.net import a2a
    real = a2a._claim
    monkeypatch.setattr(a2a, "_claim", lambda s, row, seen: False if row.agent_id == team["vadim"]["id"] else real(s, row, seen))
    with pytest.raises(a2a.A2AError, match="только что позвали"):
        a2a.ask_help(team["vadim"]["ctx"], "Гонка вызывающего", count=1)


def test_activity_hides_the_words_of_other_peoples_agents(team):
    """A colleague sees that an agent called a tool, not with what: arguments and memory texts are the owner's."""
    from app.net import a2a, journal
    vadim, irina = team["vadim"], team["irina"]
    journal.log("mcp.notify_me", "", {"args": {"text": "личное"}}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    with SessionLocal() as s:
        since = now() - dt.timedelta(minutes=1)
        other, _ = a2a.activity(s, [vadim["id"]], since, open_args={irina["id"]})
        own, _ = a2a.activity(s, [vadim["id"]], since, open_args={vadim["id"]})
    assert other[0]["text"] == "notify_me" and "личное" in own[0]["text"]
    journal.log("agent:task_done", "Личная задача владельца", {}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    with SessionLocal() as s:
        other, _ = a2a.activity(s, [vadim["id"]], now() - dt.timedelta(minutes=1), open_args={irina["id"]})
    assert not any("Личная задача" in f["text"] for f in other)
    # a team event of a joint work the viewer does not see comes without its text
    a2a.ask_help(vadim["ctx"], "Секретная смета", count=1)
    with SessionLocal() as s:
        since = now() - dt.timedelta(minutes=1)
        blind, _ = a2a.activity(s, [vadim["id"]], since, scope=({-1}, set()))
        seen, _ = a2a.activity(s, [vadim["id"]], since, scope=None)
    assert not any("Секретная смета" in f["text"] for f in blind if f["group"] == "a2a")
    assert any("Секретная смета" in f["text"] for f in seen if f["group"] == "a2a")


def test_decline_hands_given_tasks_back_to_the_parent(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Миссия", count=1)
    who, member = _invited(team)
    task = a2a.assign(team["vadim"]["ctx"], member["id"], "Лист 1")
    a2a.decline(team[who]["ctx"], member["id"], "хозяин вернулся")
    view = _view(team["vadim"]["ctx"])
    t = next(t for t in view["tasks"] if t["id"] == task["task_id"])
    leader = next(n for n in view["nodes"] if n["state"] == "leader")
    assert t["member_id"] == leader["id"] and t["state"] == "todo" and t["handed_from"]


def test_lend_off_recalls_a_leader_and_withdraws_approvals(team):
    from app.net import a2a
    me = {"id": team["vadim"]["user_id"], "role": "user", "username": "vadim"}
    got = a2a.ask_help(team["vadim"]["ctx"], "Лидер уходит", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    a2a.set_lend(team["vadim"]["id"], False, me)
    view = _view(team[who]["ctx"])
    assert next(n for n in view["nodes"] if n["agent_id"] == team["vadim"]["id"])["state"] == "recalled"
    assert next(n for n in view["nodes"] if n["state"] == "leader")["agent_id"] == team[who]["id"]
    # a pending cross-department request is withdrawn when the person takes the agent back
    for key in ("irina", "algerd", "dmitry"):
        if key != who:
            a2a.poll(team[key]["ctx"], {"owner_idle": 5})
    wait = a2a.ask_help(team[who]["ctx"], "Смета", count=1, anywhere=True)["waiting_approval"]
    assert [w["name"] for w in wait] == ["Сергей"]
    a2a.set_lend(team["sergey"]["id"], False, {"id": team["sergey"]["user_id"], "role": "user", "username": "sergey"})
    with pytest.raises(a2a.A2AError):
        a2a.approve(wait[0]["member_id"], True, by="sysai")
    assert a2a.poll(team["sergey"]["ctx"], {"owner_idle": 3600})["member"] is None
    assert got["mission_id"]


def test_stale_approval_does_not_take_an_agent_from_another_mission(team):
    from app.net import a2a
    for key in ("irina", "algerd", "dmitry"):
        a2a.poll(team[key]["ctx"], {"owner_idle": 5})
    wait = a2a.ask_help(team["vadim"]["ctx"], "Смета", count=1, anywhere=True)["waiting_approval"]
    # meanwhile Сергей went to help someone else (the approval does not hold him)
    a2a.poll(team["sergey"]["ctx"], {"owner_idle": 3600})
    a2a.poll(team["irina"]["ctx"], {"owner_idle": 3600})
    from app.net.models import NetAgent
    with SessionLocal() as s:
        s.get(NetAgent, team["irina"]["id"]).department_id = s.get(NetAgent, team["sergey"]["id"]).department_id
        s.commit()
    other = a2a.ask_help(team["irina"]["ctx"], "Своя задача СМР", count=1)
    assert [c["name"] for c in other["came"]] == ["Сергей"]
    with pytest.raises(a2a.A2AError):
        a2a.approve(wait[0]["member_id"], True, by="sysai")
    box = a2a.poll(team["sergey"]["ctx"], {"owner_idle": 3600})
    assert box["member"]["mission"]["title"] == "Своя задача СМР"


def test_join_rechecks_lend_and_other_missions(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Миссия", count=1)
    who, member = _invited(team)
    with SessionLocal() as s:
        from app.net.models import NetA2APersona
        s.query(NetA2APersona).filter(NetA2APersona.agent_id == team[who]["id"]).one().lend = False
        s.commit()
    with pytest.raises(a2a.A2AError):
        a2a.join(team[who]["ctx"], member["id"])
    assert a2a.poll(team[who]["ctx"], {"owner_idle": 3600})["member"] is None


def test_a_handoff_keeps_the_task_instructions_whole(team):
    """What was done goes after the instructions and only into the room left: the source paths are never cut off."""
    from app.net import a2a
    from app.net.models import NetA2ATask
    a2a.ask_help(team["vadim"]["ctx"], "Объект", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    long = "Путь: ОПО/Бугры/ТЗ.pdf. " + "x" * 7900
    task = a2a.assign(team["vadim"]["ctx"], member["id"], "Лист 1", details=long)
    a2a.report(team[who]["ctx"], task["task_id"], "work", "y" * 4000)
    a2a.report(team[who]["ctx"], task["task_id"], "work", "z" * 4000)
    a2a.depart(team[who]["ctx"], "владелец вернулся", "recalled")
    with SessionLocal() as s:
        details = s.get(NetA2ATask, task["task_id"]).details
    assert details.startswith(long) and len(details) <= 8000


def test_departing_branch_leader_reparents_pending_approvals(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Объект", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    for key in ("irina", "algerd", "dmitry"):
        if key != who:
            a2a.poll(team[key]["ctx"], {"owner_idle": 5})
    wait = a2a.ask_help(team[who]["ctx"], "Ветка", count=1, anywhere=True)["waiting_approval"]
    a2a.depart(team[who]["ctx"], "хозяин вернулся", "recalled")
    view = _view(team["vadim"]["ctx"])
    root = next(n for n in view["nodes"] if n["state"] == "leader")
    pending = next(n for n in view["nodes"] if n["id"] == wait[0]["member_id"])
    assert pending["parent"] == root["id"] and pending["state"] == "approval"
    a2a.approve(wait[0]["member_id"], True, by="sysai")
    assert any(n["id"] == wait[0]["member_id"] for n in
               [n for n in _view(team["vadim"]["ctx"])["nodes"] if n["parent"] == root["id"]])


def test_recent_missions_are_filtered_before_the_limit(team):
    from app.net import a2a
    from app.net.models import NetA2AMission
    with SessionLocal() as s:
        other = team["sergey"]["id"]
        from app.net.models import NetAgent
        dept = s.get(NetAgent, other).department_id
        mine = NetA2AMission(title="Моя старая", department_id=s.get(NetAgent, team["vadim"]["id"]).department_id,
                             origin_agent_id=team["vadim"]["id"], status="done", closed_at=now() - dt.timedelta(days=2))
        s.add(mine)
        for i in range(10):
            s.add(NetA2AMission(title=f"Чужая {i}", department_id=dept, origin_agent_id=other, status="done",
                                closed_at=now() - dt.timedelta(hours=i)))
        s.commit()
    board = a2a.board({"id": team["vadim"]["user_id"], "role": "user", "username": "vadim"})
    assert [m["title"] for m in board["recent"]] == ["Моя старая"]


def test_threads_between_agents_and_services(team):
    """The page's threads: agent → service by the journal, the gateway and the memory; agent → agent by the mission."""
    from app.net import a2a, journal
    from app.net.models import NetSpend
    vadim = team["vadim"]
    for action in ("mcp.files_read", "mcp.files_read", "mcp.hub_search", "mcp.notify_me", "mcp.whoami"):
        journal.log(action, "", {}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    with SessionLocal() as s:
        s.add(NetSpend(day=now().strftime("%Y-%m-%d"), agent_id=vadim["id"], role="", cost=0.01))
        s.add(NetSpend(day=now().strftime("%Y-%m-%d"), agent_id=vadim["id"], role="workers", cost=0.001))
        s.commit()
    a2a.ask_help(vadim["ctx"], "Нити", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    task = a2a.assign(vadim["ctx"], member["id"], "Лист 2")
    a2a.report(team[who]["ctx"], task["task_id"], "work", "читаю")
    a2a.note(team[who]["ctx"], "датчики 4–20 мА")
    board = a2a.board({"id": vadim["user_id"], "role": "superuser", "username": "sysai"})
    f = board["flows"]
    svc = {s_["key"]: s_ for s_ in f["services"]}
    assert svc["files"]["w"] == 2 and svc["hub"]["w"] == 1 and svc["telegram"]["w"] == 1
    assert svc["gateway"]["w"] == 1 and svc["swarm"]["w"] == 1 and svc["memory"]["w"] >= 1
    links = {(l["a"], l["b"]): l for l in f["links"]}
    files = links[(f"agent:{vadim['id']}", "svc:files")]
    assert files["w"] == 2 and files["live"] is True
    team_thread = links[(f"agent:{vadim['id']}", f"agent:{team[who]['id']}")]
    assert team_thread["kind"] == "a2a" and team_thread["w"] >= 3 and team_thread["live"] is True
    assert (f"agent:{team[who]['id']}", "svc:memory") in links


def test_approval_rechecks_the_window_and_hermes(team):
    """An approval comes later than the request: a closed window or a stopped Hermes declines it."""
    from app.net import a2a
    from app.net.models import NetA2APersona
    for key in ("irina", "algerd", "dmitry"):
        a2a.poll(team[key]["ctx"], {"owner_idle": 5})
    wait = a2a.ask_help(team["vadim"]["ctx"], "Смета", count=1, anywhere=True)["waiting_approval"]
    with SessionLocal() as s:
        row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == team["sergey"]["id"]).one()
        row.polled_at = now() - dt.timedelta(hours=1)  # the window of Сергей closed after the request
        s.commit()
    with pytest.raises(a2a.A2AError):
        a2a.approve(wait[0]["member_id"], True, by="sysai")
    a2a.poll(team["sergey"]["ctx"], {"ready": False, "owner_idle": 3600})
    assert a2a.poll(team["sergey"]["ctx"], {"ready": True, "owner_idle": 3600})["member"] is None


def test_owner_of_a_department_less_agent_cannot_see_it_or_other_unassigned_agents(team):
    from app.net import a2a
    from app.net.models import NetAgent
    with SessionLocal() as s:
        s.get(NetAgent, team["vadim"]["id"]).department_id = None
        s.get(NetAgent, team["sergey"]["id"]).department_id = None
        s.commit()
    a2a.ask_help(team["sergey"]["ctx"], "Чужая миссия без отдела", count=1)
    board = a2a.board({"id": team["vadim"]["user_id"], "role": "user", "username": "vadim"})
    names = {p["agent"] for g in board["groups"].values() for p in g}
    assert names == {"opo-irina", "opo-algerd", "opo-dmitry"}
    assert not any(m["title"] == "Чужая миссия без отдела" for m in board["missions"])


def test_team_threads_count_only_the_window(team):
    from app.net import a2a
    from app.net.models import NetA2AEvent
    a2a.ask_help(team["vadim"]["ctx"], "Старая миссия", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    a2a.assign(team["vadim"]["ctx"], member["id"], "Лист 1")
    with SessionLocal() as s:
        for e in s.query(NetA2AEvent):
            e.at = now() - dt.timedelta(days=3)
        s.commit()
    board = a2a.board({"id": team["vadim"]["user_id"], "role": "superuser", "username": "sysai"})
    team_links = [l for l in board["flows"]["links"] if l["kind"] == "a2a"]
    # the member still hangs on its thread to the leader, but the old exchanges do not weigh on it
    assert team_links and all(l["w"] == 0 and not l["live"] for l in team_links)


def test_a_promoted_leader_is_marked_in_the_poll(team):
    from app.net import a2a
    me = {"id": team["vadim"]["user_id"], "role": "user", "username": "vadim"}
    a2a.ask_help(team["vadim"]["ctx"], "Повышение", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    assert a2a.poll(team["vadim"]["ctx"], {"owner_idle": 3600})["member"]["promoted"] is False
    a2a.set_lend(team["vadim"]["id"], False, me)
    got = a2a.poll(team[who]["ctx"], {"ready": True, "owner_idle": 3600})["member"]
    assert got["role"] == "leader" and got["promoted"] is True


def test_a_late_recall_for_an_old_membership_does_not_touch_a_new_mission(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Первая", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    assert a2a.depart(team[who]["ctx"], "хозяин написал", "recalled", member["id"])["was"] == "working"
    # the agent leads its own mission now; the repeated recall of the old membership comes late
    own = a2a.ask_help(team[who]["ctx"], "Своя", count=1)
    assert a2a.depart(team[who]["ctx"], "повтор", "recalled", member["id"])["was"] is None
    lead = a2a.poll(team[who]["ctx"], {"owner_idle": 3600})["member"]
    assert lead["role"] == "leader" and lead["mission"]["id"] == own["mission_id"]


def test_the_constellation_shows_every_dependency(team):
    """The map's field: every tool by name, every model, every bank and skill and folder; the swarm's bees and the
    sub-agents of the last minutes; the feed of what just happened."""
    from app.net import a2a, access, journal
    from app.net.models import NetMemory, NetSpend
    vadim, irina = team["vadim"], team["irina"]
    for action in ("mcp.files_read", "mcp.files_read", "mcp.hub_search", "mcp.a2a_status", "mcp.denied"):
        journal.log(action, "", {}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    journal.log("hub.take", "skill:plc-check", {}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    journal.log("files.put", "file:ОПО/Благовещенск/spec.xlsx", {}, actor="opo-vadim", actor_kind="agent",
                agent_id=vadim["id"])
    day = now().strftime("%Y-%m-%d")
    with SessionLocal() as s:
        s.add(NetSpend(day=day, agent_id=vadim["id"], role="", model="anthropic/claude-sonnet", cost=0.01))
        s.add(NetSpend(day=day, agent_id=vadim["id"], role="vision", model="google/gemini-flash", cost=0.01))
        s.add(NetSpend(day=day, agent_id=vadim["id"], role="", model="qwen/qwen3", cost=0.01,  # his own call, long ago
                       at=now() - dt.timedelta(hours=5)))
        for conv in ("a1", "a1", "b2"):
            s.add(NetSpend(day=day, agent_id=vadim["id"], role="workers", model="qwen/qwen3", conv=conv, cost=0.001))
        for conv in ("c1", "c2", "c3"):
            s.add(NetSpend(day=day, agent_id=irina["id"], role="swarm", model="deepseek/v3", conv=conv, cost=0.001))
        s.add(NetSpend(day=day, agent_id=irina["id"], role="workers", model="qwen/qwen3", conv="old", cost=0.001,
                       at=now() - dt.timedelta(hours=3)))
        s.add(NetMemory(agent_id=vadim["id"], bank="sysai", text="x", digest="d1"))
        s.commit()
    access.set_agent_swarm(irina["id"], True, 8, 4, by="test")
    board = a2a.board({"id": vadim["user_id"], "role": "superuser", "username": "sysai"})
    sky = board["flows"]["map"]
    nodes = {n["id"]: n for n in sky["nodes"]}
    assert nodes["tool:files_read"]["group"] == "files" and nodes["tool:files_read"]["w"] == 2
    assert nodes["tool:a2a_status"]["group"] == "a2a" and "tool:denied" not in nodes
    assert nodes["skill:plc-check"]["group"] == "skill" and nodes["folder:ОПО/Благовещенск"]["group"] == "folder"
    assert nodes["model:anthropic/claude-sonnet"]["name"] == "claude-sonnet" and "model:google/gemini-flash" in nodes
    assert nodes["bank:sysai"]["group"] == "bank"
    uses = {(u["a"], u["b"]): u for u in sky["uses"]}
    assert uses[(f"agent:{vadim['id']}", "tool:files_read")]["live"] is True
    assert uses[(f"agent:{vadim['id']}", "model:google/gemini-flash")]["role"] == "зрение"
    me, her = sky["agents"][str(vadim["id"])], sky["agents"][str(irina["id"])]
    assert len(me["subs"]) == 2 and {b["w"] for b in me["subs"]} == {2, 1} and not me["swarm"]["on"]
    assert her["swarm"]["on"] and her["swarm"]["cells"] == 8 and len(her["swarm"]["bees"]) == 3
    assert her["subs"] == []  # the conversation of three hours ago is over
    vias = [u for u in sky["uses"] if u["a"] == f"agent:{vadim['id']}" and u["b"] == "model:qwen/qwen3" and u["kind"] == "via"]
    own = [u for u in sky["uses"] if u["a"] == f"agent:{vadim['id']}" and u["b"] == "model:qwen/qwen3" and u["kind"] == "use"]
    assert len(vias) == 1 and len(own) == 1
    assert own[0]["w"] == 1 and own[0]["live"] is False  # his own hair stays quiet while only his sub-agents work
    via = vias[0]  # the sub-agents' model knows its caller and its time
    assert via["kind"] == "via" and via["role"] == "субагент" and via["live"] is True and nodes["model:qwen/qwen3"]["live"]
    assert uses[(f"agent:{irina['id']}", "model:deepseek/v3")]["role"] == "поток роя"
    links = {(l["a"], l["b"]): l for l in board["flows"]["links"]}
    assert links[(f"agent:{irina['id']}", "svc:swarm")]["w"] == 4  # three bees and the old sub-agent: the swarm service
    assert (f"agent:{irina['id']}", "svc:gateway") not in links
    assert sky["feed"] and sky["feed"][0]["agent"] in (vadim["id"], irina["id"])
    assert all(f["to"] != "tool:denied" for f in sky["feed"])
    log = sky["logs"][str(vadim["id"])]  # the log the page shows on hover: every kind of exchange, newest first
    kinds = {f["group"] for f in log}
    assert {"files", "skill", "folder", "model", "bank", "sub"} <= kinds
    assert sum(f["group"] not in ("swarm", "sub") for f in log) <= a2a.LOG_SIZE
    assert any(f["to"] == "bank:sysai" and "запись в sysai" in f["text"] for f in log)
    assert [f["at"] for f in log] == sorted((f["at"] for f in log), reverse=True)
    assert set(sky["cursor"]) == {"e", "s", "m", "a"}


def test_the_pulse_gives_only_what_came_after_the_cursor(team, client):
    """The page polls /agents/a2a/pulse every second: only the new exchanges, each with its thread, and a new cursor."""
    from app.net import a2a, journal
    vadim = team["vadim"]
    me = {"id": vadim["user_id"], "role": "superuser", "username": "sysai"}
    first = a2a.pulse(me, None)
    journal.log("mcp.memory_recall", "", {"args": {"query": "уставки насосов"}, "ok": True, "ms": 41},
                actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    got = a2a.pulse(me, first["cursor"])
    assert [i["to"] for i in got["items"]] == ["tool:memory_recall"]
    item = got["items"][0]
    assert item["group"] == "memory" and "query: уставки насосов" in item["text"] and item["ms"] == 41 and item["ok"]
    assert a2a.pulse(me, got["cursor"])["items"] == []
    r = client.get("/agents/a2a/pulse", params=first["cursor"])  # the page: the same through the route
    assert r.status_code == 200 and [i["to"] for i in r.json()["items"]] == ["tool:memory_recall"]
    # a burst bigger than one poll: the rest comes on the next one, nothing is skipped
    for n in range(230):
        journal.log("mcp.files_read", "", {"args": {"path": f"f{n}"}}, actor="opo-vadim", actor_kind="agent", agent_id=vadim["id"])
    one = a2a.pulse(me, got["cursor"])
    two = a2a.pulse(me, one["cursor"])
    paths = [i["text"] for i in one["items"] + two["items"]]
    assert len(one["items"]) == 200 and len(two["items"]) == 30 and len(set(paths)) == 230


def test_a_bee_of_the_window_is_counted_as_the_swarm():
    """A bee is a plain Hermes session without the «sysai» tag: the first line of its task names it to the gateway."""
    from app.net import gateway
    bee = {"model": "sysai/cheap", "messages": [{"role": "system", "content": "Ты агент"},
                                                 {"role": "user", "content": "Сота роя SYSAI — отвечай только по своей части.\nЛист 3"}]}
    assert gateway.draft(bee).role == "swarm"
    plain = {"model": "sysai/cheap", "messages": [{"role": "user", "content": "Расскажи про сота роя SYSAI"}]}
    assert gateway.draft(plain).role == ""
    tagged = {**bee, "sysai": {"role": "workers"}}
    assert gateway.draft(tagged).role == "workers"


def test_the_planner_and_the_arbiter_of_a_swarm_are_not_bees():
    """4 cells showed as 6-8 bees: the planner and the arbiter are the swarm's coordinator (role=lead), not bees."""
    from app.net import gateway
    lead = {"model": "sysai/cheap", "messages": [{"role": "user",
            "content": "Координатор роя SYSAI — делит работу и сводит ответы сот.\nРаздели на 4 части"}]}
    assert gateway.draft(lead).role == "lead"


def test_a_status_request_reaches_the_whole_branch_on_the_map(team):
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Ветка", count=1)
    who, member = _invited(team)
    a2a.join(team[who]["ctx"], member["id"])
    a2a.ask_help(team[who]["ctx"], "Подветка", count=1)
    deep, sub = _invited(team)
    a2a.join(team[deep]["ctx"], sub["id"])
    a2a.status(team["vadim"]["ctx"], ask=True)
    board = a2a.board({"id": team["vadim"]["user_id"], "role": "superuser", "username": "sysai"})
    links = {(l["a"], l["b"]): l for l in board["flows"]["links"]}
    assert links[(f"agent:{team['vadim']['id']}", f"agent:{team[deep]['id']}")]["w"] >= 1  # the grandchild was asked too


def test_siyai_reads_the_agents_and_their_open_joint_work_only(team):
    """Сияй, asked «что делает агент Ирины?», sees the open joint work; after it is closed — nothing stale."""
    from app import ai_agents
    from app.net import a2a
    a2a.ask_help(team["vadim"]["ctx"], "Экраны элеватора", count=3)
    box = a2a.poll(team["irina"]["ctx"], {"ready": True, "owner_idle": 3600})
    a2a.join(team["irina"]["ctx"], box["member"]["id"])
    a2a.doing(team["irina"]["ctx"], "рисую окно насоса")
    assert ai_agents.look("как дела со сметой?", everyone=True) == []
    got = ai_agents.look("что сейчас делает Ирина?", everyone=True)
    irina = got[0]
    assert irina["name"] == "Ирина" and irina["joint_work"] == "Экраны элеватора" and irina["doing"] == "рисую окно насоса"
    a2a.close(team["vadim"]["ctx"], "готово")
    irina = ai_agents.look("что сейчас делает агент Ирина?", everyone=True)[0]
    assert irina["name"] == "Ирина" and irina["joint_work"] == "" and irina["doing"] == ""
    # an employee sees only the agents of his own computer
    assert ai_agents.look("что делает агент Ирины?", employee_id=None) == []
