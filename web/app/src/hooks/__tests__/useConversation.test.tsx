import { renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { getConversation } from '@/lib/api';
import { useConversation } from '@/hooks/useConversation';
import type { Conversation } from '@/types/conversation';

vi.mock('@/lib/api', () => ({ getConversation: vi.fn() }));

it('distinguishes a click on the auto-selected row from preview and subsequent polls', async () => {
  const outline = { id: 'c', status: 'completed', tile_state: 'done' } as Conversation;
  const ready = { ...outline, structured: { overview: 'Notes' } } as Conversation;
  vi.mocked(getConversation)
    .mockResolvedValueOnce(outline)
    .mockResolvedValueOnce({ ...outline, tile_state: 'writing' })
    .mockResolvedValueOnce(ready);
  const { result, rerender } = renderHook((userOpen) => useConversation('c', { userOpen }), {
    initialProps: false,
  });
  await waitFor(() => expect(result.current.conversation).toBe(outline));
  rerender(true);
  await waitFor(() => expect(result.current.conversation).toBe(ready), { timeout: 4000 });
  expect(vi.mocked(getConversation).mock.calls).toEqual([['c', 'read'], ['c', 'open'], ['c', 'poll']]);
});
