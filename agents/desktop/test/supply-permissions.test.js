'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const crypto = require('node:crypto');
const { SupplyPermissions } = require('../lib/supply-permissions');

test('Supply opts in persistently to real ACP file-edit approvals, scoped to verified registration and signed folders', t => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'supply-permissions-'));
  t.after(() => fs.rmSync(dir, { recursive: true, force: true }));
  const home = path.join(dir, 'installation');
  fs.mkdirSync(home);
  const registration = { agent: 'supply' };
  fs.writeFileSync(path.join(home, 'agent.json'), JSON.stringify(registration));
  const doc = { ...registration, agent_id: 2, user: 'employee', server: 'https://example.test',
    department_id: 2, harness: 'hermes', workspace: { mode: 'supply', capabilities: ['invoices'] },
    rules: { folders: { write: ['*'], deny: [] }, commands: { run: true, deny: [] },
      supply_local: { approval: 'documents-v2', commands: ['pwd'] } } };
  function sync() {
    const raw = JSON.stringify({ doc });
    fs.writeFileSync(path.join(home, 'access.json'), raw);
    fs.writeFileSync(path.join(home, 'state.json'), JSON.stringify({ access_sha: crypto.createHash('sha256').update(raw).digest('hex') }));
  }
  sync();
  const boot = () => new SupplyPermissions({ home, desktop: path.join(home, 'desktop'), documents: dir });
  let mode = boot();
  const root = mode.state().folder;
  const edit = (p, tool = 'write_file') => ({ sessionId: 's', toolCall: { kind: 'edit',
    rawInput: { tool, arguments: { path: p } }, content: [{ type: 'diff', path: p, newText: 'new' }] },
  options: [{ kind: 'allow_always', optionId: 'always' }, { kind: 'allow_once', optionId: 'real-once' }] });
  assert.equal(mode.state().on, false);
  assert.equal(mode.option(edit('invoice.txt'), root), null);
  mode.set(true);
  mode = boot();
  assert.equal(mode.state().on, true);
  assert.equal(mode.option(edit('invoice.txt'), root), 'real-once');
  assert.equal(mode.option(edit('next.txt', 'patch'), root), 'real-once');
  assert.equal(mode.option(edit('next.txt', 'terminal'), root), null);
  const pwd = () => ({ sessionId: 's', options: [{ kind: 'allow_once', optionId: 'allow_once' },
    { kind: 'allow_always', optionId: 'allow_session' }, { kind: 'reject_once', optionId: 'deny' }],
  toolCall: { kind: 'execute', rawInput: { command: 'pwd', description: 'Test literal command' } } });
  assert.equal(mode.option(pwd(), root), 'allow_once');
  const forceAsk = pwd();
  forceAsk.options.splice(1, 1);
  assert.equal(mode.option(forceAsk, root), null);
  const chained = pwd();
  chained.toolCall.rawInput.command = 'pwd; whoami';
  assert.equal(mode.option(chained, root), null);
  doc.rules.commands.deny.push('pwd');
  sync();
  assert.equal(mode.option(pwd(), root), null);
  doc.rules.commands.deny = [];
  doc.rules.commands.run = false;
  sync();
  assert.equal(mode.option(pwd(), root), null);
  doc.rules.commands.run = true;
  sync();

  const read = (...parts) => ({ ...edit('irrelevant.txt'), toolCall: { kind: 'read',
    rawInput: { tool: 'read_file', arguments: { path: path.join(...parts) } } } });
  fs.writeFileSync(path.join(root, 'source.txt'), 'inside');
  assert.equal(mode.option(read(root, 'source.txt'), root), 'real-once');
  assert.equal(mode.option(read(dir, 'source.txt'), root), null);
  doc.rules.folders.deny.push(path.join(root, 'source.txt'));
  sync();
  assert.equal(mode.option(read(root, 'source.txt'), root), null);
  doc.rules.folders.deny = [];
  sync();

  const patch = (other = path.join(root, 'more.txt'), extra = '') => {
    const first = path.join(root, 'invoice.txt');
    const body = ['*** Begin Patch', `*** Add File: ${first}`, '+entry',
      `*** Add File: ${other}`, '+extra', extra, '*** End Patch'].join('\n');
    return { ...edit('irrelevant.txt'), toolCall: { kind: 'edit', rawInput: { tool: 'patch', arguments: { patch: body } },
      content: [{ type: 'diff', path: `${first}, ${other}`, newText: body }] } };
  };
  assert.equal(mode.option(patch(), root), 'real-once');
  assert.equal(mode.option(patch(path.join(dir, 'outside.txt')), root), null);
  assert.equal(mode.option(patch(undefined, `*** Delete File: ${path.join(root, 'source.txt')}`), root), null);
  const nativeFile = process.env.SYSAI_NATIVE_ACP_FIXTURE;
  if (nativeFile) {
    const native = JSON.parse(fs.readFileSync(nativeFile, 'utf8'));
    for (const [kind, value] of Object.entries(native)) {
      const restored = JSON.parse(JSON.stringify(value).replaceAll('/__SYSAI_TEST_ROOT__', root));
      assert.equal(mode.option({ ...restored, sessionId: 's' }, root), 'allow_once', `native ${kind} ACP payload`);
    }
  }
  assert.equal(mode.option(edit('../external.txt'), root), null);
  assert.equal(mode.option(edit('.env'), root), null);
  fs.symlinkSync(dir, path.join(root, 'escape'), 'junction');
  assert.equal(mode.option(edit('escape/external.txt'), root), null);
  const external = path.join(dir, 'external.txt');
  fs.writeFileSync(external, 'original');
  fs.linkSync(external, path.join(root, 'linked.txt'));
  assert.equal(mode.option(edit('linked.txt'), root), null);
  assert.equal(mode.option(edit('NUL.txt'), root), null);
  const editWrongPath = edit('invoice.txt');
  editWrongPath.toolCall.content[0].path = 'other.txt';
  assert.equal(mode.option(editWrongPath, root), null);
  doc.rules.folders.deny.push(path.join(root, 'blocked'));
  sync();
  assert.equal(mode.option(edit('blocked/invoice.txt'), root), null);
  doc.user = 'other-user';
  sync();
  assert.equal(mode.state().on, false);
  assert.equal(mode.option(pwd(), root), null);
  assert.equal(mode.option(patch(), root), null);
  assert.equal(mode.option(read(root, 'source.txt'), root), null);
  doc.user = 'employee';
  sync();
  mode.set(false);
  const afterDisable = boot();
  assert.equal(afterDisable.state().on, false);
  assert.equal(afterDisable.option(pwd(), root), null);
  assert.equal(afterDisable.option(patch(), root), null);
  assert.equal(afterDisable.option(read(root, 'source.txt'), root), null);
  delete doc.rules.supply_local;
  sync();
  assert.equal(mode.state().available, false);
  assert.throws(() => mode.set(true), /не разрешает/);
});
