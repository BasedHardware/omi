import { renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { useConversation } from '@/hooks/useConversation';
import { getConversation } from '@/lib/api';
import { clearAllCache } from '@/lib/cache';
import { startConversationLink } from '@/lib/conversationOpen';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'fixture' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));

it('bypasses a cached outline, joins the click and polls until notes survive a restore', async () => {
  const requests: string[] = [];
  let dispatches = 0;
  let state = 'unopened';
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    const marked = new Headers(init.headers).get('X-Omi-Recording-Detail');
    const poll = url.endsWith('?status_poll=1');
    requests.push(marked === '1' ? 'open' : poll ? 'poll' : 'read');
    if (marked === '1' && state === 'unopened') {
      state = 'writing';
      dispatches++;
    } else if (poll && state === 'writing') {
      state = 'ready';
    }
    return Response.json({
      id: 'link',
      status: 'completed',
      tile_state: state === 'writing' ? 'writing' : 'done',
      structured: { overview: state === 'ready' ? 'Notes' : '' },
    });
  });
  try {
    await getConversation('link');
    startConversationLink('link');
    const detail = renderHook(() => useConversation('link'), { reactStrictMode: true });
    const notes = () => detail.result.current.conversation?.structured.overview;
    await waitFor(() => expect(notes()).toBe('Notes'), { timeout: 4000 });
    detail.unmount();
    clearAllCache();
    const restore = renderHook(() => useConversation('link'));
    await waitFor(() => expect(restore.result.current.conversation?.structured.overview).toBe('Notes'));
    restore.unmount();
    startConversationLink('link');
    const repeat = renderHook(() => useConversation('link'));
    await waitFor(() => expect(repeat.result.current.conversation?.structured.overview).toBe('Notes'));
    repeat.unmount();
    expect(requests).toEqual(['read', 'open', 'poll', 'read', 'open']);
    expect(dispatches).toBe(1);
  } finally {
    vi.unstubAllGlobals();
    clearAllCache();
  }
});
