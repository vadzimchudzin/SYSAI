"""«Мне нужна подписка»: what a person lacks is a need, not a task.

The person says what they lack — a subscription, an access, a purchase, a document, training. The AI employee neither
buys nor promises nor arranges anything by itself: it clarifies the request (the model asks the one question, the code
refuses a vague one), writes it into the company memory and asks the colleagues who deal with such things. Whether to
go on at all is decided by the reviewer — `agent_skills.route` sends the request of anybody but the leaders there, and
the skill runs only after that approval.

Competence is found by words, not by the model: the words of the need are compared with the name, the description and
the regulations of every department and with what the card of a person says about them (`position`, `responsibilities`,
`competencies`). The people of the best department are asked. Nobody matches — the reviewers are asked instead, so a
need never dies silently.
"""
import logging
import re

from .db import Employee

log = logging.getLogger("sysai.needs")

MOST = 3                    # how many colleagues are asked about one need
MIN_SCORE = 2               # a department must share at least one real word with the need
_WORD = re.compile(r"[a-zа-яё]+")
# Words that say nothing about who is competent in the matter.
_STOP = {"мне", "нам", "я", "мы", "ты", "вы", "он", "она", "они", "нужна", "нужен", "нужно", "нужны", "надо", "хочу",
         "хотим", "прошу", "просит", "пожалуйста", "это", "этот", "эта", "для", "чтобы", "что", "как", "бы", "если",
         "или", "и", "а", "но", "на", "в", "во", "по", "с", "со", "у", "к", "ко", "о", "об", "за", "от", "до", "из",
         "не", "нет", "да", "есть", "был", "была", "было", "будет", "можно", "очень", "также", "там", "тут", "сейчас",
         "потом", "сегодня", "завтра", "срочно", "спасибо", "привет", "здравствуйте", "коллеги", "подскажите",
         "подскажи", "скажите", "скажи", "кто", "чем", "где", "когда", "почему", "весь", "всё", "все", "сам", "сама",
         "себе", "себя", "компании", "компания", "оформить", "оформи", "получить", "купить", "заказать", "помощь",
         "вопрос"}


def terms(text: str) -> set:
    """The stems of the words that name the matter («подписка» ~ «подписку» ~ «подписки»)."""
    from .memory import stem
    out = set()
    for word in _WORD.findall(str(text or "").lower().replace("ё", "е")):
        if len(word) < 4 or word in _STOP:
            continue
        out.add(stem(word))
    return out


def _card_words(employee) -> set:
    """What the card of a person says they deal with: the departments, the position and the duties."""
    parts = [employee.position, employee.responsibilities, employee.competencies, employee.context]
    for m in employee.department_memberships:
        if m.department is not None and m.department.active:
            parts += [m.department.name, m.department.description, m.department.regulations, m.role, m.responsibilities]
    if employee.department and not employee.department_memberships:
        parts.append(employee.department)
    return terms(" ".join(str(x) for x in parts if x))


def who_knows(s, action: dict, asker_id=None) -> list:
    """The colleagues who deal with such things, best first: the department of its own, then the person's own duties.

    `person_id` from the action (the person named by the asker, «спроси у Анны») wins: it is checked against the
    directory, not against the words."""
    named = action.get("person_id")
    if isinstance(named, int) and named != asker_id:
        person = s.get(Employee, named)
        if person is not None and person.active:
            return [person]
    wanted = terms(f"{action.get('what') or ''} {action.get('details') or ''}")
    if not wanted:
        return []
    scored = []
    for employee in s.query(Employee).filter(Employee.active.is_(True)).all():
        if employee.id == asker_id or not (employee.telegram_chat_id or employee.telegram_user_id):
            continue
        score = len(wanted & _card_words(employee)) * 2 + len(wanted & terms(employee.position or ""))
        if score >= MIN_SCORE:
            scored.append((score, employee))
    scored.sort(key=lambda pair: (-pair[0], pair[1].id))
    return [employee for _, employee in scored[:MOST]]


def _message(action: dict, author: str) -> str:
    what = str(action.get("what") or "").strip()
    details = str(action.get("details") or "").strip()
    return (f"{author or 'коллега'} просит: {what}." + (f" {details}" if details else "")
            + " Подскажите, что для этого нужно и кто этим занимается — передам проверяющему.")


def note_text(action: dict, author: str) -> str:
    """The line that goes into the company memory: the need itself, who asked and why."""
    what = str(action.get("what") or "").strip()
    details = str(action.get("details") or "").strip()
    return (f"Потребность: {what}." + (f" {details}" if details else "")
            + f" Просил(а) {author or 'сотрудник'}. Не куплено и не обещано — уточняется у знающих.")[:1400]


def ask(s, action: dict, asker_id, author: str) -> dict:
    """Asks the colleagues (or the reviewers when nobody knows) — nothing else: no buying, no promises.

    Raises `agent_skills.SkillError` when not one message was delivered: the case then shows the reason instead of
    pretending the need was passed on."""
    from . import agent_skills, settings_store, userbot
    text = _message(action, author)
    people = who_knows(s, action, asker_id)
    asked, known = [], bool(people)
    for person in people:
        try:
            userbot.send_message(person.telegram_chat_id or person.telegram_user_id, text)
            asked.append(person.name)
        except Exception as exc:  # noqa: BLE001 — one broken contact must not lose the whole need
            log.warning("need: %s not asked: %s", person.name, exc)
    if not people:
        refs = list(settings_store.get("approver_chat_ids") or []) or list(settings_store.get("admin_chat_ids") or [])
        for ref in refs:
            try:
                userbot.send_message(ref, text + " Знающих в справочнике не нашла.")
                asked.append("проверяющего")
            except Exception as exc:  # noqa: BLE001
                log.warning("need: reviewer %s not asked: %s", ref, exc)
    if not asked:
        raise agent_skills.SkillError("не нашлось, у кого уточнить: вопрос не дошёл ни до одного человека")
    return {"asked": asked, "known": known}


def done_text(result: dict, action: dict) -> str:
    """What the person who asked hears, written by the code: what was written and whom it asked."""
    what = str(action.get("what") or "").strip()
    if not result.get("known"):
        return (f"Записала в память компании: нужна {what}. Знающих в справочнике не нашла — спросила проверяющего. "
                "Ничего не покупала и не обещала.")
    whom = ", ".join([x for x in (result.get("asked") or []) if x][:3])
    return (f"Записала в память компании: нужна {what}. Спросила {whom} — что для этого нужно и кто оформляет. "
            "Ничего не покупала и не обещала, вернусь с ответом.")
