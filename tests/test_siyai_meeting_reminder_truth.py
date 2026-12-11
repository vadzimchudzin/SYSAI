"""Exercise the Telegram agent with synthetic senders and a real temporary database."""
import datetime as dt

import pytest

from app import agent, meeting_alerts, reminders, settings_store, userbot
from app.db import ConversationMessage, Employee, MeetingAlert, Reminder, SessionLocal


MISSING = ("у меня нормально , можешь поставить напоминание в SYSAI на четверг "
           "тема совещаине , участник только я один , на след чт")
EXPLICIT = "Поставь напоминание в SYSAI на следующий четверг в 14:23, тема совещание, только мне"
FRIDAY = dt.datetime(2026, 12, 11, 11, 10)
CHAT = "42017"


@pytest.fixture
def sandbox(monkeypatch):
    settings_store.set_many({"director_chat_ids": [CHAT]})
    with SessionLocal() as s:
        employees = [Employee(name="Вадим (тест)", telegram_user_id=CHAT),
                     Employee(name="Другой получатель", telegram_user_id="42018")]
        s.add_all(employees)
        s.commit()
        employee_id = employees[0].id
    moment = [FRIDAY.replace(tzinfo=reminders.zone())]
    for module in (meeting_alerts, agent, reminders):
        monkeypatch.setattr(module, "now", lambda: moment[0].astimezone(dt.timezone.utc))
    sent = []

    def send(chat, text, **kw):
        sent.append((chat, text))
        return {"message_id": 1000 + len(sent)}

    monkeypatch.setattr(userbot, "send_message", send)
    monkeypatch.setattr(userbot, "ai_mode", lambda: True)
    monkeypatch.setattr(userbot, "ready", lambda: True)
    monkeypatch.setattr(agent.ai_talk, "split_reply", lambda reply: [reply])
    return employee_id, moment, sent


def accept(text, *, number=1):
    row_id = agent._accept({"user_id": CHAT, "username": "qa_vadim", "text": text, "message_id": number})
    with SessionLocal() as s:
        s.get(ConversationMessage, row_id).created_at = FRIDAY.replace(tzinfo=reminders.zone()).astimezone(dt.timezone.utc)
        s.commit()
    return row_id


def test_original_phrase_bypasses_hallucinated_model_and_asks_for_time(sandbox, monkeypatch):
    _, _, sent = sandbox
    calls = []

    def false_success(*args, **kwargs):
        calls.append(1)
        return {"reply": "Поставила напоминание: четверг, 16 декабря, 11:00", "actions": [], "memory": ""}

    monkeypatch.setattr(agent.siyai_openclaw, "on", lambda: False)
    monkeypatch.setattr(agent, "decide", false_success)
    agent._process(accept(MISSING))
    assert calls == []
    [(chat, reply)] = sent
    assert chat == CHAT
    assert "четверг, 17.12.2026" in reply
    assert "Во сколько" in reply and "ещё не создано" in reply
    assert "16.12" not in reply and "11:00" not in reply
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == s.query(Reminder).count() == 0


def test_complete_request_persists_panel_alert_and_queues_for_self_only(sandbox):
    employee_id, moment, sent = sandbox
    row_id = accept(EXPLICIT)
    agent._process(row_id)
    with SessionLocal() as s:
        alert = s.query(MeetingAlert).one()
        alert_id = alert.id
        assert alert.recipients == [employee_id]
        assert alert.once_date == dt.date(2026, 12, 17)
        assert alert.meet_time == "14:23" and alert.enabled
        assert s.get(ConversationMessage, row_id).result["outcomes"] == [{"done": True, "meeting_alert_id": alert_id}]
    [(chat, reply)] = sent
    assert chat == CHAT and f"№{alert_id}" in reply and "14:23" in reply
    assert meeting_alerts.page_data(alert_id)["edit"]["id"] == alert_id
    moment[0] = dt.datetime(2026, 12, 17, 14, 8, tzinfo=reminders.zone())
    meeting_alerts.run_due()
    meeting_alerts.run_due()
    with SessionLocal() as s:
        reminder = s.query(Reminder).one()
        assert [item["ref"] for item in reminder.recipients] == [CHAT]
        assert not s.get(MeetingAlert, alert_id).enabled


@pytest.mark.parametrize("text", [
    EXPLICIT.replace("только мне", "всем"),
    EXPLICIT.replace("только мне", "только мне и коллеге"),
    EXPLICIT.replace("четверг", "четверг, 16 декабря"),
    EXPLICIT.replace("14:23", "25:00"),
])
def test_ambiguous_or_broadcast_request_does_not_write(sandbox, text):
    _, _, sent = sandbox
    agent._process(accept(text))
    assert "Не поставила" in sent[0][1]
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0


def test_revoked_permission_and_wrong_directory_contact_do_not_write(sandbox):
    employee_id, _, sent = sandbox
    row_id = accept(EXPLICIT)
    settings_store.set_many({"director_chat_ids": []})
    agent._process(row_id)
    assert "нужен доступ" in sent[0][1]
    settings_store.set_many({"admin_chat_ids": [CHAT]})
    row_id = accept(EXPLICIT, number=2)
    with SessionLocal() as s:
        s.get(Employee, employee_id).telegram_chat_id = "42018"
        s.commit()
    agent._process(row_id)
    assert "Не удалось подтвердить" in sent[1][1]
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0


def test_send_failure_does_not_create_second_alert_on_retry(sandbox, monkeypatch):
    _, _, sent = sandbox
    row_id = accept(EXPLICIT)
    send = userbot.send_message

    def unavailable(chat, text, **kw):
        raise RuntimeError("Synthetic Telegram outage")

    with monkeypatch.context() as m:
        m.setattr(userbot, "send_message", unavailable)
        with pytest.raises(RuntimeError, match="Synthetic Telegram outage"):
            agent._process(row_id)
    assert userbot.send_message is send
    agent._process(row_id)
    with SessionLocal() as s:
        alert = s.query(MeetingAlert).one()
        assert f"№{alert.id}" in sent[0][1]


def test_commit_failure_never_sends_success(sandbox, monkeypatch):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    _, _, sent = sandbox
    row_id = accept(EXPLICIT)

    def fail_commit(session):
        if any(isinstance(item, MeetingAlert) for item in session.identity_map.values()):
            raise RuntimeError("Synthetic save failure")

    event.listen(Session, "before_commit", fail_commit)
    try:
        with pytest.raises(RuntimeError, match="Synthetic save failure"):
            agent._process(row_id)
    finally:
        event.remove(Session, "before_commit", fail_commit)
    assert sent == []
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0
        assert not s.get(ConversationMessage, row_id).result.get("decision")


def test_time_only_followup_uses_original_day_and_retry_preserves_one_alert(sandbox, monkeypatch):
    employee_id, _, sent = sandbox
    first = accept(MISSING)
    agent._process(first)
    assert "ответить только временем" in sent[0][1]
    followup = accept("в 11:00", number=2)
    with monkeypatch.context() as m:
        def unavailable(*args, **kwargs):
            raise RuntimeError("Synthetic Telegram outage")
        m.setattr(userbot, "send_message", unavailable)
        with pytest.raises(RuntimeError, match="Synthetic Telegram outage"):
            agent._process(followup)
    agent._process(followup)
    agent._process(accept("в 11:00", number=3))
    with SessionLocal() as s:
        alert = s.query(MeetingAlert).one()
        assert alert.recipients == [employee_id]
        assert alert.once_date == dt.date(2026, 12, 17) and alert.meet_time == "11:00"
        assert s.get(ConversationMessage, followup).result["outcomes"][0]["meeting_alert_id"] == alert.id
        assert f"№{alert.id}" in sent[1][1]
    assert "не создано" in sent[2][1]


@pytest.mark.parametrize("text", [MISSING.replace("только я один", "я и коллега"),
                                    MISSING.replace("на четверг", "на среду"),
                                    MISSING.replace("можешь", "не нужно")])
def test_ambiguous_request_does_not_authorize_a_time_only_followup(sandbox, text):
    _, _, sent = sandbox
    row_id = accept(text)
    agent._process(row_id)
    agent._process(accept("в 11:00", number=2))
    with SessionLocal() as s:
        assert "meeting_alert_time_requested" not in s.get(ConversationMessage, row_id).result
        assert s.query(MeetingAlert).count() == 0
    assert "не создано" in sent[1][1]


def test_reviewer_without_admin_rights_does_not_gain_panel_creation(sandbox):
    _, _, sent = sandbox
    settings_store.set_many({"director_chat_ids": [], "approver_chat_ids": [CHAT]})
    agent._process(accept(EXPLICIT))
    assert "нужен доступ" in sent[0][1]
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0


def test_time_reply_cannot_reuse_expired_clarification(sandbox):
    _, _, sent = sandbox
    agent._process(accept(MISSING))
    followup = accept("в 11:00", number=2)
    with SessionLocal() as s:
        row = s.get(ConversationMessage, followup)
        row.created_at += dt.timedelta(hours=25)
        s.commit()
    agent._process(followup)
    assert "уже не актуален" in sent[1][1]
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0


def test_configured_telegram_admin_can_complete_their_own_alert(sandbox):
    employee_id, _, sent = sandbox
    settings_store.set_many({"director_chat_ids": [], "admin_chat_ids": [CHAT]})
    agent._process(accept(MISSING))
    agent._process(accept("в 11:00", number=2))
    with SessionLocal() as s:
        alert = s.query(MeetingAlert).one()
        assert alert.recipients == [employee_id]
        assert f"№{alert.id}" in sent[1][1]


def test_time_reply_does_not_reuse_a_clarification_after_an_unrelated_message(sandbox, monkeypatch):
    _, _, sent = sandbox
    monkeypatch.setattr(agent.siyai_openclaw, "on", lambda: False)
    monkeypatch.setattr(agent, "decide", lambda *a, **kw: {"reply": "Что хотите сделать?", "actions": [], "memory": ""})
    agent._process(accept(MISSING))
    agent._process(accept("обсудим что-нибудь другое", number=2))
    agent._process(accept("в 11:00", number=3))
    assert sent[-1][1] == "Что хотите сделать?"
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0


def test_invalid_time_never_reaches_model_and_can_be_corrected(sandbox, monkeypatch):
    _, _, sent = sandbox
    monkeypatch.setattr(agent, "decide", lambda *a, **kw: pytest.fail("invalid alert time reached the model"))
    agent._process(accept(MISSING))
    agent._process(accept("в 25:00", number=2))
    with SessionLocal() as s:
        assert s.query(MeetingAlert).count() == 0
    assert "Такого времени нет" in sent[1][1] and "ещё не создано" in sent[1][1]
    agent._process(accept("в 11:00", number=3))
    with SessionLocal() as s:
        alert = s.query(MeetingAlert).one()
        assert f"№{alert.id}" in sent[2][1] and alert.meet_time == "11:00"
