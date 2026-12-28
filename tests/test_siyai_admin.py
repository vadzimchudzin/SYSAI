"""Сияй manages people, access, skills, files and stories from the chat (siyai_admin.py): the code keeps the rights."""
import hashlib

import pytest

from app import access, agent, agent_skills, cases, settings_store, siyai_admin, siyai_openclaw
from app.db import Case, ConversationMessage, Document, Employee, SessionLocal, User
from tests.test_ai_mode import incoming, make_meeting  # noqa: F401
from tests.test_ai_mode import tgacc, model  # noqa: F401  fixtures


def people():
    with SessionLocal() as s:
        for name, ref in (("Директор Олег", "@oleg"), ("Проверяющий Борис", "@boss"), ("Вася Петров", "@vasya"),
                          ("Анна Орлова", "@anna")):
            s.add(Employee(name=name, telegram_chat_id=ref, active=True))
        s.commit()
        return {e.telegram_chat_id[1:]: e.id for e in s.query(Employee).all()}


def person(who: str, **flags):
    with SessionLocal() as s:
        employee = s.query(Employee).filter_by(telegram_chat_id="@" + who).one()
        return agent_skills.person_of(s, employee, **flags)


def document(name="Договор поставки Ромашка.pdf", content=b"contract"):
    with SessionLocal() as s:
        row = Document(chat_id="1", message_id=1, filename=name, sha256=hashlib.sha256(content).hexdigest(),
                       data=content, size=len(content))
        s.add(row)
        s.commit()
        return row.id


def test_an_employee_cannot_manage_people_or_see_file_names(tgacc):  # noqa: F811
    ids = people()
    document()
    worker = person("vasya")
    for action in ({"type": "add_employee", "name": "Пётр Новый"},
                   {"type": "set_access", "employee_id": ids["anna"], "level": "full"},
                   {"type": "set_access", "employee_id": ids["vasya"], "level": "reviewer"},
                   {"type": "set_skill", "skill": "remind", "on": False},
                   {"type": "invite_user", "employee_id": ids["vasya"], "username": "vasya"},
                   {"type": "post_story", "text": "привет"},
                   {"type": "send_document", "query": "договор", "to": ids["anna"]}):
        assert agent_skills.check(action, {}, worker), action
    error = agent_skills.check({"type": "send_document", "query": "несуществующий"}, {}, worker)
    assert "Ромашка" not in error
    assert agent_skills.check({"type": "send_document", "document_id": 1, "query": "чужое"}, {}, worker)


def test_access_is_given_only_after_the_reviewer_approves(tgacc, model):  # noqa: F811
    ids = people()
    worker = person("vasya")
    action = {"type": "set_access", "employee_id": ids["vasya"], "level": "full"}
    assert agent_skills.check(action, {}, worker) == ""
    outcome = agent_skills.run(action, "@vasya", worker, "Вася Петров")
    assert outcome["routed"] == "reviewers"
    with SessionLocal() as s:
        assert access.level_of(s.get(Employee, ids["vasya"])) == "employee"
    cases.approve(outcome["case_id"], "Борис")
    with SessionLocal() as s:
        assert access.level_of(s.get(Employee, ids["vasya"])) == "full"
        assert s.get(Case, outcome["case_id"]).status == "done"


def test_the_director_adds_people_switches_skills_and_invites(tgacc):  # noqa: F811
    ids = people()
    boss = person("oleg", director=True)
    for action in ({"type": "add_employee", "name": "Пётр Новый", "telegram": "@petr_new", "position": "монтажник"},
                   {"type": "set_skill", "skill": "remind", "on": False, "employee_id": ids["anna"]},
                   {"type": "set_skill", "skill": "need", "on": False},
                   {"type": "invite_user", "employee_id": ids["anna"], "username": "anna.orlova"}):
        assert agent_skills.check(action, {}, boss) == "", action
        assert agent_skills.run(action, "@oleg", boss, "Олег") == {"done": True}
    with SessionLocal() as s:
        assert s.query(Employee).filter_by(telegram_chat_id="@petr_new").one().position == "монтажник"
        assert "remind" not in s.get(Employee, ids["anna"]).skills_allowed
        assert s.query(User).filter_by(username="anna.orlova").one().role == "user"
        assert not any("Пароль" in (m.text or "") for m in s.query(ConversationMessage))
    assert settings_store.get("agent_skills_off") == ["need"]
    assert any(ref == "@anna" and "Пароль:" in text for ref, text in ((m[0], m[1]) for m in tgacc.sent))


def test_an_admin_and_the_reviewers_rights_are_protected(tgacc):  # noqa: F811
    ids = people()
    reviewer = person("boss", reviewer=True, full=True)
    assert agent_skills.check({"type": "set_access", "employee_id": ids["vasya"], "level": "admin"}, {},
                              person("oleg", director=True))
    assert agent_skills.check({"type": "set_access", "employee_id": ids["vasya"], "level": "reviewer"}, {}, reviewer)
    assert agent_skills.check({"type": "set_access", "employee_id": ids["vasya"], "level": "full"}, {}, reviewer) == ""


def test_a_file_from_the_library_goes_to_the_person(tgacc):  # noqa: F811
    ids = people()
    doc = document()
    boss = person("oleg", director=True)
    action = {"type": "send_document", "query": "договор ромашка", "to": ids["vasya"]}
    assert agent_skills.check(action, {}, boss) == "" and action["document_id"] == doc
    assert agent_skills.run(action, "@oleg", boss, "Олег") == {"done": True}
    assert tgacc.files[-1][:2] == ("@vasya", "Договор поставки Ромашка.pdf") and tgacc.file_data[-1] == b"contract"


def test_stories_are_limited_a_day(tgacc, monkeypatch):  # noqa: F811
    from app import siyai_stories, userbot
    published = []
    monkeypatch.setattr(siyai_stories, "_image", lambda story: b"jpeg")
    monkeypatch.setattr(userbot, "publish_story", lambda media, caption, random_id: published.append(caption) or 1)
    for number in range(siyai_admin.STORIES_A_DAY):
        siyai_admin.post_story(f"история {number}")
    with pytest.raises(siyai_admin.AdminError):
        siyai_admin.post_story("ещё одна")
    assert len(published) == siyai_admin.STORIES_A_DAY


def test_only_leaders_reach_the_brain_with_every_tool():
    people()
    settings_store.set_many({"siyai_brain": {"on": True, "url": "https://claw.test", "agent": "siyai"}})
    assert siyai_openclaw.agent_for(person("oleg", director=True)) == "siyai"
    assert siyai_openclaw.agent_for(person("boss", reviewer=True, full=True)) == "siyai"
    assert siyai_openclaw.agent_for(person("anna", full=True)) == "siyai-staff"
    assert siyai_openclaw.agent_for(person("vasya")) == "siyai-staff"


@pytest.mark.parametrize("ticked", [False, True])
def test_the_reviewer_has_the_directors_access_only_when_ticked(tgacc, model, ticked):  # noqa: F811
    make_meeting(task_status="sent")
    people()
    settings_store.set_many({"director_chat_ids": ["@oleg"], "approver_chat_ids": ["@boss"], "reviewer_full": ticked})
    agent.invalidate_roster()
    model.decisions.append({"reply": "ок", "actions": [{"type": "add_employee", "name": "Новый Человек"}]})
    agent.handle_incoming(incoming(user_id=77, username="boss", text="добавь сотрудника Новый Человек"))
    with SessionLocal() as s:  # without the tick the code retells it and waits for «да»
        assert (s.query(Employee).filter_by(name="Новый Человек").first() is not None) is ticked
