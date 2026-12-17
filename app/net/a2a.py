"""A2A: the agents of a department work as a team (ОПО S6, docs/opo/A2A.md).

An agent with a heavy task calls the free ones (`ask_help`); whoever came is a member of its mission and the caller is
the leader. A member may call its own helpers — the leader of its branch — so a mission is a tree. Every agent has a
character and decides itself whether to come (`willingness`). The person of a helper writes to it — the window recalls
it (`depart`), its unfinished tasks go to the others with what it had done, and it goes back to its person.

The server alone decides who is free, who leads and where the tasks of a departed member go; the window only holds the
helper's Hermes session and shows the person what the agent is busy with."""
import datetime as dt
import hashlib
import logging
import random
import re

from sqlalchemy import func, update

from .. import avatars, settings_store
from ..db import Department, Employee, SessionLocal, User, now
from . import departments
from . import journal as net_journal
from .models import (NetA2AEvent, NetA2AMember, NetA2AMission, NetA2APersona, NetA2ATask, NetAgent, NetEvent,
                     NetMemory, NetSpend)

log = logging.getLogger("sysai.a2a")

TRAITS = ("helpful", "curious", "careful", "social", "stamina")
TRAIT_RU = {"helpful": "отзывчивость", "curious": "любопытство", "careful": "осторожность", "social": "общительность",
            "stamina": "выносливость"}
ACTIVE = ("leader", "approval", "invited", "working")       # a member that still holds its agent
HOLDS = ("leader", "invited", "working")                    # the agent is taken (approval does not take it yet)
FINAL = ("left", "declined", "recalled", "released")
STATE_RU = {"leader": "ведущий", "approval": "ждёт одобрения", "invited": "приглашён", "working": "работает",
            "left": "вышел", "declined": "отказался", "recalled": "отозван владельцем", "released": "свободен"}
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
        return False, "владелец не разрешил участие"
    if not _window_open(row, stamp):
        return False, "окно агента закрыто"
    if not row.ready:
        return False, "Hermes не запущен"
    if row.own_busy:
        return False, "занят задачей владельца"
    seen = _aware(row.owner_seen_at)
    if seen and (stamp - seen).total_seconds() < idle_minutes() * 60:
        return False, "владелец за компьютером"
    if _holding(s, agent.id):
        return False, "уже занят в другой совместной работе"
    return True, "свободен"


def _held_elsewhere(s, agent_id: int, member_id: int) -> bool:
    """The agent holds another open mission than the member `member_id` (an invitation counts)."""
    return (s.query(NetA2AMember).join(NetA2AMission, NetA2AMission.id == NetA2AMember.mission_id)
            .filter(NetA2AMember.agent_id == agent_id, NetA2AMember.id != member_id,
                    NetA2AMember.state.in_(HOLDS), NetA2AMission.status == "open").count() > 0)


def _claim(s, row: NetA2APersona, seen: int) -> bool:
    """Take the agent for one mission atomically: compare-and-set of its `claim_seq`. Two teams that saw the agent
    free at the same time — only the first one's update matches; the other gets 0 rows and does not invite it.
    On PostgreSQL a row another transaction holds is skipped, not waited for (FOR UPDATE SKIP LOCKED): two callers that
    pick each other as helpers would otherwise lock each other's rows and deadlock; the skipped one counts as taken."""
    if s.get_bind().dialect.name == "postgresql":
        if s.query(NetA2APersona.id).filter(NetA2APersona.id == row.id).with_for_update(skip_locked=True).first() is None:
            return False
    got = s.execute(update(NetA2APersona).where(NetA2APersona.id == row.id, NetA2APersona.claim_seq == seen)
                    .values(claim_seq=seen + 1).execution_options(synchronize_session=False))
    if got.rowcount == 1:
        row.claim_seq = seen + 1
        return True
    return False


def _available(s, agent: NetAgent, member_id: int, window: bool = False) -> str:
    """Why the agent may not take (or keep) the invitation `member_id` now: "" — it may. `window` — also its window
    must be open and Hermes running (an approval comes later than the request: the window may have closed since)."""
    row = persona(s, agent)
    if agent.status != "active":
        return "агент выключен"
    if not row.lend:
        return "владелец не разрешил участие"
    if window and not _window_open(row, now()):
        return "окно агента закрыто"
    if window and not row.ready:
        return "Hermes не запущен"
    if _held_elsewhere(s, agent.id, member_id):
        return "уже занят в другой совместной работе"
    return ""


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
        raise A2AError("Ты сейчас не в совместной работе: запроси помощь (a2a_ask_help) или прими приглашение")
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
                         # a helper raised to lead the mission (the first leader left): its window keeps a session
                         # for it — the mission is not the owner's own conversation
                         "promoted": m.parent_id is None and s.query(NetA2AMember.id).filter(
                             NetA2AMember.mission_id == m.mission_id, NetA2AMember.id < m.id).first() is not None,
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
                raise A2AError("Сначала прими приглашение в совместную работу, куда тебя позвали")
            # the caller is taken like an invitee: atomically, so another team cannot invite it at the same moment
            row = persona(s, me)
            if _holding(s, me.id) or not _claim(s, row, row.claim_seq or 0):
                raise A2AError("Тебя только что позвали в другую совместную работу: смотри a2a_status")
            mission = NetA2AMission(title=title, goal=str(goal or "")[:8000], department_id=me.department_id,
                                    origin_agent_id=me.id)
            s.add(mission)
            s.flush()
            mine = NetA2AMember(mission_id=mission.id, agent_id=me.id, state="leader", will=1.0, why="позвал помощь")
            s.add(mine)
            s.flush()
            _event(s, mission.id, "ask", f"{_display(s, me, persona(s, me))} запросил помощь: {title}", me.id,
                   {"count": count, "skills": skills})
        else:
            mission = s.get(NetA2AMission, mine.mission_id)
            if _depth(s, mine) + 1 > max_depth():
                raise A2AError(f"Дерево совместной работы не глубже {max_depth()} уровней: попроси ведущего или раздай задачи своим")
            _event(s, mission.id, "ask", f"{_display(s, me, persona(s, me))} запросил помощь в свою ветку: {title}", me.id,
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
            if not departments.permits(s, s.get(User, agent.user_id), agent):
                continue
            row = persona(s, agent)
            name = _display(s, agent, row)
            free, why = _free(s, agent, row, stamp)
            if not free:
                refused.append({"agent": agent.name, "name": name, "why": _say(name, False, [], why)})
                continue
            traits = clean_traits(row.traits, default_traits(agent.id))
            score, reasons = willingness(traits, skills=skills, agent_skills=_skills_of(agent), text=text,
                                         helped_today=_helped_today(s, agent.id, stamp), seed=f"{mission.id}:{agent.id}")
            scored.append((score, agent, name, reasons, row.claim_seq or 0))
        scored.sort(key=lambda x: (-x[0], x[1].id))
        came, wait = [], []
        for score, agent, name, reasons, seq in scored:
            yes = score >= WILL_AT and len(came) + len(wait) < min(count, room)
            if not yes:
                said = _say(name, False, reasons if score < WILL_AT else ["команда уже набрана"])
                refused.append({"agent": agent.name, "name": name, "will": score, "why": said})
                if score < WILL_AT:
                    _event(s, mission.id, "decline", said, agent.id, {"will": score})
                continue
            # another department — or a caller without a department at all — waits for a superuser's approval
            other = me.department_id is None or agent.department_id != me.department_id
            if not other and not _claim(s, persona(s, agent), seq):
                refused.append({"agent": agent.name, "name": name, "will": score,
                                "why": _say(name, False, [], "уже позвали в другую совместную работу")})
                continue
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
        agent = s.get(NetAgent, ctx.agent_id)
        busy = _available(s, agent, m.id)
        if busy:
            _decline_member(s, m, f"не могу — {busy}")
            s.commit()
            raise A2AError(f"Приглашение снято: {busy}")
        m.state, m.joined_at = "working", now()
        _event(s, m.mission_id, "join", f"{_name_of(s, ctx.agent_id)} подключился", ctx.agent_id,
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
        poke = _decline_member(s, m, str(why or "отказался"))
        s.commit()
        _poke(poke)
        return {"ok": True}


def _decline_member(s, m: NetA2AMember, why: str) -> list:
    """An invitation (or a pending approval) is off: the member is declined and the tasks the leader already gave it go
    back to its parent — nobody else could report them. Returns the agents to poke."""
    stamp = now()
    m.state, m.left_at, m.why, m.status_asked_at = "declined", stamp, why[:300], None
    name = _name_of(s, m.agent_id)
    parent = s.get(NetA2AMember, m.parent_id) if m.parent_id else None
    handed = []
    if parent is not None:
        for task in s.query(NetA2ATask).filter(NetA2ATask.member_id == m.id,
                                               NetA2ATask.state.in_(("todo", "work", "blocked"))):
            task.member_id, task.handed_from, task.seen, task.updated_at = parent.id, name, False, stamp
            task.state = "blocked" if task.state == "blocked" else "todo"
            handed.append({"task_id": task.id, "title": task.title, "to": _name_of(s, parent.agent_id)})
    said = f"{name}: {m.why}" + ("; задачи → " + ", ".join(f"«{h['title']}» — {h['to']}" for h in handed) if handed else "")
    _event(s, m.mission_id, "decline", said, m.agent_id, {"member_id": m.id, "handed": handed})
    return [parent.agent_id if parent else None]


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
            raise A2AError(f"{_name_of(s, m.agent_id)} не в твоей ветке: задачи ему даёт его ведущий")
    raise A2AError(f"В совместной работе нет участника «{who}»: смотри a2a_status")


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
            raise A2AError("Ты сейчас не в совместной работе")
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


def depart(ctx, why: str = "", kind: str = "recalled", member_id: int | None = None) -> dict:
    """The agent goes away from its mission: «recalled» — its person wrote to it, «left» — it decided itself.
    `member_id` — the membership the window meant: a late (repeated) recall does not touch a newer mission."""
    with SessionLocal() as s:
        m = _member_of(s, ctx.agent_id, ("leader", "working", "invited"))
        if m is None or (member_id is not None and m.id != member_id):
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
    children = _children(s, m.id, ("working", "invited", "approval"))
    parent = s.get(NetA2AMember, m.parent_id) if m.parent_id else None
    heir = None
    if parent is None:  # the leader goes: the branch is led by the one who came first
        heir = next((c for c in children if c.state == "working"), None)
        if heir is None:
            mission.status, mission.closed_at, mission.closed_by = "stopped", stamp, f"{name} ({STATE_RU[kind]})"
            for c in children:
                c.state, c.left_at = ("declined" if c.state == "approval" else "released"), stamp
                poke.append(c.agent_id)
            _event(s, mission.id, "stop", f"{name} {STATE_RU[kind]} — участников нет, работа остановлена", m.agent_id)
            return {"ok": True, "was": was_state, "mission_id": mission.id, "handed": [], "_poke": poke}
        heir.parent_id, heir.state = None, "leader"
        mission.origin_agent_id = heir.agent_id
        _event(s, mission.id, "leader", f"{name} {STATE_RU[kind]}; ведущий — {_name_of(s, heir.agent_id)}",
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
            # the instructions stay whole; what was done before the handoff takes only the room left (each report cut)
            head = "\n\nСделано до передачи (" + name + "):\n- "
            room = 8000 - len(task.details or "") - len(head)
            if room > 80:
                said = "\n- ".join(r[:600] for r in reversed(reports))
                task.details = (task.details or "") + head + (said if len(said) <= room else said[:room - 1] + "…")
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
            raise A2AError("Завершить работу может только ведущий; ты — отчитайся ему (a2a_report state=done)")
        mission = s.get(NetA2AMission, mine.mission_id)
        out = _finish(s, mission, "done", str(summary or "").strip(), _name_of(s, ctx.agent_id))
        s.commit()
    if out["summary"]:
        _remember(ctx.agent_id, f"Итог совместной работы «{out['title']}»: {out['summary']}", out["mission_id"])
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
           (f"Работа завершена ({by}): {summary}" if status_ == "done" else f"Работу остановил {by}") if summary or status_ != "done"
           else f"Работа завершена ({by})")
    return {"ok": True, "mission_id": mission.id, "title": mission.title, "summary": summary, "_poke": poke}


# ----------------------------------------------------------------------------- people: rights and characters
def approve(mission_member_id: int, yes: bool, by: str) -> dict:
    with SessionLocal() as s:
        m = s.get(NetA2AMember, int(mission_member_id))
        if m is None or m.state != "approval":
            raise A2AError("Нечего одобрять: вызов уже решён")
        name = _name_of(s, m.agent_id)
        mission = s.get(NetA2AMission, m.mission_id)
        agent = s.get(NetAgent, m.agent_id)
        parent = s.get(NetA2AMember, m.parent_id) if m.parent_id else None
        agent_id = m.agent_id
        if yes:
            # the request may be old: the agent may have gone to another mission or its person took it back since
            busy = "работа уже завершена" if mission is None or mission.status != "open" else (
                "тот, кто звал, уже не участвует" if parent is None or parent.state not in ("leader", "working") else
                _available(s, agent, m.id, window=True) if agent is not None else "агента нет")
            row = persona(s, agent) if agent is not None else None
            if not busy and not _claim(s, row, row.claim_seq or 0):
                busy = "агента только что позвали в другую совместную работу"
            if busy:
                poke = _decline_member(s, m, f"одобрение опоздало — {busy}")
                s.commit()
                _poke(poke)
                raise A2AError(f"Не одобрено: {name} — {busy}")
            m.state = "invited"
            _event(s, m.mission_id, "approved", f"{by} одобрил: {name} подключается из другого отдела", m.agent_id)
        else:
            _decline_member(s, m, f"{by} не одобрил вызов")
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
    """«Вернуть агента» на странице: то же, что сообщение владельца в окне."""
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
            raise A2AError("Разрешать участие может только владелец агента или суперпользователь")
        row = persona(s, agent)
        row.lend, row.updated_at, row.updated_by = bool(lend), now(), user.get("username", "")
        s.commit()
    net_journal.log("a2a.lend", f"agent:{agent_id}", {"lend": bool(lend)}, actor=user.get("username", ""))
    if not lend:
        poke = []
        with SessionLocal() as s:
            # pending approvals are withdrawn: a later «Одобрить» must not bring the agent the person took back
            for m in (s.query(NetA2AMember).join(NetA2AMission, NetA2AMission.id == NetA2AMember.mission_id)
                      .filter(NetA2AMember.agent_id == int(agent_id), NetA2AMember.state == "approval",
                              NetA2AMission.status == "open")):
                poke += _decline_member(s, m, f"владелец ({user.get('username', '')}) не разрешил участие")
            m = _member_of(s, int(agent_id), ("leader", "working", "invited"))
            s.commit()
        _poke(poke)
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


# ----------------------------------------------------------------------------- the threads: who talks to whom
# The services of SYSAI an agent works through. The page draws them on top as coloured bars and every agent's traffic
# to them as a thread — thicker the more calls, moving while it is fresh (docs/opo/A2A.md, «Нити»).
SERVICES = (
    ("gateway", "Модели", "шлюз моделей: запросы агента к моделям"),
    ("memory", "Память", "общая память Hindsight: что агенты запомнили"),
    ("hub", "Хаб", "SYSAI_Hub: навыки и инструменты"),
    ("files", "Хранилище", "файлы SYSAI: чтение и запись"),
    ("swarm", "Рой", "рой агента: параллельные потоки на дешёвых моделях"),
    ("telegram", "Telegram", "сообщения агента своему человеку"),
    ("sysai", "Сервер SYSAI", "MCP SYSAI: кто я, отделы, люди, журнал, команда"),
)
FLOW_HOURS = 24
LIVE_SECONDS = 120           # a thread with traffic this fresh moves on the page
A2A_FLOW_KINDS = ("invite", "join", "assign", "report", "ask_status", "note", "decline", "approved", "recalled", "left")


def _service_of_mcp(action: str) -> str:
    name = action[4:] if action.startswith("mcp.") else action
    if name.startswith("hub_") or action.startswith("hub."):
        return "hub"
    if name.startswith("files_"):
        return "files"
    if name.startswith("memory_") or name.startswith("recall"):
        return "memory"
    if name.startswith("swarm_"):
        return "swarm"
    if name == "notify_me":
        return "telegram"
    return "sysai"


def flows(s, agent_ids, missions, stamp=None, hours: int = FLOW_HOURS, open_args=None, scope=None) -> dict:
    """The threads of the page: agent → service (by the journal, the gateway's requests and the memory) and agent →
    agent (by the journal of every open mission). Each thread: its weight (how many exchanges in `hours`), the time of
    the last one and `live` when that time is fresher than LIVE_SECONDS."""
    stamp = stamp or now()
    since = stamp - dt.timedelta(hours=hours)
    ids = sorted({int(i) for i in agent_ids})
    links = {}

    def add(a, b, kind, count, last, extra=None):
        key = (a, b)
        row = links.setdefault(key, {"a": a, "b": b, "kind": kind, "w": 0, "last": None, **(extra or {})})
        row["w"] += int(count or 0)
        last = _aware(last)
        if last and (row["last"] is None or last > row["last"]):
            row["last"] = last

    if ids:
        for agent_id, action, count, last in (
                s.query(NetEvent.agent_id, NetEvent.action, func.count(NetEvent.id), func.max(NetEvent.at))
                .filter(NetEvent.agent_id.in_(ids), NetEvent.at >= since,
                        (NetEvent.action.like("mcp.%")) | (NetEvent.action.like("hub.%")))
                .group_by(NetEvent.agent_id, NetEvent.action)):
            add(f"agent:{agent_id}", "svc:" + _service_of_mcp(action), "svc", count, last)
        for agent_id, role, count, last in (
                s.query(NetSpend.agent_id, NetSpend.role, func.count(NetSpend.id), func.max(NetSpend.at))
                .filter(NetSpend.agent_id.in_(ids), NetSpend.at >= since)
                .group_by(NetSpend.agent_id, NetSpend.role)):
            # the bees (role=swarm) and the sub-agents (workers) are the swarm service; the rest — the gateway
            add(f"agent:{agent_id}", "svc:swarm" if role in ("workers", "swarm") else "svc:gateway", "svc", count, last)
        for agent_id, count, last in (
                s.query(NetMemory.agent_id, func.count(NetMemory.id), func.max(NetMemory.at))
                .filter(NetMemory.agent_id.in_(ids), NetMemory.at >= since).group_by(NetMemory.agent_id)):
            add(f"agent:{agent_id}", "svc:memory", "svc", count, last)
    # agent ↔ agent: every exchange of a mission on the edge it went along (the leader's task down, the report up)
    for mission in missions:
        members = {n["id"]: n for n in mission.get("nodes", [])}
        by_agent = {}
        for n in members.values():
            if n["state"] in ACTIVE:
                by_agent[n["agent_id"]] = n
        evs = (s.query(NetA2AEvent).filter(NetA2AEvent.mission_id == mission["id"], NetA2AEvent.at >= since,
                                           NetA2AEvent.kind.in_(A2A_FLOW_KINDS)).all())
        for e in evs:
            data = e.data if isinstance(e.data, dict) else {}
            if e.kind == "assign":
                frm, to = members.get(data.get("from")), members.get(data.get("to"))
                if frm and to and frm["agent_id"] != to["agent_id"]:
                    add(f"agent:{frm['agent_id']}", f"agent:{to['agent_id']}", "a2a", 1, e.at,
                        {"mission": mission["id"]})
                continue
            if e.kind == "note":  # the note's row in net_memory (memory.remember) is already counted above
                continue
            me = members.get(data.get("member_id")) if data.get("member_id") else by_agent.get(e.agent_id)
            if me is None:
                me = next((n for n in members.values() if n["agent_id"] == e.agent_id), None)
            parent = members.get(me["parent"]) if me and me.get("parent") else None
            if e.kind == "ask_status" and e.agent_id:
                # status(ask=True) asks the whole branch under the asker, not only its children
                for n in members.values():
                    if n["state"] != "working" or n["agent_id"] == e.agent_id:
                        continue
                    up, hops = members.get(n.get("parent")), 0
                    while up is not None and up["agent_id"] != e.agent_id and hops < 64:
                        up, hops = members.get(up.get("parent")), hops + 1
                    if up is not None and up["agent_id"] == e.agent_id:
                        add(f"agent:{e.agent_id}", f"agent:{n['agent_id']}", "a2a", 1, e.at, {"mission": mission["id"]})
                continue
            if me and parent and me["agent_id"] != parent["agent_id"]:
                add(f"agent:{parent['agent_id']}", f"agent:{me['agent_id']}", "a2a", 1, e.at, {"mission": mission["id"]})
        # a member always hangs on a thread to its parent, even before its first word
        for n in members.values():
            parent = members.get(n.get("parent"))
            if parent and n["state"] in ACTIVE and parent["agent_id"] != n["agent_id"]:
                add(f"agent:{parent['agent_id']}", f"agent:{n['agent_id']}", "a2a", 0, None, {"mission": mission["id"]})
    out_links, totals = [], {key: {"w": 0, "last": None} for key, _, _ in SERVICES}
    for row in links.values():
        last = row["last"]
        if row["kind"] == "svc":
            t = totals[row["b"][4:]]
            t["w"] += row["w"]
            if last and (t["last"] is None or last > t["last"]):
                t["last"] = last
        out_links.append({**row, "last": _iso(last),
                          "live": bool(last and (stamp - last).total_seconds() <= LIVE_SECONDS),
                          "age": int((stamp - last).total_seconds()) if last else None})
    out_links.sort(key=lambda r: (r["kind"], r["a"], r["b"]))
    return {"hours": hours, "live_seconds": LIVE_SECONDS,
            "map": constellation(s, ids, missions, out_links, stamp, since, open_args, scope),
            "services": [{"key": key, "name": name, "hint": hint, "w": totals[key]["w"], "last": _iso(totals[key]["last"]),
                          "live": bool(totals[key]["last"] and (stamp - totals[key]["last"]).total_seconds() <= LIVE_SECONDS)}
                         for key, name, hint in SERVICES],
            "links": out_links}


# ----------------------------------------------------------------------------- the constellation: every dependency
# The page draws every agent of the department as a star on a black field and a hair to everything it touches: each
# MCP tool by its name, each model of the gateway, each bank of the memory, each skill of the hub, each folder of the
# storage, each other agent. The swarm is a halo around its agent with a bee for every conversation of the swarm; the
# sub-agents (Hermes delegate_task, the «workers» model) are small stars around their agent.
GROUPS = (
    # key, name, side of the field (left | right), what it is
    ("sysai", "Сервер SYSAI", "left", "инструменты MCP SYSAI: кто я, отделы, люди, журнал"),
    ("a2a", "Команда A2A", "left", "инструменты команды: позвать, раздать, отчитаться"),
    ("hub", "Хаб", "left", "инструменты хаба: найти, взять, предложить навык"),
    ("files", "Хранилище", "left", "инструменты файлов SYSAI"),
    ("memory", "Память", "left", "инструменты памяти: запомнить, вспомнить"),
    ("swarm", "Рой", "left", "инструменты роя"),
    ("telegram", "Telegram", "left", "сообщения своему человеку"),
    ("model", "Модели", "right", "модели шлюза: основная, зрение, сжатие, координатор роя"),
    ("bank", "Банки памяти", "right", "куда агенты запоминают (Hindsight)"),
    ("skill", "Навыки хаба", "right", "навыки, взятые под задачу"),
    ("folder", "Папки", "right", "папки хранилища, куда агент писал"),
)
SUB_MINUTES = 30             # a sub-agent or a bee is shown while its conversation spoke this recently
FEED_SIZE = 40
LOG_SIZE = 16                # the lines of an agent's log the page shows on hover
ROLE_NODE_RU = {"": "основная", "vision": "зрение", "compression": "сжатие", "lead": "координатор роя", "memory": "эмбеддинги"}
ROLE_VIA_RU = {"swarm": "поток роя", "workers": "субагент"}


def _tool_group(name: str) -> str:
    return "a2a" if name.startswith("a2a_") else _service_of_mcp(name)


def _short_model(model: str) -> str:
    return (model or "?").split("/")[-1][:48]


def _folder(path: str) -> str:
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    return "/".join(parts[:2]) or "/"


def _swarm_conf(s, ids) -> dict:
    """The swarm each agent may run (its profile with its own exceptions), without the heavy signed document."""
    from . import access
    from .models import NetAccessProfile, NetAgentAccess
    rows = {r.agent_id: r for r in s.query(NetAgentAccess).filter(NetAgentAccess.agent_id.in_(ids or [-1]))}
    profiles = {}
    out = {}
    for agent_id in ids:
        row = rows.get(agent_id)
        base = {}
        if row is not None and row.profile_id:
            if row.profile_id not in profiles:
                prof = s.get(NetAccessProfile, row.profile_id)
                profiles[row.profile_id] = prof.rules if prof else {}
            base = profiles[row.profile_id] or {}
        try:
            out[agent_id] = access.normalize(access.merge(access.normalize(base), (row.overrides if row else None) or {}))["swarm"]
        except Exception:  # noqa: BLE001 — a broken profile must not break the page
            out[agent_id] = {"on": False, "cells": 0, "at": 0}
    return out


def constellation(s, ids, missions, links, stamp, since, open_args=None, scope=None) -> dict:
    """Every dependency of every agent: the nodes it touches, the hairs to them, its swarm and sub-agents, the feed."""
    nodes, uses, feed = {}, {}, []
    recent = stamp - dt.timedelta(minutes=SUB_MINUTES)

    def node(nid, group, name, hint=""):
        return nodes.setdefault(nid, {"id": nid, "group": group, "name": name, "hint": hint, "w": 0, "last": None})

    def use(agent_id, nid, count, last, kind="use", extra=None):
        # the agent's own calls and its workers' (bees, sub-agents) to the same model stay two rows: each its own time
        key = (agent_id, nid, kind, (extra or {}).get("role", ""))     # one model for two roles stays two rows
        row = uses.setdefault(key, {"a": f"agent:{agent_id}", "b": nid, "kind": kind, "w": 0, "last": None, **(extra or {})})
        row["w"] += int(count or 0)
        last = _aware(last)
        if last and (row["last"] is None or last > row["last"]):
            row["last"] = last
        n = nodes[nid]
        n["w"] += int(count or 0)
        if last and (n["last"] is None or last > n["last"]):
            n["last"] = last

    swarms, subs = {}, {}
    if ids:
        for agent_id, action, count, last in (
                s.query(NetEvent.agent_id, NetEvent.action, func.count(NetEvent.id), func.max(NetEvent.at))
                .filter(NetEvent.agent_id.in_(ids), NetEvent.at >= since, NetEvent.action.like("mcp.%"),
                        NetEvent.action != "mcp.denied")
                .group_by(NetEvent.agent_id, NetEvent.action)):
            name = action[4:]
            node(f"tool:{name}", _tool_group(name), name)
            use(agent_id, f"tool:{name}", count, last)
        # skills, folders: the targets of the journal (a bounded slice of the day, newest first)
        for e in (s.query(NetEvent.agent_id, NetEvent.action, NetEvent.target, NetEvent.at, NetEvent.details)
                  .filter(NetEvent.agent_id.in_(ids), NetEvent.at >= since,
                          (NetEvent.action.in_(("hub.take", "agent:skill_used"))) | (NetEvent.action.like("files.%")))
                  .order_by(NetEvent.id.desc()).limit(3000)):
            agent_id, action, target, at, details = e
            if action == "hub.take":
                name = str(target or "").split(":", 1)[-1]
                if name:
                    node(f"skill:{name}", "skill", name)
                    use(agent_id, f"skill:{name}", 1, at)
            elif action == "agent:skill_used":
                name = str((details or {}).get("skill") or "") if isinstance(details, dict) else ""
                if name:
                    node(f"skill:{name}", "skill", name)
                    use(agent_id, f"skill:{name}", 1, at)
            elif str(target or "").startswith("file:"):
                folder = _folder(str(target)[5:])
                node(f"folder:{folder}", "folder", folder)
                use(agent_id, f"folder:{folder}", 1, at)
        for agent_id, role, model, count, last in (
                s.query(NetSpend.agent_id, NetSpend.role, NetSpend.model, func.count(NetSpend.id), func.max(NetSpend.at))
                .filter(NetSpend.agent_id.in_(ids), NetSpend.at >= since, NetSpend.model != "",
                        NetSpend.role.notin_(("workers", "swarm")))
                .group_by(NetSpend.agent_id, NetSpend.role, NetSpend.model)):
            nid = f"model:{model}"
            node(nid, "model", _short_model(model), model)
            use(agent_id, nid, count, last, extra={"role": ROLE_NODE_RU.get(role or "", role or "")})
        for agent_id, bank, count, last in (
                s.query(NetMemory.agent_id, NetMemory.bank, func.count(NetMemory.id), func.max(NetMemory.at))
                .filter(NetMemory.agent_id.in_(ids), NetMemory.at >= since).group_by(NetMemory.agent_id, NetMemory.bank)):
            node(f"bank:{bank}", "bank", bank)
            use(agent_id, f"bank:{bank}", count, last)
        # the swarm's bees and the sub-agents: one star for each conversation that spoke lately
        for agent_id, role, conv, model, count, last in (
                s.query(NetSpend.agent_id, NetSpend.role, NetSpend.conv, func.max(NetSpend.model), func.count(NetSpend.id),
                        func.max(NetSpend.at))
                .filter(NetSpend.agent_id.in_(ids), NetSpend.at >= recent, NetSpend.role.in_(("workers", "swarm")))
                .group_by(NetSpend.agent_id, NetSpend.role, NetSpend.conv)):
            last = _aware(last)
            star = {"id": f"{role}:{agent_id}:{conv or 'x'}", "model": _short_model(model), "w": int(count or 0),
                    "last": last}
            (swarms if role == "swarm" else subs).setdefault(agent_id, []).append(star)
            if model:  # the model the bee or the sub-agent asks: its caller and its time, without a hair of the agent's
                node(f"model:{model}", "model", _short_model(model), model)
                use(agent_id, f"model:{model}", count, last, kind="via",
                    extra={"role": ROLE_VIA_RU[role]})
        conf = _swarm_conf(s, ids)
        on_mission = {n["agent_id"] for m in missions for n in m.get("nodes", []) if n.get("swarm") and n["state"] in ACTIVE}
    else:
        conf, on_mission = {}, set()
    # what happened last, across the department: the feed, and the log of each agent (the page shows it on hover)
    act, cursor = activity(s, ids, since, open_args=open_args, scope=scope)
    feed = act[:FEED_SIZE]
    logs, own = {}, {}
    for item in act:  # the streams of a swarm and the sub-agents are many and alike: they never push the agent's own lines out
        stream = item["group"] in ("swarm", "sub")
        rows = logs.setdefault(item["agent"], [])
        if stream and len(rows) - own.get(item["agent"], 0) >= LOG_SIZE:
            continue
        if not stream:
            if own.get(item["agent"], 0) >= LOG_SIZE:
                continue
            own[item["agent"]] = own.get(item["agent"], 0) + 1
        rows.append(item)

    def fresh(last):
        return bool(last and (stamp - last).total_seconds() <= LIVE_SECONDS)

    def star_out(st):
        return {**st, "last": _iso(st["last"]), "live": fresh(st["last"])}

    order = {key: i for i, (key, *_rest) in enumerate(GROUPS)}
    out_nodes = sorted(nodes.values(), key=lambda n: (order.get(n["group"], 99), -n["w"], n["name"]))
    return {
        "groups": [{"key": k, "name": n, "side": side, "hint": h} for k, n, side, h in GROUPS],
        "nodes": [{**n, "last": _iso(n["last"]), "live": fresh(n["last"])} for n in out_nodes],
        "uses": sorted(({**u, "last": _iso(u["last"]), "live": fresh(u["last"])} for u in uses.values()),
                       key=lambda u: (u["a"], u["b"])),
        "agents": {str(i): {
            "swarm": {**(conf.get(i) or {"on": False, "cells": 0, "at": 0}),
                      "on": bool((conf.get(i) or {}).get("on") or swarms.get(i) or i in on_mission),
                      "bees": [star_out(b) for b in sorted(swarms.get(i, []), key=lambda b: b["id"])][:40]},
            "subs": [star_out(b) for b in sorted(subs.get(i, []), key=lambda b: b["last"] or stamp, reverse=True)][:8],
        } for i in ids},
        "feed": [_item_out(f, stamp) for f in feed],
        "logs": {str(i): [_item_out(f, stamp) for f in logs.get(i, [])] for i in ids},
        "cursor": cursor,
    }



# ----------------------------------------------------------------------------- the activity: every exchange, one line
ACT_KIND_RU = {"ask": "запрос помощи", "invite": "приглашение", "join": "подключение", "decline": "отказ", "assign": "поручение",
               "report": "отчёт", "note": "заметка", "ask_status": "запрос статуса", "recalled": "отозван", "left": "выход",
               "leader": "смена ведущего", "done": "завершение", "stop": "остановка", "approval": "одобрение",
               "approved": "одобрено", "leave": "выход"}
_ARG_KEYS = ("query", "q", "text", "name", "skill", "path", "title", "to", "who", "goal", "message")


def _args_line(details) -> str:
    args = (details or {}).get("args") if isinstance(details, dict) else None
    if not isinstance(args, dict) or not args:
        return ""
    keys = [k for k in _ARG_KEYS if k in args] or list(args)[:1]
    return " · ".join(f"{k}: {' '.join(str(args[k]).split())[:80]}" for k in keys[:2])


def _cursor_of(s) -> dict:
    from .models import NetMemory, NetSpend
    return {"e": s.query(func.max(NetEvent.id)).scalar() or 0, "s": s.query(func.max(NetSpend.id)).scalar() or 0,
            "m": s.query(func.max(NetMemory.id)).scalar() or 0, "a": s.query(func.max(NetA2AEvent.id)).scalar() or 0}


def activity(s, ids, since, after: dict | None = None, limit: int = 600, open_args=None, scope=None):
    """Every exchange of the agents `ids` since `since` (or after the cursor `after`), newest first, one line each: the
    tool it called (with what), the model it asked (for which role, how long), what it wrote to the memory, the skill it
    took, the file it touched, what it said to the team. Returns the lines and the cursor of the newest rows.

    After a cursor the rows are read oldest first up to the cursor read at the start, at most `limit` of a source: when a
    source has more, its cursor stops at the last row read and the rest comes on the next poll — nothing is skipped.

    `open_args` — the agents whose words the viewer may read (his own; None — every one, for a superuser): for the
    others a line says what was called, never with what — the arguments, the text written to the memory, the file.
    `scope` — (the viewer's departments, the agents he sees), None for a superuser: a team event of a joint work the
    viewer does not see (another department's) comes without its text, like on the board."""
    from .models import NetMemory, NetSpend
    ids = list(ids or [])
    cursor = _cursor_of(s)
    if not ids:
        return [], cursor
    out = []

    def closed(agent_id):
        return open_args is not None and agent_id not in open_args

    def rows_of(src, q, col, n):
        if after is None:
            return q.order_by(col.desc()).limit(n).all()
        if after.get(src) is not None:
            q = q.filter(col > int(after[src]))
        got = q.filter(col <= cursor[src]).order_by(col.asc()).limit(n).all()
        if len(got) >= n:
            cursor[src] = got[-1][0]
        return got

    def add(key, at, agent_id, to, group, text, ok=True, ms=None):
        at = _aware(at)
        if at:
            out.append({"key": key, "at": at, "agent": agent_id, "to": to, "group": group, "text": " ".join(str(text).split())[:220],
                        "ok": bool(ok), "ms": int(ms) if ms else None})

    q = (s.query(NetEvent.id, NetEvent.agent_id, NetEvent.action, NetEvent.target, NetEvent.at, NetEvent.details)
         .filter(NetEvent.agent_id.in_(ids), NetEvent.at >= since,
                 (NetEvent.action.like("mcp.%")) | (NetEvent.action == "hub.take") | (NetEvent.action.like("files.%"))
                 | (NetEvent.action.like("agent:%"))))
    for eid, agent_id, action, target, at, details in rows_of("e", q, NetEvent.id, limit):
        details = details if isinstance(details, dict) else {}
        if action == "mcp.denied":
            continue
        if action.startswith("mcp."):
            name = action[4:]
            line = "" if closed(agent_id) else _args_line(details)
            add(f"e{eid}", at, agent_id, f"tool:{name}", _tool_group(name), name + (f" — {line}" if line else ""),
                details.get("ok", True), details.get("ms"))
        elif action == "hub.take":
            name = str(target or "").split(":", 1)[-1]
            add(f"e{eid}", at, agent_id, f"skill:{name}", "skill", f"hub.take — {name}")
        elif action.startswith("files."):
            path = str(target or "")[5:] if str(target or "").startswith("file:") else str(target or "")
            add(f"e{eid}", at, agent_id, f"folder:{_folder(path)}", "folder",
                f"{action} — {_folder(path) if closed(agent_id) else path}")
        else:  # agent:… — what the agent wrote to the journal itself
            skill = str(details.get("skill") or "") if action == "agent:skill_used" else ""
            add(f"e{eid}", at, agent_id, f"skill:{skill}" if skill else None, "skill" if skill else "sysai",
                f"{action[6:]} — {skill or ('' if closed(agent_id) else target) or ''}".rstrip(" —"))
    q = (s.query(NetSpend.id, NetSpend.agent_id, NetSpend.role, NetSpend.model, NetSpend.at, NetSpend.ms, NetSpend.ok,
                 NetSpend.error, NetSpend.prompt_tokens, NetSpend.completion_tokens)
         .filter(NetSpend.agent_id.in_(ids), NetSpend.at >= since, NetSpend.model != ""))
    for sid, agent_id, role, model, at, ms, ok, error, pt, ct in rows_of("s", q, NetSpend.id, limit):
        role = role or ""
        via = role in ("workers", "swarm")
        label = ROLE_VIA_RU.get(role) or ROLE_NODE_RU.get(role, role)
        tail = f" · {int(pt or 0)}→{int(ct or 0)} ток." if (pt or ct) else ""
        add(f"s{sid}", at, agent_id, f"{role}:{agent_id}" if via else f"model:{model}", "swarm" if role == "swarm" else
            "sub" if role == "workers" else "model", f"{label} — {model}{tail}" + (f" · {error}" if error else ""), ok, ms)
    q = (s.query(NetMemory.id, NetMemory.agent_id, NetMemory.bank, NetMemory.at, NetMemory.text)
         .filter(NetMemory.agent_id.in_(ids), NetMemory.at >= since))
    for mid, agent_id, bank, at, text in rows_of("m", q, NetMemory.id, max(1, limit // 3)):
        add(f"m{mid}", at, agent_id, f"bank:{bank}", "bank", f"запись в {bank}" + ("" if closed(agent_id) else f" — {text or ''}"))
    q = (s.query(NetA2AEvent.id, NetA2AEvent.agent_id, NetA2AEvent.kind, NetA2AEvent.text, NetA2AEvent.at, NetA2AEvent.data,
                 NetA2AEvent.mission_id)
         .filter(NetA2AEvent.agent_id.in_(ids), NetA2AEvent.at >= since))
    rows = rows_of("a", q, NetA2AEvent.id, max(1, limit // 3))
    members = {}
    want = {int(d["to"]) for *_r, d, _m in rows if isinstance(d, dict) and str(d.get("to") or "").isdigit()}
    if want:
        members = {m.id: m.agent_id for m in s.query(NetA2AMember).filter(NetA2AMember.id.in_(want))}
    hidden = set()
    if scope is not None and rows:
        depts, seen = scope
        hidden = {mid for mid, dept, origin in s.query(NetA2AMission.id, NetA2AMission.department_id, NetA2AMission.origin_agent_id)
                  .filter(NetA2AMission.id.in_({r[6] for r in rows})) if dept not in depts and origin not in seen}
    for aid, agent_id, kind, text, at, data, mission_id in rows:
        data = data if isinstance(data, dict) else {}
        if mission_id in hidden:
            add(f"a{aid}", at, agent_id, None, "a2a", ACT_KIND_RU.get(kind, kind))
            continue
        other = members.get(int(data["to"])) if str(data.get("to") or "").isdigit() else None
        add(f"a{aid}", at, agent_id, f"agent:{other}" if other else None, "a2a",
            f"{ACT_KIND_RU.get(kind, kind)} — {text or ''}")
    out.sort(key=lambda r: (r["at"], r["key"]), reverse=True)
    return out, cursor


def _item_out(f, stamp) -> dict:
    return {**f, "at": _iso(f["at"]), "age": max(0, int((stamp - f["at"]).total_seconds()))}


def visible_agents(s, user: dict) -> tuple:
    """The team board is limited to the signed-in person's approved department."""
    account = s.get(User, user.get("id"))
    agents = s.query(NetAgent).filter(NetAgent.status != "disabled").order_by(NetAgent.name)
    if account and account.status == "approved" and account.role == "superuser":
        return agents.all(), set()
    department = departments.membership(s, account)
    if department is None:
        return [], set()
    return [a for a in agents.filter(NetAgent.department_id == department.id)
            if departments.permits(s, s.get(User, a.user_id), a)], {department.id}


def _open_args(user: dict, agents) -> set | None:
    """Whose arguments a person reads in the activity: a superuser — everyone's, a person — his own agents' only."""
    if user.get("role") == "superuser":
        return None
    return {a.id for a in agents if a.user_id == user.get("id")}


PULSE_WINDOW = 600           # a pulse looks back at most this many seconds


def pulse(user: dict, cursor: dict | None) -> dict:
    """What happened since the cursor: the page polls it every second and pulses the thread of each new line."""
    stamp = now()
    with SessionLocal() as s:
        seen, depts = visible_agents(s, user)
        ids = [a.id for a in seen]
        words = _open_args(user, seen)
        scope = None if user.get("role") == "superuser" else (depts, set(ids))
        if not cursor:
            items, new = activity(s, ids, stamp - dt.timedelta(seconds=10), open_args=words, scope=scope)
        else:
            items, new = activity(s, ids, stamp - dt.timedelta(seconds=PULSE_WINDOW), after=cursor, limit=200,
                                  open_args=words, scope=scope)
        return {"cursor": new, "items": [_item_out(f, stamp) for f in items]}


def board(user: dict) -> dict:
    """The page «A2A»: a superuser sees every department, a person — the departments of his agents."""
    stamp = now()
    boss = user.get("role") == "superuser"
    with SessionLocal() as s:
        seen_agents, mine_depts = visible_agents(s, user)
        depts = {d.id: d for d in s.query(Department)}
        # A joint mission can name helpers outside the viewer's department. Only the visible roster gets photos.
        owners = {a.employee_id for a in seen_agents if a.employee_id}
        employees = {e.id: e for e in s.query(Employee).filter(
            Employee.id.in_(owners), Employee.active.is_(True))} if owners else {}
        people = []
        for a in seen_agents:
            v = persona_view(s, a, stamp)
            v["photo"] = avatars.employee_url(employees.get(a.employee_id))
            v["mine"] = a.user_id == user.get("id")
            dept = depts.get(a.department_id)
            v["department"] = dept.name if dept else "без отдела"
            # Show the capability, not a claim that a local search is running. A boss can see stale registrations.
            workspace = departments.workspace(dept)
            if (workspace["mode"] == "sales" and "tenders" in workspace["capabilities"]
                    and departments.permits(s, s.get(User, a.user_id), a)):
                v["tenders"] = True
            people.append(v)
        s.commit()  # the personas created for the view
        visible = {a.id for a in seen_agents}
        open_m = s.query(NetA2AMission).filter(NetA2AMission.status == "open").order_by(NetA2AMission.id.desc()).all()
        def shown(m):
            return boss or m.department_id in mine_depts or m.origin_agent_id in visible

        closed = s.query(NetA2AMission).filter(NetA2AMission.status != "open")
        if not boss:  # the visibility before the limit: other departments' missions do not take a person's 8 places
            closed = closed.filter((NetA2AMission.department_id.in_(mine_depts or {-1}))
                                   | (NetA2AMission.origin_agent_id.in_(visible or {-1})))
        recent = closed.order_by(NetA2AMission.closed_at.desc(), NetA2AMission.id.desc()).limit(8).all()
        missions = [mission_view(s, m) for m in open_m if shown(m)]
        approvals = []
        if boss:
            for m in s.query(NetA2AMember).filter(NetA2AMember.state == "approval").order_by(NetA2AMember.id):
                mission = s.get(NetA2AMission, m.mission_id)
                if mission.status == "open":
                    dept = depts.get(s.get(NetAgent, m.agent_id).department_id)
                    approvals.append({"member_id": m.id, "mission": mission.title, "name": _name_of(s, m.agent_id),
                                      "by": _name_of(s, s.get(NetA2AMember, m.parent_id).agent_id) if m.parent_id else "",
                                      "department": dept.name if dept else ""})
        groups = {}
        for p in people:
            groups.setdefault(p["department"], []).append(p)
        flow = flows(s, visible, missions, stamp, open_args=_open_args(user, seen_agents),
                     scope=None if boss else (mine_depts, visible))
        try:
            from .. import ai_presence
            ai = ai_presence.view(stamp, boss=boss, visible=visible)
            if ai.get("active"):
                groups.setdefault("ИИ-сотрудница", []).insert(0, with_ai(flow, ai))
        except Exception:  # noqa: BLE001  the map works without her circle
            log.exception("her circle on the A2A map")
            ai = {"active": False}
        return {"boss": boss, "groups": groups, "missions": missions, "flows": flow, "ai": ai,
                "recent": [mission_view(s, m, events=10) for m in recent], "approvals": approvals,
                "settings": {"on": enabled(), "idle_minutes": idle_minutes(), "max_members": max_members(),
                             "max_depth": max_depth()},
                "counts": {"agents": len(people), "free": sum(1 for p in people if p["free"]),
                           "busy": sum(1 for p in people if p["mission"]), "missions": len(missions)}}


def with_ai(flow: dict, ai: dict) -> dict:
    """Сияй as one more star of the field: her nodes, her threads, her log; returns her card for the groups."""
    sky = flow.setdefault("map", {})
    have = {n["id"]: n for n in sky.setdefault("nodes", [])}
    for n in ai.get("nodes") or []:
        if n["id"] in have:  # a model the agents use too: one node, her uses added
            have[n["id"]]["w"] += n["w"]
            have[n["id"]]["live"] = have[n["id"]].get("live") or n["live"]
        else:
            sky["nodes"].append(dict(n))
    sky.setdefault("uses", []).extend(ai.get("uses") or [])
    flow.setdefault("links", []).extend(ai.get("links") or [])
    key = str(ai.get("id", -1))
    sky.setdefault("logs", {})[key] = ai.get("log") or []
    sky.setdefault("agents", {})[key] = {"swarm": {"on": False, "cells": 0, "at": 0, "bees": []}, "subs": []}
    sky["feed"] = sorted((sky.get("feed") or []) + (ai.get("log") or []),
                         key=lambda f: (str(f.get("at") or ""), str(f.get("key"))), reverse=True)[:FEED_SIZE]
    return {"agent_id": ai.get("id", -1), "agent": "siyai", "name": ai["name"], "person": "", "user_id": None,
            "department_id": None, "character": "", "traits": {}, "lend": False, "window": False, "own_busy": False,
            "free": False, "why": ai.get("doing", ""), "mission": None, "mine": False, "department": "ИИ-сотрудница",
            "ai": True, "photo": ai.get("photo", ""), "initials": ai.get("initials", ""), "doing": ai.get("doing", ""),
            "tier_ru": ai.get("tier_ru", "")}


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
