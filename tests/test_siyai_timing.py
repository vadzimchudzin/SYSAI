"""«Скорость последних ответов» on her tab: the brain, the model and the seconds, without the message texts."""
import datetime as dt

from app import agent
from app.db import ConversationMessage, Employee, SessionLocal, now

from tests.test_ai_mode import incoming, model, tgacc  # noqa: F401 — fixtures


def add(message_id, status, result, text="секретный текст сообщения"):
    with SessionLocal() as s:
        s.add(ConversationMessage(chat_id="42", message_id=message_id, role="user", status=status, text=text,
                                  result=result, created_at=now() - dt.timedelta(minutes=1)))
        s.commit()


def test_the_tab_shows_brain_model_and_seconds(client):
    add(1, "agent_done", {"name": "Иван", "model": "openclaw/siyai", "transport": "openclaw", "tier": "openclaw",
                          "decision_ms": 12340, "reply_ms": 15000})
    add(2, "agent_done", {"name": "Анна", "model": "google/gemini-2.5-flash", "tier": "light", "decision_ms": 900,
                          "reply_ms": 1500, "brain_error": "OpenClaw не ответил: timeout"})
    page = client.get("/ai").text
    assert "OpenClaw · siyai" in page and "12.3 с" in page and "15.0 с" in page
    assert "встроенный · google/gemini-2.5-flash · Лёгкий" in page and "OpenClaw не ответил: timeout" in page
    assert "секретный текст" not in page


def test_no_answers_yet(client):
    assert "Ответов пока нет" in client.get("/ai").text


def test_an_answer_records_how_long_the_person_waited(tgacc, model):
    with SessionLocal() as s:
        s.add(Employee(name="Иван Петров", telegram_chat_id="@ivan"))
        s.commit()
    model.decisions.append({"reply": "Привет", "actions": []})
    agent.handle_incoming(incoming(text="привет"))
    with SessionLocal() as s:
        result = s.query(ConversationMessage).filter_by(role="user").one().result
    assert result["reply_ms"] >= 0 and result["model"]
