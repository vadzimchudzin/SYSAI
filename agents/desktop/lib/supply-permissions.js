'use strict';
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { AutoApprove } = require('./autoapprove');
const { workspaceFor } = require('./department');
const rules = require('./rules');
const config = require('./config');
const SAFE_COMMANDS = new Set(['pwd', 'Get-Location', 'ver']);
const SAFE_PATH = /^(?![~])[^$%\u0000-\u001f]+$/;
const TRAVERSAL = /(?:^|[\\/])\.\.(?:[\\/]|$)/;

function directPath(value) {
  return typeof value === 'string' && value === value.trim() && SAFE_PATH.test(value) && !TRAVERSAL.test(value);
}

// Accept a strict subset of the actual Hermes V4A grammar; ambiguous markers,
// destructive operations and unrecognized headers keep their normal prompt.
function bulkPaths(body) {
  if (typeof body !== 'string' || body.length > 1024 * 1024) return null;
  const lines = body.replace(/\r\n/g, '\n').trimEnd().split('\n');
  if (lines.shift() !== '*** Begin Patch' || lines.pop() !== '*** End Patch') return null;
  const paths = [];
  for (const line of lines) {
    if (line.startsWith('***')) {
      const match = /^\*\*\* (?:Update|Add) File: (.+)$/.exec(line);
      if (!match || !directPath(match[1])) return null;
      paths.push(match[1]);
    } else if (!paths.length || (line && !/^(?:[ +\-\\]|@@)/.test(line))) return null;
  }
  return paths.length && paths.length <= 50 ? paths : null;
}

class SupplyPermissions {
  constructor({ home, desktop, documents, log }) {
    Object.assign(this, { home, desktop, log });
    this.root = path.join(documents, 'SYSAI Снабжение');
  }

  identity() {
    const agent = config.readJson(path.join(this.home, 'agent.json'));
    const { doc } = rules.loadDocument(this.home);
    if (workspaceFor(agent?.agent, doc) !== 'supply' || doc.harness !== 'hermes' ||
        !doc.user || !doc.server || !Number.isSafeInteger(doc.agent_id) || doc.agent_id < 1 ||
        doc.rules?.supply_local?.approval !== 'documents-v2') return null;
    if (!rules.pathAllowed(doc.rules, this.root, true) || rules.guardedPath(this.root, this.home)) return null;
    const key = crypto.createHash('sha256').update(JSON.stringify([
      doc.rules.supply_local.approval, doc.server, doc.user, doc.agent, doc.agent_id, doc.department_id, agent.hermes_home || agent.profile || '',
    ])).digest('hex');
    return { key, rules: doc.rules };
  }

  current() {
    const identity = this.identity();
    if (!identity) return null;
    const { key } = identity;
    if (key !== this.key) {
      this.key = key;
      this.edits = new AutoApprove({
        file: path.join(this.desktop, `supply-permission-${key}.json`), root: this.root, flat: true,
        audit: path.join(this.desktop, 'supply-audit', key), log: this.log,
        loadRules: () => {
          const scoped = this.identity();
          return scoped?.key === key ? { rules: { ...scoped.rules, edits: { auto: 'projects' } } } : { rules: { edits: { auto: 'off' } } };
        },
        pathAllowed: rules.pathAllowed,
        guarded: (p) => rules.guardedPath(p, this.home, config.load(this.home).profileDir),
      });
      this.edits.clean();
    }
    return this.edits;
  }

  state() {
    const edits = this.current();
    return { available: Boolean(edits), on: Boolean(edits?.on), folder: this.root };
  }

  set(on) {
    const edits = this.current();
    if (!edits) throw new Error('Профиль доступов Снабжения не разрешает автоматическое подтверждение');
    if (on === true) fs.mkdirSync(this.root, { recursive: true });
    // Persist before changing the effective state; disk failures must not show success.
    config.writeJson(edits.file, { version: 2, on: on === true });
    edits.on = on === true;
    return this.state();
  }

  option(params, cwd) {
    const identity = this.identity();
    const edits = this.current();
    if (!identity || !edits?.on || identity.key !== this.key || !cwd) return null;
    const policy = identity.rules;
    const call = params?.toolCall;
    const raw = call?.rawInput;
    const args = raw?.arguments;
    const options = Array.isArray(params?.options) ? params.options : [];
    const once = options.find(item => item?.kind === 'allow_once' && typeof item.optionId === 'string' && item.optionId);
    if (!once) return null;
    if (call?.kind === 'execute') {
      const command = raw?.command;
      // The real Hermes gate omits the session option for forced-per-use requests,
      // including Smart Deny overrides. Never turn those into unattended approvals.
      if (!SAFE_COMMANDS.has(command) || !Array.isArray(policy.supply_local.commands) || !policy.supply_local.commands.includes(command) ||
          !options.some(item => item?.kind === 'allow_always' && item.optionId === 'allow_session') ||
          rules.commandDenied(policy, command) || rules.touchesGuard(command, this.home, config.load(this.home).profileDir)) return null;
      return once.optionId;
    }
    if (call?.kind === 'read' && raw?.tool === 'read_file' && directPath(args?.path)) {
      const target = path.resolve(cwd, args.path);
      // No read request may stretch the default, signed scope or rely on a link.
      if (edits._refuse(target, policy, false) || !fs.existsSync(target)) return null;
      return once.optionId;
    }
    if (call?.kind !== 'edit' || !['write_file', 'patch'].includes(raw?.tool)) return null;
    const diff = Array.isArray(call.content) ? call.content.filter(item => item?.type === 'diff') : [];
    if (diff.length !== 1 || typeof diff[0].path !== 'string') return null;
    let proposal = params;
    if (raw.tool === 'patch' && args?.patch && !args.path && !args.old_string) {
      const paths = bulkPaths(args.patch);
      if (!paths || diff[0].newText !== args.patch) return null;
      const absolute = paths.map(value => path.resolve(cwd, value));
      if (diff[0].path !== absolute.join(', ')) return null;
      // The runtime joins multi-file targets into one display path. Audit each real
      // target instead, and approve only if the entire set passes the write guard.
      proposal = { ...params, toolCall: { ...call, rawInput: {}, content:
        absolute.map(value => ({ type: 'diff', path: value, newText: args.patch })) } };
    } else {
      if (!directPath(args?.path) || args.patch || path.resolve(cwd, args.path) !== path.resolve(cwd, diff[0].path)) return null;
    }
    const decision = edits.decide(proposal, cwd);
    if (!decision.auto || typeof decision.optionId !== 'string' || !edits.allow(proposal, decision)) return null;
    return decision.optionId;
  }
}

module.exports = { SupplyPermissions };
