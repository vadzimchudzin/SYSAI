"""Local database only. Both generation and delivery are mocked."""
import datetime as dt
import threading
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from app import db, siyai_proactive as proactive

UTC = dt.timezone.utc
NOON = dt.datetime(2026, 5, 12, 12, tzinfo=UTC)


def enable(*ids, **settings):
    return proactive.save({"enabled": True, "timezone": "UTC", "eligible_employee_ids": list(ids), **settings})


def seed(eid=1, chat="101", *, exchanges=2, active=True, learned=True, at=NOON):
    with db.SessionLocal() as s:
        s.add(db.Employee(id=eid, name=f"Employee {eid}", telegram_user_id=chat if learned else "",
                          telegram_chat_id=chat, active=active))
        for n in range(exchanges):
            date = at - dt.timedelta(days=3, hours=exchanges - n)
            s.add_all([db.ConversationMessage(chat_id=chat, message_id=n * 2 + i,
                                             role=role, status="agent_done", text=f"private-{eid}-{role}-{n}",
                                             created_at=date, result={"employee_id": eid} if i == 1 else {})
                       for i, role in ((1, "user"), (2, "assistant"))])
        s.commit()


def tick(send, generate, at=NOON):
    return proactive.tick(send=send, generate=generate, clock=lambda: at)


def test_configuration_and_explicit_transport():
    assert proactive.current()["enabled"] is False
    cleaned = proactive.clean({"enabled": "on", "timezone": "Bad/Zone", "daily_limit": "0",
                               "eligible_employee_ids": "3, 1 3 @name -100",
                               "preferences": {"1": {"opt_out": "on", "style": "formal", "profile": "ignored"}}})
    assert cleaned["enabled"] is False
    assert cleaned["eligible_employee_ids"] == [1, 3]
    assert cleaned["daily_limit"] == 0
    assert cleaned["preferences"] == {"1": {"opt_out": True, "style": "formal"}}
    generator = Mock()
    assert proactive.tick(generate=generator) == "no_transport"
    generator.assert_not_called()
    saved = enable(1, daily_limit=0)
    assert proactive.current() == saved


def test_only_allowlisted_active_known_mutual_chat_reaches_existing_llm(monkeypatch):
    seed(1, "101", learned=False)
    seed(2, "202", active=False)
    seed(3, "303", exchanges=1)
    seed(4, "404")
    seed(5, "505")
    seed(6, "606")
    seed(7, "707")
    with db.SessionLocal() as s:
        s.add(db.Employee(id=8, name="Duplicate alias", telegram_chat_id="707"))
        s.commit()
    enable(1, 2, 3, 4, 5, 7, preferences={"4": {"opt_out": True}, "5": {"style": "formal"}})
    llm = Mock(return_value="Как продвигается наш разговор о проекте?")
    monkeypatch.setattr(proactive.llm, "chat", llm)
    monkeypatch.setattr(proactive.voice, "model", lambda: "test-model")
    send = Mock(return_value=90)
    assert tick(send, None) == "sent"
    send.assert_called_once_with("505", llm.return_value)
    model, messages = llm.call_args.args
    assert model == "test-model"
    assert "ИИ-сотрудница" in messages[0]["content"] and "женского лица" in messages[0]["content"]
    assert "на «вы»" in messages[0]["content"]
    assert "private-5-user-1" in messages[1]["content"]
    assert all(f"private-{eid}-" not in messages[1]["content"] for eid in (1, 2, 3, 4, 6, 7))
    with db.SessionLocal() as s:
        assert s.query(db.ConversationMessage).filter_by(chat_id="505", message_id=90).one().result == {"proactive": True}


@pytest.mark.parametrize("hour, outcome", [(8, "inactive"), (9, "sent"), (19, "sent"), (20, "inactive")])
def test_quiet_hours_are_local_and_cover_midnight(hour, outcome):
    seed()
    enable(1, timezone="Europe/Minsk")
    # UTC day and configured day can differ.
    local_midnight = NOON.replace(hour=0) - dt.timedelta(hours=3)
    send, generate = Mock(return_value=90), Mock(return_value="Привет!")
    assert tick(send, generate, at=local_midnight + dt.timedelta(hours=hour)) == outcome
    assert send.call_count == generate.call_count == int(outcome == "sent")


def test_daily_cap_and_durable_no_repeat_without_new_incoming():
    seed()
    seed(2, "202")
    enable(1, 2, daily_limit=1, interval_minutes=5, cooldown_hours=1)
    send, generate = Mock(side_effect=[91, 92]), Mock(return_value="Привет!")
    assert tick(send, generate) == "sent"
    assert tick(send, generate, NOON + dt.timedelta(hours=2)) == "inactive"
    assert tick(send, generate, NOON + dt.timedelta(days=1)) == "sent"
    assert tick(send, generate, NOON + dt.timedelta(days=2)) == "no_candidate"
    assert [c.args[0] for c in send.call_args_list] == ["101", "202"]


def test_failure_retry_interval_and_ambiguous_send_is_not_replayed():
    seed()
    enable(1, cooldown_hours=1, interval_minutes=5)
    send = Mock(side_effect=TimeoutError)
    generate = Mock(side_effect=[TimeoutError, "Привет!"])
    assert tick(send, generate) == "generation_error"
    assert tick(send, generate, NOON + dt.timedelta(minutes=4)) == "interval"
    assert tick(send, generate, NOON + dt.timedelta(minutes=5)) == "delivery_uncertain"
    assert tick(send, generate, NOON + dt.timedelta(days=1)) == "no_candidate"
    assert send.call_count == 1
    with db.SessionLocal() as s:
        assert s.query(proactive.ProactiveAttempt).one().status == "uncertain"


def test_opt_out_during_generation_prevents_delivery():
    seed()
    enable(1)
    send = Mock()

    def generate(*_):
        enable(1, preferences={"1": {"opt_out": True}})
        return "Не отправится"

    assert tick(send, generate) == "changed"
    send.assert_not_called()


def test_competing_ticks_use_one_claim():
    seed()
    enable(1)
    send = Mock(return_value=90)
    entered, release = threading.Event(), threading.Event()

    def generate(*_):
        entered.set()
        assert release.wait(5)
        return "Привет!"

    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(tick, send, generate)
        try:
            assert entered.wait(5)
            assert tick(send, generate) == "interval"
        finally:
            release.set()
        assert first.result() == "sent"
    send.assert_called_once()


def test_new_exchange_does_not_bypass_cooldown():
    seed()
    enable(1, interval_minutes=5, idle_hours=1, cooldown_hours=48, daily_limit=2)
    send, generate = Mock(side_effect=[90, 91]), Mock(return_value="Привет!")
    assert tick(send, generate) == "sent"
    with db.SessionLocal() as s:
        s.add_all([db.ConversationMessage(chat_id="101", message_id=message_id, role=role,
                                         status="agent_done", text="Новое сообщение", result=result,
                                         created_at=NOON + dt.timedelta(hours=1, minutes=offset))
                   for message_id, role, result, offset in ((93, "user", {"employee_id": 1}, 0),
                                                           (94, "assistant", {}, 1))])
        s.commit()
    assert tick(send, generate, NOON + dt.timedelta(days=1)) == "no_candidate"
    assert tick(send, generate, NOON + dt.timedelta(days=2)) == "sent"


def test_new_inbound_during_generation_invalidates_candidate():
    seed()
    enable(1)
    send = Mock()

    def generate(*_):
        with db.SessionLocal() as s:
            s.add(db.ConversationMessage(chat_id="101", message_id=20, role="user", status="agent_pending",
                                         text="Только что пришло", result={"employee_id": 1}, created_at=NOON))
            s.commit()
        return "Уже неуместно"

    assert tick(send, generate) == "changed"
    send.assert_not_called()


def test_start_requires_transport_and_can_be_stopped(monkeypatch):
    with pytest.raises(ValueError):
        proactive.start(send=None)
    called = threading.Event()
    fake_tick = Mock(side_effect=lambda **_: called.set())
    monkeypatch.setattr(proactive, "tick", fake_tick)
    fake_send = Mock()
    stop = proactive.start(send=fake_send, poll_seconds=60)
    try:
        assert called.wait(5)
    finally:
        stop.set()
    fake_tick.assert_called_once_with(send=fake_send, generate=None)
    fake_send.assert_not_called()


def test_proven_pre_send_delay_reuses_claim_without_spending_quota():
    seed()
    enable(1, interval_minutes=5, daily_limit=1, cooldown_hours=72)
    send = Mock(side_effect=[proactive.PreSendDeferred(), 90])
    generate = Mock(return_value="Привет!")
    assert tick(send, generate) == "delivery_deferred"
    with db.SessionLocal() as s:
        first = s.query(proactive.ProactiveAttempt).one()
        attempt_id = first.id
        assert first.status == "deferred"
        assert s.query(db.ConversationMessage).filter_by(chat_id="101", role="assistant").count() == 2
    assert tick(send, generate, NOON + dt.timedelta(minutes=4)) == "interval"
    assert tick(send, generate, NOON + dt.timedelta(minutes=5)) == "sent"
    assert tick(send, generate, NOON + dt.timedelta(days=4)) == "no_candidate"
    assert send.call_count == 2
    with db.SessionLocal() as s:
        claim = s.query(proactive.ProactiveAttempt).one()
        assert (claim.id, claim.status) == (attempt_id, "sent")


def test_deferred_outreach_is_revalidated_and_opt_out_still_blocks():
    seed()
    enable(1, interval_minutes=5)
    send = Mock(side_effect=proactive.PreSendDeferred)
    generate = Mock(return_value="Привет!")
    assert tick(send, generate) == "delivery_deferred"
    enable(1, interval_minutes=5, preferences={"1": {"opt_out": True}})
    assert tick(send, generate, NOON + dt.timedelta(minutes=5)) == "no_candidate"
    send.assert_called_once()


@pytest.mark.parametrize("field,value", [("timezone", "Europe/Minskk"), ("quiet_start", "25:00")])
def test_invalid_schedule_is_rejected_without_a_partial_write(field, value):
    original = enable(1)
    with pytest.raises(ValueError):
        proactive.save(original | {field: value})
    assert proactive.current() == original
    assert proactive.clean(original | {field: value})["enabled"] is False


def test_retryable_transport_error_is_still_ambiguous():
    from app.telegram import TelegramError

    seed()
    enable(1, cooldown_hours=1, interval_minutes=5)
    send = Mock(side_effect=TelegramError("No acknowledgment", retryable=True, retry_after=60))
    generate = Mock(return_value="Привет!")
    assert tick(send, generate) == "delivery_uncertain"
    assert tick(send, generate, NOON + dt.timedelta(days=4)) == "no_candidate"
    send.assert_called_once()


def test_interruption_after_claim_is_never_replayed():
    seed()
    enable(1, cooldown_hours=1, interval_minutes=5)
    send = Mock(side_effect=KeyboardInterrupt)
    generate = Mock(return_value="Привет!")
    with pytest.raises(KeyboardInterrupt):
        tick(send, generate)
    with db.SessionLocal() as s:
        assert s.query(proactive.ProactiveAttempt.status).scalar() == "reserved"
    assert tick(send, generate, NOON + dt.timedelta(days=4)) == "no_candidate"
    send.assert_called_once()
