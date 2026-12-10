'use strict';
// PLC-only display adapter. This file is not a catalog client or a hardware approval gate.
const fs = require('node:fs');
const path = require('node:path');

const FILE = '_work/plc-equipment-review.json';
const text = (v) => typeof v === 'string' ? v.trim().slice(0, 500) : '';
const id = (v) => typeof v === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(v);

const digest = (v) => typeof v === 'string' && v.length === 64 && /^[0-9a-f]+$/i.test(v);
const validRevisions = (r) => digest(r.catalog_revision) &&
  (r.claim_bundle_revision === undefined || r.claim_bundle_revision === null || digest(r.claim_bundle_revision));

function readReview(dir) {
  try {
    const file = path.join(dir, FILE);
    if (fs.statSync(file).size > 1024 * 1024) return [];
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    return data?.version === 2 && Array.isArray(data.units) ? data.units : [];
  } catch { return []; }
}

function inventory(unit) {
  // plc_units stores a controller string, not a reviewed slot map. Keep counts
  // and original model spelling, but do not treat the order as physical slots.
  const [cpu, ...parts] = text(unit.controller).split(/\s+\+\s+/);
  const rows = [{ instance_id: `${unit.id}:cpu`, model: cpu, slot: null }];
  for (const part of parts) {
    const m = /^(\d+)×(.+)$/.exec(part);
    const n = m ? Number(m[1]) : 1;
    if (n < 1 || n > 128 || rows.length + n > 129) {
      rows.push({ instance_id: `${unit.id}:unresolved:${rows.length}`, model: part, slot: null });
      continue;
    }
    for (let i = 0; i < n; i++) rows.push({ instance_id: `${unit.id}:unresolved:${rows.length}`, model: m ? m[2] : part, slot: null });
  }
  return rows;
}

const SCOPE = ['line_id', 'cabinet_id', 'spec_revision'];
const BASIS = ['controller', 'cabinet', 'src', 'program', 'language', ...SCOPE];
const matchesScope = (unit, review) => id(unit.id) && review?.unit_id === unit.id && /^[a-f0-9]{64}$/.test(unit.spec_revision || '') &&
  SCOPE.every((key) => typeof unit[key] === 'string' && unit[key].trim() && unit[key] === review[key]);
const status = (v) => ['needs_evidence', 'incompatible', 'compatible'].includes(v) ? v : '';
const checks = (rows) => Array.isArray(rows) ? rows.slice(0, 500).filter((r) =>
  text(r?.check) && text(r.reason) && ['unknown', 'conflict', 'incompatible', 'pass'].includes(r.status))
  .map((r) => ({ check: text(r.check), reason: text(r.reason), status: r.status,
    claim_ids: Array.isArray(r.claim_ids) ? r.claim_ids.slice(0, 100).map(text).filter(Boolean) : [] })) : [];

// Map the MCP tools/call result, not its text content or agent interpretation.
function mapReview(unit, configuration, result, sources) {
  const r = result?.structuredContent;
  const fail = () => { throw new Error('PLC equipment result does not match documented unit/configuration'); };
  const env = { machine_expert: 'Machine Expert', haiwell_happy: 'Haiwell Happy' }[unit.program];
  if (result?.isError || !r || !env || !['ld', 'st'].includes(unit.language) ||
      configuration.environment !== env || configuration.language !== unit.language.toUpperCase() ||
      !matchesScope(unit, configuration) || !matchesScope(unit, r) ||
      !['environment', 'language'].every((k) => configuration[k] === r[k]) ||
      !validRevisions(r) || !status(r.status) || !Array.isArray(r.physical_checks) ||
      !Array.isArray(configuration.modules) || !Array.isArray(r.modules) || configuration.modules.length !== r.modules.length) fail();
  const map = (expected, actual, module) => {
    const source = Object.hasOwn(sources || {}, expected?.instance_id) ? text(sources[expected.instance_id]) : '';
    if (!actual || !id(expected?.instance_id) || !text(expected.model) || !source ||
        !status(actual.status) || !Array.isArray(actual.checks) ||
        !['instance_id', 'model', 'hardware_revision', 'firmware', 'slot'].every((k) => expected[k] === actual[k]) ||
        (module && (!Number.isSafeInteger(expected.slot) || expected.slot < 1))) fail();
    return { instance_id: actual.instance_id, model: actual.model, ...(module ? { slot: actual.slot } : {}), source,
      status: actual.status, checks: checks(actual.checks), catalog_match: actual.catalog_match, variant_id: actual.variant_id };
  };
  const row = { unit_id: unit.id, basis: Object.fromEntries(BASIS.map((k) => [k, unit[k] || ''])),
    cabinet_id: r.cabinet_id, line_id: r.line_id, spec_revision: r.spec_revision, catalog_revision: r.catalog_revision,
    claim_bundle_revision: r.claim_bundle_revision ?? null, status: r.status, physical_checks: checks(r.physical_checks),
    controller: map(configuration.controller, r.controller, false),
    modules: configuration.modules.map((m) => map(m, r.modules.find((x) => x?.instance_id === m.instance_id), true)) };
  if (!equipmentFor(unit, [row]).catalog_revision) fail();
  return row;
}

function writeReview(dir, unitId, configuration, result, sources, basis) {
  const data = JSON.parse(fs.readFileSync(path.join(dir, 'pipeline.json'), 'utf8').replace(/^\uFEFF/, ''));
  const units = data.facts?.units?.filter((u) => u?.id === unitId);
  if (data.facts?.scope !== 'plc' || units?.length !== 1 || !BASIS.every((k) => basis?.[k] === (units[0][k] || ''))) throw new Error('Expected one current PLC unit');
  const row = mapReview(units[0], configuration, result, sources);
  const file = path.join(dir, FILE);
  const tmp = `${file}.${require('node:crypto').randomUUID()}.tmp`;
  const snapshot = { version: 2, units: [...readReview(dir).filter((r) => r?.unit_id !== unitId), row] };
  const json = `${JSON.stringify(snapshot, null, 2)}\n`;
  if (Buffer.byteLength(json) > 1024 * 1024) throw new Error('PLC equipment snapshot exceeds display limit');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  try {
    fs.writeFileSync(tmp, json, { flag: 'wx' });
    fs.renameSync(tmp, file);
  } finally { fs.rmSync(tmp, { force: true }); }
  return row;
}

function equipmentFor(unit, reviews) {
  const [cpu, ...modules] = inventory(unit);
  const fallback = { unit_id: unit.id, cabinet_id: '', line_id: '', cabinet: text(unit.cabinet),
    spec_revision: '', catalog_revision: '', claim_bundle_revision: '', controller: cpu, modules };
  const hits = reviews.filter((x) => x?.unit_id === unit.id);
  if (hits.length !== 1) return fallback;
  const raw = hits[0];
  if (!validRevisions(raw)) return fallback;
  // Bind to the current first-pass identity and choices. Legacy fields may be
  // empty. A changed BOM, cabinet, source, environment or language needs review anew.
  if (!BASIS.every((k) =>
    typeof raw.basis?.[k] === 'string' && raw.basis[k] === (unit[k] || ''))) return fallback;
  if (!matchesScope(unit, raw)) return fallback;
  if (!Array.isArray(raw.modules) || raw.modules.length > 128 || text(raw.controller?.model) !== cpu.model) return fallback;
  const symbols = new Set();
  const slots = new Set();
  const revision = raw.catalog_revision;
  const read = (x, mod) => {
    if (!id(x?.instance_id) || symbols.has(x.instance_id) || typeof x.model !== 'string') return null;
    const source = text(x.source);
    const slot = mod && Number.isSafeInteger(x.slot) && x.slot > 0 && source ? x.slot : null;
    if (slot !== null && slots.has(slot)) return null;
    if (slot !== null) slots.add(slot);
    symbols.add(x.instance_id);
    const match = revision && ['exact', 'alias', 'unknown', 'ambiguous'].includes(x.catalog_match) ? x.catalog_match : '';
    return { instance_id: x.instance_id, model: text(x.model), slot, source, catalog_match: match, snapshot_status: revision ? status(x.status) : '',
      checks: revision ? checks(x.checks) : [],
      variant_id: ['exact', 'alias'].includes(match) ? text(x.variant_id) : '' };
  };
  const controller = read(raw.controller, false);
  const reviewed = raw.modules.map((m) => read(m, true));
  if (!controller || reviewed.some((m) => !m)) return fallback;
  // A reviewed sidecar may add modules missing from the summary, but never hide
  // occurrences already named there (including duplicate order codes).
  const remainder = reviewed.map((m) => m.model);
  for (const mod of modules) {
    const idx = remainder.indexOf(mod.model);
    if (idx < 0) return fallback;
    remainder.splice(idx, 1);
  }
  return { ...fallback, cabinet_id: raw.cabinet_id, line_id: raw.line_id, spec_revision: raw.spec_revision,
    catalog_revision: revision, claim_bundle_revision: revision ? text(raw.claim_bundle_revision) : '',
    controller, modules: reviewed, snapshot_status: revision ? status(raw.status) : '',
    physical_checks: revision ? checks(raw.physical_checks) : [] };
}

module.exports = { FILE, readReview, equipmentFor, mapReview, writeReview };

// Local bridge for callers who already ran tools/call. No invocation or discovery here.
if (require.main === module) {
  const bundle = JSON.parse(fs.readFileSync(0, 'utf8'));
  writeReview(process.argv[2], process.argv[3], bundle.configuration, bundle.result, bundle.sources, bundle.basis);
}
