"""«Мне нужна подписка» (owner, 27.11): a need of a person is not a task.

The AI employee does not buy, promise or arrange anything itself. It asks what exactly is needed (the code refuses a
vague request, so the model cannot skip the question), writes the need into the company memory and asks the colleagues
who deal with such things; whether to go on at all is decided by the reviewer. The director is never written to — as
the owner put it, «директору ничего не пишем, он сам напишет».
"""
import pytest

from app import agent_skills, cases, needs, settings_store
from app.db import Case, Department, Employee, EmployeeDepartment, Note, SessionLocal
from test_ai_mode import incoming, tgacc  # noqa: F401  (fixtures)
from test_siyai_confirm import model, say, told  # noqa: F401  (fixtures and helpers)


def ask_need(what, details, person_id=None, reply="Понятно. Это решает проверяющий."):
    return {"reply": reply, "actions": [{"type": "need", "what": what, "details": details, "person_id": person_id}]}


@pytest.fixture
def company():
    """ИТ (подписки и доступы) and Снабжение (закупки), and a manager who belongs to neither."""
    settings_store.set_many({"approver_chat_ids": ["@boss"], "director_chat_ids": ["@ceo"], "admin_chat_ids": [],
                             "full_access_chat_ids": []})
    with SessionLocal() as s:
        it = Department(name="ИТ", description="Компьютеры, лицензии, подписки на сервисы, доступы к системам")
        buy = Department(name="Снабжение", description="Закупки, оборудование, канцелярия, договоры поставки")
        s.add_all([it, buy])
        s.flush()
        anna = Employee(name="Анна Смирнова", telegram_chat_id="@anna", telegram_user_id="41",
                        position="Системный администратор", responsibilities="лицензии и подписки")
        petr = Employee(name="Пётр Кузнецов", telegram_chat_id="@petr", telegram_user_id="44", position="Снабженец")
        ivan = Employee(name="Иван Петров", telegram_chat_id="@ivan", telegram_user_id="42", position="Менеджер")
        s.add_all([anna, petr, ivan])
        s.flush()
        s.add_all([EmployeeDepartment(employee_id=anna.id, department_id=it.id),
                   EmployeeDepartment(employee_id=petr.id, department_id=buy.id)])
        s.commit()
        ids = {"anna": anna.id, "petr": petr.id, "ivan": ivan.id}
    agent_skills.__dict__.pop("_roster", None)
    from app import agent
    agent.invalidate_roster()
    yield ids
    settings_store.set_many({"approver_chat_ids": [], "director_chat_ids": [], "admin_chat_ids": []})
    agent.invalidate_roster()


IVAN = {"user_id": 42, "username": "ivan", "name": "Иван"}


def ivan_says(model, text, decision, then=None):
    """One message from Иван Петров (a plain employee, id 42) to the AI employee."""
    say(model, text, decision, then=then, **IVAN)


def asked_of(tgacc, ref):
    return [text for r, text in tgacc.sent if r == ref]


def needs_in_memory():
    with SessionLocal() as s:
        return [n.text for n in s.query(Note).filter(Note.kind == "company", Note.text.like("Потребность:%")).all()]


# ----------------------------------------------------------------------------- who knows about such things
def test_a_subscription_is_the_business_of_it_and_a_purchase_of_supply(company):
    with SessionLocal() as s:
        subscription = needs.who_knows(s, {"what": "подписка на Figma", "details": "дизайнеру, на год"})
        purchase = needs.who_knows(s, {"what": "закупка оборудования", "details": "нужен новый ноутбук"})
    assert [e.name for e in subscription] == ["Анна Смирнова"]
    assert [e.name for e in purchase] == ["Пётр Кузнецов"]


def test_the_person_the_asker_named_is_asked_and_not_guessed(company):
    with SessionLocal() as s:
        people = needs.who_knows(s, {"what": "подписка на Figma", "details": "на год", "person_id": company["ivan"]},
                                 asker_id=company["ivan"])
    assert [e.name for e in people] != ["Иван Петров"]        # asking yourself is not an answer
    with SessionLocal() as s:
        people = needs.who_knows(s, {"what": "подписка на Figma", "details": "на год", "person_id": company["petr"]},
                                 asker_id=company["ivan"])
    assert [e.name for e in people] == ["Пётр Кузнецов"]


# ----------------------------------------------------------------------------- the vague request is refused
def test_a_vague_need_is_not_acted_on_the_model_is_told_to_ask(tgacc, model, company):
    ivan_says(model, "мне нужна подписка", ask_need("подписка", "надо"),
              then={"reply": "Уточни, пожалуйста: подписка на какой сервис и на сколько человек?", "actions": []})
    assert "Уточни" in told(tgacc, "42")[-1]
    assert asked_of(tgacc, "@anna") == [] and asked_of(tgacc, "@petr") == [] and asked_of(tgacc, "@boss") == []
    with SessionLocal() as s:
        assert s.query(Case).count() == 0
    assert needs_in_memory() == []
    assert any("уточни" in str(call["user"]).lower() for call in model.calls[-2:])   # the model was told to ask


# ----------------------------------------------------------------------------- the whole path
def test_a_need_goes_through_the_reviewer_is_written_to_memory_and_asked_from_the_one_who_knows(tgacc, model, company):
    ivan_says(model, "мне нужна подписка на Figma для дизайнера, до конца месяца",
              ask_need("подписка на Figma", "нужна дизайнеру до конца месяца"))
    # nothing is done on the spot: no question to colleagues, nothing to the director
    assert asked_of(tgacc, "@anna") == [] and asked_of(tgacc, "@ceo") == []
    assert told(tgacc, "42")[-1].startswith("Это важное, сама не делаю: передала проверяющему")
    assert any(ref == "@boss" for ref, _ in tgacc.sent)
    with SessionLocal() as s:
        case = s.query(Case).filter_by(kind="skill").one()
        assert case.status == "awaiting_approval"
        assert "подписка на Figma" in case.title
        case_id = case.id
    assert needs_in_memory() == []                       # not written down before the reviewer decides
    cases.approve(case_id, by="Проверяющий")
    # the need is in the company memory with who asked and why
    written = needs_in_memory()
    assert len(written) == 1 and "подписка на Figma" in written[0] and "Иван" in written[0]
    assert "до конца месяца" in written[0]
    # and the colleague who deals with subscriptions is asked
    assert len(asked_of(tgacc, "@anna")) == 1
    text = asked_of(tgacc, "@anna")[0]
    assert "Иван" in text and "подписка на Figma" in text and "кто этим занимается" in text
    assert asked_of(tgacc, "@petr") == [] and asked_of(tgacc, "@ceo") == []
    # the person who asked hears where it stands, written by the code
    assert "Записала в память компании" in told(tgacc, "42")[-1] and "Анна Смирнова" in told(tgacc, "42")[-1]


def test_nobody_knows_means_the_reviewer_is_asked_not_silence(tgacc, model, company):
    settings_store.set_many({"approver_chat_ids": ["@boss"]})
    ivan_says(model, "нужен пропуск на объект Кобальт",
              ask_need("пропуск на объект «Кобальт»", "для бригады, к пятнице"))
    with SessionLocal() as s:
        case_id = s.query(Case).filter_by(kind="skill").one().id
    cases.approve(case_id, by="Проверяющий")
    assert needs_in_memory() and "Кобальт" in needs_in_memory()[0]
    assert asked_of(tgacc, "@anna") == [] and asked_of(tgacc, "@petr") == []
    assert any("Кобальт" in text for ref, text in tgacc.sent if ref == "@boss")


# ----------------------------------------------------------------------------- a reviewer asks for himself
def test_a_reviewer_sees_the_retelling_first_and_nothing_is_bought(tgacc, model, company):
    settings_store.set_many({"approver_chat_ids": ["@boss"], "director_chat_ids": [], "admin_chat_ids": []})
    say(model, "мне нужна подписка на Figma", ask_need("подписка на Figma", "двум дизайнерам, на год"),
        user_id=77, username="boss", name="Борис Проверяющий")
    retold = told(tgacc, "77")[-1]
    assert retold.startswith("Запишу в память компании и спрошу знающих") and "Покупать и обещать ничего не буду" in retold
    assert asked_of(tgacc, "@anna") == [] and needs_in_memory() == []
    say(model, "да", user_id=77, username="boss", name="Борис Проверяющий")
    assert len(asked_of(tgacc, "@anna")) == 1 and needs_in_memory()


# ----------------------------------------------------------------------------- the skill itself
def test_the_skill_is_registered_and_says_what_it_does():
    skill = agent_skills.SKILLS["need"]
    assert skill.who == "anyone" and skill.required == ("what", "details")
    assert "need" in agent_skills.json_help() and "\"need\"" in agent_skills.json_help()
    assert "Потребности" in [group for group, _ in agent_skills.GROUPS]
    # the person's own small things stay safe; a need touches other people, so the reviewer decides
    assert agent_skills.risk({"type": "need"}, agent_skills.Person()) == "touches"
