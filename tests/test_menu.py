"""The left menu: groups that fold (the open ones in a cookie, the group of the open page always open) and the rail."""
from fastapi.testclient import TestClient

from app import accounts
from app.db import SessionLocal, User


def _opened(html: str) -> set:
    return {part.split('"')[0] for part in html.split('class="nav-group open" data-nav-group="')[1:]}


def _groups(html: str) -> set:
    return {part.split('"')[0] for part in html.split('data-nav-group="')[1:]}


def _html(html: str) -> str:
    """The <html …> tag itself: тема и ширина меню живут на нём, а не в теле страницы."""
    return html.split("<html", 1)[1].split(">", 1)[0]


def test_groups_fold_and_the_choice_is_remembered(client):
    html = client.get("/app").text
    assert _groups(html) == {"work", "company", "ai", "admin"} and _opened(html) == {"work"}  # the network is off
    assert 'href="/employees"' in html and 'href="/settings"' in html  # folded groups still have their links
    assert _opened(client.get("/employees").text) == {"work", "company"}  # the group of the open page
    client.cookies.set("sysai_nav", "ai.admin")
    assert _opened(client.get("/app").text) == {"ai", "admin"}
    assert 'class="side-mini"' not in _html(client.get("/app").text)  # полное меню, не полоса иконок
    assert 'data-theme="dark"' in _html(client.get("/app").text)  # тема стоит сервером, до стилей
    client.cookies.set("sysai_side", "mini")
    assert 'class="side-mini"' in _html(client.get("/app").text)  # the narrow rail of icons
    client.cookies.set("sysai_theme", "light")
    assert 'data-theme="light"' in _html(client.get("/app").text)  # выбранная тема помнится на сервере
    assert "/static/sidebar.js" in client.get("/app").text


def test_the_secretary_is_pinned_at_the_bottom(client):
    """«Секретарь» is not inside a group: it stays at the bottom above the account, always at hand, even in the rail."""
    for url in ("/app", "/settings", "/mail"):
        html = client.get(url).text
        menu = html.split('<div class="sp"></div>')
        assert len(menu) == 2 and 'href="/mail"' not in menu[0]  # not in the groups above
        assert 'class="nav side-agent' in menu[1].split('<div class="me">')[0] and "Секретарь" in menu[1]
    assert 'class="nav side-agent on"' in client.get("/mail").text
    assert "ai" not in _opened(client.get("/mail").text)  # the open mail does not unfold «ИИ-сотрудник»


def test_the_network_group_and_what_an_employee_sees(client, net_on, signup_department_id):
    html = client.get("/files").text
    assert "net" in _opened(html) and 'href="/hub"' in html and 'href="/agents/access"' in html
    accounts.register("ivan", "correct-horse", department_id=signup_department_id)
    with SessionLocal() as s:
        s.query(User).filter_by(username="ivan").one().status = "approved"
        s.commit()
    from app.main import app
    with TestClient(app) as c:
        c.post("/login", data={"username": "ivan", "password": "correct-horse"})
        html = c.get("/app").text
        assert _groups(html) == {"work", "net"}
        assert "Мой агент" in html and 'href="/files"' in html and 'href="/agents/access"' not in html
