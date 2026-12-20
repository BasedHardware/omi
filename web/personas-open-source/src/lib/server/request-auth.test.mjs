import assert from 'node:assert/strict';
import test from 'node:test';

import {
  MAX_MEMORIES,
  MAX_MEMORY_CHARS,
  authorizeUid,
  boundedMemories,
  firebaseUidFromRequest,
  VerificationUnavailable,
} from './request-auth.mjs';

const request = (authorization) =>
  new Request('http://localhost/api/store-facts', {
    method: 'POST',
    headers: authorization ? { authorization } : {},
  });

const lookupReturning = (localId, ok = true) => {
  const calls = [];
  const fetchImpl = async (url, init) => {
    calls.push({ url, body: JSON.parse(init.body) });
    return {
      ok,
      status: ok ? 200 : 400,
      json: async () => ({ users: localId ? [{ localId }] : [] }),
    };
  };
  return { calls, fetchImpl };
};

test('no Authorization header is unauthorized and never calls Firebase', async () => {
  const { calls, fetchImpl } = lookupReturning('alice');
  assert.deepEqual(await authorizeUid(request(), 'alice', { apiKey: 'k', fetchImpl }), {
    status: 401,
    error: 'Unauthorized',
  });
  assert.equal(calls.length, 0);
});

test('a valid token for the same uid is authorized', async () => {
  const { calls, fetchImpl } = lookupReturning('alice');
  const denied = await authorizeUid(request('Bearer tok-1'), 'alice', {
    apiKey: 'k',
    fetchImpl,
  });
  assert.equal(denied, null);
  assert.equal(calls[0].body.idToken, 'tok-1');
});

test('a valid token for a different uid is forbidden', async () => {
  const { fetchImpl } = lookupReturning('mallory');
  assert.equal(
    (await authorizeUid(request('Bearer tok'), 'alice', { apiKey: 'k', fetchImpl }))
      .status,
    403,
  );
});

test('a rejected token is unauthorized', async () => {
  const rejected = async () => ({ ok: false, status: 400, json: async () => ({}) });
  assert.equal(
    (
      await authorizeUid(request('Bearer bad'), 'alice', {
        apiKey: 'k',
        fetchImpl: rejected,
      })
    ).status,
    401,
  );
});

test('a disabled Firebase account is unauthorized', async () => {
  const disabled = async () => ({
    ok: true,
    status: 200,
    json: async () => ({ users: [{ localId: 'alice', disabled: true }] }),
  });
  assert.equal(
    (
      await authorizeUid(request('Bearer t'), 'alice', {
        apiKey: 'k',
        fetchImpl: disabled,
      })
    ).status,
    401,
  );
});

test('a lookup outage is 503, not a bad token', async () => {
  const throwing = async () => {
    throw new Error('network');
  };
  const overloaded = async () => ({ ok: false, status: 503, json: async () => ({}) });
  const stalledBody = async () => ({
    ok: true,
    status: 200,
    json: async () => {
      throw new DOMException('timed out', 'TimeoutError');
    },
  });
  for (const fetchImpl of [throwing, overloaded, stalledBody]) {
    assert.deepEqual(
      await authorizeUid(request('Bearer t'), 'alice', { apiKey: 'k', fetchImpl }),
      { status: 503, error: 'Verification unavailable' },
    );
  }
  await assert.rejects(
    firebaseUidFromRequest(request('Bearer t'), { apiKey: 'k', fetchImpl: throwing }),
    VerificationUnavailable,
  );
});

test('the lookup carries a timeout signal', async () => {
  let signal;
  const capture = async (_url, init) => {
    signal = init.signal;
    return {
      ok: true,
      status: 200,
      json: async () => ({ users: [{ localId: 'alice' }] }),
    };
  };
  await firebaseUidFromRequest(request('Bearer t'), { apiKey: 'k', fetchImpl: capture });
  assert.ok(signal instanceof AbortSignal);
});

test('a missing Firebase API key fails closed', async () => {
  const { fetchImpl } = lookupReturning('alice');
  assert.equal(
    (await authorizeUid(request('Bearer t'), 'alice', { apiKey: undefined, fetchImpl }))
      .status,
    401,
  );
});

test('a missing uid is a bad request', async () => {
  const { fetchImpl } = lookupReturning('alice');
  assert.equal(
    (await authorizeUid(request('Bearer t'), '', { apiKey: 'k', fetchImpl })).status,
    400,
  );
});

test('memories are capped in count and length', () => {
  assert.equal(boundedMemories(Array(MAX_MEMORIES + 1).fill('x')), null);
  assert.equal(boundedMemories([]), null);
  assert.equal(boundedMemories('not-an-array'), null);
  assert.equal(boundedMemories(['ok', { text: 'object' }]), null);
  assert.equal(boundedMemories(['   ']), null);

  const long = 'a'.repeat(MAX_MEMORY_CHARS + 500);
  assert.deepEqual(
    boundedMemories([' first ', '', long]).map((m) => m.length),
    [5, MAX_MEMORY_CHARS],
  );
  assert.equal(boundedMemories(Array(MAX_MEMORIES).fill('x')).length, MAX_MEMORIES);
});
