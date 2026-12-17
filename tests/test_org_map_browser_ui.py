"""Local org-map browser checks; install Playwright Chromium to enable them.

Run `SYSAI_ORG_MAP_PROOF_DIR=/tmp/org-map-proof pytest -q tests/test_org_map_browser_ui.py`
to save before/after interaction screenshots from a synthetic organization.
"""
import os
import re
from pathlib import Path

import pytest

from app.db import Department, Employee, EmployeeDepartment, SessionLocal


@pytest.fixture
def map_browser(client):
    playwright = pytest.importorskip('playwright.sync_api')
    with SessionLocal() as db:
        for index, title in enumerate(('Проектирование', 'Автоматизация', 'Сервисная команда')):
            dep = Department(name=title, description='Координация проектов и работа с заказчиками')
            db.add(dep)
            db.flush()
            for name in [('Анна Орлова', 'Михаил Волков'), ('Ирина Соколова', 'Павел Егоров'), ('Елена Морозова', 'Лев Смирнов')][index]:
                person = Employee(name=name, position='Инженер проекта', active=True, aliases='Проектирование' if name == 'Анна Орлова' else '')
                db.add(person)
                db.flush()
                db.add(EmployeeDepartment(employee_id=person.id, department_id=dep.id, is_primary=True))
        db.add(Employee(name='Вера Новикова', position='Стажёр', active=True))
        db.commit()

    with playwright.sync_playwright() as runtime:
        try:
            browser = runtime.chromium.launch()
        except playwright.Error as error:
            if 'Executable doesn\'t exist' in str(error):
                pytest.skip('Playwright Chromium is not installed')
            raise
        context = browser.new_context(viewport={'width': 1440, 'height': 960})

        def local_dispatch(route):
            request = route.request
            if not request.url.startswith('http://testserver/'):
                return route.abort()
            headers = {k: v for k, v in request.headers.items() if k in {'content-type', 'accept'}}
            client.cookies.set('sysai_theme', 'light' if 'sysai_theme=light' in request.all_headers().get('cookie', '') else 'dark')
            response = client.request(request.method, request.url, content=request.post_data_buffer, headers=headers, follow_redirects=False)
            return route.fulfill(status=response.status_code, body=response.content, headers={k: v for k, v in response.headers.items() if k in {'content-type', 'location'}})

        context.route('**/*', local_dispatch)
        page = context.new_page()
        yield page, context, playwright.expect
        browser.close()


def proof(page, name):
    if folder := os.environ.get('SYSAI_ORG_MAP_PROOF_DIR'):
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=path / f'{name}.png', animations='disabled')


def load(page, expect):
    page.goto('http://testserver/departments?view=map')
    expect(page.locator('#org-map-canvas')).to_have_class(re.compile('is-ready'))


def test_employee_photo_in_map_search_inspector_and_failed_load(map_browser):
    page, _, expect = map_browser
    with SessionLocal() as db:
        person = db.query(Employee).filter_by(name='Анна Орлова').one()
        person.photo_key = 'avatars/private.png'
        db.commit()
        eid = person.id

    page.route('**/avatars/employee/**', lambda route: route.fulfill(
        content_type='image/svg+xml', body='<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16"/>'))
    load(page, expect)
    node = page.locator(f'[data-node-key="employee:{eid}"] .org-map-person-avatar')
    image = node.locator('img')
    expect(image).to_be_visible()
    url = image.get_attribute('src')
    expect(image).to_have_js_property('naturalWidth', 16)
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Анна Орлова')
    expect(page.locator('#org-map-search-results img')).to_have_attribute('src', url)
    query.press('Enter')
    inspector = page.locator('#org-inspector .org-map-person-avatar')
    expect(inspector.locator('img')).to_have_attribute('src', url)
    inspector.locator('img').evaluate("img => { img.src = 'data:image/png,invalid'; }")
    expect(inspector.locator('img')).to_have_count(0)
    expect(inspector).to_have_text('АО')


def test_org_map_search_inspector_and_controls(map_browser):
    page, _, expect = map_browser
    load(page, expect)
    zoom = page.locator('#org-zoom-value')
    assert int(zoom.inner_text().rstrip('%')) >= 55
    expect(page.locator('[data-map-relate]')).to_have_count(3)
    proof(page, '01-dark-workspace')
    page.get_by_role('button', name='Увеличить').click()
    page.locator('[data-zoom="fit"]').click()
    page.locator('[data-map-reset-positions]').click()
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Нет такого сотрудника')
    expect(page.get_by_text('Ничего не найдено')).to_be_visible()
    query.fill('Проектирование')
    results = page.locator('#org-map-search-results button')
    expect(results).to_have_count(2)
    scope = page.get_by_role('combobox', name='Область поиска')
    scope.select_option('departments')
    expect(results).to_have_count(1)
    expect(results).to_contain_text('Проектирование')
    scope.select_option('employees')
    expect(results).to_have_count(1)
    expect(results).to_contain_text('Анна Орлова')
    query.focus()
    query.press('Enter')
    inspector = page.locator('#org-inspector')
    expect(inspector).to_be_visible()
    expect(inspector).to_contain_text('Анна Орлова')
    proof(page, '02-selected-employee')
    page.keyboard.press('Escape')
    expect(inspector).to_be_hidden()


def test_org_map_light_and_mobile_help(map_browser):
    page, context, expect = map_browser
    context.add_cookies([{'name': 'sysai_theme', 'value': 'light', 'url': 'http://testserver'}])
    load(page, expect)
    expect(page.locator('html')).to_have_attribute('data-theme', 'light')
    proof(page, '03-light-workspace')
    page.set_viewport_size({'width': 390, 'height': 844})
    load(page, expect)
    assert page.locator('.org-workbench').bounding_box()['x'] == 0
    page.locator('.org-map-help summary').click()
    expect(page.get_by_text('Управление картой')).to_be_visible()
    assert page.locator('.org-map-hint').bounding_box()['x'] >= 0
    assert page.evaluate('document.documentElement.scrollWidth') == 390
    proof(page, '04-mobile-help')
    page.locator('.org-map-help summary').click()
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Сервисная команда')
    query.press('Enter')
    expect(page.locator('#org-inspector')).to_contain_text('Сервисная команда')
    proof(page, '07-mobile-department-inspector')
    page.set_viewport_size({'width': 320, 'height': 568})
    load(page, expect)
    page.locator('.org-map-help summary').click()
    hint = page.locator('.org-map-hint').bounding_box()
    assert hint['x'] >= 0 and hint['x'] + hint['width'] <= 320
    assert hint['y'] + hint['height'] <= 568


def drag(page, point, target):
    page.mouse.move(*point)
    page.mouse.down()
    page.mouse.move(*target, steps=15)


def test_org_map_drag_persistence_reset_and_assignment(map_browser):
    page, _, expect = map_browser
    load(page, expect)
    page.locator('[data-zoom="fit"]').click()
    dept = page.locator('[data-node-kind="department"]').filter(has_text='Проектирование')
    dept_title = dept.get_by_text('Проектирование', exact=True)
    dept_title.scroll_into_view_if_needed()
    box = dept_title.bounding_box()
    point = (box['x'] + 30, box['y'] + box['height'] / 2)
    coordinate = lambda: dept.evaluate('e => [e.style.left, e.style.top]')
    previous = coordinate()
    with page.expect_response(lambda r: r.url.endswith('/departments/map/position') and r.request.method == 'POST') as saved:
        drag(page, point, (point[0] + 44, point[1] - 30))
        page.mouse.up()
    assert saved.value.ok
    expect(page.get_by_text('Положение подразделения сохранено')).to_be_visible()
    shifted = coordinate()
    assert previous != shifted
    page.reload()
    expect(page.locator('#org-map-canvas')).to_have_class(re.compile('is-ready'))
    assert coordinate() == shifted
    proof(page, '05-moved-department-after-reload')
    page.locator('[data-map-reset-positions]').click()
    confirm = page.locator('#org-confirm-dialog')
    expect(confirm).to_be_visible()
    confirm.get_by_role('button', name='Сбросить').click()
    expect(page.get_by_text('Автоматическое расположение восстановлено')).to_be_visible()
    page.wait_for_function('([name, left, top]) => Array.from(document.querySelectorAll(\'[data-node-kind="department"]\')).some(e => e.textContent.includes(name) && e.style.left === left && e.style.top === top)', arg=['Проектирование', *previous])

    page.locator('[data-zoom="fit"]').click()
    employee = page.locator('[data-node-kind="employee"]').filter(has_text='Вера Новикова')
    employee.scroll_into_view_if_needed()
    src, dst = employee.bounding_box(), dept_title.bounding_box()
    drag(page, (src['x'] + src['width'] / 2, src['y'] + src['height'] / 2), (dst['x'] + dst['width'] / 2, dst['y'] + dst['height'] / 2))
    expect(dept).to_have_class(re.compile('is-drop-target'))
    proof(page, '06-assignment-drop-target')
    page.mouse.up()
    assignment = page.locator('#org-assign-dialog')
    expect(assignment).to_be_visible()
    expect(assignment).to_contain_text('Вера Новикова')
    expect(assignment).to_contain_text('Проектирование')
    assignment.get_by_role('button', name='Сохранить связь').click()
    expect(assignment).to_be_hidden()
    expect(page.locator('#org-map-canvas')).to_have_class(re.compile('is-ready'))
    dept.get_by_role('button', name='Состав', exact=True).click()
    expect(page.locator('#org-inspector')).to_contain_text('Вера Новикова')
    proof(page, '09-assigned-employee-in-department')


def test_org_map_pan_branches_and_explicit_relation_drag(map_browser):
    page, _, expect = map_browser
    load(page, expect)
    stage = page.locator('#org-map-scroll')
    canvas = page.locator('#org-map-canvas')
    box = stage.bounding_box()
    origin = (box['x'] + 24, box['y'] + 28)
    transform = canvas.evaluate('e => e.style.transform')
    drag(page, origin, (origin[0] + 50, origin[1] + 34))
    page.mouse.up()
    assert canvas.evaluate('e => e.style.transform') != transform

    branches = page.locator('[data-collapse-all]')
    employee = page.locator('[data-node-kind="employee"]').filter(has_text='Анна Орлова')
    branches.click()
    expect(employee).to_be_hidden()
    branches.click()
    expect(employee).to_be_visible()
    page.locator('[data-zoom="fit"]').click()
    source = page.locator('[data-node-kind="department"]').filter(has_text='Автоматизация')
    handle = source.get_by_role('button', name='Связать подразделение')
    target = page.locator('[data-node-kind="department"]').filter(has_text='Сервисная команда')
    handle.scroll_into_view_if_needed()
    src, dst = handle.bounding_box(), target.bounding_box()
    drag(page, (src['x'] + src['width'] / 2, src['y'] + src['height'] / 2), (dst['x'] + dst['width'] / 2, dst['y'] + dst['height'] / 2))
    expect(target).to_have_class(re.compile('is-drop-target'))
    page.mouse.up()
    dialog = page.locator('#org-relation-dialog')
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text('Автоматизация')
    expect(dialog).to_contain_text('Сервисная команда')
    proof(page, '08-explicit-relation-dialog')
    dialog.get_by_role('button', name='Отмена').click()
    expect(dialog).to_be_hidden()


def test_org_map_glass_with_director(map_browser):
    page, context, expect = map_browser
    # The designation is name-based; this record exists only in the isolated test database.
    with SessionLocal() as db:
        db.add(Employee(name='Корнюшко Сергей Михайлович', position='Директор', active=True))
        db.commit()
    for theme in ('dark', 'light'):
        context.add_cookies([{'name': 'sysai_theme', 'value': theme, 'url': 'http://testserver'}])
        load(page, expect)
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        director = page.locator('.org-map-person-node.is-director')
        expect(director).to_be_visible()
        expect(director).to_contain_text('Корнюшко Сергей Михайлович')
        assert 'blur' in director.evaluate('node => getComputedStyle(node).backdropFilter')
        proof(page, f'10-frosted-glass-{theme}-director')
