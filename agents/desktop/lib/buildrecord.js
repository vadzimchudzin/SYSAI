'use strict';
// The record of a clean build: a file next to the project file of a cabinet, one per cabinet.
//
//   plc/Elevator-PLC1.project.build.json
//   {"file": "Elevator-PLC1.project", "sha256": "9c1e…", "at": "2026-12-08T14:20:11+03:00", "source": "engineer",
//    "verdict": "clean", "errors": 0, "warnings": null}
//
// The stage «Компиляция» of a cabinet is done only while such a record stands for the bytes of its project file as
// they lie now. The tool machine-expert writes it after a build it saw end clean (source `me_build`); the window
// writes it here when the engineer presses «Скомпилировалось» (source `engineer`) — before the request goes to the
// agent, so the stage is closed by the record and never by the agent's word. The window did not see the messages of
// the compiler: `errors: 0` is the word of the engineer, `warnings` is not known.
//
// The format, the rule the file of a cabinet is found by and the reasons are the same as in plc-kit (plcrecord.py):
// every tool of the hub is a folder of its own on the engineer's computer, so the rule is repeated, and
// tests/test_plc_build_evidence.py compares the two.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const apps = require('./apps');

const SUFFIX = '.build.json';
// who wrote the record, as the window shows it next to «готово»
const SOURCES = { me_build: 'проверил инструмент', engineer: 'подтвердил инженер' };
const TITLES = { me: 'Machine Expert', hawell: 'Haiwell Happy' };
const EXAMPLES = { me: (id) => `plc/<имя>-${id}.project`, hawell: (id) => `hawell/${id}/<имя>.gpc` };
// why a build without a fresh record is not a confirmed one, as it is said next to the stage
const SHORT = {
  no_file: 'нет файла проекта',
  missing: 'нет записи о чистой сборке',
  broken: 'запись о сборке не читается',
  not_clean: 'сборка не была чистой',
  other: 'запись о сборке — другого файла',
  stale: 'файл проекта изменён после компиляции',
};

class RecordError extends Error {}

function sha256Of(file) {
  return crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
}

const exts = (id) => apps.format(id).exts.join(' или ');
const projectTarget = (dir, file, id) => {
  try {
    const root = fs.realpathSync(dir);
    const target = fs.realpathSync(file);
    const rel = path.relative(root, target);
    const allowed = (id ? [id] : ['me', 'hawell']).flatMap((x) => apps.format(x).exts);
    const valid = (p) => allowed.some((ext) => p.toLowerCase().endsWith(ext));
    return rel && !path.isAbsolute(rel) && rel !== '..' && !rel.startsWith(`..${path.sep}`)
      && valid(file) && valid(target) && fs.statSync(target).isFile() ? rel : '';
  } catch {
    return '';
  }
};

// The project files of controllers in the folder of the project: [{id: 'me' | 'hawell', rel: 'plc/Line-PLC1.project'}]
function files(dir) {
  const unique = new Map();
  for (const f of apps.unitFiles(dir)) {
    const target = projectTarget(dir, f.file, f.id);
    if (target) unique.set(target, { id: f.id, rel: target.split(path.sep).join('/') });
  }
  return [...unique.values()]
    .sort((a, b) => (a.rel < b.rel ? -1 : a.rel > b.rel ? 1 : 0));
}

// The project file of the cabinet `unit` (of the project when it has one controller), relative to the project.
// Several cabinets: among the files of the cabinet's program — the one with the id of the cabinet as a word of its own
// in the path. One cabinet: the file the fact `project_file` names, and without the fact the only file of the format.
// No file or several fitting — RecordError with the list.
function unitFile(dir, facts, unit = '') {
  const f = facts && typeof facts === 'object' ? facts : {};
  const units = (Array.isArray(f.units) ? f.units : []).filter((u) => u && typeof u === 'object');
  const ids = units.map((u) => String(u.id || '').toLowerCase());
  if (units.length > 1 && ids.some((id) => !id)) throw new RecordError('не указан идентификатор шкафа');
  if (new Set(ids).size !== ids.length) throw new RecordError('идентификаторы шкафов повторяются');
  if (units.length > 1) {
    const u = units.find((x) => String(x.id || '').toLowerCase() === String(unit).toLowerCase());
    if (!u) throw new RecordError(`в проекте нет шкафа «${unit}»: шкафы — ${units.map((x) => String(x.id)).join(', ')}`);
    const uid = String(u.id);
    const id = apps.formatOfUnit(u);
    if (!id) {
      throw new RecordError(`у шкафа ${uid} не определена среда программы (контроллер «${u.controller || 'не назван'}»): `
        + 'файл его проекта искать не по чему');
    }
    const token = new RegExp(`(^|[^A-Za-z0-9])${uid.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![A-Za-z0-9])`, 'i');
    const found = files(dir).filter((x) => x.id === id && token.test(x.rel)).map((x) => x.rel);
    if (!found.length) {
      throw new RecordError(`в папке проекта нет файла проекта шкафа ${uid}: это файл ${exts(id)} (${TITLES[id]}), в пути `
        + `которого стоит «${uid}» — например ${EXAMPLES[id](uid)}`);
    }
    if (found.length > 1) throw new RecordError(`файлов проекта шкафа ${uid} несколько: ${found.join(', ')} — у шкафа один файл проекта`);
    return found[0];
  }
  if (unit && String(units[0]?.id || '').toLowerCase() !== String(unit).toLowerCase()) {
    throw new RecordError(`в проекте нет шкафа «${unit}»`);
  }
  const id = apps.formatOfUnit(units[0] || { controller: f.controller });
  const named = String(f.project_file || '').trim();
  if (named) {
    const full = path.resolve(dir, named);
    if (!fs.existsSync(full)) throw new RecordError(`факт project_file называет «${named}», а такого файла нет`);
    const target = projectTarget(dir, full, id);
    if (!target) throw new RecordError(`project_file не соответствует папке или формату проекта контроллера: ${named}`);
    const uid = String((units[0] || {}).id || '').toLowerCase();
    const ids = target.match(/(?<![A-Za-z0-9])PLC[0-9]+(?![A-Za-z0-9])/gi) || [];
    if (uid && ids.some((other) => other.toLowerCase() !== uid)) {
      throw new RecordError(`project_file указывает на другой шкаф, а не ${uid}: ${named}`);
    }
    return target.split(path.sep).join('/');
  }
  const found = files(dir).filter((x) => !id || x.id === id).map((x) => x.rel);
  if (!found.length) throw new RecordError(`в папке проекта нет файла проекта контроллера (${id ? exts(id) : '.project или .gpc'})`);
  if (found.length > 1) {
    throw new RecordError(`файлов проекта контроллера несколько: ${found.join(', ')} — назовите нужный фактом project_file`);
  }
  return found[0];
}

// What the record next to the project file says about the file as it lies now:
// {state: 'fresh' | 'missing' | 'broken' | 'not_clean' | 'other' | 'stale', record}. fresh — the record is of a clean
// build of exactly these bytes.
function check(file) {
  let rec;
  try {
    rec = JSON.parse(fs.readFileSync(file + SUFFIX, 'utf8').replace(/^\uFEFF/, ''));
  } catch (err) {
    return { state: err && err.code === 'ENOENT' ? 'missing' : 'broken', record: null };
  }
  if (!rec || typeof rec !== 'object' || Array.isArray(rec) || typeof rec.sha256 !== 'string' || !/^[0-9a-f]{64}$/i.test(rec.sha256.trim())
    || typeof rec.source !== 'string' || !Object.prototype.hasOwnProperty.call(SOURCES, rec.source)) {
    return { state: 'broken', record: null };
  }
  if (rec.verdict !== 'clean') return { state: 'not_clean', record: rec };
  if (String(rec.file || '').toLowerCase() !== path.basename(file).toLowerCase()) return { state: 'other', record: rec };
  let now;
  try {
    now = sha256Of(file);
  } catch {
    return { state: 'stale', record: rec };
  }
  return { state: now === rec.sha256.trim().toLowerCase() ? 'fresh' : 'stale', record: rec };
}

// Is the compilation of the cabinet confirmed: {unit, file, state, fresh, reason, short} and, for a fresh record, who
// wrote it and when (source, source_title, at). state `no_file` — the file of the cabinet is not found.
function evidence(dir, facts, unit = '') {
  const out = { unit, file: '', state: 'no_file', fresh: false, reason: '', short: SHORT.no_file };
  let rel;
  try {
    rel = unitFile(dir, facts, unit);
  } catch (err) {
    if (!(err instanceof RecordError)) throw err;
    out.reason = err.message;
    return out;
  }
  out.file = rel;
  const got = check(path.isAbsolute(rel) ? rel : path.join(dir, rel));
  out.state = got.state;
  if (got.state === 'fresh') {
    return { ...out, fresh: true, short: '', source: got.record.source, source_title: SOURCES[got.record.source],
      at: String(got.record.at || '') };
  }
  return { ...out, short: SHORT[got.state], reason: `${rel}: ${SHORT[got.state]}` };
}

// 2026-12-08T14:20:11+03:00 — the time of this computer with its offset, as machine-expert writes it
function stamp(d) {
  const p = (n) => String(Math.trunc(Math.abs(n))).padStart(2, '0');
  const off = -d.getTimezoneOffset();
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
    + `${off < 0 ? '-' : '+'}${p(off / 60)}:${p(off % 60)}`;
}

// «Скомпилировалось»: the engineer says the program of the cabinet compiled without errors. The record is written for
// the file of the cabinet as it lies now. -> the record with `path` (the record) and `project` (the file), relative to
// the project. RecordError when the file of the cabinet is not found; an error of the disk goes up as it is.
function confirm(dir, facts, unit = '', now = new Date(), expected = null) {
  const rel = unitFile(dir, facts, unit);
  const full = path.isAbsolute(rel) ? rel : path.join(dir, rel);
  const sha256 = sha256Of(full);
  if (expected && (rel !== expected.file || sha256 !== expected.artifact_hash)) {
    throw new RecordError('Файл или конфигурация шкафа изменились. Обновите проект.');
  }
  const record = { file: path.basename(full), sha256, at: stamp(now), source: 'engineer',
    verdict: 'clean', errors: 0, warnings: null };
  const tmp = `${full}${SUFFIX}.${process.pid}.tmp`;
  try {
    fs.writeFileSync(tmp, `${JSON.stringify(record, null, 2)}\n`, 'utf8');
    fs.renameSync(tmp, full + SUFFIX);               // a reader sees the old record or the new one, never a half
  } catch (err) {
    fs.rmSync(tmp, { force: true });
    throw err;
  }
  return { ...record, project: rel, path: rel + SUFFIX };
}

module.exports = { SUFFIX, SOURCES, SHORT, RecordError, sha256Of, files, unitFile, check, evidence, stamp, confirm };
