"""The public landing (/): the department agents section, the closing call to action and the links to them."""
from fastapi.testclient import TestClient

from app.main import app


def test_guest_landing_shows_department_agents_and_closing_cta():
    with TestClient(app) as c:
        html = c.get("/landing-old").text
    assert 'id="agents"' in html and 'id="start"' in html
    assert html.count('href="#agents"') >= 2                 # the header link and the news pill
    assert "Свой ИИ-агент у&nbsp;каждого отдела" in html
    for name in ("Тендеры", "Накладные", "Агент ОПО", "Сияй"):
        assert name in html
    assert html.count('<article class="l-ag ') == 4
    assert "Начните с&nbsp;одной записи совещания" in html
    assert 'href="/register"' in html and 'href="/login"' in html
    assert "Открыть кабинет" not in html


def test_signed_in_landing_leads_to_the_cabinet(client):
    html = client.get("/landing-old").text
    assert 'id="agents"' in html and 'id="start"' in html
    assert "Открыть кабинет" in html and "Кабинет SYSAI" in html
    assert 'href="/register"' not in html


def test_root_serves_landing_v25():
    from fastapi.testclient import TestClient
    from app.main import app
    html = TestClient(app).get("/").text
    assert "SYSAI" in html and 'href="/login"' in html and "requestAnimationFrame" in html
