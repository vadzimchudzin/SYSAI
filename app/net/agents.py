"""Agents in SYSAI (ОПО-1.x): the registry, connecting a computer with a one-time code, the token of the agent (kept
only as a hash), sign-in by that token and switching an agent off. The agent works for its person and never gets more
rights than the person has: a disabled account disables its agents at once."""
import datetime as dt
import hashlib
import re
import secrets
from dataclasses import dataclass, field

from .. import avatars
from ..db import Department, Employee, SessionLocal, User, now
from . import departments, journal
from .models import (NetAccessProfile, NetAgent, NetAgentAccess, NetAgentToken, NetDebug, NetEvent, NetHubPick,
                     NetSkillUsage, NetSkillVersion, NetSpend)

CODE_TTL = dt.timedelta(minutes=10)
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I: the code is typed by hand
TOKEN_PREFIX = "sya_"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
HARNESSES = {"hermes": "Hermes Agent", "openclaw": "OpenClaw", "other": "другая обвязка"}
STATUS_RU = {"pending": ("ждёт подключения", "amber"), "active": ("работает", "green"), "disabled": ("отключён", "red")}
SEEN_WRITE_EVERY = dt.timedelta(seconds=60)


class AgentError(Exception):
    pass


def token_hash(raw: str) -> str:
    return hashlib.sha256((raw or "").strip().encode()).hexdigest()


def normalize_code(code: str) -> str:
    raw = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
    return f"{raw[:4]}-{raw[4:]}" if len(raw) == 8 else raw


def _aware(value):
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=dt.timezone.utc)
    return value


def slug(text: str) -> str:
    table = str.maketrans({"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
                           "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
                           "с": "s", "т": "t", "у": "u", "ф": "f", "х": "h", "ц": "ts", "ч": "ch", "ш": "sh",
                           "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya"})
    out = re.sub(r"[^a-z0-9]+", "-", (text or "").lower().translate(table)).strip("-")
    return re.sub(r"-{2,}", "-", out)[:64].strip("-")


def suggest_name(prefix: str, username: str) -> str:
    return "-".join(p for p in (slug(prefix) or "agent", slug(username)) if p)[:64]


@dataclass
class AgentCtx:
    """The signed-in agent and its person, as seen by MCP and the gateway."""
    agent_id: int
    name: str
    user_id: int
    username: str
    role: str
    department_id: int | None
    employee_id: int | None
    token_id: int
    extra: dict = field(default_factory=dict)

    @property
    def superuser(self) -> bool:
        return self.role == "superuser"


def create(user_id: int, name: str = "", department_id=None, employee_id=None, harness: str = "hermes",
           profile_code: str = "", by: str = "", *, self_service: bool = False) -> NetAgent:
    from . import access
    harness = harness if harness in HARNESSES else "other"
    with SessionLocal() as s:
        user = s.get(User, user_id)
        if user is None or user.status != "approved":
            raise AgentError("Агента можно создать только для действующего аккаунта SYSAI")
        member = departments.membership(s, user)
        if self_service:
            if member is None:
                raise AgentError("Администратор должен подтвердить ваш отдел")
            if department_id is not None and department_id != member.id:
                raise AgentError("Можно установить только агента своего отдела")
            department_id, employee_id, profile_code = member.id, None, ""
        elif user.role != "superuser":
            if member is None:
                raise AgentError("Сначала назначьте отдел аккаунту сотрудника")
            if department_id is not None and department_id != member.id:
                raise AgentError("Агент должен принадлежать отделу своего владельца")
            department_id = member.id
        dept = departments.active(s, department_id)
        if department_id and dept is None:
            raise AgentError("Нет такого действующего отдела")
        if employee_id and s.get(Employee, employee_id) is None:
            raise AgentError("Нет такого сотрудника")
        explicit_name = (name or "").strip().lower()
        name = explicit_name or suggest_name(slug(dept.name)[:12] if dept else "agent", user.username)
        if not explicit_name and s.query(NetAgent.id).filter_by(name=name).first():
            # Different usernames or department names can share a slug, including after a transfer.
            suffix = f"-d{dept.id if dept else 0}-u{user.id}"
            name = name[:64 - len(suffix)].rstrip("-") + suffix
        if not NAME_RE.fullmatch(name) or len(name) > 64:
            raise AgentError("Имя агента: латиница в нижнем регистре, цифры и дефисы, например opo-ivanov")
        if s.query(NetAgent).filter(NetAgent.name == name).first():
            raise AgentError(f"Агент {name} уже есть")
        agent = NetAgent(name=name, user_id=user.id, department_id=dept.id if dept else None, employee_id=employee_id or None,
                         harness=harness, status="pending", created_by=by)
        s.add(agent)
        s.flush()
        access.ensure_builtin(s)
        mode = departments.workspace(dept)["mode"]
        code = profile_code or departments.default_profile(mode)
        if user.role == "superuser" and dept is None and not profile_code:
            code = access.default_profile_code(name)  # historical unscoped administrative agents only
        profile = s.query(NetAccessProfile).filter(NetAccessProfile.code == code).first()
        s.add(NetAgentAccess(agent_id=agent.id, profile_id=profile.id if profile else None,
                             workspace_default=bool(dept and not profile_code), overrides={}, updated_by=by))
        journal.log("agent.create", name, {"человек": user.username, "отдел": dept.name if dept else "",
                                           "обвязка": harness, "профиль": profile.name if profile else ""},
                    actor=by, agent_id=agent.id, session=s)
        s.commit()
        return agent


def issue_code(agent_id: int, by: str = "") -> str:
    """A new one-time code (10 minutes). Earlier unused codes of this agent stop working."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(8))
    code = f"{code[:4]}-{code[4:]}"
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None or not departments.permits(s, s.get(User, agent.user_id), agent):
            raise AgentError("Нет доступного агента")
        if agent.status == "disabled":
            raise AgentError("Агент отключён: сначала включите его")
        stamp = now()
        for row in s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent_id, NetAgentToken.kind == "connect",
                                                 NetAgentToken.revoked_at.is_(None)):
            row.revoked_at = stamp
        s.add(NetAgentToken(agent_id=agent_id, kind="connect", token_hash=token_hash(code), hint=code[-4:],
                            expires_at=stamp + CODE_TTL))
        journal.log("agent.code", agent.name, {"действует до": (stamp + CODE_TTL).isoformat(timespec="minutes")},
                    actor=by, agent_id=agent.id, session=s)
        s.commit()
    return code


def permits_setup_code(code: str, actor_id: int, agent_id: int | None = None) -> bool:
    with SessionLocal() as s:
        row = s.query(NetAgentToken).filter_by(token_hash=token_hash(normalize_code(code)), kind="connect").first()
        if row is None or row.revoked_at is not None or row.expires_at is None or _aware(row.expires_at) < now():
            return False
        if agent_id is not None and row.agent_id != agent_id:
            return False
        actor = s.get(User, actor_id)
        agent = s.get(NetAgent, row.agent_id)
        owner = s.get(User, agent.user_id) if agent else None
        return bool(actor and actor.status == "approved" and departments.permits(s, owner, agent)
                    and agent.status != "disabled" and (actor.role == "superuser" or actor.id == owner.id))


def exchange(code: str, host: str = "", harness: str = "", versions=None, ip: str = "") -> tuple[NetAgent, str]:
    """The installer trades the code for the agent's token. The code works once; the new computer replaces the old
    one (the previous token stops working)."""
    normalized = normalize_code(code)
    if not normalized:
        raise AgentError("Нет кода подключения")
    with SessionLocal() as s:
        row = s.query(NetAgentToken).filter(NetAgentToken.token_hash == token_hash(normalized),
                                            NetAgentToken.kind == "connect").first()
        stamp = now()
        if row is None or row.revoked_at is not None:
            raise AgentError("Код не подходит или уже использован: получите новый на странице «Агенты»")
        if _aware(row.expires_at) is not None and _aware(row.expires_at) < stamp:
            raise AgentError("Код просрочен (действует 10 минут): получите новый на странице «Агенты»")
        agent = s.get(NetAgent, row.agent_id)
        user = s.get(User, agent.user_id) if agent else None
        if not departments.permits(s, user, agent) or agent.status == "disabled":
            raise AgentError("Агент отключён или его аккаунт не действует")
        row.revoked_at = stamp
        row.last_used_at = stamp
        row.used_from = (ip or "")[:64]
        for old in s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent.id, NetAgentToken.kind == "agent",
                                                 NetAgentToken.revoked_at.is_(None)):
            old.revoked_at = stamp
        raw = TOKEN_PREFIX + secrets.token_urlsafe(32)
        s.add(NetAgentToken(agent_id=agent.id, kind="agent", token_hash=token_hash(raw), hint=raw[-4:], used_from=(ip or "")[:64]))
        agent.status = "active"
        agent.host = (host or agent.host or "")[:120]
        if harness in HARNESSES:
            agent.harness = harness
        if isinstance(versions, dict):
            agent.versions = {str(k)[:40]: str(v)[:40] for k, v in list(versions.items())[:20]}
        agent.last_seen_at = stamp
        agent.last_error = ""
        journal.log("agent.connect", agent.name, {"компьютер": agent.host, "адрес": ip}, actor=agent.name,
                    actor_kind="agent", agent_id=agent.id, session=s)
        s.commit()
        agent_id = agent.id
    from . import live
    live.drop(agent_id)  # the replaced computer's token is revoked: its open live channel goes with it
    return agent, raw


def bearer(headers) -> str:
    value = headers.get("authorization") or ""
    if value[:7].lower() == "bearer ":
        return value[7:].strip()
    return (headers.get("x-sysai-token") or "").strip()


def authenticate(raw: str, ip: str = "") -> AgentCtx | None:
    if not raw or not raw.startswith(TOKEN_PREFIX) or len(raw) > 200:
        return None
    with SessionLocal() as s:
        row = s.query(NetAgentToken).filter(NetAgentToken.token_hash == token_hash(raw), NetAgentToken.kind == "agent").first()
        if row is None or row.revoked_at is not None:
            return None
        stamp = now()
        if _aware(row.expires_at) is not None and _aware(row.expires_at) < stamp:
            return None
        agent = s.get(NetAgent, row.agent_id)
        if agent is None or agent.status != "active":
            return None
        user = s.get(User, agent.user_id)
        if not departments.permits(s, user, agent):  # losing membership also invalidates access
            return None
        last = _aware(row.last_used_at)
        if last is None or stamp - last > SEEN_WRITE_EVERY:
            row.last_used_at = stamp
            row.used_from = (ip or row.used_from or "")[:64]
            agent.last_seen_at = stamp
            s.commit()
        return AgentCtx(agent_id=agent.id, name=agent.name, user_id=user.id, username=user.username, role=user.role,
                        department_id=agent.department_id, employee_id=agent.employee_id, token_id=row.id)


def refused(raw: str):
    """Whose token was refused and why — (agent id, user id, the reason), or None when the token is of no agent at
    all. For the trace: a computer that keeps asking with a dead token is otherwise seen nowhere."""
    if not raw or not raw.startswith(TOKEN_PREFIX) or len(raw) > 200:
        return None
    with SessionLocal() as s:
        row = s.query(NetAgentToken).filter(NetAgentToken.token_hash == token_hash(raw), NetAgentToken.kind == "agent").first()
        agent = s.get(NetAgent, row.agent_id) if row is not None else None
        if agent is None:
            return None
        if row.revoked_at is not None:
            why = "токен отозван"
        elif _aware(row.expires_at) is not None and _aware(row.expires_at) < now():
            why = "срок токена истёк"
        elif agent.status != "active":
            why = "агент выключен"
        else:
            why = "у человека агента нет доступа к SYSAI"
        return agent.id, agent.user_id, why


def revoke(agent_id: int, by: str = "") -> None:
    """Switch the agent off: every token stops working at once (MCP and the gateway refuse the next call)."""
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None:
            raise AgentError("Нет такого агента")
        stamp = now()
        count = 0
        for row in s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent_id, NetAgentToken.revoked_at.is_(None)):
            row.revoked_at = stamp
            count += 1
        before = agent.status
        agent.status = "disabled"
        journal.log("agent.disable", agent.name, {"статус": {"было": before, "стало": "disabled"}, "токенов отозвано": count},
                    actor=by, agent_id=agent.id, session=s)
        s.commit()
    from . import live
    live.drop(agent_id)  # the open live channel is closed too, not only the next request refused


def enable(agent_id: int, by: str = "", boss: bool = True) -> bool:
    """Back on, but only through a new connect code: old tokens stay revoked. Only a switched-off agent (a second
    click never cuts a working agent off); its owner turns it back on only when they switched it off themselves — an
    agent stopped by an administrator waits for an administrator. Returns whether the status changed."""
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None:
            raise AgentError("Нет такого агента")
        if agent.status != "disabled":
            return False
        if not boss:
            last = (s.query(NetEvent).filter(NetEvent.agent_id == agent_id, NetEvent.action == "agent.disable")
                    .order_by(NetEvent.id.desc()).first())
            if last is not None and last.actor and last.actor != by:
                raise AgentError(f"Агента отключил {last.actor} — включить его снова может только администратор")
        agent.status = "pending"
        journal.log("agent.enable", agent.name, {"статус": {"было": "disabled", "стало": "pending"}}, actor=by,
                    agent_id=agent.id, session=s)
        s.commit()
    return True


def reassign(agent_id: int, user_id: int, department_id=None, by: str = "") -> dict:
    """Hand the agent to another person (and their department): the same name, history and spend, a new owner.
    The old computer is cut off at once (tokens revoked, live channel closed) and the new owner connects their own
    PC with a fresh code. Personal exceptions and the Telegram link belonged to the old owner and are dropped; the
    profile follows the new department (as for a new agent). A plain employee may only own an agent of their own
    approved department."""
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None:
            raise AgentError("Нет такого агента")
        user = s.get(User, user_id) if user_id else None
        if user is None or user.status != "approved":
            raise AgentError("Агента можно передать только действующему аккаунту SYSAI")
        member = departments.membership(s, user)
        if user.role != "superuser":
            if member is None:
                raise AgentError("Сначала назначьте отдел аккаунту сотрудника")
            if department_id is not None and department_id != member.id:
                raise AgentError("Агент должен относиться к подтверждённому отделу нового владельца")
            department_id = member.id
        elif department_id is None:
            department_id = member.id if member else agent.department_id
        dept = departments.active(s, department_id) if department_id else None
        if department_id and dept is None:
            raise AgentError("Нет такого действующего отдела")
        if agent.user_id == user.id and agent.department_id == (dept.id if dept else None):
            return {"changed": False, "tokens": 0}
        was = s.get(User, agent.user_id)
        before = {"человек": was.username if was else "", "отдел": agent.department_id}
        stamp = now()
        count = 0
        for row in s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent_id, NetAgentToken.revoked_at.is_(None)):
            row.revoked_at = stamp
            count += 1
        owner_changed = agent.user_id != user.id
        agent.user_id = user.id
        agent.department_id = dept.id if dept else None
        if owner_changed:
            agent.employee_id = None
            agent.host = ""
        if agent.status == "active":
            agent.status = "pending"
        row = s.query(NetAgentAccess).filter(NetAgentAccess.agent_id == agent_id).first()
        if row is None:
            row = NetAgentAccess(agent_id=agent_id, overrides={})
            s.add(row)
        # the profile is the department's default (no department — the viewer profile), never the old owner's
        row.profile_id = None
        row.workspace_default = True
        row.overrides = {}
        row.applied_rev = ""
        row.updated_at = stamp
        row.updated_by = by
        journal.log("agent.reassign", agent.name, {**journal.changes(before, {"человек": user.username,
                                                                             "отдел": agent.department_id}),
                                                   "токенов отозвано": count},
                    actor=by, agent_id=agent.id, session=s)
        s.commit()
    from . import live
    live.drop(agent_id)
    return {"changed": True, "tokens": count}


def delete(agent_id: int, by: str = "") -> None:
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        if agent is None:
            return
        name = agent.name
        # the money spent, the use of the skills and their authorship stay (without the agent): the «Расходы» page
        # keeps adding up; its journal, hub picks, tokens, access and debug texts go with it. Done here, not by the
        # database: SQLite does not keep foreign keys, and a new agent could get this id and inherit all of it.
        s.query(NetSpend).filter(NetSpend.agent_id == agent_id).update({NetSpend.agent_id: None}, synchronize_session=False)
        s.query(NetSkillUsage).filter(NetSkillUsage.agent_id == agent_id).update({NetSkillUsage.agent_id: None},
                                                                                synchronize_session=False)
        s.query(NetSkillVersion).filter(NetSkillVersion.author_agent_id == agent_id).update(
            {NetSkillVersion.author_agent_id: None}, synchronize_session=False)
        s.query(NetHubPick).filter(NetHubPick.agent_id == agent_id).delete(synchronize_session=False)
        s.query(NetEvent).filter(NetEvent.agent_id == agent_id).delete(synchronize_session=False)
        s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent_id).delete(synchronize_session=False)
        s.query(NetAgentAccess).filter(NetAgentAccess.agent_id == agent_id).delete(synchronize_session=False)
        s.query(NetDebug).filter(NetDebug.agent_id == agent_id).delete(synchronize_session=False)  # debug texts too
        s.delete(agent)
        journal.log("agent.delete", name, None, actor=by, session=s)
        s.commit()
    from . import live
    live.drop(agent_id)  # as on revoke: a deleted agent's open live channel is closed, not left counting on /health


def heartbeat(ctx: AgentCtx, data: dict) -> dict:
    """The pulse of the synchronizer: what it applied, versions, skills on the computer, the last error."""
    from . import access, hub
    data = data if isinstance(data, dict) else {}
    with SessionLocal() as s:
        agent = s.get(NetAgent, ctx.agent_id)
        stamp = now()
        agent.last_seen_at = stamp
        if isinstance(data.get("versions"), dict):
            agent.versions = {str(k)[:40]: str(v)[:40] for k, v in list(data["versions"].items())[:20]}
        if data.get("host"):
            agent.host = str(data["host"])[:120]
        if "error" in data:
            agent.last_error = str(data.get("error") or "")[:2000]
        hub_state = data.get("hub")
        if isinstance(hub_state, dict):
            skills = hub_state.get("skills") if isinstance(hub_state.get("skills"), dict) else {}
            tools = hub_state.get("tools") if isinstance(hub_state.get("tools"), dict) else {}
            conflicts = hub_state.get("conflicts") if isinstance(hub_state.get("conflicts"), list) else []
            agent.hub_state = {"skills": {str(k)[:64]: str(v)[:20] for k, v in list(skills.items())[:500]},
                               "tools": {str(k)[:64]: str(v)[:20] for k, v in list(tools.items())[:200]},
                               "conflicts": [str(c)[:64] for c in conflicts[:100]]}
        applied = str(data.get("access_rev") or "")[:16]
        row = s.query(NetAgentAccess).filter(NetAgentAccess.agent_id == ctx.agent_id).first()
        if row is not None and applied and applied != row.applied_rev:
            journal.log("access.applied", agent.name, {"было": row.applied_rev, "стало": applied}, actor=agent.name,
                        actor_kind="agent", agent_id=agent.id, session=s)
            row.applied_rev = applied
            row.applied_at = stamp
        s.commit()
    from . import installer
    from . import desktop as window
    offer = access.synchronizer_offer()
    # The offers ride in every pulse, not only in the hourly full synchronization: a new build reaches a computer in
    # one pulse (5 minutes), which is what «мгновенно прилетело» means in practice — no socket, no extra connection.
    return {"ok": True, "access_rev": access.document(ctx.agent_id)["rev"], "hub_rev": hub.manifest(ctx)["rev"],
            "sync_version": installer.version(), "update_rev": int(agent.update_rev or 0),
            "synchronizer": offer, "desktop": window.offer(offer["auto_update"]),
            "server_time": now().isoformat(timespec="seconds")}


def request_update(agent_ids=None, by: str = "") -> int:
    """«Обновить сейчас»: a new revision in the pulse makes the synchronizer update at once, not after RETRY.

    agent_ids — only these agents; None — every agent of the network. Returns how many were asked."""
    with SessionLocal() as s:
        q = s.query(NetAgent)
        if agent_ids:
            q = q.filter(NetAgent.id.in_([int(i) for i in agent_ids]))
        agents = q.all()
        for a in agents:
            a.update_rev = int(a.update_rev or 0) + 1
        journal.log("agent.update", f"{len(agents)} агент(ов)", {"кто": by}, actor=by, session=s)
        s.commit()
    return len(agents)


def listing(user: dict | None = None) -> list:
    """Agents with their state; employees see only their own agents in their approved department."""
    from . import access, live
    with SessionLocal() as s:
        q = s.query(NetAgent)
        if user is not None:
            account = s.get(User, user["id"])
            if not account or account.status != "approved":
                return []
            if account.role != "superuser":
                department = departments.membership(s, account)
                if department is None:
                    return []
                q = q.filter(NetAgent.user_id == account.id, NetAgent.department_id == department.id)
        agents = q.order_by(NetAgent.name).all()
        users = {u.id: u for u in s.query(User).filter(User.id.in_([a.user_id for a in agents] or [0]))}
        linked = {a.employee_id for a in agents if a.employee_id}
        photos = {e.id: avatars.employee_url(e) for e in s.query(Employee).filter(
            Employee.id.in_(linked), Employee.active.is_(True))} if linked else {}
        depts = {d.id: d.name for d in s.query(Department).all()}
        out = []
        for a in agents:
            doc = access.document(a.id, session=s)
            row = s.query(NetAgentAccess).filter(NetAgentAccess.agent_id == a.id).first()
            u = users.get(a.user_id)
            out.append({"id": a.id, "name": a.name, "status": a.status, "status_ru": STATUS_RU.get(a.status, (a.status, "gray")),
                        "user": u.username if u else "—", "user_name": (u.display_name or u.username) if u else "—",
                        "employee_photo": photos.get(a.employee_id, ""),
                        "department": depts.get(a.department_id, ""), "harness": HARNESSES.get(a.harness, a.harness),
                        "host": a.host, "versions": a.versions or {}, "last_seen_at": a.last_seen_at,
                        "last_error": a.last_error, "profile": doc["profile"]["name"], "rev": doc["rev"],
                        "applied_rev": row.applied_rev if row else "", "applied_at": row.applied_at if row else None,
                        "update_rev": int(a.update_rev or 0),
                        # «Рой агентов»: что агент получает и личная ли это настройка — из того же документа, второй раз не собирается
                        "swarm": doc["rules"]["swarm"], "swarm_own": "swarm" in (doc["overrides"] or {}),
                        "live": live.connected(a.id)})  # на связи сейчас: изменение дойдёт сразу, а не с пульсом
        return out
