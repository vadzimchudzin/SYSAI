"""Сияй manages the company from the chat: people, access levels, skills, panel accounts, library files, stories.

The rights are checked by the code from the person who writes, never by the model:
    a leader (director, admin, reviewer) asks and it is done (the director at once, a reviewer after «да»);
    anybody else may only ask for their own access or for a file for themselves — it goes to the reviewers as a case,
    and is carried out when one of them approves (agent_skills.route).
"""
from __future__ import annotations

import hashlib
import secrets
import time

from . import access, accounts, settings_store, userbot
from .db import Document, Employee, SessionLocal

KINDS = ("add_employee", "set_access", "set_skill", "invite_user", "send_document", "post_story")
CHAT_LEVELS = ("employee", "full", "observer", "reviewer")  # an admin is set in the panel only
OWN_LEVELS = ("full", "observer")                           # what a person may ask for themselves
PROTECTED = ("director", "admin", "reviewer")               # their rights are the director's business
STORIES_A_DAY = 3
STORY_KEY = "siyai_chat_stories"


class AdminError(RuntimeError):
    pass


def _employee(s, employee_id) -> Employee | None:
    if not isinstance(employee_id, int) or isinstance(employee_id, bool):
        return None
    row = s.get(Employee, employee_id)
    return row if row is not None and row.active else None


def _approver(person) -> bool:
    return bool(person.leader or person.full)


def find_documents(query: str) -> list:
    """(id, filename) of library files where every word of the query is in the name, the caption or the summary."""
    words = [w for w in str(query or "").lower().split() if len(w) > 1]
    if not words:
        return []
    with SessionLocal() as s:
        rows = (s.query(Document.id, Document.filename, Document.caption, Document.summary)
                .filter(Document.data.isnot(None)).order_by(Document.id.desc()).limit(3000).all())
    return [(r.id, r.filename) for r in rows
            if all(w in f"{r.filename} {r.caption} {r.summary}".lower() for w in words)]


# ----------------------------------------------------------------------------- may this person do it
def denied(action: dict, person) -> bool:
    kind = action.get("type")
    if kind in ("set_skill", "invite_user"):
        return not person.director
    if kind in ("add_employee", "post_story"):
        return not person.leader
    if kind == "set_access":
        return not person.leader and (action.get("employee_id") != person.employee_id
                                      or action.get("level") not in OWN_LEVELS)
    if kind == "send_document":
        return not _approver(person) and action.get("to") not in (None, person.employee_id)
    return False


def check(action: dict, person) -> str:
    """Why the action cannot be done ("" = it can). May complete the action (the file found by words)."""
    from . import agent_skills
    kind = action.get("type")
    if denied(action, person):
        return f"{kind}: у этого человека нет на это прав"
    if kind == "add_employee":
        name = str(action.get("name") or "").strip()
        if len(name) < 3:
            return "add_employee: нужны имя и фамилия"
        ref = str(action.get("telegram") or "").strip()
        if ref:
            try:
                action["telegram"] = userbot.normalize_ref(ref)
            except userbot.RefError as exc:
                return f"add_employee: {exc}"
        with SessionLocal() as s:
            if any((e.name or "").strip().lower() == name.lower()
                   for e in s.query(Employee).filter(Employee.active.is_(True))):
                return "add_employee: такой сотрудник уже есть в справочнике"
        return ""
    if kind == "set_skill":
        name = action.get("skill")
        if name not in agent_skills.SKILLS or name == "set_skill":
            return "set_skill: неизвестный навык или его нельзя выключить из чата"
        if not isinstance(action.get("on"), bool):
            return "set_skill: on это true или false"
        if action.get("employee_id") is not None:
            with SessionLocal() as s:
                if _employee(s, action["employee_id"]) is None:
                    return "set_skill: сотрудник не найден"
        return ""
    if kind == "post_story":
        text = str(action.get("text") or "").strip()
        return "" if 0 < len(text) <= 900 else "post_story: нужен текст истории до 900 символов"
    with SessionLocal() as s:
        if kind == "set_access":
            target = _employee(s, action.get("employee_id"))
            if target is None:
                return "set_access: сотрудник не найден"
            if action.get("level") not in CHAT_LEVELS:
                return "set_access: level — employee, full, observer или reviewer (админ назначается только в кабинете)"
            level = access.level_of(target)
            if level == "director" or (not person.director
                                       and (level in PROTECTED or action["level"] == "reviewer")):
                return "set_access: такие права меняет только директор"
            if action["level"] != "employee" and not (target.telegram_chat_id or "").strip():
                return "set_access: сначала нужен Telegram сотрудника"
            scope = action.get("order_scope")
            if scope and (scope not in agent_skills.ORDER_SCOPES or not person.leader):
                return "set_access: order_scope меняет только руководитель (self, department или all)"
            return ""
        to = action.get("to") if action.get("to") is not None else person.employee_id
        target = _employee(s, to)
        if target is None:
            return f"{kind}: сотрудник не найден"
        if kind == "invite_user":
            if not (target.telegram_chat_id or "").strip():
                return "invite_user: у сотрудника нет Telegram — пароль отправить некуда"
            return "" if str(action.get("username") or "").strip() else "invite_user: нужен логин латиницей"
        # send_document
        if not (target.telegram_chat_id or "").strip():
            return "send_document: у получателя нет Telegram"
        action["to"] = target.id
        if not isinstance(action.get("document_id"), int):
            found = find_documents(action.get("query"))
            if len(found) != 1:
                names = "; ".join(f"#{i} {n}" for i, n in found[:8]) if _approver(person) else ""
                return ("send_document: по этим словам не нашла один файл"
                        + (f" (есть: {names})" if names else " — спроси проверяющего (ask_reviewer)"))
            action["document_id"] = found[0][0]
        elif not _approver(person):
            # a number picked by the model is not a file the person asked for: only the search by their words
            found = find_documents(action.get("query"))
            if [i for i, _ in found] != [action["document_id"]]:
                return "send_document: укажи query — слова из названия нужного файла"
        doc = s.get(Document, action["document_id"])
        return "" if doc is not None and doc.data is not None else "send_document: файл не найден"


# ----------------------------------------------------------------------------- doing it
def describe(action: dict) -> str:
    kind = action.get("type")
    with SessionLocal() as s:
        def name(employee_id):
            e = s.get(Employee, employee_id) if isinstance(employee_id, int) else None
            return e.name if e else f"#{employee_id}"
        if kind == "add_employee":
            return f"добавить сотрудника «{action.get('name')}» {action.get('telegram') or 'без Telegram'}".strip()
        if kind == "set_access":
            level = access.LEVEL_RU.get(action.get("level"), action.get("level"))
            scope = f", поручения: {action['order_scope']}" if action.get("order_scope") else ""
            return f"выдать доступ «{level}» — {name(action.get('employee_id'))}{scope}"
        if kind == "set_skill":
            from . import agent_skills
            skill = agent_skills.SKILLS.get(action.get("skill"))
            whom = name(action["employee_id"]) if action.get("employee_id") is not None else "всех"
            return (f"{'включить' if action.get('on') else 'выключить'} навык «{skill.title if skill else action.get('skill')}»"
                    f" для: {whom}")
        if kind == "invite_user":
            return f"завести вход в кабинет «{action.get('username')}» — {name(action.get('employee_id'))}"
        if kind == "send_document":
            doc = s.get(Document, action.get("document_id")) if isinstance(action.get("document_id"), int) else None
            title = doc.filename if doc else action.get("query")
            secret = " (конфиденциальный)" if doc is not None and doc.sensitive else ""
            return f"отправить файл «{title}»{secret} — {name(action.get('to'))}"
        return f"опубликовать историю: «{str(action.get('text') or '')[:300]}»"


def _send_text(chat: str, text: str) -> None:
    userbot.send_message(chat, text, answering=True)


def send_file(chat: str, filename: str, content: bytes, caption: str = "") -> None:
    if not userbot.ai_mode():
        raise AdminError("Telegram-аккаунт Сияй не подключён")
    try:
        userbot.send_document(chat, filename, content, caption[:900])
    except userbot.QuietHours as exc:
        raise AdminError("сейчас писать нельзя (тихие часы)") from exc


def post_story(text: str) -> int:
    """A story of her account, on request: at most STORIES_A_DAY in a day."""
    from . import siyai_stories
    text = str(text or "").strip()[:900]
    if not text:
        raise AdminError("пустая история")
    now = time.time()
    recent = [t for t in settings_store.get(STORY_KEY) or [] if now - t < 24 * 3600]
    if len(recent) >= STORIES_A_DAY:
        raise AdminError(f"не больше {STORIES_A_DAY} историй в сутки")
    random_id = int.from_bytes(hashlib.sha256(f"chat:{text}:{int(now // 86400)}".encode()).digest()[:8],
                               "big", signed=True) or 1
    try:
        media = siyai_stories._image(siyai_stories.Story(f"chat:{random_id}", text, "meme"))
        story_id = userbot.publish_story(media, text, random_id=random_id)
    except userbot.StoryBlocked as exc:
        raise AdminError(str(exc)) from exc
    settings_store.set_many({STORY_KEY: recent + [now]})
    return story_id


def execute(action: dict, chat: str, author: str) -> None:
    from . import agent, agent_skills
    kind = action["type"]
    if kind == "post_story":
        post_story(action.get("text"))
        return
    with SessionLocal() as s:
        if kind == "add_employee":
            s.add(Employee(name=str(action["name"]).strip()[:200], position=str(action.get("position") or "")[:200],
                           telegram_chat_id=str(action.get("telegram") or "")[:40], active=True))
            s.commit()
            agent.invalidate_roster()
            return
        if kind == "set_skill":
            name = agent_skills.PAIRED.get(action["skill"], action["skill"])
            if action.get("employee_id") is None:
                off = [x for x in settings_store.get("agent_skills_off") or [] if x != name]
                settings_store.set_many({"agent_skills_off": off if action["on"] else off + [name]})
                return
            target = _employee(s, action["employee_id"])
            if target is None:
                raise AdminError("сотрудник не найден")
            names = [n for n in agent_skills.SKILLS if n not in agent_skills.PAIRED]
            on = set(names if target.skills_allowed is None else target.skills_allowed)
            on = on | {name} if action["on"] else on - {name}
            target.skills_allowed = None if all(n in on for n in names) else [n for n in names if n in on]
            s.commit()
            return
        target = _employee(s, action.get("employee_id") if kind != "send_document" else action.get("to"))
        if target is None:
            raise AdminError("сотрудник не найден")
        ref, name = (target.telegram_chat_id or "").strip(), target.name
        if kind == "set_access":
            if access.level_of(target) == "director":
                raise AdminError("права директора из чата не меняются")
            try:
                access.set_level(target, action["level"])
            except access.AccessError as exc:
                raise AdminError(str(exc)) from exc
            if action.get("order_scope"):
                target.order_scope = action["order_scope"]
                s.commit()
            agent.invalidate_roster()
            return
        if kind == "send_document":
            doc = s.get(Document, action.get("document_id"))
            if doc is None or doc.data is None:
                raise AdminError("файл не найден")
            content, filename = bytes(doc.data), doc.filename or "файл"
            if hashlib.sha256(content).hexdigest() != doc.sha256:
                raise AdminError("файл изменился после получения")
            send_file(ref, filename, content)
            return
    # invite_user: the password is made and sent by the code — it never passes through the model or the chat history
    username = str(action["username"]).strip()
    password = secrets.token_urlsafe(12)
    if not userbot.ai_mode():
        raise AdminError("Telegram-аккаунт Сияй не подключён — пароль отправить некуда")
    try:
        accounts.create_user(username, password, "user", author or "Сияй", name)
    except accounts.AccountError as exc:
        raise AdminError(str(exc)) from exc
    from . import config
    where = f"\nАдрес: {config.PUBLIC_URL}" if config.PUBLIC_URL else ""
    try:
        _send_text(ref, f"Вход в кабинет SYSAI.\nЛогин: {username}\nПароль: {password}{where}")
    except Exception as exc:  # noqa: BLE001 — an account nobody has the password of must not stay
        with SessionLocal() as s:
            s.query(accounts.User).filter_by(username=accounts._valid_username(username)).delete()
            s.commit()
        raise AdminError("пароль не дошёл в Telegram, вход не заведён") from exc
