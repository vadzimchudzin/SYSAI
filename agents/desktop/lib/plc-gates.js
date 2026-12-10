'use strict';
const fs = require('node:fs');
const path = require('node:path');
const { execFile } = require('node:child_process');
const { promisify } = require('node:util');
const config = require('./config');
const run = promisify(execFile);

// Read the installed stage tool, never treat project-authored flags as computed readiness.
function stageTool(home) {
  const cwd = path.join(home, 'tools', 'plc-kit');
  const script = path.join(cwd, 'plcstage.py');
  if (!fs.existsSync(script)) throw Error('Установите инструмент plc-kit с проверкой этапов ПЛК.');
  const state = config.readJson(path.join(home, 'state.json')) || {};
  const desktop = config.readJson(path.join(home, 'desktop', 'desktop.json')) || {};
  const python = [state.tools?.['plc-kit']?.python, desktop.python].find((p) => typeof p === 'string' && p && fs.existsSync(p))
    || (config.WIN ? 'python' : 'python3');
  return { cwd, script, python };
}

async function call(home, args, executor = run) {
  const { cwd, script, python } = stageTool(home);
  try {
    const result = await executor(python, args(script), { cwd, timeout: 5000, maxBuffer: 1024 * 1024, windowsHide: true,
      env: { ...process.env, PYTHONIOENCODING: 'utf-8', PYTHONPATH: '', PYTHONNOUSERSITE: '1' } });
    return JSON.parse(result.stdout);
  } catch (err) {
    throw Error(String(err.stderr || '').trim().slice(0, 500) || 'Не удалось проверить результаты ПЛК.');
  }
}

async function readStageGates(home, project, executor) {
  const view = await call(home, (script) => ['-s', script, 'status', '--project-dir', project], executor);
  if (typeof view?.plc_ready !== 'boolean' || typeof view.hmi_allowed !== 'boolean' || !Array.isArray(view.plc_gates)) {
    throw Error('Обновите plc-kit: проверка этапов ПЛК недоступна.');
  }
  return view;
}

async function importVerification(home, project, file, executor) {
  return call(home, (script) => ['-s', script, 'record-verification', '--project-dir', project, '--input', file], executor);
}

module.exports = { readStageGates, importVerification };
