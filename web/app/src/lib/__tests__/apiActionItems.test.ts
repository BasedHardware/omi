import { afterEach, describe, expect, it, vi } from 'vitest';
import { deleteActionItemsBatch } from '@/lib/api';
import { invalidationPatterns, onCacheInvalidation } from '@/lib/cache';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'test-token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => 'test-device' }));

const ids = Array.from({ length: 1001 }, (_, i) => String(i));
const success = (deleted: string[]) =>
  Response.json({ status: 'Ok', deleted_ids: deleted, deleted_count: deleted.length });

describe('batch action-item deletion', () => {
  afterEach(() => vi.restoreAllMocks());

  it('sends distinct IDs sequentially and invalidates once after the final batch', async () => {
    const invalidated = vi.fn();
    const unsubscribe = onCacheInvalidation(invalidated);
    let active = 0;
    const batches: string[][] = [];
    const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async (url, init) => {
      expect(url).toBe('/api/proxy/v1/action-items/batch-delete');
      expect(init?.method).toBe('POST');
      expect(invalidated).not.toHaveBeenCalled();
      expect(++active).toBe(1);
      const batch = JSON.parse(init?.body as string).ids;
      batches.push(batch);
      await Promise.resolve();
      active--;
      return success(batch);
    });
    try {
      await deleteActionItemsBatch([]);
      expect(fetch).not.toHaveBeenCalled();
      await deleteActionItemsBatch([...ids, ids[0]]);
      expect(batches.map((batch) => batch.length)).toEqual([499, 499, 3]);
      expect(batches.flat()).toEqual(ids);
      expect(invalidated).toHaveBeenCalledTimes(1);
      expect(invalidated).toHaveBeenCalledWith(invalidationPatterns.actionItems);
    } finally {
      unsubscribe();
    }
  });

  it.each([402, 500, 200])(
    'stops and refreshes once on an uncertain or refused batch (%i)',
    async (status) => {
      vi.spyOn(console, 'error').mockImplementation(() => {});
      const invalidated = vi.fn();
      const unsubscribe = onCacheInvalidation(invalidated);
      const fetch = vi
        .spyOn(globalThis, 'fetch')
        .mockResolvedValueOnce(success(ids.slice(0, 499)))
        .mockResolvedValueOnce(
          status === 200 ? success(['unrelated']) : new Response('{}', { status }),
        );
      try {
        await expect(deleteActionItemsBatch(ids)).rejects.toThrow();
        expect(fetch).toHaveBeenCalledTimes(2);
        expect(invalidated).toHaveBeenCalledTimes(1);
      } finally {
        unsubscribe();
      }
    },
  );
});
