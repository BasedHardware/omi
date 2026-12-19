import type { MouseEvent } from 'react';
import { getConversation } from './api';
import { deduplicatedFetch, pendingFetch } from './cache';
import type { Conversation } from '@/types/conversation';

// Start the marked request at the click. The destination can join it or read
// its cached result. No intent survives in the URL or browser history.
export function openConversation(id: string) {
  return deduplicatedFetch(`open:${id}`, () => getConversation(id, 'open'));
}

export function readConversationDetail(id: string) {
  return pendingFetch<Conversation>(`open:${id}`) ?? getConversation(id, 'read');
}

export function startConversationLink(id: string, event?: MouseEvent) {
  if (
    event &&
    (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey ||
      event.shiftKey || event.altKey)
  ) return false;
  // The destination handles load errors. A navigation may also be abandoned.
  void openConversation(id).catch(() => {});
  return true;
}
