import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { it } from 'node:test';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

it('sends each screenshot in its own request, small enough to be accepted', () => {
  const source = read('app/create-app/page.tsx');
  assert.match(source, /uploadThumbnails\(\[thumbnailUrl\], token\)/);
  assert.doesNotMatch(source, /uploadThumbnails\(thumbnailUrls/);

  const limitMb = Number(read('../next.config.mjs').match(/bodySizeLimit: '(\d+)mb'/)[1]);
  const fileMb = Number(source.match(/maxSize = (\d+) \* 1024 \* 1024/)[1]);
  assert.ok((fileMb * 4) / 3 < limitMb);
});
