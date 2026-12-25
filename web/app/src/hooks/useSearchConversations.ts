'use client';

import { useState, useCallback, useRef } from 'react';
import { searchConversations as searchConversationsApi } from '@/lib/api';
import type { Conversation } from '@/types/conversation';

interface UseSearchConversationsReturn {
  results: Conversation[];
  loading: boolean;
  error: string | null;
  currentPage: number;
  totalPages: number;
  search: (query: string, startDate?: Date, endDate?: Date) => Promise<void>;
  loadMore: () => Promise<void>;
  clear: () => void;
  replaceConversation: (conversation: Conversation) => void;
}

export function useSearchConversations(): UseSearchConversationsReturn {
  const [results, setResults] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const currentQueryRef = useRef<string>('');
  const currentDatesRef = useRef<{ startDate?: Date; endDate?: Date }>({});
  const requestId = useRef(0);

  const search = useCallback(async (query: string, startDate?: Date, endDate?: Date) => {
    const id = ++requestId.current;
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
        startDate,
        endDate,
      });

      if (id !== requestId.current) return;
      currentQueryRef.current = query;
      currentDatesRef.current = { startDate, endDate };
      setResults(response.items);
      setCurrentPage(response.current_page);
      setTotalPages(response.total_pages);
    } catch (err) {
      if (id !== requestId.current) return;
      setError(err instanceof Error ? err.message : 'Search failed');
      console.error('Search error:', err);
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, []);

  const loadMore = useCallback(async () => {
    if (loading || currentPage >= totalPages || !currentQueryRef.current) {
      return;
    }

    setLoading(true);
    setError(null);

    const id = ++requestId.current;
    try {
      const response = await searchConversationsApi({
        query: currentQueryRef.current,
        page: currentPage + 1,
        perPage: 20,
        ...currentDatesRef.current,
      });

      if (id !== requestId.current) return;
      setResults((prev) => [...prev, ...response.items]);
      setCurrentPage(response.current_page);
      setTotalPages(response.total_pages);
    } catch (err) {
      if (id !== requestId.current) return;
      setError(err instanceof Error ? err.message : 'Failed to load more results');
      console.error('Load more error:', err);
    } finally {
      if (id === requestId.current) setLoading(false);
    }
  }, [loading, currentPage, totalPages]);

  const clear = useCallback(() => {
    requestId.current += 1;
    setLoading(false);
    setResults([]);
    setCurrentPage(1);
    setTotalPages(0);
    setError(null);
    currentQueryRef.current = '';
  }, []);

  const replaceConversation = useCallback((updated: Conversation) => {
    requestId.current += 1;
    setLoading(false);
    setResults((rows) => rows.map((row) => (row.id === updated.id ? updated : row)));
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
    replaceConversation,
  };
}
