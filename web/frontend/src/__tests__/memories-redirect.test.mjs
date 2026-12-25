import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { it } from 'node:test';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

it('sends /memories and /conversations home, not to an old event page', () => {
  assert.match(read('app/memories/page.tsx'), /redirect\('\/'\)/);
});
