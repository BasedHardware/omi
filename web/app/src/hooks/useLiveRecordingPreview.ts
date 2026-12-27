'use client';

import { useEffect, useRef, useState } from 'react';
import { getLiveRecordingPreview } from '@/lib/api';
import { cacheSession, getCacheOwner } from '@/lib/cache';
import { isTitledDeviceRecording } from '@/lib/conversationTitle';
import type { Conversation } from '@/types/conversation';

interface Slot {
  owner: string;
  current: () => boolean;
  pinnedId: string;
  finished: boolean;
}

// This row belongs only to the visible gallery. It must never enter a page cache,
// pagination, search, or the processing poller.
export function useLiveRecordingPreview(
  owner: string | undefined,
  enabled: boolean,
  refresh: () => Promise<void>,
  conversations: Conversation[],
) {
  const [preview, setPreview] = useState<Slot & { row: Conversation | null }>();
  // Keep just the ID while hidden so a finish in another tab gets a list refresh.
  const slot = useRef<Slot | null>(null);
  const active = preview?.owner === owner && preview?.current() ? preview : undefined;
  const replaced =
    active?.pinnedId && conversations.some((c) => c.id === active.pinnedId);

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
        const card = response.v3 && response.conversation;
        const row =
          card && card.tile_state === 'live' && isTitledDeviceRecording(card)
            ? card
            : null;
        // The ordinary list takes over in the same keyed tile. Keep it mounted
        // until the list has had a chance to show the processing/finished row.
        const last = slot.current;
        const previous = last?.owner === owner && last.current() ? last : null;
        if (previous && !previous.finished && previous.pinnedId !== row?.id)
          await refresh();
        if (!valid()) return;
        if (row && previous?.finished && previous.pinnedId === row.id) return;
        slot.current = row
          ? { owner, current, pinnedId: row.id, finished: false }
          : previous && { ...previous, finished: true };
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
    if (replaced && active?.row) {
      const { owner, current, pinnedId } = active;
      slot.current = { owner, current, pinnedId, finished: true };
      setPreview({ ...slot.current, row: null });
    }
  }, [active, replaced]);

  return enabled
    ? { row: replaced ? null : active?.row, pinnedId: active?.pinnedId }
    : {};
}
