import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useConversation } from '@/hooks/useConversation';
import { ConversationSplitView } from '@/components/conversations/ConversationSplitView';
import type { Conversation } from '@/types/conversation';
import type { DailySummary } from '@/types/recap';
import type { Folder } from '@/types/folder';

// The real MergeActionBar and MoveFolderDialog render here, so the test presses
// Move and picks a folder the way a user does, and the page's move handler runs.
const harness = vi.hoisted(() => ({
  conversations: [] as Conversation[],
  recaps: [] as DailySummary[],
  search: vi.fn(),
  detail: vi.fn(),
  merge: vi.fn(),
  refresh: vi.fn(),
  remove: vi.fn(),
  deleteConversation: vi.fn(),
  bulkMoveConversationsToFolder: vi.fn(),
  showToast: vi.fn(),
  setContext: vi.fn(),
  getFolders: vi.fn(),
  getRecapDetail: vi.fn(),
}));

vi.mock('@tschk/moonshine-next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('framer-motion', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => children,
  motion: {
    div: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  },
}));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { displayName: 'Ada' } }),
}));
vi.mock('@/components/chat/ChatContext', () => ({
  useChat: () => ({ setContext: harness.setContext }),
}));
vi.mock('@/components/ui/Toast', () => ({
  useToast: () => ({ showToast: harness.showToast }),
}));
vi.mock('@/hooks/useLocalStorage', () => ({
  useLocalStorage: () => [480, vi.fn()],
}));
vi.mock('@/hooks/useConversations', () => ({
  useConversations: () => ({
    conversations: harness.conversations,
    loading: false,
    error: null,
    hasMore: false,
    loadMore: vi.fn(),
    updateConversation: vi.fn(),
    removeConversations: harness.remove,
    refresh: harness.refresh,
  }),
}));
vi.mock('@/hooks/useRecaps', () => ({
  useRecaps: () => ({
    recaps: harness.recaps,
    loading: false,
    error: null,
    refresh: vi.fn(),
    hasMore: false,
    loadMore: vi.fn(),
    getRecapDetail: harness.getRecapDetail,
  }),
}));
vi.mock('@/components/ui/TextSwap', () => ({ TextSwap: () => null }));
vi.mock('@/components/conversations/ConversationTile', () => ({
  ConversationTile: ({
    conversation: { id },
    onClick,
    isSelectionMode,
    onSelect,
    onEnterSelectionMode,
    isMerging,
  }: React.ComponentProps<typeof import('../ConversationTile').ConversationTile>) => (
    <button
      aria-busy={isMerging}
      onClick={() => (isSelectionMode ? onSelect?.(id) : onClick?.())}
      onDoubleClick={() => onEnterSelectionMode?.(id)}
    >
      {id}
    </button>
  ),
  ConversationTileSkeleton: () => null,
}));
vi.mock('@/components/conversations/ConversationDetailPanel', () => ({
  ConversationDetailPanel: ({ conversation }: { conversation: Conversation | null }) =>
    conversation && <div>Detail {conversation.id}</div>,
}));
vi.mock('@/components/recaps/GenerateRecapAction', () => ({
  GenerateRecapAction: () => null,
}));
vi.mock('@/components/recaps/RecapDetailPanel', () => ({ RecapDetailPanel: () => null }));
vi.mock('@/components/conversations/FolderTabs', () => ({
  FOLDER_ALL: 'all',
  FOLDER_STARRED: 'starred',
  FOLDER_ACTIVITY: 'activity',
  FolderTabs: ({ onSelectFolder }: { onSelectFolder: (id: string) => void }) => (
    <button onClick={() => onSelectFolder('starred')}>Starred</button>
  ),
  FolderTabsSkeleton: () => null,
}));
vi.mock('@/components/conversations/DateFilter', () => ({ DateFilter: () => null }));
vi.mock('@/components/conversations/DeleteConversationsDialog', () => ({
  DeleteConversationsDialog: ({
    isOpen,
    onConfirm,
  }: {
    isOpen: boolean;
    onConfirm: () => void;
  }) => (isOpen ? <button onClick={onConfirm}>Confirm delete</button> : null),
}));
vi.mock('@/components/conversations/FolderDialog', () => ({
  FolderDialog: () => null,
  DeleteFolderDialog: () => null,
}));
vi.mock('@/components/ui/ResizeHandle', () => ({ ResizeHandle: () => null }));
vi.mock('@/lib/api', () => ({
  getFolders: harness.getFolders,
  createFolder: vi.fn(),
  updateFolder: vi.fn(),
  deleteFolder: vi.fn(),
  bulkMoveConversationsToFolder: harness.bulkMoveConversationsToFolder,
  mergeConversations: harness.merge,
  getConversation: harness.detail,
  searchConversations: harness.search,
  getHomeFailurePlacement: async () => false,
  toggleStarred: vi.fn(),
  deleteConversation: harness.deleteConversation,
}));

const workFolder: Folder = {
  id: 'folder-work',
  name: 'Work',
  created_at: '2026-08-01T00:00:00Z',
};

function conversation(id: string, startedAt: string): Conversation {
  return {
    id,
    created_at: startedAt,
    started_at: startedAt,
    structured: { title: id, overview: `${id} overview`, emoji: '', category: 'other' },
  } as unknown as Conversation;
}

// Select the conversation, press Move and pick the Work folder in the dialog.
async function moveSelectionToWorkFolder() {
  render(<ConversationSplitView />);
  fireEvent.doubleClick(screen.getByRole('button', { name: 'team-sync' }));
  fireEvent.click(screen.getByRole('button', { name: 'Move' }));
  fireEvent.click(await screen.findByRole('button', { name: /Work/ }));
}

beforeEach(() => {
  harness.conversations = [conversation('team-sync', '2026-08-11T12:00:00Z')];
  harness.detail.mockReset().mockImplementation(async (id) => row(id));
  harness.search.mockReset();
  harness.merge.mockReset();
  harness.refresh.mockReset().mockResolvedValue(undefined);
  harness.bulkMoveConversationsToFolder.mockReset();
  harness.showToast.mockReset();
  harness.setContext.mockReset();
  harness.getFolders.mockReset().mockResolvedValue([workFolder]);
  harness.getRecapDetail.mockReset().mockResolvedValue(null);
});

describe('ConversationSplitView move to folder', () => {
  it('tells the user when the conversations could not be moved', async () => {
    harness.bulkMoveConversationsToFolder.mockRejectedValue(
      new Error('API error: 500 Internal Server Error'),
    );

    await moveSelectionToWorkFolder();

    await waitFor(() =>
      expect(harness.showToast).toHaveBeenCalledWith(
        'Failed to move conversations. Please try again.',
        'error',
      ),
    );
    expect(harness.bulkMoveConversationsToFolder).toHaveBeenCalledWith('folder-work', [
      'team-sync',
    ]);
    // The dialog stays open with its folders usable again, so the move can be retried.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Work/ })).toBeEnabled(),
    );
    expect(harness.refresh).not.toHaveBeenCalled();
  });

  it('closes the dialog without an error once the conversations have moved', async () => {
    harness.bulkMoveConversationsToFolder.mockResolvedValue(undefined);

    await moveSelectionToWorkFolder();

    await waitFor(() => expect(harness.refresh).toHaveBeenCalledOnce());
    expect(harness.bulkMoveConversationsToFolder).toHaveBeenCalledWith('folder-work', [
      'team-sync',
    ]);
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: /Work/ })).not.toBeInTheDocument(),
    );
    expect(harness.showToast).not.toHaveBeenCalled();
  });
});

it('says that folders could not be read, on the page and in Move, and reads them again', async () => {
  harness.getFolders.mockRejectedValue(new Error('offline'));
  render(<ConversationSplitView />);
  await screen.findByText('Folders couldn’t load. Try again.');
  fireEvent.doubleClick(screen.getByRole('button', { name: 'team-sync' }));
  fireEvent.click(screen.getByRole('button', { name: 'Move' }));
  expect(screen.getAllByText('Folders couldn’t load. Try again.')).toHaveLength(2);
  expect(screen.queryByText(/No folders yet/)).toBeNull();

  harness.getFolders.mockResolvedValue([workFolder]);
  fireEvent.click(screen.getAllByRole('button', { name: 'Retry' })[1]);
  expect((await screen.findAllByRole('button', { name: /Work/ })).length).toBeGreaterThan(
    0,
  );
  expect(screen.queryByText(/couldn’t load/)).toBeNull();
});

const row = (id: string) => conversation(id, '2026-08-11T12:00:00Z');
const button = (name: string) => screen.getByRole('button', { name });

function search() {
  const input = screen.getByRole('textbox');
  fireEvent.change(input, { target: { value: 'matches' } });
  fireEvent.keyDown(input, { key: 'Enter' });
}

it('previews, marks and merges only checked search hits', async () => {
  harness.conversations = [row('A')];
  harness.search.mockResolvedValue({
    items: [row('B'), row('C')],
    current_page: 1,
    total_pages: 1,
  });
  const pending = Promise.withResolvers<void>();
  harness.merge.mockReturnValue(pending.promise);
  render(<ConversationSplitView />);
  fireEvent.doubleClick(button('A'));
  search();
  fireEvent.click(await screen.findByText('B'));
  expect(button('Merge')).toBeDisabled();
  fireEvent.click(button('C'));
  expect(screen.getByText('2 selected')).toBeVisible();
  fireEvent.click(button('Merge'));
  expect(screen.getByText('Merge 2 conversations?')).toBeVisible();
  expect(screen.getAllByText('B')).toHaveLength(2);
  expect(screen.getAllByText('C')).toHaveLength(2);
  expect(screen.queryByText('A')).toBeNull();
  fireEvent.click(screen.getAllByRole('button', { name: 'Merge' })[1]);
  expect(harness.merge).toHaveBeenCalledWith(['B', 'C'], true);
  expect(button('B')).toHaveAttribute('aria-busy', 'true');
  expect(button('C')).toHaveAttribute('aria-busy', 'true');
  fireEvent.click(button('Clear search'));
  expect(button('A')).toHaveAttribute('aria-busy', 'false');
  await act(async () => pending.resolve());
  expect(harness.merge).toHaveBeenCalledOnce();
});

it('invalidates confirmation on folder and row changes, even with two remaining', async () => {
  harness.conversations = [
    row('A'),
    ...['B', 'C'].map((id) => ({ ...row(id), starred: true })),
  ];
  const view = render(<ConversationSplitView />);
  fireEvent.doubleClick(button('A'));
  fireEvent.click(button('B'));
  fireEvent.click(button('C'));
  fireEvent.click(button('Merge'));
  expect(screen.getByText('Merge 3 conversations?')).toBeVisible();
  fireEvent.click(await screen.findByText('Starred'));
  expect(screen.queryByText(/Merge .* conversations\?/)).toBeNull();
  expect(screen.getByText('2 selected')).toBeVisible();
  fireEvent.click(button('Merge'));
  expect(screen.getByText('Merge 2 conversations?')).toBeVisible();
  harness.conversations = harness.conversations.slice(0, 2);
  view.rerender(<ConversationSplitView />);
  expect(button('Merge')).toBeDisabled();
  expect(harness.merge).not.toHaveBeenCalled();
});

it.each([true, false])('ignores late detail A (failure %s)', async (fail) => {
  const a = Promise.withResolvers<Conversation>();
  harness.detail.mockReturnValueOnce(a.promise);
  harness.conversations = [row('A'), row('B')];
  render(<ConversationSplitView />);
  fireEvent.click(button('B'));
  await screen.findByText('Detail B');
  await act(async () => (fail ? a.reject(Error('late')) : a.resolve(row('A'))));
  expect(screen.getByText('Detail B')).toBeVisible();
  await waitFor(() =>
    expect(harness.setContext).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: 'B' }),
    ),
  );
});

it.each([true, false])('recovers offline detail (switch %s)', async (switching) => {
  harness.conversations = switching ? [row('A'), row('B')] : [row('B')];
  if (switching) harness.detail.mockResolvedValueOnce(row('A'));
  harness.detail.mockRejectedValueOnce(Error('offline'));
  render(<ConversationSplitView />);
  if (switching) {
    await screen.findByText('Detail A');
    fireEvent.click(button('B'));
  }
  await screen.findByText('Retry');
  expect(screen.queryByText('Detail A')).toBeNull();
  expect(harness.setContext).toHaveBeenLastCalledWith(null);
  fireEvent.click(button('Retry'));
  await screen.findByText('Detail B');
  await waitFor(() =>
    expect(harness.setContext).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: 'B' }),
    ),
  );
});

it('scrolls past twenty hits and stops on the last search page', async () => {
  const items = Array.from({ length: 20 }, (_, i) => row(String(i)));
  harness.search
    .mockResolvedValueOnce({ items, current_page: 1, total_pages: 2 })
    .mockResolvedValueOnce({ items: [row('last')], current_page: 2, total_pages: 2 });
  render(<ConversationSplitView />);
  search();
  await screen.findByText('19');
  const gallery = screen.getByTestId('conversation-gallery-scroller');
  fireEvent.scroll(gallery);
  await screen.findByText('last');
  expect(button('19')).toBeVisible();
  expect(harness.search).toHaveBeenLastCalledWith({
    query: 'matches',
    page: 2,
    perPage: 20,
  });
  fireEvent.scroll(gallery);
  expect(harness.search).toHaveBeenCalledTimes(2);
});

it('ignores an earlier detail editor completing after navigation', async () => {
  const { result, rerender } = renderHook((id) => useConversation(id), {
    initialProps: 'A',
  });
  await waitFor(() => expect(result.current.conversation?.id).toBe('A'));
  const finishEditingA = result.current.update;
  rerender('B');
  await waitFor(() => expect(result.current.conversation?.id).toBe('B'));
  act(() => finishEditingA('A', row('A')));
  expect(result.current.conversation?.id).toBe('B');
  const edit = row('B');
  act(() => result.current.update('B', edit));
  expect(result.current.conversation).toEqual(edit);
});

it('distinguishes failed search from no hits and retries the same query', async () => {
  harness.search.mockRejectedValueOnce(Error('offline')).mockResolvedValueOnce({
    items: [row('hit')],
    current_page: 1,
    total_pages: 1,
  });
  render(<ConversationSplitView />);
  search();
  const retry = await screen.findByRole('button', { name: 'Retry search' });
  expect(screen.queryByText('No conversations found')).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByText('hit')).toBeVisible();
  expect(harness.search).toHaveBeenLastCalledWith({
    query: 'matches',
    page: 1,
    perPage: 20,
  });
});

it('keeps earlier results when the next page fails and retries the search', async () => {
  harness.search
    .mockResolvedValueOnce({ items: [row('first')], current_page: 1, total_pages: 2 })
    .mockRejectedValueOnce(Error('offline'))
    .mockResolvedValueOnce({
      items: [row('first'), row('next')],
      current_page: 1,
      total_pages: 1,
    });
  render(<ConversationSplitView />);
  search();
  await screen.findByText('first');
  fireEvent.scroll(screen.getByTestId('conversation-gallery-scroller'));
  const retry = await screen.findByRole('button', { name: 'Retry search' });
  expect(button('first')).toBeVisible();
  fireEvent.click(retry);
  expect(await screen.findByText('next')).toBeVisible();
  expect(button('first')).toBeVisible();
  expect(harness.search).toHaveBeenLastCalledWith({
    query: 'matches',
    page: 1,
    perPage: 20,
  });
});

it('takes the deleted conversations out of the list when others could not be deleted', async () => {
  harness.conversations = [row('A'), row('B'), row('C')];
  harness.remove.mockReset();
  harness.deleteConversation.mockImplementation(async (id: string) => {
    if (id === 'B') throw new Error('offline');
  });
  const log = vi.spyOn(console, 'error').mockImplementation(() => {});
  render(<ConversationSplitView />);
  fireEvent.doubleClick(button('A'));
  fireEvent.click(button('B'));
  fireEvent.click(button('C'));
  fireEvent.click(button('Delete'));
  fireEvent.click(button('Confirm delete'));

  await waitFor(() => expect(harness.refresh).toHaveBeenCalledOnce());
  expect(harness.remove).toHaveBeenCalledWith(['A', 'C']);
  expect(harness.remove.mock.invocationCallOrder[0]).toBeLessThan(
    harness.refresh.mock.invocationCallOrder[0],
  );
  expect(harness.showToast).toHaveBeenCalledWith(
    'Failed to delete conversations. Please try again.',
    'error',
  );
  expect(screen.getByText('1 selected')).toBeVisible();
  log.mockRestore();
});
