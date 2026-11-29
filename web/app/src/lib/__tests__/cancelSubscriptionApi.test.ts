import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/firebase', () => ({
  getIdToken: vi.fn(async () => 'test-token'),
}));

vi.mock('@/lib/clientDevice', () => ({
  getWebDeviceIdHash: vi.fn(async () => 'test-device'),
}));

import { cancelSubscription } from '@/lib/api';

afterEach(() => {
  vi.unstubAllGlobals();
});

function respond(status: number, body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(
      async () =>
        new Response(JSON.stringify(body), {
          status,
          headers: { 'content-type': 'application/json' },
        }),
    ),
  );
}

describe('cancelSubscription', () => {
  it('returns the server body for a recorded cancellation', async () => {
    respond(200, { status: 'ok', message: 'Subscription scheduled for cancellation.' });
    expect(await cancelSubscription()).toEqual({
      status: 'ok',
      message: 'Subscription scheduled for cancellation.',
    });
    expect(vi.mocked(fetch).mock.calls[0][1]?.method).toBe('DELETE');
  });

  it('carries the server refusal sentence instead of dropping it', async () => {
    respond(409, {
      detail: 'This plan was prepaid with a code and has no renewal to cancel.',
    });
    expect(await cancelSubscription()).toEqual({
      status: 'error',
      message: 'This plan was prepaid with a code and has no renewal to cancel.',
    });
  });

  it('returns null when the failure has no sentence to show', async () => {
    respond(500, { detail: { state: 'unknown' } });
    expect(await cancelSubscription()).toBeNull();
  });
});
