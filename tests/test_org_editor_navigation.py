"""The company map belongs to Orgstructure, not the employee directory."""
import re


def active_links(html):
    return re.findall(r'<a class="nav on" href="([^"]+)"', html)


def test_map_activates_orgstructure_only(client):
    response = client.get('/departments?view=map')
    assert response.status_code == 200
    active = active_links(response.text)
    assert '/organization' in active
    assert '/employees' not in active


def test_department_list_keeps_employee_directory_active(client):
    response = client.get('/departments?view=list')
    assert response.status_code == 200
    active = active_links(response.text)
    assert '/employees' in active
    assert '/organization' not in active
