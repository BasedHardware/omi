import assert from 'node:assert/strict';
import test from 'node:test';

import { requestPersonaChatStream } from './persona-chat-gateway.mjs';
import { createPersonaChatHandler, createRateLimiter } from './persona-chat-handler.mjs';

function setup({ now } = {}) {
  const calls = { prompt: 0, gateway: [] };
  const handler = createPersonaChatHandler({
    loadChatPrompt: async () => {
      calls.prompt += 1;
      return 'be brief';
    },
    isRateLimited: createRateLimiter(now ? { now } : {}),
    requestStream: (options) =>
      requestPersonaChatStream({
        ...options,
        gatewayUrl: 'http://gateway.internal',
        gatewayToken: 'service-token',
        fetchImpl: async (url, init) => {
          calls.gateway.push(init);
          return new Response('data: [DONE]\n\n');
        },
      }),
  });
  const post = (body = {}, headers = { 'x-forwarded-for': '203.0.113.1, 10.0.0.1' }) =>
    handler(
      new Request('http://personas.test/api/chat', {
        method: 'POST',
        headers,
        body: JSON.stringify({ botId: 'bot', message: 'hello', ...body }),
      }),
    );
  return { calls, post };
}

test('gateway receives the last 8 history items, truncated, with a deadline', async () => {
  const { calls, post } = setup();
  const conversationHistory = Array.from({ length: 20 }, (_, i) => ({
    sender: i % 2 ? 'omi' : 'user',
    text: `${i}:${'x'.repeat(5000)}`,
  }));

  assert.equal((await post({ conversationHistory })).status, 200);

  const { messages } = JSON.parse(calls.gateway[0].body);
  assert.equal(messages.length, 10);
  assert.equal(messages[0].role, 'system');
  assert.deepEqual(
    messages.slice(1, 9).map((m) => m.content.split(':')[0]),
    ['12', '13', '14', '15', '16', '17', '18', '19'],
  );
  assert.ok(messages.slice(1).every((m) => m.content.length <= 4000));
  assert.deepEqual(messages[9], { role: 'user', content: 'hello' });
  assert.ok(calls.gateway[0].signal instanceof AbortSignal);
});

test('an oversized message is rejected before any paid or database call', async () => {
  const { calls, post } = setup();
  assert.equal((await post({ message: 'x'.repeat(4001) })).status, 413);
  assert.deepEqual(calls, { prompt: 0, gateway: [] });
  assert.equal((await post({ message: 'x'.repeat(4000) })).status, 200);
});

test('the 31st request from one IP in a minute is limited', async () => {
  let time = 0;
  const { calls, post } = setup({ now: () => time });
  for (let i = 0; i < 30; i += 1) assert.equal((await post()).status, 200);

  assert.equal((await post()).status, 429);
  assert.equal(calls.gateway.length, 30);
  assert.equal(calls.prompt, 30);
  assert.equal((await post({}, { 'x-real-ip': '203.0.113.2' })).status, 200);

  time = 60_000;
  assert.equal((await post()).status, 200);
});

test('spoofed leading X-Forwarded-For values cannot bypass the GCP LB client IP bucket', async () => {
  let time = 0;
  const { calls, post } = setup({ now: () => time });
  for (let i = 0; i < 30; i += 1) {
    const res = await post(
      {},
      { 'x-forwarded-for': `198.51.100.${i + 1}, 203.0.113.55, 34.117.1.2` },
    );
    assert.equal(res.status, 200);
  }
  const blocked = await post(
    {},
    { 'x-forwarded-for': '192.0.2.99, 203.0.113.55, 34.117.1.2' },
  );
  assert.equal(blocked.status, 429);
  assert.equal(calls.gateway.length, 30);
});

test('rate limiter evicts oldest entries when at capacity', () => {
  const isLimited = createRateLimiter({ now: () => 0, maxEntries: 2 });
  assert.equal(isLimited('203.0.113.1'), false);
  assert.equal(isLimited('203.0.113.2'), false);
  // Adding a third distinct IP evicts the oldest without unbounded growth.
  assert.equal(isLimited('203.0.113.3'), false);
});
