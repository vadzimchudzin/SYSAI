"""The MCP server «sysai» (ОПО-4.x): Streamable HTTP, JSON-RPC 2.0 over POST /mcp, sign-in by the agent's token.

A light implementation without the SDK: initialize, notifications (202), ping, tools/list, tools/call. Every tool
checks the agent's access (the same signed rules the computer applies) and the rights of its person; answers are
short (summaries, pages), every call goes to the journal, calls are limited per minute."""
import collections
import datetime as dt
import html
import json
import threading
import time
from urllib.parse import quote

from sqlalchemy.exc import IntegrityError

from .. import settings_store, telegram, userbot
from ..db import Department, Employee, EmployeeDepartment, SessionLocal, Setting, now
from . import a2a, access, files, hub, journal, trace
from .agents import AgentCtx

PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "sysai", "title": "SYSAI", "version": "0.1.0"}
MAX_BODY = 1024 * 1024
NOTIFY_PER_HOUR = 20
HELD_KEY = "agents_notify_held"  # messages of agents waiting for the end of the quiet time (one settings row)
HELD_MAX = 300
INSTRUCTIONS = ("SYSAI — сервер компании. Здесь: кто ты и что тебе можно (whoami), отделы и люди; хаб SYSAI_Hub — навыки, "
                "MCP-серверы и программы всей сети: hub_search ищет, hub_get читает, hub_take берёт нужное «по запросу» "
                "(синхронизатор поставит его на ПК), hub_drop отдаёт обратно, hub_propose — своё на проверку владельцу; "
                "команда отдела — a2a_ask_help, a2a_assign, a2a_status, a2a_report, a2a_note, a2a_close (агенты отдела работают вместе); "
                "общее хранилище файлов людей и агентов — files_list, files_find, files_read, files_write (только "
                "открытые тебе разделы); сообщение своему человеку в Telegram (notify_me) и журнал (log_event). "
                "Подтверждений не бывает: что не разрешено в доступах, то запрещено.")

_calls = collections.defaultdict(collections.deque)
_notes = collections.defaultdict(collections.deque)
_lock = threading.Lock()


class ToolError(Exception):
    pass


def _rate_ok(store, key, limit: int, window: float) -> bool:
    stamp = time.time()
    with _lock:
        q = store[key]
        while q and q[0] < stamp - window:
            q.popleft()
        if len(q) >= limit:
            return False
        q.append(stamp)
        return True


def rate_limit() -> int:
    try:
        return max(1, int(settings_store.get("agents_mcp_per_minute") or 120))
    except (TypeError, ValueError):
        return 120


# ----------------------------------------------------------------------------- tools
def _whoami(ctx: AgentCtx, rules: dict, args: dict) -> dict:
    doc = access.document(ctx.agent_id)
    return {"agent": ctx.name, "user": ctx.username, "role": ctx.role, "department": doc["doc"]["department"],
            "profile": doc["profile"]["name"], "access_rev": doc["rev"],
            "tools": [t["name"] for t in tools_list(rules, ctx)],
            "models": [f"sysai/{t}" for t in rules["models"]["tiers"]],
            "budget_day_usd": rules["models"]["budget_day_usd"], "rules": rules}


def _departments(ctx, rules, args):
    with SessionLocal() as s:
        rows = s.query(Department).filter(Department.active.is_(True)).order_by(Department.name).all()
        return {"departments": [{"id": d.id, "name": d.name, "description": (d.description or "")[:300]} for d in rows]}


def _people(ctx, rules, args):
    if not rules["data"]["people"]:
        raise ToolError("Доступы агента не разрешают справочник людей")
    query = str(args.get("query") or "").strip().lower()
    dept = str(args.get("department") or "").strip().lower()
    limit = max(1, min(50, int(args.get("limit") or 20)))
    with SessionLocal() as s:
        names = {d.id: d.name for d in s.query(Department).all()}
        member = collections.defaultdict(list)
        for m in s.query(EmployeeDepartment).all():
            if m.department_id in names:
                member[m.employee_id].append(names[m.department_id])
        out = []
        for e in s.query(Employee).filter(Employee.active.is_(True)).order_by(Employee.name).all():
            depts = member.get(e.id) or ([e.department] if e.department else [])
            hay = f"{e.name} {e.aliases} {e.position} {' '.join(depts)} {e.competencies if ctx.superuser else ''}".lower()
            if query and query not in hay:
                continue
            if dept and not any(dept in d.lower() for d in depts):
                continue
            item = {"name": e.name, "position": e.position, "departments": depts}
            if ctx.superuser:  # the person sees the whole card in SYSAI, so may his agent
                item.update(competencies=(e.competencies or "")[:300], responsibilities=(e.responsibilities or "")[:300])
            out.append(item)
            if len(out) >= limit:
                break
        return {"people": out, "shown": len(out)}


def _brief(item: dict) -> dict:
    out = {"name": item["name"], "kind": item["kind"], "title": item["title"], "description": item["description"][:300],
           "version": item["version"], "department": item["department"], "delivery": item["delivery"],
           "with_agent": item["with_agent"]}
    if item["kind"] != "skill":
        spec = item.get("spec") or {}
        out.update(platform=spec.get("platform", "any"), tools=(spec.get("tools") or [])[:30], remote=bool(spec.get("url")))
    return out


def _hub_search(ctx, rules, args):
    query = str(args.get("query") or "").strip().lower()
    dept = str(args.get("department") or "").strip().lower()
    kind = str(args.get("kind") or "").strip().lower()
    limit = max(1, min(20, int(args.get("limit") or 10)))
    found = []
    for k in hub.catalog(ctx, rules):
        if kind and k["kind"] != kind:
            continue
        spec = k.get("spec") or {}
        if query and query not in f"{k['name']} {k['title']} {k['description']} {' '.join(spec.get('tools') or [])}".lower():
            continue
        if dept and dept not in (k["department"] or "").lower():
            continue
        found.append(_brief(k))
    return {"skills": [k for k in found if k["kind"] == "skill"][:limit],
            "tools": [k for k in found if k["kind"] != "skill"][:limit], "total": len(found),
            "hint": "with_agent=false — «по запросу»: hub_get покажет, hub_take возьмёт для задачи"}


def _hub_get(ctx, rules, args):
    name = str(args.get("name") or "").strip()
    if name in hub.RESERVED:
        allowed = [t for t in TOOLS if access.tool_allowed(rules, "sysai", t)]
        return {"name": name, "kind": "mcp", "builtin": True, "version": SERVER_INFO["version"], "with_agent": True,
                "description": hub.builtin()["description"], "tools": allowed}
    item = next((k for k in hub.catalog(ctx, rules) if k["name"] == name), None)
    if item is None:
        raise ToolError("Этого нет среди доступного агенту в хабе")
    files_ = hub.files_of(name, item["version"])
    doc = hub.SKILL_DOC if item["kind"] == "skill" else hub.TOOL_DOC
    text = (files_.get(doc) or b"").decode("utf-8", errors="replace")
    part = "skills" if item["kind"] == "skill" else "tools"
    out = {"name": name, "kind": item["kind"], "version": item["version"], "sha256": item["sha256"],
           "delivery": item["delivery"], "with_agent": item["with_agent"], "doc": doc,
           ("skill_md" if item["kind"] == "skill" else "tool_md"): text[:20000], "truncated": len(text) > 20000,
           "files": [{"path": p, "size": len(v)} for p, v in sorted(files_.items())][:300],
           "download": f"/agents/api/hub/{part}/{name}/{item['version']}.zip"}
    if item["kind"] != "skill":
        out["spec"] = item.get("spec") or {}
    return out


def _hub_take(ctx, rules, args):
    try:
        return hub.take(ctx, str(args.get("name") or "").strip(), str(args.get("why") or ""))
    except hub.HubError as exc:
        raise ToolError(str(exc)) from exc


def _hub_drop(ctx, rules, args):
    return hub.drop(ctx, str(args.get("name") or "").strip())


def _hub_propose(ctx, rules, args):
    skill_md, tool_md = str(args.get("skill_md") or ""), str(args.get("tool_md") or "")
    if bool(skill_md.strip()) == bool(tool_md.strip()):
        raise ToolError("Нужен текст SKILL.md (навык) или TOOL.md (MCP-сервер, программа) — одно из двух")
    doc = hub.SKILL_DOC if skill_md.strip() else hub.TOOL_DOC
    files_ = {doc: skill_md or tool_md}
    extra = args.get("files") or {}
    if not isinstance(extra, dict):
        raise ToolError("files: объект {путь: текст}")
    files_.update({str(p): str(v) for p, v in extra.items() if str(p) not in (hub.SKILL_DOC, hub.TOOL_DOC)})
    try:
        name, version = hub.propose(ctx, files_, str(args.get("changelog") or ""), str(args.get("why") or ""))
    except hub.HubError as exc:
        raise ToolError(str(exc)) from exc
    card = hub.card(name)
    checks = next((v["checks"] for v in card["versions"] if v["version"] == version), {})
    return {"skill": name, "kind": card["kind"], "version": version, "status": "review",
            "message": "Предложение отправлено владельцу в SYSAI_Hub", "checks": checks}


# ----------------------------------------------------------------------------- the shared storage
def _rights(ctx, rules) -> files.Rights:
    rights = files.for_agent(ctx, rules)
    if rights.nothing:
        raise ToolError("Хранилище агенту не открыто: разделы открывают в SYSAI → «Доступы» (раздел «Хранилище»)")
    return rights


def _file_brief(item: dict) -> dict:
    out = {"path": item["path"], "name": item["name"], "type": item["kind"], "folder": item["is_folder"]}
    if item["kind"] == "section":
        out.update(files=item.get("files", 0), size=item["size"], can_write=item["can_write"])
    elif not item["is_folder"]:
        out.update(size=item["size"], version=item["version"], updated_at=item["updated_at"], updated_by=item["updated_by"])
    if item.get("note"):
        out["note"] = item["note"][:200]
    return out


def _files_list(ctx, rules, args):
    rights = _rights(ctx, rules)
    try:
        found = files.listing(rights, str(args.get("path") or ""), trash=bool(args.get("trash")), limit=200)
    except files.FilesError as exc:
        raise ToolError(str(exc)) from exc
    return {"path": found["path"], "can_write": found["can_write"], "items": [_file_brief(i) for i in found["items"]],
            "shown": len(found["items"])}


def _files_find(ctx, rules, args):
    rights = _rights(ctx, rules)
    query = str(args.get("query") or "").strip()
    if not query:
        raise ToolError("Нужен query: часть имени, пути или описания")
    limit = max(1, min(100, int(args.get("limit") or 30)))
    try:
        found = files.listing(rights, str(args.get("path") or ""), q=query, limit=limit)
    except files.FilesError as exc:
        raise ToolError(str(exc)) from exc
    return {"items": [_file_brief(i) for i in found["items"]], "shown": len(found["items"])}


def _files_read(ctx, rules, args):
    rights = _rights(ctx, rules)
    version = int(args.get("version") or 0) or None
    try:
        out = files.read_text(rights, str(args.get("path") or ""), version)
    except files.FilesError as exc:
        raise ToolError(str(exc)) from exc
    out["download"] = f"/agents/api/files/raw?path={quote(out['path'])}&v={out['version']}"
    return out


def _files_write(ctx, rules, args):
    rights = _rights(ctx, rules)
    try:
        item = files.put_inline(rights, str(args.get("path") or ""), args.get("text"), args.get("base64"),
                                str(args.get("note") or ""))
    except files.FilesError as exc:
        raise ToolError(str(exc)) from exc
    return {"path": item["path"], "version": item["version"], "size": item["size"], "changed": item["changed"],
            "message": "Сохранено: новая версия" if item["changed"] else "Содержимое то же — версия не менялась"}


def _notify_me(ctx, rules, args):
    text = str(args.get("text") or "").strip()
    if not text:
        raise ToolError("Нужен текст сообщения")
    if not ctx.employee_id:
        raise ToolError("У агента не указан сотрудник: некому писать (страница «Агенты»)")
    with SessionLocal() as s:
        person = s.get(Employee, ctx.employee_id)
        chat = (person.telegram_chat_id or "").strip() if person else ""
    if not chat:
        raise ToolError("У сотрудника не указан Telegram")
    if not _rate_ok(_notes, ctx.agent_id, NOTIFY_PER_HOUR, 3600):
        raise ToolError(f"Не больше {NOTIFY_PER_HOUR} сообщений в час")
    message = f"🤖 {ctx.name}: {text[:3500]}"
    item = {"agent_id": ctx.agent_id, "agent": ctx.name, "chat": chat, "text": message}
    until = userbot.quiet_until() if userbot.ai_mode() else None  # the AI employee keeps the quiet hours
    why = "Тихие часы"
    try:
        if until is None:
            _deliver(chat, message)
            return {"sent": True}
    except userbot.QuietHours as exc:  # the quiet time or the hourly limit of the person: it waits
        until = now() + dt.timedelta(seconds=max(60, int(exc.retry_after or 60)))
        why = "Лимит сообщений человеку в час" if isinstance(exc, userbot.Busy) else why
    except Exception as exc:  # noqa: BLE001  the agent gets the reason instead of a crash
        raise ToolError(f"Сообщение не отправлено: {exc}") from exc
    _hold({**item, "due": until.isoformat(timespec="seconds")})
    return {"sent": False, "held_until": until.isoformat(timespec="minutes"),
            "message": f"{why}: сообщение отложено и уйдёт само в {userbot.local_time(until)}"}


def _deliver(chat: str, message: str) -> None:
    """From the AI employee's account the text goes as it is; the bot speaks Telegram HTML, so the text is escaped."""
    if userbot.ai_mode():
        userbot.send_message(chat, message)
    else:
        telegram.send_message(chat, html.escape(message, quote=False))


def _hold(item: dict) -> None:
    for _ in range(3):
        with SessionLocal() as s:
            row = s.get(Setting, HELD_KEY, with_for_update=True)
            held = (json.loads(row.value) if row else []) + [item]
            value = json.dumps(held[-HELD_MAX:], ensure_ascii=False)
            if row is not None:
                row.value = value
            else:
                s.add(Setting(key=HELD_KEY, value=value))
            try:
                s.commit()
                return
            except IntegrityError:  # another process made the row first: once more
                s.rollback()


def _due(item: dict) -> dt.datetime:
    try:
        when = dt.datetime.fromisoformat(str(item.get("due")))
    except ValueError:
        return now()
    return when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)


def held() -> list:
    with SessionLocal() as s:
        row = s.get(Setting, HELD_KEY)
        return json.loads(row.value) if row else []


def send_held() -> int:
    """The background loop: what agents wrote in the quiet time goes out when it is over. A message is taken out of
    the queue before it is sent (never twice); one that has to wait again goes back with its new time."""
    stamp = now()
    with SessionLocal() as s:
        row = s.get(Setting, HELD_KEY, with_for_update=True)
        queue = json.loads(row.value) if row else []
        due = [h for h in queue if _due(h) <= stamp]
        if not due:
            return 0
        row.value = json.dumps([h for h in queue if _due(h) > stamp], ensure_ascii=False)
        s.commit()
    sent = 0
    for item in due:
        try:
            _deliver(item["chat"], item["text"])
            sent += 1
        except userbot.QuietHours as exc:
            _hold({**item, "due": (now() + dt.timedelta(seconds=max(60, int(exc.retry_after or 60)))).isoformat(
                timespec="seconds")})
        except Exception as exc:  # noqa: BLE001  the journal tells what was lost
            journal.log("mcp.notify_me", item.get("agent") or "", {"ok": False, "held": True, "error": str(exc)[:300]},
                        actor=item.get("agent") or "", actor_kind="agent")
    return sent


def _log_event(ctx, rules, args):
    action = str(args.get("action") or "").strip()[:50]
    if not action:
        raise ToolError("Нужно действие (action)")
    details = args.get("details") if isinstance(args.get("details"), dict) else {"text": str(args.get("details") or "")[:2000]}
    if ctx.extra.get("task") and "task" not in details:  # the event goes into the run of its task (the trace)
        details = {**details, "task": ctx.extra["task"]}
    journal.log("agent:" + action, str(args.get("target") or "")[:160], details, actor=ctx.name, actor_kind="agent",
                agent_id=ctx.agent_id)
    if action == "skill_used" and details.get("skill"):
        ok = details.get("ok")
        hub.record_use(ctx, details["skill"], str(details.get("version") or ""), int(details.get("tokens") or 0),
                       ok if isinstance(ok, bool) else None)
    return {"logged": True}


# ----------------------------------------------------------------------------- A2A: the team of the department
def _team(fn):
    def run(ctx, rules, args):
        try:
            return fn(ctx, args)
        except a2a.A2AError as exc:
            raise ToolError(str(exc))
    return run


_a2a_ask = _team(lambda ctx, a: a2a.ask_help(ctx, a.get("title"), a.get("goal") or "", a.get("skills") or [],
                                              a.get("count") or 2, bool(a.get("anywhere"))))
_a2a_assign = _team(lambda ctx, a: a2a.assign(ctx, a.get("to"), a.get("title"), a.get("details") or ""))
_a2a_status = _team(lambda ctx, a: a2a.status(ctx, bool(a.get("ask"))))
_a2a_report = _team(lambda ctx, a: a2a.report(ctx, a.get("task_id"), a.get("state") or "work", a.get("text") or "",
                                               a.get("swarm")))
_a2a_note = _team(lambda ctx, a: a2a.note(ctx, a.get("text")))
_a2a_leave = _team(lambda ctx, a: a2a.depart(ctx, str(a.get("why") or "")[:300], "left"))
_a2a_close = _team(lambda ctx, a: a2a.close(ctx, a.get("summary") or ""))


def _schema(props: dict, required=()):
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


_STR = {"type": "string"}
TOOLS = {
    "whoami": ("Кто я: агент, человек, отдел, профиль доступа и все его правила, модели и бюджет.", _schema({}), _whoami, True),
    "departments": ("Отделы компании.", _schema({}), _departments, True),
    "people": ("Люди компании: имя, должность, отделы. Поиск по имени, должности, отделу.",
               _schema({"query": _STR, "department": _STR, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
               _people, True),
    "hub_search": ("Поиск в SYSAI_Hub среди доступного агенту: навыки, MCP-серверы, программы всех отделов. "
                   "with_agent=false — «по запросу»: берётся через hub_take.",
                   _schema({"query": _STR, "kind": {"type": "string", "enum": ["skill", "mcp", "program"]},
                            "department": _STR, "limit": {"type": "integer", "minimum": 1, "maximum": 20}}),
                   _hub_search, True),
    "hub_get": ("Навык или инструмент SYSAI_Hub: текст SKILL.md / TOOL.md, как запускать, файлы, ссылка на архив.",
                _schema({"name": _STR}, ["name"]), _hub_get, True),
    "hub_take": ("Взять из хаба навык или инструмент «по запросу» для задачи: синхронизатор поставит его на ПК при "
                 "следующей синхронизации. why — зачем.", _schema({"name": _STR, "why": _STR}, ["name"]), _hub_take, False),
    "hub_drop": ("Отдать взятое «по запросу» обратно: синхронизатор уберёт с ПК.", _schema({"name": _STR}, ["name"]),
                 _hub_drop, False),
    "hub_propose": ("Предложить в SYSAI_Hub новый навык (skill_md) или инструмент (tool_md: MCP-сервер, программа) или их "
                    "улучшение: файлы, что изменилось и зачем. Владелец утверждает — и это получают все агенты.",
                    _schema({"skill_md": _STR, "tool_md": _STR, "files": {"type": "object", "additionalProperties": _STR},
                             "changelog": _STR, "why": _STR}, ["why"]), _hub_propose, False),
    "files_list": ("Общее хранилище: разделы (path пустой), папка или корзина (trash). Только открытые агенту разделы.",
                   _schema({"path": _STR, "trash": {"type": "boolean"}}), _files_list, True),
    "files_find": ("Поиск файлов и папок хранилища по имени, пути и описанию (во всех открытых разделах или в path).",
                   _schema({"query": _STR, "path": _STR, "limit": {"type": "integer", "minimum": 1, "maximum": 100}},
                           ["query"]), _files_find, True),
    "files_read": ("Файл хранилища: что это, версия, и сам текст, если файл текстовый и до 200 КБ; иначе ссылка "
                   "download для скачивания с токеном агента.",
                   _schema({"path": _STR, "version": {"type": "integer", "minimum": 1}}, ["path"]), _files_read, True),
    "files_write": ("Положить файл в хранилище (новая версия, если содержимое изменилось): text — текст или base64 — "
                    "двоичный, до 5 МБ; больше — PUT /agents/api/files/raw. note — что это или что изменилось.",
                    _schema({"path": _STR, "text": _STR, "base64": _STR, "note": _STR}, ["path"]), _files_write, False),
    "notify_me": ("Сообщение своему человеку в Telegram (сообщение, не подтверждение). В тихие часы оно откладывается "
                  "и уходит само (sent=false, held_until).", _schema({"text": _STR}, ["text"]),
                  _notify_me, False),
    "log_event": ("Запись в журнал SYSAI: что сделано и над чем. action=skill_used с details.skill — учёт навыка.",
                  _schema({"action": _STR, "target": _STR, "details": {"type": "object"}}, ["action"]), _log_event, False),
    "a2a_ask_help": ("Команда отдела: позвать свободных агентов на тяжёлую задачу. Ты станешь лидером миссии (или веткой "
                     "своей миссии, если ты уже помощник). Каждый агент сам решает, идти ли; ответ — кто пришёл, кто и "
                     "почему нет. skills — навыки, которые нужны (имена из хаба); anywhere=true — и из других отделов "
                     "(с одобрения суперпользователя).",
                     _schema({"title": _STR, "goal": _STR, "skills": {"type": "array", "items": _STR},
                              "count": {"type": "integer", "minimum": 1, "maximum": 8}, "anywhere": {"type": "boolean"}},
                             ["title"]), _a2a_ask, False),
    "a2a_assign": ("Лидер ветки даёт задачу участнику своей ветки (to — имя агента или человека, «me» — себе). Задача "
                   "приходит в его сессию сама.", _schema({"to": _STR, "title": _STR, "details": _STR}, ["to", "title"]),
                   _a2a_assign, False),
    "a2a_status": ("Миссия: дерево участников, задачи, последние отчёты, общие заметки. ask=true — лидер просит статус у "
                   "всей своей ветки (ответят через a2a_report).", _schema({"ask": {"type": "boolean"}}), _a2a_status, True),
    "a2a_report": ("Отчёт лидеру: ход и итог своей задачи (state: work | done | blocked | todo), text — что сделано, "
                   "что найдено, где файлы. swarm=true — ты включил свой рой для миссии.",
                   _schema({"task_id": {"type": "integer"}, "state": {"type": "string", "enum": ["todo", "work", "done", "blocked"]},
                            "text": _STR, "swarm": {"type": "boolean"}}), _a2a_report, False),
    "a2a_note": ("Общая заметка миссии — видят все участники; уходит и в общую память компании.",
                 _schema({"text": _STR}, ["text"]), _a2a_note, False),
    "a2a_leave": ("Уйти из миссии с причиной (не по силам, нет доступа): твои задачи передадутся другим.",
                  _schema({"why": _STR}, ["why"]), _a2a_leave, False),
    "a2a_close": ("Лидер закрывает миссию итогом: помощники свободны, итог — в общую память.",
                  _schema({"summary": _STR}, ["summary"]), _a2a_close, False),
}


def _siyai(name: str):
    """A tool of Сияй's brain (siyai_openclaw.py): only the SYSAI agent OpenClaw signs in as sees it."""
    def run(ctx, rules, args):
        from .. import siyai_openclaw
        if not siyai_openclaw.is_brain(ctx.agent_id):
            raise ToolError("Инструменты Сияй доступны только агенту, выбранному её мозгом (вкладка Сияй)")
        try:
            return siyai_openclaw.TOOLS[name][3](args)
        except siyai_openclaw.BrainError as exc:
            raise ToolError(str(exc))
    return run


def _siyai_tools() -> dict:
    from .. import siyai_openclaw
    return {name: (desc, _schema(props, required), _siyai(name), read_only)
            for name, (desc, props, required, _fn, read_only) in siyai_openclaw.TOOLS.items()}


def _all_tools(ctx: AgentCtx | None) -> dict:
    from .. import siyai_openclaw
    if ctx is not None and siyai_openclaw.is_brain(ctx.agent_id):
        return {**TOOLS, **_siyai_tools()}
    return TOOLS


def tools_list(rules: dict, ctx: AgentCtx | None = None) -> list:
    """The tools the access allows and that can work for this agent: no «people» without the directory in the rules,
    no files_* without an open section of the storage — a tool that would only answer «нельзя» is not shown."""
    storage = ctx is None or not files.for_agent(ctx, rules).nothing
    out = []
    for name, (description, schema, _fn, read_only) in _all_tools(ctx).items():
        if not name.startswith("siyai_") and not access.tool_allowed(rules, "sysai", name):
            continue
        if (name == "people" and not rules["data"]["people"]) or (name.startswith("files_") and not storage):
            continue
        if name.startswith("a2a_") and not a2a.enabled():
            continue
        out.append({"name": name, "description": description, "inputSchema": schema,
                    "annotations": {"readOnlyHint": read_only}})
    return out


def call_tool(ctx: AgentCtx, name: str, args: dict) -> dict:
    rules = access.rules_for(ctx.agent_id)
    tools = _all_tools(ctx)
    if name not in tools:
        return {"content": [{"type": "text", "text": f"Нет инструмента {name}"}], "isError": True}
    if not name.startswith("siyai_") and not access.tool_allowed(rules, "sysai", name):
        journal.log("mcp.denied", name, {"task": ctx.extra["task"]} if ctx.extra.get("task") else None, actor=ctx.name,
                    actor_kind="agent", agent_id=ctx.agent_id)
        return {"content": [{"type": "text", "text": f"Доступы агента не разрешают инструмент {name}"}], "isError": True}
    started = time.time()
    args = args if isinstance(args, dict) else {}
    try:
        result = tools[name][2](ctx, rules, args)
        error = None
    except ToolError as exc:
        result, error = None, str(exc)
    except (TypeError, ValueError) as exc:
        result, error = None, f"Неверные аргументы: {exc}"
    text = json.dumps(result, ensure_ascii=False, default=_plain) if error is None else error
    if name != "log_event":
        task = ctx.extra.get("task") or ""
        event = journal.log("mcp." + name, "", {"args": {k: (str(v)[:200]) for k, v in args.items()},
                                                "ok": error is None, "ms": int((time.time() - started) * 1000),
                                                **({"error": error} if error else {}), **({"task": task} if task else {})},
                            actor=ctx.name, actor_kind="agent", agent_id=ctx.agent_id)
        if trace.debug_on(ctx.agent_id):  # the debug mode (ОПО-5.7): the whole arguments and the whole answer
            trace.save(ctx.agent_id, "mcp", event, request={"tool": name, "arguments": trace.clip(args)},
                       response={"error": error} if error is not None else {"result": trace.clip(text)})
    if error is not None:
        return {"content": [{"type": "text", "text": error}], "isError": True}
    return {"content": [{"type": "text", "text": text}], "structuredContent": json.loads(text), "isError": False}


def _plain(value):
    """Dates as ISO strings in the answers of tools (the rest of what JSON does not know — as text)."""
    return value.isoformat(timespec="seconds") if hasattr(value, "isoformat") else str(value)


# ----------------------------------------------------------------------------- JSON-RPC
def _error(rid, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def handle_one(ctx: AgentCtx, msg) -> dict | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method", None), str):
        return _error(msg.get("id") if isinstance(msg, dict) else None, -32600, "Invalid Request")
    rid, method, params = msg.get("id"), msg["method"], msg.get("params") or {}
    if "id" not in msg:  # a notification: nothing to answer
        return None
    if not isinstance(params, dict):
        return _error(rid, -32602, "params must be an object")
    if method == "initialize":
        asked = str(params.get("protocolVersion") or "")
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {"listChanged": False}}, "serverInfo": SERVER_INFO, "instructions": INSTRUCTIONS}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": tools_list(access.rules_for(ctx.agent_id), ctx)}}
    if method == "tools/call":
        name = params.get("name")
        if not isinstance(name, str):
            return _error(rid, -32602, "tools/call needs a tool name")
        if not _rate_ok(_calls, ctx.agent_id, rate_limit(), 60):
            return _error(rid, -32000, f"Слишком часто: не больше {rate_limit()} вызовов в минуту")
        return {"jsonrpc": "2.0", "id": rid, "result": call_tool(ctx, name, params.get("arguments") or {})}
    if method in ("resources/list", "prompts/list"):
        return {"jsonrpc": "2.0", "id": rid, "result": {method.split("/")[0]: []}}
    return _error(rid, -32601, f"Method not found: {method}")


def handle(ctx: AgentCtx, payload):
    """One message or a batch. None means «only notifications»: the answer is 202 without a body."""
    if isinstance(payload, list):
        if not payload:
            return _error(None, -32600, "Invalid Request")
        out = [r for r in (handle_one(ctx, m) for m in payload[:50]) if r is not None]
        return out or None
    return handle_one(ctx, payload)
