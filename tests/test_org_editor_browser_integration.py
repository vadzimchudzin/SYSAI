"""Run with env -u SYSAI_TEST_DATABASE_URL python -m pytest -q tests/test_org_editor_browser_integration.py.

Chromium executes the real template/assets. Every request is fulfilled by the local
TestClient; no browser or application traffic goes to a deployment.
"""
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from app import accounts
from app.db import Department, Employee, EmployeeDepartment, OrgRelation, SessionLocal

ORIGIN = 'http://testserver'
MAP = '/departments?view=map'
READY = '#org-map-canvas.is-ready'


@pytest.fixture
def studio(client):
    pw = pytest.importorskip('playwright.sync_api')
    with SessionLocal() as db:
        a, b, c = [Department(name=n) for n in ('Аналитика', 'Проектирование', 'Сервис')]
        mover, head, spare = [Employee(name=n, active=True) for n in ('Анна Волкова', 'Иван Орлов', 'Елена Котова')]
        db.add_all((a, b, c, mover, head, spare))
        db.flush()
        db.add_all((
            EmployeeDepartment(employee_id=mover.id, department_id=a.id, role='Инженер', responsibilities='Чертежи', is_primary=True),
            EmployeeDepartment(employee_id=mover.id, department_id=c.id, role='Эксперт'),
            EmployeeDepartment(employee_id=head.id, department_id=b.id, role='Начальник', is_primary=True),
        ))
        ids = (a.id, b.id, c.id, mover.id, head.id, spare.id)
        db.commit()
    with pw.sync_playwright() as runtime:
        chromium = runtime.chromium
        if not Path(chromium.executable_path).is_file():
            pytest.skip('Run python -m playwright install chromium')
        with chromium.launch() as browser:
            def connect(http=client, width=1440, theme=None):
                ctx = browser.new_context(viewport={'width': width, 'height': 900}, service_workers='block', reduced_motion='reduce')
                page = ctx.new_page()
                failures, traffic, errors = {}, [], []
                page.on('pageerror', lambda error: errors.append(str(error)))

                def dispatch(route):
                    req = route.request
                    if not req.url.startswith(ORIGIN + '/'):
                        return route.abort()
                    path = urlsplit(req.url).path
                    code = failures.pop((req.method, path), None)
                    if code:
                        traffic.append((req.method, path, code, req.post_data))
                        return route.fulfill(status=code, json={'detail': 'Тестовый сбой сохранения'})
                    headers = {k: v for k, v in req.headers.items() if k in {'content-type', 'accept'}}
                    if theme:
                        http.cookies.set('sysai_theme', theme)
                    resp = http.request(req.method, req.url, content=req.post_data_buffer,
                                        headers=headers, follow_redirects=False)
                    traffic.append((req.method, path, resp.status_code, req.post_data))
                    route.fulfill(status=resp.status_code, body=resp.content,
                                  headers={k: v for k, v in resp.headers.items() if k in {'content-type', 'location'}})

                ctx.route('**/*', dispatch)
                return page, failures, traffic, errors

            yield ids, connect, pw.expect, client


def load(page):
    assert page.goto(ORIGIN + MAP).ok
    page.locator(READY).wait_for()


def node(page, kind, id_):
    return page.locator(f'[data-node-key="{kind}:{id_}"]')


def coords(card):
    return card.evaluate('e => [parseFloat(e.style.left), parseFloat(e.style.top)]')


def center(card):
    box = card.bounding_box()
    return box['x'] + box['width'] * .48, box['y'] + box['height'] * .42


def drag(page, start, end):
    page.mouse.move(*start)
    page.mouse.down()
    page.mouse.move(*end, steps=16)
    page.mouse.up()


def department_xy(dep):
    with SessionLocal() as db:
        row = db.get(Department, dep)
        return row.map_x, row.map_y


def memberships(person):
    with SessionLocal() as db:
        return {r.department_id: (r.role, r.responsibilities, r.is_primary)
                for r in db.query(EmployeeDepartment).filter_by(employee_id=person)}


def test_position_failure_rolls_back_then_retry_survives_reload_and_reset(studio):
    (a, *_), connect, expect, _ = studio
    page, fail, _, errors = connect()
    load(page)
    card = node(page, 'department', a)
    initial = coords(card)
    start = center(card)
    end = (start[0] + 54, start[1] + 47)
    fail['POST', '/departments/map/position'] = 503
    drag(page, start, end)
    expect(page.locator('#org-toast')).to_contain_text('Тестовый сбой сохранения')
    assert coords(card) == initial
    assert department_xy(a) == (None, None)
    drag(page, start, end)
    expect(page.locator('#org-toast')).to_contain_text('Положение подразделения сохранено')
    saved = coords(card)
    assert saved != initial and list(department_xy(a)) == saved
    page.reload()
    page.locator(READY).wait_for()
    assert coords(card) == saved
    reset = page.locator('[data-map-reset-positions]')
    confirm = page.locator('#org-confirm-dialog').get_by_role('button', name='Сбросить')
    fail['POST', '/departments/map/reset-layout'] = 503
    reset.click()
    confirm.click()
    expect(page.locator('#org-toast')).to_have_text('Тестовый сбой сохранения')
    assert coords(card) == saved
    assert list(department_xy(a)) == saved
    reset.click()
    confirm.click()
    expect(page.locator('#org-toast')).to_contain_text('Автоматическое расположение восстановлено')
    assert coords(card) == initial
    assert department_xy(a) == (None, None)
    page.reload()
    page.locator(READY).wait_for()
    assert coords(card) == initial
    assert not errors


def test_drag_membership_failure_then_atomic_move(studio):
    (a, b, c, mover, head, _), connect, expect, _ = studio
    page, fail, traffic, errors = connect()
    load(page)
    source = node(page, 'employee', mover)
    target = node(page, 'department', b)
    home = coords(source)
    before = memberships(mover)
    drag(page, center(source), center(target))
    dialog = page.locator('#org-assign-dialog')
    expect(dialog).to_be_visible()
    dialog.locator('[name=source_department_id]').select_option(str(a))
    expect(dialog.locator('[name=role]')).to_have_value('Инженер')
    expect(dialog.locator('[name=responsibilities]')).to_have_value('Чертежи')
    submit = dialog.get_by_role('button', name='Сохранить связь')
    fail['POST', '/departments/map/assign'] = 503
    submit.click()
    expect(dialog.get_by_role('alert')).to_contain_text('Тестовый сбой сохранения')
    expect(submit).to_be_enabled()
    expect(dialog.locator('[name=source_department_id]')).to_have_value(str(a))
    assert memberships(mover) == before
    assert coords(source) == home
    submit.click()
    expect(page.locator('#org-toast')).to_contain_text('Сотрудник перемещён')
    assert memberships(mover) == {b: ('Инженер', 'Чертежи', False), c: before[c]}
    assert memberships(head)[b][2] is True
    assert len([row for row in traffic if row[:3] == ('POST', '/departments/map/assign', 200)]) == 1
    page.reload()
    page.locator(READY).wait_for()
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Анна Волкова')
    query.press('Enter')
    inspector = page.locator('#org-inspector')
    expect(inspector.locator(f'[data-membership="{b}"]')).to_be_visible()
    expect(inspector.locator(f'[data-membership="{c}"]')).to_be_visible()
    expect(inspector.locator(f'[data-membership="{a}"]')).to_have_count(0)
    assert not errors


def test_search_roster_add_and_head_replacement(studio):
    (_, b, _, _, old_head, spare), connect, expect, _ = studio
    page, _, _, errors = connect()
    load(page)
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('不存在')
    expect(page.get_by_text('Ничего не найдено')).to_be_visible()
    query.fill('пРОЕКТИРОВАНИЕ')
    expect(page.locator('#org-map-search-results button')).to_have_count(1)
    query.press('Enter')
    inspector = page.locator('#org-inspector')
    expect(inspector).to_contain_text('Проектирование')
    inspector.locator('[data-pick-search]').fill('Котова')
    expect(inspector.locator('[data-pick-emp]')).to_have_count(1)
    inspector.locator(f'[data-pick-emp="{spare}"]').click()
    member = inspector.locator(f'[data-member="{spare}"]')
    expect(member).to_contain_text('Елена Котова')
    assert memberships(spare)[b][2] is False
    assert memberships(old_head)[b][2] is True
    member.locator('[data-toggle-head]').click()
    expect(member.locator('[data-toggle-head]')).to_have_attribute('title', 'Снять с руководства')
    old = inspector.locator(f'[data-member="{old_head}"] [data-toggle-head]')
    expect(old).to_have_attribute('title', 'Назначить руководителем')
    assert memberships(spare)[b][2] is True
    assert memberships(old_head)[b][2] is False
    assert not errors


@pytest.mark.parametrize('width', [1440, 390])
def test_search_and_view_controls_fit_viewport(studio, width):
    _, connect, expect, _ = studio
    page, _, _, errors = connect(width=width)
    load(page)
    assert page.evaluate('document.documentElement.scrollWidth') == width
    for selector in ('#org-zoom-value', '[data-zoom=fit]', '[data-map-reset-positions]'):
        box = page.locator(selector).bounding_box()
        assert box and 0 <= box['x'] < box['x'] + box['width'] <= width + 1
    zoom = page.locator('#org-zoom-value')
    initial = int(zoom.inner_text().strip('%'))
    page.locator('[data-zoom=in]').click()
    page.wait_for_function('n => parseInt(document.querySelector("#org-zoom-value").textContent) > n', arg=initial)
    page.locator('[data-zoom=reset]').click()
    expect(zoom).to_have_text('100%')
    # Find an unobstructed point in the pan surface, not a node/toolbar/minimap.
    viewport = page.locator('#org-map-scroll')
    start = viewport.evaluate('''el => {
        const r = el.getBoundingClientRect();
        for (let y = Math.ceil(r.top) + 30; y < Math.min(r.bottom, innerHeight) - 50; y += 20)
            for (let x = Math.ceil(r.left) + 35; x < Math.min(r.right, innerWidth) - 50; x += 18) {
                const p = document.elementFromPoint(x, y);
                if (p === el || p === document.querySelector('#org-map-canvas')) return [x, y];
            }
        return null;
    }''')
    assert start is not None
    canvas = page.locator(READY)
    before = canvas.evaluate('el => el.style.transform')
    drag(page, start, (start[0] + 38, start[1] + 25))
    assert canvas.evaluate('el => el.style.transform') != before
    panned = canvas.evaluate('el => el.style.transform')
    page.locator('[data-zoom=fit]').click()
    page.wait_for_function('v => document.querySelector("#org-map-canvas").style.transform !== v', arg=panned)
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Елена')
    query.press('Enter')
    inspector = page.locator('#org-inspector')
    expect(inspector).to_contain_text('Елена Котова')
    box = inspector.bounding_box()
    assert box and box['x'] >= -1 and box['x'] + box['width'] <= width + 1
    expect(inspector.get_by_text('Елена Котова', exact=True).first).to_be_in_viewport()
    if folder := os.getenv('SYSAI_ORG_EDITOR_PROOF_DIR'):
        proof = Path(folder)
        proof.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=proof / f'org-editor-{width}.png', animations='disabled')
    assert not errors


def test_viewer_cannot_open_editor_or_write(studio):
    (a, b, _, mover, _, _), connect, _, client = studio
    accounts.create_user('qa-map-viewer', 'qa-viewer-test-password', 'user', 'synthetic QA')
    with TestClient(client.app) as viewer:
        assert viewer.post('/login', data={'username': 'qa-map-viewer', 'password': 'qa-viewer-test-password'},
                           follow_redirects=False).status_code == 303
        page, _, _, _ = connect(viewer)
        assert page.goto(ORIGIN + MAP).status == 403
        assert page.locator(READY).count() == 0
        assert viewer.post('/departments/map/assign', json={
            'employee_id': mover, 'department_id': b, 'source_department_id': a,
        }).status_code == 403
        assert viewer.post('/departments/map/reset-layout', json={}).status_code == 403
        assert viewer.post('/departments/map/position', json={
            'node_type': 'department', 'department_id': a, 'map_x': 10, 'map_y': 20,
        }).status_code == 403
        assert department_xy(a) == (None, None)
        assert a in memberships(mover) and b not in memberships(mover)


def test_stale_move_surfaces_real_conflict_without_writing_destination(studio):
    (a, b, c, mover, head, _), connect, expect, client = studio
    page, _, traffic, errors = connect()
    load(page)
    drag(page, center(node(page, 'employee', mover)), center(node(page, 'department', b)))
    dialog = page.locator('#org-assign-dialog')
    expect(dialog).to_be_visible()
    source = dialog.locator('[name=source_department_id]')
    source.select_option(str(a))
    # Another authorized edit moves the same source membership before this tab submits.
    response = client.post('/departments/map/assign', json={
        'employee_id': mover, 'department_id': c, 'source_department_id': a,
    })
    assert response.is_success
    settled = memberships(mover)
    assert set(settled) == {c}
    submit = dialog.get_by_role('button', name='Сохранить связь')
    with page.expect_response(lambda r: r.url.endswith('/departments/map/assign') and r.status == 409) as conflict:
        submit.click()
    wire = conflict.value
    assert wire.request.headers['accept'] == 'application/json'
    assert wire.json()['detail'] == 'Сотрудник больше не состоит в исходном подразделении'
    alert = dialog.get_by_role('alert')
    expect(alert).to_be_visible()
    visible_error = alert.inner_text()
    expect(submit).to_be_enabled()
    assert any(row[:3] == ('POST', '/departments/map/assign', 409) for row in traffic)
    assert memberships(mover) == settled
    assert memberships(head)[b][2] is True
    source.select_option(str(c))
    submit.click()
    expect(page.locator('#org-toast')).to_contain_text('Сотрудник перемещён')
    assert memberships(mover) == {b: settled[c]}
    assert not errors
    assert 'Сотрудник больше не состоит в исходном подразделении' in visible_error


def test_cyclic_relationship_preserves_original_and_explains_rejection(studio):
    (a, b, *_), connect, expect, http = studio
    page, _, _, errors = connect()
    load(page)
    # Simulate another admin saving A → B while this map is open.
    assert http.post('/departments/map/relation', json={
        'source_type': 'department', 'source_id': a, 'target_type': 'department', 'target_id': b,
    }).is_success
    page.keyboard.down('Shift')
    try:
        drag(page, center(node(page, 'department', a)), center(node(page, 'department', b)))
    finally:
        page.keyboard.up('Shift')
    dialog = page.locator('#org-relation-dialog')
    expect(dialog).to_be_visible()
    expect(dialog.locator('#org-relation-summary')).to_have_text('Проектирование → Аналитика')
    submit = dialog.get_by_role('button', name='Сохранить связь')
    with page.expect_response(lambda r: r.url.endswith('/departments/map/relation') and r.status == 409) as conflict:
        submit.click()
    reason = 'Эта связь создаст замкнутый цикл'
    assert conflict.value.json()['detail'] == reason
    expect(dialog.get_by_role('alert')).to_have_text(reason)
    expect(submit).to_be_enabled()
    with SessionLocal() as db:
        assert {(r.source_id, r.target_id) for r in db.query(OrgRelation)} == {(a, b)}
    assert not errors


def test_stale_layout_card_rolls_back_and_displays_not_found(studio):
    (_, _, c, *_), connect, expect, _ = studio
    page, _, _, errors = connect()
    load(page)
    card = node(page, 'department', c)
    previous = coords(card)
    start = center(card)
    # Simulate deletion after render, without fabricating the API response.
    with SessionLocal() as db:
        db.query(EmployeeDepartment).filter_by(department_id=c).delete()
        db.delete(db.get(Department, c))
        db.commit()
    with page.expect_response(lambda r: r.url.endswith('/departments/map/position') and r.status == 404) as stale:
        drag(page, start, (start[0] - 36, start[1] + 35))
    reason = 'Карточка не найдена'
    assert stale.value.json()['detail'] == reason
    expect(page.locator('#org-toast')).to_have_text(reason)
    assert coords(card) == previous
    page.reload()
    page.locator(READY).wait_for()
    expect(card).to_have_count(0)
    assert not errors


def seed_full_roster(a, b, c):
    with SessionLocal() as db:
        extra = [Department(name=f'Проектная группа {i:02d}') for i in range(4, 11)]
        db.add_all(extra)
        db.flush()
        departments = [a, b, c] + [d.id for d in extra]
        for i in range(28):
            person = Employee(name=f'Тестовый сотрудник {i + 1:02d}', position='Инженер', active=True)
            db.add(person)
            db.flush()
            db.add(EmployeeDepartment(employee_id=person.id, department_id=departments[i % 10]))
        db.commit()


def test_user_sized_map_starts_readable_then_pans_searches_and_fits(studio):
    (a, b, c, *_), connect, expect, http = studio
    seed_full_roster(a, b, c)
    page, _, _, errors = connect()
    redirect = http.get('/organization', follow_redirects=False)
    assert redirect.status_code == 303 and redirect.headers['location'] == MAP
    load(page)
    expect(page.locator('[data-node-kind=department]')).to_have_count(10)
    expect(page.locator('[data-node-kind=employee]')).to_have_count(31)
    zoom = page.locator('#org-zoom-value')
    initial = int(zoom.inner_text().strip('%'))
    assert initial >= 80
    expect(node(page, 'company', 1)).to_be_in_viewport(ratio=.95)
    if folder := os.getenv('SYSAI_ORG_EDITOR_PROOF_DIR'):
        proof = Path(folder)
        proof.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=proof / 'org-editor-31-employees-10-departments.png', animations='disabled')
    viewport = page.locator('#org-map-scroll').bounding_box()
    start = (viewport['x'] + 34, viewport['y'] + 30)
    canvas = page.locator(READY)
    before = canvas.evaluate('e => e.style.transform')
    drag(page, start, (start[0] + 85, start[1] + 55))
    assert canvas.evaluate('e => e.style.transform') != before
    expect(zoom).to_have_text(f'{initial}%')
    query = page.get_by_role('searchbox', name='Поиск по карте')
    query.fill('Тестовый сотрудник 28')
    expect(page.locator('#org-map-search-results button')).to_have_count(1)
    query.press('Enter')
    expect(page.locator('#org-inspector')).to_contain_text('Тестовый сотрудник 28')
    page.keyboard.press('Escape')
    page.locator('[data-zoom=fit]').click()
    page.wait_for_function('initial => parseInt(document.querySelector("#org-zoom-value").textContent) < initial', arg=initial)
    visible_departments = page.locator('[data-node-kind=department]')
    for i in range(10):
        expect(visible_departments.nth(i)).to_be_in_viewport(ratio=.95)
    assert not errors


def test_director_is_only_company_child_and_glass_cards_stay_readable(studio):
    (a, b, c, mover, *_), connect, expect, http = studio
    seed_full_roster(a, b, c)
    with SessionLocal() as db:
        director = Employee(name='Корнюшко Сергей Михайлович', position='Директор', active=True)
        db.add(director)
        db.flush()
        director_id = director.id
        db.commit()
    # Stored links must not bypass the designated director or promote another person above them.
    for edge in [
        dict(source_type='company', source_id=1, target_type='department', target_id=b),
        dict(source_type='employee', source_id=mover, target_type='employee', target_id=director_id),
    ]:
        assert http.post('/departments/map/relation', json=edge).is_success
    for theme in ('dark', 'light'):
        page, _, _, errors = connect(theme=theme)
        load(page)
        expect(page.locator('html')).to_have_attribute('data-theme', theme)
        expect(page.locator('[data-node-kind=department]')).to_have_count(10)
        expect(page.locator('[data-node-kind=employee]')).to_have_count(32)
        director_key = f'employee:{director_id}'
        director_node = node(page, 'employee', director_id)
        company_node = node(page, 'company', 1)
        expect(director_node.get_by_text('Корнюшко Сергей Михайлович', exact=True)).to_be_visible()
        expect(director_node).to_be_in_viewport(ratio=.95)
        assert coords(director_node)[1] > coords(company_node)[1]
        tree = json.loads(page.locator('#org-map-tree').text_content())
        parents = {n['key']: n['parent'] for n in tree['nodes']}
        assert {key for key, parent in parents.items() if parent == 'company:1'} == {director_key}
        assert len([k for k in parents if k.startswith('department:')]) == 10
        assert len([k for k in parents if k.startswith('employee:')]) == 32
        for key in set(parents) - {director_key, 'company:1'}:
            child = key
            seen = set()
            while child != director_key:
                assert child not in seen and child not in {None, 'company:1'}, key
                seen.add(child)
                child = parents[child]
            assert page.locator(f'[data-node-key="{key}"]').evaluate(
                'n => parseFloat(n.style.top)') > coords(director_node)[1], key
        expect(page.locator('.org-map-edge-director')).to_have_count(1)
        for surface in (company_node, director_node, node(page, 'department', b)):
            style = surface.evaluate('''e => {
                const s = getComputedStyle(e);
                return {shadow: s.boxShadow, background: s.backgroundImage, blur: s.backdropFilter};
            }''')
            assert 'linear-gradient(' in style['background'] and 'blur(' in style['blur']
            assert style['shadow'] != 'none'
        if folder := os.getenv('SYSAI_ORG_EDITOR_PROOF_DIR'):
            proof = Path(folder)
            proof.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=proof / f'org-editor-director-glass-{theme}.png', animations='disabled')
        assert not errors
