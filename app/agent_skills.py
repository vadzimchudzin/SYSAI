"""Built-in skills of the AI employee: everything it can do in a conversation, described once.

A skill says when to use it (the model reads this), which data it takes (a JSON schema for function calls and a template
for the JSON answer), who may ask for it, how code carries it out, and in which mode: by itself, after the director's
approval or only as a suggestion to the director. Slow and approved work goes through the case engine (cases.py), so it
is seen on the Progress page, waits for a decision there and reports when it is done.

The model only proposes; `check` compares every call with the data the model was shown and the person's rights, and
nothing happens before that. Both ways of asking the model use the same skills: a JSON answer with "actions", or the
function calling of OpenRouter (`tools`).
"""
import dataclasses
import datetime as dt
import json
import logging

from . import (bitrix, cases, deadlines, doc_templates, meeting_alerts, orders, reminders, settings_store, siyai_admin,
               skill_stats, userbot)
from .db import (Case, ConversationEscalation, ConversationMessage, DocDraft, DocTemplate, Employee, EmployeeDepartment,
                 Meeting, MeetingAlert, Note, Reminder, SessionLocal, Task, now)

log = logging.getLogger("sysai.agent")

MODES = ("auto", "approve", "suggest")
MODE_RU = {"auto": "сразу", "approve": "с одобрением руководителя", "suggest": "только предложить"}
MODE_HINT = {"auto": "выполняет сразу", "approve": "сначала спрашивает руководителя (ответ «да» в чате или «Одобрить» "
                                                   "на странице «Прогресс»)",
             "suggest": "только предлагает руководителю, сам не делает"}
WHO_RU = {"anyone": "любой собеседник", "employee": "сотрудник из справочника", "full": "полный доступ",
          "reviewer": "проверяющий", "assign": "проверяющий с полным доступом",
          "order": "кому можно поручать — в карточке сотрудника",
          "mail": "кому передают письма и руководители (когда почта подключена)",
          "leader": "директор, админ и проверяющие", "director": "только директор (и админ)"}
# To whom a person may give orders in the chat (the employee card; "" = by the access level).
ORDER_SCOPES = ("all", "department", "self")
SCOPE_RU = {"": "по уровню доступа", "all": "всем", "department": "своему отделу", "self": "только себе"}
SCOPE_HINT = {"all": "любому сотруднику", "department": "людям своих подразделений",
              "self": "только себе: свои задачи и напоминания"}
ORDER_KINDS = ("task", "ask", "request")
PAIRED = {"confirm_order": "order", "confirm_document": "make_document",  # on and off with the skill they belong to
          "confirm_mail_reply": "mail_reply"}
# Who may use a skill can be narrowed on the Skills page (never widened): only the leaders, only the director.
LIMITS = ("leaders", "director")
LIMIT_RU = {"": "как задумано", "leaders": "только руководители (проверяющие и директор)", "director": "только директор"}
# Short words for the Skills page (the full ones stay in the hints): a long option made the selects as wide as a column.
WHO_SHORT = {"anyone": "любой собеседник", "employee": "сотрудники", "full": "полный доступ", "reviewer": "проверяющие",
             "assign": "проверяющие", "order": "сотрудники", "mail": "сотрудники", "leader": "руководители",
             "director": "директор"}
WHO_NOTE = {"assign": "с полным доступом", "order": "кому поручать — в карточке", "mail": "когда почта подключена"}
LIMIT_SHORT = {"": "как задумано", "leaders": "руководители", "director": "директор"}
MODE_SHORT = {"auto": "сразу", "approve": "с одобрением", "suggest": "только предложить"}
# How the Skills page groups the built-in skills; a skill missing here is shown under «Другое».
GROUPS = (("Задачи и поручения", ("set_deadline", "task_status", "edit_task", "assign_task", "order")),
          ("Потребности", ("need",)),
          ("Напоминания и заметки", ("notify_panel", "remind", "cancel_reminder", "meeting_alert_switch", "meeting_alert_edit",
                                     "silence_choice", "note")),
          ("Вопросы и решения руководителя", ("ask_reviewer", "relay_answer", "approve_case", "cancel_case")),
          ("Совещания", ("approve_meeting", "reject_meeting")),
          ("Документы и файлы", ("make_document", "deliver_files", "send_document", "team_report")),
          ("Почта", ("mail_reply", "mail_pass")),
          ("Люди и доступ", ("add_employee", "set_access", "invite_user")),
          ("Сам SYSAI", ("sysai_change", "set_skill", "post_story")))
TRANSPORTS = ("json", "tools")
TRANSPORT_RU = {"json": "ответ в JSON", "tools": "вызов функций"}
WALL = r"нет доступа|недостаточно прав|нет прав|запрещено|не уполномочен"


class SkillError(RuntimeError):
    """The skill cannot be carried out now (the task is gone, nobody got the message)."""


@dataclasses.dataclass(frozen=True)
class Person:
    """Who writes: a directory employee (or nobody) and their rights."""
    employee: object = None
    reviewer: bool = False
    full: bool = False
    director: bool = False
    scope: str = ""                   # to whom they may give orders: "" by the level | all | department | self
    team: frozenset = frozenset()     # the department scope: ids of the people of their departments
    skills: frozenset | None = None   # None: every skill the level allows; otherwise only these (the card)
    switches: bool = True             # the Skills page switches apply (off for the checking dialogs: a clean company)

    @property
    def leader(self) -> bool:
        """Leaders: the director (an admin is one, access.py) and the reviewers. They approve what needs approval."""
        return bool(self.reviewer or self.director)

    @property
    def commander(self) -> bool:
        """Who may order the important things (after their own «да»): the director and the admins; while neither is
        set, the reviewers (somebody must be able to)."""
        return bool(self.director or (self.reviewer and not commanders_set()))

    @property
    def employee_id(self):
        return getattr(self.employee, "id", None) if self.employee is not None else None

    @property
    def order_scope(self) -> str:
        """all | department | self. By default from the level: full access orders anyone, the others only themselves."""
        if self.director:
            return "all"
        if self.scope in ORDER_SCOPES:
            return self.scope
        return "all" if self.full else "self"

    @property
    def broadcast_scope(self) -> str:
        """Separate recipient permission; it never expands task or data access."""
        if self.director:
            return "all"
        if self.scope in ORDER_SCOPES:
            return self.scope
        return "all" if self.reviewer else self.order_scope


def commanders_set() -> bool:
    return bool(settings_store.get("director_chat_ids") or settings_store.get("admin_chat_ids"))


def department_team(s, employee) -> set:
    """The active people of the departments this employee belongs to (the employee included)."""
    ids = [m.department_id for m in employee.department_memberships if m.department is not None and m.department.active]
    team = {employee.id}
    if ids:
        team |= {row[0] for row in s.query(EmployeeDepartment.employee_id)
                 .join(Employee, Employee.id == EmployeeDepartment.employee_id)
                 .filter(EmployeeDepartment.department_id.in_(ids), Employee.active.is_(True)).all()}
    legacy = (employee.department or "").strip().lower()
    if legacy:  # the old free-text department of the card
        team |= {e.id for e in s.query(Employee).filter_by(active=True).all()
                 if (e.department or "").strip().lower() == legacy}
    return team


def person_of(s, employee, reviewer: bool = False, full: bool = False, director: bool = False) -> Person:
    """The person with the rights of their employee card: whom they may give orders to and which skills are on."""
    scope = str(getattr(employee, "order_scope", "") or "") if employee is not None else ""
    scope = scope if scope in ORDER_SCOPES else ""
    allowed = getattr(employee, "skills_allowed", None) if employee is not None else None
    skills = frozenset(x for x in allowed if x in SKILLS) if isinstance(allowed, list) else None
    team = frozenset(department_team(s, employee)) if employee is not None and scope == "department" else frozenset()
    return Person(employee=employee, reviewer=bool(reviewer), full=bool(full), director=bool(director), scope=scope,
                  team=team, skills=skills)


@dataclasses.dataclass(frozen=True)
class Skill:
    name: str
    title: str          # for people: the Skills page, the plan of an approval case
    hint: str           # for people: when the skill is used, one line
    when: str           # for the model: when to use it (the JSON answer and the function description)
    template: str       # the form of the action in the JSON answer
    params: dict        # JSON schema properties of the function
    required: tuple = ()
    who: str = "anyone"
    modes: bool = False      # the director may require an approval for it (Skills page)
    after_reply: bool = False  # sent after the reply (the PDF report)


def _int(description: str) -> dict:
    return {"type": "integer", "description": description}


def _str(description: str, enum=None) -> dict:
    out = {"type": "string", "description": description}
    if enum:
        out["enum"] = list(enum)
    return out


SKILLS = {s.name: s for s in (
    Skill("set_deadline", "Поставить срок", "Сотрудник назвал дату для своей задачи без срока",
          "сотрудник назвал конкретную дату, а у его задачи нет срока",
          '{"type":"set_deadline","task_id":ID,"date":"ГГГГ-ММ-ДД"}',
          {"task_id": _int("ID задачи из employee.tasks, у которой can_set_deadline=true"),
           "date": _str("срок в формате ГГГГ-ММ-ДД")},
          ("task_id", "date"), who="employee", modes=True),
    Skill("task_status", "Отметить ход задачи", "Человек рассказал, как идёт задача: в работе, готово, мешает",
          "человек сообщил, как идёт задача",
          '{"type":"task_status","task_id":ID,"status":"in_progress|done|blocked","note":"что сделано или что мешает"}',
          {"task_id": _int("ID задачи из данных"),
           "status": _str("in_progress — в работе, done — выполнена, blocked — мешает", ("in_progress", "done", "blocked")),
           "note": _str("что сделано или что мешает")},
          ("task_id", "status"), modes=True),
    Skill("note", "Запомнить факт", "Кто что сделал, пообещал или сказал — в заметки о людях и задачах",
          "запомнить факт о том, кто что сделал, пообещал или сказал (для себя, не для пересылки)",
          '{"type":"note","text":"...","employee_id":ID или null,"task_id":ID или null,"kind":"fact|status|commitment|done"}',
          {"text": _str("сам факт, коротко"),
           "employee_id": _int("о ком из team; не указывай, если о самом собеседнике"),
           "task_id": _int("к какой задаче относится; не указывай, если ни к какой"),
           "kind": _str("fact — факт, status — как идёт работа, commitment — обещание, done — сделано",
                        ("fact", "status", "commitment", "done"))},
          ("text",), modes=True),
    Skill("ask_reviewer", "Спросить руководителя", "Ответа нет в данных или сотрудник просит изменить условия задачи",
          "сотруднику нужен ответ, которого нет в данных, или он просит изменить условия задачи (срок, выезд раньше, "
          "водитель, машина, состав) — это решает руководитель, не ты",
          '{"type":"ask_reviewer","task_id":ID или null,"question":"суть","message":"точный текст проверяющему"}',
          {"task_id": _int("ID задачи сотрудника, к которой вопрос; не указывай, если ни к какой"),
           "question": _str("суть вопроса коротко"),
           "message": _str("точный текст проверяющему: кто спрашивает, по какой задаче, что нужно")},
          ("question", "message"), who="employee"),
    Skill("need", "Заявка на потребность",
          "Человеку что-то нужно извне: подписка, доступ, закупка, обучение — уточнить, запомнить и спросить знающих",
          "человек говорит, что ему что-то нужно (подписка, доступ, закупка, оборудование, обучение), а задачи из "
          "совещания тут нет: сначала уточни у него одним вопросом, что именно, зачем и к какому сроку, и только "
          "потом предлагай need. Ничего не покупай и не обещай",
          '{"type":"need","what":"что нужно, коротко","details":"зачем, для кого, к какому сроку","person_id":ID или null}',
          {"what": _str("что именно нужно: «подписка на …», «доступ к …», «закупка …»"),
           "details": _str("зачем, кому и к какому сроку — из слов человека, не выдумывай"),
           "person_id": _int("ID сотрудника из team, который знает про такое; не указывай, если неясно")},
          ("what", "details"), who="anyone"),
    Skill("relay_answer", "Передать ответ сотруднику", "Проверяющий ответил на вопрос сотрудника",
          "проверяющий ответил на вопрос сотрудника",
          '{"type":"relay_answer","question_id":ID,"message":"точный текст сотруднику"}',
          {"question_id": _int("ID вопроса из open_questions_from_employees"),
           "message": _str("точный текст сотруднику")},
          ("question_id", "message"), who="reviewer"),
    Skill("approve_meeting", "Отправить совещание", "Проверяющий согласился разослать протокол и задачи",
          "проверяющий прямо согласился отправить именно это совещание (если совещаний несколько и неясно какое, спроси)",
          '{"type":"approve_meeting","meeting_id":ID}',
          {"meeting_id": _int("ID совещания из meetings_awaiting_approval")}, ("meeting_id",), who="reviewer"),
    Skill("reject_meeting", "Отклонить совещание", "Проверяющий отклонил протокол",
          "проверяющий прямо отклонил именно это совещание (если совещаний несколько и неясно какое, спроси)",
          '{"type":"reject_meeting","meeting_id":ID}',
          {"meeting_id": _int("ID совещания из meetings_awaiting_approval")}, ("meeting_id",), who="reviewer"),
    Skill("assign_task", "Назначить исполнителя", "Проверяющий решил, кто делает задачу (или ассистент сам)",
          'проверяющий решил, кто делает задачу (to="assistant" значит, что задачу выполнишь ты сам: график, таблица, '
          "сводка, отчёт, напоминание, запрос статуса; так же повторяют задачу ассистента со статусом assistant_failed)",
          '{"type":"assign_task","task_id":ID,"to":ID сотрудника или "assistant","message":"текст сотруднику, если '
          'совещание уже отправлено"}',
          {"task_id": _int("ID задачи из unassigned_tasks, team[].open_tasks или assistant_tasks"),
           "to": _str('ID сотрудника из team (число) или "assistant"'),
           "message": _str("текст сотруднику, если совещание уже отправлено")},
          ("task_id", "to"), who="assign"),
    Skill("edit_task", "Изменить задачу", "Поменять срок, суть, описание или исполнителя уже существующей задачи",
          "человек просит изменить уже существующую задачу из данных (перенести срок, переименовать, дописать "
          "подробности, передать другому). Свою задачу из employee.tasks может менять сам человек (срок, суть, "
          "описание); задачи команды из team[].open_tasks и unassigned_tasks — только тот, у кого есть team. Новую "
          "работу так не создают: для неё order. Указывай только то, что меняется. Если неясно, какую задачу или что "
          "поменять, — спроси один раз",
          '{"type":"edit_task","task_id":ID,"deadline":"ГГГГ-ММ-ДД" или null,"title":"новая суть" или null,'
          '"details":"что дописать" или null,"to":ID сотрудника или null,"message":"что сказать исполнителю" или null}',
          {"task_id": _int("ID задачи из employee.tasks, team[].open_tasks или unassigned_tasks"),
           "deadline": _str("новый срок ГГГГ-ММ-ДД по now.local"),
           "title": _str("новая формулировка задачи"),
           "details": _str("что дописать к описанию задачи"),
           "to": _int("ID нового исполнителя из team"),
           "message": _str("короткое сообщение исполнителю об изменении (ему придёт в Telegram)")},
          ("task_id",), who="order", modes=True),
    Skill("deliver_files", "Переслать файлы", "Переслать или упаковать в ZIP присланные файлы и отправить сотруднику",
          "человек с полным доступом просит переслать, передать, упаковать или отправить файлы сотруднику («перешли "
          "ему», «запакуй и отправь зипом»). Код соберёт ZIP (если zip=true), отправит и доложит, когда Telegram "
          "подтвердит доставку. «Ему/ей» ищи в recent_cases и в разговоре. Бери все файлы, которые человек прислал для "
          "этого, а не один. ОБЕЩАНИЕ = ДЕЙСТВИЕ: не пиши «перешлю», «упакую», «отправлю», «передам», если в actions нет "
          "deliver_files (или другого действия, которое это делает); если не хватает данных (кому, какие файлы) — спроси",
          '{"type":"deliver_files","to":ID сотрудника,"document_ids":[ID из files_received или recent_files],'
          '"zip":true|false,"archive_name":"имя архива","note":"по какому делу"}',
          {"to": _int("ID сотрудника из team"),
           "document_ids": {"type": "array", "items": {"type": "integer"},
                            "description": "ID файлов из files_received, file_received или recent_files"},
           "zip": {"type": "boolean", "description": "упаковать в ZIP"},
           "archive_name": _str("имя архива"), "note": _str("по какому делу")},
          ("to", "document_ids"), who="full", modes=True),
    Skill("team_report", "Отчёт по команде (PDF)", "Кто что делает: PDF из базы приходит после ответа",
          "человек с полным доступом просит отчёт о том, кто что делает (код соберёт красивый PDF из базы и пришлёт "
          "после твоего ответа, в reply коротко скажи главное)",
          '{"type":"team_report","scope":"all или ID сотрудника"}',
          {"scope": _str("all — вся команда, или ID сотрудника из team")}, ("scope",), who="full", modes=True,
          after_reply=True),
    Skill("notify_panel", "Уведомление в кабинете", "Сохранить личное уведомление выбранным учётным записям",
          "человек просит уведомление прямо в кабинете SYS AI, не в Telegram. Выбери точные recipient_ids из panel_users. "
          "Если адресаты неизвестны, уточни кому; не подставляй всех. Перед сохранением код покажет адресатов и текст "
          "и дождётся подтверждения. Не обещай отправку в Telegram.",
          '{"type":"notify_panel","recipient_ids":[1],"title":"Заголовок","body":"Текст"}',
          {"recipient_ids": {"type": "array", "items": {"type": "integer"}},
           "title": _str("Заголовок до 120 символов"), "body": _str("Текст до 4000 символов")},
          ("recipient_ids", "title", "body"), who="leader"),
    Skill("remind", "Напомнить", "Напомнить себе, всем, проверяющим или выбранным сотрудникам",
          "человек просит кому-то напомнить (например, о совещании). meeting=true, если напоминание о совещании, встрече "
          "или планёрке: напоминание, которое поставлено в личном кабинете и ещё не сработало, тогда снимается для этих "
          "людей, чтобы не писать им дважды (для остальных тем meeting не указывай). at это время напоминания по "
          "now.local (сегодня в 15:00, за час до совещания, завтра утром считай сам от now). Отправить сразу — только "
          "если человек прямо сказал «сейчас», «прямо сейчас», «сразу»: тогда at=null и now=true; без времени и без "
          "такого слова remind не давай, а спроси, когда напомнить. Это НЕ включение напоминаний из панели: «включи / "
          "выключи / настрой уведомление о совещании» — meeting_alert_switch или meeting_alert_edit. to=me: себе, это "
          "может любой; остальным (all это все сотрудники из справочника, reviewers это проверяющие) напоминают только "
          "проверяющий и люди с полным доступом. Напоминание другим людям код сначала перескажет человеку и сделает "
          "только после его «да», поэтому в reply не пиши «напомнила» или «отправила». Если неясно кому, когда или о "
          "чём, сначала спроси. Адресаты для рассылки — broadcast_people; это не право видеть их задачи или личные данные",
          '{"type":"remind","to":"me" или "all" или "reviewers" или [ID сотрудников из команды],"at":"ГГГГ-ММ-ДД ЧЧ:ММ" '
          'или null,"now":true только если человек прямо сказал «сейчас»,"topic":"о чём напомнить, коротко",'
          '"details":"время и место, что подготовить, если назвали","meeting":true или false}',
          {"to": _str("me — себе, all — всем сотрудникам, reviewers — проверяющим, people — сотрудникам из people",
                      ("me", "all", "reviewers", "people")),
           "people": {"type": "array", "items": {"type": "integer"}, "description": "ID сотрудников из broadcast_people (или team), если to=people"},
           "at": _str("время напоминания ГГГГ-ММ-ДД ЧЧ:ММ по now.local; не указывай только вместе с now=true"),
           "now": {"type": "boolean", "description": "true — отправить сразу; только если человек прямо сказал «сейчас»"},
           "topic": _str("о чём напомнить, коротко"),
           "details": _str("время и место, что подготовить, если назвали"),
           "meeting": {"type": "boolean", "description": "true, если напоминание о совещании, встрече или планёрке"}},
          ("to", "topic"), modes=True),
    Skill("cancel_reminder", "Отменить напоминание", "Снять ещё не сработавшее напоминание",
          "отменить напоминание из reminders_pending",
          '{"type":"cancel_reminder","reminder_id":ID}',
          {"reminder_id": _int("ID напоминания из reminders_pending")}, ("reminder_id",), modes=True),
    Skill("meeting_alert_switch", "Включить или выключить напоминание о совещании",
          "Напоминание о совещании из панели («Напоминания»): включить или выключить, без рассылки сейчас",
          "человек просит включить, выключить, вернуть или остановить напоминание (уведомление) о совещании, которое "
          "настроено в панели — оно есть в meeting_alerts (по дню недели, времени, названию). Это настройка: сейчас никому "
          "ничего не отправляется. Если таких напоминаний несколько и неясно какое — спроси. Код перескажет и включит только "
          "после «да»",
          '{"type":"meeting_alert_switch","alert_id":ID из meeting_alerts,"on":true|false}',
          {"alert_id": _int("ID напоминания из meeting_alerts"),
           "on": {"type": "boolean", "description": "true — включить, false — выключить"}},
          ("alert_id", "on"), who="leader"),
    Skill("meeting_alert_edit", "Изменить напоминание о совещании",
          "Время, дни, за сколько минут и кому напоминать — у напоминания из панели",
          "человек просит поменять у напоминания из meeting_alerts время совещания, дни недели, за сколько минут "
          "напоминать или кому. Указывай только то, что меняется. Если неясно, какое напоминание или что поменять — спроси. Код "
          "перескажет изменения и сделает только после «да»",
          '{"type":"meeting_alert_edit","alert_id":ID,"meet_time":"ЧЧ:ММ" или null,"weekdays":[0-6] или null,'
          '"lead_minutes":число или null,"people":[ID сотрудников из team] или null}',
          {"alert_id": _int("ID напоминания из meeting_alerts"),
           "meet_time": _str("новое время совещания ЧЧ:ММ"),
           "weekdays": {"type": "array", "items": {"type": "integer"}, "description": "дни недели: 0 — пн … 6 — вс"},
           "lead_minutes": _int("за сколько минут до совещания напоминать"),
           "people": {"type": "array", "items": {"type": "integer"}, "description": "кому напоминать: ID из team"}},
          ("alert_id",), who="leader"),
    Skill("approve_case", "Одобрить дело", "Руководитель разрешил план дела, пересылку документа или повтор шага",
          "руководитель прямо разрешил начать дело, переслать документ или повторить остановленный шаг из "
          "cases_awaiting_decision (если дел несколько и неясно какое, спроси)",
          '{"type":"approve_case","case_id":ID}',
          {"case_id": _int("ID дела из cases_awaiting_decision")}, ("case_id",), who="reviewer"),
    Skill("cancel_case", "Отменить дело", "Руководитель отменил дело ассистента",
          "руководитель прямо отменил дело из cases_awaiting_decision или из разговора (если неясно какое, спроси)",
          '{"type":"cancel_case","case_id":ID}',
          {"case_id": _int("ID дела")}, ("case_id",), who="reviewer"),
    Skill("order", "Поручение из чата", "Поручить коллеге задачу, узнать у него или запросить документ — после «да»",
          "человек поручает новую работу, которой нет в данных: задачу сотруднику с исполнителем и сроком (kind=task), "
          "узнать что-то у сотрудника (kind=ask) или запросить у него документ и, если нужно, передать его другому "
          "(kind=request, forward_to). Задачи из unassigned_tasks и team[].open_tasks назначают через assign_task, не "
          'order. to — ID сотрудника из team или "me" (поручение себе). Поручать можно только в пределах order_scope. '
          "Если неясно кому, что или (для задачи) к какому сроку — задай один уточняющий вопрос без действия. Если ясно — "
          "order, а в reply коротко перескажи и спроси подтверждение: «Поняла: <кому> — <что> до <срока>. Делаю?». Код "
          "сам запомнит поручение и обработает отдельный ответ «да». Не выдавай confirm_order",
          '{"type":"order","kind":"task|ask|request","to":ID сотрудника или "me","title":"что сделать или узнать, '
          'коротко","details":"подробности, если назвали","deadline":"ГГГГ-ММ-ДД" или null,"forward_to":ID или null}',
          {"kind": _str("task — задача сотруднику, ask — узнать у сотрудника, request — запросить у него документ",
                        ORDER_KINDS),
           "to": _str('ID сотрудника из team (число) или "me" — поручение себе'),
           "title": _str("что сделать или узнать, коротко"),
           "details": _str("подробности, если назвали"),
           "deadline": _str("срок ГГГГ-ММ-ДД по now.local; для задачи обязателен, для ask и request — если назвали"),
           "forward_to": _int("только для request: ID сотрудника из team, кому передать полученный документ")},
          ("kind", "to", "title"), who="order"),
    Skill("confirm_order", "Начать поручение", "Человек ответил «да» на пересказ поручения — дело начинается",
          "Служебное действие: не вызывай confirm_order. Код проверяет ответ в чате самостоятельно. "
          "Если человек поправил срок, исполнителя или суть — предложи новое order и снова спроси «Делаю?»",
          '{"type":"confirm_order","order_id":ID,"ok":true|false}',
          {"order_id": _int("ID поручения из order_to_confirm"),
           "ok": {"type": "boolean", "description": "true — начать, false — отменить"}},
          ("order_id", "ok"), who="order", modes=True),
    Skill("silence_choice", "Решение по молчанию", "Тот, кому сообщили о молчании, решил: напомнить ещё, займётся сам "
                                                   "или отменить",
          "этому человеку ты сообщил, что сотрудник молчит по делу (silence_to_decide), и он ответил: «напомни ещё» — "
          "choice=remind (напомнишь сейчас и снова скажешь, если молчание продолжится); «займусь сам», «сам позвоню», "
          "«разберусь» — choice=self (ты больше не напоминаешь, дело у него); «отмени», «не надо» — choice=cancel. "
          "Если таких дел несколько и неясно, о каком речь, спроси",
          '{"type":"silence_choice","case_id":ID,"choice":"remind|self|cancel"}',
          {"case_id": _int("ID дела из silence_to_decide"),
           "choice": _str("remind — напомнить ещё раз, self — займусь сам, cancel — отменить дело",
                          ("remind", "self", "cancel"))},
          ("case_id", "choice")),
    Skill("make_document", "Документ по шаблону", "Заполнить шаблон из панели (письмо, акт, служебку): черновик — на "
                                                   "проверку, после «ок» — сохранить или отправить",
          "человек просит подготовить документ (письмо, акт, служебку, заявление…), а в document_templates есть "
          "подходящий шаблон (смотри title и when). В values дай значение для КАЖДОГО поля из fields шаблона (ключ — "
          "имя поля в точности как в шаблоне, hint — что в нём): бери из сообщения, разговора, known_facts и team, "
          "даты пиши как в документах (14.11.2025), ничего не выдумывай. Если какого-то поля нет в данных — не делай "
          "make_document, а задай один короткий вопрос о недостающем. send_to — ID сотрудника из team, если человек "
          "просит отправить документ ему (иначе null: документ сохранится в библиотеке). Код соберёт черновик и пришлёт "
          "файл после твоего ответа; в reply коротко скажи, что ниже черновик, и попроси проверить: «ок» — сохранишь "
          "(и отправишь send_to), или пусть напишет, что поправить. Если подходящего шаблона нет — так и скажи",
          '{"type":"make_document","template_id":ID из document_templates,"values":{"Поле":"значение",...},'
          '"title":"название документа","send_to":ID сотрудника или null}',
          {"template_id": _int("ID шаблона из document_templates"),
           "values": {"type": "object", "additionalProperties": {"type": "string"},
                      "description": "значение каждого поля шаблона: ключ — имя поля из fields"},
           "title": _str("название документа для имени файла, коротко (например, «Письмо ООО Монолит»)"),
           "send_to": _int("ID сотрудника из team, кому отправить документ после «ок»; не указывай, чтобы только "
                           "сохранить")},
          ("template_id", "values"), modes=True, after_reply=True),
    Skill("confirm_document", "Сохранить документ", "Человек ответил «ок» на черновик документа — он сохраняется и "
                                                    "отправляется",
          "человек ответил на черновик из document_draft: «ок», «да», «всё верно», «отправляй» — ok=true (код сохранит "
          "документ в библиотеке и отправит его send_to, если он указан); «не надо», «отмена» — ok=false. Если человек "
          "просит поправить (другая сумма, дата, получатель, текст), это не confirm_document: дай новый make_document "
          "с тем же template_id и исправленными values и снова попроси проверить",
          '{"type":"confirm_document","draft_id":ID,"ok":true|false}',
          {"draft_id": _int("ID черновика из document_draft"),
           "ok": {"type": "boolean", "description": "true — сохранить (и отправить), false — отменить"}},
          ("draft_id", "ok")),
    Skill("mail_reply", "Ответ на письмо", "Подготовить ответ на письмо из почты компании по словам человека: "
                                           "черновик — на проверку, после «ок» — отправить",
          "человек просит ответить на письмо из mail_letters («ответь им, что…», «напиши, что сроки сдвигаются») или "
          "поправляет черновик из mail_draft («добавь…», «сумма 12 400», «помягче»). mail_id — ID письма из "
          "mail_letters (для поправки — mail_draft.mail_id); points — что ответить или что поправить, своими словами "
          "человека, без выдумок. Код сам напишет письмо в деловом стиле по письму, переписке и базе знаний и пришлёт "
          "черновик после твоего ответа: в reply коротко скажи, что ниже черновик, и попроси проверить — «ок» "
          "отправит его, или пусть напишет, что поправить. Сам текст письма в reply не пиши и не говори, что ответ "
          "ушёл. Если неясно, на какое письмо отвечать, спроси",
          '{"type":"mail_reply","mail_id":ID из mail_letters,"points":"что ответить или поправить, коротко"}',
          {"mail_id": _int("ID письма из mail_letters (или mail_draft.mail_id)"),
           "points": _str("что ответить или что поправить в черновике — словами человека, коротко")},
          ("mail_id",), who="mail", after_reply=True),
    Skill("confirm_mail_reply", "Отправить ответ на письмо", "Человек ответил «ок» на черновик ответа — письмо уходит "
                                                            "через почту компании",
          "человек ответил на черновик из mail_draft: «ок», «да», «отправляй», «всё верно» — ok=true (код отправит "
          "письмо с почты компании и скажет, что ушло); «не надо», «не отвечай», «отмена» — ok=false. Поправка — это "
          "не confirm_mail_reply, а новый mail_reply с тем же mail_id. Пока человек не ответил «ок», не пиши, что "
          "ответ отправлен",
          '{"type":"confirm_mail_reply","draft_id":ID из mail_draft,"ok":true|false}',
          {"draft_id": _int("ID черновика из mail_draft"),
           "ok": {"type": "boolean", "description": "true — отправить, false — не отвечать"}},
          ("draft_id", "ok"), who="mail"),
    Skill("mail_pass", "Передать письмо", "Письмо не по адресу — вернуть руководителю, или передать его коллеге",
          "о письме из mail_letters человек говорит «не моё», «это не ко мне», «не по адресу» — to=null (код вернёт "
          "письмо руководителям на решение и снимет задачи по нему); просят передать письмо коллеге («передай это "
          "письмо Ольге», «пусть этим займётся Виктор») — to=ID сотрудника из team (код перешлёт письмо с вложениями "
          "и поставит задачи по срокам). note — почему, если сказали. remember=true, только если сказали «всегда», "
          "«впредь такие ему» — код запомнит правило для писем этого отправителя",
          '{"type":"mail_pass","mail_id":ID из mail_letters,"to":ID сотрудника из team или null,"note":"почему",'
          '"remember":true|false}',
          {"mail_id": _int("ID письма из mail_letters"),
           "to": _int("ID сотрудника из team, кому передать; не указывай, если письмо просто «не моё»"),
           "note": _str("почему, коротко, если сказали"),
           "remember": {"type": "boolean", "description": "true — запомнить: письма этого отправителя всегда ему"}},
          ("mail_id",), who="mail"),
    Skill("sysai_change", "Изменить SYSAI", "Только директор: поправить карточку сотрудника, характер и модели "
          "ИИ-сотрудницы, название компании, общую память",
          "директор просит изменить что-то в самом SYSAI: карточку сотрудника (employee_field: position, "
          "responsibilities, competencies, context, communication_style, address_as, address_form), характер "
          "(character: warmth, energy, emoji, humor, formality, initiative — числа 1..5, about — текст, sample — "
          "образец переписки, в духе которой ей общаться), уровни моделей "
          "(tiers: base, max — free|light|medium|high), саму модель уровня (model: field free|light|medium|high, "
          "value — идентификатор OpenRouter), название компании (company_name) или общий факт в память "
          "(memory). Никто, кроме директора, такого просить не может",
          '{"type":"sysai_change","area":"employee|character|tiers|model|company|memory","employee_id":ID или null,'
          '"field":"имя поля","value":"новое значение"}',
          {"area": _str("что меняется", ("employee", "character", "tiers", "model", "company", "memory")),
           "employee_id": _int("ID сотрудника из team (только для area=employee)"),
           "field": _str("поле: для employee — position, responsibilities, competencies, context, "
                         "communication_style, address_as, address_form; для character — warmth, energy, emoji, "
                         "humor, formality, initiative, about, sample; для tiers — base или max; для model — уровень"),
           "value": _str("новое значение")},
          ("area", "value"), who="director"),
    Skill("add_employee", "Добавить сотрудника", "Завести человека в справочнике",
          "директор или проверяющий просит добавить (создать) сотрудника или пользователя в справочник",
          '{"type":"add_employee","name":"имя и фамилия","telegram":"@имя, +телефон или пусто","position":"должность"}',
          {"name": _str("имя и фамилия"), "telegram": _str("@имя, +телефон или ID, если назвали"),
           "position": _str("должность, если назвали")},
          ("name",), who="leader"),
    Skill("set_access", "Права доступа", "Выдать или забрать доступ; сотрудник просит доступ себе — решает проверяющий",
          "руководитель просит дать или забрать доступ; или сам человек пишет, что у него нет доступа (тогда "
          "employee_id — он сам, level full или observer: код спросит проверяющего и напишет после решения). Уровни: "
          "employee — свои задачи, full — полный доступ, observer — только видеть, reviewer — проверяющий",
          '{"type":"set_access","employee_id":ID,"level":"employee|full|observer|reviewer",'
          '"order_scope":"self|department|all или null"}',
          {"employee_id": _int("ID сотрудника"),
           "level": _str("уровень", ("employee", "full", "observer", "reviewer")),
           "order_scope": _str("кому может поручать", ("self", "department", "all"))},
          ("employee_id", "level"), who="order"),
    Skill("set_skill", "Включить или выключить навык", "Только директор: функции ИИ-сотрудницы для всех или одного",
          "директор просит включить или выключить какую-то твою функцию (для всех или для одного человека)",
          '{"type":"set_skill","skill":"имя навыка","on":true|false,"employee_id":ID или null}',
          {"skill": _str("имя навыка"), "on": {"type": "boolean"},
           "employee_id": _int("ID сотрудника; не указывай, если для всех")},
          ("skill", "on"), who="director"),
    Skill("invite_user", "Вход в кабинет", "Только директор: завести вход в кабинет, пароль уходит сотруднику в Telegram",
          "директор просит дать человеку вход (логин и пароль) в кабинет SYSAI. Пароль придумает и отправит код — "
          "ты его не знаешь и не пишешь",
          '{"type":"invite_user","employee_id":ID,"username":"логин латиницей"}',
          {"employee_id": _int("ID сотрудника"), "username": _str("логин латиницей")},
          ("employee_id", "username"), who="director"),
    Skill("send_document", "Переслать документ из библиотеки", "Отправить сохранённый файл; себе — с одобрения "
                                                               "проверяющего",
          "нужен сохранённый ранее документ (договор, акт, регламент): query — слова из названия; to — кому (не "
          "указывай, если самому пишущему). Сотрудник получает файл после одобрения проверяющего",
          '{"type":"send_document","query":"слова из названия","document_id":ID или null,"to":ID сотрудника или null}',
          {"query": _str("слова из названия файла"), "document_id": _int("ID файла, если известен"),
           "to": _int("ID получателя; не указывай, если самому пишущему")},
          ("query",), who="order"),
    Skill("post_story", "История в Telegram", "Опубликовать историю от аккаунта ИИ-сотрудницы",
          "руководитель просит выложить историю в Telegram; text — готовый короткий текст без личных и рабочих тайн",
          '{"type":"post_story","text":"текст истории"}',
          {"text": _str("текст истории, до 900 символов")},
          ("text",), who="leader"),
)}

MEMORY_TOOL = {"type": "function", "function": {
    "name": "update_memory",
    "description": "Ты узнал что-то новое о человеке, его манере или работе: сохрани обновлённый портрет "
                   "(до 1500 символов, сохрани важное из прошлого). Не вызывай, если нового нет.",
    "parameters": {"type": "object", "properties": {"summary": _str("обновлённый портрет человека")},
                   "required": ["summary"]}}}
# Not a skill: the model looks through the whole history of the chat and answers with what was found (agent._decide).
RECALL_TOOL = {"type": "function", "function": {
    "name": "recall_conversation",
    "description": "Вспомнить: найти в полной истории этого чата старые сообщения по словам, когда нужного нет в "
                   "history, dialog_memory и from_earlier. Найденное придёт результатом функции, после этого ответь.",
    "parameters": {"type": "object", "properties": {"query": _str("что искать: ключевые слова, названия, номера")},
                   "required": ["query"]}}}


# ----------------------------------------------------------------------------- who and how
def switched_off() -> set:
    """The skills turned off on the Skills page: nobody gets them, the director included."""
    stored = settings_store.get("agent_skills_off") or []
    return {str(x) for x in stored if str(x) in SKILLS} if isinstance(stored, (list, tuple)) else set()


def limits() -> dict:
    """Skill -> leaders | director: who may use it, narrowed on the Skills page."""
    stored = settings_store.get("agent_skill_who") or {}
    stored = stored if isinstance(stored, dict) else {}
    return {name: value for name, value in stored.items() if name in SKILLS and value in LIMITS}


def why_not(name: str, person: Person) -> str:
    """Why this person may not use the skill now ("" = they may): the Skills page, then the employee card."""
    main = PAIRED.get(name, name)
    if person.switches:
        if main in switched_off():
            return "этот навык выключен на странице «Навыки»"
        limit = limits().get(main)
        if limit == "director" and not person.director:
            return "этот навык на странице «Навыки» оставлен только директору"
        if limit == "leaders" and not person.leader:
            return "этот навык на странице «Навыки» оставлен только руководителям"
    if person.skills is None or person.director or main in person.skills:
        return ""
    return "этот навык для этого человека выключен в его карточке"


def allowed_skill(name: str, person: Person) -> bool:
    """The Skills page and the employee card may turn skills off (None in the card: everything the level allows)."""
    return not why_not(name, person)


def available(skill: Skill, person: Person) -> bool:
    if not allowed_skill(skill.name, person):
        return False
    if skill.who == "order":
        return person.employee is not None or person.order_scope != "self"
    if skill.who == "employee":
        return person.employee is not None
    if skill.who == "full":
        return bool(person.full)
    if skill.who == "reviewer":
        return bool(person.reviewer)
    if skill.who == "assign":
        return bool(person.reviewer and person.full)
    if skill.who == "leader":
        return person.leader
    if skill.who == "director":  # changing SYSAI itself: the director (or an admin) and nobody else
        return bool(person.director)
    if skill.who == "mail":  # the letters of the company box (mail_route.py, mail_reply.py)
        return (person.employee is not None or person.full) and (not person.switches
                                                                 or bool(settings_store.get("mail_enabled")))
    return True


def modes() -> dict:
    """The mode of every skill that may need an approval (the director sets them on the Skills page)."""
    stored = settings_store.get("agent_skill_modes") or {}
    stored = stored if isinstance(stored, dict) else {}
    return {name: (stored.get(name) if stored.get(name) in MODES else "auto") for name, s in SKILLS.items() if s.modes}


def mode_for(name: str, person: Person) -> str:
    """The mode of the Skills page for a safe action (risk): what a leader asks for is never sent for approval."""
    if person.leader:
        return "auto"
    return modes().get(name, "auto")


# ----------------------------------------------------------------------------- what is important (the code decides)
# Safe: the person's own things, and the skills that already wait for a «да» / «ок» of their own (an order is retold
# and starts on confirm_order, a document and a letter are shown as a draft first).
SAFE = {"note", "set_deadline", "task_status", "ask_reviewer", "silence_choice", "order", "confirm_order",
        "make_document", "confirm_document", "mail_reply", "confirm_mail_reply"}
# Always important: many people at once, files and data about people, the settings of SYSAI.
IMPORTANT = {"notify_panel", "approve_meeting", "deliver_files", "team_report", "meeting_alert_switch", "meeting_alert_edit"}
# The director's requests run at once; only what reaches many people at once is retold first: a protocol to everybody,
# a meeting alert switched on or changed (the incident of «Сияй»: the whole company got «meeting!» at once), and a mass
# reminder (to all, to the reviewers, or to many people) — see director_confirms().
DIRECTOR_CONFIRMS = {"approve_meeting", "meeting_alert_switch", "meeting_alert_edit"}
# The leaders' answers to what the assistant brought them (a question, a case, a protocol, a task without an
# executor): the decision itself, done at once. Sending a protocol to everybody is still a mass message («да»).
DECISIONS = {"reject_meeting", "approve_case", "cancel_case", "relay_answer", "assign_task", "mail_pass"}
# The reviewers' own work: they confirm it themselves (with «да»), it does not go up to the director.
REVIEWER_DUTIES = DECISIONS | {"approve_meeting"}


def mass_threshold() -> int:
    try:
        return max(2, int(settings_store.get("mass_threshold") or 3))
    except (TypeError, ValueError):
        return 3


def remind_count(to, chat: str = "", sender: dict | None = None) -> int:
    """How many people a reminder reaches (the same list the code writes to)."""
    if to == "me":
        return 1
    with SessionLocal() as s:
        return len(reminders.recipients_for(s, to, chat, sender))


def risk(action: dict, person: Person, chat: str = "", sender: dict | None = None) -> str:
    """safe | touches (another person) | important (many people, files, data about people, the settings of SYSAI).
    The code decides it from the action, not the model: a mass message «now» can never pass as a small thing."""
    kind = action.get("type")
    if kind in SAFE:
        return "safe"
    if kind in IMPORTANT:
        return "important"
    if kind == "remind":
        to = action.get("to")
        if to == "me":
            return "safe"
        if to in ("all", "reviewers"):
            return "important"
        count = remind_count(to, chat, sender) if chat else len(to or [])
        if count >= mass_threshold() or (count > 1 and not action.get("at")):
            return "important"
        return "touches"
    if kind == "edit_task":  # one's own task (date, wording, details) is one's own business; anything else touches
        if person.employee_id is None or action.get("to") not in (None, person.employee_id):
            return "touches"
        with SessionLocal() as s:
            row = s.get(Task, action.get("task_id")) if isinstance(action.get("task_id"), int) else None
            return "safe" if row is not None and row.assignee_id == person.employee_id else "touches"
    if kind == "mail_pass" and action.get("to") in (None, person.employee_id):
        return "safe"  # «не моё»: the letter goes back to the leader, nobody else is written to
    if kind == "cancel_reminder":
        with SessionLocal() as s:
            row = s.get(Reminder, action.get("reminder_id")) if isinstance(action.get("reminder_id"), int) else None
            mine = row is not None and person.employee_id is not None and all(
                p.get("employee_id") == person.employee_id for p in (row.recipients or []))
        return "safe" if mine else "touches"
    return "touches"


def director_confirms(action: dict, chat: str = "", sender: dict | None = None) -> bool:
    """Is this request of the director a message to many people at once (retold first, done on his «да»)?"""
    kind = action.get("type")
    if kind in DIRECTOR_CONFIRMS:
        return True
    if kind != "remind" or action.get("to") == "me":
        return False
    to = action.get("to")
    if to in ("all", "reviewers"):
        return True
    count = remind_count(to, chat, sender) if chat else len(to or [])
    return count >= mass_threshold() or (count > 1 and (action.get("now") or not action.get("at")))


def route(action: dict, person: Person, chat: str = "", sender: dict | None = None) -> str:
    """auto (at once) | confirm (retold by the code, done on the person's own «да») | reviewers | commanders (a case
    that waits for their approval). The director's word is enough: what he asks is done at once, without «скажите да»;
    only a message to many people at once is retold first. The reviewers confirm their own work and send anything else
    important up; everybody else goes through the reviewers."""
    if action.get("type") == "notify_panel":
        return "confirm" if person.leader and allowed_skill("notify_panel", person) else "reviewers"
    level = risk(action, person, chat, sender)
    if level == "safe" or (action.get("type") in DECISIONS and person.leader):
        return "auto"
    if person.director:
        return "confirm" if director_confirms(action, chat, sender) else "auto"
    if person.commander:
        return "confirm"
    if person.reviewer:
        # Broadcast control belongs to director, admins and reviewers. This does not
        # grant reviewers access to credentials or unrelated settings/personal data.
        broadcast = action.get("type") in {"remind", "meeting_alert_switch", "meeting_alert_edit"}
        return "confirm" if level == "touches" or action.get("type") in REVIEWER_DUTIES or broadcast else "commanders"
    return "reviewers"


IMPORTANT_DIRECTOR = ("Это директор: его просьбы ты выполняешь сразу, без «скажите да» и без пересказа — просто делай "
                      "действием и коротко скажи, что сделала. Только то, что разом уйдёт многим людям (рассылка "
                      "протокола, напоминание всем или многим, включение и правка уведомлений о совещаниях), код сам "
                      "перескажет и сделает после его «да» — в этом случае не пиши, что уже сделала. Если чего-то не "
                      "хватает, спроси одно, самое важное.")
IMPORTANT_COMMANDER = ("Важное (напоминание или сообщение другим людям, рассылка, пересылка файлов, отчёт о людях, "
                       "одобрение протокола, настройки SYSAI) код не делает сразу: он сам перескажет человеку кому, что и "
                       "когда и сделает только после его «да». Поэтому в reply не пиши, что уже сделала или отправила, и "
                       "не спрашивай «делаю?» сама — пересказ напишет код.")
IMPORTANT_REVIEWER = ("Твою собственную работу проверяющего (одобрить или отклонить протокол и дело, передать ответ, назначить "
                      "исполнителя), рассылку напоминаний и уведомления о совещаниях код перескажет и сделает после «да». Другое важное "
                      "(файлы, отчёт о людях, прочие настройки SYSAI) по просьбе проверяющего решает админ: "
                      "код передаст ему сам. Директора не беспокоим — он напишет сам, если ему это нужно. В reply не "
                      "пиши, что уже сделала.")
IMPORTANT_OTHERS = ("Ты свободно разговариваешь с этим человеком и сразу делаешь только его собственные мелочи (свои задачи, "
                    "сроки, заметки, напоминание себе, вопрос проверяющему). Всё, что касается других людей или важно "
                    "(напомнить или написать другим, файлы, отчёты, настройки SYSAI, чужие личные данные), код передаст "
                    "проверяющему: в reply скажи, что передала проверяющему и напишешь, когда он решит. Не обещай, что "
                    "сделаешь сама.")


def approval_hint(person: Person) -> dict:
    """For the model: what happens to this person's important requests, and which skills wait for the director."""
    if person.director:
        return {"important_requests": IMPORTANT_DIRECTOR}
    if person.commander:
        return {"important_requests": IMPORTANT_COMMANDER}
    if person.reviewer:
        return {"important_requests": IMPORTANT_REVIEWER}
    out = {"important_requests": IMPORTANT_OTHERS}
    waiting = {name: ("с одобрением руководителя" if mode == "approve" else "только предложение руководителю")
               for name, mode in modes().items() if mode != "auto" and available(SKILLS[name], person)}
    if waiting:
        out["skills_with_approval"] = waiting
    return out


def transport() -> str:
    value = settings_store.get("agent_transport")
    return value if value in TRANSPORTS else "json"


# ----------------------------------------------------------------------------- what the model reads
def json_help() -> str:
    """The skills in the JSON answer: the form of each action and when to use it."""
    return "".join(f"{s.template}: {s.when}; " for s in SKILLS.values())


def tools(person: Person) -> list:
    """Function definitions for OpenRouter: only the skills this person may ask for, plus the memory."""
    out = []
    for skill in SKILLS.values():
        if not available(skill, person):
            continue
        out.append({"type": "function", "function": {
            "name": skill.name, "description": f"{skill.title}. Когда: {skill.when}.",
            "parameters": {"type": "object", "properties": skill.params, "required": list(skill.required)}}})
    out.append(MEMORY_TOOL)
    return out


_INT_FIELDS = ("task_id", "employee_id", "question_id", "meeting_id", "reminder_id", "case_id", "order_id",
               "template_id", "draft_id", "mail_id", "alert_id", "lead_minutes", "document_id")


def _as_int(value):
    if isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().lstrip("#").isdigit():
        return int(value.strip().lstrip("#"))
    return value


def normalize(action: dict) -> dict:
    """IDs that came as text ("12"), the list form of `remind.to` from a function call, an empty time."""
    out = dict(action)
    for key in _INT_FIELDS:
        if key in out:
            out[key] = _as_int(out[key])
    kind = out.get("type")
    if kind == "send_document" and "to" in out:
        out["to"] = _as_int(out["to"])
    if kind == "deliver_files":
        out["to"] = _as_int(out.get("to"))
        if isinstance(out.get("document_ids"), list):
            out["document_ids"] = [_as_int(x) for x in out["document_ids"]]
    elif kind == "assign_task":
        out["to"] = "assistant" if str(out.get("to") or "").strip().lower() == "assistant" else _as_int(out.get("to"))
    elif kind == "edit_task":
        out["to"] = None if out.get("to") in (None, "", 0, "null") else _as_int(out.get("to"))
        for key in ("deadline", "title", "details", "message"):
            if out.get(key) in ("", "null"):
                out[key] = None
    elif kind == "team_report":
        scope = out.get("scope")
        out["scope"] = "all" if scope in (None, "") or str(scope).strip().lower() == "all" else _as_int(scope)
    elif kind == "order":
        to = out.get("to")
        out["to"] = "me" if str(to or "").strip().lower() in ("me", "себе", "self") else _as_int(to)
        out["kind"] = str(out.get("kind") or "task").strip().lower()
        if "forward_to" in out:
            out["forward_to"] = None if out["forward_to"] in (None, "", 0, "null") else _as_int(out["forward_to"])
        if out.get("deadline") in ("", "null"):
            out["deadline"] = None
    elif kind in ("confirm_order", "confirm_document", "confirm_mail_reply"):
        ok = out.get("ok")
        if isinstance(ok, str):
            out["ok"] = {"true": True, "false": False, "да": True, "нет": False}.get(ok.strip().lower(), ok)
    elif kind == "make_document":
        values = out.get("values")
        if isinstance(values, str):
            try:
                values = json.loads(values)
            except json.JSONDecodeError:
                pass
        if isinstance(values, dict):
            out["values"] = {" ".join(str(k).split()): ("" if v is None else str(v).strip()) for k, v in values.items()}
        else:
            out["values"] = values
        to = out.get("send_to")
        out["send_to"] = None if to in (None, "", 0, "null", "none") else _as_int(to)
    elif kind == "mail_pass":
        to = out.get("to")
        out["to"] = None if to in (None, "", 0, "null", "none") else _as_int(to)
        remember = out.get("remember")
        if isinstance(remember, str):
            out["remember"] = remember.strip().lower() in ("true", "да", "1")
    elif kind == "mail_reply":
        out["points"] = " ".join(str(out.get("points") or "").split())
    elif kind == "remind":
        people = out.pop("people", None)
        if out.get("to") == "people":
            out["to"] = [_as_int(x) for x in people] if isinstance(people, list) else people
        elif isinstance(out.get("to"), list):
            out["to"] = [_as_int(x) for x in out["to"]]
        if out.get("at") == "":
            out["at"] = None
    return out


def personal(action: dict, person: Person) -> dict:
    """An order to the person's own employee ID is an order to themselves ("me")."""
    if action.get("type") == "order" and person.employee_id is not None and action.get("to") == person.employee_id:
        return {**action, "to": "me"}
    return action


def from_calls(calls: list) -> tuple:
    """(actions, memory) from the function calls of one answer."""
    actions, memory = [], ""
    for call in calls or []:
        name = str(call.get("name") or "")
        raw = call.get("arguments")
        try:
            args = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw if isinstance(raw, dict) else {})
        except json.JSONDecodeError:
            actions.append({"type": name, "_error": "аргументы не в формате JSON"})
            continue
        if not isinstance(args, dict):
            actions.append({"type": name, "_error": "аргументы должны быть объектом"})
            continue
        if name == "update_memory":
            memory = str(args.get("summary") or "").strip()
            continue
        args.pop("type", None)
        actions.append(normalize({"type": name, **args}))
    return actions, memory


# ----------------------------------------------------------------------------- checking a call (no database here)
def _known_task_ids(ctx: dict, *, own_only: bool = False) -> set:
    ids = {t["id"] for t in (ctx.get("employee") or {}).get("tasks", [])}
    if not own_only:
        for person in ctx.get("team", []):
            ids |= {t["id"] for t in person["open_tasks"]}
        ids |= {t["id"] for t in ctx.get("unassigned_tasks", [])}
    return ids


def check(action: dict, ctx: dict, person: Person, approvers=None) -> str:
    """An error text, or "" when the action may run. `approvers` replaces the setting (the checking dialogs)."""
    employee, reviewer, full = person.employee, person.reviewer, person.full
    approvers = list(settings_store.get("approver_chat_ids") or []) if approvers is None else list(approvers)
    kind = action.get("type")
    if action.get("_error"):
        return f"{kind}: {action['_error']}"
    if kind in SKILLS and why_not(kind, person):
        return f"{kind}: {why_not(kind, person)}"
    if kind in siyai_admin.KINDS:
        return siyai_admin.check(action, person)
    if kind == "notify_panel":
        ids = action.get("recipient_ids")
        known = {p["id"] for p in ctx.get("panel_users", [])}
        if not person.leader or not isinstance(ids, list) or not ids or len(ids) > 100:
            return "notify_panel: укажите адресатов из panel_users"
        if any(type(i) is not int or i not in known for i in ids):
            return "notify_panel: неизвестный адресат, уточните учётную запись"
        if not isinstance(action.get("title"), str) or not 1 <= len(action["title"].strip()) <= 120:
            return "notify_panel: нужен заголовок до 120 символов"
        if not isinstance(action.get("body"), str) or not 1 <= len(action["body"].strip()) <= 4000:
            return "notify_panel: нужен текст до 4000 символов"
        return ""
    if kind == "sysai_change":
        return sysai_change_error(action, person)
    if kind == "set_deadline":
        if employee is None:
            return "set_deadline доступно только сотруднику"
        ids = {t["id"] for t in ctx["employee"]["tasks"] if t["can_set_deadline"]}
        if action.get("task_id") not in ids:
            return "set_deadline: задача не найдена среди задач без срока"
        try:
            date = dt.date.fromisoformat(str(action.get("date")))
        except ValueError:
            return "set_deadline: дата должна быть в формате ГГГГ-ММ-ДД"
        return "" if date >= deadlines.today() else "set_deadline: дата уже прошла"
    if kind == "task_status":
        if action.get("status") not in ("in_progress", "done", "blocked"):
            return "task_status: статус in_progress, done или blocked"
        ids = _known_task_ids(ctx, own_only=not full)
        return "" if action.get("task_id") in ids else "task_status: задача не найдена среди доступных"
    if kind == "note":
        if not str(action.get("text") or "").strip():
            return "note: нужен text"
        if action.get("kind", "fact") not in ("fact", "status", "commitment", "done"):
            return "note: kind fact, status, commitment или done"
        employee_id = action.get("employee_id")
        if employee is not None and not full:
            if employee_id not in (None, employee.id):
                return "note: сотрудник может писать заметки только о себе"
            if action.get("task_id") is not None and action["task_id"] not in _known_task_ids(ctx, own_only=True):
                return "note: задача не найдена среди задач сотрудника"
        elif employee_id is not None and employee_id not in {p["id"] for p in ctx.get("team", [])}:
            return "note: сотрудник не найден в команде"
        return ""
    if kind == "ask_reviewer":
        if employee is None:
            return "ask_reviewer доступно только сотруднику"
        if not approvers:
            return "ask_reviewer: проверяющие не указаны в настройках"
        if not str(action.get("message") or "").strip() or not str(action.get("question") or "").strip():
            return "ask_reviewer: нужны question и message"
        task_ids = {t["id"] for t in ctx["employee"]["tasks"]}
        if action.get("task_id") is not None and action.get("task_id") not in task_ids:
            return "ask_reviewer: задача не найдена среди задач сотрудника"
        return "" if task_ids else "ask_reviewer: у сотрудника нет задач, вопрос не к чему привязать"
    if kind == "need":
        if not str(action.get("what") or "").strip():
            return "need: нужен what — что именно нужно (подписка, доступ, закупка)"
        if len(str(action.get("details") or "").strip()) < 8:
            return ("need: сначала уточни у человека, что именно нужно, зачем и к какому сроку, и запиши его слова в "
                    "details; не выдумывай за него")
        if action.get("person_id") is not None and action["person_id"] not in {p["id"] for p in ctx.get("team", [])}:
            return "need: сотрудник не найден в команде"
        return ""
    if kind == "relay_answer":
        if not reviewer:
            return "relay_answer доступно только проверяющему"
        if action.get("question_id") not in {q["id"] for q in ctx.get("open_questions_from_employees", [])}:
            return "relay_answer: вопрос не найден среди открытых"
        return "" if str(action.get("message") or "").strip() else "relay_answer: нужен message"
    if kind in ("approve_meeting", "reject_meeting"):
        if not reviewer:
            return f"{kind} доступно только проверяющему"
        ids = {m["id"] for m in ctx.get("meetings_awaiting_approval", [])}
        return "" if action.get("meeting_id") in ids else f"{kind}: совещание не ждёт проверки"
    if kind == "edit_task":
        return _check_edit(action, ctx, person)
    if kind == "assign_task":
        if not (reviewer and full):
            return "assign_task доступно только проверяющему"
        task = next((t for t in ctx.get("unassigned_tasks", []) if t["id"] == action.get("task_id")), None)
        if task is None:
            task = next((t for p in ctx.get("team", []) for t in p["open_tasks"] if t["id"] == action.get("task_id")), None)
        again = next((t for t in ctx.get("assistant_tasks", []) if t["id"] == action.get("task_id")
                      and t["status"] in ("assistant_failed", "assistant_done")), None)
        if task is None and again is None:
            return "assign_task: задача не найдена среди доступных"
        target = action.get("to")
        if target != "assistant" and target not in {p["id"] for p in ctx.get("team", [])}:
            return 'assign_task: to должен быть ID сотрудника из команды или "assistant"'
        if target != "assistant" and task is not None and task.get("status") in ("sent", "in_progress", "blocked",
                                                                                 "awaiting_deadline") \
                and not str(action.get("message") or "").strip():
            return "assign_task: совещание уже отправлено, нужен message сотруднику"
        return ""
    if kind == "remind":
        if not str(action.get("topic") or "").strip():
            return "remind: нужен topic (о чём напомнить)"
        if action.get("meeting") not in (None, True, False):
            return "remind: meeting это true или false"
        to = action.get("to")
        if to != "me":
            if person.broadcast_scope == "self":
                return 'remind: сотрудник может попросить напомнить только себе (to: "me")'
            team = {p["id"]: p for p in ctx.get("broadcast_people", ctx.get("team", []))}
            if person.broadcast_scope == "department" and not _in_team(to, person.team):
                return "remind: этот человек напоминает только людям своего отдела (to — список ID из team)"
            if to == "all":
                if not any(p.get("reachable") for p in team.values()):
                    return "remind: ни у кого из сотрудников нет Telegram-контакта в справочнике"
            elif to == "reviewers":
                if not approvers:
                    return "remind: проверяющие не указаны в настройках"
            elif isinstance(to, list) and to and all(isinstance(x, int) and not isinstance(x, bool) for x in to):
                missing = [x for x in to if x not in team]
                if missing:
                    return f"remind: сотрудники {missing} не найдены в команде"
                silent = [team[x]["name"] for x in to if not team[x].get("reachable")]
                if silent:
                    return f"remind: у {', '.join(silent)} нет Telegram-контакта в справочнике, написать нельзя"
            else:
                return 'remind: to это "me", "all", "reviewers" или список ID сотрудников'
        if to != "me" and not str(action.get("at") or "").strip() and action.get("now") is not True:
            return ("remind: не указано время. Спроси человека, когда напомнить, и не давай remind, пока он не "
                    "ответит; now=true — только если он прямо сказал «сейчас» или «сразу». Если он просит включить или "
                    "настроить напоминание о совещании из панели — это meeting_alert_switch / meeting_alert_edit")
        try:
            reminders.parse_when(action.get("at"))
        except reminders.WhenError as exc:
            return f"remind: {exc}"
        return ""
    if kind == "cancel_reminder":
        ids = {r["id"] for r in ctx.get("reminders_pending", [])}
        return "" if action.get("reminder_id") in ids else "cancel_reminder: напоминание не найдено среди ожидающих"
    if kind in ("approve_case", "cancel_case"):
        if not reviewer:
            return f"{kind} доступно только руководителю"
        ids = {c["id"] for c in ctx.get("cases_awaiting_decision", [])}
        if kind == "cancel_case":
            return "" if isinstance(action.get("case_id"), int) else "cancel_case: укажи case_id"
        return "" if action.get("case_id") in ids else "approve_case: дело не найдено среди ждущих решения"
    if kind == "deliver_files":
        if not full:
            return "deliver_files доступно только проверяющему и людям с полным доступом"
        team = {p["id"]: p for p in ctx.get("team", [])}
        if action.get("to") not in team:
            return "deliver_files: to должен быть ID сотрудника из команды"
        if not team[action["to"]].get("reachable"):
            return f"deliver_files: у {team[action['to']]['name']} нет Telegram-контакта в справочнике"
        ids = action.get("document_ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(x, int) and not isinstance(x, bool) for x in ids):
            return "deliver_files: document_ids — непустой список ID файлов"
        known = {d["id"] for d in ctx.get("recent_files", [])}
        known |= {d.get("document_id") for d in ctx.get("files_received", []) if isinstance(d, dict)}
        if isinstance(ctx.get("file_received"), dict):
            known.add(ctx["file_received"].get("document_id"))
        missing = [x for x in ids if x not in known]
        if missing:
            return f"deliver_files: файлы {missing[:5]} не найдены среди присланных этим человеком (recent_files)"
        if len(set(ids)) > cases.MAX_DELIVERY_FILES:
            return f"deliver_files: не больше {cases.MAX_DELIVERY_FILES} файлов за раз"
        if action.get("zip") not in (None, True, False):
            return "deliver_files: zip это true или false"
        return ""
    if kind == "team_report":
        if not full:
            return "team_report доступно только проверяющему и людям с полным доступом"
        scope = action.get("scope")
        return "" if scope == "all" or scope in {p["id"] for p in ctx.get("team", [])} else "team_report: scope all или ID сотрудника"
    if kind == "order":
        return _check_order(action, ctx, person)
    if kind == "silence_choice":
        if action.get("case_id") not in {x.get("case_id") for x in ctx.get("silence_to_decide") or []}:
            return "silence_choice: дело не найдено среди тех, о молчании по которым ты сообщил (silence_to_decide)"
        if action.get("choice") not in ("remind", "self", "cancel"):
            return "silence_choice: choice это remind, self или cancel"
        return ""
    if kind == "make_document":
        return _check_document(action, ctx, person)
    if kind == "confirm_document":
        waiting = ctx.get("document_draft")
        if not isinstance(waiting, dict) or action.get("draft_id") != waiting.get("id"):
            return "confirm_document: черновик не найден среди ждущих ответа (document_draft)"
        if action.get("ok") not in (True, False):
            return "confirm_document: ok это true или false"
        return ""
    if kind == "confirm_order":
        return "confirm_order: подтверждение обрабатывается только по текущему ответу пользователя в чате"
    if kind in ("mail_reply", "confirm_mail_reply", "mail_pass"):
        return _check_mail(action, ctx, person)
    if kind in ("meeting_alert_switch", "meeting_alert_edit"):
        return _check_alert(action, ctx, person)
    return f"неизвестное действие {kind!r}"


def _check_alert(action: dict, ctx: dict, person: Person) -> str:
    kind = action["type"]
    if not person.leader:
        return f"{kind}: напоминания из панели меняют только директор, админ и проверяющие"
    alerts = {a["id"]: a for a in ctx.get("meeting_alerts") or []}
    alert = alerts.get(action.get("alert_id"))
    if alert is None:
        return f"{kind}: напоминание не найдено в meeting_alerts"
    if kind == "meeting_alert_switch":
        if action.get("on") not in (True, False):
            return "meeting_alert_switch: on это true или false"
        if bool(action["on"]) == bool(alert.get("enabled")):
            return (f"meeting_alert_switch: напоминание «{alert.get('title')}» уже "
                    f"{'включено' if alert.get('enabled') else 'выключено'}: так и скажи человеку, ничего не делай")
        return ""
    changes = {k: action.get(k) for k in ("meet_time", "weekdays", "lead_minutes", "people") if action.get(k) is not None}
    if not changes:
        return "meeting_alert_edit: не сказано, что поменять: спроси"
    if "people" in changes:
        team = {p["id"] for p in ctx.get("team", [])}
        if not isinstance(changes["people"], list) or not changes["people"] or any(x not in team for x in changes["people"]):
            return "meeting_alert_edit: people — непустой список ID сотрудников из team"
    try:
        meeting_alerts.clean(_alert_values(alert, changes))
    except meeting_alerts.AlertError as exc:
        return f"meeting_alert_edit: {exc}"
    return ""


def _alert_values(alert: dict, changes: dict) -> dict:
    """The panel form of the alert (meeting_alerts.clean) with the changes asked for."""
    return {"title": alert.get("title"), "details": alert.get("details") or "",
            "meet_time": changes.get("meet_time") or alert.get("meet_time"),
            "lead_minutes": changes.get("lead_minutes") if changes.get("lead_minutes") is not None else alert.get("lead_minutes"),
            "weekdays": changes.get("weekdays") if changes.get("weekdays") is not None else alert.get("weekdays"),
            "once_date": alert.get("once_iso") or "",
            "recipients": changes.get("people") if changes.get("people") is not None else alert.get("recipient_ids")}


def _is_id(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _in_team(to, team) -> bool:
    """A list of employee IDs, all of them people of the team."""
    return isinstance(to, list) and bool(to) and all(_is_id(x) for x in to) and set(to) <= set(team)


def _check_edit(action: dict, ctx: dict, person: Person) -> str:
    """Own tasks: the person changes the date, the wording, the details. Team tasks (and a new executor): only somebody
    who sees the team in the data (full access, the director, a department leader)."""
    own = _known_task_ids(ctx, own_only=True)
    team = _known_task_ids(ctx) - own
    task_id = action.get("task_id")
    if task_id not in own and task_id not in team:
        return "edit_task: задача не найдена среди доступных"
    if not [k for k in ("deadline", "title", "details", "to") if action.get(k) not in (None, "")]:
        return "edit_task: укажите, что поменять (deadline, title, details или to)"
    if action.get("deadline") is not None:
        try:
            day = dt.date.fromisoformat(str(action["deadline"]))
        except ValueError:
            return "edit_task: срок в формате ГГГГ-ММ-ДД"
        if day < dt.date.today() - dt.timedelta(days=1):
            return "edit_task: срок в прошлом"
    if action.get("title") is not None and not 1 <= len(str(action["title"]).strip()) <= 500:
        return "edit_task: суть задачи до 500 символов"
    to = action.get("to")
    if to is not None and to != person.employee_id:
        if to not in {p["id"] for p in ctx.get("team", [])}:
            return "edit_task: новый исполнитель должен быть из team"
        if denied(action, person):
            return "edit_task: передавать задачи этому человеку тебе нельзя"
    if task_id in team and not (person.full or person.director or person.order_scope in ("all", "department")):
        return "edit_task: менять чужие задачи тебе нельзя"
    return ""


def _check_order(action: dict, ctx: dict, person: Person) -> str:
    kind, to, scope = action.get("kind"), action.get("to"), person.order_scope
    if kind not in ORDER_KINDS:
        return "order: kind это task, ask или request"
    if not str(action.get("title") or "").strip():
        return "order: нужен title (что сделать или узнать)"
    team = {p["id"]: p for p in ctx.get("team", []) if isinstance(p, dict)}
    if to == "me":
        if person.employee is None:
            return 'order: "me" только для сотрудника из справочника'
        if kind != "task":
            return "order: себе можно поставить только задачу (kind=task)"
    else:
        if scope == "self":
            return 'order: этот человек может поручать только себе (to: "me")'
        if not _is_id(to) or to not in team:
            return 'order: to должен быть ID сотрудника из team или "me"'
        if scope == "department" and to not in person.team:
            return f"order: {team[to]['name']} не из отдела этого человека, поручать ему он не может"
        if not team[to].get("reachable"):
            return f"order: у {team[to]['name']} нет Telegram-контакта в справочнике, написать нельзя"
    deadline = action.get("deadline")
    if deadline in (None, ""):
        if kind == "task":
            return "order: для задачи нужен срок (deadline); если его не назвали, спроси"
    else:
        try:
            date = dt.date.fromisoformat(str(deadline))
        except ValueError:
            return "order: deadline в формате ГГГГ-ММ-ДД"
        if date < deadlines.today():
            return "order: срок уже прошёл"
    forward = action.get("forward_to")
    if forward is not None:
        if kind != "request":
            return "order: forward_to только для kind=request"
        if not _is_id(forward) or forward not in team:
            return "order: forward_to должен быть ID сотрудника из team"
        if forward == to:
            return "order: документ не пересылают тому, у кого его просят"
        if scope == "department" and forward not in person.team:
            return f"order: {team[forward]['name']} не из отдела этого человека"
        if not team[forward].get("reachable"):
            return f"order: у {team[forward]['name']} нет Telegram-контакта в справочнике"
    return ""


def _check_document(action: dict, ctx: dict, person: Person) -> str:
    templates = {t.get("id"): t for t in ctx.get("document_templates") or [] if isinstance(t, dict)}
    template = templates.get(action.get("template_id"))
    if template is None:
        return "make_document: шаблон не найден среди document_templates"
    values = action.get("values")
    if not isinstance(values, dict):
        return "make_document: values — объект {имя поля: значение}"
    missing = [f["name"] for f in template.get("fields") or [] if not str(values.get(f["name"]) or "").strip()]
    if missing:
        return ("make_document: не хватает полей " + ", ".join(f"«{x}»" for x in missing) + ". Возьми их из сообщения, "
                "разговора или known_facts, а если их там нет — не делай make_document и спроси у человека одним "
                "коротким вопросом")
    to = action.get("send_to")
    if to is None:
        return ""
    team = {p["id"]: p for p in ctx.get("team", []) if isinstance(p, dict)}
    if not team:
        return "make_document: этот человек не отправляет документы коллегам — send_to null, документ сохранится"
    if not _is_id(to) or to not in team:
        return "make_document: send_to должен быть ID сотрудника из team или null"
    if person.order_scope == "department" and to not in person.team:
        return f"make_document: {team[to]['name']} не из отдела этого человека"
    if not team[to].get("reachable"):
        return f"make_document: у {team[to]['name']} нет Telegram-контакта в справочнике"
    return ""


def _check_mail(action: dict, ctx: dict, person: Person) -> str:
    kind = action.get("type")
    letters = {x.get("id"): x for x in ctx.get("mail_letters") or [] if isinstance(x, dict)}
    draft = ctx.get("mail_draft") if isinstance(ctx.get("mail_draft"), dict) else None
    if kind == "confirm_mail_reply":
        if draft is None or action.get("draft_id") != draft.get("id"):
            return "confirm_mail_reply: черновик не найден среди ждущих ответа (mail_draft)"
        if action.get("ok") not in (True, False):
            return "confirm_mail_reply: ok это true или false"
        return ""
    mail_id = action.get("mail_id")
    if kind == "mail_reply":
        if mail_id not in letters and not (draft and mail_id == draft.get("mail_id")):
            return "mail_reply: письмо не найдено среди mail_letters"
        if not ctx.get("mail_can_reply"):
            return ("mail_reply: отправка писем не настроена (в настройках «Секретаря» нет сервера SMTP) — скажи, что ответить "
                    "отсюда пока нельзя")
        if len(str(action.get("points") or "")) > 1500:
            return "mail_reply: points — коротко, до 1500 символов"
        return ""
    if mail_id not in letters:
        return "mail_pass: письмо не найдено среди mail_letters"
    to = action.get("to")
    if to is not None:
        team = {p["id"]: p for p in ctx.get("team", [])}
        if to not in team:
            return "mail_pass: to должен быть ID сотрудника из team или null («не моё»)"
        if not team[to].get("reachable", True):
            return f"mail_pass: у {team[to]['name']} нет Telegram-контакта в справочнике — письмо не дойдёт"
    if action.get("remember") not in (None, True, False):
        return "mail_pass: remember это true или false"
    return ""


def denied(action: dict, person: Person) -> bool:
    """The action needs more than this person is allowed (as opposed to a mistake in the action itself)."""
    kind = action.get("type")
    employee = person.employee
    if kind in SKILLS and not allowed_skill(kind, person):
        return True
    if kind == "notify_panel":
        return not person.leader
    if kind in siyai_admin.KINDS:
        return siyai_admin.denied(action, person)
    if kind == "sysai_change":
        return not person.director
    if kind in ("team_report", "assign_task", "deliver_files"):
        return not person.full
    if kind == "edit_task":
        to = action.get("to")
        if to is None or to == person.employee_id or person.full or person.director:
            return False
        if person.order_scope == "department":
            return to not in person.team
        return person.order_scope == "self"
    if kind == "remind":
        to = action.get("to")
        if to == "me":
            return False
        if person.broadcast_scope == "department":
            return not _in_team(to, person.team)
        return person.broadcast_scope == "self"
    if kind == "order":
        to = action.get("to")
        if to == "me" or (to is not None and to == person.employee_id):
            return False
        if person.order_scope == "department":
            return to not in person.team or (action.get("forward_to") is not None
                                             and action.get("forward_to") not in person.team)
        return person.order_scope == "self"
    if kind == "make_document":
        to = action.get("send_to")
        if to is None or to == person.employee_id:
            return False
        if person.order_scope == "department":
            return to not in person.team
        return person.order_scope == "self"
    if kind == "mail_pass":
        to = action.get("to")
        if to is None or to == person.employee_id or person.full:
            return False
        if person.order_scope == "department":
            return to not in person.team
        return person.order_scope == "self"
    if kind in ("relay_answer", "approve_meeting", "reject_meeting", "approve_case", "cancel_case"):
        return not person.reviewer
    if kind in ("meeting_alert_switch", "meeting_alert_edit"):
        return not person.leader
    if kind == "note":
        return action.get("employee_id") not in (None, employee.id if employee else None) and not person.full
    return False


# ----------------------------------------------------------------------------- carrying it out (short sessions)
def _remember(s, text: str, *, employee_id=None, task_id=None, meeting_id=None, kind="fact", source="conversation", author=""):
    s.add(Note(employee_id=employee_id, task_id=task_id, meeting_id=meeting_id, kind=kind, text=str(text).strip()[:800],
               source=source, author=author[:80]))


def _employee_ref(s, chat: str):
    employee = s.query(Employee).filter_by(telegram_user_id=chat).first()
    return (employee.telegram_chat_id if employee and employee.telegram_chat_id else chat)


def _testing() -> bool:
    from . import config
    return config.TESTING


def _task(s, task_id):
    task = s.get(Task, task_id) if task_id is not None else None
    if task is None:
        raise SkillError("задача не найдена: её удалили или объединили с другой")
    return task


def execute(action: dict, chat: str, employee_id, author: str, sender: dict | None = None, full: bool = False) -> None:
    """Carries out one checked action now."""
    from . import assistant, pipeline
    kind = action["type"]
    if kind == "notify_panel":
        from . import panel_notifications
        key = action.get("_confirmation_key")
        if not key or not str(key).startswith("pending:"):
            raise SkillError("Уведомление требует подтверждения адресатов и текста.")
        try:
            return panel_notifications.create(action.get("recipient_ids"), action.get("title"), action.get("body"),
                                               author=author, key=key, source_chat=chat)
        except ValueError as exc:
            raise SkillError(str(exc)) from exc
    if kind == "sysai_change":
        apply_sysai_change(action, author)
        return
    if kind in siyai_admin.KINDS:
        try:
            siyai_admin.execute(action, chat, author)
        except siyai_admin.AdminError as exc:
            raise SkillError(f"{kind}: {exc}") from exc
        return
    with SessionLocal() as s:
        if kind == "set_deadline":
            task = _task(s, action["task_id"])
            task.deadline, task.deadline_source = dt.date.fromisoformat(action["date"]), "asked"
            if task.status == "awaiting_deadline":
                task.status = "sent"
            if task.bitrix_task_id:
                try:
                    bitrix.update_deadline(task)
                except Exception as exc:  # noqa: BLE001
                    log.warning("bitrix update failed: %s", exc)
            _remember(s, f"Срок по задаче «{task.title}»: {action['date']}", employee_id=task.assignee_id, task_id=task.id,
                      kind="commitment", author=author)
            s.commit()
        elif kind == "task_status":
            task = _task(s, action["task_id"])
            task.status = action["status"]
            note = str(action.get("note") or "").strip()
            label = {"in_progress": "в работе", "done": "выполнена", "blocked": "заблокирована"}[action["status"]]
            _remember(s, f"Задача «{task.title}»: {label}" + (f". {note}" if note else ""), employee_id=task.assignee_id,
                      task_id=task.id, kind="done" if action["status"] == "done" else "status", author=author)
            s.commit()
            cases.task_reported(task.id, action["status"], note, author)  # an order from the chat hears of it
        elif kind == "note":
            target = action.get("employee_id") if action.get("employee_id") is not None else employee_id
            _remember(s, action["text"], employee_id=target, task_id=action.get("task_id"),
                      kind=action.get("kind", "fact"), author=author)
            s.commit()
        elif kind == "ask_reviewer":
            task = s.get(Task, action["task_id"]) if action.get("task_id") is not None else None
            latest = s.query(Task).filter(Task.assignee_id == employee_id).order_by(Task.id.desc()).first()
            meeting_id = task.meeting_id if task else (latest.meeting_id if latest else None)
            s.add(ConversationEscalation(meeting_id=meeting_id, task_id=task.id if task else None, chat_id=chat,
                                         reason=str(action["question"]).strip()[:1000], status="open"))
            _remember(s, f"Вопрос проверяющему: {str(action['question']).strip()}", employee_id=employee_id,
                      task_id=task.id if task else None, kind="status", source="system", author=author)
            s.commit()
            delivered = 0
            for ref in settings_store.get("approver_chat_ids") or []:
                try:
                    userbot.send_message(ref, str(action["message"]).strip())
                    delivered += 1
                except Exception as exc:  # noqa: BLE001
                    log.warning("question for reviewer %s not delivered: %s", ref, exc)
            if not delivered:
                raise SkillError("вопрос не дошёл ни до одного проверяющего")
        elif kind == "need":
            from . import needs
            result = needs.ask(s, action, employee_id, author)
            _remember(s, needs.note_text(action, author), employee_id=None, kind="company", source="conversation",
                      author=author)
            s.commit()
            action["_recap"] = needs.done_text(result, action)
        elif kind == "relay_answer":
            question = s.get(ConversationEscalation, action["question_id"])
            if question is None:
                raise SkillError("вопрос сотрудника не найден")
            target = _employee_ref(s, question.chat_id)
            employee_chat = question.chat_id
            text = str(action["message"]).strip()
            sent = userbot.send_message(target, text, answering=True)  # the answer the employee is waiting for
            s.add(ConversationMessage(chat_id=employee_chat, message_id=sent["message_id"], role="assistant",
                                      status="agent_done", text=text[:4000], result={}))
            question.status = "resolved"
            _remember(s, f"Ответ проверяющего на вопрос «{question.reason[:120]}»: {text}", employee_id=employee_id,
                      kind="status", source="system", author=author)
            s.commit()
        elif kind in ("approve_meeting", "reject_meeting"):
            meeting = s.get(Meeting, action["meeting_id"])
            if meeting is None:
                raise SkillError("совещание не найдено")
            revision = int((meeting.options or {}).get("approval_revision", 1))
            meeting_id = meeting.id
            s.commit()
            if kind == "approve_meeting":
                if not pipeline.submit_deliver(meeting_id, allowed=("awaiting_approval",), revision=revision):
                    raise SkillError("совещание уже обработано")
            else:
                pipeline.reject(meeting_id, revision=revision)
        elif kind == "remind":
            people = reminders.recipients_for(s, action["to"], chat, sender)
            if not people:
                raise SkillError("некому напоминать: у адресатов нет контактов или это сам автор просьбы")
            delay = reminders.MASS_DELAY if len(people) >= mass_threshold() else reminders.SEND_DELAY
            due = max(reminders.parse_when(action.get("at")), now() + dt.timedelta(seconds=delay))  # «стоп» still in time
            reminder_id = reminders.create(s, chat=chat, requested_by=author, due=due, topic=str(action["topic"]),
                                           details=str(action.get("details") or ""), recipients=people)
            if action.get("meeting") is True and full:  # the alert from the panel that has not fired gives way to this
                meeting_alerts.claim(s, people, due, reminder_id)
            names = ", ".join(p["name"] or p["ref"] for p in people)
            _remember(s, f"Напоминание «{str(action['topic']).strip()[:120]}» для: {names}, на {reminders.local_text(due)}",
                      employee_id=employee_id, kind="commitment", source="system", author=author)
            s.commit()
            pipeline.poke()
        elif kind == "cancel_reminder":
            if not reminders.cancel(s, action["reminder_id"]):
                raise SkillError("напоминание уже отправлено или отменено")
            meeting_alerts.release(s, action["reminder_id"])
            s.commit()
        elif kind in ("meeting_alert_switch", "meeting_alert_edit"):
            try:
                if kind == "meeting_alert_switch":
                    meeting_alerts.switch(action["alert_id"], bool(action["on"]))
                else:
                    meeting_alerts.edit(action["alert_id"], {k: action.get(k) for k in
                                                             ("meet_time", "weekdays", "lead_minutes", "people")})
            except meeting_alerts.AlertError as exc:
                raise SkillError(f"{kind}: {exc}") from exc
            _remember(s, describe(action), kind="done", source="system", author=author)
            s.commit()
        elif kind == "deliver_files":
            s.commit()
            try:
                case_id = cases.start_delivery(author or "руководителя", action["to"], action["document_ids"],
                                               bool(action.get("zip")), str(action.get("archive_name") or ""),
                                               str(action.get("note") or ""), requested_chat=chat)
            except cases.CaseError as exc:
                raise SkillError(f"deliver_files: {exc}") from exc
            if _testing():
                cases.advance(case_id)
            else:
                cases._pool().submit(cases.advance, case_id)
        elif kind in ("approve_case", "cancel_case"):
            s.commit()
            if kind == "cancel_case":
                cases.cancel(action["case_id"], author)
            elif not cases.approve(action["case_id"], author):
                cases.retry_step(action["case_id"], author)
        elif kind == "assign_task":
            task = _task(s, action["task_id"])
            target = action["to"]
            delivered = task.status in ("sent", "in_progress", "blocked", "awaiting_deadline")
            meeting_id = task.meeting_id
            if target == "assistant":
                task.executor, task.assignee_id, task.assignee_name = "assistant", None, "ассистент"
                task.status = "assistant_todo"
                _remember(s, f"Задача «{task.title}» поручена ассистенту", task_id=task.id, meeting_id=meeting_id,
                          kind="commitment", source="system", author=author)
                s.commit()
                assistant.schedule(meeting_id)
            else:
                person = s.get(Employee, target)
                if person is None:
                    raise SkillError("сотрудник не найден в справочнике")
                task.executor, task.assignee_id, task.assignee_name = "person", person.id, person.name
                ref = person.telegram_chat_id
                if delivered or task.status.startswith("assistant_"):
                    task.status = "sent"
                _remember(s, f"Задача «{task.title}» поручена: {person.name}", employee_id=person.id, task_id=task.id,
                          meeting_id=meeting_id, kind="commitment", source="system", author=author)
                s.commit()
                message = str(action.get("message") or "").strip()
                if message and ref:
                    userbot.send_message(ref, message)
        elif kind == "edit_task":
            _edit_task(s, action, author)
        elif kind == "team_report":
            pass  # the PDF follows the reply (agent._process), or the approval case sends it (cases._run_skill)
        elif kind == "order":  # kept until the person says «да» (the retelling is the reply)
            s.commit()
            orders.remember(chat, author, employee_id, action)
        elif kind == "confirm_order":
            # Only pending.on_message may translate an actual reply into consent.
            # Refuse model actions even if they came from a cached decision or a direct tool call.
            raise SkillError("Подтверждение поручения принимается только отдельным ответом человека в чате.")
        elif kind == "silence_choice":
            s.commit()
            try:
                cases.silence_choice(action["case_id"], action["choice"], author, employee_id)
            except (cases.CaseError, cases.Retry) as exc:
                raise SkillError(f"silence_choice: {exc}") from exc
        elif kind == "make_document":  # the draft goes to the person after the reply (agent._process, cases._run_skill)
            s.commit()
            try:
                doc_templates.make_draft(action["template_id"], action.get("values") or {}, chat=chat,
                                         requested_by=author, employee_id=employee_id,
                                         title=str(action.get("title") or ""), send_to=action.get("send_to"))
            except doc_templates.TemplateError as exc:
                raise SkillError(f"make_document: {exc}") from exc
        elif kind == "confirm_document":
            s.commit()
            try:
                doc_templates.decide(action["draft_id"], chat, bool(action.get("ok")), author)
            except doc_templates.TemplateError as exc:
                raise SkillError(f"confirm_document: {exc}") from exc
        elif kind in ("mail_reply", "confirm_mail_reply", "mail_pass"):
            s.commit()
            _run_mail(action, chat, employee_id, author)
        else:
            raise SkillError(f"неизвестный навык {kind!r}")


def _edit_task(s, action: dict, author: str) -> None:
    """Changes one existing task; the executor (old and new) hears of it in Telegram when it was already sent."""
    task = _task(s, action["task_id"])
    said = []
    if action.get("deadline"):
        task.deadline, task.deadline_source = dt.date.fromisoformat(str(action["deadline"])), "asked"
        if task.status == "awaiting_deadline":
            task.status = "sent"
        said.append(f"срок {task.deadline.strftime('%d.%m')}")
        if task.bitrix_task_id:
            try:
                bitrix.update_deadline(task)
            except Exception as exc:  # noqa: BLE001
                log.warning("bitrix update failed: %s", exc)
    if action.get("title"):
        task.title = str(action["title"]).strip()[:500]
        said.append(f"суть «{task.title}»")
    if action.get("details"):
        task.description = ((task.description or "").rstrip() + "\n" + str(action["details"]).strip()[:2000]).strip()
        said.append("подробности")
    previous = task.assignee_id
    delivered = task.status in ("sent", "in_progress", "blocked", "awaiting_deadline")
    if action.get("to") is not None and action["to"] != previous:
        person = s.get(Employee, action["to"])
        if person is None or not person.active:
            raise SkillError("сотрудник не найден в справочнике")
        task.executor, task.assignee_id, task.assignee_name = "person", person.id, person.name
        if task.status in ("draft", "no_recipient") or task.status.startswith("assistant_"):
            task.status = "sent"
            delivered = True
        said.append(f"исполнитель {person.name}")
    _remember(s, f"Задача «{task.title}» изменена: " + ", ".join(said), employee_id=task.assignee_id, task_id=task.id,
              kind="commitment", author=author)
    s.commit()
    if not delivered:
        return
    text = str(action.get("message") or "").strip() or f"Изменение по задаче «{task.title}»: " + ", ".join(said) + "."
    for who in dict.fromkeys(x for x in (task.assignee_id, previous) if x):
        person = s.get(Employee, who)
        ref = person.telegram_chat_id if person is not None else None
        if not ref:
            continue
        try:
            userbot.send_message(ref, text if who == task.assignee_id else f"Задачу «{task.title}» передали другому исполнителю.")
        except Exception as exc:  # noqa: BLE001
            log.warning("task change not delivered to %s: %s", who, exc)


def _run_mail(action: dict, chat: str, employee_id, author: str) -> None:
    """The letters (mail_reply.py, mail_route.py): the draft follows the reply (agent._process), the approved answer
    goes out right after it."""
    from . import mail_reply, mail_route
    kind = action["type"]
    try:
        if kind == "mail_reply":
            mail_reply.make(action["mail_id"], str(action.get("points") or ""), chat=chat, employee_id=employee_id,
                            requested_by=author)
        elif kind == "confirm_mail_reply":
            mail_reply.decide(action["draft_id"], chat, bool(action.get("ok")), author, employee_id)
        else:
            mail_route.pass_on(action["mail_id"], action.get("to"), by=author, note=str(action.get("note") or ""),
                               remember=bool(action.get("remember")))
    except (mail_reply.ReplyError, mail_route.RouteError) as exc:
        raise SkillError(f"{kind}: {exc}") from exc


def describe(action: dict) -> str:
    """The action in plain words, for the director's approval and the Progress page."""
    kind = action.get("type")
    skill = SKILLS.get(kind)
    title = skill.title if skill else str(kind)
    if kind in siyai_admin.KINDS:
        return siyai_admin.describe(action)
    with SessionLocal() as s:
        def name(employee_id):
            e = s.get(Employee, employee_id) if isinstance(employee_id, int) else None
            return e.name if e else f"#{employee_id}"

        def task(task_id):
            t = s.get(Task, task_id) if isinstance(task_id, int) else None
            return f"«{t.title}»" if t else f"#{task_id}"
        if kind == "set_deadline":
            return f"поставить срок {action.get('date')} задаче {task(action.get('task_id'))}"
        if kind == "edit_task":
            parts = [f"срок {action['deadline']}" if action.get("deadline") else "",
                     f"суть «{str(action['title'])[:120]}»" if action.get("title") else "",
                     "дописать подробности" if action.get("details") else "",
                     f"исполнитель {name(action['to'])}" if action.get("to") is not None else ""]
            return f"изменить задачу {task(action.get('task_id'))}: " + ", ".join(p for p in parts if p)
        if kind == "task_status":
            label = {"in_progress": "в работе", "done": "выполнена", "blocked": "заблокирована"}.get(action.get("status"), "")
            note = str(action.get("note") or "").strip()
            return f"отметить задачу {task(action.get('task_id'))}: {label}" + (f" ({note[:150]})" if note else "")
        if kind == "note":
            return f"запомнить: {str(action.get('text') or '')[:200]}"
        if kind == "remind":
            to = action.get("to")
            who = {"me": "себе", "all": "всем сотрудникам", "reviewers": "проверяющим"}.get(to) if not isinstance(to, list) \
                else ", ".join(name(x) for x in to)
            when = action.get("at") or "сразу"
            return f"напомнить {who or to} «{str(action.get('topic') or '')[:150]}» — {when}"
        if kind == "cancel_reminder":
            return f"отменить напоминание #{action.get('reminder_id')}"
        if kind in ("meeting_alert_switch", "meeting_alert_edit"):
            alert = s.get(MeetingAlert, action.get("alert_id")) if isinstance(action.get("alert_id"), int) else None
            what = (f"«{alert.title}» ({meeting_alerts.days_text(alert.weekdays or [], alert.once_date.isoformat() if alert.once_date else '')} "
                    f"в {alert.meet_time})") if alert else f"#{action.get('alert_id')}"
            if kind == "meeting_alert_switch":
                return f"{'включить' if action.get('on') else 'выключить'} напоминание о совещании {what}"
            changes = [f"{k}={action[k]}" for k in ("meet_time", "weekdays", "lead_minutes") if action.get(k) is not None]
            if action.get("people") is not None:
                changes.append("кому: " + ", ".join(name(x) for x in action["people"]))
            return f"изменить напоминание о совещании {what}: " + "; ".join(changes)
        if kind in ("approve_meeting", "reject_meeting"):
            meeting = s.get(Meeting, action.get("meeting_id")) if isinstance(action.get("meeting_id"), int) else None
            title = f"«{meeting.title}»" if meeting else f"#{action.get('meeting_id')}"
            return (f"разослать протокол и задачи совещания {title}" if kind == "approve_meeting"
                    else f"отклонить протокол совещания {title}")
        if kind == "assign_task":
            to = "ассистенту" if action.get("to") == "assistant" else name(action.get("to"))
            return f"назначить задачу {task(action.get('task_id'))} — {to}"
        if kind == "need":
            what = str(action.get("what") or "").strip()[:150]
            details = str(action.get("details") or "").strip()
            return "уточнить потребность: " + what + (f" — {details[:150]}" if details else "")
        if kind == "relay_answer":
            return f"передать сотруднику ответ: {str(action.get('message') or '')[:150]}"
        if kind in ("approve_case", "cancel_case"):
            case = s.get(Case, action.get("case_id")) if isinstance(action.get("case_id"), int) else None
            what = f"«{case.title}»" if case else f"#{action.get('case_id')}"
            return f"{'одобрить' if kind == 'approve_case' else 'отменить'} дело {what}"
        if kind == "deliver_files":
            count = len(action.get("document_ids") or [])
            return (f"{'упаковать в ZIP и ' if action.get('zip') else ''}отправить {count} файл(ов) "
                    f"{name(action.get('to'))}")
        if kind == "team_report":
            scope = action.get("scope")
            return "прислать PDF-отчёт по команде" if scope == "all" else f"прислать PDF-отчёт по {name(scope)}"
        if kind == "order":
            return orders.describe(action.get("kind"), "себе" if action.get("to") == "me" else name(action.get("to")),
                                   action.get("title"), action.get("deadline"),
                                   name(action.get("forward_to")) if action.get("forward_to") else "")
        if kind == "confirm_order":
            return orders.describe_order(s, action.get("order_id"), bool(action.get("ok", True)))
        if kind == "make_document":
            template = s.get(DocTemplate, action.get("template_id")) if isinstance(action.get("template_id"), int) else None
            what = str(action.get("title") or "").strip() or (template.title if template else "документ")
            to = f", после «ок» отправить {name(action.get('send_to'))}" if action.get("send_to") else ""
            return f"подготовить по шаблону «{template.title if template else '?'}»: {what[:150]}{to}"
        if kind == "confirm_document":
            draft = s.get(DocDraft, action.get("draft_id")) if isinstance(action.get("draft_id"), int) else None
            what = f"«{draft.title}»" if draft else f"#{action.get('draft_id')}"
            return f"{'сохранить' if action.get('ok', True) else 'отменить'} документ {what}"
        if kind in ("mail_reply", "mail_pass"):
            from .db import MailMessage
            row = s.get(MailMessage, action.get("mail_id")) if isinstance(action.get("mail_id"), int) else None
            letter = f"«{row.subject or 'без темы'}» от {row.from_name or row.from_addr}" if row else f"#{action.get('mail_id')}"
            if kind == "mail_reply":
                points = str(action.get("points") or "").strip()
                return f"подготовить ответ на письмо {letter}" + (f": {points[:150]}" if points else "")
            if action.get("to") is None:
                return f"вернуть руководителю письмо {letter} (не по адресу)"
            return f"передать письмо {letter} — {name(action.get('to'))}" + (" и запомнить правило"
                                                                             if action.get("remember") else "")
        if kind == "confirm_mail_reply":
            from .db import MailDraft
            draft = s.get(MailDraft, action.get("draft_id")) if isinstance(action.get("draft_id"), int) else None
            what = f"«{draft.subject}» → {draft.to_addrs}" if draft else f"#{action.get('draft_id')}"
            return f"{'отправить' if action.get('ok', True) else 'не отправлять'} ответ {what}"
        if kind == "silence_choice":
            case = s.get(Case, action.get("case_id")) if isinstance(action.get("case_id"), int) else None
            what = cases.SILENCE_CHOICES.get(action.get("choice"), str(action.get("choice")))
            return f"{what}: дело «{case.title if case else action.get('case_id')}»"
    return title


def run(action: dict, chat: str, person: Person, author: str, sender: dict | None = None) -> dict:
    """Carries out a checked action by its importance (route): at once ({"done": True}); kept for the person's own
    «да» with the retelling the code wrote ({"pending": id, "recap": ...}); or as a case waiting for the reviewers,
    or for the director and the admins ({"case_id": ..., "mode": ..., "routed": ..., "recap": ...})."""
    if action.get("type") == "confirm_order":
        # Reject even replayed actions before routing can create an approval Case.
        raise SkillError("Подтверждение поручения принимается только прямым ответом в чате")
    from . import pending
    way = route(action, person, chat, sender)
    if way == "confirm":
        pending_id, text = pending.create(action, chat=chat, person=person, author=author, sender=sender,
                                          level=risk(action, person, chat, sender))
        return {"pending": pending_id, "recap": text}
    if way in ("reviewers", "commanders"):
        mode = "suggest" if modes().get(action["type"]) == "suggest" else "approve"
        case_id = cases.start_skill(action, describe(action), mode, chat=chat, requested_by=author,
                                    employee_id=person.employee_id, sender=sender, full=person.full, leaders=way)
        skill_stats.record(action["type"], "approval" if mode == "approve" else "suggested", chat=chat)
        return {"case_id": case_id, "mode": mode, "routed": way, "recap": pending.routed_text(action, way)}
    mode = mode_for(action["type"], person)
    if mode != "auto":
        case_id = cases.start_skill(action, describe(action), mode, chat=chat, requested_by=author,
                                    employee_id=person.employee_id, sender=sender, full=person.full)
        skill_stats.record(action["type"], "approval" if mode == "approve" else "suggested", chat=chat)
        return {"case_id": case_id, "mode": mode}
    try:
        execute(action, chat, person.employee_id, author, sender, full=person.full)
    except Exception as exc:
        skill_stats.record(action["type"], "error", str(exc), chat)
        raise
    skill_stats.record(action["type"], "done", chat=chat)
    outcome = {"done": True}
    if action.get("_recap"):  # written by the code itself (a need: what was written down and whom it asked)
        outcome["recap"] = action["_recap"]
    return outcome


# ----------------------------------------------------------------------------- sysai_change (the director only)
EMPLOYEE_FIELDS = {"position": 200, "responsibilities": 4000, "competencies": 4000, "context": 4000,
                   "communication_style": 4000, "address_as": 120, "address_form": 3}


def sysai_change_error(action: dict, person: Person) -> str:
    """Why the change cannot be made ("" = it can). The code checks the rank, not the model: nobody but the director."""
    from . import ai_character, model_tiers
    if not person.director:
        return "sysai_change: менять SYSAI может только директор"
    area, field, value = action.get("area"), str(action.get("field") or ""), action.get("value")
    if area == "employee":
        if not isinstance(action.get("employee_id"), int):
            return "sysai_change: нужен employee_id сотрудника из team"
        if field not in EMPLOYEE_FIELDS:
            return "sysai_change: поле карточки — одно из " + ", ".join(EMPLOYEE_FIELDS)
        if field == "address_form" and str(value) not in ("ты", "вы", ""):
            return "sysai_change: address_form — «ты» или «вы»"
        with SessionLocal() as s:
            if s.get(Employee, action["employee_id"]) is None:
                return "sysai_change: сотрудник не найден"
        return ""
    if area == "character":
        if field in ("about", "sample"):
            return ""
        if field not in ai_character.DIALS:
            return "sysai_change: черта характера — одна из " + ", ".join(ai_character.DIALS + ("about", "sample"))
        return "" if str(value).strip() in ("1", "2", "3", "4", "5") else "sysai_change: значение черты 1..5"
    if area == "model":
        value = str(value or "").strip()
        if field not in model_tiers.TIERS or not model_tiers.MODEL_ID.fullmatch(value):
            return "sysai_change: model — field free|light|medium|high, value — идентификатор модели OpenRouter"
        if field == "free" and value != "openrouter/free" and not value.endswith(":free"):
            return "sysai_change: для уровня free нужна openrouter/free или модель с суффиксом :free"
        return ""
    if area == "tiers":
        if field not in ("base", "max") or str(value) not in model_tiers.TIERS:
            return "sysai_change: tiers — field base или max, value free|light|medium|high"
        return ""
    if area in ("company", "memory"):
        return "" if str(value or "").strip() else "sysai_change: пустое значение"
    return "sysai_change: area — employee, character, tiers, model, company или memory"


def apply_sysai_change(action: dict, author: str) -> None:
    from . import ai_character, memory as company_memory, model_tiers
    area, field, value = action["area"], str(action.get("field") or ""), str(action.get("value") or "").strip()
    if area == "employee":
        with SessionLocal() as s:
            e = s.get(Employee, action["employee_id"])
            setattr(e, field, value[:EMPLOYEE_FIELDS[field]])
            _remember(s, f"Директор изменил в карточке «{field}»: {value[:300]}", employee_id=e.id, author=author)
            s.commit()
        return
    if area == "character":
        c = ai_character.current()
        c[field] = (value[:600] if field == "about" else value[:ai_character.SAMPLE_MAX] if field == "sample"
                    else int(value))
        settings_store.set_many({"ai_character": c})
        return
    if area == "model":
        if field == "light":
            model_tiers.set_light(value)
            return
        saved = settings_store.get("ai_tiers")
        settings_store.set_many({"ai_tiers": {**(saved if isinstance(saved, dict) else {}), field: value}})
        return
    if area == "tiers":
        key = "ai_tier_base" if field == "base" else "ai_tier_max"
        values = {key: value}
        if field == "base" and model_tiers.TIERS.index(value) > model_tiers.TIERS.index(model_tiers.ceiling()):
            values["ai_tier_max"] = value
        settings_store.set_many(values)
        return
    if area == "company":
        settings_store.set_many({"company_name": value[:200]})
        return
    with SessionLocal() as s:  # memory: a fact for everybody (the shared memory of the company)
        _remember(s, value[:800], kind="fact", source="director", author=author)
        s.commit()
    if hasattr(company_memory, "invalidate"):
        company_memory.invalidate()
