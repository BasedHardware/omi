'use client';

import { useLayoutEffect, useRef } from 'react';
import { Button } from '@/components/ui/button';
import { nearestVerticalScroller } from '@/lib/scrollEdges';
import { useChat } from './ChatContext';

export function ChatHistoryButton() {
  const {
    chat: { historyStatus, loadOlder, isLoading, messages },
  } = useChat();
  const anchor = useRef<{ node: HTMLElement; height: number } | null>(null);

  // Home disables browser scroll anchoring. Keep the same row in view when
  // the requested page appears above it.
  useLayoutEffect(() => {
    if (isLoading || !anchor.current) return;
    const { node, height } = anchor.current;
    node.scrollTop += node.scrollHeight - height;
    anchor.current = null;
  }, [isLoading, messages]);

  if (historyStatus !== 'more' && historyStatus !== 'unavailable') return null;
  return (
    <Button
      variant="ghost"
      disabled={isLoading}
      onClick={(event) => {
        const node = nearestVerticalScroller(event.currentTarget);
        if (node && messages.length) anchor.current = { node, height: node.scrollHeight };
        void loadOlder();
      }}
    >
      {historyStatus === 'more' ? 'Load more results' : 'Retry'}
    </Button>
  );
}
