from concurrent.futures import Future

from app import agent
from app.db import ConversationMessage, SessionLocal


def test_pending_poll_does_not_enqueue_same_message_twice(monkeypatch):
    calls = []
    future = Future()
    class Pool:
        def submit(self, fn, row):
            calls.append((fn, row))
            return future
    monkeypatch.setattr(agent, 'POOL', Pool())
    monkeypatch.setattr(agent, '_queued', set())
    agent._submit(123)
    agent._submit(123)
    assert len(calls) == 1
    future.set_result(None)
    assert not agent._queued


def test_failure_notice_is_sent_once_and_remembered_verbatim(monkeypatch):
    calls = []
    monkeypatch.setattr(agent.userbot, 'send_message',
                        lambda chat, text, **kw: calls.append(text) or {'message_id': 2})
    with SessionLocal() as s:
        row = ConversationMessage(chat_id='42', message_id=1, role='user', status='agent_failed', text='test', result={})
        s.add(row)
        s.commit()
        row_id = row.id
    agent._notify_failure(row_id)
    agent._notify_failure(row_id)
    assert len(calls) == 1
    with SessionLocal() as s:
        assert s.get(ConversationMessage, row_id).result['failure_notified'] is True
        saved = s.query(ConversationMessage).filter_by(role='assistant').one()
        assert saved.text == calls[0]


def test_failed_delivery_remains_visible_without_claiming_success(monkeypatch):
    def unavailable(*args, **kw):
        raise RuntimeError('delivery unavailable')
    monkeypatch.setattr(agent.userbot, 'send_message', unavailable)
    with SessionLocal() as s:
        row = ConversationMessage(chat_id='42', message_id=1, role='user', status='agent_failed', text='test', result={})
        s.add(row)
        s.commit()
        row_id = row.id
    agent._notify_failure(row_id)
    with SessionLocal() as s:
        assert not s.get(ConversationMessage, row_id).result.get('failure_notified')


def test_reviewer_controls_broadcast_without_becoming_commander():
    from app import agent_skills, settings_store
    settings_store.set_many({'director_chat_ids': ['director']})
    person = agent_skills.Person(reviewer=True)
    assert not person.commander
    assert agent_skills.route({'type': 'remind', 'to': 'all', 'text': 'Meeting tomorrow'}, person) == 'confirm'
    assert agent_skills.route({'type': 'meeting_alert_switch'}, person) == 'confirm'
    assert agent_skills.route({'type': 'meeting_alert_edit'}, person) == 'confirm'
    assert agent_skills.route({'type': 'remind', 'to': 'all'}, agent_skills.Person()) == 'reviewers'


def test_multiple_pending_rows_of_one_chat_use_only_one_worker(monkeypatch):
    calls = []
    future = Future()
    class Pool:
        def submit(self, fn, row):
            calls.append(row)
            return future
    monkeypatch.setattr(agent, 'POOL', Pool())
    monkeypatch.setattr(agent, '_queued', set())
    with SessionLocal() as s:
        rows = [ConversationMessage(chat_id=chat, message_id=i, role='user', status='agent_pending', text='test')
                for i, chat in enumerate(['same', 'same', 'other'], 1)]
        s.add_all(rows)
        s.commit()
        ids = [r.id for r in rows]
    for rid in ids:
        agent._submit(rid)
    assert calls == [ids[0], ids[2]]
    future.set_result(None)


def test_burst_preserves_second_message_after_long_first():
    with SessionLocal() as s:
        a = ConversationMessage(chat_id='burst', message_id=1, role='user', status='agent_pending', text='a' * 4000)
        b = ConversationMessage(chat_id='burst', message_id=2, role='user', status='agent_pending', text='КЕДР-47')
        s.add_all([a,b]); s.commit(); aid, bid = a.id,b.id
    assert agent._merge_burst('burst') == aid
    with SessionLocal() as s:
        assert s.get(ConversationMessage, aid).text.endswith('КЕДР-47')
        assert s.get(ConversationMessage, bid).status == 'agent_merged'
    from app import dialog_memory
    assert dialog_memory.recall('burst', 'КЕДР-47')


def test_blank_model_response_never_marks_conversation_done(monkeypatch):
    from app import dialog_memory
    monkeypatch.setattr(agent, '_decide', lambda *a, **kw: {'reply': '', 'actions': [], 'memory': ''})
    monkeypatch.setattr(dialog_memory, 'schedule', lambda *a, **kw: None)
    with SessionLocal() as s:
        r = ConversationMessage(chat_id='blank', message_id=1, role='user', status='agent_pending', text='Ответь', result={'full_access': True})
        s.add(r); s.commit(); rid=r.id
    agent.process(rid)
    with SessionLocal() as s:
        row = s.get(ConversationMessage,rid)
        assert row.status != 'agent_done'
        assert 'пустой ответ' in row.error


def test_blank_response_retry_asks_model_again(monkeypatch):
    from app import dialog_memory
    answers = iter([{'reply': '', 'actions': [], 'memory': ''},
                    {'reply': 'Теперь отвечаю.', 'actions': [], 'memory': ''}])
    calls = []
    def decide(*args, **kwargs):
        calls.append(True)
        return next(answers)
    monkeypatch.setattr(agent, '_decide', decide)
    monkeypatch.setattr(dialog_memory, 'schedule', lambda *a, **kw: None)
    monkeypatch.setattr(agent.userbot, 'send_message', lambda *a, **kw: {'message_id': 9})
    with SessionLocal() as s:
        row = ConversationMessage(chat_id='retry-blank', message_id=1, role='user',
                                  status='agent_pending', text='Ответь', result={'full_access': True})
        s.add(row); s.commit(); rid = row.id
    agent.process(rid)
    with SessionLocal() as s:
        assert 'decision' not in s.get(ConversationMessage, rid).result
    agent.process(rid)
    assert len(calls) == 2
    with SessionLocal() as s:
        assert s.get(ConversationMessage, rid).status == 'agent_done'


def test_burst_accounts_for_document_note_without_losing_overflow():
    with SessionLocal() as s:
        rows = [ConversationMessage(chat_id='document-burst', message_id=i + 1, role='user',
                                    status='agent_pending', text='x' * (4000 if i < 11 else 3988),
                                    result={'document': {'document_id': i + 1, 'filename': f'file-{i}.txt'}})
                for i in range(12)]
        s.add_all(rows)
        s.commit()
        first, last = rows[0].id, rows[-1].id
    assert agent._merge_burst('document-burst') == first
    with SessionLocal() as s:
        lead, overflow = s.get(ConversationMessage, first), s.get(ConversationMessage, last)
        assert len(lead.text) <= 48000 and 'file-0.txt' in lead.text
        assert overflow.status == 'agent_pending' and overflow.text == 'x' * 3988
        assert len(lead.result['documents']) == 11


def test_reply_utf16_chunks_resume_after_partial_delivery(monkeypatch):
    from app import dialog_memory, settings_store
    text = '🚀' * 2500 + 'кириллица' * 200
    settings_store.set_many({'ai_runtime': {'reply_chars': 12000}})
    monkeypatch.setattr(agent, '_decide', lambda *a, **kw: {'reply': text, 'actions': [], 'memory': ''})
    monkeypatch.setattr(dialog_memory, 'schedule', lambda *a, **kw: None)
    delivered, attempts = [], []

    def send(chat, part, **kw):
        assert chat == 'unicode'
        assert len(part.encode('utf-16-le')) // 2 <= 3800
        attempts.append(part)
        if len(attempts) == 2:
            raise RuntimeError('synthetic delivery failure')
        delivered.append(part)
        return {'message_id': 100 + len(delivered)}

    monkeypatch.setattr(agent.userbot, 'send_message', send)
    with SessionLocal() as s:
        row = ConversationMessage(chat_id='unicode', message_id=1, role='user', text='Ответь',
                                  status='agent_pending', result={'full_access': True})
        s.add(row)
        s.commit()
        rid = row.id
    agent.process(rid)
    with SessionLocal() as s:
        row = s.get(ConversationMessage, rid)
        assert row.status == 'agent_pending' and row.result['reply_parts'] == 1
    agent.process(rid)
    assert ''.join(delivered) == text and attempts[1] == attempts[2]
    with SessionLocal() as s:
        assert s.get(ConversationMessage, rid).status == 'agent_done'


def test_model_history_respects_minimum_char_budget_and_chat_boundary(monkeypatch):
    from app import dialog_memory, settings_store
    settings_store.set_many({'ai_runtime': {'history_chars': 4000}})
    context = {}

    def decide(system, ctx, *a, **kw):
        context.update(ctx)
        return {'reply': 'Ответ', 'actions': [], 'memory': ''}

    monkeypatch.setattr(agent, '_decide', decide)
    monkeypatch.setattr(dialog_memory, 'schedule', lambda *a, **kw: None)
    monkeypatch.setattr(agent.userbot, 'send_message', lambda *a, **kw: {'message_id': 9})
    with SessionLocal() as s:
        s.add_all([
            ConversationMessage(chat_id='history-own', message_id=1, role='assistant',
                                status='agent_done', text='своё ' * 1000),
            ConversationMessage(chat_id='other', message_id=1, role='assistant',
                                status='agent_done', text='НЕ ТОТ ЧАТ'),
        ])
        s.flush()
        row = ConversationMessage(chat_id='history-own', message_id=2, role='user', status='agent_pending',
                                  text='Продолжи', result={'full_access': True})
        s.add(row)
        s.commit()
        rid = row.id
    agent.process(rid)
    [message] = context['history']
    assert message['text'].startswith('своё ') and message['text'].endswith('…')
    assert len(message['text']) <= 4000
