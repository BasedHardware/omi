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
  bulkMoveConversationsToFolder: vi.fn(),
  showToast: vi.fn(),
  setContext: vi.fn(),
  getFolders: vi.fn(),
  createFolder: vi.fn(),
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
    replaceConversation: vi.fn(),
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
  FolderTabs: ({
    onSelectFolder,
    onCreateFolder,
  }: {
    onSelectFolder: (id: string) => void;
    onCreateFolder: () => void;
  }) => (
    <>
      <button onClick={() => onSelectFolder('starred')}>Starred</button>
      <button onClick={() => onSelectFolder('folder-work')}>Folder tab</button>
      <button onClick={onCreateFolder}>New folder</button>
    </>
  ),
  FolderTabsSkeleton: () => null,
}));
vi.mock('@/components/conversations/DateFilter', () => ({
  DateFilter: ({
    onRangeChange,
  }: {
    onRangeChange: (range: { start: Date; end: Date }) => void;
  }) => (
    <button
      onClick={() =>
        onRangeChange({ start: new Date(2026, 7, 11), end: new Date(2026, 7, 11) })
      }
    >
      Pick a day
    </button>
  ),
}));
vi.mock('@/components/conversations/DeleteConversationsDialog', () => ({
  DeleteConversationsDialog: () => null,
}));
vi.mock('@/components/conversations/FolderDialog', () => ({
  FolderDialog: ({
    isOpen,
    onSubmit,
  }: {
    isOpen: boolean;
    onSubmit: (data: { name: string }) => void;
  }) => isOpen && <button onClick={() => onSubmit({ name: 'New' })}>Save folder</button>,
  DeleteFolderDialog: () => null,
}));
vi.mock('@/components/ui/ResizeHandle', () => ({ ResizeHandle: () => null }));
vi.mock('@/lib/api', () => ({
  getFolders: harness.getFolders,
  createFolder: harness.createFolder,
  updateFolder: vi.fn(),
  deleteFolder: vi.fn(),
  bulkMoveConversationsToFolder: harness.bulkMoveConversationsToFolder,
  mergeConversations: harness.merge,
  getConversation: harness.detail,
  searchConversations: harness.search,
  getHomeFailurePlacement: async () => false,
  toggleStarred: vi.fn(),
  deleteConversation: vi.fn(),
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

it('tells the user when a folder could not be saved', async () => {
  harness.createFolder.mockRejectedValueOnce(new Error('offline'));
  render(<ConversationSplitView />);
  fireEvent.click(await screen.findByRole('button', { name: 'New folder' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Save folder' }));
  await waitFor(() =>
    expect(harness.showToast).toHaveBeenCalledWith(
      'Failed to save folder. Please try again.',
      'error',
    ),
  );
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

it('searches only the chosen folder and dates', async () => {
  harness.search.mockResolvedValue({
    items: [{ ...row('in-work'), folder_id: 'folder-work' }, row('elsewhere')],
    current_page: 1,
    total_pages: 2,
  });
  render(<ConversationSplitView />);
  fireEvent.click(await screen.findByRole('button', { name: 'Folder tab' }));
  fireEvent.click(button('Pick a day'));
  search();

  expect(await screen.findByText('in-work')).toBeVisible();
  expect(screen.queryByText('elsewhere')).toBeNull();
  expect(screen.getByText('1 result')).toBeVisible();
  const dates = {
    startDate: new Date(2026, 7, 11),
    endDate: new Date(2026, 7, 11, 23, 59, 59, 999),
  };
  expect(harness.search).toHaveBeenLastCalledWith(expect.objectContaining(dates));

  // The folder hid part of the page, so the rest stays reachable without scrolling.
  fireEvent.click(button('Load more results'));
  await waitFor(() => expect(harness.search).toHaveBeenCalledTimes(2));
  expect(harness.search).toHaveBeenLastCalledWith(
    expect.objectContaining({ page: 2, ...dates }),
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
  act(() => finishEditingA(row('A')));
  expect(result.current.conversation?.id).toBe('B');
  const edit = row('B');
  act(() => result.current.update(edit));
  expect(result.current.conversation).toBe(edit);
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
