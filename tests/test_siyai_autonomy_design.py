import re
from html.parser import HTMLParser

from app.db import Employee, SessionLocal


class Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.labels = []
        self.names = []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])
        if tag == 'label' and 'for' in attrs:
            self.labels.append(attrs['for'])
        if tag in ('input', 'select'):
            self.names.append(attrs.get('name'))


def test_autonomy_is_nested_under_siyai_not_general_work(client):
    text = client.get('/ai/autonomy').text
    work = re.search(r'data-nav-group="work"(.*?)data-nav-group="company"', text, re.S).group(1)
    assert '/ai/autonomy' not in work
    ai = re.search(r'data-nav-group="ai"(.*?)data-nav-group="(?:net|admin)"', text, re.S).group(1)
    assert 'siyai-nav-family' in ai and '/ai/autonomy' in ai
    assert 'class="nav-group open" data-nav-group="ai"' in text
    assert 'class="nav siyai-nav-sub on" href="/ai/autonomy"' in text
    assert 'aria-current="page">Самостоятельная работа</a>' in text


def test_autonomy_has_separate_sections_and_unchanged_save_contract(client):
    with SessionLocal() as s:
        people = [Employee(name='Чудин Вадим Евгеньевич',active=True), Employee(name='Тестовый сотрудник',active=True)]
        s.add_all(people); s.commit(); ids = [p.id for p in people]
    text = client.get('/ai/autonomy').text
    controls = Controls(); controls.feed(text)
    assert len(controls.ids) == len(set(controls.ids))
    assert set(controls.labels) <= set(controls.ids)
    assert all(name in controls.names for name in ('csrf','proactive_revision','present_siyai_stories','enabled',
        'quiet_start','quiet_end','timezone','daily_limit','siyai_stories_enabled','siyai_stories_source',
        'siyai_stories_cadence_minutes','siyai_stories_daily_cap','siyai_stories_quiet_from','siyai_stories_quiet_to'))
    for eid in ids:
        assert f'opt_out_{eid}' in controls.names and f'style_{eid}' in controls.names
    for title in ('Личные диалоги', 'Расписание и границы', 'С кем можно начать разговор', 'Истории и новости SYSAT.BY'):
        assert title in text
    assert 'id="autonomy-person-search"' in text
    assert 'ai_autonomy.css' in text and 'ai_autonomy.js' in text


def test_ai_page_exposes_autonomy_tab(client):
    text = client.get('/ai').text
    assert '<nav class="siyai-tabs"' in text
    assert 'href="/ai/autonomy"' in text
    assert 'aria-current="page">Характер и ответы</a>' in text
