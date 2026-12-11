"""Observed conversation metrics, never psychological or sensitive inferences."""
import datetime as dt
import statistics

from .db import ConversationMessage, now


def for_chats(session, chats, days=30):
    """Aggregate chats without employee attribution; do not use for employee cards."""
    return _aggregate(_recent_rows(session, chats, days), days)


def _recent_rows(session, chats, days):
    chats = {str(chat).strip() for chat in chats if chat and str(chat).strip()}
    if not chats:
        return []
    return session.query(ConversationMessage).filter(
        ConversationMessage.chat_id.in_(chats),
        ConversationMessage.created_at >= now() - dt.timedelta(days=days)).all()


def _recorded_owner(result):
    owner = result.get('employee_id') if isinstance(result, dict) else None
    # Acceptance records a database integer. Unknown or malformed metadata is not ownership.
    return owner if type(owner) is int and owner > 0 else None


def for_employee(session, employee_id, chats, days=30):
    """Count only events with a recorded employee owner, never infer it from today's contact.

    An outgoing event without its own owner can inherit ownership from an explicitly linked
    incoming event in the same chat. Unlinked legacy outgoing events are excluded, even if
    PersonMemory currently points to the employee: its owner can change after a reassignment.
    """
    if type(employee_id) is not int or employee_id <= 0:
        return _aggregate([], days)
    rows = _recent_rows(session, chats, days)
    parents = {(row.chat_id, row.message_id): _recorded_owner(row.result) for row in rows
               if row.role == 'user' and row.message_id is not None}
    # A response can be in the window with an older parent. Resolve only referenced message IDs.
    missing = {}
    for row in rows:
        if row.role == 'assistant' and row.reply_to is not None and (row.chat_id, row.reply_to) not in parents:
            missing.setdefault(row.chat_id, set()).add(row.reply_to)
    for chat, ids in missing.items():
        ids = list(ids)
        for start in range(0, len(ids), 500):
            incoming = session.query(ConversationMessage.message_id, ConversationMessage.result).filter(
                ConversationMessage.chat_id == chat, ConversationMessage.role == 'user',
                ConversationMessage.message_id.in_(ids[start:start + 500]))
            parents.update({(chat, message_id): _recorded_owner(result) for message_id, result in incoming})

    def belongs(row):
        owner = _recorded_owner(row.result)
        if row.role == 'user':
            return owner == employee_id
        if row.role == 'assistant':
            parent = parents.get((row.chat_id, row.reply_to))
            if owner is not None and parent is not None and owner != parent:
                return False
            return (owner if owner is not None else parent) == employee_id
        return False

    return _aggregate((row for row in rows if belongs(row)), days)


def _aggregate(rows, days):
    result = {'days': days, 'incoming': 0, 'outgoing': 0, 'failed': 0,
              'pending': 0, 'median_decision_ms': None, 'last_contact': None}
    timings = []
    for row in rows:
        if row.role == 'user':
            result['incoming'] += 1
            result['failed'] += row.status == 'agent_failed'
            result['pending'] += row.status == 'agent_pending'
            timing = row.result.get('decision_ms') if isinstance(row.result, dict) else None
            if isinstance(timing, (int, float)) and not isinstance(timing, bool) and timing >= 0:
                timings.append(timing)
        elif row.role == 'assistant' and not (row.result or {}).get('failure_notice'):
            result['outgoing'] += 1
        if row.created_at and (result['last_contact'] is None or row.created_at > result['last_contact']):
            result['last_contact'] = row.created_at
    if timings:
        result['median_decision_ms'] = round(statistics.median(timings))
    return result
