import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { describe, it } from 'node:test';
import { sharedApiUrl } from '../lib/shared-api-url.mjs';

const BASE = 'https://api.example.com';
const page = readFileSync(
  new URL('../app/recaps/[id]/page.tsx', import.meta.url),
  'utf8',
);

// Next 16 passes route params as a Promise; reading `.id` synchronously yields
// undefined, so every shared recap fetched /daily-summaries/undefined/shared and 404'd.
describe('recap share params', () => {
  it('sync params.id becomes the path segment undefined', () => {
    const params = Promise.resolve({ id: 'recap_123' });
    assert.equal(params.id, undefined);
    assert.equal(
      sharedApiUrl(BASE, 'v1', 'daily-summaries', params.id, 'shared'),
      `${BASE}/v1/daily-summaries/undefined/shared`,
    );
  });

  it('awaited params.id keeps the recap id', async () => {
    const { id } = await Promise.resolve({ id: 'recap_123' });
    assert.equal(
      sharedApiUrl(BASE, 'v1', 'daily-summaries', id, 'shared'),
      `${BASE}/v1/daily-summaries/recap_123/shared`,
    );
  });

  it('the page awaits params in metadata and the page', () => {
    assert.equal(page.match(/await params/g)?.length, 2);
    assert.equal(page.includes('params.id'), false);
  });
});
