"""The AI employee does nothing important on one word (the plan «Сияй: права и подтверждения»).

What happened: the director asked to switch on the meeting alert of Monday that was off in the panel; there was no
skill for that, the model took «remind everyone» with no time, and the whole company got «meeting!» at once.
Now the code decides what is important (agent_skills.risk), retells it itself and waits for the person's own «да»;
the requests of the others go to the reviewer; there is a skill for the alerts.
"""
import datetime as dt

import pytest

from app import agent, agent_skills, cases, pending, reminders, settings_store
from app.db import Case, Employee, MeetingAlert, PendingAction, SessionLocal, now
from test_ai_mode import incoming, make_meeting, tgacc  # noqa: F401  (fixtures)
from test_voice_reminders import RModel, reminder_rows


@pytest.fixture
def model(monkeypatch):
    from app import llm
    fake = RModel()
    monkeypatch.setattr(llm, "chat", fake)
    monkeypatch.setattr(reminders, "SEND_DELAY", 0)
    monkeypatch.setattr(reminders, "MASS_DELAY", 0)
    agent.invalidate_roster()
    yield fake
    agent.invalidate_roster()


_ids = iter(range(10_000, 10**8))


def say(model, text, decision=None, *, user_id=7, username="boss", name="Директор", then=None):
    """One message to the AI employee; `decision` is what the model answers (a dict or a function of the facts)."""
    if decision is not None:
        model.decisions.append(decision)
    if then is not None:
        model.decisions.append(then)
    agent.handle_incoming(incoming(user_id=user_id, username=username, name=name, text=text, message_id=next(_ids)))


def told(tgacc, ref):
    return [text for r, text in tgacc.sent if r == ref]


def staff_messages(tgacc):
    return [(r, t) for r, t in tgacc.sent if r in ("@ivan", "@anna", "@petr")]


def monday_alert(enabled=False):
    with SessionLocal() as s:
        people = [e.id for e in s.query(Employee).all()]
        alert = MeetingAlert(enabled=enabled, title="Планёрка", meet_time="10:00", lead_minutes=15, weekdays=[0],
                             recipients=people)
        s.add(alert)
        s.commit()
        return alert.id


def director_set():
    settings_store.set_many({"director_chat_ids": ["@boss"], "approver_chat_ids": ["@deputy"]})
    agent.invalidate_roster()


def remind_all(facts=None, **extra):
    return {"reply": "Напомню всем про совещание", "actions": [
        dict({"type": "remind", "to": "all", "at": None, "topic": "Совещание в понедельник", "details": "в 10:00",
              "meeting": True}, **extra)]}


# ----------------------------------------------------------------------------- the incident
def test_switching_on_a_meeting_alert_never_sends_anything_to_people_now(tgacc, model):
    make_meeting()
    director_set()
    alert_id = monday_alert(enabled=False)
    # what the model did that day: «remind everyone» with no time; then, told why it is wrong, the alert skill
    say(model, "Включи уведомление о совещании в понедельник", remind_all,
        then=lambda facts: {"reply": "Включу", "actions": [
            {"type": "meeting_alert_switch", "alert_id": facts["meeting_alerts"][0]["id"], "on": True}]})
    reminders.run_due()
    assert staff_messages(tgacc) == [] and reminder_rows() == []
    asked = told(tgacc, "7")[-1]
    assert "Сейчас никому ничего не отправится" in asked and asked.rstrip().endswith("«да» или «нет».")
    with SessionLocal() as s:
        assert s.get(MeetingAlert, alert_id).enabled is False           # nothing yet: it waits for «да»
    say(model, "да")
    reminders.run_due()
    with SessionLocal() as s:
        assert s.get(MeetingAlert, alert_id).enabled is True
    assert staff_messages(tgacc) == [] and reminder_rows() == []
    assert told(tgacc, "7")[-1].startswith("Готово")


# ----------------------------------------------------------------------------- the time: asked, never «now» by default
def test_a_reminder_to_everybody_without_a_time_is_never_sent_the_model_is_told_to_ask(tgacc, model):
    make_meeting()
    director_set()
    say(model, "напомни всем про совещание", remind_all,
        then={"reply": "Когда напомнить — сейчас или ближе к совещанию?", "actions": []})
    assert "не указано время" in model.calls[1]["user"]
    reminders.run_due()
    assert reminder_rows() == [] and staff_messages(tgacc) == []
    assert told(tgacc, "7")[-1] == "Когда напомнить — сейчас или ближе к совещанию?"
    assert pending.waiting("7") == []


# ----------------------------------------------------------------------------- «да», «нет», someone else, too late
def test_the_director_must_say_yes_himself_and_in_time(tgacc, model):
    make_meeting()
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    asked = told(tgacc, "7")[-1]
    assert "напомнить 2 чел. (Анна Орлова, Иван Петров)" in asked and "СЕЙЧАС" in asked
    assert "Сообщение придёт всем сразу." in asked and reminder_rows() == []
    # somebody else's «да» does nothing: it is the director's own wait
    settings_store.set_many({"approver_chat_ids": ["@deputy", "@ivan"]})
    agent.invalidate_roster()
    say(model, "да", user_id=42, username="ivan", name="Иван",
        then={"reply": "Не понял, о чём вы", "actions": []})
    assert reminder_rows() == [] and len(pending.waiting("7")) == 1
    say(model, "нет")
    assert told(tgacc, "7")[-1] == "Хорошо, не делаю." and reminder_rows() == [] and pending.waiting("7") == []
    # a new request, then «да» after 16 minutes: too late, nothing is done
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    with SessionLocal() as s:
        s.query(PendingAction).filter_by(status="waiting").update({"created_at": now() - dt.timedelta(minutes=16),
                                                                   "expires_at": now() - dt.timedelta(minutes=1)})
        s.commit()
    say(model, "да")
    assert "устарело" in told(tgacc, "7")[-1] and reminder_rows() == []


def test_yes_is_only_a_bare_yes_and_anything_else_replaces_the_wait(tgacc, model):
    make_meeting()
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    # «да, но в 11» is a correction: the model is asked, sees what was not confirmed, and makes a new one
    say(model, "да, но в 11:00", lambda facts: dict(remind_all(), actions=[dict(
        remind_all()["actions"][0], at=(dt.datetime.now(reminders.zone()) + dt.timedelta(hours=2)).strftime(
            "%Y-%m-%d %H:%M"))]) if facts.get("not_confirmed") else {"reply": "?", "actions": []})
    assert reminder_rows() == []
    with SessionLocal() as s:
        assert [r.status for r in s.query(PendingAction).order_by(PendingAction.id)] == ["superseded", "waiting"]
    assert "СЕЙЧАС" not in told(tgacc, "7")[-1]
    say(model, "да")
    assert len(reminder_rows()) == 1 and reminder_rows()[0][1] == "pending"


@pytest.mark.parametrize("text, kind", [
    ("да", "yes"), ("Да!", "yes"), ("да, делай", "yes"), ("ок", "yes"), ("отправляй", "yes"), ("всё верно", "yes"),
    ("нет", "no"), ("не надо", "no"), ("отмена", "no"), ("стоп", "stop"), ("Стоп рассылку", "stop"),
    ("да, но в 11", ""), ("да в 11:00", ""), ("напомни всем", ""), ("не знаю", ""), ("", "")])
def test_what_counts_as_yes_no_and_stop(text, kind):
    assert pending.kind_of(text) == kind


def test_the_model_cannot_confirm_its_own_action(tgacc, model):
    make_meeting()
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: dict(remind_all(now=True), reply="Да, отправляю всем!"),
        then=lambda f: dict(remind_all(now=True), reply="Да, отправляю всем!"))
    assert reminder_rows() == []
    assert told(tgacc, "7")[-1].startswith("Проверю перед отправкой")        # the code's words, not the model's
    ctx = {"team": [], "meeting_alerts": []}
    assert "неизвестное действие" in agent_skills.check({"type": "confirm_pending", "id": 1, "ok": True}, ctx,
                                                        agent_skills.Person(director=True))


# ----------------------------------------------------------------------------- the others go through the reviewer
def test_a_full_access_colleague_asks_to_remind_somebody_and_it_waits_for_the_reviewer(tgacc, model):
    make_meeting()
    settings_store.set_many({"approver_chat_ids": ["@boss"], "full_access_chat_ids": ["@anna"]})
    agent.invalidate_roster()
    later = (dt.datetime.now(reminders.zone()) + dt.timedelta(hours=2)).strftime("%Y-%m-%d %H:%M")
    say(model, "напомни Ивану про смету через два часа", lambda facts: {"reply": "Напомню", "actions": [
        {"type": "remind", "to": [p["id"] for p in facts["team"] if p["name"].startswith("Иван")], "at": later,
         "topic": "Смета"}]}, user_id=43, username="anna", name="Анна")
    assert reminder_rows() == []
    assert told(tgacc, "43")[-1].startswith("Это важное, сама не делаю: передала проверяющему")
    assert "important_requests" in model.calls[0]["facts"]
    with SessionLocal() as s:
        case = s.query(Case).filter_by(kind="skill").one()
        assert case.status == "awaiting_approval"
        case_id = case.id
    assert any(ref == "@boss" for ref, _ in tgacc.sent)                     # the reviewer is asked
    cases.approve(case_id, by="Проверяющий")
    assert len(reminder_rows()) == 1 and reminder_rows()[0][3] == ["@ivan"]


def test_an_employees_own_small_things_are_done_at_once(tgacc, model):
    make_meeting()
    settings_store.set_many({"approver_chat_ids": ["@boss"]})
    agent.invalidate_roster()
    later = (dt.datetime.now(reminders.zone()) + dt.timedelta(hours=1)).strftime("%Y-%m-%d %H:%M")
    say(model, "напомни мне через час про смету", {"reply": "Напомню через час", "actions": [
        {"type": "remind", "to": "me", "at": later, "topic": "Смета"}]}, user_id=42, username="ivan", name="Иван")
    assert len(reminder_rows()) == 1 and told(tgacc, "42")[-1] == "Напомню через час"
    with SessionLocal() as s:
        assert s.query(PendingAction).count() == 0 and s.query(Case).filter_by(kind="skill").count() == 0


def test_a_reviewer_asks_for_a_mass_message_and_the_admin_decides(tgacc, model):
    make_meeting()
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": ["@boss"],
                             "admin_chat_ids": ["@adm"]})
    with SessionLocal() as s:  # with a director, a reviewer is served by the card (agent._process)
        s.add(Employee(name="Борис Проверяющий", telegram_chat_id="@boss", telegram_user_id="7", order_scope="all"))
        s.commit()
    agent.invalidate_roster()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    assert reminder_rows() == [] and told(tgacc, "7")[-1].startswith("Это важное, сама не делаю: передала админу")
    assert any(ref == "@adm" for ref, _ in tgacc.sent) and not any(ref == "@ceo" for ref, _ in tgacc.sent)
    with SessionLocal() as s:
        case_id = s.query(Case).filter_by(kind="skill").one().id
    assert cases.decisions_view(commander=False) == []                    # the reviewer cannot approve it himself
    assert [c["id"] for c in cases.decisions_view(commander=True)] == [case_id]


def test_the_director_is_never_written_to_about_cases():
    """The owner: «директору ничего не пишем, он сам напишет» — approvals go to the reviewer or the admin."""
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": ["@boss"], "admin_chat_ids": []})
    assert cases._leaders() == ["@boss"] and cases._leaders("commanders") == ["@boss"]
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": ["@boss"], "admin_chat_ids": ["@adm"]})
    assert cases._leaders() == ["@boss"] and cases._leaders("commanders") == ["@adm"]
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": [], "admin_chat_ids": ["@adm"]})
    assert cases._leaders() == ["@adm"] and cases._leaders("commanders") == ["@adm"]
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": [], "admin_chat_ids": []})
    assert cases._leaders() == ["@ceo"]          # nobody else exists: only then does he hear about a case
    settings_store.set_many({"director_chat_ids": [], "approver_chat_ids": [], "admin_chat_ids": []})


# ----------------------------------------------------------------------------- the admin
def test_an_admin_commands_like_the_director_and_without_the_level_goes_to_the_reviewer(tgacc, model):
    make_meeting()
    settings_store.set_many({"director_chat_ids": ["@ceo"], "approver_chat_ids": ["@boss"],
                             "admin_chat_ids": ["@adm"]})
    agent.invalidate_roster()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True), user_id=55, username="adm", name="Админ")
    assert told(tgacc, "55")[-1].startswith("Проверю перед отправкой")
    say(model, "да", user_id=55, username="adm", name="Админ")
    assert len(reminder_rows()) == 1
    # the same person without the level: full access only — the request goes to the reviewer
    settings_store.set_many({"admin_chat_ids": [], "full_access_chat_ids": ["@adm"], "director_chat_ids": []})
    agent.invalidate_roster()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True), user_id=55, username="adm", name="Админ")
    assert told(tgacc, "55")[-1].startswith("Это важное, сама не делаю: передала проверяющему")
    assert len(reminder_rows()) == 1


def test_the_admin_level_is_kept_in_its_own_list():
    from app import access
    with SessionLocal() as s:
        e = Employee(name="Ольга Админ", telegram_chat_id="@olga")
        s.add(e)
        s.commit()
        assert access.set_level(e, "admin") and access.level_of(e) == "admin"
        assert settings_store.get("admin_chat_ids") == ["@olga"]
        access.set_level(e, "employee")
        assert settings_store.get("admin_chat_ids") == [] and access.level_of(e) == "employee"
    assert access.LEVEL_RU["admin"] == "Админ" and "admin" in access.LEVELS


# ----------------------------------------------------------------------------- personal data
def test_other_peoples_personal_data_never_reach_a_colleague(tgacc, model):
    make_meeting()
    settings_store.set_many({"approver_chat_ids": ["@boss"], "full_access_chat_ids": ["@anna"]})
    agent.invalidate_roster()
    with SessionLocal() as s:
        ivan = s.query(Employee).filter_by(telegram_chat_id="@ivan").one()
        from app.db import Note
        s.add(Note(employee_id=ivan.id, kind="fact", text="Телефон Ивана +375 29 765-43-21, почта ivan@firm.by"))
        s.commit()
    say(model, "дай телефон Ивана", {"reply": "Телефон Ивана: +375 29 765-43-21", "actions": []},
        user_id=43, username="anna", name="Анна")
    facts = model.calls[-1]["facts"]
    assert "765-43-21" not in str(facts) and "ivan@firm.by" not in str(facts)
    assert "[личные данные скрыты]" in str(facts["notes"])
    reply = told(tgacc, "43")[-1]
    assert "765" not in reply and "[личные данные скрыты]" in reply
    # the director sees them
    director_set()
    say(model, "дай телефон Ивана", {"reply": "Телефон Ивана: +375 29 765-43-21", "actions": []})
    assert told(tgacc, "7")[-1] == "Телефон Ивана: +375 29 765-43-21"
    assert "765-43-21" in str(model.calls[-1]["facts"])


def test_a_person_keeps_their_own_contacts():
    from app import privacy
    assert privacy.scrub_reply("Ваш номер +375 29 111-22-33 записан", "мой номер +375 29 111-22-33")[1] == []
    assert privacy.scrub_reply("Номер Ивана +375 29 765-43-21", "мой номер +375 29 111-22-33")[1] == ["+375 29 765-43-21"]


# ----------------------------------------------------------------------------- the fuses
def test_a_mass_reminder_waits_two_minutes_and_stop_takes_it_back(tgacc, model, monkeypatch):
    monkeypatch.setattr(reminders, "MASS_DELAY", 120)
    make_meeting(people=(("Иван Петров", "@ivan", ("Смета",)), ("Анна Орлова", "@anna", ("Звонок",)),
                         ("Пётр Сидоров", "@petr", ("Отчёт",))))
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    assert "уйдёт через 2 мин — до этого можно написать «стоп»" in told(tgacc, "7")[-1]
    say(model, "да")
    reminders.run_due()
    assert staff_messages(tgacc) == [] and reminder_rows()[0][1] == "pending"
    # a second mass message within ten minutes: the retelling warns about the first one
    say(model, "и ещё раз напомни всем", lambda f: remind_all(now=True, topic="Совещание переносится"))
    assert told(tgacc, "7")[-1].startswith("Внимание: 1 мин назад уже была рассылка «Совещание в понедельник» (3 чел.).")
    say(model, "стоп")
    assert told(tgacc, "7")[-1].startswith("Остановила:") and "Никому ничего не ушло" in told(tgacc, "7")[-1]
    assert [r[1] for r in reminder_rows()] == ["cancelled"] and pending.waiting("7") == []
    reminders.run_due()
    assert staff_messages(tgacc) == []
    assert {j["status"] for j in pending.journal()} == {"done", "stopped"}


def test_stop_from_an_employee_touches_only_their_own(tgacc, model, monkeypatch):
    monkeypatch.setattr(reminders, "MASS_DELAY", 120)
    make_meeting(people=(("Иван Петров", "@ivan", ("Смета",)), ("Анна Орлова", "@anna", ("Звонок",)),
                         ("Пётр Сидоров", "@petr", ("Отчёт",))))
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    say(model, "да")
    say(model, "стоп", user_id=42, username="ivan", name="Иван")
    assert told(tgacc, "42")[-1].startswith("Останавливать нечего")
    assert reminder_rows()[0][1] == "pending"


# ----------------------------------------------------------------------------- the alerts of the panel
def test_switching_an_alert_off_and_changing_it(tgacc, model):
    make_meeting()
    director_set()
    alert_id = monday_alert(enabled=True)
    say(model, "выключи напоминание о планёрке", lambda facts: {"reply": "Выключу", "actions": [
        {"type": "meeting_alert_switch", "alert_id": alert_id, "on": False}]})
    assert "перестанет приходить" in told(tgacc, "7")[-1]
    say(model, "да")
    with SessionLocal() as s:
        assert s.get(MeetingAlert, alert_id).enabled is False
    say(model, "перенеси планёрку на 11 и напоминай за полчаса", lambda facts: {"reply": "Поменяю", "actions": [
        {"type": "meeting_alert_edit", "alert_id": alert_id, "meet_time": "11:00", "lead_minutes": 30}]})
    asked = told(tgacc, "7")[-1]
    assert "время 10:00 → 11:00" in asked and "за 15 мин → за 30 мин" in asked and "никому ничего" in asked
    say(model, "да")
    with SessionLocal() as s:
        alert = s.get(MeetingAlert, alert_id)
        assert (alert.meet_time, alert.lead_minutes, alert.enabled) == ("11:00", 30, False)
    assert staff_messages(tgacc) == []


def test_an_alert_that_is_already_on_is_not_switched_again(tgacc, model):
    make_meeting()
    director_set()
    alert_id = monday_alert(enabled=True)
    say(model, "включи напоминание о планёрке", lambda facts: {"reply": "Включу", "actions": [
        {"type": "meeting_alert_switch", "alert_id": alert_id, "on": True}]},
        then={"reply": "Оно уже включено: следующее придёт в понедельник.", "actions": []})
    assert "уже включено" in model.calls[1]["user"] and pending.waiting("7") == []
    assert told(tgacc, "7")[-1] == "Оно уже включено: следующее придёт в понедельник."


def test_an_employee_neither_sees_nor_switches_the_alerts(tgacc, model):
    make_meeting()
    director_set()
    alert_id = monday_alert(enabled=False)
    say(model, "привет", {"reply": "Привет!", "actions": []}, user_id=42, username="ivan", name="Иван")
    assert "meeting_alerts" not in model.calls[-1]["facts"]
    assert agent_skills.denied({"type": "meeting_alert_switch", "alert_id": alert_id, "on": True},
                               agent_skills.Person(employee=object()))


# ----------------------------------------------------------------------------- the panel
def test_the_skills_page_explains_who_does_what_and_keeps_the_threshold(client):
    page = client.get("/skills").text
    assert "Важное — только после «да»" in page and "Директор и админ" in page and "решает проверяющий" in page
    assert 'name="mass_threshold"' in page and 'value="3"' in page
    client.post("/skills/agent", data={"transport": "json", "mass_threshold": "5"}, follow_redirects=False)
    assert settings_store.get("mass_threshold") == 5 and agent_skills.mass_threshold() == 5
    client.post("/skills/agent", data={"transport": "json", "mass_threshold": "1"}, follow_redirects=False)
    assert agent_skills.mass_threshold() == 2                          # never one: that would be every message


def test_the_progress_page_shows_who_confirmed_what(client, tgacc, model):
    make_meeting()
    director_set()
    say(model, "прямо сейчас напомни всем", lambda f: remind_all(now=True))
    say(model, "да")
    page = client.get("/progress?scope=chat").text
    assert "Важное — после «да»" in page and "сделано после «да»" in page and "СЕЙЧАС" in page


def test_the_employee_card_offers_the_admin_level(client):
    with SessionLocal() as s:
        e = Employee(name="Ольга Админ", telegram_chat_id="@olga")
        s.add(e)
        s.commit()
        eid = e.id
    page = client.get(f"/employees/panel?edit={eid}").text
    assert '<option value="admin"' in page and "Админ — как директор" in page
