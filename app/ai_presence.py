"""Сияй on the A2A map: her circle while she talks, and the threads of what she does.

She is «active» while a message waits for her or she answered within ACTIVE_SECONDS. Then the map gets her as one more
star (agent id AI_ID) with the threads of the last CHAIN_MINUTES:
  the person who wrote to her (Telegram) → Сияй → the memory of the conversation, the company base, the model,
  each skill she ran, and every agent of the network she asked about (agent → agent thread).
Who wrote and the words are shown to a superuser only; the others see the role («директор», «сотрудник»).
"""
import datetime as dt

from . import avatars, model_tiers, userbot
from .db import ConversationMessage, SessionLocal

ACTIVE_SECONDS = 300
CHAIN_MINUTES = 30
WAITING = ("agent_pending",)
AI_ID = -1                     # her star on the map: no agent of the network has this id
LOG_SIZE = 16


def _aware(moment):
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=dt.timezone.utc)


def _iso(moment):
    return moment.isoformat() if moment else None


def _role_ru(result: dict) -> str:
    if result.get("admin"):
        return "админ"
    if result.get("director"):
        return "директор"
    if result.get("reviewer"):
        return "проверяющий"
    return "сотрудник"


def _skill_title(kind: str) -> str:
    try:
        from . import agent_skills
        skill = agent_skills.SKILLS.get(kind)
        return skill.title if skill else kind
    except Exception:  # noqa: BLE001
        return kind


def view(stamp=None, *, boss: bool = False, visible=None) -> dict:
    """Her circle (the overlay) and her chain for the map. `visible` — the agent ids the viewer sees: she is drawn
    asking only those."""
    stamp = stamp or dt.datetime.now(dt.timezone.utc)
    if not userbot.ai_mode():
        return {"active": False}
    since = stamp - dt.timedelta(seconds=ACTIVE_SECONDS)
    chain_since = stamp - dt.timedelta(minutes=CHAIN_MINUTES)
    with SessionLocal() as s:
        waiting = s.query(ConversationMessage).filter(ConversationMessage.status.in_(WAITING)).count()
        last = (s.query(ConversationMessage).filter(ConversationMessage.role == "assistant")
                .order_by(ConversationMessage.id.desc()).first())
        rows = (s.query(ConversationMessage)
                .filter(ConversationMessage.role == "user", ConversationMessage.created_at >= chain_since,
                        ConversationMessage.status.in_(("agent_done",) + WAITING))
                .order_by(ConversationMessage.id.desc()).limit(60).all())
        rows = [(r.id, r.chat_id, _aware(r.created_at), r.status, dict(r.result or {})) for r in rows]
        replies = {}
        for chat, at in (s.query(ConversationMessage.chat_id, ConversationMessage.created_at)
                         .filter(ConversationMessage.role == "assistant", ConversationMessage.created_at >= chain_since)):
            at = _aware(at)
            if at and (chat not in replies or at > replies[chat]):
                replies[chat] = at
    answered = _aware(last.created_at) if last is not None else None
    active = bool(waiting) or bool(answered and answered >= since)
    if not active:
        return {"active": False}
    recent = rows[0][4] if rows else {}
    tier = recent.get("tier") or model_tiers.base()
    name = userbot.display_name()
    out = {"active": True, "id": AI_ID, "name": name, "initials": avatars.initials(name),
           "photo": "/avatars/ai" if avatars.ai_key() else "",
           "doing": (f"отвечает · в очереди {waiting}" if waiting > 1 else "отвечает") if waiting else "только что ответила",
           "tier": tier, "tier_ru": model_tiers.TIER_RU.get(tier, "OpenClaw" if tier == "openclaw" else "")}
    out.update(chain(rows, replies, stamp, boss=boss, visible=visible))
    return out


def chain(rows, replies, stamp, *, boss: bool = False, visible=None) -> dict:
    """The nodes she touched, her threads to them (uses), her threads to agents (links) and her log, newest first."""
    nodes, uses, links, log = {}, {}, {}, []
    me = f"agent:{AI_ID}"
    visible = None if visible is None else {int(i) for i in visible}

    def touch(nid, group, label, at, hint=""):
        n = nodes.setdefault(nid, {"id": nid, "group": group, "name": label, "hint": hint, "w": 0, "last": None})
        u = uses.setdefault(nid, {"a": me, "b": nid, "kind": "use", "w": 0, "last": None, "ai": True})
        for row in (n, u):
            row["w"] += 1
            if at and (row["last"] is None or at > row["last"]):
                row["last"] = at

    step = [0]

    def line(key, at, to, group, text, ok=True):
        # the steps of one message share its moment: a millisecond each keeps them in the order she made them
        step[0] += 1
        if at:
            log.append({"key": f"ai{key}", "at": at + dt.timedelta(milliseconds=step[0] % 900), "agent": AI_ID, "to": to, "group": group,
                        "text": " ".join(str(text).split())[:220], "ok": bool(ok), "ms": None})

    people, newest = {}, {}
    for row_id, chat, *_rest in rows:  # newest first: the message her last reply in the chat answered
        newest.setdefault(chat, row_id)
    for row_id, chat, at, status, result in reversed(rows):  # oldest first: the chain in the order it happened
        who = result.get("name") if boss and result.get("name") else _role_ru(result)
        pid = f"ai:person:{chat}" if boss else f"ai:person:{_role_ru(result)}"
        if pid not in people:
            people[pid] = who
        touch(pid, "telegram", people[pid], at, "пишет Сияй в Telegram")
        line(f"{row_id}in", at, pid, "telegram", f"сообщение от: {people[pid]}")
        decision = result.get("decision") or {}
        touch("ai:dialog", "memory", "Память разговора", at, "история и пересказ переписки с человеком")
        if decision.get("recalled"):
            line(f"{row_id}rc", at, "ai:dialog", "memory", "вспомнила старую переписку")
        if int(result.get("base_hits") or 0):
            touch("ai:base", "memory", "База знаний компании", at, "люди, отделы, документы, договорённости")
            line(f"{row_id}kb", at, "ai:base", "memory", f"база знаний — найдено {int(result['base_hits'])}")
        model = result.get("model")
        if model:
            nid = f"model:{model}"
            touch(nid, "model", model.split("/")[-1][:48], at, model)
            uses[nid]["role"] = "Сияй"
            line(f"{row_id}md", at, nid, "model", f"модель — {model}")
        for aid in result.get("agents_seen") or []:
            if visible is not None and int(aid) not in visible:
                continue
            key = (me, f"agent:{aid}")
            lk = links.setdefault(key, {"a": me, "b": f"agent:{aid}", "kind": "a2a", "w": 0, "last": None, "ai": True})
            lk["w"] += 1
            if at and (lk["last"] is None or at > lk["last"]):
                lk["last"] = at
            line(f"{row_id}ag{aid}", at, f"agent:{aid}", "a2a", "спросила агента: что делает, свободен ли")
        for i, action in enumerate(decision.get("actions") or []):
            kind = str((action or {}).get("type") or "")
            if not kind or kind == "recall":
                continue
            title = _skill_title(kind)
            done = result.get("outcomes") or []
            if i >= len(done):  # not run yet (or waiting for a retry): no thread until it has an outcome
                continue
            ok = (done[i] or {}).get("done", True) if isinstance(done[i], dict) else True
            touch(f"ai:skill:{kind}", "sysai", title, at, "навык Сияй")
            line(f"{row_id}sk{i}", at, f"ai:skill:{kind}", "sysai", f"навык — {title}", ok)
        if status == "agent_done" and replies.get(chat) and newest.get(chat) == row_id:  # her last reply, once
            line(f"{row_id}out", replies[chat], pid, "telegram", f"ответила: {people[pid]}")

    def fresh(last):
        return bool(last and (stamp - last).total_seconds() <= 30)

    log.sort(key=lambda r: (r["at"], r["key"]), reverse=True)
    return {"nodes": [{**n, "last": _iso(n["last"]), "live": fresh(n["last"])} for n in nodes.values()],
            "uses": [{**u, "last": _iso(u["last"]), "live": fresh(u["last"])} for u in uses.values()],
            "links": [{**lk, "last": _iso(lk["last"]), "live": fresh(lk["last"])} for lk in links.values()],
            "log": [{**f, "at": _iso(f["at"]), "age": max(0, int((stamp - f["at"]).total_seconds()))}
                    for f in log[:LOG_SIZE]]}
