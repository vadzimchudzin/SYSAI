"""Сияй sees the day and comes back to the requests she lost (siyai_brain.py).

Regression: after the Telegram session dropped, «переделай PDF с логотипом» failed three times, fell out of the
conversation and she made an excuse instead of doing it; on «привет» she did not know today's meetings and tasks."""
import datetime as dt
import uuid
from types import SimpleNamespace

from app import agent, calendars, deadlines, siyai_brain
from app.db import CalendarEvent, ConversationMessage, Employee, SessionLocal, Task, now


def _chat():
    return "brain-" + uuid.uuid4().hex[:10]


def test_failed_request_comes_back_once():
    chat = _chat()
    with SessionLocal() as s:
        lost = ConversationMessage(chat_id=chat, message_id=1, role="user", status="agent_failed",
                                   text="переделай PDF с логотипом", error="Telegram disconnected", result={})
        fine = ConversationMessage(chat_id=chat, message_id=2, role="user", status="agent_done", text="ок", result={})
        s.add_all([lost, fine])
        s.commit()
        current = ConversationMessage(chat_id=chat, message_id=3, role="user", status="agent_pending",
                                      text="привет", result={})
        s.add(current)
        s.commit()
        left = siyai_brain.unfinished(s, chat, current.id)
        assert [u["text"] for u in left] == ["переделай PDF с логотипом"]
        assert "Telegram disconnected" in left[0]["problem"]
        siyai_brain.close(s, [u["id"] for u in left])
        s.commit()
        assert siyai_brain.unfinished(s, chat, current.id) == []  # raised once, not with every message


def test_old_failure_is_not_raised():
    chat = _chat()
    with SessionLocal() as s:
        old = ConversationMessage(chat_id=chat, message_id=1, role="user", status="agent_failed", text="давно",
                                  result={}, created_at=now() - dt.timedelta(days=5))
        s.add(old)
        s.commit()
        assert siyai_brain.unfinished(s, chat, old.id + 1000) == []


def test_agenda_own_and_everyone(monkeypatch):
    suffix = uuid.uuid4().hex[:8]
    today = deadlines.today()
    with SessionLocal() as s:
        me = Employee(name=f"Анна {suffix}", active=True, email=f"anna{suffix}@x.by")
        other = Employee(name=f"Борис {suffix}", active=True)
        s.add_all([me, other])
        s.flush()
        s.add_all([Task(title=f"мой срок {suffix}", assignee_id=me.id, status="sent", deadline=today),
                   Task(title=f"чужая просрочка {suffix}", assignee_id=other.id, status="in_progress",
                        deadline=today - dt.timedelta(days=2)),
                   Task(title=f"далёкая {suffix}", assignee_id=me.id, status="sent",
                        deadline=today + dt.timedelta(days=10))])
        s.add(CalendarEvent(uid=f"ev-{suffix}", title=f"Планёрка {suffix}",
                            starts_at=now() + dt.timedelta(hours=1),
                            attendees=[{"name": me.name, "email": me.email, "status": "ACCEPTED"}]))
        s.flush()
        monkeypatch.setattr(calendars, "configured", lambda: True)
        mine = siyai_brain.agenda(s, me, everyone=False)
        titles = [t["title"] for t in mine["tasks"]]
        assert f"мой срок {suffix}" in titles
        assert f"чужая просрочка {suffix}" not in titles and f"далёкая {suffix}" not in titles
        assert any(m["title"] == f"Планёрка {suffix}" for m in mine["meetings"])
        theirs = siyai_brain.agenda(s, other, everyone=False)
        assert not any(m["title"] == f"Планёрка {suffix}" for m in theirs["meetings"])
        boss = siyai_brain.agenda(s, None, everyone=True)
        late = next(t for t in boss["tasks"] if t["title"] == f"чужая просрочка {suffix}")
        assert late["who"] == other.name and "просрочена" in late["state"]
        s.rollback()


def test_context_carries_agenda_and_unfinished():
    chat = _chat()
    with SessionLocal() as s:
        lost = ConversationMessage(chat_id=chat, message_id=1, role="user", status="agent_failed",
                                   text="пришли отчёт", result={})
        s.add(lost)
        s.commit()
        row = SimpleNamespace(chat_id=chat, id=lost.id + 1, text="привет")
        ctx = agent._context(s, row, {"name": "Директор"}, None, reviewer=True, full=True, director=True)
        assert "agenda" in ctx and set(ctx["agenda"]) == {"meetings", "tasks"}
        assert [u["text"] for u in ctx["unfinished"]] == ["пришли отчёт"]


def test_rules_reach_the_model():
    system = agent._system("json") + agent._system("tools")
    assert "agenda" in system and "unfinished" in system and "портрет" in system
