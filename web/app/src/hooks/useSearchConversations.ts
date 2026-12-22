'use client';

import { useState, useCallback, useRef } from 'react';
import { searchConversations as searchConversationsApi } from '@/lib/api';
import type { Conversation } from '@/types/conversation';

interface UseSearchConversationsReturn {
  results: Conversation[];
  loading: boolean;
  error: 'search' | 'more' | null;
  currentPage: number;
  totalPages: number;
  search: (query: string) => Promise<void>;
  loadMore: () => Promise<void>;
  clear: () => void;
  replaceConversation: (conversation: Conversation) => void;
}

export function useSearchConversations(): UseSearchConversationsReturn {
  const [results, setResults] = useState<Conversation[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<UseSearchConversationsReturn['error']>(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const currentQueryRef = useRef<string>('');
  const replacementGeneration = useRef(0);

  const search = useCallback(async (query: string) => {
    const generation = ++replacementGeneration.current;
    setError(null);
    // Hits stay until a new response replaces them (contracts/parity); paging does not.
    if (!query.trim()) setResults([]);
    if (!query.trim() || currentQueryRef.current !== query) {
      setCurrentPage(1);
      setTotalPages(0);
    }
    if (!query.trim()) {
      setLoading(false);
      currentQueryRef.current = '';
      return;
    }

    currentQueryRef.current = query;
    setLoading(true);
    try {
      const response = await searchConversationsApi({
        query,
        page: 1,
        perPage: 20,
      });

      if (generation !== replacementGeneration.current) return;
      setResults(response.items);
      setCurrentPage(response.current_page);
      setTotalPages(response.total_pages);
    } catch (err) {
      if (generation !== replacementGeneration.current) return;
      setError('search');
      console.error('Search error:', err);
    } finally {
      if (generation === replacementGeneration.current) setLoading(false);
    }
  }, []);

  const loadMore = useCallback(async () => {
    if (loading || currentPage >= totalPages || !currentQueryRef.current) {
      return;
    }

    setLoading(true);
    setError(null);

    const generation = replacementGeneration.current;
    try {
      const response = await searchConversationsApi({
        query: currentQueryRef.current,
        page: currentPage + 1,
        perPage: 20,
      });

      if (generation !== replacementGeneration.current) return;
      setResults((prev) => [...prev, ...response.items]);
      setCurrentPage(response.current_page);
      setTotalPages(response.total_pages);
    } catch (err) {
      if (generation !== replacementGeneration.current) return;
      setError('more');
      console.error('Load more error:', err);
    } finally {
      if (generation === replacementGeneration.current) setLoading(false);
    }
  }, [loading, currentPage, totalPages]);

  const clear = useCallback(() => {
    void search('');
  }, [search]);

  const replaceConversation = useCallback((updated: Conversation) => {
    replacementGeneration.current += 1;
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
