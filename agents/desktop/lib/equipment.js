'use strict';
// PLC-only display adapter. This file is not a catalog client or a hardware approval gate.
const fs = require('node:fs');
const path = require('node:path');

const FILE = '_work/plc-equipment-review.json';
const text = (v) => typeof v === 'string' ? v.trim().slice(0, 500) : '';
const id = (v) => typeof v === 'string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(v);

function readReview(dir) {
  try {
    const file = path.join(dir, FILE);
    if (fs.statSync(file).size > 1024 * 1024) return [];
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    return data?.version === 1 && Array.isArray(data.units) ? data.units : [];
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

function equipmentFor(unit, reviews) {
  const [cpu, ...modules] = inventory(unit);
  const fallback = { unit_id: unit.id, cabinet_id: '', line_id: '', cabinet: text(unit.cabinet),
    catalog_revision: '', claim_bundle_revision: '', controller: cpu, modules };
  const hits = reviews.filter((x) => x?.unit_id === unit.id);
  if (hits.length !== 1) return fallback;
  const raw = hits[0];
  // Bind to the current first-pass identity and choices. Legacy fields may be
  // empty. A changed BOM, cabinet, source, environment or language needs review anew.
  if (!['controller', 'cabinet', 'src', 'program', 'language'].every((k) =>
    typeof raw.basis?.[k] === 'string' && raw.basis[k] === (unit[k] || ''))) return fallback;
  if ((raw.cabinet_id !== '' && !id(raw.cabinet_id)) || (raw.line_id !== '' && !id(raw.line_id))) return fallback;
  if (!Array.isArray(raw.modules) || raw.modules.length > 128 || text(raw.controller?.model) !== cpu.model) return fallback;
  const symbols = new Set();
  const slots = new Set();
  const revision = text(raw.catalog_revision);
  const read = (x, mod) => {
    if (!id(x?.instance_id) || symbols.has(x.instance_id) || typeof x.model !== 'string') return null;
    const source = text(x.source);
    const slot = mod && Number.isSafeInteger(x.slot) && x.slot > 0 && source ? x.slot : null;
    if (slot !== null && slots.has(slot)) return null;
    if (slot !== null) slots.add(slot);
    symbols.add(x.instance_id);
    const match = revision && ['exact', 'alias', 'unknown', 'ambiguous'].includes(x.catalog_match) ? x.catalog_match : '';
    return { instance_id: x.instance_id, model: text(x.model), slot, source, catalog_match: match,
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
  return { ...fallback, cabinet_id: raw.cabinet_id, line_id: raw.line_id,
    catalog_revision: revision, claim_bundle_revision: revision ? text(raw.claim_bundle_revision) : '',
    controller, modules: reviewed };
}

module.exports = { FILE, readReview, equipmentFor };
