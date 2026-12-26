// The page with its real list, search and detail hooks and its real tile and detail
// pane. Only the server is replaced.
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { Conversation } from '@/types/conversation';

const api = vi.hoisted(() => ({
  getConversations: vi.fn(),
  searchConversations: vi.fn(),
  getConversation: vi.fn(),
  toggleStarred: vi.fn(),
  updateConversationTitle: vi.fn(),
  reprocessConversation: vi.fn(),
}));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  ...api,
  getHomeFailurePlacement: vi.fn(async () => false),
  getFolders: vi.fn(async () => []),
  getConversationAudioUrls: vi.fn(async () => []),
}));
vi.mock('@tschk/moonshine-next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@tschk/moonshine-next/dynamic', () => ({ default: () => () => null }));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { uid: 'u1', displayName: 'Ada' } }),
}));
vi.mock('@/components/chat/ChatContext', () => ({
  useChat: () => ({ setContext: vi.fn() }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@/hooks/useLocalStorage', () => ({ useLocalStorage: () => [480, vi.fn()] }));
vi.mock('@/hooks/useRecaps', () => ({
  useRecaps: () => ({ recaps: [], loading: false, error: null, hasMore: false }),
}));
vi.mock('@/hooks/usePeople', () => ({ usePeople: () => ({ people: [] }) }));
vi.mock('@/hooks/useScreenFrames', () => ({
  useScreenFrames: () => ({ frameSet: null }),
}));

import { ConversationSplitView } from '@/components/conversations/ConversationSplitView';
import { clearAllCache, invalidateCache, invalidationPatterns } from '@/lib/cache';

function deferred<T = void>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => (resolve = done));
  return { promise, resolve };
}

const OLD = 'Untitled talk';
const NEW = 'Launch plan';
function conversation(extra: Partial<Conversation> = {}): Conversation {
  return {
    id: 'c1',
    created_at: '2026-08-11T12:00:00Z',
    started_at: '2026-08-11T12:00:00Z',
    starred: false,
    status: 'completed',
    structured: { title: OLD, overview: 'Notes', emoji: '', category: 'other' },
    ...extra,
  } as Conversation;
}
// As the search route answers it: a loose copy with a date of its own.
const found = () => [conversation({ started_at: '2026-08-10T12:00:00Z' })];

const tile = () => screen.getByRole('button', { name: /^Conversation: / });
const star = () => within(tile()).getByRole('button', { name: /star conversation/i });
const paneTitle = () => screen.getByTitle('Double-click to edit');
// The Starred tab says the same word.
const paneStar = () =>
  screen.getAllByText('Starred').find((label) => label.closest('.text-warning')) ?? null;

async function open() {
  render(<ConversationSplitView />);
  await screen.findByTitle('Double-click to edit');
}
async function search() {
  const input = screen.getByPlaceholderText('Search conversations...');
  fireEvent.change(input, { target: { value: 'talk' } });
  fireEvent.keyDown(input, { key: 'Enter' });
  await screen.findByText('1 result');
}
async function rename(title = NEW) {
  fireEvent.doubleClick(paneTitle());
  const input = screen.getByPlaceholderText('Enter title...');
  fireEvent.change(input, { target: { value: title } });
  await act(async () => void fireEvent.keyDown(input, { key: 'Enter' }));
}

beforeEach(() => {
  clearAllCache();
  Object.values(api).forEach((call) => call.mockReset());
  api.getConversations.mockImplementation(async () => [conversation()]);
  api.searchConversations.mockImplementation(async () => ({
    items: found(),
    current_page: 1,
    total_pages: 1,
  }));
  api.getConversation.mockImplementation(async () => conversation());
  api.updateConversationTitle.mockResolvedValue(undefined);
  api.toggleStarred.mockImplementation(async () =>
    invalidateCache(invalidationPatterns.conversations),
  );
});
afterEach(cleanup);

it('shows a new title on the tile, and leaves the rest of the tile as it was', async () => {
  // The open conversation has notes the list was not given.
  api.getConversation.mockResolvedValue(
    conversation({
      status: 'processing' as never,
      structured: { ...conversation().structured, overview: 'Only in the detail' },
    }),
  );
  await open();
  await rename();
  expect(tile()).toHaveAccessibleName(`Conversation: ${NEW}`);
  expect(within(tile()).getByText('Notes')).toBeInTheDocument();
  expect(within(tile()).queryByText('Processing')).toBeNull();
});

it('keeps a new title when the star of a search result returns after it', async () => {
  await open();
  await search();
  const saved = deferred();
  api.toggleStarred.mockReturnValueOnce(saved.promise);
  fireEvent.click(star());
  await rename();
  await act(async () => saved.resolve());

  expect(tile()).toHaveAccessibleName(`Conversation: ${NEW}`);
  expect(paneTitle()).toHaveTextContent(NEW);
  expect(star()).toHaveAccessibleName('Unstar conversation');
  expect(paneStar()).not.toBeNull();
});

it('keeps the star when a new title returns after it', async () => {
  await open();
  const saved = deferred();
  api.updateConversationTitle.mockReturnValueOnce(saved.promise);
  await rename();
  api.getConversations.mockResolvedValue([conversation({ starred: true })]);
  await act(async () => void fireEvent.click(star()));
  expect(paneStar()).not.toBeNull();
  await act(async () => saved.resolve());

  expect(paneTitle()).toHaveTextContent(NEW);
  expect(paneStar()).not.toBeNull();
  expect(star()).toHaveAccessibleName('Unstar conversation');
  expect(tile()).toHaveAccessibleName(`Conversation: ${NEW}`);
});

it('shows a star that was set before the conversation had loaded', async () => {
  const detail = deferred<Conversation>();
  api.getConversation.mockReturnValue(detail.promise);
  render(<ConversationSplitView />);
  await waitFor(() => expect(api.getConversation).toHaveBeenCalled());
  await act(async () => void fireEvent.click(star()));
  await act(async () => detail.resolve(conversation()));
  expect(paneTitle()).toHaveTextContent(OLD);
  expect(paneStar()).not.toBeNull();
});

it('shows that star too when the conversation is left and opened again meanwhile', async () => {
  const other = conversation({ id: 'c2', started_at: '2026-08-11T10:00:00Z' });
  other.structured = { ...other.structured, title: 'Other' };
  api.getConversations.mockResolvedValue([conversation(), other]);
  const slow = deferred<Conversation>();
  api.getConversation.mockImplementation((id: string, purpose: string) =>
    id === 'c2'
      ? Promise.resolve(other)
      : purpose === 'open'
      ? slow.promise
      : Promise.resolve(conversation()),
  );
  await open();
  const first = () => screen.getByRole('button', { name: `Conversation: ${OLD}` });
  fireEvent.click(first());
  await act(
    async () =>
      void fireEvent.click(
        within(first()).getByRole('button', { name: 'Star conversation' }),
      ),
  );
  fireEvent.click(screen.getByRole('button', { name: 'Conversation: Other' }));
  await waitFor(() => expect(paneTitle()).toHaveTextContent('Other'));
  fireEvent.click(first());
  await act(async () => slow.resolve(conversation()));
  await waitFor(() => expect(paneTitle()).toHaveTextContent(OLD));
  expect(paneStar()).not.toBeNull();
});

it('lets the star be taken back as soon as it is saved', async () => {
  await open();
  api.getConversations.mockReturnValue(new Promise(() => {}));
  await act(async () => void fireEvent.click(star()));
  await act(async () => void fireEvent.click(star()));
  expect(api.toggleStarred.mock.calls).toEqual([
    ['c1', true],
    ['c1', false],
  ]);
  expect(paneStar()).toBeNull();
});
