'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { pathToFileURL } = require('node:url');
const path = require('node:path');
const renderer = path.join(__dirname, '../renderer/js');
const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = data(`
  export const icon = () => null;
  export const basename = p => p.split('/').pop();
  export const clear = el => { el.children = []; };
  export const h = (tag, attrs = {}, ...children) => ({
    tag, attrs, children, textContent: attrs.text || '', hidden: attrs.hidden || false, value: '', style: {},
    classList: { toggle() {} }, events: {},
    addEventListener(name, fn) { this.events[name] = fn; },
    append(...nodes) { this.children.push(...nodes); }, replaceChildren(...nodes) { this.children = nodes; },
  });
`);
const ui = data(`
  export let menu = null;
  export const menuOpenFor = anchor => menu?.anchor === anchor;
  export const closeMenu = () => { menu = null; };
  export const openMenu = (anchor, items, options) => { menu = { anchor, items, ...options }; };
  export const toast = () => {};
`);
let code = readFileSync(path.join(renderer, 'composer.js'), 'utf8').replace('./dom.js', dom).replace('./ui.js', ui);
code = code.replace(/'\.\/([^']+\.mjs)'/g, (_, filename) => `'${pathToFileURL(path.join(renderer, filename)).href}'`);
const component = data(code);

async function fixture(t, overrides) {
  const oldWindow = global.window;
  const oldStorage = global.localStorage;
  global.window = { sysai: {}, innerHeight: 800 };
  global.localStorage = { getItem: () => null, setItem() {} };
  t.after(() => { global.window = oldWindow; global.localStorage = oldStorage; });
  const { Composer } = await import(component);
  const menu = await import(ui);
  menu.closeMenu();
  const composer = new Composer({ ready: () => true, ...overrides });
  return { composer, ui: menu };
}

test('the composer does not render the Custom endpoint model picker, but still applies reasoning changes', async t => {
  const configs = [];
  const { composer, ui } = await fixture(t, { setConfig: (...args) => configs.push(args) });
  const conversation = { config: [
    { id: 'model', currentValue: 'sysai/custom', options: [{ name: 'Custom endpoint', value: 'sysai/custom' }] },
    { id: 'reasoning_effort', currentValue: 'default', options: [{ value: 'default' }, { value: 'high' }] },
  ] };
  composer.conv = conversation;
  composer._pickers();
  assert.deepEqual(composer.pickers.children.map(btn => btn.attrs.title), ['Глубина размышлений']);
  composer.pickers.children[0].events.click();
  ui.menu.onPick('high');
  assert.deepEqual(configs, [[conversation, 'reasoning_effort', 'high']]);
});

test('Supply permissions reveal a live request without approving it or exposing PLC project controls', async t => {
  let supply = true;
  const owner = {};
  let live = true;
  let revealed = 0;
  let focused = 0;
  let auto = 0;
  const ask = {
    scrollIntoView: () => revealed++,
    querySelector: q => q === '.opts button' ? { focus: () => focused++ } : { textContent: 'Чтение приложения' },
  };
  const { composer, ui } = await fixture(t, {
    supply: () => supply, permissionRequests: c => live && c === owner ? [ask] : [], setAuto: () => auto++,
  });
  composer.conv = owner;
  composer.update();
  assert.equal(composer.permissionBtn.hidden, false);
  assert.equal(composer.permissionText.textContent, 'Разрешения · 1');
  composer.permissionBtn.events.click();
  assert.equal(ui.menu.items[0].label, 'Чтение приложения');
  ui.menu.onPick(ask);
  assert.deepEqual([revealed, focused, auto], [1, 1, 0]);
  live = false;
  ui.menu.onPick(ask); // A request can disappear between opening the menu and picking it.
  composer.update();
  assert.equal(ui.menu, null);
  assert.deepEqual([revealed, focused, auto], [1, 1, 0]);
  composer.permissionBtn.events.click();
  assert.match(ui.menu.items[0].header, /Нет запросов/);
  supply = false;
  composer.update();
  assert.equal(composer.permissionBtn.hidden, true);
  assert.equal(ui.menu, null);
});

test('Supply displays persisted Full access and keeps scoped permission requests in the same menu', async t => {
  let on = false;
  const values = [];
  const { composer, ui } = await fixture(t, {
    supply: () => true,
    permissionMode: () => ({ available: true, on, folder: 'Documents/SYSAI Снабжение' }),
    setPermissionMode: value => { values.push(value); on = value; },
  });
  composer.update();
  composer.permissionBtn.events.click();
  assert.equal(ui.menu.items[0].label, 'Включить полный доступ по правилам');
  assert.match(ui.menu.items[0].sub, /разрешённых чтений и правок/);
  ui.menu.onPick(ui.menu.items[0].value);
  composer.update();
  assert.equal(composer.permissionText.textContent, 'Полный доступ · по правилам');
  composer.permissionBtn.events.click();
  assert.equal(ui.menu.items[0].label, 'Выключить полный доступ');
  ui.menu.onPick(ui.menu.items[0].value);
  composer.update();
  assert.equal(composer.permissionText.textContent, 'Разрешения');
  assert.deepEqual(values, [true, false]);
});
