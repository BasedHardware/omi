import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { invalidateCache, invalidationPatterns } from '@/lib/cache';

vi.mock('@/lib/api', () => ({
  getActionItems: vi.fn(),
  createActionItem: vi.fn(),
  toggleActionItemCompleted: vi.fn(),
  updateActionItemDueDate: vi.fn(),
  updateActionItemDescription: vi.fn(),
  deleteActionItem: vi.fn(),
  deleteActionItemsBatch: vi.fn(),
}));

const {
  getActionItems,
  createActionItem,
  toggleActionItemCompleted,
  deleteActionItem,
  deleteActionItemsBatch,
} = await import('@/lib/api');
const { useActionItems } = await import('@/hooks/useActionItems');

function item(id: string) {
  return { id, description: id, completed: false, created_at: '2026-01-01T00:00:00Z' };
}

beforeEach(() => {
  // Reset, not just clear: tests install implementations that must not leak.
  vi.resetAllMocks();
});

describe('useActionItems', () => {
  it('keeps the loaded list visible while a cache-invalidation refetch is in flight', async () => {
    let resolveRefresh: (value: {
      items: ReturnType<typeof item>[];
      status: 'complete';
    }) => void = () => undefined;

    vi.mocked(getActionItems)
      .mockResolvedValueOnce({
        items: [item('a'), item('b')],
        status: 'complete',
      } as never)
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveRefresh = resolve;
          }),
      );

    const { result } = renderHook(() => useActionItems());

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.items.map((task) => task.id)).toEqual(['a', 'b']);

    act(() => {
      invalidateCache(invalidationPatterns.actionItems);
    });

    expect(result.current.loading).toBe(false);
    expect(result.current.items.map((task) => task.id)).toEqual(['a', 'b']);

    await act(async () => {
      resolveRefresh({ items: [item('a')], status: 'complete' });
    });

    await waitFor(() =>
      expect(result.current.items.map((task) => task.id)).toEqual(['a']),
    );
    expect(result.current.loading).toBe(false);
  });

  it('batches unlocked tasks and refreshes only once for the selection', async () => {
    const locked = { ...item('locked'), is_locked: true };
    vi.mocked(getActionItems)
      .mockResolvedValueOnce({
        items: [item('a'), locked, item('b')],
        status: 'complete',
      })
      .mockResolvedValueOnce({ items: [locked], status: 'complete' });
    vi.mocked(deleteActionItemsBatch).mockImplementation(async () => {
      invalidateCache(invalidationPatterns.actionItems);
    });
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.bulkDelete(['a', 'locked', 'b', 'a']));

    expect(deleteActionItemsBatch).toHaveBeenCalledTimes(1);
    expect(deleteActionItemsBatch).toHaveBeenCalledWith(['a', 'b']);
    expect(deleteActionItem).not.toHaveBeenCalled();
    expect(getActionItems).toHaveBeenCalledTimes(2);
    expect(result.current.items).toEqual([locked]);
    expect(result.current.error).toMatch(/locked/i);
  });

  it('leaves an all-locked selection in place without a request', async () => {
    const locked = { ...item('locked'), is_locked: true };
    vi.mocked(getActionItems).mockResolvedValue({ items: [locked], status: 'complete' });
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.bulkDelete(['locked']));
    expect(deleteActionItemsBatch).not.toHaveBeenCalled();
    expect(result.current.items).toEqual([locked]);
    expect(result.current.error).toMatch(/locked/i);
  });

  it('refreshes after an ambiguous failure without resurrecting committed deletes', async () => {
    vi.mocked(getActionItems)
      .mockResolvedValueOnce({
        items: [item('a'), item('b'), item('c')],
        status: 'complete',
      })
      // Asked for when the delete has been answered, so it answers after it.
      .mockImplementationOnce(
        () =>
          new Promise((resolve) =>
            setTimeout(() => resolve({ items: [item('b')], status: 'complete' })),
          ),
      );
    vi.mocked(deleteActionItemsBatch).mockImplementation(async () => {
      invalidateCache(invalidationPatterns.actionItems);
      throw new Error('Cleanup failed after commit');
    });
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loading).toBe(false));
    await act(() => result.current.bulkDelete(['a', 'b', 'c']));
    expect(getActionItems).toHaveBeenCalledTimes(2);
    expect(result.current.items).toEqual([item('b')]);
    expect(result.current.error).not.toBeNull();
    expect(deleteActionItem).not.toHaveBeenCalled();
  });

  it('does not bring back a task deleted while an earlier reload was in flight', async () => {
    let answerFirstReload: () => void = () => undefined;
    let answerQueuedReload: () => void = () => undefined;
    vi.mocked(getActionItems)
      .mockResolvedValueOnce({
        items: [item('a'), item('b'), item('c')],
        status: 'complete',
      } as never)
      // The reload the first delete starts reads after `a` is gone but before
      // `b` is, and answers only after `b` has been deleted.
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            answerFirstReload = () =>
              resolve({ items: [item('b'), item('c')], status: 'complete' } as never);
          }),
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            answerQueuedReload = () =>
              resolve({ items: [item('c')], status: 'complete' } as never);
          }),
      );
    vi.mocked(deleteActionItem).mockImplementation(async () => {
      invalidateCache(invalidationPatterns.actionItems);
    });

    const { result } = renderHook(() => useActionItems());
    const shownIds = () => result.current.items.map((task) => task.id);
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      await result.current.removeItem('a');
    });
    await act(async () => {
      await result.current.removeItem('b');
    });
    expect(shownIds()).toEqual(['c']);

    await act(async () => {
      answerFirstReload();
    });
    expect(shownIds()).toEqual(['c']);

    await act(async () => {
      answerQueuedReload();
    });
    expect(shownIds()).toEqual(['c']);
    expect(getActionItems).toHaveBeenCalledTimes(3);
  });

  describe('changes made while the list is being read', () => {
    function deferred<T>() {
      let resolve!: (value: T) => void;
      const promise = new Promise<T>((done) => {
        resolve = done;
      });
      return { promise, resolve };
    }

    it('keeps a task ticked when a read from before the tick answers after it', async () => {
      const oldRead = deferred<never>();
      vi.mocked(getActionItems)
        .mockResolvedValueOnce({
          items: [item('a'), item('b')],
          status: 'complete',
        } as never)
        .mockReturnValueOnce(oldRead.promise)
        .mockResolvedValue({
          items: [{ ...item('b'), completed: true }],
          status: 'complete',
        } as never);
      vi.mocked(deleteActionItem).mockImplementation(async () => {
        invalidateCache(invalidationPatterns.actionItems);
      });
      const { result } = renderHook(() => useActionItems());
      await waitFor(() => expect(result.current.loading).toBe(false));

      // Deleting `a` reloads the list; `b` is ticked before that answer arrives.
      await act(() => result.current.removeItem('a'));
      await act(() => result.current.toggleComplete('b', true));
      await act(async () =>
        oldRead.resolve({ items: [item('b')], status: 'complete' } as never),
      );

      expect(result.current.items).toEqual([
        expect.objectContaining({ id: 'b', completed: true }),
      ]);
    });

    it.each(['one', 'several'])(
      'keeps %s deleted when a read answers before the delete and the next read fails',
      async (count) => {
        const oldRead = deferred<never>();
        const write = deferred<void>();
        const old = { items: [item('a'), item('b')], status: 'complete' } as never;
        vi.mocked(getActionItems)
          .mockResolvedValueOnce(old)
          .mockReturnValueOnce(oldRead.promise)
          .mockRejectedValue(new Error('offline'));
        const request = async () => {
          await write.promise;
          invalidateCache(invalidationPatterns.actionItems);
        };
        vi.mocked(deleteActionItem).mockImplementation(request);
        vi.mocked(deleteActionItemsBatch).mockImplementation(request);
        const { result } = renderHook(() => useActionItems());
        await waitFor(() => expect(result.current.loading).toBe(false));

        let removal!: Promise<void>;
        act(() => {
          void result.current.refresh();
          removal =
            count === 'one'
              ? result.current.removeItem('a')
              : result.current.bulkDelete(['a']);
        });
        await act(async () => oldRead.resolve(old));
        expect(result.current.items).toEqual([item('b')]);

        await act(async () => {
          write.resolve();
          await removal;
        });
        await waitFor(() => expect(result.current.loadError).toBe('offline'));
        expect(result.current.items).toEqual([item('b')]);
      },
    );

    it('waits for a pending change before it reads again', async () => {
      const read = deferred<never>();
      const write = deferred<void>();
      vi.mocked(getActionItems)
        .mockResolvedValueOnce({ items: [item('a')], status: 'complete' } as never)
        .mockReturnValueOnce(read.promise)
        .mockResolvedValue({
          items: [{ ...item('a'), completed: true }, item('new')],
          status: 'complete',
        } as never);
      vi.mocked(toggleActionItemCompleted).mockReturnValueOnce(write.promise as never);
      const { result } = renderHook(() => useActionItems());
      await waitFor(() => expect(result.current.loading).toBe(false));

      let toggle!: Promise<void>;
      act(() => {
        void result.current.refresh();
        toggle = result.current.toggleComplete('a', true);
      });
      await act(async () =>
        read.resolve({ items: [item('a')], status: 'complete' } as never),
      );
      expect(result.current.items[0].completed).toBe(true);
      expect(getActionItems).toHaveBeenCalledTimes(2);

      await act(async () => {
        write.resolve();
        await toggle;
      });
      await waitFor(() => expect(result.current.items).toHaveLength(2));
      expect(getActionItems).toHaveBeenCalledTimes(3);
    });
  });

  it('clears the message of a failed change when the next change succeeds', async () => {
    vi.mocked(getActionItems).mockResolvedValue({
      items: [item('a')],
      status: 'complete',
    } as never);
    vi.mocked(toggleActionItemCompleted).mockRejectedValueOnce(new Error('offline'));
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(() => result.current.toggleComplete('a', true));
    expect(result.current.error).toBe('offline');

    await act(() => result.current.toggleComplete('a', true));
    expect(result.current.items[0].completed).toBe(true);
    expect(result.current.error).toBeNull();
  });

  it('keeps saying the list could not be loaded after a task is added to it', async () => {
    vi.mocked(getActionItems).mockRejectedValue(new Error('Failed to load tasks'));
    vi.mocked(createActionItem).mockResolvedValue(item('new') as never);
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loadError).toBe('Failed to load tasks'));

    await act(async () => {
      await result.current.addItem({ description: 'new' });
    });
    expect(result.current.loadError).toBe('Failed to load tasks');
  });
});
