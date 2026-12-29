import { useEffect } from 'react';
import { act, renderHook, waitFor } from '@testing-library/react';
import {
  conversationsForSurface,
  isConversationProcessing,
} from '@/lib/conversationHome';
import { useActivityFailures } from '@/hooks/useActivityFailures';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  clearAllCache,
  getCache,
  invalidateCache,
  invalidationPatterns,
  setCache,
  setCacheOwner,
  cacheKeys,
  CACHE_TTL,
} from '@/lib/cache';

vi.mock('@/lib/api', () => ({
  getConversations: vi.fn(),
  getLiveRecordingPreview: vi.fn(),
}));

const { getConversations, getLiveRecordingPreview } = await import('@/lib/api');
const { useConversations } = await import('@/hooks/useConversations');
const { useLiveRecordingPreview } = await import('@/hooks/useLiveRecordingPreview');

function page(offset: number, limit: number) {
  return Array.from({ length: limit }, (_, index) => {
    const n = offset + index;
    return {
      id: `c${n}`,
      created_at: new Date(Date.UTC(2026, 8, 1) - n * 60_000).toISOString(),
      status: 'completed',
    };
  });
}

const WORK = [{ id: 'w1', created_at: '2026-09-02T00:00:00.000Z', status: 'completed' }];

type Filters = { folderId?: string };

function renderConversations(initialProps: Filters) {
  return renderHook(
    ({ folderId }: Filters) => useConversations({ limit: 50, folderId }),
    { initialProps },
  );
}

function ids(conversations: { id: string }[]) {
  return conversations.map((c) => c.id);
}

// The work folder answers at once; a request for All waits until the test answers it.
function holdAllRequests() {
  let answer: (conversations: unknown) => void = () => {};
  vi.mocked(getConversations).mockImplementation((params) =>
    params?.folderId === 'work'
      ? (Promise.resolve(WORK) as never)
      : (new Promise((resolve) => {
          answer = resolve;
        }) as never),
  );
  return (conversations: unknown) => answer(conversations);
}

beforeEach(() => {
  vi.clearAllMocks();
  clearAllCache();
  vi.mocked(getConversations).mockImplementation(
    async (params) => page(params?.offset ?? 0, params?.limit ?? 50) as never,
  );
});

afterEach(() => {
  vi.useRealTimers();
});

describe('useConversations', () => {
  it('does not add page one twice to a list saved before offset meant the next page', async () => {
    setCache(
      cacheKeys.conversations(),
      { conversations: page(0, 50), offset: 0, hasMore: true },
      CACHE_TTL.MEDIUM,
    );
    const { result } = renderHook(() => useConversations({ limit: 50 }));
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(async () => result.current.loadMore());
    expect(ids(result.current.conversations)).toEqual(ids(page(0, 100)));
  });

  it('restarts processing without home_step and immediately removes the Activity failure', async () => {
    const failed = { ...page(0, 1)[0], status: 'processing', home_step: 'failed' };
    vi.mocked(getConversations).mockResolvedValueOnce([failed] as never);
    const empty: import('@/types/conversation').Conversation[] = [];
    const { result, unmount } = renderHook(() => {
      const list = useConversations({ limit: 50 });
      const activity = useActivityFailures(list.conversations, empty, 'owner');
      return { ...list, failures: activity.failures };
    });
    await waitFor(() => expect(result.current.failures).toHaveLength(1));
    // The retry endpoint omits the list-only home_step field.
    const processing = {
      ...page(0, 1)[0],
      status: 'processing',
    } as import('@/types/conversation').Conversation;
    act(() => result.current.updateConversation(processing.id, processing));
    expect(result.current.conversations[0].home_step).toBeUndefined();
    expect(isConversationProcessing(result.current.conversations[0])).toBe(true);
    expect(result.current.failures).toEqual([]);
    expect(conversationsForSurface(result.current.conversations, false, true)).toEqual([
      processing,
    ]);
    vi.mocked(getConversations).mockRejectedValueOnce(new Error('offline'));
    await act(async () => result.current.refresh());
    expect(result.current.failures).toEqual([]);
    unmount();
    const remounted = renderConversations({});
    expect(remounted.result.current.conversations[0]).toEqual(processing);
  });

  it('says whether a refresh got an answer, also when it waits for a read in flight', async () => {
    const { result } = renderConversations({});
    await waitFor(() => expect(result.current.loading).toBe(false));
    const read = async () => {
      let answers: boolean[] = [];
      await act(async () => {
        answers = await Promise.all([result.current.refresh(), result.current.refresh()]);
      });
      return answers;
    };
    expect(await read()).toEqual([true, true]);
    vi.mocked(getConversations)
      .mockRejectedValueOnce(new Error('offline'))
      .mockRejectedValueOnce(new Error('offline'));
    expect(await read()).toEqual([false, false]);
  });

  it('does not let a pre-retry refresh resurrect a completed Activity row', async () => {
    const failed = { ...page(0, 1)[0], status: 'processing', home_step: 'failed' };
    vi.mocked(getConversations).mockResolvedValueOnce([failed] as never);
    const { result } = renderConversations({});
    await waitFor(() =>
      expect(result.current.conversations[0]?.home_step).toBe('failed'),
    );
    let finish!: (rows: never) => void;
    vi.mocked(getConversations).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    let pending!: Promise<boolean>;
    act(() => {
      pending = result.current.refresh();
    });
    const completed = {
      ...result.current.conversations[0],
      status: 'completed',
      home_step: 'done',
    } as import('@/types/conversation').Conversation;
    act(() => result.current.updateConversation(completed.id, completed));
    await act(async () => {
      finish([failed] as never);
      await pending;
    });
    expect(result.current.conversations[0]).toEqual(completed);
  });

  it('applies retry completion immediately and keeps it through a failed refresh and cache remount', async () => {
    const failed = { ...page(0, 1)[0], status: 'processing', home_step: 'failed' };
    vi.mocked(getConversations).mockResolvedValueOnce([failed] as never);
    const { result, unmount } = renderConversations({});
    await waitFor(() =>
      expect(result.current.conversations[0]?.home_step).toBe('failed'),
    );
    const completed = {
      ...result.current.conversations[0],
      status: 'completed',
      home_step: 'done',
    } as import('@/types/conversation').Conversation;
    act(() => result.current.updateConversation(completed.id, completed));
    expect(result.current.conversations[0]).toEqual(completed);
    vi.mocked(getConversations).mockRejectedValueOnce(new Error('offline'));
    await act(async () => result.current.refresh());
    expect(result.current.conversations[0]).toEqual(completed);
    unmount();
    const remounted = renderConversations({});
    expect(remounted.result.current.conversations[0]).toEqual(completed);
  });

  it('keeps a failed cached page openable without unsolicited pagination', async () => {
    setCache(
      cacheKeys.conversations(),
      {
        conversations: page(0, 50).map((c) => ({
          ...c,
          status: 'processing',
          home_step: 'failed',
        })),
        nextOffset: 50,
        hasMore: true,
      },
      CACHE_TTL.MEDIUM,
    );
    const { result } = renderHook(() => useConversations({ limit: 50 }));
    expect(result.current.conversations).toHaveLength(50);
    expect(ids(result.current.conversations)).toContain('c0');
    await act(async () => {});
    expect(getConversations).not.toHaveBeenCalled();
  });

  it('does not page a new cached filter using a failed previous list', async () => {
    setCache(
      cacheKeys.conversations(),
      {
        conversations: page(0, 50).map((c) => ({
          ...c,
          status: 'processing',
          home_step: 'failed',
        })),
        nextOffset: 50,
        hasMore: true,
      },
      CACHE_TTL.MEDIUM,
    );
    setCache(
      cacheKeys.conversations('work'),
      {
        conversations: WORK,
        nextOffset: 1,
        hasMore: false,
      },
      CACHE_TTL.MEDIUM,
    );
    const { result, rerender } = renderHook(
      ({ enabled, folderId }: { enabled: boolean; folderId?: string }) =>
        useConversations({ enabled, folderId }),
      { initialProps: { enabled: false, folderId: undefined as string | undefined } },
    );
    rerender({ enabled: true, folderId: 'work' });
    expect(ids(result.current.conversations)).toEqual(['w1']);
    await act(async () => {});
    expect(getConversations).not.toHaveBeenCalled();
  });

  it('keeps failed projections in the feed and date groups, including cached pages', async () => {
    vi.mocked(getConversations).mockResolvedValueOnce([
      { ...page(0, 1)[0], status: 'processing', home_step: 'failed' },
      ...page(1, 1),
    ] as never);
    const first = renderHook(() => useConversations());
    await waitFor(() => expect(first.result.current.loading).toBe(false));
    expect(ids(first.result.current.conversations)).toEqual(['c0', 'c1']);
    expect(
      Object.values(first.result.current.groupedConversations)
        .flat()
        .map((c) => c.id),
    ).toEqual(['c0', 'c1']);
    first.unmount();
    const cached = renderHook(() => useConversations());
    expect(ids(cached.result.current.conversations)).toEqual(['c0', 'c1']);
    expect(getConversations).toHaveBeenCalledTimes(1);
  });

  it('pages normally after a failed page without changing offsets', async () => {
    vi.mocked(getConversations).mockResolvedValueOnce(
      page(0, 50).map((c) => ({
        ...c,
        status: 'processing',
        home_step: 'failed',
      })) as never,
    );
    const { result } = renderHook(() => useConversations({ limit: 50 }));
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));
    expect(getConversations).toHaveBeenCalledTimes(1);
    await act(async () => {
      await result.current.loadMore();
    });
    expect(vi.mocked(getConversations).mock.calls.at(-1)![0]?.offset).toBe(50);
    expect(result.current.conversations).toHaveLength(100);
    expect(ids(result.current.conversations)).toContain('c0');
    expect(ids(result.current.conversations)).toContain('c50');
  });

  it('follows the server past hidden rows instead of counting what it can see', async () => {
    vi.mocked(getConversations)
      .mockImplementationOnce(async (params) => {
        params?.onPage?.({ storageRows: 200, hasMore: true, truncated: false });
        return page(0, 3) as never;
      })
      .mockImplementationOnce(async (params) => {
        params?.onPage?.({ storageRows: 7, hasMore: false, truncated: false });
        return page(200, 5) as never;
      });
    const { result } = renderHook(() => useConversations({ limit: 50 }));
    await waitFor(() => expect(result.current.conversations).toHaveLength(3));
    expect(result.current.hasMore).toBe(true);
    await act(async () => {
      await result.current.loadMore();
    });
    expect(vi.mocked(getConversations).mock.calls.at(-1)![0]?.offset).toBe(200);
    expect(result.current.conversations).toHaveLength(8);
    expect(result.current.hasMore).toBe(false);
  });

  describe('when the server stops early', () => {
    const cutShort = (rows: unknown[], storageRows = rows.length) =>
      vi.mocked(getConversations).mockImplementationOnce(async (params) => {
        params?.onPage?.({ storageRows, hasMore: true, truncated: true });
        return rows as never;
      });

    it('keeps the loaded conversations and adds the new ones', async () => {
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(50));
      cutShort(page(-2, 10));
      await act(() => result.current.refresh());
      expect(ids(result.current.conversations)).toEqual(ids(page(-2, 52) as never));
      expect(result.current.hasMore).toBe(true);
    });

    // Four conversations in the account. `stored` is what the server still has.
    const [a, b, c, d] = page(0, 4);
    let stored = [a, b, c, d];
    const saved = () =>
      getCache<{ conversations: { id: string }[]; nextOffset: number }>(
        cacheKeys.conversations(),
      )?.data;
    async function openAll() {
      stored = [a, b, c, d];
      vi.mocked(getConversations).mockImplementation(async (params) => {
        const rows = stored.slice(params?.offset ?? 0);
        params?.onPage?.({ storageRows: rows.length, hasMore: false, truncated: false });
        return rows as never;
      });
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(4));
      expect(result.current.hasMore).toBe(false);
      return result;
    }

    it('takes a deleted conversation off the screen and out of every saved list', async () => {
      const result = await openAll();
      setCache(
        cacheKeys.conversations('work'),
        { conversations: [c], nextOffset: 1, hasMore: false },
        CACHE_TTL.MEDIUM,
      );
      stored = [a, b, d];
      act(() => result.current.removeConversations(['c2']));
      expect(ids(saved()!.conversations)).toEqual(['c0', 'c1', 'c3']);
      expect(getCache(cacheKeys.conversations('work'))).toBeNull();

      cutShort([a]);
      await act(() => result.current.refresh());
      expect(ids(result.current.conversations)).toEqual(['c0', 'c1', 'c3']);
    });

    it('does not take a deleted conversation back from an older answer', async () => {
      const result = await openAll();
      act(() => result.current.removeConversations(['c2']));
      await act(() => result.current.refresh());
      expect(ids(result.current.conversations)).toEqual(['c0', 'c1', 'c3']);
      expect(ids(saved()!.conversations)).toEqual(['c0', 'c1', 'c3']);
    });

    it('does nothing for a sign-in that has ended', async () => {
      const result = await openAll();
      const answer = Promise.withResolvers<never>();
      vi.mocked(getConversations).mockClear().mockReturnValueOnce(answer.promise);
      let first!: Promise<boolean>;
      let queued!: Promise<boolean>;
      act(() => {
        first = result.current.refresh();
        queued = result.current.refresh();
      });
      clearAllCache();
      act(() => {
        result.current.removeConversations(['c0']);
        result.current.updateConversation('c1', { starred: true });
      });
      await act(async () => {
        answer.resolve([d] as never);
        await Promise.all([first, queued]);
        await result.current.refresh();
      });
      expect(getConversations).toHaveBeenCalledTimes(1);
      expect(result.current.conversations).toEqual([a, b, c, d]);
      expect(saved()).toBeUndefined();
    });

    it('saves only the rows of the answer, and reads on from where it ended', async () => {
      const result = await openAll();
      // b went away elsewhere: the rows kept on screen hide that until the next page.
      stored = [a, c, d];
      cutShort([a]);
      await act(() => result.current.refresh());
      expect(ids(result.current.conversations)).toEqual(['c0', 'c1', 'c2', 'c3']);
      expect(ids(saved()!.conversations)).toEqual(['c0']);
      expect(saved()!.nextOffset).toBe(1);
      expect(result.current.hasMore).toBe(true);

      await act(() => result.current.loadMore());
      expect(vi.mocked(getConversations).mock.calls.at(-1)![0]?.offset).toBe(1);
      expect(ids(result.current.conversations)).toEqual(['c0', 'c2', 'c3']);
      expect(ids(saved()!.conversations)).toEqual(['c0', 'c2', 'c3']);
      expect(result.current.hasMore).toBe(false);
    });

    it('says so when the next page cannot get any further', async () => {
      const log = vi.spyOn(console, 'error').mockImplementation(() => {});
      const result = await openAll();
      cutShort([a]);
      await act(() => result.current.refresh());
      cutShort([]);
      await act(() => result.current.loadMore());
      expect(result.current.error).toBe('Failed to load conversations');
      expect(result.current.conversations).toHaveLength(4);
      log.mockRestore();
    });

    it('does not bring back a conversation that the returned rows skip', async () => {
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(50));
      cutShort(page(0, 10).filter((row) => row.id !== 'c3'));
      await act(() => result.current.refresh());
      expect(result.current.conversations).toHaveLength(49);
      expect(ids(result.current.conversations)).not.toContain('c3');
    });

    it('shows a short first page and still offers the rest', async () => {
      cutShort(page(0, 10));
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(10));
      expect(result.current.hasMore).toBe(true);
      await act(() => result.current.loadMore());
      expect(result.current.conversations).toHaveLength(60);
    });

    it('never calls an account empty when it could read nothing', async () => {
      const log = vi.spyOn(console, 'error').mockImplementation(() => {});
      cutShort([]);
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(result.current.error).toBe('Failed to load conversations');
      log.mockRestore();
    });
  });

  describe('when the first page holds only hidden rows', () => {
    // Pages 0..hidden-1 show nothing; the one after them ends the list with `rows`.
    function serve(hidden: number, rows: unknown[]) {
      vi.mocked(getConversations).mockImplementation(async (params) => {
        const hasMore = (params?.offset ?? 0) < hidden * 200;
        params?.onPage?.({ storageRows: 200, hasMore, truncated: false });
        return (hasMore ? [] : rows) as never;
      });
    }
    const offsets = () =>
      vi.mocked(getConversations).mock.calls.map(([params]) => params?.offset);

    it('loads on to the first conversation, and is never empty meanwhile', async () => {
      serve(2, page(400, 3));
      const shown: string[] = [];
      const { result } = renderHook(() => {
        const list = useConversations({ limit: 50 });
        if (!list.loading) shown.push(ids(list.conversations).join());
        return list;
      });
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(offsets()).toEqual([0, 200, 400]);
      expect(new Set(shown)).toEqual(new Set(['c400,c401,c402']));
      expect(result.current.hasMore).toBe(false);
    });

    it('says the list is empty only at the real end', async () => {
      serve(2, []);
      const { result } = renderHook(() => useConversations({ limit: 50 }));
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(offsets()).toEqual([0, 200, 400]);
      expect(result.current.error).toBeNull();
    });

    it('stops after ten pages and says the load failed', async () => {
      serve(1000, []);
      const log = vi.spyOn(console, 'error').mockImplementation(() => {});
      const { result } = renderHook(() => useConversations({ limit: 50 }));
      await waitFor(() => expect(result.current.loading).toBe(false));
      expect(getConversations).toHaveBeenCalledTimes(10);
      expect(result.current.error).toBe('Failed to load conversations');
      log.mockRestore();
    });
  });

  it.each([undefined, null, 'processing'])(
    'keeps legacy processing visible and polling for home_step=%s',
    async (home_step) => {
      vi.useFakeTimers();
      vi.mocked(getConversations).mockResolvedValue([
        { ...page(0, 1)[0], status: 'processing', home_step },
      ] as never);
      const { result } = renderHook(() => useConversations());
      await act(async () => {});
      expect(ids(result.current.conversations)).toEqual(['c0']);
      await act(async () => {
        await vi.advanceTimersByTimeAsync(5000);
      });
      expect(getConversations).toHaveBeenCalledTimes(2);
    },
  );

  it('stops polling when the server projects a processing row as failed', async () => {
    vi.useFakeTimers();
    const active = { ...page(0, 1)[0], status: 'processing' };
    vi.mocked(getConversations)
      .mockResolvedValueOnce([active] as never)
      .mockResolvedValue([{ ...active, home_step: 'failed' }] as never);
    const { result } = renderHook(() => useConversations());
    await act(async () => {});
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(ids(result.current.conversations)).toEqual(['c0']);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(getConversations).toHaveBeenCalledTimes(2);
  });

  it('does not start polling for failed processing rows', async () => {
    vi.useFakeTimers();
    vi.mocked(getConversations).mockResolvedValue([
      { ...page(0, 1)[0], status: 'processing', home_step: 'failed' },
    ] as never);
    const { result } = renderHook(() => useConversations());
    await act(async () => {});
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120000);
    });
    expect(ids(result.current.conversations)).toEqual(['c0']);
    expect(getConversations).toHaveBeenCalledTimes(1);
  });

  it('clears an earlier fetch error when a cached filter is shown', async () => {
    const { result, rerender } = renderHook(
      ({ folderId }: { folderId: string }) => useConversations({ limit: 50, folderId }),
      { initialProps: { folderId: 'home' } },
    );
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));

    // The next folder's first page fails, which shows the error banner.
    vi.mocked(getConversations).mockRejectedValueOnce(new Error('Network error'));
    rerender({ folderId: 'work' });
    await waitFor(() => expect(result.current.error).toBe('Network error'));

    // The first folder is still cached and fresh, so it comes back without a request.
    rerender({ folderId: 'home' });
    expect(result.current.conversations).toHaveLength(50);
    expect(getConversations).toHaveBeenCalledTimes(2);
    expect(result.current.error).toBeNull();
  });

  it('does not skip a page after the list is reloaded from the top', async () => {
    const { result } = renderHook(() => useConversations({ limit: 50 }));
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));

    await act(async () => {
      await result.current.loadMore();
    });
    expect(result.current.conversations).toHaveLength(100);

    act(() => {
      invalidateCache(invalidationPatterns.conversations);
    });
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));

    await act(async () => {
      await result.current.loadMore();
    });

    expect(vi.mocked(getConversations).mock.calls.at(-1)![0]).toMatchObject({
      offset: 50,
    });
    expect(result.current.conversations.map((c) => c.id)).toContain('c50');
  });

  describe('with two pages loaded', () => {
    const offsets = () =>
      vi.mocked(getConversations).mock.calls.map(([params]) => params?.offset);

    async function loadTwoPages() {
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(50));
      await act(() => result.current.loadMore());
      expect(result.current.conversations).toHaveLength(100);
      return result;
    }

    it('keeps the older page when only the newest one is read again', async () => {
      const result = await loadTwoPages();
      // A new conversation arrived, and c3 is gone from the newest page.
      vi.mocked(getConversations).mockResolvedValueOnce([
        ...page(-1, 50).filter((row) => row.id !== 'c3'),
        page(49, 1)[0],
      ] as never);
      await act(async () => {
        expect(await result.current.refreshNewest()).toBe(true);
      });
      const shown = ids(result.current.conversations);
      expect(shown).toHaveLength(100);
      expect(shown).toContain('c-1');
      expect(shown).not.toContain('c3');
      expect(shown.at(-1)).toBe('c99');

      // Nothing is skipped or shown twice on the way down.
      await act(() => result.current.loadMore());
      await act(() => result.current.loadMore());
      expect(offsets()).toEqual([0, 50, 0, 50, 100]);
      const all = ids(result.current.conversations);
      expect(all).toHaveLength(150);
      expect(new Set(all).size).toBe(150);
    });

    it('drops the older page when a full refresh and a newest read meet', async () => {
      for (const order of [
        ['refresh', 'refreshNewest'],
        ['refreshNewest', 'refresh'],
      ] as const) {
        clearAllCache();
        const result = await loadTwoPages();
        await act(() => Promise.all(order.map((read) => result.current[read]())));
        expect(result.current.conversations).toHaveLength(50);
      }
    });

    it('keeps the older page while a new conversation is processed', async () => {
      vi.useFakeTimers();
      vi.mocked(getConversations).mockImplementation(async (params) => {
        const rows = page(params?.offset ?? 0, 50);
        const busy = vi.mocked(getConversations).mock.calls.length < 4;
        if (!params?.offset && busy) rows[0].status = 'processing';
        return rows as never;
      });
      const { result } = renderConversations({});
      await act(async () => {});
      await act(() => result.current.loadMore());
      await act(async () => {
        await vi.advanceTimersByTimeAsync(60_000);
      });
      expect(result.current.conversations[0].status).toBe('completed');
      expect(result.current.conversations).toHaveLength(100);
    });

    it('keeps the older page when an open recording is missed once and comes back', async () => {
      vi.useFakeTimers();
      setCacheOwner('a');
      const open = {
        id: 'open',
        status: 'in_progress',
        tile_state: 'live',
        created_at: '2026-09-02T00:00:00Z',
        started_at: '2026-09-02T00:00:00Z',
        structured: { title: 'Party' },
      };
      const live = vi.mocked(getLiveRecordingPreview);
      live
        .mockResolvedValueOnce({ v3: true, conversation: open } as never)
        .mockResolvedValueOnce({ v3: true, conversation: null } as never)
        .mockResolvedValue({ v3: true, conversation: open } as never);
      const { result, unmount } = renderHook(() => {
        const list = useConversations({ limit: 50 });
        const { row } = useLiveRecordingPreview(
          'a',
          true,
          list.refreshNewest,
          list.conversations,
        );
        return { ...list, row };
      });
      await act(async () => {});
      await act(() => result.current.loadMore());
      expect(result.current.row?.id).toBe('open');

      for (const shown of [undefined, 'open']) {
        await act(async () => {
          await vi.advanceTimersByTimeAsync(60_000);
        });
        expect(result.current.row?.id).toBe(shown);
        expect(result.current.conversations).toHaveLength(100);
      }
      expect(offsets()).toEqual([0, 50, 0]);
      unmount();
      setCacheOwner(null);
    });
  });

  it('loads a folder picked while the previous list is still loading', async () => {
    const answerAll = holdAllRequests();
    const { result, rerender } = renderConversations({});

    rerender({ folderId: 'work' });
    await waitFor(() => expect(ids(result.current.conversations)).toEqual(['w1']));
    expect(vi.mocked(getConversations).mock.calls.at(-1)![0]).toMatchObject({
      folderId: 'work',
    });

    // All's first page answers last and must not replace the folder's list.
    await act(async () => {
      answerAll(page(0, 50));
    });
    expect(ids(result.current.conversations)).toEqual(['w1']);
    expect(result.current.loading).toBe(false);
  });

  it('keeps a cached folder when the list it left for answers late', async () => {
    const answerAll = holdAllRequests();
    const { result, rerender } = renderConversations({ folderId: 'work' });
    await waitFor(() => expect(ids(result.current.conversations)).toEqual(['w1']));

    // Open All, whose first page is still loading, then go back to the cached folder.
    rerender({});
    rerender({ folderId: 'work' });
    expect(ids(result.current.conversations)).toEqual(['w1']);

    await act(async () => {
      answerAll(page(0, 50));
    });
    expect(ids(result.current.conversations)).toEqual(['w1']);
  });

  it('ignores a refresh started for a folder that is no longer shown', async () => {
    vi.mocked(getConversations).mockImplementation(
      async (params) => (params?.folderId === 'work' ? WORK : page(0, 50)) as never,
    );
    const { result, rerender } = renderConversations({ folderId: 'work' });
    await waitFor(() => expect(ids(result.current.conversations)).toEqual(['w1']));
    // Captured while the folder was shown, as by a handler that refreshes after an
    // await: deleting the folder being viewed switches to All before it refreshes.
    const refreshWork = result.current.refresh;

    rerender({});
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));

    await act(async () => {
      await refreshWork();
    });

    expect(result.current.conversations).toHaveLength(50);
    expect(result.current.loading).toBe(false);
    expect(getConversations).toHaveBeenCalledTimes(2);
  });

  it("clears the previous filter's conversations when switching to an uncached filter", async () => {
    const { result, rerender } = renderHook(
      ({ folderId }: { folderId: string }) => useConversations({ limit: 50, folderId }),
      { initialProps: { folderId: 'home' } },
    );
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));

    let rejectWork!: (error: Error) => void;
    vi.mocked(getConversations).mockImplementationOnce(
      () =>
        new Promise((_, reject) => {
          rejectWork = reject;
        }) as never,
    );

    rerender({ folderId: 'work' });
    expect(result.current.conversations).toEqual([]);
    expect(result.current.loading).toBe(true);

    await act(async () => {
      rejectWork(new Error('Network error'));
    });

    expect(result.current.error).toBe('Network error');
    expect(result.current.conversations).toEqual([]);
  });

  describe('while a list is loading', () => {
    // Every request waits until the test answers it, in any order.
    function holdRequests() {
      const requests: {
        params: Parameters<typeof getConversations>[0];
        answer: (rows: unknown) => void;
        fail: (error: Error) => void;
      }[] = [];
      vi.mocked(getConversations).mockImplementation(
        (params) =>
          new Promise((resolve, reject) => {
            requests.push({ params, answer: resolve as never, fail: reject });
          }) as never,
      );
      return requests;
    }

    it('drops the first request for a folder that was left and opened again', async () => {
      const requests = holdRequests();
      const { result, rerender } = renderConversations({ folderId: 'home' });
      rerender({ folderId: 'work' });
      rerender({ folderId: 'home' });
      expect(requests.map(({ params }) => params?.folderId)).toEqual([
        'home',
        'work',
        'home',
      ]);

      // Neither its answer nor its end belongs to the request that is still running.
      await act(async () => requests[0].answer(page(0, 1)));
      expect(result.current.conversations).toEqual([]);
      expect(result.current.loading).toBe(true);
      await act(async () => requests[2].answer(page(5, 2)));
      expect(ids(result.current.conversations)).toEqual(['c5', 'c6']);
      expect(result.current.loading).toBe(false);
    });

    it('drops the failure of a request for a folder that was left and opened again', async () => {
      const requests = holdRequests();
      const { result, rerender } = renderConversations({ folderId: 'home' });
      rerender({ folderId: 'work' });
      rerender({ folderId: 'home' });
      await act(async () => requests[2].answer(page(5, 2)));
      await act(async () => requests[0].fail(new Error('Network error')));
      expect(result.current.error).toBeNull();
      expect(ids(result.current.conversations)).toEqual(['c5', 'c6']);
    });

    it.each(['refresh', 'invalidate'] as const)(
      'reads once more after %s, and never shows the older answer',
      async (how) => {
        const { result } = renderConversations({});
        await waitFor(() => expect(result.current.conversations).toHaveLength(50));
        const requests = holdRequests();
        act(() => void result.current.refresh());

        // c0 was deleted after that read began.
        let done = false;
        act(() => {
          if (how === 'invalidate') invalidateCache(invalidationPatterns.conversations);
          else void result.current.refresh().then(() => (done = true));
        });
        expect(requests).toHaveLength(1);
        await act(async () => requests[0].answer(page(0, 50)));
        expect(requests).toHaveLength(2);
        expect(result.current.loading).toBe(true);
        expect(done).toBe(false);

        await act(async () => requests[1].answer(page(1, 49)));
        expect(ids(result.current.conversations)).not.toContain('c0');
        expect(result.current.loading).toBe(false);
        expect(requests).toHaveLength(2);
        if (how === 'refresh') expect(done).toBe(true);
      },
    );

    it('still reads once more when the read in flight fails', async () => {
      const requests = holdRequests();
      const { result } = renderConversations({});
      act(() => void result.current.refresh());
      await act(async () => requests[0].fail(new Error('Network error')));
      expect(result.current.error).toBeNull();
      await act(async () => requests[1].answer(page(0, 2)));
      expect(ids(result.current.conversations)).toEqual(['c0', 'c1']);
    });

    it('merges what changed meanwhile and takes the rest from the answer', async () => {
      const titled = (title: string, status: string) => [
        { ...page(0, 1)[0], status, structured: { title, emoji: '🎧' } },
      ];
      vi.mocked(getConversations).mockResolvedValueOnce(
        titled('Untitled', 'processing') as never,
      );
      const { result } = renderConversations({});
      await waitFor(() => expect(result.current.conversations).toHaveLength(1));
      const requests = holdRequests();
      act(() => void result.current.refresh());
      act(() =>
        result.current.updateConversation('c0', { structured: { title: 'Plan' } }),
      );
      act(() => result.current.updateConversation('c0', { starred: true }));
      await act(async () => requests[0].answer(titled('Untitled', 'completed')));
      expect(result.current.conversations).toEqual([
        { ...titled('Plan', 'completed')[0], starred: true },
      ]);
      expect(requests).toHaveLength(1);
    });
  });

  it('loads the next page, not the first one again, after a refresh failed', async () => {
    const { result } = renderConversations({});
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));
    vi.mocked(getConversations).mockRejectedValueOnce(new Error('offline'));
    await act(() => result.current.refresh());
    await act(() => result.current.loadMore());
    expect(ids(result.current.conversations)).toEqual(ids(page(0, 100) as never));
  });

  it('does not show an old title in another list that was kept', async () => {
    const titled = (title: string) => [{ ...WORK[0], structured: { title } }];
    vi.mocked(getConversations).mockResolvedValue(titled('Untitled') as never);
    const { result, rerender } = renderConversations({ folderId: 'work' });
    await waitFor(() => expect(result.current.conversations).toHaveLength(1));
    rerender({});
    await waitFor(() => expect(result.current.loading).toBe(false));

    vi.mocked(getConversations).mockResolvedValue(titled('Plan') as never);
    act(() => result.current.updateConversation('w1', { structured: { title: 'Plan' } }));
    rerender({ folderId: 'work' });
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.conversations[0].structured.title).toBe('Plan');
  });

  it('never reports the previous filter as loaded under the new one', async () => {
    const seen: string[] = [];
    vi.mocked(getConversations).mockImplementation(
      async (params) => (params?.folderId === 'work' ? WORK : page(0, 50)) as never,
    );
    const { result, rerender } = renderHook(
      ({ folderId }: Filters) => {
        const list = useConversations({ limit: 50, folderId });
        // What an effect of the page sees in this commit.
        useEffect(() => {
          if (folderId === 'work' && !list.loading) seen.push(list.conversations[0]?.id);
        });
        return list;
      },
      { initialProps: {} as Filters },
    );
    await waitFor(() => expect(result.current.conversations).toHaveLength(50));
    rerender({ folderId: 'work' });
    await waitFor(() => expect(ids(result.current.conversations)).toEqual(['w1']));
    expect(new Set(seen)).toEqual(new Set(['w1']));
  });
});
