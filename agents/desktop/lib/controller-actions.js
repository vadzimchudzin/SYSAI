'use strict';

const fs = require('node:fs');
const path = require('node:path');
const apps = require('./apps');
const build = require('./buildrecord');

// Use the same native-file rule as the build receipt. Do not sort candidates and pick a winner.
function controllerCards(root, pipeline) {
  const facts = pipeline.facts || {};
  const units = Array.isArray(facts.units) ? facts.units : [];
  const rows = units.length ? units : [{ id: '', controller: facts.controller, language: facts.language }];
  const ids = units.map((u) => u.id.toLowerCase());
  const stage = (pipeline.stages || []).find((s) => s.stage === 'build');
  return rows.map((u) => {
    let id = u.program && !['machine_expert', 'haiwell_happy'].includes(u.program) ? '' : apps.formatOfUnit(u);
    if (!id && !u.id && !u.controller) {
      // Legacy single-PLC project without controller facts: only a unique native file can identify its IDE.
      try { id = path.extname(build.unitFile(root, facts)).toLowerCase() === '.gpc' ? 'hawell' : 'me'; } catch { /* no unique file */ }
    }
    const lang = (u.menu ? (u.menu.language.find((entry) => entry.available && entry.chosen) || {}).value : u.language) || '';
    const language = (id === 'me' && ['st', 'ld'].includes(lang)) || (id === 'hawell' && lang === 'ld') ? lang : '';
    const row = units.length > 1 ? (stage?.units || []).find((s) => s.unit === u.id) : stage;
    const card = { unit: u.id, title: u.title_short || u.id, name: u.title || '', id,
      program: id ? apps.format(id).title : '', language, compiled: row?.state === 'done' && !stage?.skipped, open: null, reason: '' };
    try {
      if (!id) throw Error('Среда шкафа не определена');
      if (new Set(ids).size !== ids.length) throw Error('Идентификаторы шкафов повторяются');
      const file = build.unitFile(root, facts, u.id);
      const full = path.join(fs.realpathSync(root), file);
      if (!apps.format(id).exts.includes(path.extname(full).toLowerCase())) throw Error('Формат файла не соответствует среде шкафа');
      const tokens = file.toLowerCase().split(/[^a-z0-9_]+/);
      if (tokens.some((token) => (ids.includes(token) || /^plc[0-9]+$/.test(token)) && u.id && token !== u.id.toLowerCase())) throw Error('Путь содержит идентификатор другого шкафа');
      if (fs.statSync(full).nlink > 1) throw Error('Файл имеет несколько имён');
      const artifact_hash = build.sha256Of(full);
      card.open = { id, title: card.program, file: full, controllerRequest: {
        operation: 'open', project_id: fs.realpathSync(root), unit: u.id,
        line_id: u.line_id || '', cabinet_id: u.cabinet_id || u.cabinet || '', controller_id: u.controller_id || u.id,
        artifact_hash, file, IDE: u.program || (id === 'me' ? 'machine_expert' : 'haiwell_happy'), language,
        // The design-time PLC/HMI link choice is not an online endpoint.
        target: null,
      } };
    } catch (error) { card.reason = error.message; }
    return card;
  });
}

function verifiedOpen(root, pipeline, request) {
  if (!request || request.operation !== 'open') throw Error('Операция контроллера недоступна');
  const current = controllerCards(root, pipeline).find((c) => c.unit === request.unit)?.open;
  if (!current || Object.keys(current.controllerRequest).some((key) => current.controllerRequest[key] !== request[key])) {
    throw Error('Файл или конфигурация шкафа изменились. Обновите проект.');
  }
  return current;
}

module.exports = { controllerCards, verifiedOpen };
