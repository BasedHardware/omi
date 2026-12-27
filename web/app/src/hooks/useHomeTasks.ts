'use client';

import { useCallback, useMemo, useState } from 'react';
import { getActionItems, toggleActionItemCompleted } from '@/lib/api';
import { useAsyncResource } from '@/hooks/useAsyncResource';
import type { ActionItem } from '@/types/conversation';

/**
 * The open action items the hub puts in front of you.
 *
 * Deliberately not `useActionItems`: that one pages through tasks to drive the
 * Tasks page's grouping, calendar and stats, none of which the hub renders. The
 * hub shows a handful of rows, so it asks for a handful.
 */
const LIMIT = 20;

export interface UseHomeTasksReturn {
  items: ActionItem[];
  hasMore: boolean;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  /** Why the last tick did not save. The task is back in `items` by then. */
  completeError: string | null;
  complete: (id: string) => Promise<void>;
}

export function useHomeTasks(): UseHomeTasksReturn {
  // Listed without `completed: false`: that is a server-side equality filter,
  // and legacy documents whose `completed` field is missing or null are excluded
  // by it even though every other surface treats them as open. The unfiltered
  // list is active-first and includes those documents; openness is decided here
  // the same way the Tasks page decides it.
  const { data, loading, error, refresh } = useAsyncResource('home:tasks', () =>
    getActionItems({ limit: LIMIT }),
  );

  // Completed ids are held here rather than refetching: the row should leave
  // the list the moment it is ticked, and the hub has no other view of it.
  const [completedIds, setCompletedIds] = useState<string[]>([]);

  const items = useMemo(
    () =>
      (data?.items ?? []).filter(
        (item) => !item.completed && !completedIds.includes(item.id),
      ),
    [data, completedIds],
  );

  // A failed tick puts the row back, so the hub has to say why. Otherwise the
  // task looks done and then quietly reappears. Kept apart from `error`, which
  // means the list could not be fully read.
  const [completeError, setCompleteError] = useState<string | null>(null);

  const complete = useCallback(async (id: string) => {
    setCompletedIds((prev) => [...prev, id]);
    setCompleteError(null);
    try {
      await toggleActionItemCompleted(id, true);
    } catch (err) {
      console.error('Failed to complete task:', err);
      setCompletedIds((prev) => prev.filter((completed) => completed !== id));
      setCompleteError(err instanceof Error ? err.message : 'Failed to complete task');
    }
  }, []);

  return {
    items,
    loading,
    refresh,
    completeError,
    complete,
    // Open tasks come first. Further pages after a completed row are all done.
    hasMore: data?.status === 'more' && !data.items.some((item) => item.completed),
    error: error ?? (data?.status === 'unavailable' ? 'Failed to load tasks' : null),
  };
}
