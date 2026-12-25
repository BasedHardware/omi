'use client';

import { useState, useEffect, useCallback, useRef, useMemo } from 'react';
import { getConversations, GetConversationsParams } from '@/lib/api';
import type { Conversation, GroupedConversations } from '@/types/conversation';
import { formatRelativeDate } from '@/lib/utils';
import { isConversationProcessing } from '@/lib/conversationHome';
import {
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
  offset: number; // where the next page starts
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
  return cached ? cached.data : null;
}

function isCacheStale(key: string): boolean {
  const cached = getCache<CacheEntry>(key);
  return cached ? cached.isStale : true;
}

function setToCache(
  key: string,
  conversations: Conversation[],
  offset: number,
  hasMore: boolean,
): void {
  setCache<CacheEntry>(key, { conversations, offset, hasMore }, CACHE_TTL.MEDIUM);
}

// How many pages in a row may hold only hidden rows before the load gives up.
const MAX_HIDDEN_PAGES = 10;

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
  replaceConversation: (conversation: Conversation) => void;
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
  const [offset, setOffset] = useState(cachedEntry?.offset || 0);
  const [hasMore, setHasMore] = useState(cachedEntry?.hasMore ?? true);
  const [hasProcessing, setHasProcessing] = useState(false);

  // Track previous params to detect changes
  const prevStartDate = useRef(params.startDate?.getTime());
  const prevEndDate = useRef(params.endDate?.getTime());
  const prevFolderId = useRef(params.folderId);
  const prevStarred = useRef(params.starred);

  // Track if a fetch is in progress to prevent concurrent fetches
  const fetchingRef = useRef(false);
  const replacementGeneration = useRef(0);
  // Cache key of the filters the list belongs to. A fetch that returns after the
  // filters changed was for another list, so its response is dropped.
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
  const fetchConversations = useCallback(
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

      const generation = replacementGeneration.current;
      try {
        // Only show loading spinner if not a background refresh and no cached data
        if (!backgroundRefresh) {
          setLoading(true);
        }
        setError(null);

        let data: Conversation[] = [];
        let nextOffset = currentOffset;
        let hasMoreData = true;
        // A page of hidden rows is empty but not the end: read on to something to show.
        for (let i = 0; i < MAX_HIDDEN_PAGES && !data.length && hasMoreData; i++) {
          let serverPage: { storageRows: number; hasMore: boolean } | undefined;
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
          if (
            key !== activeKeyRef.current ||
            generation !== replacementGeneration.current
          )
            return;

          // A page that moved past nothing cannot be continued, whatever it says.
          hasMoreData = serverPage
            ? serverPage.hasMore && serverPage.storageRows > 0
            : data.length === limit;
          nextOffset += serverPage?.storageRows ?? limit;
        }
        // Still nothing to show and not at the end: the list is not known to be empty.
        if (!data.length && hasMoreData && !append)
          throw new Error('Failed to load conversations');

        // Sort by date descending
        const sorted = data.sort((a, b) => {
          const dateA = new Date(a.started_at || a.created_at);
          const dateB = new Date(b.started_at || b.created_at);
          return dateB.getTime() - dateA.getTime();
        });

        setHasMore(hasMoreData);
        setOffset(nextOffset);

        // Use functional update to avoid conversations in dependency array
        setConversations((prev) => {
          const newConversations = append ? [...prev, ...sorted] : sorted;
          // Save to cache
          setToCache(key, newConversations, nextOffset, hasMoreData);
          return newConversations;
        });
      } catch (err) {
        if (key !== activeKeyRef.current) return;
        setError(err instanceof Error ? err.message : 'Failed to load conversations');
        console.error('Failed to fetch conversations:', err);
      } finally {
        // Loading and the guard belong to the current filters, not to a dropped fetch
        if (key === activeKeyRef.current) {
          setLoading(false);
          fetchingRef.current = false;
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
      fetchingRef.current = false;
    }

    // If filter params changed, check cache for new filter
    if (startDateChanged || endDateChanged || folderIdChanged || starredChanged) {
      if (cached) {
        // Load from cache immediately
        setConversations(cached.conversations);
        setOffset(cached.offset);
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
        // Cache was invalidated, do a fresh fetch
        fetchConversations(0, false, false);
      }
    });
    return unsubscribe;
  }, [fetchConversations]);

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

  // Refresh conversations (reset and reload)
  const refresh = useCallback(async () => {
    setOffset(0);
    setHasMore(true);
    await fetchConversations(0, false);
  }, [fetchConversations]);

  // Retry's response is authoritative even if the subsequent refresh fails.
  // Replace only known rows; a late result cannot insert into another folder.
  const replaceConversation = useCallback(
    (updated: Conversation) => {
      if (activeKeyRef.current !== cacheKey) return;
      replacementGeneration.current += 1;
      setConversations((rows) =>
        rows.map((row) => (row.id === updated.id ? updated : row)),
      );
      const cached = getFromCache(cacheKey);
      if (cached)
        setToCache(
          cacheKey,
          cached.conversations.map((row) => (row.id === updated.id ? updated : row)),
          cached.offset,
          cached.hasMore,
        );
    },
    [cacheKey],
  );

  return {
    conversations,
    groupedConversations,
    loading,
    error,
    hasMore,
    loadMore,
    refresh,
    replaceConversation,
  };
}
