"""Сияй знает, что сегодня, и помнит, что не доделала.

Two things she used to lack, given to her with every message:

* `agenda` — the day: meetings of the company calendar today and tomorrow, the tasks that are overdue, due today or
  tomorrow, or blocked. A director (or a person with full access) sees everybody's, anyone else only their own. She
  answers «привет», «что сегодня?», «как дела?» from it instead of guessing.
* `unfinished` — the requests of this chat she did not finish: a message that failed three times (the model was down,
  the Telegram session dropped, the server restarted) and an action that was asked for but did not work. Such a
  message used to fall out of the conversation for good (dialog_memory keeps only answered ones), so after a restart
  she did not know «переделай PDF с логотипом» was ever asked. Now she sees it, says sorry in a word and does it or asks.

`PORTRAIT_RULE` turns her short memory of a person into a portrait: how they write, what matters to them, how to talk
to them — the owner wants her to know people, not only facts.
"""
from __future__ import annotations

import datetime as dt

from . import calendars, deadlines, reminders
from .db import ConversationMessage, Employee, Task, now

UNFINISHED_HOURS = 72     # older failures are not raised again
UNFINISHED_MAX = 5
PORTRAIT_MAX = 1500    # characters of her memory of one person
AGENDA_TASKS = 15
AGENDA_MEETINGS = 12
LIVE = ("sent", "in_progress", "blocked", "awaiting_deadline")

AGENDA_RULE = (
    "agenda — что у этого человека (а у директора — у всей команды) сегодня и завтра: meetings (встречи календаря, "
    "when — местное время) и tasks (просроченные, со сроком сегодня или завтра, заблокированные). На приветствие "
    "утром, «что сегодня?», «как дела?», «что горит?» опирайся на agenda: коротко назови главное — ближайшую встречу "
    "и самое срочное. Пустая agenda — так и скажи, не выдумывай. ")
UNFINISHED_RULE = (
    "unfinished — просьбы этого человека, которые ты не довела до конца (сбой модели, обрыв связи, действие не "
    "сработало): text — что просили, when — когда, problem — что случилось. Если человек сейчас не пишет о чём-то "
    "срочном другом, начни с них: одной фразой признай, что не сделала, и сразу сделай нужным действием или задай "
    "один вопрос, чего не хватает. Не оправдывайся длинно и не делай вид, что просьбы не было. Если человек говорит, "
    "что это уже не нужно, — не возвращайся. ")
PORTRAIT_RULE = (
    "memory — твой портрет этого человека. Держи в нём: кто он и чем занят; как пишет (коротко или подробно, на «ты» "
    "или на «вы», с юмором или строго, голосом или текстом); что для него важно и что раздражает; о чём вы "
    "договорились и что ты ему должна. Общайся с ним в его манере. Обновляй портрет, когда узнаёшь новое, сохраняя "
    "важное из прошлого; без оценок и диагнозов. ")


def _day(moment) -> str:
    return moment.astimezone(reminders.zone()).strftime("%d.%m %H:%M")


def _task(t, today: dt.date, everyone: bool, names: dict) -> dict:
    late = (today - t.deadline).days if t.deadline else None
    if t.status == "blocked":
        state = "заблокирована"
    elif late is not None and late > 0:
        state = f"просрочена на {late} дн."
    elif late == 0:
        state = "срок сегодня"
    else:
        state = "срок завтра"
    out = {"id": t.id, "title": (t.title or "")[:160], "state": state,
           "deadline": t.deadline.isoformat() if t.deadline else None}
    if everyone:
        out["who"] = names.get(t.assignee_id) or "без исполнителя"
    return out


def agenda(s, employee, everyone: bool) -> dict:
    """Today and tomorrow: {"meetings": [...], "tasks": [...]}; only the person's own unless `everyone`."""
    today = deadlines.today()
    if employee is None and not everyone:
        return {"meetings": [], "tasks": []}
    q = s.query(Task).filter(Task.status.in_(LIVE), Task.executor != "assistant")
    if not everyone:
        q = q.filter(Task.assignee_id == employee.id)
    names = {e.id: e.name for e in s.query(Employee).all()} if everyone else {}
    tasks = []
    for t in q.order_by(Task.deadline, Task.id).limit(500).all():
        late = (today - t.deadline).days if t.deadline else None
        if t.status != "blocked" and (late is None or late < -1):
            continue
        tasks.append(t)
    tasks.sort(key=lambda t: (t.deadline is None, t.deadline or today, t.id))  # overdue first, blocked without a date last
    meetings = []
    if calendars.configured():
        at = now()
        end = dt.datetime.combine(today + dt.timedelta(days=2), dt.time(), reminders.zone())
        for row in calendars._between(s, at - dt.timedelta(hours=1), end):
            ids, guests, _ = calendars.people_of(s, row)
            if not everyone and (employee is None or employee.id not in ids):
                continue
            item = {"title": row.title or "Встреча", "when": _day(calendars._aware(row.starts_at))}
            if row.location:
                item["where"] = row.location
            if everyone:
                item["people"] = [names[i] for i in ids if i in names] + list(guests)
            meetings.append(item)
            if len(meetings) >= AGENDA_MEETINGS:
                break
    return {"meetings": meetings, "tasks": [_task(t, today, everyone, names) for t in tasks[:AGENDA_TASKS]]}


def unfinished(s, chat: str, before_id: int) -> list:
    """The requests of this chat she did not finish in the last days (three failed tries: the model was down, the
    session dropped, an action broke), the newest last; never the current message."""
    since = now() - dt.timedelta(hours=UNFINISHED_HOURS)
    rows = (s.query(ConversationMessage)
            .filter(ConversationMessage.chat_id == chat, ConversationMessage.role == "user",
                    ConversationMessage.id < before_id, ConversationMessage.created_at >= since,
                    ConversationMessage.status == "agent_failed")
            .order_by(ConversationMessage.id.desc()).limit(20).all())
    out = []
    for r in rows:
        if (r.result or {}).get("unfinished_closed"):
            continue
        moment = r.created_at if r.created_at.tzinfo else r.created_at.replace(tzinfo=dt.timezone.utc)
        out.append({"id": r.id, "text": (r.text or "")[:400], "when": _day(moment),
                    "problem": "не ответила: " + ((r.error or "").strip()[:160] or "сбой связи")})
        if len(out) >= UNFINISHED_MAX:
            break
    return list(reversed(out))


def close(s, ids) -> None:
    """Once she has spoken about them, the same requests are not raised again with every message."""
    for row_id in ids or ():
        row = s.get(ConversationMessage, row_id)
        if row is not None:
            row.result = {**(row.result or {}), "unfinished_closed": True}
