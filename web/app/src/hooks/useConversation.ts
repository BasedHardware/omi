'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import {
  isOpening,
  openConversation,
  readConversationDetail,
} from '@/lib/conversationOpen';
import {
  ConversationChangeLog,
  mergeChanges,
  type ConversationChanges,
} from '@/lib/conversationChanges';
import { getConversation } from '@/lib/api';
import type { Conversation } from '@/types/conversation';

interface UseConversationOptions {
  enabled?: boolean;
  userOpen?: boolean;
}

interface UseConversationReturn {
  conversation: Conversation | null;
  loading: boolean;
  error: string | null;
  refresh: () => Promise<void>;
  update: (id: string, changes: ConversationChanges) => void;
}

/**
 * Hook to fetch a single conversation by ID
 */
export function useConversation(
  id: string | null,
  options: UseConversationOptions = {},
): UseConversationReturn {
  const { enabled = true, userOpen = false } = options;
  const generation = useRef(0);
  const changeLog = useRef(new ConversationChangeLog());

  const [conversation, setConversation] = useState<Conversation | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [loadedId, setLoadedId] = useState<string | null>(null);

  const fetchConversation = useCallback(
    async (open: boolean) => {
      const request = ++generation.current;
      setLoadedId(id);
      if (!enabled || !id) {
        setLoading(false);
        return;
      }

      try {
        setLoading(true);
        setError(null);

        // A read that is joined may have started before any of the changes.
        const changesBefore = isOpening(id) ? 0 : changeLog.current.size;
        const data = await (open ? openConversation(id) : readConversationDetail(id));
        if (request !== generation.current) return;
        if (data.id !== id) throw new Error('Unexpected conversation');
        setConversation(changeLog.current.apply(data, changesBefore));
      } catch (err) {
        if (request !== generation.current) return;
        setError(
          err instanceof Error && err.message
            ? err.message
            : 'Failed to load conversation',
        );
        console.error('Failed to fetch conversation:', err);
      } finally {
        if (request === generation.current) setLoading(false);
      }
    },
    [enabled, id],
  );

  useEffect(() => {
    void fetchConversation(userOpen);
    return () => {
      generation.current++;
    };
  }, [fetchConversation, userOpen]);

  const writing = conversation?.id === id && conversation?.tile_state === 'writing';
  useEffect(() => {
    if (!enabled || !id || !writing) return;
    let cancelled = false;
    let delay = 2000;
    const poll = async () => {
      try {
        const changesBefore = changeLog.current.size;
        const next = await getConversation(id, 'poll');
        if (cancelled) return;
        setConversation(changeLog.current.apply(next, changesBefore));
        if (next.tile_state !== 'writing') return;
      } catch {
        // Keep the readable transcript on transient failures.
      }
      delay = Math.min(15000, delay * 1.5);
      if (!cancelled) timer = setTimeout(poll, delay);
    };
    let timer = setTimeout(poll, delay);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [enabled, id, writing]);

  const refresh = useCallback(async () => {
    await fetchConversation(false);
  }, [fetchConversation]);

  const update = useCallback((changedId: string, changes: ConversationChanges) => {
    changeLog.current.record(changedId, changes);
    // A previous panel can finish saving after the user opens another row.
    setConversation((current) =>
      current?.id === changedId ? mergeChanges(current, changes) : current,
    );
  }, []);

  const active = enabled && !!id;
  return {
    conversation: active && conversation?.id === id ? conversation : null,
    loading: active && (loadedId !== id || loading),
    error: active && loadedId === id ? error : null,
    refresh,
    update,
  };
}
