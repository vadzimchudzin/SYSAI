'use strict';
// Второй вариант подключения к 1С: без сервера, 1С установлена на этом же компьютере. Окно находит платформу и список
// баз, кладёт подтверждённую накладную в файл и запускает 1С с внешней обработкой SYSAI (integrations/1c).
// Пароль 1С окно не спрашивает и не хранит: его вводит человек в самой 1С. Интерфейс передаёт только название базы и
// номер накладной — пути и содержимое файла берёт главный процесс.
const fs = require('node:fs');
const fsp = require('node:fs/promises');
const path = require('node:path');
const childProcess = require('node:child_process');

const KEEP_MS = 24 * 60 * 60 * 1000; // файл накладной с деньгами и реквизитами не копится на диске

const readText = (file) => { try { return fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''); } catch { return ''; } };

// Самая новая платформа 1cv8.exe из обеих папок Program Files.
function findPlatform(env) {
  const found = [];
  for (const root of [env.ProgramFiles, env['ProgramFiles(x86)']].filter(Boolean)) {
    let versions = [];
    try { versions = fs.readdirSync(path.join(root, '1cv8')); } catch { continue; }
    for (const version of versions.filter(v => /^\d+(\.\d+){3}$/.test(v))) {
      const exe = path.join(root, '1cv8', version, 'bin', '1cv8.exe');
      if (fs.existsSync(exe)) found.push({ version, exe });
    }
  }
  return found.sort((a, b) => b.version.localeCompare(a.version, 'en', { numeric: true }))[0] || null;
}

// %APPDATA%\1C\1CEStart\ibases.v8i: [Название] и строка Connect=. Папки списка (без Connect) пропускаются,
// базы на веб-сервере (ws=) этим вариантом не открываются.
function parseBases(text) {
  const bases = [];
  let name = '';
  for (const line of String(text).split(/\r?\n/)) {
    const section = /^\[(.+)\]\s*$/.exec(line);
    if (section) { name = section[1]; continue; }
    if (!name || !/^Connect=/i.test(line)) continue;
    const value = (key) => new RegExp(`(?:=|;)\\s*${key}="((?:[^"]|"")*)"`, 'i').exec(line)?.[1].replace(/""/g, '"');
    const file = value('File'), server = value('Srvr'), ref = value('Ref');
    if (file) bases.push({ name, kind: 'file', args: ['/F', file] });
    else if (server && ref) bases.push({ name, kind: 'server', args: ['/S', `${server}\\${ref}`] });
    name = '';
  }
  return bases;
}

function createLocalOneC({ platform = process.platform, env = process.env, settingsFile, outDir, exportInvoice,
  pickProcessing, spawn = childProcess.spawn, now = Date.now }) {
  const load = () => { try { return JSON.parse(readText(settingsFile)) || {}; } catch { return {}; } };
  const store = (patch) => {
    fs.mkdirSync(path.dirname(settingsFile), { recursive: true });
    fs.writeFileSync(settingsFile, JSON.stringify({ ...load(), ...patch }, null, 2));
  };
  const listBases = () => env.APPDATA ? parseBases(readText(path.join(env.APPDATA, '1C', '1CEStart', 'ibases.v8i'))) : [];
  const processingFile = () => {
    const file = load().processing;
    return typeof file === 'string' && /\.epf$/i.test(file) && fs.existsSync(file) ? file : '';
  };

  function state() {
    const supported = platform === 'win32';
    const bases = supported ? listBases().map(({ name, kind }) => ({ name, kind })) : [];
    const chosen = load().base;
    const processing = supported ? processingFile() : '';
    return { supported, version: (supported && findPlatform(env)?.version) || '', bases,
      base: bases.some(b => b.name === chosen) ? chosen : '', processing: processing ? path.basename(processing) : '' };
  }

  function setBase(name) {
    if (!listBases().some(b => b.name === name)) throw new Error('Такой базы нет в списке 1С на этом компьютере.');
    store({ base: name });
    return state();
  }

  async function chooseProcessing() {
    const file = await pickProcessing();
    if (file) {
      if (!/\.epf$/i.test(file)) throw new Error('Нужен файл внешней обработки .epf.');
      store({ processing: file });
    }
    return state();
  }

  async function removeOld() {
    for (const name of await fsp.readdir(outDir).catch(() => [])) {
      const file = path.join(outDir, name);
      const stat = await fsp.stat(file).catch(() => null);
      if (stat && now() - stat.mtimeMs > KEEP_MS) await fsp.rm(file, { force: true }).catch(() => {});
    }
  }

  async function open(id, revision, scope) {
    if (platform !== 'win32') throw new Error('Открыть 1С можно только на Windows.');
    if (typeof id !== 'string' || !/^[0-9a-f]{32}$/.test(id) || !Number.isSafeInteger(revision) || revision < 1) {
      throw new Error('Неверная накладная.');
    }
    const found = findPlatform(env);
    if (!found) throw new Error('1С:Предприятие 8 на этом компьютере не найдено.');
    const base = listBases().find(b => b.name === load().base);
    if (!base) throw new Error('Выберите базу 1С.');
    const processing = processingFile();
    if (!processing) throw new Error('Укажите файл обработки SYSAI (.epf).');
    const exported = await exportInvoice(id, revision, 'exchange1c', scope);
    if (typeof exported?.content !== 'string' || !exported.content) throw new Error('Сервис не отдал пакет накладной для 1С.');
    await fsp.mkdir(outDir, { recursive: true });
    await removeOld();
    const file = path.join(outDir, `invoice-${id}-r${revision}.json`);
    await fsp.writeFile(file, exported.content, { encoding: 'utf8', mode: 0o600 });
    const args = ['ENTERPRISE', ...base.args, '/Execute', processing, '/C', file];
    await new Promise((resolve, reject) => {
      const child = spawn(found.exe, args, { detached: true, stdio: 'ignore' });
      child.once('error', () => reject(new Error('Не удалось запустить 1С.')));
      child.once('spawn', () => { child.unref(); resolve(); });
    });
    return { base: base.name };
  }

  return { state, setBase, chooseProcessing, open };
}

module.exports = { createLocalOneC, findPlatform, parseBases };
