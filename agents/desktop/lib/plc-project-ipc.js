'use strict';

const controllerActions = require('./controller-actions');

function registerPlcProjectHandlers({ handle, projects, dialog, getWindow, home, importVerification, appExe, startApp, watchCompile }) {
  handle('projects:import-plc-verification', async (name) => {
    const info = await projects.info(String(name || ''));
    if (info.pipeline.stages.find((s) => s.stage === 'build')?.skipped) throw Error('Проект не включает ПЛК.');
    const picked = await dialog.showOpenDialog(getWindow(), { title: 'Результат проверки ПЛК (JSON)', properties: ['openFile'],
      filters: [{ name: 'Результат проверки', extensions: ['json'] }] });
    if (picked.canceled || !picked.filePaths.length) return false;
    const approval = await dialog.showMessageBox(getWindow(), { type: 'warning', title: 'Импорт результата проверки ПЛК',
      message: `Импортировать результат проверки в проект «${info.name}»?`,
      detail: 'Импортируйте только проверенный результат с подтверждающими материалами. Это действие не подключается к ПЛК и не загружает программу.',
      buttons: ['Отмена', 'Импортировать'], defaultId: 0, cancelId: 0 });
    if (approval.response !== 1) return false;
    const latest = await projects.info(String(name || ''));
    if (latest.path !== info.path || latest.pipeline.stages.find((s) => s.stage === 'build')?.skipped) {
      throw Error('Проект изменился. Откройте его заново перед импортом.');
    }
    const result = await importVerification(home, latest.path, picked.filePaths[0]);
    if (result?.error || result?.ok === false || !Array.isArray(result?.plc_gates)) {
      throw Error(String(result?.error || 'Результат проверки не принят'));
    }
    // This signals that an observation was stored, not that it passed or that the PLC is ready.
    return true;
  });
  handle('projects:confirm-build', async (name, request) => {
    const project = String(name || '');
    const info = await projects.info(project);
    const open = controllerActions.verifiedOpen(info.path, info.pipeline, request);
    if (info.pipeline.stages.find((s) => s.stage === 'build')?.skipped) throw Error('Проект не включает ПЛК.');
    const result = await dialog.showMessageBox(getWindow(), { type: 'warning', title: 'Подтвердить компиляцию ПЛК',
      message: `Подтвердить чистую компиляцию ${open.controllerRequest.unit || 'ПЛК'} в ${open.title}?`,
      detail: `${open.file}\nSHA-256: ${open.controllerRequest.artifact_hash}\nПодтверждайте только результат компиляции этого файла.`,
      buttons: ['Отмена', 'Подтвердить'], defaultId: 0, cancelId: 0 });
    if (result.response !== 1) return false;
    // Use the original card snapshot after the dialog, not a new hash approved implicitly.
    return projects.confirmBuild(project, request);
  });
  handle('projects:open-controller', async (name, request) => {
    const info = await projects.info(String(name || ''));
    const initial = controllerActions.verifiedOpen(info.path, info.pipeline, request);
    const exe = await appExe(initial.id);
    // Selecting an installed IDE can take time. Re-read project and bytes after the dialog.
    const latest = await projects.info(String(name || ''));
    const open = controllerActions.verifiedOpen(latest.path, latest.pipeline, request);
    startApp(exe, [open.file]);
    const result = { id: open.id, file: open.file, exe, clipboard: false, auto: true };
    watchCompile(result);
    return result;
  });
}

module.exports = { registerPlcProjectHandlers };
