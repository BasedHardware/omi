'use client';

import { useState, useCallback, useRef } from 'react';
import { searchConversations as searchConversationsApi } from '@/lib/api';
import {
  ConversationChangeLog,
  mergeChanges,
  type ConversationChanges,
} from '@/lib/conversationChanges';
import type { Conversation } from '@/types/conversation';

interface UseSearchConversationsReturn {
  results: Conversation[];
  loading: boolean;
  error: string | null;
  currentPage: number;
  totalPages: number;
  search: (query: string) => Promise<void>;
  loadMore: () => Promise<void>;
  clear: () => void;
  updateConversation: (id: string, changes: ConversationChanges) => void;
  /** Take out conversations that the server has deleted. */
  removeConversations: (ids: string[]) => void;
}

export function useSearchConversations(): UseSearchConversationsReturn {
  const [results, setResults] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const currentQueryRef = useRef<string>('');
  const requestId = useRef(0);
  const changeLog = useRef(new ConversationChangeLog());
  // A later page, or an answer on its way, may still hold a deleted conversation.
  const deletedIds = useRef(new Set<string>());
  const readRows = useCallback(
    (rows: Conversation[], changesBefore: number) =>
      rows
        .filter((row) => !deletedIds.current.has(row.id))
        .map((row) => changeLog.current.apply(row, changesBefore)),
    [],
  );

  const search = useCallback(
    async (query: string) => {
      const id = ++requestId.current;
      const changesBefore = changeLog.current.size;
      setError(null);
      if (!query.trim()) {
        setResults([]);
        setCurrentPage(1);
        setTotalPages(0);
        setLoading(false);
        currentQueryRef.current = '';
        return;
      }

      currentQueryRef.current = '';
      setLoading(true);
      try {
        const response = await searchConversationsApi({
          query,
          page: 1,
          perPage: 20,
        });

        if (id !== requestId.current) return;
        currentQueryRef.current = query;
        setResults(readRows(response.items, changesBefore));
        setCurrentPage(response.current_page);
        setTotalPages(response.total_pages);
      } catch (err) {
        if (id !== requestId.current) return;
        setError(err instanceof Error ? err.message : 'Search failed');
        console.error('Search error:', err);
      } finally {
        if (id === requestId.current) setLoading(false);
      }
    },
    [readRows],
  );

  const loadMore = useCallback(async () => {
    if (loading || currentPage >= totalPages || !currentQueryRef.current) {
      return;
    }

    setLoading(true);
    setError(null);

    const id = ++requestId.current;
    const changesBefore = changeLog.current.size;
    try {
      const response = await searchConversationsApi({
        query: currentQueryRef.current,
        page: currentPage + 1,
        perPage: 20,
      });

      if (id !== requestId.current) return;
      const more = readRows(response.items, changesBefore);
      setResults((prev) => [...prev, ...more]);
      setCurrentPage(response.current_page);
      setTotalPages(response.total_pages);
    } catch (err) {
      if (id !== requestId.current) return;
      setError(err instanceof Error ? err.message : 'Failed to load more results');
      console.error('Load more error:', err);
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [loading, currentPage, totalPages, readRows]);

  const clear = useCallback(() => {
    requestId.current += 1;
    setLoading(false);
    setResults([]);
    setCurrentPage(1);
    setTotalPages(0);
    setError(null);
    currentQueryRef.current = '';
  }, []);

  const updateConversation = useCallback((id: string, changes: ConversationChanges) => {
    changeLog.current.record(id, changes);
    setResults((rows) =>
      rows.map((row) => (row.id === id ? mergeChanges(row, changes) : row)),
    );
  }, []);

  const removeConversations = useCallback((ids: string[]) => {
    ids.forEach((id) => deletedIds.current.add(id));
    setResults((rows) => rows.filter((row) => !deletedIds.current.has(row.id)));
  }, []);

  return {
    results,
    loading,
    error,
    currentPage,
    totalPages,
    search,
    loadMore,
    clear,
    updateConversation,
    removeConversations,
  };
}
