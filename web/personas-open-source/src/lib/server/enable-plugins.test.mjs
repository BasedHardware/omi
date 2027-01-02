import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { enablePlugins } from './enable-plugins.mjs';

process.env.NEXT_PUBLIC_FIREBASE_API_KEY = 'test';

function request(uid) {
  return new Request('https://example.com/api/enable-plugins', {
    method: 'POST',
    headers: { Authorization: 'Bearer test', 'X-App-Access-Review': '[]' },
    body: JSON.stringify({ uid }),
  });
}

test('rejects a mismatched user before enabling either app', async () => {
  const response = await enablePlugins(request('other'), async (url) => {
    assert.equal(new URL(url).hostname, 'identitytoolkit.googleapis.com');
    return Response.json({ users: [{ localId: 'user' }] });
  });
  assert.equal(response.status, 403);
});

test('reports partial failure without exposing the backend response', async () => {
  const calls = [];
  const response = await enablePlugins(request('user'), async (url, options) => {
    if (new URL(url).hostname === 'identitytoolkit.googleapis.com') {
      return Response.json({ users: [{ localId: 'user' }] });
    }
    calls.push({ url, method: options.method, headers: options.headers });
    return new Response('internal detail', { status: calls.length === 1 ? 200 : 422 });
  });
  // The backend grant test replays these same requests.
  const fixture = new URL('./enable-plugins.requests.json', import.meta.url);
  assert.deepEqual(calls, JSON.parse(readFileSync(fixture, 'utf8')));
  assert.equal(response.status, 422);
  assert.deepEqual(await response.json(), { error: 'Failed to enable plugins' });
});
