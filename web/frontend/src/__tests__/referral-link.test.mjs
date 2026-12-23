import assert from 'node:assert/strict';
import { afterEach, it } from 'node:test';
import { GET } from '../app/r/[code]/route.js';

const original = process.env.API_URL;
afterEach(() => {
  if (original === undefined) delete process.env.API_URL;
  else process.env.API_URL = original;
});

const code = `ref1.YQ.${'Z'.repeat(43)}`;
const get = (value) =>
  GET(new Request('https://h.omi.me/r/' + code + '?next=https://example.org/'), {
    params: Promise.resolve({ code: value }),
  });

it('forwards only the invitation to the configured API without caching', async () => {
  process.env.API_URL = 'https://api.example.org/base/';
  const response = await get(code);
  assert.equal(response.status, 302);
  assert.equal(
    response.headers.get('location'),
    'https://api.example.org/base/r/' + code,
  );
  assert.equal(response.headers.get('referrer-policy'), 'no-referrer');
  assert.match(response.headers.get('cache-control'), /no-store/);
  assert.match(response.headers.get('x-robots-tag'), /noindex/);
});

it('rejects hardware codes and malformed or decoded path segments', async () => {
  process.env.API_URL = 'https://api.example.org';
  for (const invalid of [
    code.replace('ref1', 'ref2'),
    code.slice(1),
    code + '/',
    code + '?next=other',
    code + '#frag',
    code + 'x',
    code.replace('YQ', 'A'.repeat(172)),
  ]) {
    const response = await get(invalid);
    assert.equal(response.status, 404);
    assert.equal(response.headers.has('location'), false);
  }
});

it('never sends an invitation to a missing or insecure API destination', async () => {
  for (const base of ['', 'not a URL', 'http://api.example.org']) {
    process.env.API_URL = base;
    const response = await get(code);
    assert.equal(response.status, 503);
    assert.equal(response.headers.has('location'), false);
  }
});
