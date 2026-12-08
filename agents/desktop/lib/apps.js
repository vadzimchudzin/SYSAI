// «Открыть в программе»: кнопка формата открывает среду вендора на этом компьютере и сразу кладёт в неё наш
// результат. Файл проекта (ONI, EasyBuilder, Machine Expert, Haiwell Happy) открывается как файл — среда сама его
// подхватит. Для Haiwell это hawell/<проект>.gpc, который пишет hawell_export (формат разобран, Happy его открывает).
// Режим 'paste' (среда + буфер обмена + SendKeys) остался для форматов без файла проекта.
const path = require('node:path');

const FORMATS = {
  oni: {
    id: 'oni', title: 'ONI Visual Studio', kind: 'hmi', open: 'file',
    exts: ['.wcfg'],
    exe: ['ONI Visual Studio.exe', 'ONIVisualStudio.exe', 'Design.exe'],
    dirs: [['ONI Visual Studio'], ['Flexem', 'ONI Visual Studio']],
  },
  easybuilder: {
    id: 'easybuilder', title: 'EasyBuilder Pro', kind: 'hmi', open: 'file',
    exts: ['.cmtp', '.emtp', '.emt'],
    exe: ['EasyBuilderPro.exe'],
    dirs: [['EBpro'], ['Weintek', 'EasyBuilder Pro']],
  },
  me: {
    id: 'me', title: 'EcoStruxure Machine Expert', kind: 'plc', open: 'file',
    exts: ['.project'],
    exe: ['MachineExpert.exe'],
    dirs: [['Schneider Electric', 'EcoStruxure Machine Expert']],
  },
  hawell: {
    id: 'hawell', title: 'Haiwell Happy', kind: 'plc', open: 'file',
    exts: ['.gpc'],
    exe: ['HaiwellHappy.exe'],
    dirs: [['Haiwell', 'HaiwellHappy'], ['Haiwell']],
  },
};

// Кто кого обслуживает: чтобы и окно, и подсказка агенту называли одну и ту же программу для того же железа.
const VENDORS = {
  me: { vendor: 'Schneider Electric', serves: 'контроллеры M2xx/M5xx (TM241, TM251, TM262…)' },
  hawell: { vendor: 'Haiwell', serves: 'контроллеры Haiwell — проект .gpc, программа LD' },
  easybuilder: { vendor: 'Weintek', serves: 'панели cMT/eMT — экраны и мнемосхемы' },
  oni: { vendor: 'ONI (Flexem)', serves: 'панели ONI/Flexem — экраны и мнемосхемы' },
};

// Языки программы ПЛК: какие понимает среда (`languages`) и какие наш генератор умеет писать (`writes`) — то же, что
// plc_formats в plc-kit. Machine Expert умеет LD и ST, но генератор пишет только ST; Haiwell — только LD, проект .gpc пишет
// hawell_export.
const LANGUAGES = {
  me: { languages: ['st', 'ld'], writes: ['st'], note: 'LD для Machine Expert пока не генерируется — программа идёт на ST' },
  hawell: { languages: ['ld'], writes: ['ld'], note: 'проект .gpc с программой LD — открывается в Haiwell Happy' },
};
// Что значит связь — одной строкой для дерева решений (решает её plc_link по моделям, а не окно).
const LINK_WHY = {
  opcua: 'оба умеют OPC UA: переменные по именам, адреса %M не нужны',
  modbus_tcp: 'Modbus TCP по Ethernet: адреса %M в программе и на экранах',
  modbus_rtu: 'Modbus RTU по последовательной линии: адреса %M',
};

const IDS = Object.keys(FORMATS);
// `_package` — копия проекта для заказчика (plc_package): файл шкафа и запись о его сборке лежат не там
// (то же правило у plc-kit: plcrecord.SKIP_DIRS, сверяет tests/test_plc_build_evidence.py).
const SKIP = new Set(['_work', 'materials', '.sysai', '.git', 'node_modules', '_package']);

function format(id) {
  const f = FORMATS[id];
  if (!f) throw new Error(`нет такого формата: ${id}`);
  return f;
}

// Обычные места установки + имя программы. Порядок важен: сначала «своя» папка вендора, потом общая.
function candidates(id, env = process.env, join = path.join) {
  const f = format(id);
  const roots = [];
  for (const key of ['ProgramFiles(x86)', 'ProgramFiles']) if (env[key]) roots.push(env[key]);
  roots.push('C:\\Program Files (x86)', 'C:\\Program Files');
  const out = [];
  for (const dir of f.dirs) {
    for (const root of roots) for (const name of f.exe) out.push(join(root, ...dir, name));
  }
  if (id === 'easybuilder') for (const name of f.exe) out.push(`C:\\EBpro\\${name}`);
  return [...new Set(out)];
}

// Что в проекте можно открыть: по одному файлу на формат.
function detect(dir, { readdir = require('node:fs').readdirSync, stat = require('node:fs').statSync } = {}) {
  const found = {};
  const walk = (base, depth) => {
    let names;
    try {
      names = readdir(base, { withFileTypes: true });
    } catch {
      return;
    }
    for (const ent of names.slice(0, 4000)) {
      const full = path.join(base, ent.name);
      if (ent.isDirectory()) {
        if (depth > 0 && !SKIP.has(ent.name.toLowerCase())) walk(full, depth - 1);
        continue;
      }
      const low = ent.name.toLowerCase();
      for (const id of IDS) {
        if (found[id]) continue;
        const f = FORMATS[id];
        if (f.names ? f.names.includes(low) : f.exts.some((e) => low.endsWith(e))) {
          found[id] = f.open === 'paste' ? full : projectRoot(id, full, stat);
        }
      }
    }
  };
  walk(dir, 3);                                    // hmi/HMI/Frame/*.wcfg — три уровня ниже корня проекта
  return IDS.filter((id) => found[id]).map((id) => ({
    id, title: FORMATS[id].title, kind: FORMATS[id].kind, open: FORMATS[id].open, file: found[id],
    vendor: VENDORS[id].vendor, serves: VENDORS[id].serves,
  }));
}

// Шкафов на объекте два и больше (facts.units): у каждого свой файл проекта — `plc/<имя>-PLC1.project` у Machine
// Expert, `hawell/PLC2/<имя>.gpc` у Haiwell (hawell_export с unit). Файл шкафа — тот, в пути которого стоит его id отдельным словом
// (PLC1 не находит PLC10) и чей формат — среда этого шкафа. Один файл двум шкафам не достаётся. -> [{unit, title,
// name, controller, id, program, file, ready}] в порядке units.
const PROGRAM_FORMAT = { machine_expert: 'me', haiwell_happy: 'hawell' };
function formatOfUnit(u) {
  const byProgram = PROGRAM_FORMAT[String((u && u.program) || '')];
  if (byProgram) return byProgram;
  const c = String((u && u.controller) || '');
  if (/haiwell|hawell|^(T|C|H|AT)\d{2}S/i.test(c)) return 'hawell';
  if (/schneider|tm2|tm5|m2\d\d|m5\d\d|machine expert/i.test(c)) return 'me';
  return '';
}

function unitFiles(dir, { readdir = require('node:fs').readdirSync } = {}) {
  const out = [];
  const walk = (base, depth) => {
    let names;
    try {
      names = readdir(base, { withFileTypes: true });
    } catch {
      return;
    }
    for (const ent of names.slice(0, 4000)) {
      const full = path.join(base, ent.name);
      if (ent.isDirectory()) {
        if (depth > 0 && !SKIP.has(ent.name.toLowerCase())) walk(full, depth - 1);
        continue;
      }
      const low = ent.name.toLowerCase();
      for (const id of ['me', 'hawell']) if (FORMATS[id].exts.some((e) => low.endsWith(e))) out.push({ id, file: full });
    }
  };
  walk(dir, 3);
  return out;
}

function unitsEnvironment(units, files, root = '') {
  const list = Array.isArray(units) ? units.filter((u) => u && u.id) : [];
  if (list.length < 2) return [];
  const taken = new Set();
  return list.map((u) => {
    const id = formatOfUnit(u);
    const token = new RegExp(`(^|[^A-Za-z0-9])${String(u.id).replace(/[^A-Za-z0-9_]/g, '')}(?![0-9])`, 'i');
    const rel = (f) => (root && f.startsWith(root) ? f.slice(root.length) : f);
    const hit = (files || []).find((f) => f.id === id && !taken.has(f.file) && token.test(rel(f.file)));
    if (hit) taken.add(hit.file);
    return {
      unit: String(u.id), title: String(u.title_short || u.id), name: String(u.title || ''),
      controller: String(u.controller || ''), id, program: id ? FORMATS[id].title : '',
      file: hit ? hit.file : '', ready: Boolean(hit && id),
    };
  });
}

// ONI открывает проект целиком, а .wcfg лежит в HMI/Frame/… — отдаём папку, в которой есть HMI.
function projectRoot(id, file, stat = require('node:fs').statSync) {
  if (id !== 'oni') return file;
  const parts = file.split(path.sep);
  const at = parts.lastIndexOf('HMI');
  if (at > 0) return parts.slice(0, at).join(path.sep);
  try {
    if (stat(file).isDirectory()) return file;
  } catch { /* файла уже нет — пусть откроет среда и скажет сама */ }
  return file;
}

// Сценарий вставки для Haiwell: окно среды на передний план, F7 (окно STL), вставка, проверка.
// SendKeys ненадёжен по своей природе — окно должно быть поверх and не перехватывать фокус, поэтому по умолчанию
// выключен (config autoPaste), а человеку показываем те же три клавиши подсказкой.
function pasteScript(exe, { wait = 6, keys = '{F7}', paste = '^v', check = '{F9}' } = {}) {
  const q = (s) => `'${String(s).replace(/'/g, "''")}'`;
  // имя процесса берём из самого пути: path.basename здесь не годится — на не-Windows он не считает «\» разделителем
  const proc = String(exe).split(/[\\/]/).pop().replace(/\.exe$/i, '');
  return [
    '$ErrorActionPreference = "Stop"',
    'Add-Type -AssemblyName System.Windows.Forms',
    `Start-Process -FilePath ${q(exe)}`,
    `Start-Sleep -Seconds ${Number(wait) || 6}`,
    `$p = Get-Process -Name ${q(proc)} -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1`,
    'if (-not $p) { Write-Output "нет окна Haiwell Happy"; exit 1 }',
    '[System.Windows.Forms.SendKeys]::SendWait(' + q(keys) + ')',
    'Start-Sleep -Milliseconds 700',
    '[System.Windows.Forms.SendKeys]::SendWait(' + q(paste) + ')',
    'Start-Sleep -Milliseconds 700',
    '[System.Windows.Forms.SendKeys]::SendWait(' + q(check) + ')',
    'Write-Output "ok"',
  ].join('\r\n');
}

// Что именно произойдёт по нажатию кнопки — без побочных действий, чтобы это можно было проверить тестом.
function plan(id, file) {
  const f = format(id);
  if (!file) throw new Error(`в проекте нет файла для ${f.title}`);
  return { id, kind: f.open, exe: f.exe[0], file, keys: f.open === 'paste' ? ['F7', 'Ctrl+V', 'F9'] : [] };
}

// «Где и что будет»: the controller program and the panel program of a project — from the files in it (openers) and
// from what the agent wrote down (pipeline.json facts). The window shows it before any work starts, so a person sees
// which program will open and which panel will come alive, instead of finding out by the first click.
// Какая программа отвечает этому железу: панель cMT/eMT — EasyBuilder, панель ONI/Flexem — ONI, контроллер
// Haiwell — Happy, остальные ПЛК Schneider — Machine Expert. Если марка неизвестна, берём первую найденную в проекте.
function pickFor(openers, kind, fact) {
  const list = (openers || []).filter((o) => o.kind === kind);
  const f = String(fact || '');
  const want = kind === 'hmi'
    ? [[/weintek|c?mt\d|e?mt\d|weinview/i, 'easybuilder'], [/oni|flexem/i, 'oni']]
    : [[/haiwell|hawell|s\d\d\d/i, 'hawell'], [/schneider|tm2|tm5|m2\d\d|m5\d\d|machine expert/i, 'me']];
  for (const [re, id] of want) {
    if (!re.test(f)) continue;
    const hit = list.find((o) => o.id === id);
    if (hit) return hit;
  }
  return list[0] || null;
}

function environment(facts = {}, openers = []) {
  const side = (kind, what, fact) => {
    const open = pickFor(openers, kind, fact);
    return {
      what,
      id: open ? open.id : '',
      fact: String(fact || ''), // что решил инженер/агент: контроллер или панель
      program: open ? open.title : '',
      vendor: open ? VENDORS[open.id].vendor : '',
      serves: open ? VENDORS[open.id].serves : '',
      file: open ? open.file : '',
      ready: Boolean(open),
    };
  };
  const plc = side('plc', 'ПЛК', facts.controller);
  const lang = LANGUAGES[plc.id];
  if (lang) Object.assign(plc, { languages: lang.languages, writes: lang.writes, languageNote: lang.note });
  const link = String(facts.link || '');
  return {
    plc,
    hmi: side('hmi', 'Экраны', facts.panel),
    resolution: String(facts.resolution || ''),
    link,
    linkWhy: LINK_WHY[link] || '',
  };
}

// «Скомпилировали в самой программе»: что программа пишет рядом с проектом после удачной компиляции. Machine Expert
// (CODESYS) — `<проект>.<приложение>.compileinfo` после сборки приложения; EasyBuilder Pro — `<проект>.cxob` / `.exob`
// (результат «Компилировать»). Файл новее момента, когда окно открыло проект в программе, — компиляция прошла. С
// ошибками программа этих файлов не обновляет — тогда инженер жмёт «Есть ошибки». Haiwell Happy и ONI Visual Studio
// такого следа не оставляют (или он не известен) — у них только кнопки. Проверено по описанию CODESYS и EasyBuilder,
// на живом Machine Expert — нет (B2).
const COMPILED = { me: ['.compileinfo'], easybuilder: ['.cxob', '.exob'] };

// -> {file, mtime} | null: самый свежий след компиляции формата id в папке dir, новее since (мс).
// project — файл проекта, открытый в программе: след должен быть его (`Line.project` -> `Line.*.compileinfo`,
// `Line.cxob`), а не соседнего проекта в той же папке. list(dir) -> [{name, mtime}] — подставляется в тестах.
function compiledSince(id, dir, since, list, project) {
  const exts = COMPILED[id];
  if (!exts || !dir) return null;
  const entries = (list || listDir)(dir);
  const base = project ? path.basename(project).replace(/\.[^.]+$/, '').toLowerCase() : '';
  let best = null;
  for (const e of entries) {
    const low = e.name.toLowerCase();
    if (!exts.some((x) => low.endsWith(x))) continue;
    // EasyBuilder: ровно `<проект>.cxob`; Machine Expert: `<проект>.<приложение>.compileinfo` — одно имя приложения
    // без точек, иначе `Line.Backup.Application.compileinfo` (проект Line.Backup) засчитался бы проекту Line
    if (base && !exts.some((x) => low === base + x
      || (id === 'me' && low.startsWith(base + '.') && low.endsWith(x) && !low.slice(base.length + 1, -x.length).includes('.')))) continue;
    if (e.mtime > since && (!best || e.mtime > best.mtime)) best = { file: path.join(dir, e.name), mtime: e.mtime };
  }
  return best;
}

function listDir(dir) {
  const fs = require('node:fs');
  try {
    return fs.readdirSync(dir, { withFileTypes: true }).filter((d) => d.isFile())
      .map((d) => ({ name: d.name, mtime: fs.statSync(path.join(dir, d.name)).mtimeMs }));
  } catch {
    return [];
  }
}

module.exports = { FORMATS, IDS, VENDORS, LANGUAGES, COMPILED, format, candidates, detect, projectRoot, pasteScript, plan, environment, pickFor, compiledSince,
  unitFiles, unitsEnvironment, formatOfUnit };
