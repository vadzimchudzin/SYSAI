import re

import pytest
from fastapi.testclient import TestClient

from app import accounts, settings_store, siyai_proactive, siyai_stories
from app.db import Employee, SessionLocal
from app.main import app


def payload(client):
    text = client.get('/ai/autonomy').text
    token = re.search(r'name="csrf" value="([^"]+)"', text).group(1)
    revision = re.search(r'name="proactive_revision" value="([^"]+)"', text).group(1)
    return {'csrf': token, 'proactive_revision': revision, 'present_siyai_stories': '1',
            'siyai_stories_source': siyai_stories.SOURCE, 'siyai_stories_cadence_minutes': '360',
            'siyai_stories_daily_cap': '2', 'siyai_stories_quiet_from': '21:00',
            'siyai_stories_quiet_to': '09:00', 'timezone': 'Europe/Minsk',
            'quiet_start': '20:00', 'quiet_end': '09:00'}


@pytest.mark.parametrize('role,allowed', [('user',False),('ai_employee',False),('director',True),('reviewer',True)])
def test_only_authorized_roles_manage_outreach(client, role, allowed):
    accounts.create_user('role-test', 'correct-horse', role, by='SYSAI')
    with TestClient(app) as other:
        other.post('/login', data={'username':'role-test','password':'correct-horse'})
        assert other.get('/ai/autonomy').status_code == (200 if allowed else 403)
        assert other.get('/settings').status_code == 403
        assert other.post('/ai/autonomy', data={}).status_code == 403


def test_save_does_not_send_and_preserves_opt_out(client, monkeypatch):
    with SessionLocal() as s:
        e = Employee(name='QA Contact',active=True)
        s.add(e); s.commit(); eid=e.id
    monkeypatch.setattr('app.userbot.send_message', lambda *a,**kw: pytest.fail('real sending forbidden'))
    data=payload(client)
    data.update(enabled='1',eligible_employee_ids=str(eid), **{f'opt_out_{eid}':'1', f'style_{eid}':'warm'})
    assert client.post('/ai/autonomy',data=data).status_code == 200
    saved=siyai_proactive.current()
    assert saved['enabled'] and saved['eligible_employee_ids']==[eid]
    assert saved['preferences'][str(eid)]=={'opt_out':True,'style':'warm'}
    assert not siyai_stories.current()['enabled']


def test_invalid_story_settings_do_not_partially_save(client):
    data=payload(client); data.update(enabled='1',siyai_stories_source='https://evil.invalid/')
    assert 'Разрешена только официальная' in client.post('/ai/autonomy',data=data).text
    assert not siyai_proactive.current()['enabled']


def test_outreach_csrf_is_session_bound(client):
    data=payload(client)
    with TestClient(app) as other:
        other.post('/login',data={'username':'sysai','password':'pw'})
        assert other.post('/ai/autonomy',data=data).status_code==403


def test_startup_hook_registers_tables_but_testing_does_not_start_workers(client, monkeypatch):
    from app import main
    monkeypatch.setattr(main,'_start_siyai_autonomy',lambda:pytest.fail('test startup sends'))
    main.startup()
    with SessionLocal() as s:
        assert s.query(siyai_proactive.ProactiveSettings).count()==0


def test_stale_editor_cannot_erase_opt_out_or_style(client):
    with SessionLocal() as s:
        employee = Employee(name='QA contact', active=True)
        s.add(employee)
        s.commit()
        eid = employee.id
    stale = payload(client)
    with TestClient(app) as other:
        other.post('/login', data={'username': 'sysai', 'password': 'pw'})
        fresh = payload(other)
        fresh.update({f'opt_out_{eid}': '1', f'style_{eid}': 'warm'})
        assert 'Настройки самостоятельной работы сохранены.' in other.post('/ai/autonomy', data=fresh).text
    stale.update({'interval_minutes': '30', f'style_{eid}': 'neutral'})
    response = client.post('/ai/autonomy', data=stale)
    assert 'Настройки самостоятельной работы изменились.' in response.text
    assert 'Настройки самостоятельной работы сохранены.' not in response.text
    saved = siyai_proactive.current()
    assert saved['preferences'][str(eid)] == {'opt_out': True, 'style': 'warm'}
    assert saved['interval_minutes'] != 30
    assert f'name="opt_out_{eid}" value="1" checked' in response.text


def test_stale_editor_cannot_overwrite_story_only_edit(client):
    stale = payload(client)
    with TestClient(app) as other:
        other.post('/login', data={'username': 'sysai', 'password': 'pw'})
        fresh = payload(other)
        # Keep every proactive setting at its current value and change only stories.
        cfg = siyai_proactive.current()
        fresh.update({k: cfg[k] for k in ('quiet_start', 'quiet_end', 'timezone')})
        fresh.update(siyai_stories_cadence_minutes='720')
        assert 'Настройки самостоятельной работы сохранены.' in other.post('/ai/autonomy', data=fresh).text
        assert siyai_proactive.current() == cfg
    response = client.post('/ai/autonomy', data={**stale, 'interval_minutes': '30'})
    assert 'Настройки самостоятельной работы изменились.' in response.text
    assert siyai_stories.current()['cadence_minutes'] == 720
    assert siyai_proactive.current() == cfg


def test_non_ascii_csrf_is_forbidden(client):
    data = payload(client)
    data.update(csrf='неправильный-токен', enabled='1')
    assert client.post('/ai/autonomy', data=data).status_code == 403
    assert not siyai_proactive.current()['enabled']


@pytest.mark.parametrize('field,value,message', [
    ('timezone', 'Europe/Minskk', 'Укажите действительный часовой пояс'),
    ('daily_limit', '21', 'Некорректный параметр инициативы: daily_limit'),
    ('quiet_start', '25:00', 'Укажите тихие часы'),
])
def test_invalid_initiative_atomically_rejects_both_sections(client, field, value, message):
    first = payload(client)
    first.update(enabled='1', siyai_stories_daily_cap='3')
    assert 'Настройки самостоятельной работы сохранены.' in client.post('/ai/autonomy', data=first).text
    old_pro = siyai_proactive.current()
    old_stories = siyai_stories.current()
    revised = payload(client)
    revised.update({field: value, 'siyai_stories_daily_cap': '5'})
    result = client.post('/ai/autonomy', data=revised)
    assert message in result.text
    assert 'Настройки самостоятельной работы сохранены.' not in result.text
    assert siyai_proactive.current() == old_pro
    assert siyai_stories.current() == old_stories


def test_unchecking_enabled_disables_worker(client, monkeypatch):
    from unittest.mock import Mock
    from app import main, userbot

    send = Mock(side_effect=AssertionError('unexpected send'))
    monkeypatch.setattr(userbot, 'send_message', send)
    assert 'Настройки самостоятельной работы сохранены.' in client.post('/ai/autonomy', data={**payload(client), 'enabled': '1'}).text
    assert 'name="enabled" value="1" checked' in client.get('/ai/autonomy').text
    response = client.post('/ai/autonomy', data=payload(client))  # unchecked checkbox is absent
    assert 'Настройки самостоятельной работы сохранены.' in response.text
    assert 'name="enabled" value="1" checked' not in response.text
    assert not siyai_proactive.current()['enabled']
    generate = Mock()
    assert siyai_proactive.tick(send=main._proactive_send, generate=generate) == 'inactive'
    generate.assert_not_called()
    send.assert_not_called()


def test_missing_preference_card_preserves_saved_optout(client):
    with SessionLocal() as s:
        employee = Employee(name='Test employee', active=True)
        s.add(employee)
        s.commit()
        eid = employee.id
    assert 'Настройки самостоятельной работы сохранены.' in client.post('/ai/autonomy', data={
        **payload(client), f'opt_out_{eid}': '1', f'style_{eid}': 'warm',
    }).text
    assert 'Настройки самостоятельной работы сохранены.' in client.post('/ai/autonomy', data=payload(client)).text
    assert siyai_proactive.current()['preferences'][str(eid)] == {'opt_out': True, 'style': 'warm'}


@pytest.mark.parametrize('first_block', ['offline', 'quiet', 'busy', 'ambiguous'])
def test_adapter_deferral_recovery_and_ambiguous_no_replay(client, monkeypatch, first_block):
    import datetime as dt
    from unittest.mock import Mock
    from app import main, telegram, userbot
    from app.db import ConversationMessage

    noon = dt.datetime(2026, 11, 17, 12, tzinfo=dt.timezone.utc)
    with SessionLocal() as s:
        employee = Employee(name='Local QA contact', active=True, telegram_chat_id='777', telegram_user_id='777')
        s.add(employee)
        s.flush()
        eid = employee.id
        for i, role in enumerate(('user', 'assistant', 'user', 'assistant'), 1):
            s.add(ConversationMessage(chat_id='777', message_id=i, role=role, status='agent_done',
                                      created_at=noon - dt.timedelta(days=2), text=f'QA fixture {i}',
                                      result={'employee_id': eid} if role == 'user' else {}))
        s.commit()
    assert 'Настройки самостоятельной работы сохранены.' in client.post('/ai/autonomy', data={
        **payload(client), 'enabled': '1', 'eligible_employee_ids': str(eid),
        'interval_minutes': '5', 'daily_limit': '1', 'timezone': 'UTC',
    }).text
    blocked = True
    backend = Mock()
    backend.send.return_value = {'message_id': 90}
    if first_block == 'ambiguous':
        backend.send.side_effect = telegram.TelegramError('Unconfirmed external send', retryable=True, retry_after=15)
    monkeypatch.setattr(userbot, '_backend', lambda: backend)
    monkeypatch.setattr(userbot, 'ready', lambda: not (blocked and first_block == 'offline'))
    monkeypatch.setattr(userbot, 'quiet_until', lambda *, answering: (
        dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5) if blocked and first_block == 'quiet' and not answering else None))
    monkeypatch.setattr(userbot, '_busy_for', lambda _: 300 if blocked and first_block == 'busy' else 0)
    generate = Mock(return_value='QA fixture text')

    def tick(moment):
        return siyai_proactive.tick(send=main._proactive_send, generate=generate, clock=lambda: moment)

    if first_block == 'ambiguous':
        assert tick(noon) == 'delivery_uncertain'
        backend.send.assert_called_once()
        backend.send.reset_mock(side_effect=True)
        assert tick(noon + dt.timedelta(days=4)) == 'no_candidate'
        backend.send.assert_not_called()
    else:
        assert tick(noon) == 'delivery_deferred'
        backend.send.assert_not_called()
        blocked = False
        assert tick(noon + dt.timedelta(minutes=5)) == 'sent'
        backend.send.assert_called_once_with('777', 'QA fixture text', reply_to=None, typing=0.0)
        assert tick(noon + dt.timedelta(days=4)) == 'no_candidate'
        assert backend.send.call_count == 1
