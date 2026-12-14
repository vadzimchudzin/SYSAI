"""Render the employee onboarding hint with synthetic departments and accounts."""

import pytest

from test_department_agent_ui import (
    Tags, departments, employee_id, request_access, visitor,
)


@pytest.mark.parametrize('department_index, has_invoice_onboarding', [(0, False), (1, True)])
def test_invoice_onboarding_on_install_and_access_pages(
    client, visitor, net_on, departments, department_index, has_invoice_onboarding,
):
    assert 'Заявка отправлена' in request_access(visitor, departments[department_index]).text
    client.post(f'/admin/users/{employee_id()}/approve')
    assert visitor.post('/login', data={
        'username': 'qa-employee', 'password': 'local-password',
    }, follow_redirects=False).headers['location'] == '/app'

    listing = visitor.get('/agents')
    install = visitor.post('/agents/install')
    installer_path, = [link['href'].split('/setup.exe?', 1)[0]
                       for link in Tags(install.text).attrs('a')
                       if '/setup.exe?code=' in link.get('href', '')]
    access = visitor.get(installer_path)
    for page in (listing, install, access):
        assert page.status_code == 200
        assert page.text.count('data-invoice-onboarding') == int(has_invoice_onboarding)
        assert 'SYSAI_DESKTOP_INVOICE_' not in page.text
        if has_invoice_onboarding:
            assert 'Адрес и токен вводить не нужно' in page.text
            assert 'В актуальной версии агента' in page.text
            assert 'подключается автоматически при установке через SYSAI' in page.text
            assert '«Все накладные» и выберите фото через «Загрузить фото»' in page.text
            assert 'распознавание начнётся автоматически' in page.text
            assert 'Можно загрузить пачку фото или объединить несколько страниц одной накладной' in page.text
            assert 'Проверьте данные, подтвердите накладную и скачайте файл' in page.text
            assert 'отдельно настроенная обработка 1С' in page.text
