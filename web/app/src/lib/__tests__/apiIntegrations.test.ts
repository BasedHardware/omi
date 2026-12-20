// Integration status must preserve server availability, including legacy responses and read failures.
// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { getIntegrations } from '@/lib/api';

vi.mock('@/lib/firebase', () => ({ getIdToken: vi.fn(async () => 'test-token') }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

function mockStatus(gmail: Record<string, unknown>) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      const appKey = url.split('/').pop();
      return new Response(
        JSON.stringify({
          app_key: appKey,
          connected: false,
          ...(appKey === 'gmail' ? gmail : {}),
        }),
        { headers: { 'Content-Type': 'application/json' } },
      );
    }),
  );
}

describe('integration availability', () => {
  it('marks unavailable Gmail as coming soon without disabling Google Calendar', async () => {
    mockStatus({ available: false });
    const integrations = await getIntegrations();
    expect(integrations.find(({ id }) => id === 'gmail')).toMatchObject({
      connected: false,
      coming_soon: true,
    });
    expect(integrations.find(({ id }) => id === 'google_calendar')).toMatchObject({
      coming_soon: false,
    });
  });

  it.each([undefined, null, true])(
    'preserves existing Gmail grants with availability %s',
    async (available) => {
      mockStatus({ connected: true, available });
      const gmail = (await getIntegrations()).find(({ id }) => id === 'gmail');
      expect(gmail).toMatchObject({ connected: true, coming_soon: false });
    },
  );

  it('does not convert a failed availability read into an available disconnected service', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('Unavailable', { status: 503 })),
    );
    await expect(getIntegrations()).rejects.toThrow();
  });
});
