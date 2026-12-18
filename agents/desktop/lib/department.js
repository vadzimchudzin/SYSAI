'use strict';
// A local product constraint, not a security boundary. Read the synchronizer's
// verified registration snapshot, never renderer preferences or installer names.
const path = require('node:path');
const { readJson } = require('./config');
const { loadDocument } = require('./rules');

function workspaceFor(agent, doc) {
  if (typeof agent !== 'string' || !agent || !doc || doc.agent !== agent ||
      !Number.isSafeInteger(doc.department_id) || doc.department_id < 1) return 'general';
  const { mode, capabilities } = doc.workspace || {};
  if (!Array.isArray(capabilities)) return 'general';
  if (mode === 'supply' && capabilities.includes('invoices') &&
      !capabilities.includes('plc') && !capabilities.includes('projects')) return 'supply';
  if (mode === 'plc' && capabilities.includes('plc') && capabilities.includes('projects') &&
      !capabilities.includes('invoices')) return 'plc';
  if (mode === 'sales' && capabilities.includes('tenders') && !capabilities.includes('invoices') &&
      !capabilities.includes('plc') && !capabilities.includes('projects')) return 'sales';
  return 'general';
}

function installedWorkspace(home) {
  const agent = readJson(path.join(home, 'agent.json'))?.agent;
  return agent ? workspaceFor(agent, loadDocument(home).doc) : 'general';
}

function requiredWorkspace(channel, args = []) {
  if (channel.startsWith('supply:')) return 'supply';
  if (channel.startsWith('tenders:')) return 'sales';
  if (/^(projects:|canvas:|apps:|auto:)/.test(channel) ||
      (['conv:export', 'swarm:start'].includes(channel) && args[0]?.project)) return 'plc';
  return null;
}

function checkOperation(home, channel, args) {
  const required = requiredWorkspace(channel, args);
  if (required) requireWorkspace(installedWorkspace(home), required);
}

function requireWorkspace(workspace, required) {
  if (workspace !== required) throw new Error(required === 'supply' ? 'Снабжение недоступно этому агенту'
    : required === 'sales' ? 'Тендеры доступны только коммерческому отделу' : 'Функции ПЛК недоступны этому агенту');
}

module.exports = { workspaceFor, installedWorkspace, requiredWorkspace, requireWorkspace, checkOperation };
