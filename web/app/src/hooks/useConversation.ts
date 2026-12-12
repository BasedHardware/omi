'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { getConversation } from '@/lib/api';
import type { Conversation } from '@/types/conversation';

interface UseConversationOptions {
  enabled?: boolean;
}

interface UseConversationReturn {
  conversation: Conversation | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  update: (conversation: Conversation) => void;
}

/**
 * Hook to fetch a single conversation by ID
 */
export function useConversation(
  id: string | null,
  options: UseConversationOptions = {},
): UseConversationReturn {
  const { enabled = true } = options;

  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const request = useRef(0);
  const [loadedId, setLoadedId] = useState<string | null>(null);

  const fetchConversation = useCallback(async () => {
    const token = ++request.current;
    setLoadedId(id);
    setConversation(null);
    setError(null);
    if (!enabled || !id) {
      setLoading(false);
      return;
    }

    try {
      setLoading(true);

      const data = await getConversation(id);
      if (token !== request.current) return;
      if (data.id !== id) throw new Error('Unexpected conversation');
      setConversation(data);
    } catch (err) {
      if (token !== request.current) return;
      setError(
        err instanceof Error && err.message ? err.message : 'Failed to load conversation',
      );
      console.error('Failed to fetch conversation:', err);
    } finally {
      if (token === request.current) setLoading(false);
    }
  }, [enabled, id]);

  useEffect(() => {
    void fetchConversation();
    return () => {
      request.current++;
    };
  }, [fetchConversation]);

  const update = useCallback((updated: Conversation) => {
    // A previous panel can finish saving after the user opens another row.
    setConversation((current) => (current?.id === updated.id ? updated : current));
  }, []);

  const active = enabled && !!id;
  return {
    conversation: active && conversation?.id === id ? conversation : null,
    loading: active && (loadedId !== id || loading),
    error: active && loadedId === id ? error : null,
    refresh: fetchConversation,
    update,
  };
}
