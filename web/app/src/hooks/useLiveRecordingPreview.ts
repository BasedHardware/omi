'use client';

import { useEffect, useRef, useState } from 'react';
import { getLiveRecordingPreview } from '@/lib/api';
import { cacheSession, getCacheOwner } from '@/lib/cache';
import { isTitledDeviceRecording } from '@/lib/conversationTitle';
import type { Conversation } from '@/types/conversation';

interface Slot {
  owner: string;
  current: () => boolean;
  openId: string;
  /** Shown as open; gone from the open slot, but it may come back; or taken over by the list. */
  state: 'open' | 'left' | 'listed';
}

// This row belongs only to the visible gallery. It must never enter a page cache,
// pagination, search, or the processing poller.
export function useLiveRecordingPreview(
  owner: string | undefined,
  enabled: boolean,
  refresh: () => Promise<boolean>,
  conversations: Conversation[],
) {
  const [preview, setPreview] = useState<Slot & { row: Conversation | null }>();
  // Keep just the ID while hidden so a finish in another tab gets a list refresh.
  const slot = useRef<Slot | null>(null);
  const active = preview?.owner === owner && preview?.current() ? preview : undefined;
  const replaced = active?.openId && conversations.some((c) => c.id === active.openId);

  useEffect(() => {
    if (!owner || !enabled || owner !== getCacheOwner()) {
      setPreview(undefined);
      return;
    }
    const current = cacheSession();
    let timer: ReturnType<typeof setTimeout>;
    let request: AbortController | undefined;
    let disposed = false;
    async function poll() {
      if (document.hidden || disposed || !current() || !owner) return;
      const controller = new AbortController();
      request = controller;
      const valid = () => !controller.signal.aborted && !disposed && current();
      try {
        const response = await getLiveRecordingPreview(controller.signal);
        if (!valid()) return;
        // The server cannot say right now. That is not the end of the recording.
        if (!response.v3) return setPreview(undefined);
        const card = response.conversation;
        const row =
          card && card.tile_state === 'live' && isTitledDeviceRecording(card)
            ? card
            : null;
        // The ordinary list takes over in the same keyed tile. Keep it mounted
        // until a list read has answered, so a failed one is tried again next time.
        const held = () =>
          slot.current?.owner === owner && slot.current.current() ? slot.current : null;
        const before = held();
        if (before?.state === 'open' && before.openId !== row?.id) {
          const answered = await refresh();
          if (!valid() || !answered) return;
        }
        const last = held();
        if (row && last?.state === 'listed' && last.openId === row.id) return;
        slot.current = row
          ? { owner, current, openId: row.id, state: 'open' }
          : last && { ...last, state: last.state === 'listed' ? 'listed' : 'left' };
        setPreview(slot.current ? { ...slot.current, row } : undefined);
      } catch {
        if (valid()) setPreview(undefined);
      } finally {
        if (valid()) timer = setTimeout(poll, 60_000);
      }
    }
    function visibilityChanged() {
      clearTimeout(timer);
      request?.abort();
      if (document.hidden) setPreview(undefined);
      else void poll();
    }
    void poll();
    document.addEventListener('visibilitychange', visibilityChanged);
    return () => {
      disposed = true;
      clearTimeout(timer);
      request?.abort();
      document.removeEventListener('visibilitychange', visibilityChanged);
    };
  }, [owner, enabled, refresh]);

  // A late response must not bring the preview back after the real row was deleted.
  useEffect(() => {
    if (replaced && active && active.state !== 'listed') {
      const { owner, current, openId } = active;
      slot.current = { owner, current, openId, state: 'listed' };
      setPreview({ ...slot.current, row: null });
    }
  }, [active, replaced]);

  return enabled ? { row: replaced ? null : active?.row, openId: active?.openId } : {};
}
