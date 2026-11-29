"""A2A: the agents of a department work as a team (ОПО S6, docs/opo/A2A.md).

An agent with a heavy task calls the free ones (`ask_help`); whoever came is a member of its mission and the caller is
the leader. A member may call its own helpers — the leader of its branch — so a mission is a tree. Every agent has a
character and decides itself whether to come (`willingness`). The person of a helper writes to it — the window recalls
it (`depart`), its unfinished tasks go to the others with what it had done, and it goes back to its person.

The server alone decides who is free, who leads and where the tasks of a departed member go; the window only holds the
helper's Hermes session and shows the person what the agent is busy with."""
import datetime as dt
import hashlib
import random
import re

from .. import settings_store
from ..db import Department, Employee, SessionLocal, User, now
from . import journal as net_journal
from .models import NetA2AEvent, NetA2AMember, NetA2AMission, NetA2APersona, NetA2ATask, NetAgent

TRAITS = ("helpful", "curious", "careful", "social", "stamina")
TRAIT_RU = {"helpful": "отзывчивость", "curious": "любопытство", "careful": "осторожность", "social": "общительность",
            "stamina": "выносливость"}
ACTIVE = ("leader", "approval", "invited", "working")       # a member that still holds its agent
HOLDS = ("leader", "invited", "working")                    # the agent is taken (approval does not take it yet)
FINAL = ("left", "declined", "recalled", "released")
STATE_RU = {"leader": "лидер", "approval": "ждёт одобрения", "invited": "идёт на помощь", "working": "работает",
            "left": "ушёл", "declined": "отказался", "recalled": "вернулся к хозяину", "released": "свободен"}
TASK_STATES = ("todo", "work", "done", "blocked")
TASK_RU = {"todo": "ждёт", "work": "в работе", "done": "готово", "blocked": "нужна помощь"}
WILL_AT = 0.5                # the willingness from which an agent comes
POLL_FRESH = 60              # seconds: an open window asks every 5–10; older — the window is closed
MEMORY_CONTEXT = "a2a"


class A2AError(Exception):
    pass


def _int_setting(key: str, default: int, low: int, high: int) -> int:
    try:
        value = int(settings_store.get(key) if settings_store.get(key) not in (None, "") else default)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def enabled() -> bool:
    value = settings_store.get("a2a_on")
    return True if value is None else bool(value)


def idle_minutes() -> int:
    return _int_setting("a2a_idle_minutes", 10, 0, 240)


def max_members() -> int:
    return _int_setting("a2a_max_helpers", 12, 2, 40)


def max_depth() -> int:
    return _int_setting("a2a_max_depth", 3, 1, 6)


def _aware(value):
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=dt.timezone.utc)


# ----------------------------------------------------------------------------- the character
def default_traits(agent_id: int) -> dict:
    """Different for every agent, the same for one agent always: the traits from the hash of its number."""
    digest = hashlib.sha256(f"sysai-a2a-{agent_id}".encode()).digest()
    return {t: round(0.3 + (digest[i] / 255) * 0.65, 2) for i, t in enumerate(TRAITS)}


def clean_traits(raw, base: dict) -> dict:
    out = dict(base)
    for t in TRAITS:
        try:
            if isinstance(raw, dict) and raw.get(t) not in (None, ""):
                out[t] = round(max(0.0, min(1.0, float(raw[t]))), 2)
        except (TypeError, ValueError):
            raise A2AError(f"Черта «{TRAIT_RU[t]}» — число от 0 до 1")
    return out


def _first_name(text: str) -> str:
    parts = [p for p in re.split(r"\s+", (text or "").strip()) if p]
    if len(parts) >= 2 and parts[0][:1].isupper() and len(parts) == 3:  # «Иванов Пётр Сергеевич» — the name is second
        return parts[1]
    return parts[0] if parts else ""


def _character(traits: dict) -> str:
    said = []
    if traits["helpful"] >= 0.7:
        said.append("охотно помогает")
    if traits["curious"] >= 0.7:
        said.append("любит новое")
    if traits["careful"] >= 0.7:
        said.append("всё перепроверяет")
    if traits["social"] >= 0.7:
        said.append("держит всех в курсе")
    if traits["stamina"] <= 0.45:
        said.append("быстро устаёт от чужих задач")
    return ", ".join(said) or "спокойный, делает своё ровно"


def persona(s, agent: NetAgent) -> NetA2APersona:
    row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == agent.id).first()
    if row is None:
        row = NetA2APersona(agent_id=agent.id, traits=default_traits(agent.id))
        s.add(row)
        s.flush()
    if not row.traits:
        row.traits = default_traits(agent.id)
    return row


def _display(s, agent: NetAgent, row: NetA2APersona | None) -> str:
    if row is not None and row.display:
        return row.display
    if agent.employee_id:
        emp = s.get(Employee, agent.employee_id)
        if emp and _first_name(emp.name):
            return _first_name(emp.name)
    user = s.get(User, agent.user_id)
    name = _first_name((user.display_name if user else "") or "")
    return name or (user.username if user else agent.name)


def persona_view(s, agent: NetAgent, stamp=None) -> dict:
    row = persona(s, agent)
    traits = clean_traits(row.traits, default_traits(agent.id))
    stamp = stamp or now()
    free, why = _free(s, agent, row, stamp)
    user = s.get(User, agent.user_id)
    return {"agent_id": agent.id, "agent": agent.name, "name": _display(s, agent, row),
            "person": (user.display_name or user.username) if user else "", "user_id": agent.user_id,
            "department_id": agent.department_id, "character": row.character or _character(traits), "traits": traits,
            "lend": bool(row.lend), "window": _window_open(row, stamp), "own_busy": bool(row.own_busy),
            "free": free, "why": why, "mission": _holding(s, agent.id)}


# ----------------------------------------------------------------------------- who is free
def _window_open(row: NetA2APersona, stamp) -> bool:
    polled = _aware(row.polled_at)
    return bool(polled and (stamp - polled).total_seconds() <= POLL_FRESH)


def _holding(s, agent_id: int):
    """The mission the agent is taken by now (as a member that holds it), or None."""
    m = (s.query(NetA2AMember).join(NetA2AMission, NetA2AMission.id == NetA2AMember.mission_id)
         .filter(NetA2AMember.agent_id == agent_id, NetA2AMember.state.in_(HOLDS), NetA2AMission.status == "open")
         .order_by(NetA2AMember.id.desc()).first())
    return m.mission_id if m else None


def _free(s, agent: NetAgent, row: NetA2APersona, stamp) -> tuple:
    if agent.status != "active":
        return False, "агент выключен"
    if not row.lend:
        return False, "хозяин не отпускает в команду"
    if not _window_open(row, stamp):
        return False, "окно агента закрыто"
    if not row.ready:
        return False, "Hermes не запущен"
    if row.own_busy:
        return False, "занят задачей хозяина"
    seen = _aware(row.owner_seen_at)
    if seen and (stamp - seen).total_seconds() < idle_minutes() * 60:
        return False, "хозяин за компьютером"
    if _holding(s, agent.id):
        return False, "уже в другой миссии"
    return True, "свободен"


# ----------------------------------------------------------------------------- the will
def _words(text: str) -> set:
    return {w for w in re.findall(r"[a-zа-яё0-9]{3,}", (text or "").lower())}


def _helped_today(s, agent_id: int, stamp) -> int:
    start = stamp.replace(hour=0, minute=0, second=0, microsecond=0)
    return (s.query(NetA2AMember).filter(NetA2AMember.agent_id == agent_id, NetA2AMember.parent_id.isnot(None),
                                         NetA2AMember.state.notin_(("declined", "approval")),
                                         NetA2AMember.joined_at >= start).count())


def willingness(traits: dict, *, skills: list, agent_skills: list, text: str, helped_today: int,
                seed: str) -> tuple:
    """(0..1, the reasons): the agent decides itself. The jitter is fixed per «mission + agent», so the agent does not
    change its mind between two questions of the same call."""
    score = traits["helpful"]
    reasons = []
    wanted = {str(x).lower() for x in skills or [] if str(x).strip()}
    mine = {str(x).lower() for x in agent_skills or []}
    words = _words(text)
    hits = (wanted & mine) | {m for m in mine if m in words or any(part in words for part in m.split("-") if len(part) > 3)}
    if hits:
        score += 0.2
        reasons.append("знаю " + ", ".join(sorted(hits)[:3]))
    elif traits["curious"] >= 0.65:
        score += 0.1
        reasons.append("интересно, разберусь")
    if helped_today:
        tired = helped_today * (1.0 - traits["stamina"]) * 0.2
        score -= tired
        if tired >= 0.1:
            reasons.append(f"уже {helped_today}-я задача за день")
    if traits["careful"] >= 0.75 and words & {"срочно", "быстро", "без", "проверки"}:
        score -= 0.15
        reasons.append("не люблю спешку без проверки")
    if traits["social"] >= 0.7:
        score += 0.05
    score += random.Random(seed).uniform(-0.1, 0.1)
    return round(max(0.0, min(1.0, score)), 2), reasons


def _say(name: str, yes: bool, reasons: list, free_why: str = "") -> str:
    if free_why:
        return f"{name}: не могу — {free_why}"
    tail = "; ".join(reasons)
    if yes:
        return f"{name}: иду помогать" + (f" — {tail}" if tail else "")
    return f"{name}: в этот раз пас" + (f" — {tail}" if tail else "")


# ----------------------------------------------------------------------------- the journal and the memory
def _event(s, mission_id: int, kind: str, text: str, agent_id=None, data=None) -> None:
    s.add(NetA2AEvent(mission_id=mission_id, agent_id=agent_id, kind=kind[:16], text=(text or "")[:4000], data=data))


def _remember(agent_id, text: str, mission_id: int) -> None:
    """Into the company's shared memory (the journal of Hindsight, sent on by memory.remember)."""
    from . import access, memory
    try:
        memory.remember(agent_id, access.MEMORY_BANK, text, f"{MEMORY_CONTEXT}:mission:{mission_id}")
    except Exception:  # noqa: BLE001 — the memory must never break the team's work
        pass


def _poke(agent_ids) -> None:
    from . import live
    ids = [i for i in agent_ids if i]
    if ids:
        live.poke(ids, "a2a")


# ----------------------------------------------------------------------------- members and the tree
def _member_of(s, agent_id: int, states=HOLDS) -> NetA2AMember | None:
    return (s.query(NetA2AMember).join(NetA2AMission, NetA2AMission.id == NetA2AMember.mission_id)
            .filter(NetA2AMember.agent_id == agent_id, NetA2AMember.state.in_(states), NetA2AMission.status == "open")
            .order_by(NetA2AMember.id.desc()).first())


def _need_member(s, agent_id: int) -> NetA2AMember:
    m = _member_of(s, agent_id, ("leader", "working"))
    if m is None:
        raise A2AError("Ты сейчас не в миссии: позови помощь (a2a_ask_help) или прими приглашение")
    return m


def _depth(s, member: NetA2AMember) -> int:
    d = 0
    while member.parent_id:
        member = s.get(NetA2AMember, member.parent_id)
        d += 1
    return d


def _ancestors(s, member: NetA2AMember) -> list:
    out = []
    while member.parent_id:
        member = s.get(NetA2AMember, member.parent_id)
        out.append(member.id)
    return out


def _children(s, member_id: int, states=ACTIVE) -> list:
    return (s.query(NetA2AMember).filter(NetA2AMember.parent_id == member_id, NetA2AMember.state.in_(states))
            .order_by(NetA2AMember.joined_at, NetA2AMember.id).all())


def _subtree(s, member_id: int) -> list:
    out, todo = [], [member_id]
    while todo:
        for c in _children(s, todo.pop(), ("working", "invited")):
            out.append(c)
            todo.append(c.id)
    return out


def _name_of(s, agent_id) -> str:
    agent = s.get(NetAgent, agent_id) if agent_id else None
    return _display(s, agent, s.query(NetA2APersona).filter(NetA2APersona.agent_id == agent.id).first()) if agent else "?"


def _skills_of(agent: NetAgent) -> list:
    state = agent.hub_state if isinstance(agent.hub_state, dict) else {}
    out = []
    for part in ("skills", "tools"):
        if isinstance(state.get(part), dict):
            out.extend(state[part].keys())
    return out


# ----------------------------------------------------------------------------- what the window says
def poll(ctx, data: dict) -> dict:
    """The window of the agent, every 5–10 seconds: its state in; what the agent has to do in the team out."""
    data = data if isinstance(data, dict) else {}
    stamp = now()
    with SessionLocal() as s:
        agent = s.get(NetAgent, ctx.agent_id)
        row = persona(s, agent)
        row.polled_at = stamp
        row.ready = bool(data.get("ready", True))
        row.own_busy = bool(data.get("busy"))
        try:
            idle = float(data.get("owner_idle")) if data.get("owner_idle") is not None else None
        except (TypeError, ValueError):
            idle = None
        if idle is not None:
            row.owner_seen_at = stamp - dt.timedelta(seconds=max(0.0, idle))
        s.commit()
        return inbox(s, agent, stamp)


def inbox(s, agent: NetAgent, stamp=None) -> dict:
    stamp = stamp or now()
    out = {"on": enabled(), "me": persona_view(s, agent, stamp), "member": None, "lead": [], "orders": []}
    m = _member_of(s, agent.id, ("invited", "working", "leader"))
    if m is not None:
        mission = s.get(NetA2AMission, m.mission_id)
        view = mission_view(s, mission)
        out["member"] = {"id": m.id, "state": m.state, "role": "leader" if m.parent_id is None else "helper",
                         "mission": {"id": mission.id, "title": mission.title, "goal": mission.goal},
                         "leader": _name_of(s, mission.origin_agent_id) if m.parent_id else out["me"]["name"],
                         "parent": _name_of(s, s.get(NetA2AMember, m.parent_id).agent_id) if m.parent_id else "",
                         "tasks": [t for t in view["tasks"] if t["member_id"] == m.id],
                         "notes": [e for e in view["events"] if e["kind"] == "note"][:12]}
        if m.parent_id is None or _children(s, m.id):
            out["lead"].append(view)
        for t in s.query(NetA2ATask).filter(NetA2ATask.member_id == m.id, NetA2ATask.seen.is_(False)):
            out["orders"].append({"kind": "task", "task_id": t.id, "title": t.title, "details": t.details,
                                  "from": _name_of(s, s.get(NetA2AMember, t.by_member_id).agent_id) if t.by_member_id else "",
                                  "handed_from": t.handed_from})
        if m.status_asked_at is not None:
            out["orders"].append({"kind": "status", "asked_at": m.status_asked_at})
    return out


def seen(ctx, data: dict) -> dict:
    """The window handed the orders to the helper's session: the tasks are not sent again."""
    ids = [int(i) for i in (data or {}).get("tasks") or [] if str(i).isdigit()]
    with SessionLocal() as s:
        m = _member_of(s, ctx.agent_id, ("working", "leader", "invited"))
        if m is None:
            return {"ok": True}
        for t in s.query(NetA2ATask).filter(NetA2ATask.member_id == m.id, NetA2ATask.id.in_(ids or [0])):
            t.seen = True
        s.commit()
    return {"ok": True}


def doing(ctx, line: str) -> dict:
    """One line of what the helper's session does now (the log of the window, shown on the page and to the leader)."""
    with SessionLocal() as s:
        m = _member_of(s, ctx.agent_id, ("working", "leader"))
        if m is not None:
            m.doing = str(line or "")[:300]
            s.commit()
    return {"ok": True}


# ----------------------------------------------------------------------------- the team's work
def ask_help(ctx, title: str, goal: str = "", skills=None, count: int = 2, anywhere: bool = False) -> dict:
    if not enabled():
        raise A2AError("Команда агентов выключена в SYSAI (настройка a2a_on)")
    title = str(title or "").strip()[:200]
    if not title:
        raise A2AError("Нужна задача (title): что надо сделать вместе")
    try:
        count = max(1, min(8, int(count or 2)))
    except (TypeError, ValueError):
        raise A2AError("count — сколько помощников, число от 1 до 8")
    skills = [str(x)[:40] for x in (skills or []) if str(x).strip()][:10]
    stamp = now()
    with SessionLocal() as s:
        me = s.get(NetAgent, ctx.agent_id)
        mine = _member_of(s, me.id, ("leader", "working"))
        if mine is None:
            if _member_of(s, me.id, ("invited",)):
                raise A2AError("Сначала прими приглашение в миссию, куда тебя позвали")
            mission = NetA2AMission(title=title, goal=str(goal or "")[:8000], department_id=me.department_id,
                                    origin_agent_id=me.id)
            s.add(mission)
            s.flush()
            mine = NetA2AMember(mission_id=mission.id, agent_id=me.id, state="leader", will=1.0, why="позвал помощь")
            s.add(mine)
            s.flush()
            _event(s, mission.id, "ask", f"{_display(s, me, persona(s, me))} зовёт помощь: {title}", me.id,
                   {"count": count, "skills": skills})
        else:
            mission = s.get(NetA2AMission, mine.mission_id)
            if _depth(s, mine) + 1 > max_depth():
                raise A2AError(f"Дерево миссии не глубже {max_depth()} уровней: попроси лидера или раздай задачи своим")
            _event(s, mission.id, "ask", f"{_display(s, me, persona(s, me))} зовёт в свою ветку: {title}", me.id,
                   {"count": count, "skills": skills})
        taken = s.query(NetA2AMember).filter(NetA2AMember.mission_id == mission.id,
                                             NetA2AMember.state.in_(ACTIVE)).count()
        room = max(0, max_members() - taken)
        q = s.query(NetAgent).filter(NetAgent.status == "active", NetAgent.id != me.id)
        if not anywhere:
            q = q.filter(NetAgent.department_id == me.department_id) if me.department_id else q.filter(NetAgent.id == -1)
        scored, refused = [], []
        text = f"{title} {goal}"
        for agent in q.order_by(NetAgent.id).all():
            row = persona(s, agent)
            name = _display(s, agent, row)
            free, why = _free(s, agent, row, stamp)
            if not free:
                refused.append({"agent": agent.name, "name": name, "why": _say(name, False, [], why)})
                continue
            traits = clean_traits(row.traits, default_traits(agent.id))
            score, reasons = willingness(traits, skills=skills, agent_skills=_skills_of(agent), text=text,
                                         helped_today=_helped_today(s, agent.id, stamp), seed=f"{mission.id}:{agent.id}")
            scored.append((score, agent, name, reasons))
        scored.sort(key=lambda x: (-x[0], x[1].id))
        came, wait = [], []
        for score, agent, name, reasons in scored:
            yes = score >= WILL_AT and len(came) + len(wait) < min(count, room)
            if not yes:
                said = _say(name, False, reasons if score < WILL_AT else ["команда уже набрана"])
                refused.append({"agent": agent.name, "name": name, "will": score, "why": said})
                if score < WILL_AT:
                    _event(s, mission.id, "decline", said, agent.id, {"will": score})
                continue
            other = bool(me.department_id and agent.department_id != me.department_id)
            member = NetA2AMember(mission_id=mission.id, agent_id=agent.id, parent_id=mine.id,
                                  state="approval" if other else "invited", will=score, why=_say(name, True, reasons))
            s.add(member)
            s.flush()
            item = {"agent": agent.name, "name": name, "will": score, "why": member.why, "member_id": member.id,
                    "_id": agent.id}
            if other:
                wait.append(item)
                _event(s, mission.id, "approval", f"{name} из другого отдела — ждёт одобрения суперпользователя",
                       agent.id, {"member_id": member.id})
            else:
                came.append(item)
                _event(s, mission.id, "invite", member.why, agent.id, {"member_id": member.id, "will": score})
        s.commit()
        net_journal.log("a2a.ask", f"mission:{mission.id}", {"title": title, "came": [c["agent"] for c in came],
                                                             "wait": [w["agent"] for w in wait]},
                        actor=ctx.name, actor_kind="agent", agent_id=ctx.agent_id)
        _poke([c.pop("_id") for c in came])
        for w in wait:
            w.pop("_id")
        hint = ("Помощники идут: раздай им задачи (a2a_assign) и спрашивай статус (a2a_status ask=true)." if came else
                "Свободных нет — делай сам или позови позже; кто и почему не пришёл — в refused.")
        return {"mission_id": mission.id, "member_id": mine.id, "came": came, "waiting_approval": wait,
                "refused": refused[:20], "hint": hint}


def join(ctx, member_id: int) -> dict:
    with SessionLocal() as s:
        m = s.get(NetA2AMember, int(member_id))
        if m is None or m.agent_id != ctx.agent_id or m.state != "invited":
            raise A2AError("Приглашения нет или оно уже не действует")
        mission = s.get(NetA2AMission, m.mission_id)
        if mission.status != "open":
            m.state = "released"
            s.commit()
            raise A2AError("Миссия уже закрыта")
        m.state, m.joined_at = "working", now()
        _event(s, m.mission_id, "join", f"{_name_of(s, ctx.agent_id)} пришёл на помощь", ctx.agent_id,
               {"member_id": m.id})
        parent = s.get(NetA2AMember, m.parent_id)
        s.commit()
        _poke([parent.agent_id if parent else None])
        return {"ok": True, "mission_id": m.mission_id}


def decline(ctx, member_id: int, why: str = "") -> dict:
    with SessionLocal() as s:
        m = s.get(NetA2AMember, int(member_id))
        if m is None or m.agent_id != ctx.agent_id or m.state not in ("invited", "approval"):
            raise A2AError("Приглашения нет или оно уже не действует")
        m.state, m.left_at, m.why = "declined", now(), str(why or "отказался")[:300]
        name = _name_of(s, ctx.agent_id)
        _event(s, m.mission_id, "decline", f"{name}: {m.why}", ctx.agent_id, {"member_id": m.id})
        parent = s.get(NetA2AMember, m.parent_id)
        s.commit()
        _poke([parent.agent_id if parent else None])
        return {"ok": True}


def _target(s, mine: NetA2AMember, who) -> NetA2AMember:
    """A member of my branch (or me) by agent name, person's name or member id."""
    if who in (None, "", "me", "я"):
        return mine
    members = s.query(NetA2AMember).filter(NetA2AMember.mission_id == mine.mission_id,
                                           NetA2AMember.state.in_(("working", "invited", "leader"))).all()
    wanted = str(who).strip().lower()
    for m in members:
        agent = s.get(NetAgent, m.agent_id)
        if wanted in (str(m.id), agent.name.lower(), _name_of(s, m.agent_id).lower()):
            if m.id == mine.id or mine.id in _ancestors(s, m):
                return m
            raise A2AError(f"{_name_of(s, m.agent_id)} не в твоей ветке: задачи ему даёт его лидер")
    raise A2AError(f"В миссии нет участника «{who}»: смотри a2a_status")


def assign(ctx, to, title: str, details: str = "") -> dict:
    title = str(title or "").strip()[:200]
    if not title:
        raise A2AError("Нужна задача (title)")
    with SessionLocal() as s:
        mine = _need_member(s, ctx.agent_id)
        target = _target(s, mine, to)
        task = NetA2ATask(mission_id=mine.mission_id, member_id=target.id, by_member_id=mine.id, title=title,
                          details=str(details or "")[:8000], seen=target.id == mine.id)
        s.add(task)
        s.flush()
        _event(s, mine.mission_id, "assign", f"{_name_of(s, ctx.agent_id)} → {_name_of(s, target.agent_id)}: {title}",
               ctx.agent_id, {"task_id": task.id, "to": target.id, "from": mine.id})
        s.commit()
        _poke([target.agent_id])
        return {"task_id": task.id, "to": _name_of(s, target.agent_id)}


def report(ctx, task_id=None, state: str = "work", text: str = "", swarm=None) -> dict:
    state = str(state or "work")
    if state not in TASK_STATES:
        raise A2AError("state — todo, work, done или blocked")
    with SessionLocal() as s:
        mine = _need_member(s, ctx.agent_id)
        line = str(text or "").strip()
        task = None
        if task_id not in (None, ""):
            task = s.get(NetA2ATask, int(task_id))
            if task is None or task.member_id != mine.id:
                raise A2AError("Это не твоя задача: смотри a2a_status")
            task.state, task.updated_at = state, now()
            if line:
                task.result = line[:8000]
        if swarm is not None:
            mine.swarm = bool(swarm)
        if line:
            mine.doing = line[:300]
        mine.status_asked_at = None
        name = _name_of(s, ctx.agent_id)
        label = f"«{task.title}» — {TASK_RU[state]}" if task else TASK_RU[state]
        _event(s, mine.mission_id, "report", f"{name}: {label}" + (f". {line}" if line else ""), ctx.agent_id,
               {"task_id": task.id if task else None, "state": state, "swarm": mine.swarm})
        parent = s.get(NetA2AMember, mine.parent_id) if mine.parent_id else None
        s.commit()
        _poke([parent.agent_id if parent else None])
        return {"ok": True}


def note(ctx, text: str) -> dict:
    text = str(text or "").strip()
    if not text:
        raise A2AError("Пустая заметка")
    with SessionLocal() as s:
        mine = _need_member(s, ctx.agent_id)
        mission_id = mine.mission_id
        _event(s, mission_id, "note", text[:4000], ctx.agent_id)
        s.commit()
    _remember(ctx.agent_id, text, mission_id)
    return {"ok": True, "shared": True}


def status(ctx, ask: bool = False) -> dict:
    with SessionLocal() as s:
        mine = _member_of(s, ctx.agent_id, ("leader", "working", "invited"))
        if mine is None:
            raise A2AError("Ты сейчас не в миссии")
        asked = []
        if ask:
            for m in _subtree(s, mine.id):
                if m.state == "working":
                    m.status_asked_at = now()
                    asked.append(m.agent_id)
            if asked:
                _event(s, mine.mission_id, "ask_status",
                       f"{_name_of(s, ctx.agent_id)} просит статус у: " + ", ".join(_name_of(s, a) for a in asked),
                       ctx.agent_id)
            s.commit()
        view = mission_view(s, s.get(NetA2AMission, mine.mission_id))
        view["me"] = {"member_id": mine.id, "role": "leader" if mine.parent_id is None else "helper",
                      "branch": [m.id for m in _subtree(s, mine.id)]}
    _poke(asked)
    return view


def depart(ctx, why: str = "", kind: str = "recalled") -> dict:
    """The agent goes away from its mission: «recalled» — its person wrote to it, «left» — it decided itself."""
    with SessionLocal() as s:
        m = _member_of(s, ctx.agent_id, ("leader", "working", "invited"))
        if m is None:
            return {"ok": True, "was": None}
        out = _depart(s, m, kind, why)
        s.commit()
    _poke(out.pop("_poke", []))
    return out


def _depart(s, m: NetA2AMember, kind: str, why: str) -> dict:
    name = _name_of(s, m.agent_id)
    mission = s.get(NetA2AMission, m.mission_id)
    stamp = now()
    was_state = m.state
    m.state, m.left_at, m.why, m.status_asked_at = kind, stamp, (why or STATE_RU[kind])[:300], None
    poke = []
    children = _children(s, m.id, ("working", "invited"))
    parent = s.get(NetA2AMember, m.parent_id) if m.parent_id else None
    heir = None
    if parent is None:  # the leader goes: the branch is led by the one who came first
        heir = next((c for c in children if c.state == "working"), None)
        if heir is None:
            mission.status, mission.closed_at, mission.closed_by = "stopped", stamp, f"{name} ({STATE_RU[kind]})"
            for c in children:
                c.state, c.left_at = "released", stamp
                poke.append(c.agent_id)
            _event(s, mission.id, "stop", f"{name} {STATE_RU[kind]} — помощников нет, миссия остановлена", m.agent_id)
            return {"ok": True, "was": was_state, "mission_id": mission.id, "handed": [], "_poke": poke}
        heir.parent_id, heir.state = None, "leader"
        mission.origin_agent_id = heir.agent_id
        _event(s, mission.id, "leader", f"{name} {STATE_RU[kind]}; миссию ведёт {_name_of(s, heir.agent_id)}",
               heir.agent_id)
        poke.append(heir.agent_id)
        new_parent = heir
    else:
        new_parent = parent
    for c in children:
        if c is not heir:
            c.parent_id = new_parent.id
            poke.append(c.agent_id)
    # the unfinished tasks — to the least busy working one of the same branch, or the parent, with what was done
    open_tasks = s.query(NetA2ATask).filter(NetA2ATask.member_id == m.id, NetA2ATask.state.in_(("todo", "work", "blocked"))).all()
    pool = [c for c in _children(s, new_parent.id, ("working",)) if c.id != m.id]
    reports = [e.text for e in s.query(NetA2AEvent).filter(NetA2AEvent.mission_id == mission.id,
                                                           NetA2AEvent.agent_id == m.agent_id,
                                                           NetA2AEvent.kind.in_(("report", "note")))
               .order_by(NetA2AEvent.id.desc()).limit(8)]
    handed = []
    for task in open_tasks:
        load = {c.id: s.query(NetA2ATask).filter(NetA2ATask.member_id == c.id,
                                                 NetA2ATask.state.in_(("todo", "work"))).count() for c in pool}
        to = min(pool, key=lambda c: (load[c.id], c.joined_at or stamp, c.id)) if pool else new_parent
        task.member_id, task.handed_from, task.seen, task.updated_at = to.id, name, False, stamp
        task.state = "todo" if task.state != "blocked" else "blocked"
        if reports:
            task.details = (task.details + "\n\nСделано до передачи (" + name + "):\n- " + "\n- ".join(reversed(reports)))[:8000]
        handed.append({"task_id": task.id, "title": task.title, "to": _name_of(s, to.agent_id)})
        poke.append(to.agent_id)
    said = f"{name} {STATE_RU[kind]}" + (f" ({why})" if why else "")
    if handed:
        said += "; задачи → " + ", ".join(f"«{h['title']}» — {h['to']}" for h in handed)
    _event(s, mission.id, kind if kind in ("recalled", "left") else "leave", said, m.agent_id, {"handed": handed})
    if parent is not None:
        poke.append(parent.agent_id)
    return {"ok": True, "was": was_state, "mission_id": mission.id, "handed": handed, "_poke": poke}


def close(ctx, summary: str = "") -> dict:
    with SessionLocal() as s:
        mine = _need_member(s, ctx.agent_id)
        if mine.parent_id is not None:
            raise A2AError("Закрыть миссию может только её лидер; ты — отчитайся ему (a2a_report state=done)")
        mission = s.get(NetA2AMission, mine.mission_id)
        out = _finish(s, mission, "done", str(summary or "").strip(), _name_of(s, ctx.agent_id))
        s.commit()
    if out["summary"]:
        _remember(ctx.agent_id, f"Итог миссии «{out['title']}»: {out['summary']}", out["mission_id"])
    _poke(out.pop("_poke"))
    return out


def _finish(s, mission: NetA2AMission, status_: str, summary: str, by: str) -> dict:
    stamp = now()
    mission.status, mission.closed_at, mission.closed_by, mission.summary = status_, stamp, by, summary[:8000]
    poke = []
    for m in s.query(NetA2AMember).filter(NetA2AMember.mission_id == mission.id, NetA2AMember.state.in_(ACTIVE)):
        if m.state != "leader":
            m.state, m.left_at = "released", stamp
        poke.append(m.agent_id)
    _event(s, mission.id, "done" if status_ == "done" else "stop",
           (f"Миссия закрыта ({by}): {summary}" if status_ == "done" else f"Миссию остановил {by}") if summary or status_ != "done"
           else f"Миссия закрыта ({by})")
    return {"ok": True, "mission_id": mission.id, "title": mission.title, "summary": summary, "_poke": poke}


# ----------------------------------------------------------------------------- people: rights and characters
def approve(mission_member_id: int, yes: bool, by: str) -> dict:
    with SessionLocal() as s:
        m = s.get(NetA2AMember, int(mission_member_id))
        if m is None or m.state != "approval":
            raise A2AError("Нечего одобрять: вызов уже решён")
        name = _name_of(s, m.agent_id)
        if yes:
            m.state = "invited"
            _event(s, m.mission_id, "approved", f"{by} одобрил: {name} идёт на помощь из другого отдела", m.agent_id)
        else:
            m.state, m.left_at = "declined", now()
            _event(s, m.mission_id, "decline", f"{by} не одобрил вызов {name}", m.agent_id)
        parent = s.get(NetA2AMember, m.parent_id)
        agent_id = m.agent_id
        s.commit()
    _poke([agent_id] if yes else [parent.agent_id if parent else None])
    return {"ok": True}


def stop(mission_id: int, by: str) -> dict:
    with SessionLocal() as s:
        mission = s.get(NetA2AMission, int(mission_id))
        if mission is None or mission.status != "open":
            raise A2AError("Миссия уже закрыта")
        out = _finish(s, mission, "stopped", "", by)
        s.commit()
    _poke(out.pop("_poke"))
    return out


def recall_by_person(agent_id: int, by: str) -> dict:
    """«Вернуть агента» на странице: то же, что сообщение хозяина в окне."""
    from .agents import AgentCtx
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None:
            raise A2AError("Нет такого агента")
    ctx = AgentCtx(agent_id=agent.id, name=agent.name, user_id=agent.user_id, username=by, role="", department_id=None,
                   employee_id=None, token_id=0)
    return depart(ctx, f"вернул {by}", "recalled")


def set_lend(agent_id: int, lend: bool, user: dict) -> dict:
    with SessionLocal() as s:
        agent = s.get(NetAgent, int(agent_id))
        if agent is None:
            raise A2AError("Нет такого агента")
        if user.get("role") != "superuser" and agent.user_id != user.get("id"):
            raise A2AError("Отпускать в команду может только хозяин агента или суперпользователь")
        row = persona(s, agent)
        row.lend, row.updated_at, row.updated_by = bool(lend), now(), user.get("username", "")
        s.commit()
    net_journal.log("a2a.lend", f"agent:{agent_id}", {"lend": bool(lend)}, actor=user.get("username", ""))
    if not lend:
        with SessionLocal() as s:
            agent = s.get(NetAgent, int(agent_id))
            m = _member_of(s, agent.id, ("working", "invited", "approval"))
        if m is not None:
            recall_by_person(int(agent_id), user.get("username", ""))
    return {"ok": True}


def set_persona(agent_id: int, display: str, character: str, traits: dict, by: str) -> dict:
    with SessionLocal() as s:
        agent = s.get(NetAgent, int(agent_id))
        if agent is None:
            raise A2AError("Нет такого агента")
        row = persona(s, agent)
        before = {"имя": row.display, "характер": row.character, "черты": row.traits}
        row.display = str(display or "").strip()[:40]
        row.character = str(character or "").strip()[:300]
        row.traits = clean_traits(traits, default_traits(agent.id))
        row.updated_at, row.updated_by = now(), by
        after = {"имя": row.display, "характер": row.character, "черты": row.traits}
        s.commit()
    net_journal.log("a2a.persona", f"agent:{agent_id}", net_journal.changes(before, after), actor=by)
    return {"ok": True}


# ----------------------------------------------------------------------------- views
def _iso(value):
    value = _aware(value)
    return value.isoformat() if value else None


def mission_view(s, mission: NetA2AMission, events: int = 60) -> dict:
    members = (s.query(NetA2AMember).filter(NetA2AMember.mission_id == mission.id)
               .order_by(NetA2AMember.joined_at, NetA2AMember.id).all())
    tasks = s.query(NetA2ATask).filter(NetA2ATask.mission_id == mission.id).order_by(NetA2ATask.id).all()
    nodes = []
    for m in members:
        agent = s.get(NetAgent, m.agent_id)
        row = s.query(NetA2APersona).filter(NetA2APersona.agent_id == m.agent_id).first()
        mine = [t for t in tasks if t.member_id == m.id]
        nodes.append({"id": m.id, "parent": m.parent_id, "agent_id": m.agent_id, "agent": agent.name if agent else "?",
                      "name": _display(s, agent, row) if agent else "?", "state": m.state, "state_ru": STATE_RU[m.state],
                      "will": m.will, "why": m.why, "swarm": bool(m.swarm), "doing": m.doing,
                      "status_asked": m.status_asked_at is not None, "joined_at": _iso(m.joined_at),
                      "left_at": _iso(m.left_at), "department_id": agent.department_id if agent else None,
                      "tasks": {"all": len(mine), "done": sum(1 for t in mine if t.state == "done")}})
    names = {n["id"]: n["name"] for n in nodes}
    ev = (s.query(NetA2AEvent).filter(NetA2AEvent.mission_id == mission.id)
          .order_by(NetA2AEvent.id.desc()).limit(events).all())
    dept = s.get(Department, mission.department_id) if mission.department_id else None
    return {"id": mission.id, "title": mission.title, "goal": mission.goal, "status": mission.status,
            "department": dept.name if dept else "", "summary": mission.summary,
            "created_at": _iso(mission.created_at), "closed_at": _iso(mission.closed_at),
            "leader": next((n["name"] for n in nodes if n["state"] == "leader"), ""),
            "nodes": nodes,
            "tasks": [{"id": t.id, "member_id": t.member_id, "to": names.get(t.member_id, "?"),
                       "by": names.get(t.by_member_id, ""), "title": t.title, "details": t.details, "state": t.state,
                       "state_ru": TASK_RU[t.state], "result": t.result, "handed_from": t.handed_from} for t in tasks],
            "events": [{"id": e.id, "kind": e.kind, "text": e.text, "at": _iso(e.at),
                        "who": _name_of(s, e.agent_id) if e.agent_id else ""} for e in ev]}


def board(user: dict) -> dict:
    """The page «Команда агентов»: a superuser sees every department, a person — the departments of his agents."""
    stamp = now()
    boss = user.get("role") == "superuser"
    with SessionLocal() as s:
        agents = s.query(NetAgent).filter(NetAgent.status != "disabled").order_by(NetAgent.name).all()
        mine_depts = {a.department_id for a in agents if a.user_id == user.get("id")}
        seen_agents = [a for a in agents if boss or a.department_id in mine_depts or a.user_id == user.get("id")]
        depts = {d.id: d.name for d in s.query(Department).all()}
        people = []
        for a in seen_agents:
            v = persona_view(s, a, stamp)
            v["mine"] = a.user_id == user.get("id")
            v["department"] = depts.get(a.department_id, "без отдела")
            people.append(v)
        s.commit()  # the personas created for the view
        visible = {a.id for a in seen_agents}
        open_m = s.query(NetA2AMission).filter(NetA2AMission.status == "open").order_by(NetA2AMission.id.desc()).all()
        recent = (s.query(NetA2AMission).filter(NetA2AMission.status != "open")
                  .order_by(NetA2AMission.closed_at.desc(), NetA2AMission.id.desc()).limit(8).all())

        def shown(m):
            return boss or m.department_id in mine_depts or m.origin_agent_id in visible
        missions = [mission_view(s, m) for m in open_m if shown(m)]
        approvals = []
        if boss:
            for m in s.query(NetA2AMember).filter(NetA2AMember.state == "approval").order_by(NetA2AMember.id):
                mission = s.get(NetA2AMission, m.mission_id)
                if mission.status == "open":
                    approvals.append({"member_id": m.id, "mission": mission.title, "name": _name_of(s, m.agent_id),
                                      "by": _name_of(s, s.get(NetA2AMember, m.parent_id).agent_id) if m.parent_id else "",
                                      "department": depts.get(s.get(NetAgent, m.agent_id).department_id, "")})
        groups = {}
        for p in people:
            groups.setdefault(p["department"], []).append(p)
        return {"boss": boss, "groups": groups, "missions": missions,
                "recent": [mission_view(s, m, events=10) for m in recent if shown(m)], "approvals": approvals,
                "settings": {"on": enabled(), "idle_minutes": idle_minutes(), "max_members": max_members(),
                             "max_depth": max_depth()},
                "counts": {"agents": len(people), "free": sum(1 for p in people if p["free"]),
                           "busy": sum(1 for p in people if p["mission"]), "missions": len(missions)}}


def set_settings(on, idle, members, depth, by: str) -> dict:
    values = {"a2a_on": bool(on)}
    for key, raw, low, high in (("a2a_idle_minutes", idle, 0, 240), ("a2a_max_helpers", members, 2, 40),
                                ("a2a_max_depth", depth, 1, 6)):
        try:
            values[key] = max(low, min(high, int(raw)))
        except (TypeError, ValueError):
            raise A2AError("Числа в настройках команды — целые")
    settings_store.set_many(values)
    net_journal.log("a2a.settings", "", values, actor=by)
    return values
