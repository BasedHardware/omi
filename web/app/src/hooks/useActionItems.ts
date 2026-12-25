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
  // The account has more tasks than one read returns; `items` and `stats` miss the rest.
  hasMore: boolean;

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

export function useActionItems(): UseActionItemsReturn {
  const [items, setItems] = useState<ActionItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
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
  const refetchQueuedRef = useRef(false);

  // Read the task list once
  const loadItems = useCallback(async () => {
    try {
      if (!hasLoadedRef.current) {
        setLoading(true);
      }
      setError(null);
      const { items: data, hasMore: more } = await getActionItems({ limit: 500 });
      // Another reload was requested while this read was in flight, usually
      // because a delete committed, so this answer can still list that task.
      // Keep what is shown; the queued read replaces it.
      if (refetchQueuedRef.current && hasLoadedRef.current) return;
      // Ensure we always set an array
      setItems(Array.isArray(data) ? data : []);
      setHasMore(more);
      hasLoadedRef.current = true;
    } catch (err) {
      console.error('Failed to fetch action items:', err);
      setError(err instanceof Error ? err.message : 'Failed to load tasks');
      if (!hasLoadedRef.current) {
        setItems([]);
      }
    } finally {
      setLoading(false);
    }
  }, []);

  // Fetch action items
  const fetchItems = useCallback((): Promise<void> => {
    if (fetchInFlightRef.current) {
      refetchQueuedRef.current = true;
      return fetchInFlightRef.current;
    }
    const run = (async () => {
      try {
        do {
          refetchQueuedRef.current = false;
          await loadItems();
        } while (refetchQueuedRef.current);
      } finally {
        fetchInFlightRef.current = null;
      }
    })();
    fetchInFlightRef.current = run;
    return run;
  }, [loadItems]);

  // Initial fetch
  useEffect(() => {
    fetchItems();
  }, [fetchItems]);

  // Subscribe to cache invalidation - refetch when action items are modified elsewhere
  useEffect(() => {
    const unsubscribe = onCacheInvalidation((pattern) => {
      if (pattern === invalidationPatterns.actionItems) {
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
        const newItem = await createActionItem(params);
        setItems((prev) => prependOrReplaceById(prev, newItem));
        return newItem;
      } catch (err) {
        console.error('Failed to create action item:', err);
        setError(err instanceof Error ? err.message : 'Failed to create task');
        return null;
      }
    },
    [],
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
        await toggleActionItemCompleted(id, completed);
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
        setError(err instanceof Error ? err.message : 'Failed to update task');
      }
    },
    [items],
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
          await updateActionItemDueDate(id, null, due);
        } catch (err) {
          setItems((prev) =>
            prev.map((i) =>
              i.id === id ? { ...i, due: item.due, due_at: item.due_at } : i,
            ),
          );
          setError(err instanceof Error ? err.message : 'Failed to snooze task');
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
        await updateActionItemDueDate(id, newDueAt);
      } catch (err) {
        console.error('Failed to snooze task:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) => (i.id === id ? { ...i, due_at: item.due_at } : i)),
        );
        setError(err instanceof Error ? err.message : 'Failed to snooze task');
      }
    },
    [items],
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
        await updateActionItemDueDate(id, newDueAt, due);
      } catch (err) {
        console.error('Failed to update due date:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) =>
            i.id === id ? { ...i, due_at: item.due_at, due: item.due } : i,
          ),
        );
        setError(err instanceof Error ? err.message : 'Failed to update due date');
      }
    },
    [items],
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
        await updateActionItemDescription(id, description);
      } catch (err) {
        console.error('Failed to update description:', err);
        // Revert on error
        setItems((prev) =>
          prev.map((i) => (i.id === id ? { ...i, description: oldDescription } : i)),
        );
        setError(err instanceof Error ? err.message : 'Failed to update task');
      }
    },
    [items],
  );

  // Remove item
  const removeItem = useCallback(
    async (id: string) => {
      const item = items.find((i) => i.id === id);
      if (!item) return;

      // Optimistic update
      setItems((prev) => prev.filter((i) => i.id !== id));

      try {
        await deleteActionItem(id);
      } catch (err) {
        console.error('Failed to delete task:', err);
        // Revert on error
        setItems((prev) => [...prev, item]);
        setError(err instanceof Error ? err.message : 'Failed to delete task');
      }
    },
    [items],
  );

  // Bulk complete
  const bulkComplete = useCallback(
    async (ids: string[]) => {
      // Optimistic update
      setItems((prev) =>
        prev.map((item) =>
          ids.includes(item.id)
            ? { ...item, completed: true, completed_at: new Date().toISOString() }
            : item,
        ),
      );

      try {
        await Promise.all(ids.map((id) => toggleActionItemCompleted(id, true)));
      } catch (err) {
        console.error('Failed to bulk complete:', err);
        // Refresh to get correct state
        fetchItems();
        setError(err instanceof Error ? err.message : 'Failed to complete tasks');
      }
    },
    [fetchItems],
  );

  // Bulk delete
  const bulkDelete = useCallback(
    async (ids: string[]) => {
      const selected = new Set(ids);
      if (!selected.size) return;
      // A single locked task rejects the whole batch before any writes.
      const locked = items.filter((item) => item.is_locked && selected.has(item.id));
      for (const item of locked) selected.delete(item.id);
      if (selected.size) {
        setItems((prev) => prev.filter((item) => !selected.has(item.id)));
        try {
          await deleteActionItemsBatch([...selected]);
        } catch {
          // The batch invalidates even on failure. Wait through any older
          // list read and its queued refresh instead of restoring stale rows.
          await fetchInFlightRef.current;
          setError('Failed to delete some tasks');
          return;
        }
      }
      if (locked.length) {
        await fetchInFlightRef.current;
        setError('Locked tasks were not deleted');
      }
    },
    [items],
  );

  // Bulk snooze
  const bulkSnooze = useCallback(
    async (ids: string[], days: number) => {
      if (items.some((i) => ids.includes(i.id) && editsDueAsDate(i))) {
        await Promise.all(ids.map((id) => snooze(id, days)));
        return;
      }
      const newDate = new Date();
      newDate.setDate(newDate.getDate() + days);
      const newDueAt = newDate.toISOString();

      // Optimistic update
      setItems((prev) =>
        prev.map((item) =>
          ids.includes(item.id) ? { ...item, due_at: newDueAt } : item,
        ),
      );

      try {
        await Promise.all(ids.map((id) => updateActionItemDueDate(id, newDueAt)));
      } catch (err) {
        console.error('Failed to bulk snooze:', err);
        // Refresh to get correct state
        fetchItems();
        setError(err instanceof Error ? err.message : 'Failed to snooze tasks');
      }
    },
    [fetchItems, items, snooze],
  );

  // Bulk set due date (for no-due-date items)
  const bulkSetDueDate = useCallback(
    async (ids: string[], date: Date | null) => {
      if (items.some((i) => ids.includes(i.id) && editsDueAsDate(i))) {
        await Promise.all(ids.map((id) => setDueDate(id, date)));
        return;
      }
      const newDueAt = date ? date.toISOString() : null;

      // Optimistic update
      setItems((prev) =>
        prev.map((item) =>
          ids.includes(item.id) ? { ...item, due_at: newDueAt } : item,
        ),
      );

      try {
        await Promise.all(ids.map((id) => updateActionItemDueDate(id, newDueAt)));
      } catch (err) {
        console.error('Failed to bulk set due date:', err);
        // Refresh to get correct state
        fetchItems();
        setError(err instanceof Error ? err.message : 'Failed to set due dates');
      }
    },
    [fetchItems, items, setDueDate],
  );

  return {
    items,
    groupedItems,
    loading,
    error,
    hasMore,
    sortedFlatList,
    stats,
    weekData,
    refresh: fetchItems,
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
