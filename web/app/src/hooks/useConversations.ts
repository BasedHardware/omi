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

// What is shown after the server stopped early on the first page. Such a page is the
// newest rows and nothing about the older ones, so those stay.
function mergeCutShortPage(shown: Conversation[], page: Conversation[]): Conversation[] {
  const time = (row: Conversation) => new Date(row.created_at).getTime();
  const oldest = Math.min(...page.map(time));
  const returned = new Set(page.map((row) => row.id));
  const older = shown.filter((row) => !returned.has(row.id) && time(row) <= oldest);
  return [...page, ...older];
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
  refresh: () => Promise<void>;
  updateConversation: (id: string, changes: ConversationChanges) => void;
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

  const [conversations, setConversations] = useState<Conversation[]>(
    cachedEntry?.conversations || [],
  );
  const [loading, setLoading] = useState(!cachedEntry); // Only show loading if no cache
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(cachedEntry?.nextOffset || 0);
  const [hasMore, setHasMore] = useState(cachedEntry?.hasMore ?? true);
  const [hasProcessing, setHasProcessing] = useState(false);
  const listRef = useRef({ conversations, offset, hasMore });
  listRef.current = { conversations, offset, hasMore };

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
    ) => {
      if (!enabled) return;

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

          // The filters changed while this fetch was in flight
          if (id !== requestId.current) return;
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
        if (!data.length && hasMoreData && !append)
          throw new Error('Failed to load conversations');

        // Sort by date descending
        const current = data.map((row) => changeLog.current.apply(row, changesBefore));
        const sorted = current.sort((a, b) => {
          const dateA = new Date(a.started_at || a.created_at);
          const dateB = new Date(b.started_at || b.created_at);
          return dateB.getTime() - dateA.getTime();
        });

        const keepShown = cutShort && !append && listRef.current.conversations.length > 0;
        if (keepShown) {
          nextOffset = Math.max(listRef.current.offset, nextOffset);
          hasMoreData = listRef.current.hasMore;
        }
        setHasMore(hasMoreData);
        setOffset(nextOffset);

        // Use functional update to avoid conversations in dependency array
        setConversations((prev) => {
          const known = new Set(prev.map((row) => row.id));
          const newConversations = append
            ? [...prev, ...sorted.filter((row) => !known.has(row.id))]
            : keepShown
            ? mergeCutShortPage(prev, sorted)
            : sorted;
          // Save to cache
          setToCache(key, newConversations, nextOffset, hasMoreData);
          return newConversations;
        });
      } catch (err) {
        if (id !== requestId.current || reloadQueuedRef.current) return;
        setError(err instanceof Error ? err.message : 'Failed to load conversations');
        console.error('Failed to fetch conversations:', err);
      } finally {
        // Loading and the guard belong to the current filters, not to a dropped fetch
        if (id === requestId.current) {
          fetchingRef.current = false;
          if (reloadQueuedRef.current) {
            reloadQueuedRef.current = false;
            await runFetch(0);
          } else {
            setLoading(false);
          }
        }
      }
    },
    // Only depend on primitive values, not objects
    [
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

  // Read the list from the top, because something changed it
  const refresh = useCallback(async () => {
    // A callback from before the filters changed has nothing to say about this list
    if (cacheKey !== activeKeyRef.current) return;
    if (!fetchingRef.current) return fetchConversations(0);
    reloadQueuedRef.current = true;
    await runningRef.current;
  }, [cacheKey, fetchConversations]);

  // Initial fetch and refetch when filter params change
  useEffect(() => {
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
        setConversations(cached.conversations);
        setOffset(cached.nextOffset);
        setHasMore(cached.hasMore);
        setLoading(false);
        // A fresh cache starts no fetch, so clear the error left by the old filters
        setError(null);

        // If cache is stale, do background refresh
        if (isCacheStale(key)) {
          fetchConversations(0, false, true);
        }
      } else {
        // No cache, do normal fetch
        setConversations([]);
        setOffset(0);
        setHasMore(true);
        fetchConversations(0, false);
      }
    } else if (conversations.length === 0 && !cached) {
      // Initial load with no cache
      setOffset(0);
      setHasMore(true);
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
      fetchConversations(0, false, true); // Background refresh, skip cache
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

    await fetchConversations(offset, true);
  }, [loading, hasMore, offset, fetchConversations]);

  // A change that the server has recorded. Only known rows take it: a late one cannot
  // insert a conversation into another folder.
  const updateConversation = useCallback((id: string, changes: ConversationChanges) => {
    changeLog.current.record(id, changes);
    const update = (rows: Conversation[]) =>
      rows.map((row) => (row.id === id ? mergeChanges(row, changes) : row));
    setConversations(update);
    // The kept lists of other filters may show it too. Read those again when opened.
    const key = activeKeyRef.current;
    const cached = getFromCache(key);
    deleteCachePattern(invalidationPatterns.conversations);
    if (cached)
      setToCache(key, update(cached.conversations), cached.nextOffset, cached.hasMore);
  }, []);

  return {
    conversations,
    groupedConversations,
    // Until the effect above has run, the rows still belong to the previous filters.
    loading: loading || activeKeyRef.current !== cacheKey,
    error,
    hasMore,
    loadMore,
    refresh,
    updateConversation,
  };
}
