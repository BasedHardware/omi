import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { createMemory, deleteMemory } from '@/lib/api';
import { useMemories } from './useMemories';

const mocks = vi.hoisted(() => ({
  getMemoriesPage: vi.fn(),
  getCache: vi.fn(),
  setCache: vi.fn(),
  updateCache: vi.fn(),
  deleteCachePattern: vi.fn(),
  invalidateMemoryCache: vi.fn(),
  cacheEntries: new Map<string, { data: unknown; isStale: boolean }>(),
  invalidationListeners: new Set<(pattern: string) => void>(),
  authUser: { uid: 'owner-a' } as { uid: string } | null,
  authLoading: false,
  backendScope: 'https://backend-a',
  getCachedMemories: vi.fn(async (_scope?: unknown): Promise<unknown[] | null> => null),
  cacheMemories: vi.fn(async (_memories?: unknown, _scope?: unknown) => {}),
}));

vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: mocks.authUser, loading: mocks.authLoading }),
}));

vi.mock('@/lib/api', () => ({
  getMemoriesPage: mocks.getMemoriesPage,
  createMemory: vi.fn(),
  updateMemoryContent: vi.fn(),
  updateMemoryVisibility: vi.fn(),
  deleteMemory: vi.fn(),
  deleteMemoriesBatch: vi.fn(),
  reviewMemory: vi.fn(),
}));

vi.mock('@/lib/cache', () => ({
  cacheSession: () => () => true,
  getCache: mocks.getCache,
  setCache: mocks.setCache,
  updateCache: mocks.updateCache,
  deleteCachePattern: mocks.deleteCachePattern,
  onCacheInvalidation: (listener: (pattern: string) => void) => {
    mocks.invalidationListeners.add(listener);
    return () => mocks.invalidationListeners.delete(listener);
  },
  invalidationPatterns: { memories: 'memories' },
  CACHE_TTL: { MEDIUM: 300000 },
  getMemoryBackendScope: () => mocks.backendScope,
  memoryCacheScopeKey: (scope: { ownerId: string; backendScope: string }) =>
    `${scope.ownerId}|${scope.backendScope}`,
  cacheKeys: {
    memories: (categories: string[], scope?: { ownerId: string; backendScope: string }) =>
      `memories:${scope ? `${scope.ownerId}|${scope.backendScope}` : 'unscoped'}:${
        categories.join(',') || 'all'
      }`,
  },
}));

vi.mock('@/lib/indexeddb', () => ({
  getCachedMemories: mocks.getCachedMemories,
  cacheMemories: mocks.cacheMemories,
  invalidateCache: mocks.invalidateMemoryCache,
}));

function page(content = 'A useful memory') {
  return {
    memories: [
      {
        id: `memory-${content}`,
        uid: mocks.authUser?.uid ?? 'signed-out',
        content,
        created_at: '2026-09-12T00:00:00.000Z',
        updated_at: '2026-09-12T00:00:00.000Z',
      },
    ],
    nextCursor: null,
    truncated: false,
  };
}

describe('useMemories standard list and cache scope', () => {
  beforeEach(() => {
    mocks.authUser = { uid: 'owner-a' };
    mocks.authLoading = false;
    mocks.backendScope = 'https://backend-a';
    mocks.cacheEntries.clear();
    mocks.invalidationListeners.clear();
    mocks.getCache.mockImplementation(
      (key: string) => mocks.cacheEntries.get(key) ?? null,
    );
    mocks.setCache.mockImplementation((key: string, data: unknown) => {
      mocks.cacheEntries.set(key, { data, isStale: false });
    });
    mocks.updateCache.mockReset();
    mocks.deleteCachePattern.mockReset();
    mocks.invalidateMemoryCache.mockReset();
    mocks.getCachedMemories.mockReset();
    mocks.getCachedMemories.mockResolvedValue(null);
    mocks.cacheMemories.mockReset();
    mocks.cacheMemories.mockResolvedValue(undefined);
    mocks.getMemoriesPage.mockReset();
    vi.mocked(deleteMemory).mockReset();
  });

  it('fetches the standard memory list without a belief view', async () => {
    mocks.getMemoriesPage.mockResolvedValueOnce(page());
    const { result } = renderHook(() => useMemories({ limit: 25 }));

    await waitFor(() => expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(1));

    expect(mocks.getMemoriesPage.mock.calls[0][0]).toMatchObject({
      limit: 25,
      offset: 0,
      includeOwnSensitive: true,
    });
    expect(mocks.getMemoriesPage.mock.calls[0][0]).not.toHaveProperty('view');
    expect(result.current.memories[0]?.content).toBe('A useful memory');
    expect(result.current).not.toHaveProperty('beliefEnabled');
  });

  it('does not show owner A after sign-out and loads owner B without a reload', async () => {
    mocks.getMemoriesPage.mockImplementation(async () =>
      page(mocks.authUser?.uid === 'owner-a' ? 'Owner A memory' : 'Owner B memory'),
    );
    const { result, rerender } = renderHook(() => useMemories({ limit: 25 }));
    await waitFor(() =>
      expect(result.current.memories[0]?.content).toBe('Owner A memory'),
    );

    act(() => {
      mocks.authUser = null;
      rerender();
    });
    expect(result.current.memories).toEqual([]);

    act(() => {
      mocks.authUser = { uid: 'owner-b' };
      rerender();
    });
    await waitFor(() =>
      expect(result.current.memories[0]?.content).toBe('Owner B memory'),
    );

    const scopesRead = mocks.getCachedMemories.mock.calls.map((call) => call[0]);
    expect(scopesRead).toEqual(
      expect.arrayContaining([
        { ownerId: 'owner-a', backendScope: 'https://backend-a' },
        { ownerId: 'owner-b', backendScope: 'https://backend-a' },
      ]),
    );
    expect(
      mocks.getCache.mock.calls.every(([key]) => !String(key).includes('unscoped')),
    ).toBe(true);
  });

  it('separates a backend change from the existing owner cache', async () => {
    mocks.getMemoriesPage.mockImplementation(async () =>
      page(
        mocks.backendScope.endsWith('backend-a')
          ? 'Backend A memory'
          : 'Backend B memory',
      ),
    );
    const { result, rerender } = renderHook(() => useMemories({ limit: 25 }));
    await waitFor(() =>
      expect(result.current.memories[0]?.content).toBe('Backend A memory'),
    );

    act(() => {
      mocks.backendScope = 'https://backend-b';
      rerender();
    });
    await waitFor(() =>
      expect(result.current.memories[0]?.content).toBe('Backend B memory'),
    );

    const cacheKeys = mocks.getCache.mock.calls.map(([key]) => String(key));
    expect(cacheKeys.some((key) => key.includes('https://backend-a'))).toBe(true);
    expect(cacheKeys.some((key) => key.includes('https://backend-b'))).toBe(true);
  });

  it('keeps pagination enabled when changing category filters', async () => {
    mocks.getMemoriesPage.mockResolvedValue({
      ...page(),
      nextCursor: 'next-page',
    });
    const { result } = renderHook(() => useMemories({ limit: 25 }));
    await waitFor(() => expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(result.current.loading).toBe(false));
    act(() => result.current.setCategories(['manual']));
    await waitFor(() => expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(2));
    expect(mocks.getMemoriesPage.mock.calls[1][0]).toMatchObject({
      categories: ['manual'],
      offset: 0,
    });
    expect(result.current.hasMore).toBe(true);
  });

  it('clears an earlier fetch error when a cached category is shown', async () => {
    mocks.getMemoriesPage.mockResolvedValueOnce(page('All memories'));
    const { result } = renderHook(() => useMemories({ limit: 25 }));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.memories[0]?.content).toBe('All memories');

    // The next category's first page fails, which shows the error banner.
    mocks.getMemoriesPage.mockRejectedValueOnce(new Error('Network error'));
    act(() => result.current.setCategories(['manual']));
    await waitFor(() => expect(result.current.error).toBe('Network error'));

    // The full list is still cached and fresh, so it comes back without a request.
    act(() => result.current.setCategories([]));
    expect(result.current.memories[0]?.content).toBe('All memories');
    expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBeNull();
  });

  it('drops a memory deleted while the first page is in flight', async () => {
    const row = {
      id: 'memory-A',
      uid: 'owner-a',
      content: 'deleted during load',
      created_at: '2026-09-12T00:00:00.000Z',
      updated_at: '2026-09-12T00:00:00.000Z',
    };
    mocks.getCachedMemories.mockResolvedValue([row]);
    let resolvePage!: (value: {
      memories: (typeof row)[];
      nextCursor: null;
      truncated: false;
    }) => void;
    const deferred = new Promise<Parameters<typeof resolvePage>[0]>((resolve) => {
      resolvePage = resolve;
    });
    mocks.getMemoriesPage.mockResolvedValue({
      memories: [],
      nextCursor: null,
      truncated: false,
    });
    mocks.getMemoriesPage.mockImplementationOnce(() => deferred);
    vi.mocked(deleteMemory).mockImplementation(async () => {
      mocks.invalidationListeners.forEach((listener) => listener('memories'));
      resolvePage({ memories: [row], nextCursor: null, truncated: false });
      await Promise.resolve();
      await Promise.resolve();
    });

    const { result } = renderHook(() => useMemories({ limit: 25 }));
    await waitFor(() =>
      expect(result.current.memories.map((m) => m.id)).toContain('memory-A'),
    );
    mocks.setCache.mockClear();
    mocks.cacheMemories.mockClear();

    await act(async () => {
      await result.current.removeMemory('memory-A');
    });

    // The second read is the queued refresh, drained once the first fetch went idle.
    await waitFor(() => expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(2));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.memories.map((m) => m.id)).not.toContain('memory-A');
    expect(mocks.cacheMemories).toHaveBeenCalled();
    for (const call of mocks.setCache.mock.calls) {
      const stored = call[1] as { memories: { id: string }[] };
      expect(stored.memories.map((m) => m.id)).not.toContain('memory-A');
    }
    for (const call of mocks.cacheMemories.mock.calls) {
      expect((call[0] as unknown as { id: string }[]).map((m) => m.id)).not.toContain(
        'memory-A',
      );
    }
  });

  describe('owner-only rows', () => {
    const own = {
      id: 'own',
      uid: 'owner-a',
      content: 'Allergic to penicillin',
      created_at: '2026-09-12T00:00:00.000Z',
      updated_at: '2026-09-12T00:00:00.000Z',
      owner_only: true,
    };
    const withOwn = (nextCursor: string | null = null) => {
      const plain = page();
      return { ...plain, memories: [...plain.memories, own], nextCursor };
    };
    const ids = (rows: { id: string }[]) => rows.map((m) => m.id);
    const saved = () => [...mocks.cacheEntries.values()].map((entry) => entry.data);

    beforeEach(() => {
      mocks.updateCache.mockImplementation(
        (key: string, updater: (data: unknown) => unknown) => {
          const entry = mocks.cacheEntries.get(key);
          if (entry) entry.data = updater(entry.data);
        },
      );
    });

    it('are shown in the open list and never saved, on any page or after an edit', async () => {
      mocks.getMemoriesPage.mockResolvedValueOnce(withOwn('next'));
      const { result } = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(ids(result.current.memories)).toContain('own'));
      expect(JSON.stringify(saved())).not.toContain('penicillin');

      mocks.getMemoriesPage.mockResolvedValueOnce({
        ...page('Second page'),
        memories: [...page('Second page').memories, { ...own, id: 'own-2' }],
      });
      await act(() => result.current.loadMore());
      expect(ids(result.current.memories)).toContain('own-2');
      expect(JSON.stringify(saved())).toContain('Second page');

      vi.mocked(createMemory).mockResolvedValueOnce({ ...own, id: 'new' } as never);
      await act(async () => void (await result.current.addMemory('Allergic to latex')));
      await act(async () => void (await result.current.editMemory('own', 'penicillin!')));
      expect(ids(result.current.memories)).toContain('new');
      expect(JSON.stringify(saved())).not.toContain('penicillin');
    });

    it('come back from the server, not the saved list, when the list opens again', async () => {
      mocks.getMemoriesPage.mockResolvedValueOnce(withOwn());
      const first = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(first.result.current.loading).toBe(false));
      first.unmount();

      mocks.getMemoriesPage.mockResolvedValueOnce(withOwn());
      const second = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(ids(second.result.current.memories)).toContain('own'));
      second.unmount();

      // The switch is off now: the server sends no such row, and none is left behind.
      mocks.getMemoriesPage.mockResolvedValueOnce(page());
      const third = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(mocks.getMemoriesPage).toHaveBeenCalledTimes(3));
      await waitFor(() => expect(third.result.current.loading).toBe(false));
      expect(ids(third.result.current.memories)).toEqual(['memory-A useful memory']);
    });

    it('are asked for again when the saved list was filled without them', async () => {
      mocks.getCachedMemories.mockResolvedValue(page().memories);
      mocks.getMemoriesPage.mockReturnValueOnce(new Promise(() => {}));
      const first = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(first.result.current.memories).toHaveLength(1));
      first.unmount();

      mocks.getMemoriesPage.mockResolvedValueOnce(withOwn());
      const second = renderHook(() => useMemories({ limit: 25 }));
      await waitFor(() => expect(ids(second.result.current.memories)).toContain('own'));
    });
  });
});
