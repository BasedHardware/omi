// Render the trends server component with local HTTP responses and no Next server.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { test } from 'node:test';
import { runInNewContext } from 'node:vm';
import { renderToStaticMarkup } from 'react-dom/server';
import ts from 'typescript';

const require = createRequire(import.meta.url);

async function renderTrends(response) {
  function load(name) {
    if (name === '@/src/constants/envConfig') return { default: { API_URL: 'https://example.com' } };
    if (!name.startsWith('@/src/')) return require(name);
    const fileName = name.replace('@/src/', '../') + (name.includes('/components/') ? '.tsx' : '.ts');
    const source = readFileSync(new URL(fileName, import.meta.url), 'utf8');
    const { outputText } = ts.transpileModule(source, {
      fileName,
      compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
    });
    const exports = {};
    runInNewContext(outputText, { exports, require: load, fetch: async () => response });
    return exports;
  }
  const page = load('@/src/components/trends/get-trends-main-page').default;
  return renderToStaticMarkup(await page());
}

test('an HTTP error leaves the trends section empty', async () => {
  assert.equal(await renderTrends(new Response(null, { status: 503 })), '');
});

test('the category heading uses the same display label as its ranking', async () => {
  const rows = [{ category: 'ai_product', type: 'best', topics: [{ id: 1, topic: 'example', memories_count: 2 }] }];
  const html = await renderTrends(Response.json(rows));
  assert.match(html, /<h2[^>]*>AI Products<\/h2>/);
  assert.match(html, /Best (?:<!-- -->)?AI Products<\/h3>/);
});
