'use strict';
// What the page may ask of the main process — nothing more: the page has no Node, no require, no file:// writes.
// Every call answers {ok, value} or {ok: false, error}; here an error becomes an exception with Russian text.
const { contextBridge, ipcRenderer, webUtils } = require('electron');

async function call(channel, ...args) {
  const res = await ipcRenderer.invoke(channel, ...args);
  if (!res || !res.ok) throw new Error((res && res.error) || 'нет ответа');
  return res.value;
}

function on(channel) {
  return (fn) => {
    const listener = (_event, payload) => fn(payload);
    ipcRenderer.on(channel, listener);
    return () => ipcRenderer.removeListener(channel, listener);
  };
}

contextBridge.exposeInMainWorld('sysai', {
  info: () => call('app:info'),
  employeePhoto: (version) => call('app:employeePhoto', version),
  workspace: () => call('app:workspace'),
  supply: {
    permissions: () => call('supply:permissions'),
    setPermissions: (on) => call('supply:setPermissions', on),
    status: async () => {
      try { return await call('supply:status'); }
      catch (err) {
        // Older/unwired main processes leave supply mode available in its empty state.
        if (/no handler registered/i.test(err.message)) return { configured: false };
        throw err;
      }
    },
    readiness: () => call('supply:readiness'),
    batchList: (scope, ...after) => call('supply:batchList', scope, ...after),
    batchGet: (id, scope) => call('supply:batchGet', id, scope),
    batchUpload: (files, scope, uploadKey) => call('supply:batchUpload', files, scope, uploadKey),
    batchUploadPaths: (paths, scope, uploadKey) => call('supply:batchUploadPaths', paths, scope, uploadKey),
    batchRecognize: (id, external, scope) => call('supply:batchRecognize', id, external, scope),
    batchConfirm: (id, groups, scope) => call('supply:batchConfirm', id, groups, scope),
    batchOriginal: (id, index, scope) => call('supply:batchOriginal', id, index, scope),
    list: (...scope) => call('supply:list', ...scope),
    card: (id) => call('supply:card', id),
    original: (id, page) => page === undefined ? call('supply:original', id) : call('supply:original', id, page),
    upload: (mime, bytes, ...scope) => call('supply:upload', mime, bytes, ...scope),
    uploadMany: (files, ...scope) => call('supply:uploadMany', files, ...scope),
    recognize: (id, external, ...scope) => call('supply:recognize', id, external, ...scope),
    catalog: (query) => call('supply:catalog', query),
    importCatalog: () => call('supply:importCatalog'),
    save: (id, revision, draft) => call('supply:save', id, revision, draft),
    validate: (id) => call('supply:validate', id),
    approve: (id, revision, confirmed) => call('supply:approve', id, revision, confirmed),
    export: (id, revision, format, scope) => call('supply:export', id, revision, format, scope),
    exportBatch: (ids, format, scope) => call('supply:exportBatch', ids, format, scope),
    sendOneC: (id, revision, scope) => call('supply:sendOneC', id, revision, scope),
    syncCatalogOneC: () => call('supply:syncCatalogOneC'),
  },

  // 1С на этом компьютере, без сервера
  onecLocal: {
    state: () => call('onecLocal:state'),
    setBase: (name) => call('onecLocal:setBase', name),
    chooseProcessing: () => call('onecLocal:chooseProcessing'),
    open: (id, revision, scope) => call('onecLocal:open', id, revision, scope),
  },

  // поиск тендеров (icetrade.by, goszakupki.by) — сеть только из главного процесса
  tenders: {
    keywords: () => call('tenders:keywords'),
    setKeywords: (text) => call('tenders:setKeywords', text),
    sources: () => call('tenders:sources'),
    setSources: (list) => call('tenders:setSources', list),
    last: () => call('tenders:last'),
    exportExcel: (items, info) => call('tenders:export', items, info),
    search: (opts) => call('tenders:search', opts),
    onProgress: on('tenders:progress'),
  },

  ready: () => ipcRenderer.send('ui:ready'),
  // пока агент работает, ПК не засыпает; проснулся — окно продолжает оборванный сном разговор
  busy: (on) => call('app:busy', Boolean(on)),
  onWake: on('app:wake'),
  acp: {
    state: () => call('acp:state'),
    restart: () => call('acp:restart'),
    request: (method, params) => call('acp:request', method, params),
    notify: (method, params) => call('acp:notify', method, params),
    respond: (id, result) => call('acp:respond', id, result),
    onState: on('acp:state'),
    onNotification: on('acp:notification'),
    onRequest: on('acp:request'),
    onRequestGone: on('acp:request-gone'),
  },
  auto: {
    get: () => call('auto:get'),
    set: (on, project) => call('auto:set', Boolean(on), project || ''),
    recent: () => call('auto:recent'),
    undo: (id) => call('auto:undo', id),
    onState: on('auto:state'),
    onToggle: on('auto:toggle'),
  },
  fs: {
    places: () => call('fs:places'),
    drives: () => call('fs:drives'),
    list: (dir) => call('fs:list', dir),
    info: (path) => call('fs:info', path),
    text: (path) => call('fs:text', path),
    bytes: (path) => call('fs:bytes', path),
    url: (path) => call('fs:url', path),
    attachments: (paths) => call('fs:attachments', paths),
    paste: (name, bytes) => call('fs:paste', name, bytes),
  },
  shell: {
    open: (path) => call('shell:open', path),
    reveal: (path) => call('shell:reveal', path),
    run: (path) => call('shell:run', path),
    external: (url) => call('shell:external', url),
  },
  // «Открыть в программе»: detect — что в папке проекта есть (по файлу на формат), open — открыть среду вендора
  // и положить туда результат (у Haiwell — программой в буфер обмена).
  apps: {
    detect: (dir) => call('apps:detect', dir),
    plan: (dir, facts) => call('apps:plan', dir, facts || {}),
    open: (id, file) => call('apps:open', id, file),
    onCompiled: on('apps:compiled'), // проект скомпилирован в самой программе (след компиляции рядом с файлом)
  },
  dialog: { files: (opts) => call('dialog:files', opts || {}) },
  // «Проверить обновление»: check — что предлагает SYSAI и что стоит здесь, now — попросить синхронизатор
  // поставить это сейчас (окно само ничего не устанавливает).
  updates: {
    check: () => call('update:check'),
    now: () => call('update:now'),
    status: () => call('update:status'),
    onOffered: on('update:offered'), // синхронизатор услышал новую сборку: проверить сразу
    // синхронизатор принёс новый документ доступов: переспросить разрешение на соты, не дожидаясь перезапуска
    onAccess: on('swarm:changed'),
  },
  // Соты (рой): включены ли они для профиля, сколько разрешено, запуск и живое состояние каждой соты
  swarm: {
    allowed: () => call('swarm:allowed'),
    state: () => call('swarm:state'),
    start: (opts) => call('swarm:start', opts || {}),
    stop: () => call('swarm:stop'),
    // «Рой: вкл» и число сот под полем: сколько роя агенту можно запускать самому; без аргумента — прочесть
    prefs: (p) => call('swarm:prefs', p || null),
    onState: (fn) => {
      const h = (_e, payload) => fn(payload);
      ipcRenderer.on('swarm:state', h);
      return () => ipcRenderer.removeListener('swarm:state', h);
    },
  },
  // Команда отдела (A2A): чем агент занят в команде (плашка «Агент занят задачей», помощники сбоку у лидера);
  // recall — хозяин написал, агент возвращается; owner — хозяин за компьютером (busy — его задача идёт)
  a2a: {
    state: () => call('a2a:state'),
    recall: (why) => call('a2a:recall', why || ''),
    owner: (busy) => call('a2a:owner', busy == null ? null : Boolean(busy)),
    onState: (fn) => {
      const h = (_e, payload) => fn(payload);
      ipcRenderer.on('a2a:state', h);
      return () => ipcRenderer.removeListener('a2a:state', h);
    },
  },
  conv: { export: (data) => call('conv:export', data) },
  clipboard: { write: (text) => call('clipboard:text', String(text ?? '')) },
  storage: {
    list: (folder, q) => call('storage:list', folder || '', q || ''),
    fetch: (item) => call('storage:fetch', item),
    upload: (paths, folder) => call('storage:upload', paths, folder),
  },
  projects: {
    list: () => call('projects:list'),
    create: (name, scope) => call('projects:create', name, scope),
    importPlcVerification: (name) => call('projects:import-plc-verification', name),
    openController: (name, request) => call('projects:open-controller', name, request),
    info: (name) => call('projects:info', name),
    intakeStart: (name) => call('projects:intake-start', name),
    intakeClarify: (name, request) => call('projects:intake-clarify', name, request),
    add: (name, paths) => call('projects:add', name, paths),
    tidy: (name) => call('projects:tidy', name),
    choose: (name, unit, key, value) => call('projects:choose', name, unit, key, value),
    // «Скомпилировалось»: запись о чистой сборке рядом с файлом проекта шкафа (источник — инженер)
    confirmBuild: (name, request) => call('projects:confirm-build', name, request),
    dialog: (name, dialog) => call('projects:dialog', name, dialog),
    chat: (name) => call('projects:chat', name),
    setChat: (name, id) => call('projects:set-chat', name, id),
    forgetDialog: (name, id) => call('projects:forget-dialog', name, id),
    role: (name, rel, role) => call('projects:role', name, rel, role),
    attach: (name, item, role) => call('projects:attach', name, item, role),
    // «Удалить проект»: 'trash' — в папку .trash проектов, 'erase' — стереть вместе с материалами и результатами
    delete: (name, mode) => call('projects:delete', name, mode),
  },
  // Разговоры этого компьютера: своя копия, чтобы перезапуск и обновление их не теряли
  chats: {
    list: () => call('chats:list'),
    read: (id) => call('chats:read', id),
    write: (doc) => call('chats:write', doc),
    delete: (id) => call('chats:delete', id),
    onHidden: on('chats:hidden'),
  },
  // Вопрос системным окном (кнопки называет страница): ответ — номер нажатой кнопки
  ui: { confirm: (opts) => call('ui:confirm', opts) },
  canvas: {
    state: () => call('canvas:state'),
    open: (path, window) => call('canvas:open', path, window),
    pick: () => call('canvas:pick'),
    window: (ref) => call('canvas:window', ref),
    edit: (edits) => call('canvas:edit', edits),
    undo: () => call('canvas:undo'),
    reload: () => call('canvas:reload'),
    close: () => call('canvas:close'),
    easybuilder: () => call('canvas:eb'),
    pointer: (p) => ipcRenderer.send('canvas:pointer', p),
    onState: on('canvas:state'),
    onCursors: on('canvas:cursors'),
    onEdited: on('canvas:edited'),
    onFocus: on('canvas:focus'),
  },
  win: {
    overlay: (color) => call('win:overlay', color),
    logs: () => call('app:logs'),
    relaunch: () => call('app:relaunch'),
    onShow: on('ui:show'),
    onNotice: on('ui:notice'),
  },
  pathForFile: (file) => {
    try { return webUtils.getPathForFile(file) || ''; } catch { return ''; }
  },
});
