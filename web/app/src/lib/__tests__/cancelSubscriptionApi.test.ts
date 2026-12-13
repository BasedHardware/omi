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
    const detail =
      "Your prepaid plan ends on its own and nothing will be charged. It can't be changed until it ends.";
    respond(409, {
      detail,
    });
    expect(await cancelSubscription()).toEqual({
      status: 'error',
      message: detail,
    });
  });

  it.each([
    [400, "No such subscription: 'sub_synthetic'"],
    [500, "No such subscription: 'sub_synthetic'"],
    [500, 'No active Stripe subscription found.'],
    [500, { state: 'unknown' }],
  ])(
    'uses the generic error when HTTP %s has no recognized customer refusal',
    async (status, detail) => {
      respond(status, { detail });
      expect(await cancelSubscription()).toBeNull();
    },
  );
});
