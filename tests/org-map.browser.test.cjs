// Isolated Chromium regression checks. Run with `node --test tests/org-map.browser.test.cjs`
// after installing Playwright and Chromium (Playwright can also be supplied via NODE_PATH).
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { chromium } = require('playwright');

const origin = 'http://org-map.fixture';
const asset = name => readFileSync(path.resolve(__dirname, '../app/static', name), 'utf8');
const membership = (department_id, is_primary = false) => ({ department_id, role: `Role ${department_id}`, responsibilities: `Work ${department_id}`, is_primary });
const departments = [1, 2, 3].map(id => ({ id, name: `Department ${id}`, active: true, accent: id, map_x: null, map_y: null }));
const employee = { id: 7, name: 'Fixture Person', position: 'Engineer', memberships: [membership(1, true), membership(3)] };
const group = { id: 8, name: 'Fixture Lead', position: 'Lead', memberships: [membership(2, true)] };
const tree = { nodes: [
  { key: 'company:1' }, ...departments.map(dep => ({ key: `department:${dep.id}`, parent: 'company:1', kind: 'block', relation_id: 30 + dep.id, label: `Department ${dep.id}` })),
  { key: 'employee:7', parent: 'department:1', kind: 'manager', employee_id: 7, department_id: 1 },
  { key: 'employee:8', parent: 'department:2', kind: 'manager', employee_id: 8, department_id: 2 },
], cross: [] };
const relations = [{ id: 44, source: 'company:1', target: 'employee:7', label: 'Original leader' }];
const input = name => `<input type="hidden" name="${name}">`;
function fixture(data, graph) {
  return `<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${asset('org-map.css')}
  #org-map-stage { position:absolute; inset:74px 0 0; } .org-map-node,.org-map-root { min-width:150px; min-height:65px; }
  .org-map-drop-hint[hidden],label[hidden] { display:none; } </style>
  <input type="search" id="org-map-search" aria-label="Search map"><select id="org-map-search-scope" aria-label="Search scope"><option value="all">All</option><option value="employees">Employees</option><option value="departments">Departments</option></select><div id="org-map-search-results" hidden></div>
  <button data-zoom="fit">Fit</button><button data-zoom="in">Zoom in</button><button id="org-zoom-value"></button><button data-map-reset-positions>Automatic</button>
  <div id="org-map-stage" class="org-map-stage"><div id="org-map-scroll" class="org-map-scroll" tabindex="0"><div class="org-map-canvas" id="org-map-canvas">
    <svg class="org-map-lines"></svg>
    <div class="org-map-root" data-node-kind="company" data-node-key="company:1" data-map-node><strong>Fixture Company</strong></div>
    ${data.departments.map(d => `<div class="org-map-node org-map-dept-node" data-map-node data-node-kind="department" data-node-key="department:${d.id}" data-department-id="${d.id}" data-drop-department><strong>${d.name}</strong><button type="button" data-map-relate>Connect</button></div>`).join('')}
    ${data.employees.map(e => `<a href="/employee" class="org-map-node org-map-person-node" data-map-node data-node-kind="employee" data-node-key="employee:${e.id}" data-employee-id="${e.id}" draggable="false"><span class="org-map-person-copy"><strong>${e.name}</strong></span></a>`).join('')}
  </div></div><aside id="org-inspector" hidden></aside></div><div id="org-toast"></div>
  <dialog id="org-assign-dialog"><p id="org-assign-summary"></p><form id="org-assign-form">${input('employee_id')}${input('department_id')}<input name="role"><textarea name="responsibilities"></textarea><input name="is_primary" type="checkbox"><p class="org-map-dialog-error" role="alert"></p><button type="submit">Save assignment</button><button type="button" data-dialog-close>Cancel</button></form></dialog>
  <dialog id="org-relation-dialog"><p id="org-relation-summary"></p><form id="org-relation-form">${['source_type', 'source_id', 'target_type', 'target_id'].map(input).join('')}<label>Kind<select name="relation_type"><option value="reports_to">Reports to</option><option value="linked_to">Linked to</option></select></label><input name="label"><p class="org-map-dialog-error" role="alert"></p><button type="submit">Save relation</button></form></dialog>
  <script id="org-map-tree" type="application/json">${JSON.stringify(graph)}</script>
  <script id="org-map-data" type="application/json">${JSON.stringify(data)}</script>
  <script src="/org-map-views.js"></script><script src="/org-map.js"></script>`;
}
async function setup(t, config = {}) {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1320, height: 860 }, reducedMotion: 'reduce', ...(config.pageOptions || {}) });
  page.setDefaultTimeout(5000);
  const data = { departments: structuredClone(departments), employees: structuredClone([employee, group]), relations: structuredClone(relations) };
  const graph = structuredClone(tree);
  const requests = [], errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.route('**/*', async route => {
    const request = route.request();
    const { pathname } = new URL(request.url());
    if (!request.url().startsWith(origin + '/')) return route.abort();
    if (pathname === '/org-map.js' || pathname === '/org-map-views.js') return route.fulfill({ contentType: 'text/javascript', body: asset(pathname.slice(1)) });
    if (pathname === '/departments') return route.fulfill({ contentType: 'text/html', body: fixture(data, graph) });
    const payload = request.postDataJSON();
    requests.push({ pathname, payload });
    if (pathname === '/departments/map/position') {
      if (config.rejectPosition) return route.fulfill({ status: 409, json: { detail: 'Cannot save position' } });
      Object.assign(data.departments.find(d => d.id === payload.department_id), { map_x: payload.map_x, map_y: payload.map_y });
      return route.fulfill({ json: { ok: true } });
    }
    if (pathname === '/departments/map/reset-layout') {
      data.departments.forEach(d => { d.map_x = d.map_y = null; });
      return route.fulfill({ json: { ok: true } });
    }
    if (pathname === '/departments/map/assign') {
      if (config.rejectAssign?.()) return route.fulfill({ status: 409, json: { detail: 'Membership changed' } });
      const person = data.employees.find(e => e.id === payload.employee_id);
      const from = person.memberships.find(m => m.department_id === payload.source_department_id);
      if (from) person.memberships = person.memberships.filter(m => m !== from);
      person.memberships.push({ ...membership(payload.department_id), role: payload.role ?? from?.role ?? '', is_primary: payload.is_primary ?? false });
      graph.nodes.find(n => n.key === `employee:${person.id}`).parent = `department:${payload.department_id}`;
      return route.fulfill({ json: { ok: true } });
    }
    if (pathname === '/departments/map/relation') {
      if (config.rejectRelation) return route.fulfill({ json: { ok: false, detail: 'Relation limit' } });
      return route.fulfill({ json: { ok: true } });
    }
    return route.abort();
  });
  await page.goto(`${origin}/departments?view=map`);
  await page.locator('#org-map-canvas.is-ready').waitFor();
  return { page, errors, requests, data };
}
const card = (page, key) => page.locator(`[data-node-key="${key}"]`);
const stylePosition = node => node.evaluate(n => [Number.parseFloat(n.style.left), Number.parseFloat(n.style.top)]);
async function startDrag(page, locator) {
  const box = await locator.boundingBox();
  assert.ok(box);
  const point = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
  await page.mouse.move(point.x, point.y); await page.mouse.down();
  return point;
}
async function dragOnto(page, source, target) {
  const box = await target.boundingBox();
  await startDrag(page, source);
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 9 }); await page.mouse.up();
}
const submit = (page, name) => page.getByRole('button', { name }).click();

test('desktop starts readable, pans, and supports zoom and Fit', async t => {
  const { page, errors } = await setup(t);
  const label = page.locator('#org-zoom-value');
  const canvas = page.locator('#org-map-canvas');
  assert.ok(parseInt(await label.textContent()) >= 90);
  const original = await canvas.evaluate(n => n.style.transform);
  await page.mouse.move(40, 90); await page.mouse.down(); await page.mouse.move(135, 145, { steps: 5 }); await page.mouse.up();
  assert.notEqual(await canvas.evaluate(n => n.style.transform), original);
  await submit(page, 'Zoom in');
  await page.waitForFunction(() => Number.parseInt(document.querySelector('#org-zoom-value').textContent) > 100);
  await submit(page, 'Fit');
  await page.waitForFunction(() => Number.parseInt(document.querySelector('#org-zoom-value').textContent) <= 100);
  assert.deepEqual(errors, []);
});

test('department position and edge update live, save through the position endpoint, reload and reset', async t => {
  const { page, errors, requests } = await setup(t);
  const dep = card(page, 'department:1');
  const old = await stylePosition(dep);
  const path = page.locator('.org-map-edge-hit[data-edge-id="31"]');
  const d = await path.getAttribute('d');
  const from = await startDrag(page, dep.locator('strong'));
  await page.mouse.move(from.x + 85, from.y + 125, { steps: 8 });
  await page.waitForFunction(oldPath => document.querySelector('.org-map-edge-hit[data-edge-id="31"]').getAttribute('d') !== oldPath, d);
  assert.deepEqual(requests, []);
  await page.mouse.up();
  await page.getByText('Положение подразделения сохранено').waitFor();
  const moved = await stylePosition(dep);
  assert.notDeepEqual(moved, old);
  assert.deepEqual(requests[0], { pathname: '/departments/map/position', payload: { node_type: 'department', department_id: 1, map_x: moved[0], map_y: moved[1] } });
  assert.equal(await page.locator('dialog[open]').count(), 0);
  await page.reload(); await page.locator('#org-map-canvas.is-ready').waitFor();
  assert.deepEqual(await stylePosition(dep), moved);
  assert.notEqual(await path.getAttribute('d'), d);
  page.once('dialog', async dialog => dialog.accept());
  await submit(page, 'Automatic');
  await page.getByText('Автоматическое расположение восстановлено').waitFor();
  assert.deepEqual(await stylePosition(dep), old);
  assert.equal(await path.getAttribute('d'), d);
  assert.deepEqual(errors, []);
});

test('position rejection and pointer cancellation restore the previous layout', async t => {
  const { page, errors, requests } = await setup(t, { rejectPosition: true });
  const dep = card(page, 'department:1');
  const old = await stylePosition(dep);
  const from = await startDrag(page, dep.locator('strong'));
  await page.mouse.move(from.x + 70, from.y + 95, { steps: 5 });
  await page.evaluate(() => document.querySelector('[data-node-key="department:1"]').dispatchEvent(new PointerEvent('pointercancel', { pointerId: 1, bubbles: true })));
  await page.mouse.up();
  assert.deepEqual(await stylePosition(dep), old);
  assert.deepEqual(requests, []);
  await dep.focus(); await page.keyboard.press('Shift+ArrowRight');
  await page.getByText('Cannot save position').waitFor();
  assert.equal(requests.length, 1);
  assert.deepEqual(await stylePosition(dep), old);
  assert.deepEqual(errors, []);
});

test('employee drag proposes an atomic move, failed submission preserves state and can be retried', async t => {
  let rejected = true;
  const { page, requests, data, errors } = await setup(t, { rejectAssign: () => rejected });
  const source = card(page, 'employee:7');
  const oldPosition = await stylePosition(source);
  await dragOnto(page, source, card(page, 'department:2'));
  const form = page.locator('#org-assign-form');
  await form.waitFor();
  assert.equal(await form.locator('[name=source_department_id]').inputValue(), '1');
  assert.match(await page.locator('#org-assign-summary').textContent(), /Department 1/);
  assert.equal(await form.locator('[role=alert]').textContent(), '');
  assert.deepEqual(await stylePosition(source), oldPosition);
  assert.deepEqual(requests, []);
  await submit(page, 'Save assignment');
  await page.getByText('Membership changed').waitFor();
  assert.deepEqual(data.employees[0].memberships.map(m => m.department_id), [1, 3]);
  assert.deepEqual(await stylePosition(source), oldPosition);
  rejected = false;
  await Promise.all([page.waitForEvent('framenavigated'), submit(page, 'Save assignment')]);
  await page.getByText('Сотрудник перемещён').waitFor();
  assert.deepEqual(requests.map(r => r.payload), [{ employee_id: 7, department_id: 2, source_department_id: 1 }, { employee_id: 7, department_id: 2, source_department_id: 1 }]);
  assert.deepEqual(data.employees[0].memberships.map(m => m.department_id), [3, 2]);
  assert.equal(data.employees[0].memberships[1].is_primary, false);
  assert.equal(data.employees[0].memberships[1].role, 'Role 1');
  assert.deepEqual(errors, []);
});

test('employee-to-lead drop can replace an explicit relation and handles an ok:false response', async t => {
  const { page, requests, errors } = await setup(t, { rejectRelation: true });
  await dragOnto(page, card(page, 'employee:7'), card(page, 'employee:8'));
  const form = page.locator('#org-relation-form');
  await form.waitFor();
  assert.equal(await page.locator('#org-relation-summary').textContent(), 'Fixture Lead → Fixture Person');
  await form.locator('select[name=replace_relation_id]').selectOption('44');
  await submit(page, 'Save relation');
  await page.getByText('Relation limit').waitFor();
  assert.deepEqual(requests[0].payload, { source_type: 'employee', source_id: 8, target_type: 'employee', target_id: 7, relation_type: 'reports_to', label: '', replace_relation_id: 44 });
  assert.equal(await form.getByRole('button', { name: 'Save relation' }).isEnabled(), true);
  assert.deepEqual(errors, []);
});


test('search scope filters results and Enter centers the chosen employee without a write', async t => {
  const { page, errors, requests } = await setup(t);
  const search = page.getByRole('searchbox', { name: 'Search map' });
  const scope = page.getByRole('combobox', { name: 'Search scope' });
  const results = page.locator('#org-map-search-results');
  await search.fill('e');
  assert.equal(await results.locator('button').count(), 5);
  await scope.selectOption('employees');
  assert.equal(await results.locator('button[data-kind="employee"]').count(), 2);
  assert.equal(await results.locator('button[data-kind="department"]').count(), 0);
  await scope.selectOption('departments');
  assert.equal(await results.locator('button[data-kind="department"]').count(), 3);
  assert.equal(await results.locator('button[data-kind="employee"]').count(), 0);
  await scope.selectOption('employees');
  await search.fill('Fixture Person');
  await page.keyboard.press('Enter');
  await page.locator('#org-inspector h3').getByText('Fixture Person').waitFor();
  assert.equal(await card(page, 'employee:7').evaluate(n => n.classList.contains('is-selected')), true);
  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
});


test('mobile keeps readable zoom and a two-finger pinch also pans with its midpoint', async t => {
  const { page, errors, requests } = await setup(t, { pageOptions: { viewport: { width: 390, height: 820 }, hasTouch: true, isMobile: true } });
  await page.addStyleTag({ content: 'html,body{ margin:0 }' });
  const label = page.locator('#org-zoom-value');
  const canvas = page.locator('#org-map-canvas');
  const initial = parseInt(await label.textContent());
  assert.ok(initial >= 90);
  const matrix = () => canvas.evaluate(node => {
    const { a, e, f } = new DOMMatrix(getComputedStyle(node).transform);
    return { scale: a, x: e, y: f };
  });
  const before = await matrix();
  const viewport = await page.locator('#org-map-scroll').boundingBox();
  const anchor = { x: (115 - viewport.x - before.x) / before.scale, y: (670 - viewport.y - before.y) / before.scale };
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: 75, y: 670, id: 1 }, { x: 155, y: 670, id: 2 }] });
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: 85, y: 705, id: 1 }, { x: 235, y: 705, id: 2 }] });
  await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
  assert.ok(parseInt(await label.textContent()) > initial);
  const after = await matrix();
  assert.ok(Math.abs(viewport.x + after.x + anchor.x * after.scale - 160) < 1);
  assert.ok(Math.abs(viewport.y + after.y + anchor.y * after.scale - 705) < 1);
  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
});


test('the department relation handle and the keyboard inspector both open a connection, not a position save', async t => {
  const { page, errors, requests } = await setup(t);
  const first = card(page, 'department:1');
  const second = card(page, 'department:2');
  const position = await stylePosition(first);
  await dragOnto(page, first.getByRole('button', { name: 'Connect' }), second);
  const form = page.locator('#org-relation-form');
  await form.waitFor();
  assert.equal(await page.locator('#org-relation-summary').textContent(), 'Department 2 → Department 1');
  assert.deepEqual(await stylePosition(first), position);
  await page.keyboard.press('Escape');
  assert.equal(await form.isVisible(), false);
  await first.getByRole('button', { name: 'Connect' }).focus();
  await page.keyboard.press('Enter');
  const picker = page.locator('#org-inspector [data-map-relation-picker]');
  await picker.waitFor();
  assert.equal(await picker.locator('select').evaluate(n => n === document.activeElement), true);
  await picker.locator('select').selectOption('department:2');
  await picker.getByRole('button', { name: 'Настроить связь' }).click();
  await form.waitFor();
  assert.equal(await page.locator('#org-relation-summary').textContent(), 'Department 2 → Department 1');
  assert.deepEqual(requests, []);
  assert.deepEqual(errors, []);
});

test('legacy org chart rejects non-employee drops and does not reload on an unsuccessful JSON response', async t => {
  const browser = await chromium.launch();
  t.after(() => browser.close());
  const page = await browser.newPage({ viewport: { width: 1000, height: 720 } });
  page.setDefaultTimeout(5000);
  const writes = [];
  let successful = false;
  let loads = 0;
  await page.route('**/*', route => {
    const request = route.request(), { pathname } = new URL(request.url());
    if (!request.url().startsWith(origin + '/')) return route.abort();
    if (pathname === '/organization') {
      loads++;
      return route.fulfill({ contentType: 'text/html', body: `<!doctype html><style>#orgViewport{width:950px;height:650px;overflow:hidden;position:relative}#orgStage{width:1600px;height:1000px;transform-origin:0 0}#orgStage div{position:absolute;width:140px;height:80px;top:180px}#source{left:430px}#destination{left:750px}</style><span id="orgZoomValue"></span><div id="orgViewport"><div id="orgStage"><div id="source" draggable="true" data-org-draggable="true" data-employee-id="7" data-source-department-id="1">Fixture person</div><div id="destination" data-drop-department="2">Destination</div></div></div><div id="orgToast"></div><script src="/org-chart.js"></script>` });
    }
    if (pathname === '/org-chart.js') return route.fulfill({ contentType: 'text/javascript', body: asset('org-chart.js') });
    writes.push({ pathname, payload: request.postDataJSON() });
    return route.fulfill({ json: successful ? { ok: true, message: 'Moved' } : { ok: false, detail: 'Rejected' } });
  });
  await page.goto(`${origin}/organization`);
  await page.waitForFunction(() => document.querySelector('#orgZoomValue').textContent === '85%');
  const destination = page.locator('#destination');
  await destination.evaluate(node => {
    const dataTransfer = new DataTransfer(); dataTransfer.setData('text/plain', '7');
    node.dispatchEvent(new DragEvent('drop', { dataTransfer, bubbles: true }));
  });
  assert.deepEqual(writes, []);
  const source = page.locator('#source');
  await source.dragTo(destination);
  await page.getByText('Rejected').waitFor();
  assert.equal(loads, 1);
  assert.equal(await source.getAttribute('data-source-department-id'), '1');
  assert.deepEqual(writes[0], { pathname: '/api/org/departments/2/members/7', payload: { is_head: false, move_from_department_id: 1 } });
  successful = true;
  await Promise.all([page.waitForEvent('framenavigated'), source.dragTo(destination)]);
  assert.equal(loads, 2);
  assert.equal(writes.length, 2);
});
