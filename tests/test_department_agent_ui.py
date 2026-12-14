"""Web UI for requesting and installing a department agent using local TestClient fixtures."""
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from app import accounts
from app.db import Department, SessionLocal, User


class Tags(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = []
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))

    def attrs(self, tag, **match):
        return [attrs for name, attrs in self.tags if name == tag
                and all(attrs.get(key) == value for key, value in match.items())]


@pytest.fixture
def departments():
    with SessionLocal() as db:
        opo = Department(name='ОПО', active=True)
        supply = Department(name='Снабжение', active=True)
        archived = Department(name='Архивный отдел', active=False)
        db.add_all([opo, supply, archived])
        db.commit()
        return opo.id, supply.id, archived.id


@pytest.fixture
def visitor():
    from app.main import app
    accounts._attempts.clear()
    with TestClient(app) as browser:
        yield browser


def request_access(browser, department, **extra):
    data = dict(username='qa-employee', display_name='Тестовый сотрудник', password='local-password',
                password2='local-password', consent='1', department_id=department)
    return browser.post('/register', data={**data, **extra})


def employee_id():
    with SessionLocal() as db:
        return db.query(User.id).filter_by(username='qa-employee').scalar()


def test_registration_department_selection_survives_error_and_is_visible_in_approval(client, visitor, departments):
    opo, supply, _archived = departments
    form = visitor.get('/register')
    assert form.status_code == 200
    assert 'required' in Tags(form.text).attrs('select', name='department_id')[0]
    assert {opt['value'] for opt in Tags(form.text).attrs('option')} == {'', str(opo), str(supply)}

    rejected = request_access(visitor, supply, password2='mismatch')
    assert rejected.status_code == 400
    assert 'Пароли не совпадают' in rejected.text
    assert 'selected' in Tags(rejected.text).attrs('option', value=str(supply))[0]
    assert 'selected' not in Tags(rejected.text).attrs('option', value=str(opo))[0]
    assert employee_id() is None

    submitted = request_access(visitor, supply)
    assert 'Заявка отправлена' in submitted.text
    review = client.get('/admin/users')
    assert 'Запрошенный отдел:</b> Снабжение' in review.text
    assert Tags(review.text).attrs('form', method='post', action=f'/admin/users/{employee_id()}/approve')


def test_employee_without_department_has_no_install_or_admin_create(client, visitor, net_on):
    accounts.create_user('qa-employee', 'local-password', 'user', 'sysai', 'Тестовый сотрудник')
    signed_in = visitor.post('/login', data={'username': 'qa-employee', 'password': 'local-password'},
                             follow_redirects=False)
    assert signed_in.headers['location'] == '/app'

    page = visitor.get('/agents')
    assert page.status_code == 200
    assert 'Агент отдела недоступен' in page.text
    assert not Tags(page.text).attrs('form', action='/agents/install')
    assert not Tags(page.text).attrs('form', action='/agents/create')
    assert not Tags(page.text).attrs('a', href='/agents/download/SYSAI-Setup.exe')

    admin = client.get('/agents')
    assert admin.status_code == 200
    assert Tags(admin.text).attrs('form', method='post', action='/agents/create')
    assert Tags(admin.text).attrs('a', href='/agents/access')


@pytest.mark.parametrize('position, own_name, other_name', [(0, 'ОПО', 'Снабжение'), (1, 'ОМТС', 'ОПО')])
def test_employee_installs_from_only_their_department_card(client, visitor, net_on, departments,
                                                       position, own_name, other_name):
    if position == 1:
        rename = client.post('/departments', data={'id': departments[position], 'name': own_name, 'active': '1'},
                             follow_redirects=False)
        assert rename.status_code == 303
    assert 'Заявка отправлена' in request_access(visitor, departments[position]).text
    client.post(f'/admin/users/{employee_id()}/approve')
    signed_in = visitor.post('/login', data={'username': 'qa-employee', 'password': 'local-password'},
                             follow_redirects=False)
    assert signed_in.headers['location'] == '/app'

    listing = visitor.get('/agents')
    assert listing.status_code == 200
    assert '<h2 id="department-agent-title">' in listing.text
    assert own_name in listing.text
    assert other_name not in listing.text
    expected_area, expected_feature = [('ПЛК', 'Проекты'), ('Снабжение', 'Накладные')][position]
    assert f'Рабочая область: {expected_area}' in listing.text
    assert f'· {expected_feature}' in listing.text
    if position == 1:
        assert '· Проекты' not in listing.text
    tags = Tags(listing.text)
    assert len(tags.attrs('form', method='post', action='/agents/install')) == 1
    assert not tags.attrs('form', action='/agents/create')
    assert not tags.attrs('select', name='department_id')
    assert not tags.attrs('select', name='profile')

    installed = visitor.post('/agents/install')
    assert installed.status_code == 200
    assert 'Скачать установщик (.exe)' in installed.text
    assert f'Рабочая область: {expected_area}' in installed.text
    if position == 1:
        assert '<b>Интернет</b>весь' in installed.text
    assert 'Изменить рабочую область отдела' not in installed.text
    installer_links = [link['href'] for link in Tags(installed.text).attrs('a')
                       if '/setup.exe?code=' in link.get('href', '')]
    assert len(installer_links) == 1
    agent_url = installer_links[0].split('/setup.exe?', 1)[0]
    reopened = visitor.get('/agents')
    assert 'Мои подключения' in reopened.text
    assert Tags(reopened.text).attrs('a', href=agent_url)
    assert other_name not in reopened.text


def test_admin_department_workspace_selector_reads_back_explicit_mode(client):
    created = client.post('/departments', data={'name': 'Отдел «Маяк»', 'agent_workspace': 'supply'},
                          follow_redirects=False)
    assert created.status_code == 303
    with SessionLocal() as db:
        dept_id = db.query(Department.id).filter_by(name='Отдел «Маяк»').scalar()
    edit = client.get(f'/departments?view=list&edit={dept_id}')
    assert edit.status_code == 200
    tags = Tags(edit.text)
    assert tags.attrs('select', name='agent_workspace')
    assert sum('selected' in option for option in tags.attrs('option', value='supply')) == 1

    reset = client.post('/departments', data={'id': dept_id, 'name': 'Отдел «Маяк»', 'active': '1',
                                              'agent_workspace': 'auto'}, follow_redirects=False)
    assert reset.status_code == 303
    edit = client.get(f'/departments?view=list&edit={dept_id}')
    tags = Tags(edit.text)
    assert not any('selected' in option for option in tags.attrs('option', value='supply'))
    assert all('selected' in option for option in tags.attrs('option', value='auto'))



def test_admin_access_links_to_the_agents_exact_department_workspace(client, net_agent):
    agent_url = f"/agents/{net_agent['id']}"
    dept_id = net_agent['department_id']
    assert Tags(client.get('/agents/access').text).attrs('a', href='/agents#all-agents')
    assert Tags(client.get('/agents').text).attrs('a', href=f'{agent_url}#access')
    agent = client.get(agent_url)
    assert agent.status_code == 200
    assert 'Рабочая область: ПЛК' in agent.text
    editor = f'/departments?view=list&edit={dept_id}#department-workspace-{dept_id}'
    assert Tags(agent.text).attrs('a', href=editor)
    edit = client.get(editor)
    assert edit.status_code == 200
    assert Tags(edit.text).attrs('label', id=f'department-workspace-{dept_id}')
    assert Tags(edit.text).attrs('select', name='agent_workspace')
