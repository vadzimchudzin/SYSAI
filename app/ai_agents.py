"""Сияй asks the agents of the network: who is on line, what each is doing now, which joint work it holds.

When a message is about the agents («что делает агент Ивана?», «кто из агентов свободен?»), the code reads the network
before the model answers and puts the result into her context; the agents she looked at are kept with the message, so
the A2A map draws her threads to them. The director, admins and people with full access see every agent; an employee —
only the agents of his own computer.
"""
import datetime as dt
import re

from .db import Department, SessionLocal, User, now

ONLINE_SECONDS = 180
MAX_AGENTS = 12
ASKS = re.compile(r"агент|hermes|гермес|openclaw|рой|a2a|совместн\w* работ", re.I)


def _aware(moment):
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=dt.timezone.utc)
    return moment


def wanted(text: str, names=()) -> bool:
    """Is the message about the agents (the word, or the name of one of them)?"""
    low = (text or "").lower()
    if ASKS.search(low):
        return True
    return any(n and len(n) >= 4 and n.lower() in low for n in names)


def look(text: str, *, employee_id=None, everyone: bool = False, stamp=None) -> list:
    """The agents for her context (empty when the message is not about them or the network is off)."""
    try:
        from .net import a2a
        from .net.models import NetA2AMember, NetA2AMission, NetAgent
    except Exception:  # noqa: BLE001  the network is an optional part
        return []
    stamp = stamp or now()
    with SessionLocal() as s:
        agents = s.query(NetAgent).filter(NetAgent.status == "active").order_by(NetAgent.name).all()
        if not everyone:
            agents = [a for a in agents if employee_id is not None and a.employee_id == employee_id]
        names = [a.name for a in agents]
        if not agents or not wanted(text, names + [a2a._display(s, a, a2a.persona(s, a)) for a in agents]):
            s.commit()
            return []
        depts = {d.id: d.name for d in s.query(Department).all()}
        low = (text or "").lower()
        shown = {a.id: a2a._display(s, a, a2a.persona(s, a)) for a in agents}
        # the agent asked about by name (its own or the one in the department) goes first, before the list is cut
        named = [a for a in agents if a.name.lower() in low or (len(shown[a.id]) >= 4 and shown[a.id].lower() in low)]
        out = []
        for a in (named + [a for a in agents if a not in named])[:MAX_AGENTS]:
            row = a2a.persona(s, a)
            seen = _aware(a.last_seen_at)
            member = (s.query(NetA2AMember).join(NetA2AMission, NetA2AMission.id == NetA2AMember.mission_id)
                      .filter(NetA2AMember.agent_id == a.id, NetA2AMember.state.in_(("working", "leader")),
                              NetA2AMission.status == "open")
                      .order_by(NetA2AMember.id.desc()).first())  # only an open joint work: a closed one is history
            mission = s.get(NetA2AMission, member.mission_id) if member is not None else None
            user = s.get(User, a.user_id)
            free, why = a2a._free(s, a, row, stamp)
            out.append({"agent_id": a.id, "name": shown[a.id], "agent": a.name,
                        "person": (user.display_name or user.username) if user else "",
                        "department": depts.get(a.department_id, ""),
                        "online": bool(seen and (stamp - seen).total_seconds() <= ONLINE_SECONDS),
                        "doing": (member.doing or "") if member is not None else "",
                        "joint_work": mission.title if mission is not None else "",
                        "free": bool(free), "why_busy": "" if free else why})
        s.commit()  # the personas created for the view
        return out


RULE = ("agents — агенты сети SYSAI, которых ты только что спросила: кто на связи (online), что делает сейчас "
        "(doing), в какой совместной работе (joint_work), свободен ли. Отвечай про агентов только по этим данным.")
