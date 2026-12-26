/**
 * STATIC CHECKER (not behavioral coverage). Next's `reset` renders a failed server
 * answer again without asking for a new one, so a "Try again" built on it does nothing.
 */
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { test } from 'node:test';

const APP = new URL('../app/', import.meta.url).pathname;

test('every error page reads the page again on Try again', () => {
  const pages = readdirSync(APP, { recursive: true }).filter((path) =>
    /(^|\/)error\.tsx$/.test(path),
  );
  assert.ok(pages.includes('apps/error.tsx') && pages.length >= 5);
  for (const page of pages) {
    const source = readFileSync(APP + page, 'utf8');
    assert.match(source, /<LoadFailed |window\.location\.reload\(\)/, page);
  }
});

test('a failed read of the app catalog is thrown, not returned as an empty store', () => {
  const source = readFileSync(new URL('../lib/api/apps.ts', import.meta.url), 'utf8');
  assert.match(source, /await connection\(\);\s+throw error;/);
  assert.doesNotMatch(source, /return \[\]/);
});
