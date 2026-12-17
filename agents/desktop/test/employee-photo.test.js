'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { employeePhoto } = require('../lib/employee-photo');
const cfg = { server: 'https://example.invalid/sysai', token: 'fixture' };
const etag = '"abcdef0123456789"';

test('employee picture uses only the registered endpoint; revalidation avoids another download', async () => {
  const first = await employeePhoto(cfg, '', async (url, options) => {
    assert.equal(url, cfg.server + '/agents/api/employee-photo');
    assert.equal(options.redirect, 'error');
    assert.deepEqual(options.headers, { Authorization: 'Bearer fixture' });
    return new Response('abc', { headers: { etag, 'Content-Type': 'image/png', 'Content-Length': 3 } });
  });
  assert.deepEqual(first, { version: etag, src: 'data:image/png;base64,YWJj' });
  const next = await employeePhoto(cfg, first.version, async (_, options) => {
    assert.equal(options.headers['If-None-Match'], etag);
    return new Response(null, { status: 304 });
  });
  assert.deepEqual(next, { unchanged: true });
});

test('no photo when disconnected, unlinked, revoked, truncated or not a supported picture', async () => {
  assert.equal(await employeePhoto({}, '', assert.fail), null);
  for (const status of [204, 401, 404, 503]) {
    assert.equal(await employeePhoto(cfg, etag, async () => new Response(null, { status })), null);
  }
  for (const [mime, size] of [['image/svg+xml', 3], ['image/jpeg', 4], ['image/png', 6000000]]) {
    assert.equal(await employeePhoto(cfg, '', async () => new Response('abc', {
      headers: { 'Content-Type': mime, 'Content-Length': size },
    })), null);
  }
});
