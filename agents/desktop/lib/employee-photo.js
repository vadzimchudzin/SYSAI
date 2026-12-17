'use strict';

// Only the main process talks to the registered server. No remote image URLs in the renderer.
async function employeePhoto({ server, token }, version, fetchImpl = globalThis.fetch) {
  if (!server || !token) return null;
  const headers = { Authorization: `Bearer ${token}` };
  if (/^"[a-f0-9]{16}"$/.test(version)) headers['If-None-Match'] = version;
  const response = await fetchImpl(`${server}/agents/api/employee-photo`, {
    headers, redirect: 'error', signal: AbortSignal.timeout(12000),
  });
  if (response.status === 304) return { unchanged: true };
  if (response.status !== 200) return null;
  const mime = response.headers.get('content-type');
  const size = Number(response.headers.get('content-length'));
  if (!['image/jpeg', 'image/png', 'image/webp'].includes(mime) || !(size > 0 && size <= 5 * 1024 * 1024)) return null;
  const bytes = Buffer.from(await response.arrayBuffer());
  if (bytes.length !== size) return null;
  return { version: response.headers.get('etag'), src: `data:${mime};base64,${bytes.toString('base64')}` };
}

module.exports = { employeePhoto };
