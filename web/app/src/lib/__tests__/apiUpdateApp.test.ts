// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { updateApp } from '@/lib/api';

vi.mock('@/lib/firebase', () => ({ getIdToken: vi.fn(async () => 'test-token') }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('updateApp', () => {
  it.each([
    [
      409,
      '{"detail":"Reload, or write a different one."}',
      'Reload, or write a different one.',
    ],
    [409, '{"detail":[{"msg":"bad"}]}', 'Failed to update app: 409'],
    [409, 'null', 'Failed to update app: 409'],
    [409, 'not json', 'Failed to update app: 409'],
    [500, '{"detail":"Internal"}', 'Failed to update app: 500'],
  ])('status %s with body %s says %s', async (status, body, message) => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { status })));

    await expect(updateApp('app-1', { name: 'Ada' })).rejects.toThrow(new Error(message));
  });
});
