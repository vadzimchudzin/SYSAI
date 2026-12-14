'use strict';
const { execFile } = require('node:child_process');
const path = require('node:path');
const { promisify } = require('node:util');
const { readJson } = require('./config');
const { workspaceFor } = require('./department');
const { loadDocument } = require('./rules');
const run = promisify(execFile);
const changed = 'Подключение агента изменилось. Перезапустите окно перед работой с накладными.';

function registeredServer(server) {
  let url;
  try { url = new URL(server); } catch { throw new Error('Некорректный адрес сервера SYSAI.'); }
  const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
  if (url.username || url.password || /[?#]/.test(server) ||
      !(url.protocol === 'https:' || (loopback && url.protocol === 'http:'))) {
    throw new Error('Для накладных нужен защищённый HTTPS-адрес сервера SYSAI.');
  }
  return `${url.origin}${url.pathname.replace(/\/+$/, '')}`;
}

function serviceBase(server) { return `${registeredServer(server)}/agents/api/supply`; }

async function readCredential(home, execute, mode = []) {
  const python = readJson(path.join(home, 'desktop', 'desktop.json'))?.python;
  if (typeof python !== 'string' || !path.isAbsolute(python)) {
    throw new Error('Синхронизатор не готов. Обновите агент и повторите попытку.');
  }
  const env = { ...process.env };
  delete env.SYSAI_AGENT_TOKEN;
  try {
    const {stdout} = await execute(python, ['-I', '-m', 'sysai_agent.supply_credentials', home, ...mode],
      {env, windowsHide: true, encoding: 'utf8', timeout: 10000, maxBuffer: 16384});
    return JSON.parse(stdout);
  } catch {
    // Never surface child output or errors: it can contain the credential.
    throw new Error('Не удалось проверить подключение агента. Обновите синхронизатор и повторите попытку.');
  }
}

async function registeredApiConfig(home, execute = run) {
  const installed = () => readJson(path.join(home, 'agent.json')) || {};
  const keys = ['agent', 'server', 'public_key'];
  const cfg = installed();
  if (!keys.every(k => typeof cfg[k] === 'string' && cfg[k])) return {server: '', token: ''};
  const server = registeredServer(cfg.server);
  const credentials = await readCredential(home, execute, ['registered']);
  const current = installed();
  const matches = keys.every(k => current[k] === cfg[k] && credentials?.[k] === cfg[k]);
  const token = matches && typeof credentials.token === 'string' && /^[\x21-\x7e]+$/.test(credentials.token)
    ? credentials.token : '';
  return {server, token};
}

function registeredInvoiceService(home, execute = run) {
  let bound;
  const identity = ({agent, server, public_key, department_id}) => JSON.stringify([agent, server, public_key, department_id]);
  function local() {
    const cfg = readJson(path.join(home, 'agent.json')) || {};
    const {doc} = loadDocument(home);
    return workspaceFor(cfg.agent, doc) === 'supply' ? {...cfg, department_id: doc.department_id} : null;
  }
  function current(registration) {
    const cfg = local();
    return !!cfg && identity(cfg) === registration;
  }
  return {
    configured() { return Boolean(local()); },
    async resolve() {
      const cfg = local();
      if (!cfg) throw new Error('Снабжение недоступно этому агенту.');
      const registration = identity(cfg);
      if (bound && bound !== registration) throw new Error(changed);
      const base = serviceBase(cfg.server);
      const credentials = await readCredential(home, execute);
      if (!current(registration) || (bound && bound !== registration)) throw new Error(changed);
      if (!credentials || identity(credentials) !== registration ||
          typeof credentials.token !== 'string' || !/^[\x21-\x7e]+$/.test(credentials.token)) {
        throw new Error('Нет подтверждённого подключения к снабжению. Синхронизируйте агент и повторите попытку.');
      }
      bound = registration;
      return {base, token: credentials.token, current: () => current(registration)};
    },
  };
}
module.exports = {registeredInvoiceService, serviceBase, registeredApiConfig};
