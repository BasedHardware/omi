import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

/**
 * Deleting on the Conversations page, with its real hooks, API client and cache. Only the
 * server is made up. It answers a delete when the test says so.
 */
vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { uid: 'made-up', displayName: 'Ada Example' } }),
}));
const showToast = vi.hoisted(() => vi.fn());
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast }) }));
vi.mock('@/components/ui/TextSwap', () => ({ TextSwap: () => null }));
vi.mock('@/components/chat/ChatContext', () => {
  const context = { setContext: () => {} };
  return { useChat: () => context };
});
vi.mock('@tschk/moonshine-next/navigation', () => {
  const query = new URLSearchParams();
  return { useSearchParams: () => query };
});
vi.mock('@/components/conversations/ConversationDetailPanel', () => ({
  ConversationDetailPanel: () => null,
}));
vi.mock('@/components/conversations/ConversationTile', () => ({
  ConversationTile: ({
    conversation,
    onSelect,
    onEnterSelectionMode,
  }: React.ComponentProps<
    typeof import('@/components/conversations/ConversationTile').ConversationTile
  >) => (
    <button
      onClick={() => onSelect?.(conversation.id)}
      onDoubleClick={() => onEnterSelectionMode?.(conversation.id)}
    >
      {conversation.structured.title}
    </button>
  ),
  ConversationTileSkeleton: () => null,
}));

import { ConversationSplitView } from '@/components/conversations/ConversationSplitView';
import { cacheKeys, getCache, setCache, setCacheOwner } from '@/lib/cache';

const row = (id: string) => ({
  id,
  created_at: '2026-01-01T09:00:00Z',
  status: 'completed',
  structured: { title: `Talk ${id}` },
});
const deletes = new Map<string, (status: number) => void>();
let requests: string[] = [];
/** The search index forgets a deleted conversation later than the account does. */
let searchPages: string[][];

beforeEach(() => {
  setCacheOwner(null);
  setCacheOwner('first');
  deletes.clear();
  requests = [];
  searchPages = [['a', 'b', 'c']];
  showToast.mockClear();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const path = input.replace('/api/proxy', '');
      const method = init.method ?? 'GET';
      requests.push(`${method} ${path}`);
      if (method === 'DELETE') {
        const status = await new Promise<number>((answer) =>
          deletes.set(path.replace(/.*\/|\?.*/g, ''), answer),
        );
        return new Response(status === 204 ? null : '{}', { status });
      }
      if (path === '/v1/conversations/search') {
        const { page } = JSON.parse(String(init.body)) as { page: number };
        return Response.json({
          items: searchPages[page - 1].map(row),
          current_page: page,
          total_pages: searchPages.length,
        });
      }
      if (path.startsWith('/v1/conversations?'))
        return Response.json(['a', 'b', 'c'].map(row));
      return Response.json(path.startsWith('/v1/folders') ? [] : {});
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const talk = (id: string) => screen.queryByRole('button', { name: `Talk ${id}` });
const button = (name: string) => screen.getAllByRole('button', { name }).at(-1)!;
const answer = (id: string, status = 204) => act(async () => deletes.get(id)!(status));

async function deleteAandB() {
  fireEvent.doubleClick(talk('a')!);
  fireEvent.click(talk('b')!);
  fireEvent.click(button('Delete'));
  fireEvent.click(button('Delete'));
  await waitFor(() => expect(deletes.size).toBe(2));
}

async function search() {
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: 'talk' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await waitFor(() => expect(requests).toContain('POST /v1/conversations/search'));
  await waitFor(() => expect(talk('a')).toBeVisible());
}

it('stops a slow delete with the sign-in that started it', async () => {
  render(<ConversationSplitView />);
  await waitFor(() => expect(talk('a')).toBeVisible());
  await deleteAandB();
  await answer('a');

  setCacheOwner('second');
  const key = cacheKeys.conversations();
  const theirs = { conversations: [row('x')], nextOffset: 1, hasMore: false };
  setCache(key, theirs);
  requests = [];
  await answer('b');
  await act(async () => {});

  expect(getCache(key)?.data).toBe(theirs);
  expect(requests).toEqual([]);
  expect(showToast).not.toHaveBeenCalled();
  expect(talk('a')).toBeVisible();
});

it('takes a deleted conversation out of search, also from a later page', async () => {
  searchPages = [
    ['a', 'b', 'c'],
    ['a', 'd'],
  ];
  render(<ConversationSplitView />);
  await waitFor(() => expect(talk('a')).toBeVisible());
  await search();
  await deleteAandB();
  await answer('a');
  await answer('b', 500);

  await waitFor(() => expect(talk('a')).toBeNull());
  expect(talk('b')).toBeVisible();
  expect(screen.getByText('1 selected')).toBeVisible();

  fireEvent.scroll(screen.getByTestId('conversation-gallery-scroller'));
  await waitFor(() => expect(talk('d')).toBeVisible());
  expect(talk('a')).toBeNull();
});
