'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {pathToFileURL} = require('node:url');
const path = require('node:path');
const source = path.join(__dirname, '../renderer/js/supply.js');
const data = code => `data:text/javascript;base64,${Buffer.from(code).toString('base64')}`;
const dom = data(`export const icon = () => null; export const h = (tag, attrs, ...children) => ({tag, attrs, children, scrollTop:0, replaceChildren(...nodes) {this.children = nodes;}});`);
const component = import(data(readFileSync(source,'utf8').replace('./dom.js',dom)
  .replace('./supply-model.mjs',pathToFileURL(path.join(path.dirname(source),'supply-model.mjs')).href)));
const rendered = obj => JSON.stringify(obj);

test('onboarding distinguishes unavailable, waiting, and successfully connected service', async () => {
  const {SupplyView} = await component;
  let configured = false;
  let listCalls = 0;
  let available = false;
  const api = {status: async () => ({configured}), readiness: async () => ({available,catalog_loaded:false}), list: async () => {listCalls++; return {invoices:[]};}};
  const view = new SupplyView({api});
  await view.refresh();
  assert.equal(view.status,'unconfigured');
  assert.equal(listCalls,0);
  assert.doesNotMatch(rendered(view.panel), /Сервис накладных подключён/);
  configured = true;
  await view.refresh();
  assert.equal(view.status,'failed');
  assert.equal(listCalls,0);
  available = true;
  await view.refresh();
  assert.equal(view.status,'connected');
  assert.equal(listCalls,1);
  assert.match(rendered(view.panel), /Добавьте первую накладную/);
  assert.match(rendered(view.panel), /Открыть номенклатуру/);
});

test('catalog picker cancellation stays quiet; successful replacement preserves dirty edits', async () => {
  const {SupplyView} = await component;
  let result = null;
  const view = new SupplyView({api:{importCatalog:async () => result}});
  view.status = 'connected'; view.catalogLoaded = false;
  view.setQueue('catalog');
  assert.match(rendered(view.panel), /Каталог отдела ещё не загружен/);
  await view.importCatalog();
  assert.equal(view.catalogLoaded,false);
  assert.equal(view.message,'');
  // Keep this fixture focused on import state; rendering a draft uses actual DOM helpers.
  view.render = () => {};
  view.card = {id:'fixture',exchange1c_ready:true};
  view.dirty = true; view.draft = {supplier:'Unsaved fixture',items:[]};
  result = {records:17,issues:2};
  await view.importCatalog();
  assert.equal(view.catalogLoaded,true);
  assert.equal(view.card.exchange1c_ready,false);
  assert.equal(view.draft.supplier,'Unsaved fixture');
  assert.equal(view.dirty,true);
  assert.match(view.message,/Позиций: 17.*Замечаний к файлу: 2/);
});
