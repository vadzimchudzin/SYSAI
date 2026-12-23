"""Addresses of the agent network. Pages for people (/agents, /agents/access, /hub, /files) and the API of agents
(/agents/api/*, /mcp, /v1/*). Every address answers 404 while the setting «agents_on» is off."""
import asyncio
import functools
import json
import os
import weakref
from urllib.parse import quote

import anyio
import httpx
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from .. import avatars, config, settings_store, storage
from ..db import Department, Employee, SessionLocal, User
from . import a2a, access, agents, departments, desktop, memory, enabled, files, gateway, hub, hub_bundles, installer, invoices, journal, live, mcp, pictures, plc_library, soul, spend, trace
from .models import NetAccessProfile, NetAgent, NetAgentToken, NetSkill

router = APIRouter()
MAX_OWN_AGENTS = 3


def _m():
    from .. import main  # the helpers of the panel; imported late, main imports this module
    return main


def _person(request: Request, admin: bool = False) -> dict:
    if not enabled():
        raise HTTPException(404, "Not Found")
    m = _m()
    (m.guard_admin if admin else m.guard)(request)
    return m.current_user(request)


def _page(request: Request, name: str, **ctx):
    return _m().page(request, name, **ctx)


def _back(url: str, msg: str = "", error: str = "") -> RedirectResponse:
    """Back to a page with a message; the message goes before the #anchor, otherwise the browser keeps it in the anchor."""
    url, mark, anchor = url.partition("#")
    sep = "&" if "?" in url else "?"
    if msg:
        url += f"{sep}msg={quote(msg)}"
    elif error:
        url += f"{sep}error={quote(error)}"
    return RedirectResponse(url + mark + anchor, 303)


def _server(request: Request) -> str:
    """The address the agent will be given in its signed document (gateway, MCP, installer) — it must be the address
    that actually reaches this app.

    PUBLIC_URL wins when set. Without it the address comes from the request — and behind a platform that mounts the
    app under a prefix (Hostless: `/apps/sysai`, or any reverse proxy that strips the path), `request.base_url` loses
    that prefix, so the agent got `https://host/v1` and every model call ended in the platform's 404 «Resource not
    found» instead of the gateway. `X-Forwarded-Prefix` and the ASGI `root_path` carry the mount point; put it back.
    """
    canonical = access.agents_server()
    if canonical:
        return canonical
    if config.PUBLIC_URL:
        return config.PUBLIC_URL.rstrip("/")
    base = str(request.base_url).rstrip("/")
    for prefix in (request.headers.get("x-forwarded-prefix") or "",
                   request.scope.get("root_path") or ""):
        prefix = prefix.strip().rstrip("/")
        if prefix and not base.endswith(prefix):
            base += prefix if prefix.startswith("/") else "/" + prefix
    return base


def _ip(request: Request) -> str:
    return request.client.host if request.client else ""


def when(value) -> str:
    """A moment for the pages, in the company's time zone."""
    import datetime as dt
    import zoneinfo
    if not value:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.astimezone(zoneinfo.ZoneInfo(config.TIMEZONE)).strftime("%d.%m.%Y %H:%M")


def clock(value) -> str:
    """The time of a step of the trace, to the second, in the company's time zone."""
    import zoneinfo
    if not value:
        return ""
    return trace.aware(value).astimezone(zoneinfo.ZoneInfo(config.TIMEZONE)).strftime("%H:%M:%S")


def _int(value):
    try:
        return int(value) if str(value or "").strip() else None
    except (TypeError, ValueError):
        return None


def _api_error(status: int, message: str, code: str = "error", headers=None) -> JSONResponse:
    return JSONResponse({"error": {"message": message, "code": code}}, status, headers=headers)


GATEWAY_THREADS = 64  # requests to the models and MCP calls waiting at once; the pages have threads of their own
_limiters = weakref.WeakKeyDictionary()


def _limiter() -> anyio.CapacityLimiter:
    loop = asyncio.get_running_loop()
    if loop not in _limiters:
        _limiters[loop] = anyio.CapacityLimiter(GATEWAY_THREADS)
    return _limiters[loop]


async def _in_thread(func, *args):
    """A model answers for minutes, a tool waits for the base or Telegram: the wait goes to a thread of the agents, so
    neither the server nor the pages of SYSAI stand still meanwhile."""
    return await anyio.to_thread.run_sync(func, *args, limiter=_limiter())


async def _relay(chunks):
    """A stream of a model: each wait for its next piece in a thread of the agents."""
    end = object()
    try:
        while True:
            piece = await anyio.to_thread.run_sync(next, chunks, end, limiter=_limiter())
            if piece is end:
                return
            yield piece
    finally:
        chunks.close()  # the agent went away: the stream to OpenRouter is closed and the request counted


def _agent_ctx(request: Request):
    """(AgentCtx, None) or (None, the JSON answer to give)."""
    if not enabled():
        return None, _api_error(404, "Not Found", "not_found")
    ctx = agents.authenticate(agents.bearer(request.headers), _ip(request))
    if ctx is None:
        return None, _api_error(401, "Нужен действующий токен агента SYSAI", "unauthorized", {"WWW-Authenticate": "Bearer"})
    task = "".join(ch for ch in str(request.headers.get("x-sysai-task") or "") if ch.isprintable())[:64].strip()
    if task:  # the task of the board the agent works on: its steps go into one run of the trace (ОПО-5.7)
        ctx.extra["task"] = task
    return ctx, None


def _choices() -> dict:
    with SessionLocal() as s:
        return {"users": [{"id": u.id, "username": u.username, "name": u.display_name or u.username}
                          for u in s.query(User).filter(User.status == "approved").order_by(User.username)],
                "departments": [{"id": d.id, "name": d.name} for d in s.query(Department).filter(Department.active.is_(True))
                                .order_by(Department.name)],
                "employees": [{"id": e.id, "name": e.name, "telegram": bool(e.telegram_chat_id)}
                              for e in s.query(Employee).filter(Employee.active.is_(True)).order_by(Employee.name)]}


# ============================================================================= pages: agents
@router.get("/agents", response_class=HTMLResponse)
def agents_page(request: Request, msg: str = "", error: str = ""):
    me = _person(request)
    boss = me["role"] == "superuser"
    own = agents.listing(me)
    assigned = departments.assigned(me["id"])
    spend = gateway.summary(days=1)["by_agent"]
    return _page(request, "net/agents.html", agents=own, assigned_department=assigned, department_agent=assigned, boss=boss, msg=msg, error=error,
                 spend=spend, profiles=access.profiles() if boss else [], harnesses=agents.HARNESSES,
                 can_create=boss or (assigned is not None and len(own) < MAX_OWN_AGENTS),
                 sync_version=installer.version(), desktop_version=desktop.version(),
                 sync_build=installer.build()[:12], server_commit=(os.getenv("RENDER_GIT_COMMIT") or "")[:7],
                 agents_server=access.agents_server(), agents_server_now=_server(request), **_choices())


# ============================================================================= pages: spend
def _spend_scope(me: dict, agent: str):
    """The agents of the report a person may choose from and the ids to sum (None — every agent, for a superuser)."""
    mine = agents.listing(me)
    chosen = _int(agent)
    if chosen is not None:
        if chosen not in {a["id"] for a in mine}:
            raise HTTPException(404, "Нет такого агента")
        return mine, chosen, [chosen]
    return mine, None, (None if me["role"] == "superuser" else [a["id"] for a in mine])


def _spend_person(request: Request) -> dict:
    """«Расходы» holds the company AI limit too, so a superuser has the page even with the agents network off."""
    m = _m()
    m.guard(request)
    me = m.current_user(request)
    if not enabled() and me["role"] != "superuser":
        raise HTTPException(404, "Not Found")
    return me


@router.get("/agents/spend", response_class=HTMLResponse)
def spend_page(request: Request, days: str = "7", agent: str = "", msg: str = "", error: str = ""):
    me = _spend_person(request)
    boss = me["role"] == "superuser"
    mine, chosen, ids = _spend_scope(me, agent) if enabled() else ([], None, [])
    return _page(request, "net/spend.html", r=spend.report(ids, spend.period(days)), agents=mine, chosen=chosen,
                 boss=boss, periods=spend.PERIODS, groups=spend.GROUPS, fmt_tokens=trace.tokens,
                 today=_m().spend_today() if boss else None, msg=msg, error=error)


@router.post("/agents/spend/limit")
def spend_limit_save(request: Request, daily_budget_usd: str = Form(...), days: str = Form("7")):
    """The company daily AI limit (Сияй, meetings and the shared ceiling of the PC agents). Superusers only."""
    me = _spend_person(request)
    if me["role"] != "superuser":
        raise HTTPException(403, "Раздел доступен только суперпользователю.")
    value = _m().parse_daily_budget(daily_budget_usd)
    settings_store.set_many({"daily_budget_usd": value})
    shown = f"${value:.2f} в день" if value else "без лимита"
    return _back(f"/agents/spend?days={spend.period(days)}#limits", msg=f"Лимит сохранён: {shown}")


@router.get("/agents/spend.csv")
def spend_csv(request: Request, days: str = "7", agent: str = ""):
    me = _person(request)
    _, chosen, ids = _spend_scope(me, agent)
    days = spend.period(days)
    name = f"sysai-spend-{days}d" + (f"-{chosen}" if chosen else "") + ".csv"
    return Response(spend.csv_rows(ids, days), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/agents/create")
def agents_create(request: Request, user_id: str = Form(""), name: str = Form(""), department_id: str = Form(""),
                  employee_id: str = Form(""), harness: str = Form("hermes"), profile: str = Form("")):
    me = _person(request)
    boss = me["role"] == "superuser"
    if not boss and len(agents.listing(me)) >= MAX_OWN_AGENTS:
        return _back("/agents", error=f"Не больше {MAX_OWN_AGENTS} агентов на человека")
    owner = _int(user_id) if boss else me["id"]
    if not boss and department_id and _int(department_id) is None:
        return _back("/agents", error="Нет такого действующего отдела")
    try:
        # Employee defaults come from the approved department workspace, not from the submitted profile.
        agent = agents.create(owner or me["id"], name, _int(department_id), _int(employee_id) if boss else None, harness,
                              profile if boss else "", by=me["username"], self_service=not boss)
    except agents.AgentError as exc:
        return _back("/agents", error=str(exc))
    if boss and profile in ("supply", "sales") and agent.department_id:
        with SessionLocal() as s:
            affected = departments.apply_workspace_profile(s, agent.department_id, profile)
            s.commit()
        if affected:
            live.poke(affected, "access")
    return _back(f"/agents/{agent.id}", msg="Агент создан. Получите код и подключите компьютер")


@router.post("/agents/install", response_class=HTMLResponse)
def department_agent_install(request: Request):
    """Prepare the caller's own Department agent; this route accepts no identity or profile from the form."""
    me = _person(request)
    if not departments.assigned(me["id"]):
        return _back("/agents", error="Администратор должен подтвердить ваш отдел")
    own = agents.listing(me) if me["role"] != "superuser" else []
    existing = next((row for row in own if row["status"] != "disabled"), None)
    if existing:
        return agent_connect(request, existing["id"])
    if own:
        return _back("/agents", error="Агент отключён: сначала включите его")
    try:
        row = agents.create(me["id"], by=me["username"], self_service=True)
    except agents.AgentError as exc:
        return _back("/agents", error=str(exc))
    return agent_connect(request, row.id)


def _own_agent(me: dict, agent_id: int) -> NetAgent:
    with SessionLocal() as s:
        agent = s.get(NetAgent, agent_id)
        actor = s.get(User, me["id"])
        if (agent is None or not actor or actor.status != "approved"
                or (actor.role != "superuser" and not departments.permits(s, actor, agent))):
            raise HTTPException(404, "Нет такого агента")
    return agent


def _agent_view(request: Request, me: dict, agent_id: int, msg: str = "", error: str = "", code: str = ""):
    agent = _own_agent(me, agent_id)
    boss = me["role"] == "superuser"
    item = next(a for a in agents.listing(None) if a["id"] == agent.id)
    doc = access.document(agent.id, _server(request))
    with SessionLocal() as s:
        tokens = [{"kind": t.kind, "hint": t.hint, "created_at": t.created_at, "expires_at": t.expires_at,
                   "last_used_at": t.last_used_at, "used_from": t.used_from, "revoked_at": t.revoked_at}
                  for t in s.query(NetAgentToken).filter(NetAgentToken.agent_id == agent.id)
                  .order_by(NetAgentToken.created_at.desc()).limit(10)]
    harness_yaml = access.to_yaml(doc["doc"]["harness_config"]) if doc["doc"]["harness_config"] else ""
    return _page(request, "net/agent.html", a=item, agent=agent, doc=doc, rules=doc["rules"], boss=boss, msg=msg,
                 error=error, code=code, server=_server(request), tokens=tokens, harness_yaml=harness_yaml,
                 hermes_note=access.hermes_note(item.get("versions")),
                 spend=gateway.summary(agent.id, days=7), events=journal.feed(agent.id, 40), profiles=access.profiles(),
                 runs=trace.runs(agent.id, days=2)[:3], debug_until=trace.debug_until(agent.id), fmt_tokens=trace.tokens,
                 fmt_ms=trace.duration, clock=clock, debug_hours=trace.DEBUG_HOURS,
                 overrides=json.dumps(doc["overrides"] or {}, ensure_ascii=False, indent=2),
                 sections=access.SECTION_RU, tier_ru=access.TIER_RU, scope_ru=access.SCOPE_RU, level_ru=access.LEVEL_RU,
                 internet_ru=access.INTERNET_RU, harnesses=agents.HARNESSES, ttl=int(agents.CODE_TTL.total_seconds() // 60),
                 sync_version=installer.version(), sync_build=installer.build()[:12],
                 desktop_version=desktop.version(), **_choices())


@router.get("/agents/{agent_id:int}", response_class=HTMLResponse)
def agent_page(request: Request, agent_id: int, msg: str = "", error: str = ""):
    me = _person(request)
    return _agent_view(request, me, agent_id, msg, error)


@router.post("/agents/{agent_id:int}/connect", response_class=HTMLResponse)
def agent_connect(request: Request, agent_id: int):
    me = _person(request)
    _own_agent(me, agent_id)
    try:
        code = agents.issue_code(agent_id, by=me["username"])
    except agents.AgentError as exc:
        return _back(f"/agents/{agent_id}", error=str(exc))
    resp = _agent_view(request, me, agent_id, code=code)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@router.get("/agents/{agent_id:int}/trace", response_class=HTMLResponse)
def agent_trace(request: Request, agent_id: int, days: int = 1, errors: int = 0, msg: str = "", error: str = ""):
    me = _person(request)
    agent = _own_agent(me, agent_id)
    days = max(1, min(trace.DEBUG_KEEP_DAYS, days))
    runs = trace.runs(agent.id, days=days)
    if errors:
        runs = [r for r in runs if r["errors"]]
    return _page(request, "net/trace.html", agent=agent, runs=runs, days=days, only_errors=bool(errors), msg=msg,
                 error=error, debug_until=trace.debug_until(agent.id), debug_by=agent.debug_by or "",
                 debug_hours=trace.DEBUG_HOURS, keep_days=trace.DEBUG_KEEP_DAYS, fmt_tokens=trace.tokens,
                 fmt_ms=trace.duration, clock=clock)


@router.get("/agents/{agent_id:int}/trace/{text_id:int}", response_class=HTMLResponse)
def agent_trace_text(request: Request, agent_id: int, text_id: int):
    me = _person(request)
    agent = _own_agent(me, agent_id)
    item = trace.text(agent.id, text_id)
    if item is None:
        raise HTTPException(404, "Нет такого текста: режим отладки хранит их 7 дней")
    return _page(request, "net/trace_text.html", agent=agent, item=item,
                 request_text=json.dumps(item["request"], ensure_ascii=False, indent=2, default=str),
                 response_text=json.dumps(item["response"], ensure_ascii=False, indent=2, default=str))


@router.post("/agents/server")
async def agents_server(request: Request):
    """The address the agents are given; after a move every computer checks it and moves on its next pulse."""
    me = _person(request)
    if me["role"] != "superuser":
        raise HTTPException(403, "Адрес SYSAI для агентов меняет суперпользователь")
    form = await request.form()
    value = str(form.get("server") or "").strip().rstrip("/")
    if value and not value.startswith(("https://", "http://")):
        return _back("/agents", error="Адрес SYSAI — вида https://sysai.example.ru")
    settings_store.set_many({"agents_server": value})
    told = live.poke(None, "sync")
    return _back("/agents", msg=("Адрес для агентов: " + value if value else "Адрес для агентов — тот, по которому открыт SYSAI")
                 + f". {_reach(told)}")


@router.post("/agents/update")
async def agents_update(request: Request):
    """«Обновить всех» или выбранных: каждый компьютер обновится при следующем пульсе."""
    me = _person(request)
    if me["role"] != "superuser":
        raise HTTPException(403, "Обновлять агентов сети может суперпользователь")
    form = await request.form()
    scope = str(form.get("scope") or "")
    ids = [int(i) for i in form.getlist("ids") if str(i).isdigit()]
    if scope != "all" and not ids:
        return _back("/agents", error="Отметьте агентов галочками или нажмите «Обновить всех»")
    n = agents.request_update(None if scope == "all" else ids, by=me["username"])
    now_ = live.poke(None if scope == "all" else ids, "update")
    what = "все агенты" if scope == "all" else "выбранные агенты"
    return _back("/agents", msg=f"Обновление отправлено: {what} ({n}). {_on_line(now_, n)}")


def _reach(told: int) -> str:
    """After a poke to everyone: who got it at once and who learns at the pulse — said, not promised."""
    if told:
        return f"агенты на связи ({told}) получили сразу, остальные — при следующей синхронизации"
    return "агенты получат при следующей синхронизации (сейчас никто не на связи)"


def _on_line(now_: int, asked: int) -> str:
    """How many got it at once over the live channel and how many wait for the pulse — said, not promised."""
    if asked <= 0:
        return "Агентов нет — обновлять некого"
    rest = max(0, asked - now_)
    if not rest:
        return "Все на связи — ставят сейчас"
    if not now_:
        return "Сейчас никто не на связи — получат при следующем пульсе, до 5 минут"
    return f"На связи {now_} — ставят сейчас; остальные ({rest}) получат при следующем пульсе, до 5 минут"


@router.post("/agents/{agent_id:int}/{action}")
async def agent_action(request: Request, agent_id: int, action: str):
    me = _person(request)
    agent = _own_agent(me, agent_id)
    boss = me["role"] == "superuser"
    form = await request.form()
    try:
        if action == "disable":
            agents.revoke(agent_id, by=me["username"])
            return _back(f"/agents/{agent_id}", msg="Агент отключён: токен отозван, MCP и шлюз ему отказывают")
        if action == "enable":
            if not agents.enable(agent_id, by=me["username"], boss=boss):
                return _back(f"/agents/{agent_id}", msg="Агент уже включён")
            return _back(f"/agents/{agent_id}", msg="Агент включён: получите новый код подключения")
        if action == "debug":
            on = str(form.get("on") or "") == "1"
            trace.set_debug(agent_id, on, by=me["username"])
            return _back(f"/agents/{agent_id}/trace", msg=f"Режим отладки включён на {trace.DEBUG_HOURS} ч: SYSAI сохраняет "
                                                         "тексты запросов, ответов и вызовов MCP" if on else
                         "Режим отладки выключен: тексты больше не сохраняются")
        if action == "update":
            agents.request_update([agent_id], by=me["username"])
            if live.poke([agent_id], "update"):
                return _back(f"/agents/{agent_id}", msg="Обновление отправлено: компьютер на связи и ставит последнюю версию сейчас")
            return _back(f"/agents/{agent_id}", msg="Обновление запрошено: компьютер сейчас не на связи — получит его при "
                                                    "следующем пульсе (до 5 минут) и поставит последнюю версию сам")
        if action == "reassign" and boss:
            owner = _int(form.get("user_id"))
            department = _int(form.get("department_id")) if form.get("department_id") else None
            done = agents.reassign(agent_id, owner, department, by=me["username"])
            if not done["changed"]:
                return _back(f"/agents/{agent_id}", msg="Агент уже у этого человека и отдела")
            return _back(f"/agents/{agent_id}", msg="Агент передан: старый компьютер отключён, доступы — по отделу нового "
                                                    "владельца. Получите код и подключите его компьютер")
        if action == "delete" and boss:
            agents.delete(agent_id, by=me["username"])
            return _back("/agents", msg=f"Агент {agent.name} удалён")
        if action == "access" and boss:
            text = str(form.get("overrides") or "").strip()
            try:
                overrides = json.loads(text) if text else {}
            except ValueError:
                return _back(f"/agents/{agent_id}#access", error="Личные исключения: это не JSON")
            profile_id = _int(form.get("profile_id")) if "profile_id" in form else access.KEEP
            with SessionLocal() as s:
                row = s.get(NetAgent, agent_id)
                if row is None:
                    raise agents.AgentError("Нет такого агента")
                owner = s.get(User, row.user_id)
                department_id = _int(form.get("department_id")) if "department_id" in form else row.department_id
                if owner and owner.role != "superuser":
                    department = departments.membership(s, owner)
                    if not department or department_id != department.id:
                        raise agents.AgentError("Агент должен относиться к подтверждённому отделу владельца")
                access.set_agent_access(agent_id, profile_id, overrides, by=me["username"], session=s)
                before = {"сотрудник": row.employee_id, "отдел": row.department_id}
                if "employee_id" in form:
                    row.employee_id = _int(form.get("employee_id"))
                row.department_id = department_id
                profile = s.get(NetAccessProfile, profile_id) if profile_id is not access.KEEP and profile_id else None
                affected = departments.apply_workspace_profile(s, department_id, profile.code if profile else None)
                changes = journal.changes(before, {"сотрудник": row.employee_id, "отдел": row.department_id})
                if changes:
                    journal.log("agent.settings", row.name, changes, actor=me["username"], agent_id=row.id, session=s)
                s.commit()
            told = live.poke(sorted(set(affected) | {agent_id}), "access")
            return _back(f"/agents/{agent_id}#access", msg="Доступы сохранены: " + (
                "компьютер на связи — получил сразу" if told else
                "компьютер сейчас не на связи — применит при следующем пульсе"))
    except (agents.AgentError, access.AccessError) as exc:
        return _back(f"/agents/{agent_id}", error=str(exc))
    raise HTTPException(404, "Нет такого действия")


# ============================================================================= pages: the swarm («Рой агентов»)
@router.get("/agents/swarm", response_class=HTMLResponse)
def swarm_page(request: Request, msg: str = "", error: str = "", pick: str = ""):
    """«Рой агентов»: сота на человека с агентом; включить рой, число сот и сколько работают разом — каждому
    свои (личные исключения агента, раздел swarm), без правки общего профиля."""
    me = _person(request, admin=True)
    cells = agents.listing(me)  # раздел swarm уже в списке: документ агента собирается один раз
    live_n = sum(1 for c in cells if c["live"])
    on_n = sum(1 for c in cells if c["swarm"]["on"])
    chosen = next((c for c in cells if str(c["id"]) == pick), cells[0] if cells else None)
    return _page(request, "net/swarm.html", cells=cells, chosen=chosen, msg=msg, error=error, live_n=live_n, on_n=on_n,
                 limits=access.SWARM_CELLS, section=access.SECTION_RU["swarm"])


@router.get("/agents/swarm/live")
def swarm_live(request: Request):
    """Which computers hold the live channel now: the swarm page repaints «на связи» without a reload."""
    _person(request, admin=True)
    with SessionLocal() as s:
        ids = [a for (a,) in s.query(NetAgent.id).all()]
    return JSONResponse({"live": {str(i): live.connected(i) for i in ids}}, headers={"Cache-Control": "no-store"})


@router.post("/agents/swarm/{agent_id:int}")
async def swarm_save(request: Request, agent_id: int):
    me = _person(request, admin=True)
    form = await request.form()
    try:
        got = access.set_agent_swarm(agent_id, bool(form.get("on")), form.get("cells"), form.get("at"), by=me["username"])
    except access.AccessError as exc:
        return _back(f"/agents/swarm?pick={agent_id}", error=str(exc))
    said = (f"рой включён: {got['cells']} сот, разом {got['at']}" if got["on"] else "рой выключен")
    if live.poke([agent_id], "swarm"):
        return _back(f"/agents/swarm?pick={agent_id}", msg=f"Сохранено — {said}. Компьютер на связи — получил сразу")
    return _back(f"/agents/swarm?pick={agent_id}", msg=f"Сохранено — {said}. Компьютер сейчас не на связи — применит "
                                                       "при следующем пульсе")


# ============================================================================= pages: the team of agents (A2A)
def _ai_tiers() -> dict:
    from .. import model_tiers
    return {"tiers": model_tiers.TIERS, "ru": model_tiers.TIER_RU, "base": model_tiers.base(), "max": model_tiers.ceiling()}


@router.get("/agents/a2a", response_class=HTMLResponse)
def a2a_page(request: Request, msg: str = "", error: str = "", m: str = ""):
    """«A2A»: живая карта — агенты и сервисы SYSAI, нити обменов, совместная работа отдела, журнал, права."""
    me = _person(request)
    data = a2a.board(me)
    chosen = next((x for x in data["missions"] + data["recent"] if str(x["id"]) == m), None)
    return _page(request, "net/a2a.html", board=data, chosen=chosen, msg=msg, error=error, me=me,
                 traits=a2a.TRAITS, trait_ru=a2a.TRAIT_RU, boss=data["boss"], ai_tiers=_ai_tiers())


@router.get("/agents/a2a/live")
def a2a_live(request: Request):
    """The same board as JSON: the page repaints the scheme every few seconds without a reload."""
    me = _person(request)
    return JSONResponse(json.loads(json.dumps(a2a.board(me), default=str)), headers={"Cache-Control": "no-store"})


@router.get("/agents/a2a/pulse")
def a2a_pulse(request: Request, e: int | None = None, s: int | None = None, m: int | None = None, a: int | None = None):
    """What the agents did since the cursor (the ids of the last rows the page saw): the page polls it every second and
    pulses the thread of each new exchange, between the full repaints of /agents/a2a/live."""
    me = _person(request)
    cursor = {"e": e, "s": s, "m": m, "a": a} if None not in (e, s, m, a) else None
    return JSONResponse(json.loads(json.dumps(a2a.pulse(me, cursor), default=str)), headers={"Cache-Control": "no-store"})


@router.post("/agents/a2a/lend/{agent_id:int}")
async def a2a_lend(request: Request, agent_id: int):
    me = _person(request)
    _own_agent(me, agent_id)
    form = await request.form()
    try:
        a2a.set_lend(agent_id, bool(form.get("lend")), me)
    except a2a.A2AError as exc:
        return _back("/agents/a2a", error=str(exc))
    return _back("/agents/a2a", msg="Агент помогает команде" if form.get("lend") else "Агент работает только на владельца")


@router.post("/agents/a2a/recall/{agent_id:int}")
def a2a_recall(request: Request, agent_id: int):
    me = _person(request)
    _own_agent(me, agent_id)
    got = a2a.recall_by_person(agent_id, me["username"])
    said = "Агент отозван владельцем" + (f"; задачи переданы: {len(got.get('handed') or [])}" if got.get("handed") else "")
    return _back("/agents/a2a", msg=said if got.get("was") else "Агент и так не в совместной работе")


@router.post("/agents/a2a/persona/{agent_id:int}")
async def a2a_persona(request: Request, agent_id: int):
    me = _person(request, admin=True)
    form = await request.form()
    try:
        a2a.set_persona(agent_id, form.get("display") or "", form.get("character") or "",
                        {t: form.get(t) for t in a2a.TRAITS}, by=me["username"])
    except a2a.A2AError as exc:
        return _back("/agents/a2a#people", error=str(exc))
    return _back("/agents/a2a#people", msg="Личность агента сохранена")


@router.post("/agents/a2a/approve/{member_id:int}")
async def a2a_approve(request: Request, member_id: int):
    me = _person(request, admin=True)
    form = await request.form()
    try:
        a2a.approve(member_id, form.get("yes") == "1", by=me["username"])
    except a2a.A2AError as exc:
        return _back("/agents/a2a", error=str(exc))
    return _back("/agents/a2a", msg="Одобрено" if form.get("yes") == "1" else "Отказано")


@router.post("/agents/a2a/stop/{mission_id:int}")
def a2a_stop(request: Request, mission_id: int):
    me = _person(request, admin=True)
    try:
        a2a.stop(mission_id, by=me["username"])
    except a2a.A2AError as exc:
        return _back("/agents/a2a", error=str(exc))
    return _back("/agents/a2a", msg="Миссия остановлена, помощники свободны")


@router.post("/agents/a2a/settings")
async def a2a_settings(request: Request):
    me = _person(request, admin=True)
    form = await request.form()
    try:
        a2a.set_settings(form.get("on"), form.get("idle"), form.get("members"), form.get("depth"), by=me["username"])
    except a2a.A2AError as exc:
        return _back("/agents/a2a#settings", error=str(exc))
    return _back("/agents/a2a#settings", msg="Настройки команды сохранены")


# ============================================================================= pages: access profiles
@router.post("/agents/access/jev-probe")
def access_jev_probe(request: Request):
    """«Проверить Jev»: one tiny request through sysai/auto; what came back is shown on the page."""
    _person(request, admin=True)
    res = gateway.probe_jev()
    if res["ok"]:
        return _back("/agents/access#models", msg=f"Jev работает: ответила {res['served'] or 'модель'} за {res['ms']} мс")
    return _back("/agents/access#models", error="Jev не ответил: " + ((f"HTTP {res['status']} " if res["status"] else "") + res["message"])[:200])


@router.get("/agents/access", response_class=HTMLResponse)
def access_page(request: Request, msg: str = "", error: str = "", edit: str = ""):
    _person(request, admin=True)
    models = settings_store.get("agents_models") or {}
    spare = settings_store.get("agents_fallback")
    return _page(request, "net/access.html", profiles=access.profiles(), msg=msg, error=error, edit=edit,
                 jev=gateway.jev_status(), edits=access.EDITS, edits_ru=access.EDITS_RU,
                 sections=access.SECTION_RU, tiers=access.TIERS, text_tiers=access.TEXT_TIERS, tier_ru=access.TIER_RU,
                 model_tiers=access.MODEL_TIERS,
                 cost_tiers=access.COST_TIERS, cost_ru=access.COST_RU, scopes=access.SCOPES,
                 scope_ru=access.SCOPE_RU, levels=access.LEVELS, level_ru=access.LEVEL_RU, internet=access.INTERNET,
                 internet_ru=access.INTERNET_RU, always_deny=access.ALWAYS_DENY, sysai_tools=access.SYSAI_TOOLS,
                 files_common=access.FILES_COMMON, files_own=access.FILES_OWN,
                 models={t: (models.get(t) if isinstance(models, dict) else "") or gateway.DEFAULT_MODELS.get(t, "")
                         for t in access.MODEL_TIERS},
                 fallbacks={t: str(spare.get(t) or "") if isinstance(spare, dict) and t in spare else
                            gateway.DEFAULT_FALLBACK.get(t, "") for t in access.MODEL_TIERS},
                 vision_default=settings_store.get("vision_model"), mcp_per_minute=mcp.rate_limit(),
                 hub_hosts="\n".join(settings_store.get("agents_hub_hosts") or hub.DEFAULT_HOSTS),
                 soul=soul.texts(), soul_departments=_soul_departments(), soul_max=soul.MAX_TEXT,
                 events=journal.feed(None, 20, "profile:"))


def _soul_departments() -> list:
    """Departments for the additions of the character: the active ones and any that already has an addition."""
    names = [d["name"] for d in _choices()["departments"]]
    for name in soul.texts()["departments"]:
        if not any(n.lower() == name.lower() for n in names):
            names.append(name)
    return names


@router.post("/agents/access/soul")
async def access_soul(request: Request):
    me = _person(request, admin=True)
    form = await request.form()
    additions = {}
    for key, name in form.items():
        if key.startswith("dept_name_") and str(name).strip():
            additions[str(name).strip()] = str(form.get("dept_" + key[10:]) or "")
    soul.save(str(form.get("common") or ""), additions, by=me["username"])
    told = live.poke(None, "soul")
    return _back("/agents/access#soul", msg=f"Характер сохранён: новый SOUL.md — {_reach(told)}")


@router.post("/agents/access/settings")
async def access_settings(request: Request):
    me = _person(request, admin=True)
    form = await request.form()
    models, spare = {}, {}
    for tier in access.MODEL_TIERS:  # sysai/auto has no model of its own: Jev picks among these
        for prefix, table in (("model_", models), ("fallback_", spare)):
            value = str(form.get(prefix + tier) or "").strip()
            if value and (len(value) > 200 or not all(ch.isalnum() or ch in "._:/-~" for ch in value)):
                return _back("/agents/access#models", error=f"Некорректный идентификатор модели: {value}")
            table[tier] = value
    hosts = [h.strip().lower() for h in str(form.get("hub_hosts") or "").replace(",", "\n").splitlines() if h.strip()][:100]
    per_minute = _int(form.get("mcp_per_minute")) or 120
    keys = ("agents_models", "agents_fallback", "agents_hub_hosts", "agents_mcp_per_minute")
    before = {k: settings_store.get(k) for k in keys}
    after = {"agents_models": models, "agents_fallback": spare, "agents_hub_hosts": hosts,
             "agents_mcp_per_minute": max(1, min(10000, per_minute))}
    settings_store.set_many(after)
    journal.log("net.settings", "settings", journal.changes(before, after), actor=me["username"])
    return _back("/agents/access#models", msg="Сохранено: новые модели уровней действуют для всех агентов сразу")


@router.post("/agents/access/new")
async def access_new(request: Request):
    me = _person(request, admin=True)
    form = await request.form()
    base = next((p for p in access.profiles() if p["code"] == form.get("copy")), None)
    try:
        pid = access.save_profile(None, str(form.get("name") or ""), base["description"] if base else "",
                                  base["rules"] if base else access.EMPTY, by=me["username"], code=str(form.get("code") or ""))
    except access.AccessError as exc:
        return _back("/agents/access", error=str(exc))
    return _back(f"/agents/access?edit={pid}#p{pid}", msg="Профиль создан")


@router.post("/agents/access/{profile_id:int}")
async def access_save(request: Request, profile_id: int):
    me = _person(request, admin=True)
    form = await request.form()
    try:
        if form.get("delete"):
            access.delete_profile(profile_id, by=me["username"])
            return _back("/agents/access", msg="Профиль удалён")
        access.save_profile(profile_id, str(form.get("name") or ""), str(form.get("description") or ""),
                            access.rules_from_form(form), by=me["username"])
    except access.AccessError as exc:
        return _back(f"/agents/access?edit={profile_id}#p{profile_id}", error=str(exc))
    live.poke(None, "access")  # who has the profile is the documents' business: everyone looks, only they change
    return _back(f"/agents/access#p{profile_id}", msg="Профиль сохранён: агенты на связи получат его сразу, "
                                                     "остальные — при следующей синхронизации")


# ============================================================================= pages: SYSAI_Hub
HUB_CHIPS = (("all", "Все"), ("skill", "Навыки"), ("mcp", "MCP-серверы"), ("program", "Программы"), ("review", "На проверке"),
             ("on_demand", "По запросу"), ("draft", "Черновики"), ("retired", "Сняты"))
HUB_EMPTY = {"skill": "Навыков пока нет: загрузите папку с SKILL.md или напишите навык в редакторе.",
             "mcp": "Своих MCP-серверов пока нет: загрузите папку с TOOL.md (kind: mcp).",
             "program": "Программ пока нет: загрузите папку с TOOL.md (kind: program) — скрипт или утилиту для ПК."}


def _hub_workspace(me: dict):
    if me["role"] == "superuser":
        return None, True
    with SessionLocal() as db:
        department = departments.membership(db, db.get(User, me["id"]))
        return (department.id if department else None,
                departments.workspace(department)["mode"] == "plc")


def _hub_can_download(me: dict, name: str, department_id=None):
    if me["role"] == "superuser":
        return True
    assigned, plc = _hub_workspace(me)
    return ((department_id is None or department_id == assigned)
            and (name not in hub_bundles.BUNDLES or plc))


def _hub_page(request: Request, me: dict, panel: str = "", selected: str = "", **ctx):
    assigned, plc = _hub_workspace(me)
    boss = me["role"] == "superuser"
    catalog = None if boss else invoices.hub_catalog_department(me["id"])
    builtins = [hub.builtin()]
    if boss or catalog:
        builtins.append({"name": "supply-catalog", "kind": "mcp", "icon": "plug",
                         "title": "Каталог товаров ОМТС", "description": "Поиск в каталоге отдела из чата агента Снабжение",
                         "department_id": catalog[0] if catalog else None,
                         "department": catalog[1] if catalog else "Выбор отдела", "status": "published",
                         "status_ru": ("встроенный MCP", "blue"), "review": 0, "delivery": "always",
                         "spec": {"tools": ["catalog_status", "catalog_lookup"]},
                         "hub_href": "/hub/integrations/supply-catalog"})
    items = hub.listing()
    queue = hub.review_queue()
    if me["role"] != "superuser":
        def visible(row):
            return (row["department_id"] in (None, assigned)
                    and (plc or row["name"] not in hub_bundles.BUNDLES))
        items = [row for row in items if visible(row)]
        queue = [row for row in queue if visible(row)]
    groups = [{"key": kind, "name": hub.KIND_GROUP[kind], "empty": HUB_EMPTY[kind],
               "items": (builtins if kind == "mcp" else []) + [i for i in items if i["kind"] == kind]}
              for kind in hub.KINDS]
    summary = {"skills": sum(1 for i in items if i["kind"] == "skill"), "mcp": len(builtins) + sum(1 for i in items if i["kind"] == "mcp"),
               "programs": sum(1 for i in items if i["kind"] == "program"), "review": len(queue),
               "on_demand": sum(1 for i in items if i["delivery"] == "on_demand")}
    ctx.setdefault("k", None)
    for key in ("msg", "error", "q", "a", "b"):
        ctx.setdefault(key, "")
    ctx.setdefault("changes", [])
    return _page(request, "net/hub.html", groups=groups, queue=queue, summary=summary, chips=HUB_CHIPS, panel=panel,
                 panel_open=panel in ("item", "upload"), selected=selected, platform_ru=hub.PLATFORM_RU,
                 boss=me["role"] == "superuser", me=me, bundles=hub_bundles.listing() if plc else [], **ctx, **_choices())


@router.get("/hub", response_class=HTMLResponse)
def hub_page(request: Request, q: str = "", upload: str = "", msg: str = "", error: str = ""):
    me = _person(request)
    return _hub_page(request, me, panel="upload" if upload else "", q=q, msg=msg, error=error)


@router.get("/hub/integrations/supply-catalog", response_class=HTMLResponse)
async def hub_supply_catalog(request: Request, query: str = "", department_id: int | None = None):
    me = await run_in_threadpool(_person, request)
    boss = me["role"] == "superuser"
    options = await run_in_threadpool(invoices.hub_catalog_departments, me["id"]) if boss else None
    department = await run_in_threadpool(invoices.hub_catalog_department, me["id"], department_id)
    if not department and (not boss or department_id is not None):
        raise HTTPException(404, "Not found")
    query = query.strip()
    state, candidates, error = "unavailable", None, ""
    try:
        status = None
        if department and department[2] not in getattr(request.app.state, "invoice_legacy_blocked", ()):
            status = await invoices.hub_catalog_call(department[2], "catalog_status")
        if status:
            state = status["status"]
        if len(query) > 300:
            error = "Введите не более 300 символов."
        elif query and state == "ready":
            result = await invoices.hub_catalog_call(department[2], "catalog_lookup", query)
            if result is None:
                error = "Поиск пока недоступен. Попробуйте ещё раз."
            else:
                candidates = result["candidates"]
    except (OSError, ValueError, SQLAlchemyError, httpx.HTTPError):
        state = "unavailable"
    response = await run_in_threadpool(_page, request, "net/hub_supply_catalog.html",
                                       department=department[1] if department else None,
                                       selected_department=department_id, catalog_departments=options,
                                       catalog_state=state, candidates=candidates, query=query[:300], error=error)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@router.get("/hub/plc-library", response_class=HTMLResponse)
def hub_plc_library(request: Request, family: str = "", revision: str = "", variant: str = ""):
    _person(request, admin=True)
    selection = (family, revision, variant)
    styles, detail, state = [], None, "unconfigured"
    if any(selection) and not all(selection):
        state = "incomplete"
    else:
        try:
            result = plc_library.read("family_list")
            if result is not None:
                styles = result["variants"]
                state = "ready" if styles else "empty"
                if all(selection):
                    matches = any(row["family"] == family and str(row["revision"]) == revision
                                  and row["variant"] == variant for row in styles)
                    if matches:
                        detail = plc_library.read("style_detail", family=family, revision=int(revision), variant=variant)
                    else:
                        state = "not_found"
        except (KeyError, TypeError, plc_library.LibraryUnavailable):
            styles, detail, state = [], None, "unavailable"
    response = _page(request, "net/plc_library.html", styles=styles, detail=detail, state=state,
                     detail_url=plc_library.detail_url, selection=selection)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/hub/upload")
async def hub_upload(request: Request, file: UploadFile = File(...), changelog: str = Form(""), review: str = Form(""),
                     department_id: str = Form("")):
    me = _person(request)
    data = await file.read(hub.MAX_TOOL_ZIP + 1)
    try:
        files_ = hub.read_zip(data)
        name, version = hub.submit(files_, user=me, changelog=changelog, review=bool(review), department_id=_int(department_id))
    except hub.HubError as exc:
        return _back("/hub?upload=1", error=str(exc))
    return _back(f"/hub/{name}?v={version}", msg=f"Загружена версия {version}")


def _new_kind(kind: str) -> str:
    return kind if kind in ("mcp", "program") else "skill"


@router.get("/hub/new", response_class=HTMLResponse)
def hub_new_page(request: Request, kind: str = "", error: str = ""):
    _person(request)
    kind = _new_kind(kind)
    text = hub.template() if kind == "skill" else hub.tool_template("my-tool" if kind == "mcp" else "my-program", kind)
    return _page(request, "net/skill_edit.html", skill=None, text=text, error=error, base="", kind=kind,
                 doc=hub.SKILL_DOC if kind == "skill" else hub.TOOL_DOC, files=[], **_choices())


@router.post("/hub/new")
def hub_new(request: Request, skill_md: str = Form(...), changelog: str = Form(""), review: str = Form(""),
            department_id: str = Form(""), kind: str = Form("")):
    me = _person(request)
    kind = _new_kind(kind)
    meta, _ = hub.parse_skill_md(skill_md)
    if str(meta.get("kind") or "").strip().lower() in ("mcp", "program"):
        kind = str(meta["kind"]).strip().lower()
    try:
        name, version = hub.submit({hub.SKILL_DOC if kind == "skill" else hub.TOOL_DOC: skill_md}, user=me, changelog=changelog,
                                   review=bool(review), department_id=_int(department_id))
    except hub.HubError as exc:
        return _back("/hub/new" + ("" if kind == "skill" else f"?kind={kind}"), error=str(exc))
    return _back(f"/hub/{name}?v={version}", msg=f"Создана версия {version}")


@router.get("/hub/bundled/{name}.zip")
def hub_bundled_download(request: Request, name: str):
    if not _hub_workspace(_person(request))[1]:
        raise HTTPException(404, "Нет такого пакета")
    try:
        item = hub_bundles.package(name)
    except (OSError, hub.HubError) as exc:
        raise HTTPException(404, "Пакет недоступен") from exc
    if item is None:
        raise HTTPException(404, "Нет такого пакета")
    return Response(item["blob"], media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}-{item["version"]}.zip"',
                             "X-SHA256": item["sha256"], "Cache-Control": "no-store"})


def _bundle_install(name: str, me: dict) -> str:
    done = hub_bundles.install(name, me)
    if done["published"]:
        return f"{name} {done['version']} опубликована: агенты получат её при следующей синхронизации"
    return f"{name} {done['version']} загружена и ждёт публикации ({done['note']})"


@router.post("/hub/bundled/install-all")
def hub_bundled_install_all(request: Request):
    """Every package that brings something new, in one step."""
    me = _person(request)
    if not _hub_workspace(me)[1]:
        raise HTTPException(404, "Нет таких пакетов")
    lines, errors = [], []
    for item in hub_bundles.listing():
        if item["state"] in ("update", "new", "pending"):
            try:
                lines.append(_bundle_install(item["name"], me))
            except (OSError, hub.HubError) as exc:
                errors.append(f"{item['name']}: {exc}")
    if errors:
        return _back("/hub", error="; ".join(errors + lines))
    return _back("/hub", msg="; ".join(lines) or "Все пакеты уже установлены")


@router.post("/hub/bundled/{name}/install")
def hub_bundled_install(request: Request, name: str):
    me = _person(request)
    if not _hub_workspace(me)[1]:
        raise HTTPException(404, "Нет такого пакета")
    try:
        return _back(f"/hub/{name}", msg=_bundle_install(name, me))
    except (OSError, hub.HubError) as exc:
        return _back("/hub", error=str(exc))


@router.get("/hub/{name}/{version}.zip")
def hub_download(request: Request, name: str, version: str):
    me = _person(request)
    with SessionLocal() as db:
        skill = db.query(NetSkill).filter_by(name=name).first()
        department_id = skill.department_id if skill else None
    if not _hub_can_download(me, name, department_id):
        raise HTTPException(404, "Нет такого пакета")
    try:
        blob, sha = hub.blob_of(name, version)
    except hub.HubError as exc:
        raise HTTPException(404, str(exc)) from exc
    return Response(blob, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}-{version}.zip"',
                                                                 "X-SHA256": sha})


@router.get("/hub/{name}", response_class=HTMLResponse)
def hub_skill(request: Request, name: str, v: str = "", a: str = "", b: str = "", msg: str = "", error: str = "", edit: str = ""):
    me = _person(request)
    card = hub.card(name)
    if card is None or not _hub_can_download(me, name, card.get("department_id")):
        raise HTTPException(404, "В хабе этого нет")
    chosen = next((x for x in card["versions"] if x["version"] == v), None) or \
        next((x for x in card["versions"] if x["current"]), None) or (card["versions"][0] if card["versions"] else None)
    changes = []
    if a and b and not card.get("builtin"):
        try:
            changes = hub.diff(name, a, b)
        except hub.HubError as exc:
            error = str(exc)
    approver = False
    if not card.get("builtin"):
        with SessionLocal() as s:
            skill = s.query(NetSkill).filter(NetSkill.name == name).first()
            approver = hub.can_approve(me, skill)
    if edit and chosen:
        others = [f for f in chosen["files"] if f["path"] != card["doc"]]
        return _page(request, "net/skill_edit.html", skill=card, text=chosen["skill_md"], error=error, base=chosen["version"],
                     kind=card["kind"], doc=card["doc"], files=others, **_choices())
    key = f"{name}@{chosen['version']}" if chosen and chosen["status"] == "review" and v else name
    return _hub_page(request, me, panel="item", selected=key, k=card, chosen=chosen, changes=changes, a=a, b=b, msg=msg,
                     error=error, approver=approver)


@router.post("/hub/{name}/edit")
def hub_edit(request: Request, name: str, skill_md: str = Form(...), changelog: str = Form(""), review: str = Form(""),
             base: str = Form("")):
    me = _person(request)
    try:
        files_ = hub.files_of(name, base) if base else {}
        card = hub.card(name)
        doc = hub.TOOL_DOC if hub.TOOL_DOC in files_ or (card and card["kind"] != "skill") else hub.SKILL_DOC
        files_[doc] = skill_md.encode("utf-8")
        new_name, version = hub.submit(files_, user=me, changelog=changelog, review=bool(review))
    except hub.HubError as exc:
        return _back(f"/hub/{name}?edit=1&v={base}", error=str(exc))
    return _back(f"/hub/{new_name}?v={version}", msg=f"Создана версия {version}")


@router.post("/hub/{name}/settings")
async def hub_settings(request: Request, name: str):
    me = _person(request)
    form = await request.form()
    audience = {"all": True} if form.get("audience") != "departments" else \
        {"departments": [i for i in (_int(x) for x in form.getlist("audience_departments")) if i]}
    try:
        hub.configure(name, me, _int(form.get("department_id")), _int(form.get("owner_user_id")), audience,
                      delivery=form.get("delivery") or None)
    except hub.HubError as exc:
        return _back(f"/hub/{name}", error=str(exc))
    return _back(f"/hub/{name}", msg="Настройки сохранены")


@router.post("/hub/{name}/{action}")
def hub_skill_action(request: Request, name: str, action: str):
    me = _person(request)
    try:
        if action == "retire":
            hub.retire(name, me)
            return _back(f"/hub/{name}", msg="Снято с хаба: агенты уберут это при следующей синхронизации")
        if action == "restore":
            hub.retire(name, me, back=True)
            return _back(f"/hub/{name}", msg="Возвращено в хаб")
    except hub.HubError as exc:
        return _back(f"/hub/{name}", error=str(exc))
    raise HTTPException(404, "Нет такого действия")


@router.post("/hub/{name}/{version}/{action}")
def hub_version_action(request: Request, name: str, version: str, action: str, note: str = Form("")):
    me = _person(request)
    try:
        if action == "review":
            hub.to_review(name, version, me)
            done = "Версия отправлена на проверку"
        elif action == "publish":
            hub.publish(name, version, me, note)
            told = live.poke(None, "hub")
            done = f"Версия {version} опубликована: {_reach(told)}"
        elif action == "reject":
            hub.reject(name, version, me, note)
            done = "Версия отклонена"
        elif action == "rollback":
            hub.rollback(name, version, me)
            done = f"Действующая версия — {version}"
        else:
            raise HTTPException(404, "Нет такого действия")
    except hub.HubError as exc:
        return _back(f"/hub/{name}?v={version}", error=str(exc))
    return _back(f"/hub/{name}?v={version}", msg=done)


# ============================================================================= pages: the shared storage
FILE_CHIPS = (("all", "Все"), ("folder", "Папки"), ("doc", "Документы"), ("sheet", "Таблицы"), ("drawing", "Чертежи"),
              ("image", "Изображения"), ("archive", "Архивы"), ("code", "Код"), ("file", "Другое"))


def _files_url(path: str = "", f: str = "", **extra) -> str:
    params = [(k, v) for k, v in (("path", path), ("f", f), *extra.items()) if v]
    return "/files" + ("?" + "&".join(f"{k}={quote(str(v), safe='')}" for k, v in params) if params else "")


def _parent(path: str) -> str:
    return path.rsplit("/", 1)[0] if "/" in path else ""


@router.get("/files", response_class=HTMLResponse)
def files_page(request: Request, path: str = "", f: str = "", q: str = "", trash: str = "", p: str = "", msg: str = "",
               error: str = ""):
    me = _person(request)
    rights = files.for_person(me)
    try:
        found = files.listing(rights, path, q=q, trash=bool(trash))
    except files.FilesError as exc:
        if path or q or trash:
            return _back("/files", error=str(exc))
        raise HTTPException(403, str(exc)) from exc
    item = None
    if f:
        try:
            item = files.info(rights, f)
        except files.FilesError as exc:
            error = error or str(exc)
    folder = None
    if not item and "/" in found["path"] and not q and not trash:
        try:
            folder = files.info(rights, found["path"])
        except files.FilesError:
            folder = None
    groups = []
    if not found["path"] and not q and not trash:
        groups.append({"key": "sections", "name": "Разделы", "items": found["items"]})
    elif trash:
        groups.append({"key": "trash", "name": "В корзине", "items": found["items"]})
    else:
        groups.append({"key": "folders", "name": "Папки", "items": [i for i in found["items"] if i["is_folder"]]})
        groups.append({"key": "files", "name": "Файлы", "items": [i for i in found["items"] if not i["is_folder"]]})
    return _page(request, "net/files.html", found=found, groups=groups, item=item, folder=folder, summary=files.summary(rights),
                 chips=FILE_CHIPS, msg=msg, error=error, boss=me["role"] == "superuser", rights=rights,
                 panel_open=bool(item) or bool(p), selected=item["path"] if item else "", files_url=_files_url, parent=_parent,
                 max_mb=files.MAX_UPLOAD // files.MB, s3=storage.configured())


@router.get("/pictures", response_class=HTMLResponse)
def pictures_page(request: Request, q: str = "", state: str = "", equipment: str = "", msg: str = "", error: str = ""):
    """Пак картинок оборудования: что в нём есть, какие у механизмов состояния, и поиск по смыслу."""
    me = _person(request)
    rights = files.for_person(me)
    found = None
    if q:
        try:
            found = pictures.find(rights, q, state=state, limit=24)
        except pictures.PicturesError as exc:
            error = error or str(exc)
    try:
        over = pictures.overview(rights, equipment=equipment)
    except (pictures.PicturesError, files.FilesError) as exc:
        over = {"folder": pictures.pack(rights), "pictures": 0, "sets": 0, "kinds": [], "updated": ""}
        error = error or str(exc)
    return _page(request, "net/pictures.html", over=over, found=found, q=q, state=state, equipment=equipment,
                 pack=pictures.pack(rights), msg=msg, error=error, boss=me["role"] == "superuser")


@router.post("/pictures/index")
def pictures_index(request: Request):
    """Пересобрать индекс пака: при первом подключении он строится сам, это — по требованию."""
    me = _person(request)
    rights = files.for_person(me)
    try:
        got = pictures.build(rights)
    except (pictures.PicturesError, files.FilesError) as exc:
        return _back("/pictures", error=str(exc))
    st = got["stats"]
    return _back("/pictures", msg=f"Индекс собран: картинок {st['pictures']}, наборов {st['sets']}, "
                                  f"механизмов {st['equipment']}, без механизма {st['unrecognized']}")


async def _spool(stream, limit: int) -> tuple[str, int]:
    """An upload into a temporary file of the server, refusing what is over the limit; (path, size)."""
    import os
    import tempfile
    handle, tmp = tempfile.mkstemp(prefix="sysai-file-", dir=str(config.DATA_DIR))
    size = 0
    try:
        with os.fdopen(handle, "wb") as out:
            async for block in stream:
                size += len(block)
                if size > limit:
                    raise files.FilesError(f"Файл больше {limit // files.MB} МБ")
                out.write(block)
    except BaseException:
        os.unlink(tmp)
        raise
    return tmp, size


async def _chunks(upload: UploadFile):
    while True:
        block = await upload.read(256 * 1024)
        if not block:
            return
        yield block


@router.post("/files/upload")
async def files_upload(request: Request):
    import os
    me = _person(request)
    rights = files.for_person(me)
    form = await request.form()
    folder = str(form.get("folder") or "")
    note = str(form.get("note") or "")
    uploads = [u for u in form.getlist("files") if hasattr(u, "read") and getattr(u, "filename", "")]
    if not uploads:
        return _back(_files_url(folder), error="Выберите файлы")
    as_name = str(form.get("as_name") or "").strip() if len(uploads) == 1 else ""  # a new version of a chosen file
    done, same, last = 0, 0, ""
    for upload in uploads[:200]:
        try:
            tmp, _ = await _spool(_chunks(upload), files.MAX_UPLOAD)
            try:
                result = files.put(rights, f"{folder}/{as_name or upload.filename}", source=tmp, note=note,
                                   mime=upload.content_type or "")
            finally:
                os.unlink(tmp)
        except files.FilesError as exc:
            return _back(_files_url(folder), error=f"{upload.filename}: {exc}" + (f" (до этого загружено: {done})" if done else ""))
        last = result["path"]
        done += 1 if result["changed"] else 0
        same += 0 if result["changed"] else 1
    text = f"Загружено: {done}" + (f", без изменений: {same}" if same else "")
    return _back(_files_url(folder, last if len(uploads) == 1 else ""), msg=text)


@router.post("/files/mkdir")
def files_mkdir(request: Request, folder: str = Form(""), name: str = Form(...), note: str = Form("")):
    me = _person(request)
    try:
        made = files.mkdir(files.for_person(me), f"{folder}/{name}", note)
    except files.FilesError as exc:
        return _back(_files_url(folder), error=str(exc))
    return _back(_files_url(made["path"]), msg=f"Папка «{made['name']}» создана")


@router.post("/files/{action}")
def files_action(request: Request, action: str, path: str = Form(...)):
    me = _person(request)
    rights = files.for_person(me)
    try:
        if action == "delete":
            gone = files.remove(rights, path)
            return _back(_files_url(_parent(gone["path"])), msg="В корзине: вернуть можно из «Корзины»")
        if action == "restore":
            files.restore(rights, path)
            return _back(_files_url(trash="1"), msg="Возвращено")
        if action == "purge":
            files.purge(rights, path)
            return _back(_files_url(trash="1"), msg="Удалено навсегда")
    except files.FilesError as exc:
        return _back(_files_url(_parent(path), trash="1" if action != "delete" else ""), error=str(exc))
    raise HTTPException(404, "Нет такого действия")


def _file_response(found: dict, inline: bool = False):
    where, _, key = found["stored"].partition(":")
    if where == "s3":
        return RedirectResponse(storage.download_url(key, 600, filename="" if inline else found["name"]), 302)
    response = FileResponse(files._disk(key), media_type=found["mime"], filename=found["name"],
                            content_disposition_type="inline" if inline else "attachment")
    response.headers["X-Content-Type-Options"] = "nosniff"  # a stored file is shown as what it is, never as a page
    return response


@router.get("/files/raw")
def files_raw(request: Request, path: str, v: int = 0, inline: str = ""):
    me = _person(request)
    try:
        found = files.blob(files.for_person(me), path, v or None)
    except files.FilesError as exc:
        raise HTTPException(404, str(exc)) from exc
    safe = found["mime"].startswith(("image/", "application/pdf", "text/plain")) and "svg" not in found["mime"]
    return _file_response(found, inline=bool(inline) and safe)


# ============================================================================= API of agents
@router.get("/agents/download/install.ps1")
def download_agent_installer(request: Request):
    """A Windows PowerShell installer tied to this server; the user enters a one-use code on the PC."""
    me = _person(request)
    if me["role"] != "superuser" and not departments.assigned(me["id"]):
        raise HTTPException(404, "Нет доступного агента")
    data = installer.script(_server(request)).encode("utf-8-sig")
    return Response(data, media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="SYSAI-install.ps1"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


def _exe_response(data: bytes, name: str) -> Response:
    return Response(data, media_type="application/vnd.microsoft.portable-executable",
                    headers={"Content-Disposition": f'attachment; filename="{name}"',
                             "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@router.get("/agents/download/SYSAI-Setup.exe")
def download_agent_setup(request: Request, code: str = ""):
    """The one-click installer: a real .exe with this server (and the code, when given) inside."""
    me = _person(request)
    if me["role"] != "superuser" and not departments.assigned(me["id"]):
        raise HTTPException(404, "Нет доступного агента")
    if code and not agents.permits_setup_code(code, me["id"]):
        raise HTTPException(404, "Нет доступного кода подключения")
    return _exe_response(installer.exe(_server(request), code), installer.exe_name())


@router.get("/agents/{agent_id:int}/setup.exe")
def agent_setup(request: Request, agent_id: int, code: str = ""):
    """The same installer for one agent: the file is named after it and carries its one-time code."""
    me = _person(request)
    agent = _own_agent(me, agent_id)
    if code and not agents.permits_setup_code(code, me["id"], agent.id):
        raise HTTPException(404, "Нет доступного кода подключения")
    return _exe_response(installer.exe(_server(request), code), installer.exe_name(agent.name))


@router.get("/agents/api/public-key")
def api_public_key():
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    return access.public_key()


@router.get("/agents/api/install.ps1")
def api_install_script(request: Request):
    """The installer for the employee's PC: «$env:SYSAI_CODE='…'; irm <server>/agents/api/install.ps1 | iex»."""
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    return Response(installer.script(_server(request)), media_type="text/plain; charset=utf-8",
                    headers={"Cache-Control": "no-store"})


@router.get("/agents/api/sync/{filename}")
def api_sync_wheel(filename: str):
    """The synchronizer as a wheel (uv tool install takes it by this address)."""
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    name, blob, sha = installer.wheel()
    if filename != name:
        return _api_error(404, f"Нет такой сборки синхронизатора: сейчас {name}", "not_found")
    return Response(blob, media_type="application/zip", headers={"X-SHA256": sha, "Cache-Control": "no-store",
                                                                 "Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/agents/api/desktop/{filename}")
def api_desktop_app(filename: str):
    """The window «Агент SYSAI» (the app without Electron: the synchronizer downloads Electron itself and checks
    both by the sha256 in the signed document)."""
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    name, blob, sha = desktop.build()
    if filename != name:
        return _api_error(404, f"Нет такой сборки окна агента: сейчас {name}", "not_found")
    return Response(blob, media_type="application/zip", headers={"X-SHA256": sha, "Cache-Control": "no-store",
                                                                 "Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/agents/api/desktop/electron/{filename}")
def api_desktop_electron(filename: str):
    """Electron for the window, from SYSAI's checked copy (computers that reach SYSAI but not the internet); while
    SYSAI is still downloading it — 503, the computer takes it from the release addresses in the document."""
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    if filename != desktop.ELECTRON["file"]:
        return _api_error(404, f"Нет такой сборки Electron: сейчас {desktop.ELECTRON['file']}", "not_found")
    path = desktop.electron_path()
    if path is None:
        desktop.prefetch()
        return _api_error(503, "SYSAI ещё скачивает Electron для окна агента", "not_ready", {"Retry-After": "600"})
    return FileResponse(path, media_type="application/zip", filename=filename,
                        headers={"X-SHA256": desktop.ELECTRON["sha256"], "Cache-Control": "no-store"})


@router.post("/agents/api/connect")
async def api_connect(request: Request):
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    try:
        data = await request.json()
    except ValueError:
        return _api_error(400, "Нужен JSON: {\"code\": \"ABCD-EFGH\", \"host\": \"…\"}", "invalid_request")
    if not isinstance(data, dict):
        return _api_error(400, "Нужен JSON-объект", "invalid_request")
    try:
        agent, token = await _in_thread(agents.exchange, str(data.get("code") or ""), str(data.get("host") or ""),
                                        str(data.get("harness") or ""), data.get("versions"), _ip(request))
    except agents.AgentError as exc:
        return _api_error(400, str(exc), "bad_code")
    server = _server(request)
    return {"agent": agent.name, "token": token, "server": server, "config": f"{server}/agents/api/config",
            "mcp": f"{server}/mcp", "gateway": f"{server}/v1", "public_key": access.public_key()}


@router.websocket("/agents/api/live")
async def api_live(ws: WebSocket):
    """The live channel (app/net/live.py): «посмотри заново» at once instead of at the next pulse."""
    def who(headers, ip):
        if not enabled():
            return None
        ctx = agents.authenticate(agents.bearer(headers), ip)
        return ctx.agent_id if ctx else None
    await live.serve(ws, who)


@router.get("/agents/api/config")
def api_config(request: Request):
    ctx, problem = _agent_ctx(request)
    if problem:
        return problem
    return access.signed_document(ctx.agent_id, _server(request))


@router.post("/agents/api/heartbeat")
async def api_heartbeat(request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)  # the base is not asked inside the event loop
    if problem:
        return problem
    try:
        data = await request.json()
    except ValueError:
        data = {}
    return await _in_thread(agents.heartbeat, ctx, data)


@router.get("/agents/api/hub/manifest")
def api_manifest(request: Request):
    ctx, problem = _agent_ctx(request)
    if problem:
        return problem
    return hub.manifest(ctx)


@router.get("/agents/api/hub/{part}/{name}/{version}.zip")
def api_skill_zip(request: Request, part: str, name: str, version: str):
    """The archive of a skill (skills/…) or a tool (tools/…) the agent may have."""
    ctx, problem = _agent_ctx(request)
    if problem:
        return problem
    if part not in ("skills", "tools"):
        return _api_error(404, "Not Found", "not_found")
    found = hub.agent_blob(ctx, name, version)
    if found is None:
        return _api_error(404, "Этого нет среди доступного агенту в хабе", "not_found")
    blob, sha = found
    return Response(blob, media_type="application/zip", headers={"X-SHA256": sha,
                                                                 "Content-Disposition": f'attachment; filename="{name}-{version}.zip"'})


@router.get("/agents/api/employee-photo")
def api_employee_photo(request: Request):
    """The window has no panel login. Only the employee linked to this agent, never a caller-supplied id."""
    ctx, error = _agent_ctx(request)
    if error is not None:
        return error
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    with SessionLocal() as s:
        employee = s.get(Employee, ctx.employee_id) if ctx.employee_id else None
        if not employee or not employee.active or not employee.photo_key:
            return Response(status_code=204, headers=headers)
        key = employee.photo_key
        headers["ETag"] = f'"{avatars.photo_version(key)}"'
    if request.headers.get("if-none-match") == headers["ETag"]:
        return Response(status_code=304, headers=headers)
    try:
        data = storage.get_bytes(key, limit=avatars.MAX_BYTES + 1)
        kind = avatars.check(data)
    except (storage.StorageError, avatars.AvatarError):
        return Response(status_code=503, headers=headers)
    return Response(data, media_type=avatars.KINDS[kind][0], headers=headers)


@router.post("/agents/api/a2a/{action}")
async def api_a2a(request: Request, action: str):
    """The window of the agent and the team: poll (its state in, the team's orders out), join / decline an invitation,
    recall (its person wrote — it goes back), seen (orders handed to the session), doing (a line of the log)."""
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        return problem
    try:
        data = await request.json()
    except ValueError:
        data = {}
    data = data if isinstance(data, dict) else {}
    calls = {
        "poll": lambda: a2a.poll(ctx, data),
        "join": lambda: a2a.join(ctx, int(data.get("member_id") or 0)),
        "decline": lambda: a2a.decline(ctx, int(data.get("member_id") or 0), str(data.get("why") or "")),
        "recall": lambda: a2a.depart(ctx, str(data.get("why") or "владелец написал агенту")[:300], "recalled",
                                     int(data["member_id"]) if str(data.get("member_id") or "").isdigit() else None),
        "seen": lambda: a2a.seen(ctx, data),
        "doing": lambda: a2a.doing(ctx, str(data.get("line") or "")),
    }
    if action not in calls:
        return _api_error(404, "Нет такого действия команды", "not_found")
    try:
        got = await _in_thread(calls[action])
    except a2a.A2AError as exc:
        return _api_error(409, str(exc), "a2a")
    except (TypeError, ValueError) as exc:
        return _api_error(400, f"Неверные данные: {exc}", "bad_request")
    return JSONResponse(json.loads(json.dumps(got, default=str)), headers={"Cache-Control": "no-store"})


@router.post("/agents/api/hub/proposals")
async def api_propose(request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        return problem
    try:
        if (request.headers.get("content-type") or "").startswith("multipart/"):
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                return _api_error(400, "Нужен архив навыка или инструмента (zip) в поле file", "invalid_request")
            files = hub.read_zip(await upload.read(hub.MAX_TOOL_ZIP + 1))
            changelog, why = str(form.get("changelog") or ""), str(form.get("why") or "")
        else:
            data = await request.json()
            if not isinstance(data, dict):
                raise ValueError("not an object")
            doc, text = ("TOOL.md", data.get("tool_md")) if str(data.get("tool_md") or "").strip() else \
                ("SKILL.md", data.get("skill_md"))
            if not str(text or "").strip():
                return _api_error(400, "Нужен JSON с skill_md (навык) или tool_md (инструмент), files, changelog, why",
                                  "invalid_request")
            files = {**{str(p): str(v) for p, v in (data.get("files") or {}).items()}, doc: str(text)}
            changelog, why = str(data.get("changelog") or ""), str(data.get("why") or "")
        name, version = await _in_thread(hub.propose, ctx, files, changelog, why)
    except hub.HubError as exc:
        return _api_error(400, str(exc), "rejected")
    except (ValueError, AttributeError):
        return _api_error(400, "Нужен JSON или multipart с zip", "invalid_request")
    card = await _in_thread(hub.card, name)
    return {"skill": name, "kind": (card or {}).get("kind", "skill"), "version": version, "status": "review"}


# ----------------------------------------------------------------------------- the storage, for the synchronizer
def _agent_files(request: Request):
    ctx, problem = _agent_ctx(request)
    if problem:
        return None, problem
    rights = files.for_agent(ctx)
    if rights.nothing:
        return None, _api_error(403, "Хранилище агенту не открыто: разделы открывают в «Доступах» (раздел «Хранилище»)",
                                "forbidden")
    return rights, None


@router.get("/agents/api/files")
def api_files(request: Request, path: str = "", q: str = "", trash: str = ""):
    rights, problem = _agent_files(request)
    if problem:
        return problem
    try:
        found = files.listing(rights, path, q=q, trash=bool(trash))
    except files.FilesError as exc:
        return _api_error(404, str(exc), "not_found")
    keep = ("path", "name", "kind", "is_folder", "size", "version", "sha256", "mime", "note", "updated_at", "updated_by",
            "by_agent", "can_write", "files")
    return {"path": found["path"], "can_write": found["can_write"],
            "items": [{k: i[k] for k in keep if k in i} for i in found["items"]]}


@router.get("/agents/api/files/raw")
def api_file_raw(request: Request, path: str, v: int = 0):
    rights, problem = _agent_files(request)
    if problem:
        return problem
    try:
        found = files.blob(rights, path, v or None)
    except files.FilesError as exc:
        return _api_error(404, str(exc), "not_found")
    response = _file_response(found)
    response.headers["X-SHA256"] = found["sha256"]
    response.headers["X-Version"] = str(found["version"])
    return response


@router.put("/agents/api/files/raw")
async def api_file_put(request: Request, path: str, note: str = ""):
    import os
    rights, problem = await _in_thread(_agent_files, request)
    if problem:
        return problem
    declared = _int(request.headers.get("content-length"))
    if declared and declared > files.MAX_UPLOAD:
        return _api_error(413, f"Файл больше {files.MAX_UPLOAD // files.MB} МБ", "too_large")
    try:
        tmp, _ = await _spool(request.stream(), files.MAX_UPLOAD)
        try:
            result = await _in_thread(functools.partial(files.put, rights, path, source=tmp, note=note,
                                                        mime=request.headers.get("content-type", "").split(";")[0]))
        finally:
            os.unlink(tmp)
    except files.FilesError as exc:
        return _api_error(400, str(exc), "rejected")
    return {"path": result["path"], "version": result["version"], "size": result["size"], "sha256": result["sha256"],
            "changed": result["changed"]}


# ============================================================================= MCP
@router.post("/mcp")
async def mcp_post(request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        return problem
    raw = await request.body()
    if len(raw) > mcp.MAX_BODY:
        return _api_error(413, "Слишком большой запрос", "too_large")
    try:
        payload = json.loads(raw or b"null")
    except ValueError:
        return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, 400)
    answer = await _in_thread(mcp.handle, ctx, payload)
    if answer is None:
        return Response(status_code=202)
    return JSONResponse(answer)


@router.get("/mcp")
def mcp_get():
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
def mcp_delete():
    if not enabled():
        return _api_error(404, "Not Found", "not_found")
    return Response(status_code=405, headers={"Allow": "POST"})


# ============================================================================= the gateway
@router.get("/v1/models")
def v1_models(request: Request):
    ctx, problem = _agent_ctx(request)
    if problem:
        return problem
    return gateway.models_list(ctx)


@router.post("/v1/chat/completions")
async def v1_chat(request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        if problem.status_code == 401:  # a dead token of a known agent: seen in its trace and in «Отказы и сбои»
            who = await _in_thread(agents.refused, agents.bearer(request.headers))
            if who:
                await _in_thread(gateway.record_refused_token, *who)
        return problem
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(gateway.GatewayError(400, "invalid_request", "Нужен JSON").body(), 400)
    project = request.headers.get("x-sysai-project") or ""
    skill = request.headers.get("x-sysai-skill") or ""
    task = ctx.extra.get("task") or ""
    try:
        if isinstance(body, dict) and body.get("stream"):
            chunks = await _in_thread(gateway.stream, ctx, body, project, skill, task)
            return StreamingResponse(_relay(chunks), media_type="text/event-stream",
                                     headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
        return JSONResponse(await _in_thread(gateway.complete, ctx, body, project, skill, task))
    except gateway.GatewayError as exc:
        return JSONResponse(exc.body(), exc.status)


@router.post("/v1/embeddings")
async def v1_embeddings(request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        return problem
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse(gateway.GatewayError(400, "invalid_request", "Нужен JSON").body(), 400)
    try:
        return JSONResponse(await _in_thread(gateway.embed, ctx, body, request.headers.get("x-sysai-project") or ""))
    except gateway.GatewayError as exc:
        return JSONResponse(exc.body(), exc.status)


# ============================================================================= the shared memory (Hindsight)
@router.api_route("/v1/memory/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def v1_memory(path: str, request: Request):
    ctx, problem = await _in_thread(_agent_ctx, request)
    if problem:
        return problem
    body = await request.body()
    parsed = None
    if body and "json" in (request.headers.get("content-type") or ""):
        try:
            parsed = json.loads(body)
        except ValueError:
            return _api_error(400, "Нужен JSON", "invalid_request")
    try:
        status, headers, content = await _in_thread(memory.forward, ctx.agent_id, request.method, path,
                                                    request.url.query.encode(), body,
                                                    request.headers.get("content-type") or "", parsed)
    except memory.MemoryRefused as exc:
        return _api_error(exc.status, exc.message, "memory")
    return Response(content, status, headers=headers)
