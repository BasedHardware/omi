import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { it } from 'node:test';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

it("My Apps asks for the user's own apps and shows their icons", () => {
  const source = read('app/my-apps/page.tsx');
  assert.match(source, /\/v2\/apps\/search\?my_apps=true/);
  assert.doesNotMatch(source, /\/v1\/apps`/);
  // The search response wraps the list, and an app's icon is `image`.
  assert.match(source, /const \{ data: userApps \}/);
  assert.match(source, /src=\{app\.image\}/);
});
