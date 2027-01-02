import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const app = fileURLToPath(new URL('../', import.meta.url));
const fixture = JSON.parse(
  readFileSync(new URL('../src/__fixtures__/agent-share.sample.json', import.meta.url)),
);
const recap = {
  id: 'synthetic-recap',
  date: '2026-01-02',
  headline: 'Synthetic recap headline',
  overview: 'A synthetic day.',
  day_emoji: '*',
  stats: { total_conversations: 1, total_duration_minutes: 5, action_items_count: 0 },
  highlights: [],
  action_items: [],
  decisions_made: [],
  knowledge_nuggets: [],
};

test(
  'actual share HTTP representations and human rendering, without live meeting data',
  { timeout: 180000 },
  async () => {
    const generatedFiles = ['tsconfig.json', 'next-env.d.ts'].map((name) => {
      const path = new URL(`../${name}`, import.meta.url);
      return [path, readFileSync(path)];
    });
    // Reusing a warmed Next dev cache can omit proxy response headers. Each
    // run owns its output, including when a developer has a live .next cache.
    const distDir = `.next/share-http-${process.pid}-${randomUUID()}`;
    let shared = true;
    const backend = createServer((req, res) => {
      res.setHeader('Content-Type', 'application/json');
      if (!shared || req.url.includes('missing')) {
        res.writeHead(404).end('{}');
      } else if (req.url.endsWith('/screenshots')) {
        res.end(JSON.stringify({ revision: 0, strip: [] }));
      } else if (req.url === '/v1/conversations/synthetic-share/shared') {
        res.end(JSON.stringify(fixture));
      } else if (/synthetic-(link|public)\/shared$/.test(req.url)) {
        const visibility = req.url.includes('public') ? 'public' : 'shared';
        res.end(JSON.stringify({ ...fixture, visibility }));
      } else if (req.url === '/v1/action-items/shared/synthetic-tasks') {
        const tasks = [{ description: 'Synthetic task', due_at: null }];
        res.end(JSON.stringify({ sender_name: 'Ada Example', tasks, count: 1 }));
      } else if (req.url === '/v1/daily-summaries/synthetic-recap/shared') {
        res.end(JSON.stringify(recap));
      } else if (req.url === '/v2/messages/shared/synthetic-chat') {
        const messages = [{ id: 'm', text: 'I will send the plan.', sender: 'ai' }];
        res.end(JSON.stringify({ sender_name: 'Ada Example', messages, count: 1 }));
      } else {
        res.writeHead(404).end('{}');
      }
    });
    backend.listen(0, '127.0.0.1');
    await once(backend, 'listening');
    const portProbe = createServer();
    portProbe.listen(0, '127.0.0.1');
    await once(portProbe, 'listening');
    const port = portProbe.address().port;
    await new Promise((resolve) => portProbe.close(resolve));
    const base = `http://127.0.0.1:${port}`;
    let logs = '';
    const child = spawn(
      process.execPath,
      [
        'node_modules/next/dist/bin/next',
        'dev',
        '--webpack',
        '--hostname',
        '127.0.0.1',
        '--port',
        String(port),
      ],
      {
        cwd: app,
        env: {
          ...process.env,
          OMI_SHARE_HTTP_DIST_DIR: distDir,
          // Keep isolated dev-server discovery independent of native watcher event delivery.
          // The first-response HTTP assertions remain strict.
          WATCHPACK_POLLING: '100',
          NEXT_PUBLIC_FIREBASE_API_KEY: 'synthetic-test-key',
          NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN: 'synthetic.invalid',
          NEXT_PUBLIC_FIREBASE_PROJECT_ID: 'synthetic-share',
          NODE_OPTIONS: `${process.env.NODE_OPTIONS || ''} ${[
            '--no-experimental-strip-types',
            '--no-experimental-require-module',
          ]
            .filter((flag) => process.allowedNodeEnvironmentFlags.has(flag))
            .join(' ')}`,
          API_URL: `http://127.0.0.1:${backend.address().port}`,
          WEB_URL: base,
          NEXT_TELEMETRY_DISABLED: '1',
          NEXT_PUBLIC_POSTHOG_KEY: '',
          NEXT_FONT_GOOGLE_MOCKED_RESPONSES: fileURLToPath(
            new URL('./font-mock.cjs', import.meta.url),
          ),
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      },
    );
    child.stdout.on('data', (chunk) => {
      logs += chunk;
    });
    child.stderr.on('data', (chunk) => {
      logs += chunk;
    });
    try {
      await new Promise((resolve, reject) => {
        const timer = setTimeout(
          () => reject(new Error(`Next readiness timeout\n${logs}`)),
          60000,
        );
        child.once('exit', (code) => {
          clearTimeout(timer);
          reject(new Error(`Next exited ${code}\n${logs}`));
        });
        child.stdout.on('data', () => {
          if (logs.includes('Ready in')) {
            clearTimeout(timer);
            resolve();
          }
        });
      });
      const get = (path, accept) =>
        fetch(`${base}${path}`, {
          headers: accept ? { Accept: accept } : {},
          signal: AbortSignal.timeout(60000),
        });
      const path = `/conversations/${fixture.id}`;
      const html = await get(path);
      assert.equal(html.status, 200, logs);
      assert.match(html.headers.get('content-type'), /text\/html/);
      assert.match(html.headers.get('vary'), /accept/i);
      assert.match(
        html.headers.get('link'),
        /synthetic-share.md.*rel="alternate"/,
        `headers=${JSON.stringify(Object.fromEntries(html.headers))}\n${logs}`,
      );
      const document = await html.text();
      assert.match(document, /View transcript source 1 of 2/);
      assert.match(document, /View transcript source 2 of 2/);
      for (const fact of [
        'Synthetic planning meeting',
        '1:30 PM UTC',
        '00:01:05',
        'Ada Example',
        'Due ',
        '4:00 PM UTC',
        'For review',
        'Example Labs',
        'Engineer',
        'Ship Thursday.',
        'Release review',
        '6:00 PM UTC',
      ])
        assert.ok(document.includes(fact), `${fact}\n${logs}`);
      // An unknown owner or due date is left out of the page, never spelled out.
      assert.doesNotMatch(document, /Due Unknown|Owner: Unknown/);
      // Pin the owner element itself; the participant list contains the same name.
      assert.match(document, /class="sn-owner"[^>]*>[\s\S]*?Ada Example/);
      // Next dev overwrites rendered HTML cache headers. Production dynamic
      // rendering follows the uncached fetch; reject a shared max-age either way.
      const htmlCache = html.headers.get('cache-control') || '';
      assert.doesNotMatch(htmlCache, /s-maxage=/);
      assert.doesNotMatch(htmlCache, /max-age=[1-9]/);
      assert.match(
        document,
        /<link[^>]+rel="alternate"[^>]+type="text\/markdown"[^>]+href="[^"]*synthetic-share.md"/,
      );
      assert.doesNotMatch(document, /@example\.com|>Owner<|>Speaker 0</);
      const md = await get(path, 'text/markdown');
      assert.equal(md.status, 200, logs);
      assert.equal(md.headers.get('content-type'), 'text/markdown; charset=utf-8');
      assert.match(md.headers.get('vary'), /accept/i);
      const markdown = await md.text();
      assert.doesNotMatch(markdown, /<!DOCTYPE/i);
      assert.match(markdown, /\[00:01:05\] Ada Example/);
      assert.match(markdown, /Owner: Ada Example/);
      assert.match(markdown, /2026-10-05T16:00:00.000Z/);
      assert.match(markdown, /Release review/);
      assert.match(markdown, /6:00 PM UTC/);
      assert.match(md.headers.get('cache-control') || '', /no-store/);
      const suffix = await get(`${path}.md`, 'text/html');
      assert.equal(suffix.headers.get('content-type'), 'text/markdown; charset=utf-8');
      assert.equal(await suffix.text(), markdown);
      for (const [url, accept] of [
        [path, 'application/json'],
        [`${path}.json`, 'text/html'],
      ]) {
        const json = await get(url, accept);
        assert.equal(json.status, 200, logs);
        assert.match(json.headers.get('content-type'), /application\/json/);
        assert.match(json.headers.get('vary'), /accept/i);
        assert.deepEqual(await json.json(), fixture);
        assert.match(json.headers.get('cache-control') || '', /no-store/);
      }
      const rejected = await get(path, 'text/html;q=0');
      assert.equal(rejected.status, 406, logs);
      assert.doesNotMatch(await rejected.text(), /I will send the plan/);
      const malformed = await get('/conversations/%');
      assert.equal(malformed.status, 400, logs);
      const discovery = await get('/llms.txt');
      assert.equal(discovery.status, 200);
      assert.match(await discovery.text(), /^# Omi shared conversations/);
      const legacy = await get(`/memories/${fixture.id}.md`);
      assert.equal(await legacy.text(), markdown);
      const recapPage = await get('/recaps/synthetic-recap');
      assert.equal(recapPage.status, 200, logs);
      const recapHtml = await recapPage.text();
      assert.ok(recapHtml.includes('Synthetic recap headline'), logs);
      assert.match(recapHtml, /<meta name="robots" content="noindex, nofollow"\/?>/);
      const sharedChat = await (await get('/chat/synthetic-chat')).text();
      assert.match(sharedChat, /<title>Ada Example shared a chat with you/);
      assert.match(sharedChat, /I will send the plan\./);
      const noindex = /<meta name="robots" content="noindex, nofollow"\/?>/;
      assert.match(sharedChat, noindex);
      const sharedTasks = await (await get('/tasks/synthetic-tasks')).text();
      assert.match(sharedTasks, /Synthetic task/);
      assert.match(sharedTasks, noindex);
      const linkOnly = await (await get('/conversations/synthetic-link')).text();
      assert.match(linkOnly, noindex);
      const listed = await (await get('/conversations/synthetic-public')).text();
      assert.match(listed, /<meta name="robots" content="index, follow"\/?>/);
      assert.doesNotMatch(listed, /noindex/);
      shared = false;
      const closedChat = await (await get('/chat/synthetic-chat')).text();
      assert.doesNotMatch(closedChat, /Ada Example|View 1 message|I will send the plan/);
      assert.match(closedChat, /This page could not be found/);
      for (const [url, accept] of [
        [path, 'text/markdown'],
        [`${path}.md`, 'text/html'],
        [path, 'application/json'],
      ]) {
        const missing = await get(url, accept);
        assert.equal(missing.status, 404, logs);
        assert.ok(!(await missing.text()).includes('I will send the plan.'));
      }
      // Next may have sent streaming HTML headers before notFound() runs.
      const revokedPage = await get(path, 'text/html');
      const revokedHtml = await revokedPage.text();
      for (const fact of [
        'I will send the plan.',
        'Discuss the release.',
        'Synthetic planning meeting',
        'Ship Thursday.',
        'Release review',
        'Walk the checklist.',
      ])
        assert.ok(!revokedHtml.includes(fact), fact);
      assert.match(revokedHtml, /Page not found|private or no longer available/);
    } catch (error) {
      console.error(logs);
      throw error;
    } finally {
      if (child.exitCode === null && child.signalCode === null) {
        child.kill('SIGTERM');
        await once(child, 'exit');
      }
      await new Promise((resolve) => backend.close(resolve));
      for (const [path, original] of generatedFiles) writeFileSync(path, original);
      rmSync(new URL(`../${distDir}`, import.meta.url), { recursive: true, force: true });
    }
  },
);
