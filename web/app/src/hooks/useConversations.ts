'use client';

import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { getConversations, GetConversationsParams } from '@/lib/api';
import type { Conversation, GroupedConversations } from '@/types/conversation';
import { formatRelativeDate } from '@/lib/utils';
import { isConversationProcessing } from '@/lib/conversationHome';
import {
  ConversationChangeLog,
  mergeChanges,
  type ConversationChanges,
} from '@/lib/conversationChanges';
import {
  deleteCachePattern,
  cacheSession,
  getCache,
  setCache,
  onCacheInvalidation,
  invalidationPatterns,
  CACHE_TTL,
  cacheKeys,
} from '@/lib/cache';

// Cache entry structure
interface CacheEntry {
  conversations: Conversation[];
  // Where the next page starts. It was saved as `offset` when that still meant the
  // start of the last page, and a tab can restore such a list.
  nextOffset: number;
  hasMore: boolean;
}

function getCacheKey(
  folderId?: string,
  startDate?: Date,
  endDate?: Date,
  starred?: boolean,
): string {
  return cacheKeys.conversations(
    folderId,
    startDate?.toISOString().split('T')[0],
    endDate?.toISOString().split('T')[0],
    starred,
  );
}

function getFromCache(key: string): CacheEntry | null {
  const cached = getCache<CacheEntry>(key);
  return cached?.data.nextOffset === undefined ? null : cached.data;
}

function isCacheStale(key: string): boolean {
  const cached = getCache<CacheEntry>(key);
  return cached ? cached.isStale : true;
}

function setToCache(
  key: string,
  conversations: Conversation[],
  nextOffset: number,
  hasMore: boolean,
): void {
  setCache<CacheEntry>(key, { conversations, nextOffset, hasMore }, CACHE_TTL.MEDIUM);
}

// How many pages in a row may hold only hidden rows before the load gives up.
const MAX_HIDDEN_PAGES = 10;

interface ListState {
  // What the server returned, from the top down to `nextOffset`. Only this is saved.
  read: Conversation[];
  // Older rows still on screen after the server stopped early, or after a read of the
  // newest page alone. The next pages confirm them or drop them.
  kept: Conversation[];
  nextOffset: number;
  hasMore: boolean;
}

// The rows of `shown` that the answer says nothing about: those past where it ended.
function olderThan(shown: Conversation[], answer: Conversation[]): Conversation[] {
  const time = (row: Conversation) => new Date(row.created_at).getTime();
  const oldest = Math.min(...answer.map(time));
  const returned = new Set(answer.map((row) => row.id));
  return shown.filter((row) => !returned.has(row.id) && time(row) <= oldest);
}

function listFromCache(cached: CacheEntry | null): ListState {
  return {
    read: cached?.conversations ?? [],
    kept: [],
    nextOffset: cached?.nextOffset ?? 0,
    hasMore: cached?.hasMore ?? true,
  };
}

interface UseConversationsOptions extends GetConversationsParams {
  enabled?: boolean;
}

interface UseConversationsReturn {
  conversations: Conversation[];
  groupedConversations: GroupedConversations;
  loading: boolean;
  error: string | null;
  hasMore: boolean;
  loadMore: () => Promise<void>;
  /** Whether the server answered with the list from the top. */
  refresh: () => Promise<boolean>;
  /** The same for the newest page alone. Older pages already loaded stay on screen. */
  refreshNewest: () => Promise<boolean>;
  updateConversation: (id: string, changes: ConversationChanges) => void;
  /** Take out conversations that the server has deleted. */
  removeConversations: (ids: string[]) => void;
}

/**
 * Hook to fetch and manage conversations
 */
export function useConversations(
  options: UseConversationsOptions = {},
): UseConversationsReturn {
  const { enabled = true, limit = 50, ...params } = options;

  // Get cache key and check for cached data
  const cacheKey = getCacheKey(
    params.folderId,
    params.startDate,
    params.endDate,
    params.starred,
  );
  const cachedEntry = getFromCache(cacheKey);
  // The sign-in this list belongs to. Once it has ended, nothing here may change the list
  // or the cache, or read again.
  const [isCurrentSession] = useState(cacheSession);

  const [list, setListState] = useState(() => listFromCache(cachedEntry));
  const conversations = useMemo(() => [...list.read, ...list.kept], [list]);
  const { hasMore } = list;
  const [loading, setLoading] = useState(!cachedEntry); // Only show loading if no cache
  const [error, setError] = useState<string | null>(null);
  const [hasProcessing, setHasProcessing] = useState(false);
  // The list as last set, also before React has rendered it.
  const listRef = useRef(list);
  const setList = useCallback((next: ListState) => {
    listRef.current = next;
    setListState(next);
  }, []);
  // An answer on its way may still hold a conversation deleted meanwhile.
  const deletedIds = useRef(new Set<string>());

  // Track previous params to detect changes
  const prevStartDate = useRef(params.startDate?.getTime());
  const prevEndDate = useRef(params.endDate?.getTime());
  const prevFolderId = useRef(params.folderId);
  const prevStarred = useRef(params.starred);

  // Track if a fetch is in progress to prevent concurrent fetches
  const fetchingRef = useRef(false);
  // The only fetch that may still answer. Changing the filters raises the number, so an
  // older fetch stays dropped even when the same filters are chosen again.
  const requestId = useRef(0);
  const runningRef = useRef<Promise<void>>(Promise.resolve());
  // A reload was asked for while a fetch was in flight: read once more after it.
  const reloadQueuedRef = useRef(false);
  // Whether that reload may leave older pages on screen. A full refresh, whether it
  // waits or is the fetch being replaced, says no.
  const reloadKeepsRef = useRef(false);
  // Full reads the server has answered, so a refresh can tell an answer from a failure.
  const topReads = useRef(0);
  const changeLog = useRef(new ConversationChangeLog());
  // Cache key of the filters the list belongs to.
  const activeKeyRef = useRef(cacheKey);

  // Group conversations by date - memoized for performance
  const groupedConversations = useMemo<GroupedConversations>(() => {
    return conversations.reduce((groups, conversation) => {
      const date = new Date(conversation.started_at || conversation.created_at);
      const dateKey = formatRelativeDate(date);

      if (!groups[dateKey]) {
        groups[dateKey] = [];
      }
      groups[dateKey].push(conversation);

      return groups;
    }, {} as GroupedConversations);
  }, [conversations]);

  // Fetch conversations
  const runFetch = useCallback(
    async (
      currentOffset: number,
      append: boolean = false,
      backgroundRefresh: boolean = false,
      keepOlder: boolean = false,
    ) => {
      if (!enabled || !isCurrentSession()) return;

      // Prevent concurrent fetches
      if (fetchingRef.current) return;
      fetchingRef.current = true;

      const key = getCacheKey(
        params.folderId,
        params.startDate,
        params.endDate,
        params.starred,
      );

      // A callback from before the filters changed (a refresh after an await) must not
      // load the old filters' list into the new one
      if (key !== activeKeyRef.current) {
        fetchingRef.current = false;
        return;
      }

      reloadKeepsRef.current = append || keepOlder;
      const id = ++requestId.current;
      const changesBefore = changeLog.current.size;
      try {
        // Only show loading spinner if not a background refresh and no cached data
        if (!backgroundRefresh) {
          setLoading(true);
        }
        setError(null);

        let data: Conversation[] = [];
        let nextOffset = currentOffset;
        let hasMoreData = true;
        let cutShort = false;
        // A page of hidden rows is empty but not the end: read on to something to show.
        for (let i = 0; i < MAX_HIDDEN_PAGES && !data.length && hasMoreData; i++) {
          let serverPage:
            | { storageRows: number; hasMore: boolean; truncated?: boolean }
            | undefined;
          data = await getConversations({
            onPage: (page) => (serverPage = page),
            limit,
            offset: nextOffset,
            statuses: params.statuses,
            includeDiscarded: params.includeDiscarded,
            startDate: params.startDate,
            endDate: params.endDate,
            folderId: params.folderId,
            starred: params.starred,
          });

          // The filters changed, or the sign-in ended, while this fetch was in flight
          if (id !== requestId.current || !isCurrentSession()) return;
          // This answer may be older than what the reload is for. Keep what is shown.
          if (reloadQueuedRef.current) return;

          cutShort = serverPage?.truncated === true;
          // A page that moved past nothing cannot be continued, whatever it says.
          hasMoreData = serverPage
            ? serverPage.hasMore && serverPage.storageRows > 0
            : data.length === limit;
          nextOffset += serverPage?.storageRows ?? limit;
          // Stopping early says nothing about the end of the list.
          if (cutShort && !hasMoreData) {
            hasMoreData = true;
            break;
          }
        }
        // Still nothing to show and not at the end: the list is not known to be empty.
        // The next page that moved past nothing would only be asked for again.
        const stuck = append ? nextOffset === currentOffset : !data.length;
        if (stuck && hasMoreData) throw new Error('Failed to load conversations');

        // Sort by date descending
        const current = data
          .filter((row) => !deletedIds.current.has(row.id))
          .map((row) => changeLog.current.apply(row, changesBefore));
        const sorted = current.sort((a, b) => {
          const dateA = new Date(a.started_at || a.created_at);
          const dateB = new Date(b.started_at || b.created_at);
          return dateB.getTime() - dateA.getTime();
        });

        const { read, kept } = listRef.current;
        const returned = new Set(sorted.map((row) => row.id));
        const next: ListState = {
          read: append
            ? [...read.filter((row) => !returned.has(row.id)), ...sorted]
            : sorted,
          kept:
            hasMoreData && (append || cutShort || keepOlder)
              ? olderThan(append ? kept : [...read, ...kept], data)
              : [],
          nextOffset,
          hasMore: hasMoreData,
        };
        setList(next);
        setToCache(key, next.read, nextOffset, hasMoreData);
        if (!append) topReads.current += 1;
      } catch (err) {
        if (id !== requestId.current || reloadQueuedRef.current || !isCurrentSession())
          return;
        setError(err instanceof Error ? err.message : 'Failed to load conversations');
        console.error('Failed to fetch conversations:', err);
      } finally {
        // Loading and the guard belong to the current filters, not to a dropped fetch
        if (id === requestId.current && isCurrentSession()) {
          fetchingRef.current = false;
          if (reloadQueuedRef.current) {
            reloadQueuedRef.current = false;
            const keeps = reloadKeepsRef.current;
            await runFetch(0, false, keeps, keeps);
          } else {
            setLoading(false);
          }
        }
      }
    },
    // Only depend on primitive values, not objects
    [
      isCurrentSession,
      enabled,
      limit,
      params.statuses,
      params.includeDiscarded,
      params.startDate,
      params.endDate,
      params.folderId,
      params.starred,
    ],
  );

  const fetchConversations = useCallback(
    (...args: Parameters<typeof runFetch>) => {
      if (fetchingRef.current) return Promise.resolve();
      runningRef.current = runFetch(...args);
      return runningRef.current;
    },
    [runFetch],
  );

  const reload = useCallback(
    async (keepOlder: boolean) => {
      // A callback from before the filters changed has nothing to say about this list
      if (cacheKey !== activeKeyRef.current || !isCurrentSession()) return false;
      const before = topReads.current;
      if (fetchingRef.current) {
        reloadQueuedRef.current = true;
        reloadKeepsRef.current &&= keepOlder;
        await runningRef.current;
      } else {
        await fetchConversations(0, false, keepOlder, keepOlder);
      }
      return topReads.current !== before;
    },
    [cacheKey, fetchConversations, isCurrentSession],
  );

  // Read the list from the top, because something changed it
  const refresh = useCallback(() => reload(false), [reload]);
  const refreshNewest = useCallback(() => reload(true), [reload]);

  // Initial fetch and refetch when filter params change
  useEffect(() => {
    if (!isCurrentSession()) return;
    const startDateChanged = params.startDate?.getTime() !== prevStartDate.current;
    const endDateChanged = params.endDate?.getTime() !== prevEndDate.current;
    const folderIdChanged = params.folderId !== prevFolderId.current;
    const starredChanged = params.starred !== prevStarred.current;

    // Update refs
    prevStartDate.current = params.startDate?.getTime();
    prevEndDate.current = params.endDate?.getTime();
    prevFolderId.current = params.folderId;
    prevStarred.current = params.starred;

    const key = getCacheKey(
      params.folderId,
      params.startDate,
      params.endDate,
      params.starred,
    );
    const cached = getFromCache(key);

    // The list now belongs to the new filters. A fetch still in flight for the old
    // ones must not hold back theirs, and its response is dropped when it returns.
    if (key !== activeKeyRef.current) {
      activeKeyRef.current = key;
      requestId.current += 1;
      fetchingRef.current = false;
      reloadQueuedRef.current = false;
    }

    // If filter params changed, check cache for new filter
    if (startDateChanged || endDateChanged || folderIdChanged || starredChanged) {
      if (cached) {
        // Load from cache immediately
        setList(listFromCache(cached));
        setLoading(false);
        // A fresh cache starts no fetch, so clear the error left by the old filters
        setError(null);

        // If cache is stale, do background refresh
        if (isCacheStale(key)) {
          fetchConversations(0, false, true);
        }
      } else {
        // No cache, do normal fetch
        setList(listFromCache(null));
        fetchConversations(0, false);
      }
    } else if (conversations.length === 0 && !cached) {
      // Initial load with no cache
      fetchConversations(0, false);
    } else if (cached && isCacheStale(key)) {
      // Have cached data but it's stale, do background refresh
      fetchConversations(0, false, true);
    }
  }, [
    params.startDate,
    params.endDate,
    params.folderId,
    params.starred,
    fetchConversations,
  ]);

  // Subscribe to cache invalidation - refetch when conversations are modified
  useEffect(() => {
    const unsubscribe = onCacheInvalidation((pattern) => {
      if (pattern === invalidationPatterns.conversations) {
        void refresh();
      }
    });
    return unsubscribe;
  }, [refresh]);

  // Track if any conversations are processing
  useEffect(() => {
    const processing = conversations.some(isConversationProcessing);
    setHasProcessing(processing);
  }, [conversations]);

  // Poll for updates while conversations are processing with exponential backoff
  useEffect(() => {
    if (!hasProcessing) return;

    let pollCount = 0;
    let timeoutId: NodeJS.Timeout;

    const poll = () => {
      // Background refresh, skip cache. A reader further down keeps the pages they loaded.
      fetchConversations(0, false, true, true);
      pollCount++;

      // Exponential backoff: 5s, 10s, 20s, 30s (max)
      const nextInterval = Math.min(5000 * Math.pow(2, Math.floor(pollCount / 3)), 30000);
      timeoutId = setTimeout(poll, nextInterval);
    };

    // Start polling after initial 5s delay
    timeoutId = setTimeout(poll, 5000);

    return () => clearTimeout(timeoutId);
  }, [hasProcessing, fetchConversations]);

  // Load more conversations
  const loadMore = useCallback(async () => {
    if (loading || !hasMore) return;

    await fetchConversations(listRef.current.nextOffset, true);
  }, [loading, hasMore, fetchConversations]);

  // Change the rows of this list, on screen and saved. The kept lists of other filters
  // may show them too. Read those again when opened.
  const changeList = useCallback(
    (change: (rows: Conversation[]) => Conversation[]) => {
      if (!isCurrentSession()) return;
      const { read, kept, nextOffset, hasMore } = listRef.current;
      const changed = change(read);
      // Fewer stored rows: the next page starts that much earlier. Should they still be
      // counted, it repeats a few, and doubles are dropped.
      const start = Math.max(0, nextOffset - (read.length - changed.length));
      setList({ read: changed, kept: change(kept), nextOffset: start, hasMore });
      const key = activeKeyRef.current;
      const saved = getFromCache(key);
      deleteCachePattern(invalidationPatterns.conversations);
      if (saved) setToCache(key, changed, start, hasMore);
    },
    [setList, isCurrentSession],
  );

  // A change that the server has recorded. Only known rows take it: a late one cannot
  // insert a conversation into another folder.
  const updateConversation = useCallback(
    (id: string, changes: ConversationChanges) => {
      changeLog.current.record(id, changes);
      changeList((rows) =>
        rows.map((row) => (row.id === id ? mergeChanges(row, changes) : row)),
      );
    },
    [changeList],
  );

  const removeConversations = useCallback(
    (ids: string[]) => {
      if (!ids.length) return;
      ids.forEach((id) => deletedIds.current.add(id));
      changeList((rows) => rows.filter((row) => !deletedIds.current.has(row.id)));
    },
    [changeList],
  );

  return {
    conversations,
    groupedConversations,
    // Until the effect above has run, the rows still belong to the previous filters.
    loading: loading || activeKeyRef.current !== cacheKey,
    error,
    hasMore,
    loadMore,
    refresh,
    refreshNewest,
    updateConversation,
    removeConversations,
  };
}
