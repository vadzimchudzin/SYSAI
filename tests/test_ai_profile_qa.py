"""Local persona/profile acceptance checks; never use external services."""
import datetime as dt
import re
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from app import accounts, ai_character, ai_runtime, settings_store, voice
from app.db import AIProfileAudit, ConversationMessage, Employee, SessionLocal, User, now
from app.main import app


class SettingsForm(HTMLParser):
    def __init__(self, html, action):
        super().__init__()
        self.action = action
        self.inside = False
        self.controls = {}
        self.values = {}
        self.field = None
        self.feed(html)

    def handle_starttag(self, tag, items):
        a = dict(items)
        if tag == 'form':
            self.inside = a.get('action') == self.action
        if self.inside and tag in ('input', 'textarea', 'select') and a.get('name'):
            name = a['name']
            self.controls[name] = a
            if tag == 'input':
                if a.get('type') not in ('checkbox', 'radio') or 'checked' in a:
                    self.values[name] = a.get('value', '')
            else:
                self.field = name
                if tag == 'textarea':
                    self.values[name] = ''
        if self.field and tag == 'option':
            if 'selected' in a or (self.field not in self.values and 'multiple' not in self.controls[self.field]):
                self.values[self.field] = a.get('value', '')

    def handle_data(self, data):
        if self.field and self.controls[self.field].get('maxlength'):
            self.values[self.field] += data

    def handle_endtag(self, tag):
        if tag == 'form':
            self.inside = False
        if tag in ('select', 'textarea', 'form'):
            self.field = None


def login(c, username):
    r = c.post('/login', data={'username': username, 'password': 'local-qa-password'}, follow_redirects=False)
    assert r.headers['location'] == '/app'


@pytest.mark.parametrize('role, expected', [('user', 403), ('director', 403), ('reviewer', 403), ('ai_employee', 200), ('anonymous', 303)])
def test_persona_role_and_navigation(client, role, expected):
    if role != 'anonymous':
        accounts.create_user('profileqa', 'local-qa-password', role, 'test')
    with TestClient(app) as c:
        if role != 'anonymous':
            login(c, 'profileqa')
        resp = c.get('/ai/profile', follow_redirects=False)
        assert resp.status_code == expected
        if expected == 200:
            assert 'Мой профиль Сияй' in resp.text
            assert 'ИИ-сотрудница' in resp.text
            assert 'brain_token' not in resp.text
            assert c.get('/ai', follow_redirects=False).status_code == 403
            assert c.get('/memory/people/1', follow_redirects=False).status_code == 403
            assert c.post('/ai/settings', data={'char_warmth': '1'}, follow_redirects=False).status_code == 403
            assert c.post('/ai/report', data={'ai_report_frequency': 'off'}, follow_redirects=False).status_code == 403
        else:
            valid = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
            valid['char_warmth'] = '1'
            assert c.post('/ai/profile', data=valid, follow_redirects=False).status_code == expected
            assert ai_character.current()['warmth'] == ai_character.DEFAULTS['warmth']


@pytest.mark.parametrize('ceiling', [False, True])
def test_ai_employee_can_save_each_boundary_without_writing_unrelated_settings(client, ceiling):
    key = 'local-test-key'
    settings_store.set_many({'persona': 'Локальное уточнение', 'openrouter_api_key': key})
    accounts.create_user('profileqa', 'local-qa-password', 'ai_employee', 'test')
    idx = int(ceiling)
    with TestClient(app) as c:
        login(c, 'profileqa')
        html = c.get('/ai/profile').text
        controls = SettingsForm(html, '/ai/profile').controls
        bounds = {**{'char_'+k: (1, 5) for k in ai_character.DIALS},
                  **{'runtime_'+k: v[:2] for k, v in ai_runtime.LIMITS.items()}}
        for name, (lo, hi) in bounds.items():
            assert (controls[name]['type'], int(controls[name]['min']), int(controls[name]['max'])) == ('range', lo, hi)
        data = {name: str(bound[idx]) for name, bound in bounds.items()}
        data['profile_revision'] = controls['profile_revision']['value']
        data.update({'char_about': '  Помнит проект Маяк  ', 'char_sample': '  Приняла задачу!  ',
                     'openrouter_api_key': 'unexpected', 'persona': 'unexpected', 'role': 'superuser'})
        data['runtime_style_rewrite' if ceiling else 'runtime_fast_reply'] = '1'
        resp = c.post('/ai/profile', data=data)
        assert 'Характер и скорость сохранены.' in resp.text
        assert c.get('/ai', follow_redirects=False).status_code == 403
    admin_view = client.get('/ai').text
    reopened = client.get('/ai/profile').text
    for html, action in [(reopened, '/ai/profile'), (admin_view, '/ai/settings')]:
        controls = SettingsForm(html, action).controls
        for name in bounds:
            assert controls[name]['value'] == data[name]
        assert 'Помнит проект Маяк</textarea>' in html
        assert 'Приняла задачу!</textarea>' in html
        assert ('checked' in controls['runtime_fast_reply']) is (not ceiling)
        assert ('checked' in controls['runtime_style_rewrite']) is ceiling
    assert settings_store.get('openrouter_api_key') == key
    assert settings_store.get('persona') == 'Локальное уточнение'
    assert 'Говори о себе в женском роде' in voice.system_prompt('Тест')
    assert 'Помнит проект Маяк' in voice.system_prompt('Тест')
    with SessionLocal() as s:
        audit = s.query(AIProfileAudit).one()
        assert s.get(User, audit.actor_id).username == 'profileqa'
        assert set(audit.values) == {'ai_character', 'ai_runtime'}


def test_out_of_range_and_bad_fields_are_bounded_and_read_back(client):
    form = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
    response = client.post('/ai/profile', data={'profile_revision': form['profile_revision'], 'char_warmth': '-1', 'char_humor': '8', 'char_formality': '2.5',
                                               'runtime_history_messages': '500', 'runtime_burst_delay_ms': '-100',
                                               'runtime_reply_chars': 'nope', 'char_about': 'A'*601, 'char_sample': 'B'*4001})
    assert 'Характер и скорость сохранены.' in response.text
    attrs = SettingsForm(client.get('/ai/profile').text, '/ai/profile').controls
    assert [attrs[k]['value'] for k in ('char_warmth','char_humor','char_formality')] == ['1', '5', '2']
    assert [attrs[k]['value'] for k in ('runtime_history_messages','runtime_burst_delay_ms','runtime_reply_chars')] == ['100', '0', '6000']
    assert len(ai_character.current()['about']) == 600
    assert len(ai_character.current()['sample']) == 4000


def _add_person(c, name, contact=''):
    resp = c.post('/employees', data={'name': name, 'telegram_manual': contact}, follow_redirects=False)
    assert resp.status_code == 303
    with SessionLocal() as s:
        return s.query(Employee).filter_by(name=name).one().id


def test_metrics_cards_filter_unique_contacts_and_empty_card(client):
    aid = _add_person(client, 'QA Alice', '111111')
    bid = _add_person(client, 'QA Bea', '222222')
    eid = _add_person(client, 'QA Empty')
    with SessionLocal() as s:
        s.add_all([
            ConversationMessage(chat_id='111111', message_id=1, role='user', text='qa-alice-message',
                status='agent_done', result={'employee_id': aid, 'decision_ms': 183}),
            ConversationMessage(chat_id='111111', message_id=2, role='assistant', text='qa-alice-reply', reply_to=1),
            ConversationMessage(chat_id='111111', message_id=3, role='user', text='qa-old',
                created_at=now() - dt.timedelta(days=31)),
            ConversationMessage(chat_id='222222', message_id=1, role='user', text='qa-bea-message',
                status='agent_failed', result={'employee_id': bid, 'decision_ms': 456}),
        ])
        s.commit()
    alice = client.get(f'/memory/people/{aid}').text
    bea = client.get(f'/memory/people/{bid}').text
    empty = client.get(f'/memory/people/{eid}').text
    assert 'Входящих сообщений: 1 · Исходящих сообщений: 1 · Не обработано: 0' in alice
    assert '183 мс' in alice and '456 мс' not in alice and 'qa-bea-message' not in alice
    assert 'Входящих сообщений: 1 · Исходящих сообщений: 0 · Не обработано: 1' in bea
    assert '456 мс' in bea and '183 мс' not in bea and 'qa-alice-message' not in bea
    assert 'Входящих сообщений: 0 · Исходящих сообщений: 0 · Не обработано: 0' in empty


def _ai_form(c):
    return SettingsForm(c.get('/ai').text, '/ai/settings').values


def test_admin_can_save_character_without_first_configuring_reports(client):
    data = _ai_form(client)
    assert 'ai_report_frequency' not in data
    assert settings_store.get('digest_frequency') == 'daily'
    assert not settings_store.get('digest_recipients')
    data['char_warmth'] = '1'
    res = client.post('/ai/settings', data=data)
    assert 'Сохранено: характер и модели' in res.text, ('Выберите адресата отчёта, чтобы исключить отправку '
                'не тому человеку' if 'Выберите адресата отчёта, чтобы исключить отправку не тому человеку' in res.text else res.url)
    assert SettingsForm(client.get('/ai').text, '/ai/settings').controls['char_warmth']['value'] == '1'
    assert settings_store.get('digest_frequency') == 'daily'
    assert not settings_store.get('digest_recipients')


def test_report_save_still_requires_an_eligible_explicit_recipient(client):
    eid = _add_person(client, 'QA Employee', '333333')
    data = SettingsForm(client.get('/ai').text, '/ai/report').values
    data['ai_report_frequency'] = 'weekly'
    assert 'Выберите адресата отчёта' in client.post('/ai/report', data=data).text
    assert settings_store.get('digest_frequency') == 'daily'
    data['ai_report_recipients'] = '9999'
    assert 'Адресат отчёта должен быть активным сотрудником с Telegram' in client.post('/ai/report', data=data).text
    assert settings_store.get('digest_frequency') == 'daily'
    data['ai_report_recipients'] = str(eid)
    data['char_warmth'] = '5'  # report endpoint cannot write profile settings
    assert 'Настройки отчёта сохранены.' in client.post('/ai/report', data=data).text
    assert ai_character.current()['warmth'] == ai_character.DEFAULTS['warmth']
    assert settings_store.get('digest_recipients') == [eid]
    assert settings_store.get('digest_frequency') == 'weekly'
    assert re.search(rf'<option value="{eid}"\s+selected', client.get('/ai').text)


def test_employee_metrics_do_not_follow_another_persons_duplicate_contact(client):
    aid = _add_person(client, 'QA Alice', '555555')
    with SessionLocal() as s:
        s.add(ConversationMessage(chat_id='555555', message_id=1, role='user', text='synthetic Alice message',
                                  status='agent_done', result={'employee_id': aid, 'decision_ms': 731}))
        s.commit()
    res = client.post('/employees', data={'name': 'QA Bea', 'telegram_manual': '555555'}, follow_redirects=False)
    if res.status_code in (400, 409, 422):
        return  # Rejecting the ambiguous association also protects metrics.
    assert res.status_code == 303
    with SessionLocal() as s:
        bid = s.query(Employee).filter_by(name='QA Bea').one().id
    alice = client.get(f'/memory/people/{aid}').text
    assert 'Метрики скрыты' in alice and '731 мс' not in alice
    bea = client.get(f'/memory/people/{bid}').text
    assert 'Метрики скрыты' in bea and '731 мс' not in bea and 'Входящих сообщений:' not in bea
    assert client.post('/employees', data={'id': bid, 'name': 'QA Bea', 'telegram_manual': '555556', 'active': '1'},
                       follow_redirects=False).status_code == 303
    assert '731 мс' in client.get(f'/memory/people/{aid}').text
    assert '731 мс' not in client.get(f'/memory/people/{bid}').text


def test_stale_admin_settings_cannot_overwrite_new_profile_but_report_can_save(client):
    data = _ai_form(client)
    accounts.create_user('profileqa', 'local-qa-password', 'ai_employee', 'test')
    with TestClient(app) as profile:
        login(profile, 'profileqa')
        pf = SettingsForm(profile.get('/ai/profile').text, '/ai/profile').values
        pf['char_warmth'] = '1'
        assert 'Характер и скорость сохранены.' in profile.post('/ai/profile', data=pf).text
    assert SettingsForm(client.get('/ai/profile').text, '/ai/profile').controls['char_warmth']['value'] == '1'
    assert 'Профиль Сияй уже изменился' in client.post('/ai/settings', data=data).text
    report = SettingsForm(client.get('/ai').text, '/ai/report').values
    report['ai_report_frequency'] = 'off'
    assert 'Настройки отчёта сохранены.' in client.post('/ai/report', data=report).text
    assert settings_store.get('digest_frequency') == 'off'
    assert SettingsForm(client.get('/ai/profile').text, '/ai/profile').controls['char_warmth']['value'] == '1'


def test_openclaw_receives_saved_character_and_feminine_identity(client, monkeypatch):
    from app import siyai_openclaw
    import httpx

    form = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
    response = client.post('/ai/profile', data={'profile_revision': form['profile_revision'],
                                              'char_about': 'Отличительный стиль проекта Маяк',
                                              'char_sample': 'Хорошо, проверила. style@example.invalid\nAPI key: sample-secret',
                                              'char_detail': '5', 'runtime_reply_chars': '900',
                                              'runtime_request_timeout': '7'})
    assert response.status_code == 200
    payloads = []
    def fake_post(url, **kwargs):
        payloads.append(kwargs)
        return httpx.Response(200, json={'choices': [{'message': {'content': 'Проверила. ' + 'а' * 1200}}]},
                              request=httpx.Request('POST', 'https://local.invalid/'))
    monkeypatch.setattr(siyai_openclaw, '_post', fake_post)
    monkeypatch.setattr(siyai_openclaw, '_token', lambda: 'fixture-gateway-token')
    result = siyai_openclaw.ask({'_internal': 'omit-me'}, 'Проверка', None, chat='111111', row_id=1, author='QA')
    assert result['reply'].startswith('Проверила.') and len(result['reply']) == 900
    assert result['actions'] == [] and payloads[0]['timeout'] == 7
    assert payloads[0]['headers']['Authorization'] == 'Bearer fixture-gateway-token'
    system, user = (m['content'] for m in payloads[0]['json']['messages'])
    for fragment in ('Отличительный стиль проекта Маяк', 'женском роде', 'честно скажи', 'Подробность 5/5',
                     '900 символов', 'Хорошо, проверила.', 'не меняет правила MCP'):
        assert fragment in system
    for value in ('style@example.invalid', 'sample-secret', 'fixture-gateway-token', 'omit-me'):
        assert value not in system + user


def test_ui_explains_openclaw_can_send_without_a_schedule(client, net_agent, monkeypatch):
    from app import siyai_openclaw, userbot

    _add_person(client, 'QA Proactive Recipient', '666666')
    data = _ai_form(client)
    data.update(ai_report_frequency='off', brain_on='1', brain_url='https://local.invalid', brain_token='fake-local',
                brain_mcp_agent=str(net_agent['id']))
    assert 'Сохранено: характер и модели' in client.post('/ai/settings', data=data).text
    assert siyai_openclaw.on()
    html = client.get('/ai').text
    assert 'инициативные сообщения по расписанию здесь не настроены' in html
    assert 'OpenClaw, доступны по существующим правам' in html
    assert 'инициативные личные сообщения пока не включены' not in html
    delivered = []
    monkeypatch.setattr(userbot, 'ai_mode', lambda: True)
    monkeypatch.setattr(userbot, 'send_message', lambda ref, text: delivered.append((ref, text)) or {'message_id': 1})
    result = client.post('/mcp', headers=net_agent['headers'], json={
        'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {
            'name': 'siyai_say', 'arguments': {'person': 'QA Proactive Recipient', 'text': 'Локальная проверка.'}}})
    assert not result.json()['result']['isError']
    assert delivered == [('666666', 'Локальная проверка.')]


def test_error_notification_is_described_as_an_outgoing_message(client):
    aid = _add_person(client, 'QA Alice', '123456')
    with SessionLocal() as s:
        s.add_all([
            ConversationMessage(chat_id='123456', message_id=1, role='user', text='QA request', status='agent_failed',
                                result={'employee_id': aid, 'failure_notified': True}),
            ConversationMessage(chat_id='123456', message_id=2, role='assistant', text='Не смогла завершить обработку сообщения.',
                                status='agent_done', result={}, reply_to=1),
        ])
        s.commit()
    text = client.get(f'/memory/people/{aid}').text
    line = re.search(r'Входящих сообщений:[^<]+', text).group()
    assert line == 'Входящих сообщений: 1 · Исходящих сообщений: 1 · Не обработано: 1 · Ожидают: 0'
    assert 'в том числе уведомления о сбое' in text
    assert 'Ответов Сияй:' not in text


def test_ai_employee_can_clear_saved_free_text_and_both_flags(client):
    accounts.create_user('profileqa', 'local-qa-password', 'ai_employee', 'test')
    with TestClient(app) as c:
        login(c, 'profileqa')
        form = SettingsForm(c.get('/ai/profile').text, '/ai/profile').values
        form.update(char_about='Описание для удаления', char_sample='Пример для удаления', runtime_style_rewrite='1')
        assert 'Характер и скорость сохранены.' in c.post('/ai/profile', data=form).text
        assert 'Описание для удаления' in voice.system_prompt('Проверка')
        form = SettingsForm(c.get('/ai/profile').text, '/ai/profile').values
        form.update(char_about='', char_sample='')
        for key in ('runtime_fast_reply', 'runtime_style_rewrite'):
            form.pop(key)
        assert 'Характер и скорость сохранены.' in c.post('/ai/profile', data=form).text
    reopened = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
    assert reopened['char_about'] == reopened['char_sample'] == ''
    assert 'runtime_style_rewrite' not in reopened and 'runtime_fast_reply' not in reopened
    assert 'Описание для удаления' not in voice.system_prompt('Проверка')


def test_profile_conflict_can_reload_and_retry_without_audit_of_rejected_edit(client):
    stale = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
    fresh = stale.copy()
    fresh['char_warmth'] = '1'
    assert 'Характер и скорость сохранены.' in client.post('/ai/profile', data=fresh).text
    stale['char_warmth'] = '5'
    assert 'Профиль Сияй уже изменился' in client.post('/ai/profile', data=stale).text
    with SessionLocal() as s:
        assert s.query(AIProfileAudit).count() == 1
    reloaded = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
    assert reloaded['char_warmth'] == '1'
    reloaded['char_warmth'] = '5'
    assert 'Характер и скорость сохранены.' in client.post('/ai/profile', data=reloaded).text
    assert ai_character.current()['warmth'] == 5


def test_memory_contact_link_owned_by_another_employee_hides_metrics(client):
    from app.db import PersonMemory

    aid = _add_person(client, 'QA Alice')
    bid = _add_person(client, 'QA Bea', '777777')
    with SessionLocal() as s:
        s.add(PersonMemory(chat_id='777777', employee_id=aid))
        s.add(ConversationMessage(chat_id='777777', message_id=1, role='user', text='QA synthetic owner',
                                  status='agent_done', result={'decision_ms': 627}))
        s.commit()
    for eid in (aid, bid):
        html = client.get(f'/memory/people/{eid}').text
        assert 'Метрики скрыты' in html and '627 мс' not in html


def test_sequential_contact_transfer_does_not_expose_old_owner_metrics(client):
    from app.db import PersonMemory

    aid = _add_person(client, 'QA Old Owner', '888882')
    bid = _add_person(client, 'QA New Owner')
    with SessionLocal() as s:
        s.add_all([
            ConversationMessage(chat_id='888882', message_id=1, role='user', text='synthetic old owner',
                                status='agent_failed', result={'employee_id': aid, 'decision_ms': 731}),
            ConversationMessage(chat_id='888882', message_id=2, role='assistant', text='unlinked old outbound'),
            PersonMemory(chat_id='888882', employee_id=aid, summary='Synthetic old owner'),
        ])
        s.commit()
    assert '731 мс' in client.get(f'/memory/people/{aid}').text
    assert client.post('/employees', data={'id': aid, 'name': 'QA Old Owner', 'active': '1'},
                       follow_redirects=False).status_code == 303
    assert client.post('/employees', data={'id': bid, 'name': 'QA New Owner', 'telegram_manual': '888882', 'active': '1'},
                       follow_redirects=False).status_code == 303
    with SessionLocal() as s:
        assert s.get(Employee, aid).telegram_chat_id == ''
        assert s.get(Employee, bid).telegram_chat_id == '888882'
        memory = s.get(PersonMemory, '888882')
        memory.employee_id, memory.summary = bid, 'Synthetic new owner'
        s.add(ConversationMessage(chat_id='888882', message_id=3, role='user', text='synthetic new owner',
                                  status='agent_done', result={'employee_id': bid, 'decision_ms': 183}))
        s.commit()
    text = client.get(f'/memory/people/{bid}').text
    line = re.search(r'Входящих сообщений:[^<]+', text).group()
    assert line == 'Входящих сообщений: 1 · Исходящих сообщений: 0 · Не обработано: 0 · Ожидают: 0'
    assert '183 мс' in text and '731 мс' not in text
    with SessionLocal() as s:
        assert s.query(ConversationMessage).filter_by(chat_id='888882').count() == 3


@pytest.mark.parametrize('revision', [None, '', 'invalid'])
def test_profile_post_requires_revision_after_another_save(client, revision):
    accounts.create_user('profileqa', 'local-qa-password', 'ai_employee', 'test')
    with TestClient(app) as employee:
        login(employee, 'profileqa')
        old = SettingsForm(employee.get('/ai/profile').text, '/ai/profile').values
        fresh = SettingsForm(client.get('/ai/profile').text, '/ai/profile').values
        fresh.update(char_warmth='1', runtime_history_messages='100')
        assert 'Характер и скорость сохранены.' in client.post('/ai/profile', data=fresh).text
        old.update(char_warmth='5', runtime_history_messages='20')
        if revision is None:
            old.pop('profile_revision')
        else:
            old['profile_revision'] = revision
        result = employee.post('/ai/profile', data=old)
        assert 'Профиль Сияй уже изменился' in result.text, (
            'Характер и скорость сохранены.' in result.text,
            ai_character.current()['warmth'], ai_runtime.current()['history_messages'],
        )
        reopened = SettingsForm(employee.get('/ai/profile').text, '/ai/profile').values
        assert reopened['char_warmth'] == '1'
        assert reopened['runtime_history_messages'] == '100'
        with SessionLocal() as s:
            assert s.query(AIProfileAudit).count() == 1


def test_profile_permission_is_rechecked_when_role_changes_after_form_load(client):
    accounts.create_user('profileqa', 'local-qa-password', 'ai_employee', 'test')
    with TestClient(app) as employee:
        login(employee, 'profileqa')
        form = SettingsForm(employee.get('/ai/profile').text, '/ai/profile').values
        with SessionLocal() as s:
            s.query(User).filter_by(username='profileqa').one().role = 'user'
            s.commit()
        form['char_warmth'] = '1'
        assert employee.post('/ai/profile', data=form, follow_redirects=False).status_code == 403
        assert employee.get('/ai/profile').status_code == 403
        assert ai_character.current()['warmth'] == ai_character.DEFAULTS['warmth']
        with SessionLocal() as s:
            assert s.query(AIProfileAudit).count() == 0
