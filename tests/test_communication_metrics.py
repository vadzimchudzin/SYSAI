import datetime as dt

from app import communication_metrics
from app.db import ConversationMessage, SessionLocal, now


def test_metrics_count_only_selected_recent_chat():
    with SessionLocal() as s:
        s.add_all([
            ConversationMessage(chat_id='1', message_id=1, role='user', text='private',
                                status='agent_done', result={'decision_ms': 100}),
            ConversationMessage(chat_id='1', message_id=2, role='user', text='private',
                                status='agent_failed', result={'decision_ms': 300}),
            ConversationMessage(chat_id='1', message_id=3, role='assistant', text='reply', status='agent_done'),
            ConversationMessage(chat_id='2', message_id=1, role='user', text='other', status='pending'),
            ConversationMessage(chat_id='1', message_id=4, role='user', text='old', status='pending',
                                created_at=now() - dt.timedelta(days=31)),
        ])
        s.commit()
        result = communication_metrics.for_chats(s, {'1', None, ''})
        assert result['incoming'] == 2
        assert result['outgoing'] == 1
        assert result['failed'] == 1
        assert result['pending'] == 0
        assert result['median_decision_ms'] == 200
        assert 'private' not in str(result)


def test_empty_chat_never_selects_everyone():
    with SessionLocal() as s:
        assert communication_metrics.for_chats(s, {None, ''})['incoming'] == 0


def test_metrics_recognize_actual_pending_agent_status():
    with SessionLocal() as s:
        s.add(ConversationMessage(chat_id='1', message_id=1, role='user', text='waiting', status='agent_pending'))
        s.commit()
        assert communication_metrics.for_chats(s, {'1'})['pending'] == 1


def test_employee_scope_filters_transferred_contact_by_event_owner():
    from app.db import Employee, PersonMemory

    with SessionLocal() as s:
        old = Employee(name='QA Old', telegram_chat_id='555554')
        new = Employee(name='QA New', telegram_chat_id='555555')
        s.add_all([old, new]); s.flush()
        # Current mappings have no collision and the summary now belongs to the new employee.
        s.add(PersonMemory(chat_id='555555', employee_id=new.id, summary='Current owner'))
        stamp = now()
        s.add_all([
            ConversationMessage(chat_id='555555', message_id=1, role='user', text='old', status='agent_failed',
                                result={'employee_id': old.id, 'decision_ms': 731}, created_at=stamp),
            ConversationMessage(chat_id='555555', message_id=2, role='assistant', text='old linked', reply_to=1),
            ConversationMessage(chat_id='555555', message_id=3, role='assistant', text='unknown outbound'),
            ConversationMessage(chat_id='555555', message_id=4, role='user', text='unknown inbound',
                                status='agent_pending', result={'decision_ms': 980}),
            ConversationMessage(chat_id='555555', message_id=5, role='user', text='new', status='agent_done',
                                result={'employee_id': new.id, 'decision_ms': 183},
                                created_at=stamp - dt.timedelta(minutes=3)),
            ConversationMessage(chat_id='555555', message_id=6, role='assistant', text='new linked', reply_to=5,
                                created_at=stamp - dt.timedelta(minutes=2)),
            ConversationMessage(chat_id='555555', message_id=7, role='assistant', text='wrong explicit owner',
                                result={'employee_id': new.id}, reply_to=1),
        ])
        s.commit()
        result = communication_metrics.for_employee(s, new.id, {'555555'})
        assert result['incoming'] == result['outgoing'] == 1
        assert result['failed'] == result['pending'] == 0
        assert result['median_decision_ms'] == 183
        assert result['last_contact'].replace(tzinfo=dt.timezone.utc) == stamp - dt.timedelta(minutes=2)


def test_employee_scope_uses_only_same_chat_parent_and_resolves_parent_outside_window():
    with SessionLocal() as s:
        stamp = now()
        s.add_all([
            ConversationMessage(chat_id='permitted', message_id=1, role='user', text='old', status='agent_done',
                                result={'employee_id': 42}, created_at=stamp - dt.timedelta(days=31)),
            ConversationMessage(chat_id='permitted', message_id=2, role='assistant', text='recent reply', reply_to=1),
            ConversationMessage(chat_id='other', message_id=3, role='user', text='colliding message id',
                                result={'employee_id': 42}),
            ConversationMessage(chat_id='permitted', message_id=4, role='assistant', text='wrong chat', reply_to=3),
            ConversationMessage(chat_id='permitted', message_id=5, role='assistant', text='explicit owner',
                                result={'employee_id': 42}),
            ConversationMessage(chat_id='permitted', message_id=6, role='user', text='malformed owner',
                                result={'employee_id': True}),
        ])
        s.commit()
        result = communication_metrics.for_employee(s, 42, {'permitted'})
        assert result['incoming'] == 0
        assert result['outgoing'] == 2
        assert communication_metrics.for_employee(s, 1, {'permitted'})['incoming'] == 0
