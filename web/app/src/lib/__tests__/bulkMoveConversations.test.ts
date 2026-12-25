import { afterEach, expect, it, vi } from 'vitest';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'test-token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));

import { bulkMoveConversationsToFolder } from '@/lib/api';
import { CACHE_TTL, cacheKeys, getCache, setCache } from '@/lib/cache';

afterEach(() => vi.unstubAllGlobals());

it('drops the cached lists and folder counts once conversations have moved', async () => {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json({})),
  );
  setCache(cacheKeys.conversations('work'), ['old'], CACHE_TTL.MEDIUM);
  setCache(cacheKeys.folders(), ['old'], CACHE_TTL.MEDIUM);

  await bulkMoveConversationsToFolder('work', ['c1']);

  expect(getCache(cacheKeys.conversations('work'))).toBeNull();
  expect(getCache(cacheKeys.folders())).toBeNull();
});
