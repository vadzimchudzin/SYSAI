import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from app import agent
from app.db import ConversationMessage, SessionLocal, now


def failed(chat='42', message=1, age=0):
    with SessionLocal() as s:
        row = ConversationMessage(chat_id=chat, message_id=message, role='user', status='agent_failed',
                                  text='Привет', created_at=now() - dt.timedelta(seconds=age), result={})
        s.add(row); s.commit()
        return row.id


def sender(monkeypatch):
    calls = []
    monkeypatch.setattr(agent.userbot, 'send_message',
                        lambda chat, text, **kw: calls.append((chat, kw)) or {'message_id': 200 + len(calls)})
    return calls


def test_two_day_old_failures_never_send_after_restart(monkeypatch):
    calls = sender(monkeypatch)
    ids = [failed(message=i, age=172800) for i in range(1, 5)]
    for rid in ids:
        agent._notify_failure(rid)
    assert calls == []
    with SessionLocal() as s:
        assert all(s.get(ConversationMessage, rid).result['failure_notice_suppressed'] == 'expired' for rid in ids)


def test_four_recent_failures_send_only_latest_reply_once(monkeypatch):
    calls = sender(monkeypatch)
    ids = [failed(message=i) for i in range(1, 5)]
    for rid in ids:
        agent._notify_failure(rid)
    for rid in reversed(ids):
        agent._notify_failure(rid)
    assert len(calls) == 1
    assert calls[0][1]['reply_to'] == 4


def test_cooldown_is_persistent_across_new_failed_messages(monkeypatch):
    calls = sender(monkeypatch)
    agent._notify_failure(failed(message=1))
    second = failed(message=2)
    agent._notify_failure(second)
    assert len(calls) == 1
    with SessionLocal() as s:
        assert s.get(ConversationMessage, second).result['failure_notice_suppressed'] == 'chat_cooldown'


def test_separate_chats_each_get_one_current_notice(monkeypatch):
    calls = sender(monkeypatch)
    agent._notify_failure(failed(chat='42'))
    agent._notify_failure(failed(chat='43'))
    assert len(calls) == 2


def test_latest_successful_request_supersedes_old_failure(monkeypatch):
    calls = sender(monkeypatch)
    rid = failed()
    with SessionLocal() as s:
        s.add(ConversationMessage(chat_id='42', message_id=2, role='user', status='agent_done', text='Спасибо'))
        s.commit()
    agent._notify_failure(rid)
    assert calls == []


def test_old_pending_backlog_never_processes_or_notifies(monkeypatch):
    calls = sender(monkeypatch)
    monkeypatch.setattr(agent.userbot, 'ai_mode', lambda: True)
    processed = []
    monkeypatch.setattr(agent, 'process', lambda rid: processed.append(rid))
    with SessionLocal() as s:
        row = ConversationMessage(chat_id='42', message_id=1, role='user', status='agent_pending',
                                  text='Как дела?', created_at=now() - dt.timedelta(days=2), result={})
        s.add(row); s.commit(); rid = row.id
    agent.run_pending()
    agent.run_pending()
    assert calls == processed == []
    with SessionLocal() as s:
        row = s.get(ConversationMessage, rid)
        assert row.status == 'agent_failed'
        assert row.result['failure_notice_suppressed'] == 'expired_backlog'


def test_uncertain_transport_never_blindly_resends_notice(monkeypatch):
    calls = []
    def uncertain(*args, **kwargs):
        calls.append(1)
        raise RuntimeError('timeout after transport submission')
    monkeypatch.setattr(agent.userbot, 'send_message', uncertain)
    rid = failed()
    agent._notify_failure(rid)
    agent._notify_failure(rid)
    assert len(calls) == 1
    with SessionLocal() as s:
        result = s.get(ConversationMessage, rid).result
        assert result['failure_notice_attempted'] is True
        assert not result.get('failure_notified')


def test_failure_notices_are_not_counted_as_ai_answers(monkeypatch):
    from app import communication_metrics
    sender(monkeypatch)
    agent._notify_failure(failed())
    with SessionLocal() as s:
        metrics = communication_metrics.for_chats(s, ['42'])
        assert metrics['failed'] == 1
        assert metrics['outgoing'] == 0
