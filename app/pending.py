"""Important actions of the AI employee wait for the «да» of the person who asked (the plan «Сияй: права и подтверждения»).

agent_skills.route decides that an action needs it (a message to other people, a mass one, files, reports about people,
the settings of SYSAI). Then the action is not done: it is kept here and the code itself — not the model — tells the
person exactly what will happen: to whom (names and how many), what, and when, with «СЕЙЧАС» when it is now. Only the
same person's own «да» in a separate message within TTL does it; the model can neither soften the retelling nor confirm
its own action. Any other message replaces the wait (a correction makes a new action and a new retelling).

«стоп» stops the waits and the mass reminders that have not left yet: the director and the admins stop everybody's,
the others only their own.
"""
import datetime as dt
import logging
import re

from . import agent_skills, meeting_alerts, orders, reminders, skill_stats
from .db import ChatOrder, Meeting, PendingAction, Reminder, SessionLocal, now

log = logging.getLogger("sysai.pending")

TTL = dt.timedelta(minutes=15)
FUSE_WINDOW = dt.timedelta(minutes=10)    # one more mass message within this time is flagged in the retelling
STOP_WINDOW = dt.timedelta(minutes=30)    # «стоп» stops the mass reminders asked for within this time
ASK = "Ответьте «да» или «нет»."
ORDER_YES = re.compile(r"(?:да,? (?:делай|сделай|подтверждаю)|да|делай|делаем|сделай|подтверждаю|ок|окей|ok|верно|согласен|согласна|разрешаю)"
                       r"(?:,? пожалуйста)?[.!]?")

YES = {"да", "делай", "делаем", "подтверждаю", "отправляй", "отправляйте", "включай", "выключай", "меняй", "ок",
       "окей", "ok", "верно", "согласен", "согласна", "разрешаю", "ага", "угу", "конечно", "давай", "сделай", "можно"}
YES_FILL = {"все", "всё", "пожалуйста", "так", "именно", "спасибо"}
NO = {"нет", "не", "надо", "нужно", "отмена", "отмени", "отменить", "отбой", "отставить"}
STOP = {"стоп", "стой", "стоп рассылка", "стоп рассылку", "останови рассылку", "остановить рассылку", "отмена всего",
        "отмени все", "отмени всё", "отмени рассылку", "отменить рассылку", "стоп всё", "стоп все"}


def _words(text: str) -> list:
    return re.findall(r"[a-zа-яё]+", str(text or "").lower().replace("ё", "е"))


def kind_of(text: str) -> str:
    """yes | no | stop | "" — only a short message that is nothing but that word counts (never «да, но в 11»)."""
    words = _words(text)
    if not words or len(words) > 4 or re.search(r"\d", str(text or "")):
        return ""
    joined = " ".join(words)
    if joined in {x.replace("ё", "е") for x in STOP}:
        return "stop"
    yes = {x.replace("ё", "е") for x in YES}
    fill = {x.replace("ё", "е") for x in YES_FILL}
    if all(w in yes or w in fill for w in words) and any(w in yes for w in words):
        return "yes"
    if all(w in NO or w in fill for w in words) and any(w in ("нет", "отмена", "отмени", "отменить", "отбой", "отставить")
                                                         or w == "не" for w in words):
        return "no"
    return ""


# ----------------------------------------------------------------------------- the retelling (written by the code)
def when_text(moment) -> str:
    """«сегодня в 14:58», «завтра в 09:00», «30.11 в 09:45» (the service time zone)."""
    local = reminders.aware(moment).astimezone(reminders.zone())
    today = now().astimezone(reminders.zone()).date()
    day = ("сегодня" if local.date() == today else "завтра" if local.date() == today + dt.timedelta(days=1)
           else local.strftime("%d.%m"))
    return f"{day} в {local.strftime('%H:%M')}"


def _people_text(people: list) -> str:
    names = [p.get("name") or p.get("ref") for p in people]
    shown = ", ".join(names[:3]) + (f" и ещё {len(names) - 3}" if len(names) > 3 else "")
    return f"{len(names)} чел. ({shown})"


def _recent_mass(exclude_chat: str = ""):
    since = now() - FUSE_WINDOW
    with SessionLocal() as s:
        for r in s.query(Reminder).filter(Reminder.created_at >= since).order_by(Reminder.id.desc()).all():
            if len(r.recipients or []) >= agent_skills.mass_threshold() and r.status != "cancelled":
                return {"topic": r.topic, "count": len(r.recipients or []), "by": r.requested_by,
                        "minutes": max(1, int((now() - reminders.aware(r.created_at)).total_seconds() // 60))}
    return None


def _remind_text(action: dict, chat: str, sender: dict | None) -> str:
    with SessionLocal() as s:
        people = reminders.recipients_for(s, action.get("to"), chat, sender)
    if not people:
        return "Напоминать некому: у адресатов нет Telegram или это вы сами. Ничего не отправляю."
    topic = str(action.get("topic") or "").strip()
    details = str(action.get("details") or "").strip()
    if str(action.get("at") or "").strip():
        when = when_text(reminders.parse_when(action.get("at")))
        right_now = False
    else:
        when = f"СЕЙЧАС ({when_text(now())})"
        right_now = True
    mass = len(people) >= agent_skills.mass_threshold()
    parts = []
    fuse = _recent_mass() if mass else None
    if fuse:
        parts.append(f"Внимание: {fuse['minutes']} мин назад уже была рассылка «{fuse['topic']}» "
                     f"({fuse['count']} чел.).")
    parts.append(f"Проверю перед отправкой: напомнить {_people_text(people)} — «{topic}»"
                 + (f" ({details})" if details else "") + f" — {when}.")
    if right_now and len(people) > 1:
        parts.append("Сообщение придёт всем сразу.")
    if mass:
        parts.append(f"После «да» оно уйдёт через {max(1, reminders.MASS_DELAY // 60)} мин — до этого можно написать «стоп».")
    parts.append("Отправляю? " + ASK)
    return " ".join(parts)


def _alert(alert_id):
    for a in meeting_alerts.for_agent():
        if a["id"] == alert_id:
            return a
    return None


def _alert_text(action: dict) -> str:
    alert = _alert(action.get("alert_id"))
    if alert is None:
        return "Такого напоминания о совещании нет. Ничего не делаю."
    what = (f"«{alert['title']}»: {meeting_alerts.days_text(alert['weekdays'], alert['once_iso'])} в "
            f"{alert['meet_time']}, {len(alert['people'])} чел., {alert['lead_text']}")
    if action["type"] == "meeting_alert_switch":
        if action.get("on"):
            first = meeting_alerts.next_if_on(alert["id"])
            return (f"Включу напоминание {what}. Сейчас никому ничего не отправится"
                    + (f", первое придёт {first}" if first else "") + ". Включаю? " + ASK)
        return (f"Выключу напоминание {what}. Сейчас никому ничего не отправится, а это напоминание перестанет "
                f"приходить, пока его снова не включат. Выключаю? " + ASK)
    changes = []
    if action.get("meet_time"):
        changes.append(f"время {alert['meet_time']} → {action['meet_time']}")
    if action.get("weekdays") is not None:
        changes.append(f"дни: {meeting_alerts.days_text(alert['weekdays'])} → {meeting_alerts.days_text(action['weekdays'])}")
    if action.get("lead_minutes") is not None:
        changes.append(f"{alert['lead_text']} → {meeting_alerts.lead_label(int(action['lead_minutes']))}")
    if action.get("people") is not None:
        changes.append(f"кому: {len(alert['people'])} → {len(action['people'])} чел.")
    return (f"Поменяю напоминание {what}: " + "; ".join(changes) + ". Сейчас никому ничего не отправится. Меняю? " + ASK)


def recap(action: dict, chat: str, sender: dict | None = None) -> str:
    """What the person is asked, word for word: whom, how many, what and when."""
    kind = action.get("type")
    if kind == "notify_panel":
        from . import panel_notifications
        people = {p["id"]: f"{p['name']} ({p['username']})" for p in panel_notifications.people()}
        names = ", ".join(people.get(i, f"недоступная учётная запись #{i}") for i in action.get("recipient_ids", []))
        return (f"Сохранить уведомление в кабинетах: {names}.\n"
                f"Заголовок: {action.get('title', '')}\nТекст: {action.get('body', '')}\n"
                "В Telegram ничего не уйдёт. Подтвердите: да или нет.")
    if kind == "remind":
        return _remind_text(action, chat, sender)
    if kind in ("meeting_alert_switch", "meeting_alert_edit"):
        return _alert_text(action)
    if kind == "approve_meeting":
        with SessionLocal() as s:
            meeting = s.get(Meeting, action.get("meeting_id")) if isinstance(action.get("meeting_id"), int) else None
            title = meeting.title if meeting else f"#{action.get('meeting_id')}"
            people = len({t.assignee_id for t in meeting.tasks if t.assignee_id}) if meeting else 0
        return (f"Проверю перед отправкой: разослать протокол и задачи совещания «{title}» — {people} чел., сразу. "
                "Отправляю? " + ASK)
    if kind == "need":
        what = str(action.get("what") or "").strip()
        details = str(action.get("details") or "").strip()
        return (f"Запишу в память компании и спрошу знающих: {what}." + (f" {details}" if details else "")
                + " Покупать и обещать ничего не буду. Делаю? " + ASK)
    return f"Проверю перед тем, как сделать: {agent_skills.describe(action)}. Делаю? " + ASK


def routed_text(action: dict, to: str) -> str:
    """What the person hears when their request went to the reviewer (or to the admins, never to the director)."""
    whom = "админу" if to == "commanders" else "проверяющему"
    return f"Это важное, сама не делаю: передала {whom} — {agent_skills.describe(action)}. Напишу, когда он решит."


# ----------------------------------------------------------------------------- keeping and deciding
def create(action: dict, *, chat: str, person, author: str, sender: dict | None, level: str) -> tuple:
    """Keeps the action waiting for the «да» of this person; returns (id, the retelling)."""
    text = recap(action, chat, sender)
    with SessionLocal() as s:
        row = PendingAction(chat_id=str(chat), requested_by=str(author or "")[:120], employee_id=person.employee_id,
                            full=bool(person.full), sender=dict(sender or {}), action=dict(action), level=level,
                            recap=text, expires_at=now() + TTL)
        s.add(row)
        s.commit()
        return row.id, text


def waiting(chat: str) -> list:
    with SessionLocal() as s:
        return [{"id": r.id, "recap": r.recap, "action": r.action}
                for r in s.query(PendingAction).filter_by(chat_id=str(chat), status="waiting").order_by(PendingAction.id)]


def supersede(chat: str) -> list:
    """Another message instead of «да»: the waits are dropped (a correction makes a new one). Returns their retellings."""
    with SessionLocal() as s:
        rows = s.query(PendingAction).filter_by(chat_id=str(chat), status="waiting").all()
        out = [r.recap for r in rows if reminders.aware(r.expires_at) > now()]
        for r in rows:
            r.status, r.decided_at, r.note = "superseded", now(), "человек написал другое вместо «да»"
        # The model can suggest a revised order, but the previous order must no
        # longer be executable when the incoming text did not confirm it.
        at = now()
        for order in s.query(ChatOrder).filter_by(chat_id=str(chat), status="pending").all():
            if reminders.aware(order.created_at) + dt.timedelta(hours=orders.PENDING_HOURS) > at:
                out.append(orders.describe_order(s, order.id))
            order.status, order.decided_at = "replaced", at
        s.commit()
    return out


def _done_text(action: dict) -> str:
    if action.get("type") == "notify_panel":
        return f"Готово: уведомление сохранено в кабинетах ({len(set(action['recipient_ids']))})."
    if action.get("type") == "remind":
        with SessionLocal() as s:
            row = (s.query(Reminder).filter_by(topic=str(action.get("topic") or "")).order_by(Reminder.id.desc()).first())
            when = when_text(row.due_at) if row else ""
            mass = bool(row) and len(row.recipients or []) >= agent_skills.mass_threshold()
        return f"Готово: напоминание поставлено, уйдёт {when}." + (" До этого можно написать «стоп»." if mass else "")
    if action.get("type") in ("meeting_alert_switch", "meeting_alert_edit"):
        alert = _alert(action.get("alert_id"))
        title = f"«{alert['title']}»" if alert else ""
        if action["type"] == "meeting_alert_switch" and not action.get("on"):
            return f"Готово: напоминание {title} выключено. Никому ничего не ушло."
        state = "включено" if action["type"] == "meeting_alert_switch" else "изменено"
        nxt = alert["next"] if alert else ""
        return f"Готово: напоминание {title} {state}. Сейчас никому ничего не ушло" + (f", {nxt}." if nxt else ".")
    return f"Готово: {agent_skills.describe(action)}."


def _order_answer(text: str, kind: str) -> str:
    """Only unambiguous standalone assent starts an order, not a quote, question or correction."""
    answer = re.sub(r"\s+", " ", text.strip().casefold())
    if ORDER_YES.fullmatch(answer):
        return "yes"
    if kind == "no" or (answer.startswith(("а, ", "а ")) and kind_of(answer[2:].lstrip()) == "no"):
        return "no"
    return ""


def _answer_order(chat: str, answer: str, person, author: str) -> dict | None:
    with SessionLocal() as s:
        order = (s.query(ChatOrder).filter_by(chat_id=str(chat), status="pending")
                 .order_by(ChatOrder.id.desc()).first())
        if order is None:
            return None
        at = now()
        if reminders.aware(order.created_at) + dt.timedelta(hours=orders.PENDING_HOURS) <= at:
            order.status, order.decided_at = "replaced", at
            s.commit()
            return {"kind": "expired", "reply": "Подтверждение поручения устарело. Попросите ещё раз."}
        payload = order.payload or {}
        recipients = {payload.get("to"), payload.get("forward_to")} - {None}
        scope = person.order_scope
        permitted = (payload.get("to") == person.employee_id and person.employee_id is not None
                     if payload.get("self") else
                     scope == "all" or (scope == "department" and recipients <= person.team))
        if answer == "yes" and (not permitted or not agent_skills.allowed_skill("order", person)):
            order.status, order.decided_at = "cancelled", at
            s.commit()
            return {"kind": "denied", "reply": "Не начала поручение: сейчас у вас нет права его дать."}
        if answer == "yes" and agent_skills.mode_for("confirm_order", person) != "auto":
            order.status, order.decided_at = "cancelled", at
            s.commit()
            return {"kind": "denied", "reply": "Не начала поручение: для него требуется решение руководителя. "
                                              "Попросите руководителя оформить его в своём чате."}
        oid = order.id
    try:
        orders.decide(oid, chat, answer == "yes", author)
    except orders.OrderError as exc:
        return {"kind": "failed", "reply": f"Не получилось: {exc}."}
    if answer == "yes":
        skill_stats.record("confirm_order", "done", chat=chat)
        return {"kind": "yes", "reply": "Поручение начато."}
    return {"kind": "no", "reply": "Хорошо, поручение отменено."}


def on_message(chat: str, text: str, person, author: str) -> dict | None:
    """«да» / «нет» / «стоп» answered by the code itself (the model is not asked): {"reply", "kind"}; None otherwise."""
    kind = kind_of(text)
    if kind == "stop":
        cancelled = _answer_order(chat, "no", person, author)
        reply = stop(chat, person, author)
        return {"kind": "stop", "reply": f"{reply} {cancelled['reply']}" if cancelled else reply}
    answer = _order_answer(text, kind)
    if answer:
        # A bare «да» must not start an order as well as an unrelated action.
        with SessionLocal() as s:
            at = now()
            order_open = s.query(ChatOrder).filter(
                ChatOrder.chat_id == str(chat), ChatOrder.status == "pending",
                ChatOrder.created_at > at - dt.timedelta(hours=orders.PENDING_HOURS)).first() is not None
            other_open = s.query(PendingAction).filter(
                PendingAction.chat_id == str(chat), PendingAction.status == "waiting",
                PendingAction.expires_at > at).first() is not None
        if answer == "yes" and order_open and other_open:
            supersede(chat)
            return {"kind": "ambiguous", "reply": "Ждали подтверждения разные действия. Ничего не сделала. "
                                                  "Попросите о каждом действии отдельно."}
        if not other_open or answer == "no":
            handled = _answer_order(chat, answer, person, author)
            if handled and not other_open:
                return handled
    if kind not in ("yes", "no"):
        return None
    with SessionLocal() as s:
        rows = s.query(PendingAction).filter_by(chat_id=str(chat), status="waiting").order_by(PendingAction.id).all()
        if not rows:
            return None
        live = [r for r in rows if reminders.aware(r.expires_at) > now()]
        for r in rows:
            if r not in live:
                r.status, r.decided_at = "expired", now()
        if not live:
            s.commit()
            return {"kind": "expired", "reply": "Это подтверждение устарело (прошло больше 15 минут) — ничего не "
                                                "сделала. Если нужно, попросите ещё раз."}
        if kind == "no":
            for r in live:
                r.status, r.decided_at, r.note = "declined", now(), f"отказ: {author}"
            s.commit()
            return {"kind": "no", "reply": "Хорошо, не делаю."}
        for r in live:  # taken before doing it: a retried message never does it twice
            r.status, r.decided_at, r.note = "confirming", now(), f"«да» от {author}"
        s.commit()
        todo = [(r.id, dict(r.action), r.employee_id, bool(r.full), dict(r.sender or {}), r.requested_by) for r in live]
    replies = []
    for pid, action, employee_id, full, sender, requested_by in todo:
        replies.append(_carry_out(pid, action, chat, person, employee_id, full, sender, requested_by or author))
    return {"kind": "yes", "reply": " ".join(replies)}


def _carry_out(pid, action, chat, person, employee_id, full, sender, author) -> str:
    from . import assistant
    status, note = "done", ""
    if agent_skills.route(action, person, chat, sender) != "confirm":  # the rights changed while it waited
        status, note = "failed", "права изменились: подтверждение больше не действует"
        reply = "Не сделала: у вас больше нет права на это без проверяющего. Попросите ещё раз."
    else:
        try:
            if action["type"] == "notify_panel":
                action = {**action, "_confirmation_key": f"pending:{pid}"}
            agent_skills.execute(action, chat, employee_id, author, sender, full=full)
            skill_stats.record(action["type"], "done", chat=chat)
            if action["type"] == "team_report":
                assistant.send_team_report(chat, action.get("scope") or "all")
            reply = _done_text(action)
        except agent_skills.SkillError as exc:
            skill_stats.record(action["type"], "error", str(exc), chat)
            status, note, reply = "failed", str(exc), f"Не получилось: {exc}"
    with SessionLocal() as s:
        row = s.get(PendingAction, pid)
        row.status, row.decided_at = status, now()
        if note:
            row.note = (row.note + "; " if row.note else "") + note
        s.commit()
    return reply


def stop(chat: str, person, author: str) -> str:
    """Stops the waits and the mass reminders not sent yet: everybody's for the director and the admins (and the
    reviewers while neither is set), the person's own for the others."""
    everyone = person.commander
    since = now() - STOP_WINDOW
    stopped = []
    with SessionLocal() as s:
        q = s.query(PendingAction).filter_by(status="waiting")
        if not everyone:
            q = q.filter_by(chat_id=str(chat))
        for r in q.all():
            r.status, r.decided_at, r.note = "stopped", now(), f"«стоп» от {author}"
            stopped.append(f"«{agent_skills.describe(r.action)}» (ждало «да»)")
        rq = s.query(Reminder).filter(Reminder.status == "pending", Reminder.created_at >= since)
        if not everyone:
            rq = rq.filter(Reminder.chat_id == str(chat))
        for r in rq.all():
            if len(r.recipients or []) >= agent_skills.mass_threshold() or not everyone:
                r.status = "cancelled"
                meeting_alerts.release(s, r.id)
                stopped.append(f"напоминание «{r.topic}» ({len(r.recipients or [])} чел.)")
        s.commit()
    if not stopped:
        return "Останавливать нечего: ни рассылок в очереди, ни действий, ждущих «да»."
    log.warning("stop by %s: %s", author, stopped)
    return "Остановила: " + "; ".join(stopped) + ". Никому ничего не ушло."


def journal(limit: int = 50) -> list:
    """For the Progress page: who asked what, what they were told, how it ended."""
    labels = {"waiting": "ждёт «да»", "confirming": "выполняется", "done": "сделано после «да»", "declined": "отказ",
              "superseded": "заменено другим сообщением", "expired": "истекло", "stopped": "остановлено «стоп»",
              "failed": "не получилось"}
    with SessionLocal() as s:
        return [{"id": r.id, "at": reminders.aware(r.created_at), "who": r.requested_by, "recap": r.recap,
                 "status": r.status, "status_ru": labels.get(r.status, r.status), "note": r.note or "",
                 "decided_at": reminders.aware(r.decided_at) if r.decided_at else None}
                for r in s.query(PendingAction).order_by(PendingAction.id.desc()).limit(limit)]
