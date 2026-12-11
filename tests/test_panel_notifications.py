from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient

from app import accounts, agent_skills, panel_notifications, settings_store
from app.db import PanelNotification, SessionLocal, User, AIProfileAudit


def make_user(name='siyai', role='ai_employee'):
    accounts.create_user(name, 'correct-horse', role, by='sysai', display_name='Сияй')
    with SessionLocal() as s:
        return s.query(User).filter_by(username=name).one().id


def test_notification_is_private_persistent_and_idempotent(client):
    uid = make_user()
    other = make_user('another', 'user')
    for _ in range(2):
        assert panel_notifications.create([uid, uid], 'План', '<script>test</script>', author='director', key='pending:1')['count'] == 1
    with SessionLocal() as s:
        row = s.query(PanelNotification).one()
        nid = row.id
        assert row.created_by == 'director'
    assert panel_notifications.inbox(other) == []
    assert panel_notifications.mark_read(nid, other) is False
    assert panel_notifications.mark_read(nid, uid) is True
    assert panel_notifications.inbox(uid)[0]['read_at'] is not None
    with pytest.raises(ValueError):
        panel_notifications.create([uid], 'Different', 'body', author='director', key='pending:1')


def test_invalid_recipient_cannot_partially_save():
    uid = make_user()
    with pytest.raises(ValueError):
        panel_notifications.create([uid, 999999], 'Title', 'body', author='director', key='pending:2')
    assert panel_notifications.inbox(uid) == []
    with pytest.raises(ValueError):
        panel_notifications.create([True], 'Title', 'body', author='director', key='pending:3')


def test_key_binds_full_recipient_set_body_title_and_author():
    a, b, c = [make_user(name, 'user') for name in ('first', 'second', 'third')]
    key = 'pending:fixed-set'

    def create(ids, title='Title', body='Body', author='director'):
        return panel_notifications.create(ids, title, body, author=author, key=key)

    expected = create([a, b])
    assert create([b, a, b]) == expected
    for ids in ([a], [a, b, c], [a, c], [c]):
        with pytest.raises(ValueError, match='уже сохранено'):
            create(ids)
    for fields in ({'title': 'Other'}, {'body': 'Other'}, {'author': 'other'}):
        with pytest.raises(ValueError, match='уже сохранено'):
            create([a, b], **fields)
    assert create([a, b]) == expected
    assert [len(panel_notifications.inbox(i)) for i in (a, b, c)] == [1, 1, 0]


@pytest.mark.parametrize('pair', [(1, 0), (1, 2), (2, 3)], ids=['identical', 'overlap', 'disjoint'])
def test_concurrent_creates_commit_only_one_complete_set(pair):
    ids = [make_user(f'recipient-{i}', 'user') for i in range(4)]
    batches = ([ids[0], ids[1]], [ids[i] for i in pair])
    key = 'pending:concurrent'
    ready = Barrier(2, timeout=5)

    def create(recipients):
        ready.wait()
        try:
            return panel_notifications.create(recipients, 'Title', 'Body', author='director', key=key)
        except ValueError as exc:
            assert 'уже сохранено' in str(exc)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, batches))
    accepted = [res['recipient_ids'] for res in results if res is not None]
    assert len(accepted) == (2 if set(batches[0]) == set(batches[1]) else 1)
    with SessionLocal() as s:
        rows = s.query(PanelNotification).filter_by(idempotency_key=key).all()
        assert sorted(n.recipient_id for n in rows) == accepted[0]
        assert all(batch == accepted[0] for batch in accepted)


def test_ai_role_can_edit_only_profile_and_own_inbox(client):
    uid = make_user()
    panel_notifications.create([uid], 'Personal', '<script>secret</script>', author='director', key='pending:4')
    from app.main import app
    from test_ai_profile_qa import SettingsForm
    with TestClient(app) as c:
        c.post('/login', data={'username': 'siyai', 'password': 'correct-horse'})
        profile = c.get('/ai/profile')
        assert profile.status_code == 200
        revision = SettingsForm(profile.text, '/ai/profile').values['profile_revision']
        for path in ('/settings', '/admin/users', '/ai'):
            assert c.get(path).status_code == 403
        assert c.post('/notifications/create', data={'recipient_ids': uid, 'title': 'x', 'body': 'x'}).status_code == 403
        r = c.get('/notifications')
        assert r.status_code == 200 and 'Personal' in r.text
        assert '<script>secret</script>' not in r.text
        assert '&lt;script&gt;secret&lt;/script&gt;' in r.text
        c.post('/ai/profile', data={'profile_revision': revision, 'char_warmth': 5, 'runtime_fast_reply': '1', 'admin_chat_ids': '999'})
        assert settings_store.get('ai_character')['warmth'] == 5
        assert '999' not in str(settings_store.get('admin_chat_ids'))
        with SessionLocal() as s:
            assert s.query(AIProfileAudit).one().actor_id == uid


def test_skill_requires_exact_accounts_confirmation_and_current_access():
    uid = make_user()
    action = {'type': 'notify_panel', 'recipient_ids': [uid], 'title': 'План', 'body': 'Проверить задачу'}
    leader = agent_skills.Person(reviewer=True)
    ctx = {'panel_users': panel_notifications.people()}
    assert not agent_skills.check(action, ctx, leader)
    assert agent_skills.route(action, leader) == 'confirm'
    assert agent_skills.denied(action, agent_skills.Person())
    assert agent_skills.check({**action, 'recipient_ids': [999]}, ctx, leader)
    with pytest.raises(agent_skills.SkillError):
        agent_skills.execute(action, '1', None, 'reviewer')
    from app import pending
    recap = pending.recap(action, '1')
    assert 'siyai' in recap and 'Проверить задачу' in recap and 'да или нет' in recap
    agent_skills.execute({**action, '_confirmation_key': 'pending:5'}, '1', None, 'reviewer')
    assert len(panel_notifications.inbox(uid)) == 1
    with SessionLocal() as s:
        s.get(User, uid).status = 'disabled'
        s.commit()
    with pytest.raises(agent_skills.SkillError):
        agent_skills.execute({**action, '_confirmation_key': 'pending:6'}, '1', None, 'reviewer')


def test_confirmation_saves_once_and_revocation_blocks_it():
    from app import pending
    uid = make_user()
    person = agent_skills.Person(reviewer=True)
    action = {'type': 'notify_panel', 'recipient_ids': [uid], 'title': 'План', 'body': 'Задача'}
    result = agent_skills.run(action, '10', person, 'reviewer')
    assert result['pending'] and panel_notifications.inbox(uid) == []
    reply = pending.on_message('10', 'да', person, 'reviewer')
    assert 'сохранено' in reply['reply']
    assert len(panel_notifications.inbox(uid)) == 1
    assert pending.on_message('10', 'да', person, 'reviewer') is None
    agent_skills.run(action, '20', person, 'reviewer')
    revoked = agent_skills.Person(reviewer=True, skills=frozenset())
    reply = pending.on_message('20', 'да', revoked, 'reviewer')
    assert 'Не сделала' in reply['reply']
    assert len(panel_notifications.inbox(uid)) == 1


def test_admin_browser_retry_does_not_duplicate_notification(client):
    import re
    uid = make_user()
    page = client.get('/notifications')
    key = re.search(r'name="form_key" value="([a-f0-9]+)"', page.text).group(1)
    form = {'form_key': key, 'recipient_ids': uid, 'title': 'Retry', 'body': 'One message'}
    assert client.post('/notifications/create', data=form).status_code == 200
    assert client.post('/notifications/create', data=form).status_code == 200
    assert len(panel_notifications.inbox(uid)) == 1
    other = make_user('different', 'user')
    response = client.post('/notifications/create', data={**form, 'recipient_ids': other}, follow_redirects=False)
    assert 'error=' in response.headers['location']
    assert panel_notifications.inbox(other) == []
    assert client.post('/notifications/create', data={**form, 'form_key': 'forged'}).status_code == 403
