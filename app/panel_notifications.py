"""Explicit-recipient cabinet notifications, with idempotent storage and attribution."""
from hashlib import sha256

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .db import PanelNotification, SessionLocal, User, now


def people():
    with SessionLocal() as s:
        return [{'id': u.id, 'name': u.display_name or u.username, 'username': u.username}
                for u in s.query(User).filter_by(status='approved').order_by(User.id).all()]


def _lock_key(session, key):
    # A unique (recipient_id, key) cannot arbitrate concurrent disjoint recipient sets.
    # Lock before looking up the key, including when it has no rows yet.
    dialect = session.get_bind().dialect.name
    if dialect == 'sqlite':
        session.execute(text('BEGIN IMMEDIATE'))
    elif dialect == 'postgresql':
        digest = sha256(f'sysai:panel_notifications:{key}'.encode()).digest()
        lock_id = int.from_bytes(digest[:8], 'big', signed=True)
        session.execute(text('SELECT pg_advisory_xact_lock(:lock_id)'), {'lock_id': lock_id})
    else:
        raise ValueError('Хранилище не поддерживает безопасное сохранение уведомлений.')


def create(recipient_ids, title, body, *, author, key, source_chat=''):
    if not isinstance(recipient_ids, (list, tuple)) or not recipient_ids or len(recipient_ids) > 100:
        raise ValueError('Укажите от одного до ста адресатов кабинета.')
    if any(type(i) is not int or i <= 0 for i in recipient_ids):
        raise ValueError('Адресаты должны быть выбраны из учётных записей кабинета.')
    ids = sorted(set(recipient_ids))
    title, body = str(title or '').strip(), str(body or '').strip()
    if not title or len(title) > 120 or not body or len(body) > 4000:
        raise ValueError('Нужны заголовок до 120 символов и текст до 4000 символов.')
    author = str(author or '')
    if not author or len(author) > 120 or not isinstance(key, str) or not key or len(key) > 120:
        raise ValueError('Не указаны автор или идентификатор подтверждённого поручения.')
    with SessionLocal() as s:
        _lock_key(s, key)
        existing = s.query(PanelNotification).filter_by(idempotency_key=key).all()
        if existing and ({n.recipient_id for n in existing} != set(ids) or any(
            (n.title, n.body, n.created_by) != (title, body, author) for n in existing
        )):
            raise ValueError('Это поручение уже сохранено с другими адресатами, содержимым или автором.')
        users = s.query(User).filter(User.id.in_(ids), User.status == 'approved').all()
        if len(users) != len(ids):
            raise ValueError('Один из адресатов отсутствует или отключён. Уточните адресатов.')
        if not existing:
            s.add_all(PanelNotification(recipient_id=uid, title=title, body=body, created_by=author,
                                        source_chat=str(source_chat)[:40], idempotency_key=key) for uid in ids)
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                raise ValueError('Не удалось сохранить уведомление. Повторите поручение.') from None
    return {'recipient_ids': ids, 'count': len(ids)}


def inbox(user_id):
    with SessionLocal() as s:
        rows = s.query(PanelNotification).filter_by(recipient_id=user_id).order_by(
            PanelNotification.created_at.desc(), PanelNotification.id.desc()).limit(200).all()
        return [{'id': n.id, 'title': n.title, 'body': n.body, 'created_by': n.created_by,
                 'created_at': n.created_at, 'read_at': n.read_at} for n in rows]


def mark_read(notification_id, user_id):
    with SessionLocal() as s:
        row = s.query(PanelNotification).filter_by(id=notification_id, recipient_id=user_id).first()
        if row is None:
            return False
        if row.read_at is None:
            row.read_at = now()
            s.commit()
        return True
