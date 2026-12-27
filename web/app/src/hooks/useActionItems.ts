'use client';

import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import {
  getActionItems,
  createActionItem,
  toggleActionItemCompleted,
  updateActionItemDueDate,
  updateActionItemDescription,
  deleteActionItem,
  deleteActionItemsBatch,
  type CreateActionItemParams,
} from '@/lib/api';
import { groupActionItems } from '@/lib/actionItemGroups';
import { prependOrReplaceById } from '@/lib/actionItemList';
import { onCacheInvalidation, invalidationPatterns } from '@/lib/cache';
import {
  taskDueDays,
  editsDueAsDate,
  editAllDayDue,
  snoozeAllDayDue,
} from '@/lib/taskDue';
import { formatDateInputValue } from '@/lib/dateInput';
import type { ActionItem, GroupedActionItems } from '@/types/conversation';

/**
 * Calculate task counts for a specific date
 */
function getTaskCountsForDate(
  items: ActionItem[],
  date: Date,
): { pending: number; completed: number } {
  if (!Array.isArray(items)) {
    return { pending: 0, completed: 0 };
  }

  const dateStr = formatDateInputValue(date);
  let pending = 0;
  let completed = 0;

  for (const item of items) {
    if (!item.due_at && item.due?.kind !== 'date') continue;
    const itemDate =
      item.due?.kind === 'date'
        ? item.due.date
        : formatDateInputValue(new Date(item.due_at!));
    if (itemDate === dateStr) {
      if (item.completed) {
        completed++;
      } else {
        pending++;
      }
    }
  }

  return { pending, completed };
}

export interface UseActionItemsReturn {
  items: ActionItem[];
  groupedItems: GroupedActionItems;
  loading: boolean;
  error: string | null;
  /** The last read failed, so an empty `items` does not mean there are none. */
  loadError: string | null;
  /** Whether the displayed list reached the end, even if a later read failed. */
  complete: boolean;
  loadMore: (() => Promise<void>) | null;
  loadingMore: boolean;

  // Flat sorted list for list view (pending sorted by due date, no-date items last)
  sortedFlatList: {
    pending: ActionItem[];
    completed: ActionItem[];
  };

  // Stats
  stats: {
    total: number;
    completed: number;
    pending: number;
    overdue: number;
    noDueDateCount: number;
    todayTotal: number;
    todayCompleted: number;
    // Weekly stats
    weekCompleted: number;
    weekPending: number;
    streak: number;
  };

  // Week data for calendar strip
  weekData: Array<{
    date: Date;
    dayName: string;
    dayNumber: number;
    isToday: boolean;
    pending: number;
    completed: number;
  }>;

  // Actions
  refresh: () => Promise<void>;
  addItem: (params: CreateActionItemParams) => Promise<ActionItem | null>;
  toggleComplete: (id: string, completed: boolean) => Promise<void>;
  snooze: (id: string, days: number) => Promise<void>;
  setDueDate: (id: string, date: Date | null) => Promise<void>;
  updateDescription: (id: string, description: string) => Promise<void>;
  removeItem: (id: string) => Promise<void>;
  bulkComplete: (ids: string[]) => Promise<void>;
  bulkDelete: (ids: string[]) => Promise<void>;
  bulkSnooze: (ids: string[], days: number) => Promise<void>;
  bulkSetDueDate: (ids: string[], date: Date | null) => Promise<void>;
}

const PAGE_SIZE = 500;
const SERVER_SCAN_LIMIT = 2000;
type Read = 'refresh' | 'more';

export function useActionItems(): UseActionItemsReturn {
  const [items, setItems] = useState<ActionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [listStatus, setListStatus] = useState<'complete' | 'more' | 'unavailable'>(
    'unavailable',
  );
  const nextOffset = useRef(0);
  const paged = useRef(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const retryRead = useRef<Read>('refresh');
  const [loadError, setLoadError] = useState<string | null>(null);
  // The last change that failed. It stands until the next change is tried.
  const [actionError, setActionError] = useState<string | null>(null);
  // First paint only. A later refetch (cache invalidation after delete/snooze)
  // must not flip `loading` — TaskHub unmounts the list when `loading` is true
  // even if `items` is already populated.
  const hasLoadedRef = useRef(false);

  // One list read at a time. Each successful delete invalidates the action-items
  // cache, so bulk-deleting N tasks asked for N reloads at once. Past the backend's
  // 12 list reads per minute the extra reads were 429ed and the page showed that
  // error although every delete had succeeded; and whichever read answered last
  // won, even one that predated a later delete, so deleted tasks came back. A
  // reload requested while one is in flight now shares it and queues one more read.
  const fetchInFlightRef = useRef<Promise<void> | null>(null);
  const refetchQueuedRef = useRef<Read | null>(null);

  // A list read that overlaps a change may have been answered before it, and would
  // put the old value back on screen. Such an answer is dropped and read again
  // once no change is pending. Deletes ask for that themselves, by invalidating.
  const changesRef = useRef(0);
  const pendingChangesRef = useRef(0);
  const rereadRef = useRef<Read | null>(null);

  // Tasks whose delete has not been answered yet. A list read that answers in the
  // meantime still has them, and must not put them back on screen.
  const deletingRef = useRef(new Set<string>());

  // Read at most two pages on open or refresh. Further pages are explicit:
  // the list endpoint allows only twelve reads per minute.
  const loadItems = useCallback(async (read: Read) => {
    const append = read === 'more';
    const offset = append ? nextOffset.current : 0;
    try {
      if (!hasLoadedRef.current) {
        setLoading(true);
      }
      if (append) setLoadingMore(true);
      const changes = changesRef.current;
      const changePending = pendingChangesRef.current > 0;
      // Reserve the last raw row for server lookahead. A short visible
      // page alone cannot prove completeness after visibility filtering.
      const limit = Math.min(PAGE_SIZE, Math.max(1, SERVER_SCAN_LIMIT - offset - 1));
      let page = await getActionItems({ limit, offset });
      const rows = [...page.items];
      // Offsets count storage rows, before the server filters invisible tasks.
      let next = offset + limit;
      if (
        !append &&
        page.status === 'more' &&
        !refetchQueuedRef.current &&
        changes === changesRef.current
      ) {
        try {
          page = await getActionItems({ limit: PAGE_SIZE, offset: next });
          rows.push(...page.items);
        } catch (err) {
          // Keep the first page visible when the second request fails.
          console.error('Failed to fetch action items:', err);
          page = { items: [], status: 'unavailable' };
        }
        next += PAGE_SIZE;
      }
      if (changePending || changes !== changesRef.current) {
        // Retry the page the person asked for, at the adjusted offset.
        if (pendingChangesRef.current > 0) rereadRef.current = read;
        else refetchQueuedRef.current ??= read;
        if (hasLoadedRef.current) return;
      }
      // Another reload was requested while this read was in flight, usually
      // because a delete committed, so this answer can still list that task.
      // Keep what is shown; the queued read replaces it.
      if (refetchQueuedRef.current && hasLoadedRef.current) return;
      const interrupted = page.status === 'unavailable';
      // At the scan ceiling the server has no lookahead, even when
      // has_more is false. Keep these rows, but suppress definitive totals.
      const capped = next >= SERVER_SCAN_LIMIT;
      retryRead.current = interrupted || capped ? read : 'refresh';
      setLoadError(interrupted || capped ? 'Failed to load tasks' : null);
      // Keep a previously loaded list across a failed refresh. A truncated
      // page is not safe to continue from, even when it contains some rows.
      if (interrupted && hasLoadedRef.current) return;
      paged.current = append || next > PAGE_SIZE;
      nextOffset.current = capped ? offset : next;
      setListStatus(capped ? 'unavailable' : page.status);
      const visible = rows.filter((item) => !deletingRef.current.has(item.id));
      setItems((previous) => {
        const byId = new Map((append ? previous : []).map((item) => [item.id, item]));
        for (const item of visible) if (!byId.has(item.id)) byId.set(item.id, item);
        return [...byId.values()];
      });
      hasLoadedRef.current = true;
    } catch (err) {
      console.error('Failed to fetch action items:', err);
      retryRead.current = read;
      setLoadError(err instanceof Error ? err.message : 'Failed to load tasks');
      if (!hasLoadedRef.current) {
        setItems([]);
      }
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, []);

  // Fetch action items
  const fetchItems = useCallback(
    (read: Read = 'refresh'): Promise<void> => {
      if (fetchInFlightRef.current) {
        if (read === 'refresh') refetchQueuedRef.current = read;
        return fetchInFlightRef.current;
      }
      const run = (async () => {
        try {
          let next: Read | null = read;
          while (next) {
            refetchQueuedRef.current = null;
            await loadItems(next);
            next = refetchQueuedRef.current;
          }
        } finally {
          fetchInFlightRef.current = null;
        }
      })();
      fetchInFlightRef.current = run;
      return run;
    },
    [loadItems],
  );

  // A task may move out of the prefix we read. Overlap is safe because
  // appended pages are merged by id, keeping the edited row.
  const rewind = useCallback((count: number) => {
    nextOffset.current = Math.max(0, nextOffset.current - count);
  }, []);

  // Send a change to the server
  const change = useCallback(
    async <T>(request: () => Promise<T>, moved = 0): Promise<T> => {
      setActionError(null);
      changesRef.current += 1;
      pendingChangesRef.current += 1;
      try {
        const result = await request();
        rewind(moved);
        return result;
      } finally {
        pendingChangesRef.current -= 1;
        if (pendingChangesRef.current === 0 && rereadRef.current) {
          const read = rereadRef.current;
          rereadRef.current = null;
          void fetchItems(read);
        }
      }
    },
    [fetchItems, rewind],
  );

  const refresh = useCallback(() => {
    setActionError(null);
    return fetchItems(retryRead.current);
  }, [fetchItems]);

  // Initial fetch
  useEffect(() => {
    fetchItems();
  }, [fetchItems]);

  // Subscribe to cache invalidation - refetch when action items are modified elsewhere
  useEffect(() => {
    const unsubscribe = onCacheInvalidation((pattern) => {
      if (pattern === invalidationPatterns.actionItems) {
        // Our delete already removed the rows. Reloading would discard
        // every extra page and spend two more reads per deletion.
        if (paged.current && deletingRef.current.size) return;
        fetchItems();
      }
    });
    return unsubscribe;
  }, [fetchItems]);

  // Group items
  const groupedItems = useMemo(() => groupActionItems(items), [items]);

  // Calculate stats
  const stats = useMemo(() => {
    const completed = items.filter((i) => i.completed).length;
    const pending = items.filter((i) => !i.completed).length;
    const overdue = groupedItems.overdue.length;
    const noDueDateCount = groupedItems.noDueDate.length;
    const todayItems = items.filter((i) => taskDueDays(i) === 0);
    const todayCompleted = todayItems.filter((i) => i.completed).length;

    // Calculate weekly stats (last 7 days)
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const weekAgo = new Date(today);
    weekAgo.setDate(weekAgo.getDate() - 7);

    const weekItems = items.filter((i) => {
      const days = taskDueDays(i);
      return days !== null && days >= -7 && days <= 0;
    });
    const weekCompleted = weekItems.filter((i) => i.completed).length;
    const weekPending = weekItems.filter((i) => !i.completed).length;

    // Calculate streak (consecutive days with at least one completion)
    let streak = 0;
    const checkDate = new Date(today);

    // Check if we completed anything today first
    const todayHasCompletion = items.some((i) => {
      if (!i.completed || !i.completed_at) return false;
      const completedDate = new Date(i.completed_at);
      return completedDate.toDateString() === today.toDateString();
    });

    if (todayHasCompletion) {
      streak = 1;
      checkDate.setDate(checkDate.getDate() - 1);

      // Count backwards from yesterday
      while (true) {
        const dateStr = checkDate.toDateString();
        const hasCompletion = items.some((i) => {
          if (!i.completed || !i.completed_at) return false;
          const completedDate = new Date(i.completed_at);
          return completedDate.toDateString() === dateStr;
        });

        if (hasCompletion) {
          streak++;
          checkDate.setDate(checkDate.getDate() - 1);
        } else {
          break;
        }

        // Safety limit
        if (streak > 365) break;
      }
    }

    return {
      total: items.length,
      completed,
      pending,
      overdue,
      noDueDateCount,
      todayTotal: todayItems.length,
      todayCompleted,
      weekCompleted,
      weekPending,
      streak,
    };
  }, [items, groupedItems]);

  // Generate week data for calendar strip
  const weekData = useMemo(() => {
    const days: UseActionItemsReturn['weekData'] = [];
    const today = new Date();
    today.setHours(0, 0, 0, 0);

    for (let i = 0; i < 7; i++) {
      const date = new Date(today);
      date.setDate(date.getDate() + i);

      const counts = getTaskCountsForDate(items, date);

      days.push({
        date,
        dayName:
          i === 0
            ? 'TODAY'
            : date.toLocaleDateString('en-US', { weekday: 'short' }).toUpperCase(),
        dayNumber: date.getDate(),
        isToday: i === 0,
        pending: counts.pending,
        completed: counts.completed,
      });
    }

    return days;
  }, [items]);

  // Sorted flat list for list view (pending sorted by due date, no-date items last)
  const sortedFlatList = useMemo(() => {
    const pending = items.filter((i) => !i.completed);
    const completed = items.filter((i) => i.completed);

    // Sort pending: by due date (soonest first), items without due date go last
    pending.sort((a, b) => {
      if (a.due_at && b.due_at)
        return new Date(a.due_at).getTime() - new Date(b.due_at).getTime();
      // Handle no due date (goes last)
      const aDays = taskDueDays(a);
      const bDays = taskDueDays(b);
      if (aDays === null && bDays === null) {
        // Both no due date: sort by created_at (newest first)
        const aCreated = a.created_at ? new Date(a.created_at).getTime() : 0;
        const bCreated = b.created_at ? new Date(b.created_at).getTime() : 0;
        return bCreated - aCreated;
      }
      if (aDays === null) return 1;
      if (bDays === null) return -1;
      return aDays - bDays;
    });

    // Sort completed by completion date (most recent first)
    completed.sort((a, b) => {
      const aCompleted = a.completed_at ? new Date(a.completed_at).getTime() : 0;
      const bCompleted = b.completed_at ? new Date(b.completed_at).getTime() : 0;
      return bCompleted - aCompleted;
    });

    return { pending, completed };
  }, [items]);

  // Add new item
  const addItem = useCallback(
    async (params: CreateActionItemParams): Promise<ActionItem | null> => {
      try {
        const newItem = await change(() => createActionItem(params));
        setItems((prev) => prependOrReplaceById(prev, newItem));
        return newItem;
      } catch (err) {
        console.error('Failed to create action item:', err);
        setActionError(err instanceof Error ? err.message : 'Failed to create task');
        return null;
      }
    },
    [change],
  );

  // Toggle completion
  const toggleComplete = useCallback(
    async (id: string, completed: boolean) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      // Optimistic update
      setItems((prev) =>
        prev.map((i) =>
          i.id === id
            ? {
                ...i,
                completed,
                completed_at: completed ? new Date().toISOString() : null,
              }
            : i,
        ),
      );

      try {
        await change(() => toggleActionItemCompleted(id, completed), 1);
      } catch (err) {
        console.error('Failed to toggle completion:', err);
        // Revert on error to the values this toggle replaced, so a task that
        // fails to reopen keeps the date it was completed on
        setItems((prev) =>
          prev.map((i) =>
            i.id === id
              ? { ...i, completed: item.completed, completed_at: item.completed_at }
              : i,
          ),
        );
        setActionError(err instanceof Error ? err.message : 'Failed to update task');
      }
    },
    [items, change],
  );

  // Snooze (add days to due date)
  const snooze = useCallback(
    async (id: string, days: number) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      if (editsDueAsDate(item)) {
        const due = snoozeAllDayDue(item.due, days);
        setItems((prev) =>
          prev.map((i) => (i.id === id ? { ...i, due_at: null, due } : i)),
        );
        try {
          await change(() => updateActionItemDueDate(id, null, due), 1);
        } catch (err) {
          setItems((prev) =>
            prev.map((i) =>
              i.id === id ? { ...i, due: item.due, due_at: item.due_at } : i,
            ),
          );
          setActionError(err instanceof Error ? err.message : 'Failed to snooze task');
        }
        return;
      }
      const newDate = new Date();
      if (item.due_at) {
        const currentDate = new Date(item.due_at);
        // If current date is in the past, start from today
        if (currentDate < newDate) {
          newDate.setDate(newDate.getDate() + days);
        } else {
          newDate.setTime(currentDate.getTime());
          newDate.setDate(newDate.getDate() + days);
        }
      } else {
        newDate.setDate(newDate.getDate() + days);
      }

      // Optimistic update
      const newDueAt = newDate.toISOString();
      setItems((prev) => prev.map((i) => (i.id === id ? { ...i, due_at: newDueAt } : i)));

      try {
        await change(() => updateActionItemDueDate(id, newDueAt), 1);
      } catch (err) {
        console.error('Failed to snooze task:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) => (i.id === id ? { ...i, due_at: item.due_at } : i)),
        );
        setActionError(err instanceof Error ? err.message : 'Failed to snooze task');
      }
    },
    [items, change],
  );

  // Set specific due date
  const setDueDate = useCallback(
    async (id: string, date: Date | null) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      const due = editsDueAsDate(item) && date ? editAllDayDue(item.due, date) : null;
      const newDueAt = due ? null : date ? date.toISOString() : null;

      // Optimistic update
      setItems((prev) =>
        prev.map((i) => (i.id === id ? { ...i, due_at: newDueAt, due } : i)),
      );

      try {
        await change(() => updateActionItemDueDate(id, newDueAt, due), 1);
      } catch (err) {
        console.error('Failed to update due date:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) =>
            i.id === id ? { ...i, due_at: item.due_at, due: item.due } : i,
          ),
        );
        setActionError(err instanceof Error ? err.message : 'Failed to update due date');
      }
    },
    [items, change],
  );

  // Update description
  const updateDescription = useCallback(
    async (id: string, description: string) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      const oldDescription = item.description;

      // Optimistic update
      setItems((prev) => prev.map((i) => (i.id === id ? { ...i, description } : i)));

      try {
        await change(() => updateActionItemDescription(id, description));
      } catch (err) {
        console.error('Failed to update description:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) => (i.id === id ? { ...i, description: oldDescription } : i)),
        );
        setActionError(err instanceof Error ? err.message : 'Failed to update task');
      }
    },
    [items, change],
  );

  // Change several tasks at once, one request each
  const changeAll = useCallback(
    async (
      ids: string[],
      changes: Partial<ActionItem>,
      request: (id: string) => Promise<unknown>,
      failure: string,
    ) => {
      const before = new Map(items.map((item) => [item.id, item]));

      // Optimistic update
      setItems((prev) =>
        prev.map((item) => (ids.includes(item.id) ? { ...item, ...changes } : item)),
      );

      // One failure must not hide the others: reading the list while some are
      // still being saved would show tasks that are about to change.
      const results = await change(async () => {
        const saved = await Promise.allSettled(ids.map(request));
        rewind(saved.filter((result) => result.status === 'fulfilled').length);
        return saved;
      });
      const failed = new Map(
        results.flatMap((result, index) =>
          result.status === 'rejected' ? [[ids[index], result.reason] as const] : [],
        ),
      );
      if (!failed.size) return;
      console.error(`${failure}:`, ...failed.values());

      // Put back what was not saved, in case the list cannot be read either
      setItems((prev) =>
        prev.map((item) => {
          const old = before.get(item.id);
          if (!old || !failed.has(item.id)) return item;
          const undone = Object.keys(changes).map((key) => [
            key,
            old[key as keyof ActionItem],
          ]);
          return { ...item, ...Object.fromEntries(undone) };
        }),
      );
      void fetchItems();
      const [reason] = failed.values();
      setActionError(reason instanceof Error ? reason.message : failure);
    },
    [change, fetchItems, items, rewind],
  );

  // Remove item
  const removeItem = useCallback(
    async (id: string) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      setActionError(null);
      // Optimistic update
      deletingRef.current.add(id);
      setItems((prev) => prev.filter((i) => i.id !== id));

      try {
        if (paged.current) await change(() => deleteActionItem(id), 1);
        else await deleteActionItem(id);
      } catch (err) {
        console.error('Failed to delete task:', err);
        // Revert on error
        setItems((prev) => [...prev, item]);
        setActionError(err instanceof Error ? err.message : 'Failed to delete task');
      } finally {
        deletingRef.current.delete(id);
      }
    },
    [items, change],
  );

  // Bulk complete
  const bulkComplete = useCallback(
    (ids: string[]) =>
      changeAll(
        ids,
        { completed: true, completed_at: new Date().toISOString() },
        (id) => toggleActionItemCompleted(id, true),
        'Failed to complete tasks',
      ),
    [changeAll],
  );

  // Bulk delete
  const bulkDelete = useCallback(
    async (ids: string[]) => {
      const selected = new Set(ids);
      if (!selected.size) return;
      setActionError(null);
      // A single locked task rejects the whole batch before any writes.
      const locked = items.filter((item) => item.is_locked && selected.has(item.id));
      for (const item of locked) selected.delete(item.id);
      if (selected.size) {
        selected.forEach((id) => deletingRef.current.add(id));
        setItems((prev) => prev.filter((item) => !selected.has(item.id)));
        try {
          const remove = () => deleteActionItemsBatch([...selected]);
          const saving = paged.current ? change(remove, selected.size) : remove();
          await saving.finally(() =>
            selected.forEach((id) => deletingRef.current.delete(id)),
          );
        } catch {
          // The batch invalidates even on failure. Wait through any older
          // list read and its queued refresh instead of restoring stale rows.
          if (paged.current) await fetchItems();
          else await fetchInFlightRef.current;
          setActionError('Failed to delete some tasks');
          return;
        }
      }
      if (locked.length) {
        await fetchInFlightRef.current;
        setActionError('Locked tasks were not deleted');
      }
    },
    [items, change, fetchItems],
  );

  // Bulk snooze
  const bulkSnooze = useCallback(
    async (ids: string[], days: number) => {
      const newDate = new Date();
      newDate.setDate(newDate.getDate() + days);
      // Bulk choices are relative to today, even for already scheduled tasks.
      if (items.some((i) => ids.includes(i.id) && editsDueAsDate(i))) {
        await Promise.all(ids.map((id) => setDueDate(id, newDate)));
        return;
      }
      const newDueAt = newDate.toISOString();

      await changeAll(
        ids,
        { due_at: newDueAt },
        (id) => updateActionItemDueDate(id, newDueAt),
        'Failed to snooze tasks',
      );
    },
    [changeAll, items, setDueDate],
  );

  // Bulk set due date (for no-due-date items)
  const bulkSetDueDate = useCallback(
    async (ids: string[], date: Date | null) => {
      if (items.some((i) => ids.includes(i.id) && editsDueAsDate(i))) {
        await Promise.all(ids.map((id) => setDueDate(id, date)));
        return;
      }
      const newDueAt = date ? date.toISOString() : null;

      await changeAll(
        ids,
        { due_at: newDueAt },
        (id) => updateActionItemDueDate(id, newDueAt),
        'Failed to set due dates',
      );
    },
    [changeAll, items, setDueDate],
  );

  return {
    items,
    groupedItems,
    loading,
    error: actionError,
    loadError,
    complete: listStatus === 'complete',
    loadMore: listStatus === 'more' ? () => fetchItems('more') : null,
    loadingMore,
    sortedFlatList,
    stats,
    weekData,
    refresh,
    addItem,
    toggleComplete,
    snooze,
    setDueDate,
    updateDescription,
    removeItem,
    bulkComplete,
    bulkDelete,
    bulkSnooze,
    bulkSetDueDate,
  };
}
