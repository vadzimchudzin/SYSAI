'use strict';
const assert = require('node:assert/strict');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { test } = require('node:test');
const { workspaceFor, installedWorkspace, requiredWorkspace, requireWorkspace, checkOperation } = require('../lib/department');

const agent = 'fixture-agent';
const workspaces = {
  plc: { mode: 'plc', capabilities: ['projects', 'plc'] },
  supply: { mode: 'supply', capabilities: ['invoices'] },
  sales: { mode: 'sales', capabilities: ['tenders'] },
  general: { mode: 'general', capabilities: [] },
};
const doc = (workspace) => ({ agent, department_id: 42, workspace, profile: { code: 'opo-engineer' } });

test('signed workspace is explicit, exclusive, and does not default to legacy profiles', () => {
  for (const [mode, workspace] of Object.entries(workspaces)) assert.equal(workspaceFor(agent, doc(workspace)), mode);
  for (const malformed of [null, 'supply', {}, { mode: 'supply', capabilities: ['plc'] },
    { mode: 'sales', capabilities: ['projects', 'tenders'] }, { mode: 'sales', capabilities: ['invoices', 'tenders'] },
    { mode: 'supply', capabilities: ['invoices', 'projects'] }, { mode: 'plc', capabilities: ['plc'] }]) {
    assert.equal(workspaceFor(agent, doc(malformed)), 'general');
  }
  for (const code of ['opo-engineer', 'opo-lead']) {
    const legacy = { agent, department: 'ОПО', profile: { code } };
    assert.equal(workspaceFor(agent, legacy), 'general');
  }
  assert.equal(workspaceFor('opo-named-agent', { agent: 'opo-named-agent' }), 'general');
  assert.equal(workspaceFor(agent, { agent, department: 'Снабжение' }), 'general');
  assert.equal(workspaceFor(agent, { ...doc(workspaces.supply), department_id: null }), 'general');
});

test('installation uses matched and synchronized snapshot, not desktop config; refresh is read through', (t) => {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-workspace-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const write = (file, data) => fs.writeFileSync(path.join(home, file), JSON.stringify(data));
  const sync = (d) => {
    write('access.json', {doc: d});
    const sha = createHash('sha256').update(fs.readFileSync(path.join(home, 'access.json'))).digest('hex');
    write('state.json', {access_sha: sha});
  };
  fs.mkdirSync(path.join(home, 'desktop'));
  write('desktop/desktop.json', {agent, workspace: workspaces.supply});
  sync(doc(workspaces.supply));
  assert.equal(installedWorkspace(home), 'general');
  write('agent.json', {agent: 'other-agent', workspace: workspaces.supply});
  assert.equal(installedWorkspace(home), 'general');
  write('agent.json', {agent, workspace: workspaces.plc});
  assert.equal(installedWorkspace(home), 'supply');
  assert.doesNotThrow(() => checkOperation(home, 'supply:upload', []));
  assert.throws(() => checkOperation(home, 'projects:create', []), /ПЛК недоступны/);
  write('access.json', {doc: doc(workspaces.plc)});
  assert.equal(installedWorkspace(home), 'general');
  sync(doc(workspaces.plc));
  assert.equal(installedWorkspace(home), 'plc');
  assert.doesNotThrow(() => checkOperation(home, 'projects:list', []));
  assert.throws(() => checkOperation(home, 'supply:upload', []), /Снабжение недоступно/);
  sync(doc(workspaces.general));
  assert.equal(installedWorkspace(home), 'general');
});

test('department IPC preflight preserves common chat, export and Swarm settings', () => {
  for (const [target, channel, args] of [
    ['sales', 'tenders:search'], ['sales', 'tenders:last'], ['sales', 'tenders:export'], ['sales', 'tenders:setKeywords'],
    ['supply', 'supply:status'], ['supply', 'supply:export'], ['supply', 'supply:recognize'],
    ['plc', 'projects:list'], ['plc', 'projects:confirm-build'], ['plc', 'projects:open-controller'],
    ['plc', 'canvas:pointer'], ['plc', 'canvas:open'], ['plc', 'apps:open'], ['plc', 'auto:set'],
    ['plc', 'conv:export', [{project: 'demo'}]], ['plc', 'swarm:start', [{project: 'demo'}]],
  ]) {
    const required = requiredWorkspace(channel, args);
    assert.equal(required, target);
    for (const mode of Object.keys(workspaces)) {
      if (mode === target) assert.doesNotThrow(() => requireWorkspace(mode, required));
      else assert.throws(() => requireWorkspace(mode, required), /недоступн|только коммерческому/);
    }
  }
  for (const shared of ['acp:request', 'chats:list', 'chats:write', 'conv:export', 'storage:list', 'swarm:prefs', 'swarm:allowed', 'swarm:start']) {
    assert.equal(requiredWorkspace(shared, [{}]), null);
  }
});

test('renderer permits only workspace tabs plus common tools, including settings', async () => {
  const { normalizeWorkspace, tabAllowed, defaultTab } = await import('../renderer/js/workspace.mjs');
  assert.equal(normalizeWorkspace('unknown'), 'general');
  for (const mode of Object.keys(workspaces)) {
    for (const shared of ['preview', 'files', 'storage', 'settings']) assert.ok(tabAllowed(mode, shared));
    for (const plc of ['projects', 'canvas', 'signalcheck']) assert.equal(tabAllowed(mode, plc), mode === 'plc');
    for (const supply of ['supplyQueue', 'supplyOriginal', 'supplyCard', 'supplyCanvas']) assert.equal(tabAllowed(mode, supply), mode === 'supply');
    assert.equal(tabAllowed(mode, 'tenders'), mode === 'sales');
    assert.equal(tabAllowed(mode, 'supplyUnknown'), false);
    assert.ok(tabAllowed(mode, defaultTab(mode)));
  }
});


test('clearing the synchronized snapshot updates the workspace without restart', (t) => {
  const { watch, accessKey } = require('../lib/updates');
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'sysai-workspace-watch-'));
  t.after(() => fs.rmSync(home, { recursive: true, force: true }));
  const state = path.join(home, 'state.json');
  const set = (access_sha) => fs.writeFileSync(state, JSON.stringify({access_sha}));
  set('old-hash');
  let tick;
  const timer = {set: (fn) => { tick = fn; }, clear: () => {}};
  const heard = [];
  watch({home, key: accessKey, includeEmpty: true, timer, changed: (key) => heard.push(key)});
  set(undefined);
  tick();
  tick();
  set('new-hash');
  tick();
  assert.deepEqual(heard, ['', 'new-hash']);
});
