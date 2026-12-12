import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import selection from '../../../../../../contracts/parity/conversation_selection.json';
import search from '../../../../../../contracts/parity/conversation_search.json';
import { useSearchConversations } from '@/hooks/useSearchConversations';
import { searchConversations } from '@/lib/api';
import type { ConversationSearchResponse } from '@/types/conversation';
import { ConversationSplitView } from '../ConversationSplitView';

vi.mock('@/lib/api', () => ({
  searchConversations: vi.fn(),
  getFolders: async () => [],
  getHomeFailurePlacement: async () => false,
}));
vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@tschk/moonshine-next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@/components/auth/AuthProvider', () => ({ useAuth: () => ({}) }));
vi.mock('@/components/chat/ChatContext', () => ({
  useChat: () => ({ setContext: vi.fn() }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@/hooks/useConversation', () => ({
  useConversation: () => ({ conversation: null }),
}));
vi.mock('@/hooks/useRecaps', () => ({ useRecaps: () => ({ recaps: [] }) }));
vi.mock('@/hooks/useConversations', () => ({
  useConversations: () => ({
    conversations: selection.ids.map((id) => ({
      id,
      created_at: '2026-01-01T12:00:00Z',
      structured: { title: id, overview: '', emoji: '', category: 'other' },
    })),
  }),
}));
vi.mock('@/components/conversations/ConversationDetailPanel', () => ({
  ConversationDetailPanel: () => null,
}));
vi.mock('@/components/recaps/RecapDetailPanel', () => ({ RecapDetailPanel: () => null }));
vi.mock('@/components/ui/ResizeHandle', () => ({ ResizeHandle: () => null }));
vi.mock('@/components/layout/PageToolbar', () => ({
  PageToolbar: ({ below }: { below: React.ReactNode }) => <div>{below}</div>,
}));

it('shows merge only in selection mode and updates eligibility as tiles change', async () => {
  const tile = (id: string) =>
    screen.getByRole('button', { name: 'Conversation: ' + id });
  const merge = () => screen.queryByRole('button', { name: 'Merge' });
  await act(async () => {
    render(<ConversationSplitView />);
  });
  expect(merge()).toBeNull();
  expect(selection.steps.length).toBeGreaterThan(0);
  for (const step of selection.steps) {
    switch (step.action) {
      case 'enter':
        fireEvent.doubleClick(tile(step.id!));
        break;
      case 'toggle':
        fireEvent.click(tile(step.id!));
        break;
      case 'cancel':
        fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
        break;
      default:
        throw new Error(step.action);
    }
    const checked = selection.ids.filter(
      (id) => tile(id).getAttribute('aria-selected') === 'true',
    );
    expect(checked).toEqual(step.selected);
    if (step.merge === 'hidden') {
      expect(merge()).toBeNull();
    } else {
      await waitFor(() => expect(merge()).toBeVisible());
      if (step.merge === 'enabled') expect(merge()).toBeEnabled();
      else {
        expect(step.merge).toBe('disabled');
        expect(merge()).toBeDisabled();
      }
    }
  }
});

it('retains hits on search failure and clears them on a successful empty retry', async () => {
  const { result } = renderHook(useSearchConversations);
  expect(search.steps.length).toBeGreaterThan(0);
  for (const step of search.steps) {
    const api = vi.mocked(searchConversations);
    if (step.status === 200) {
      api.mockResolvedValueOnce({
        items: step.items as ConversationSearchResponse['items'],
        current_page: 1,
        total_pages: 1,
      });
    } else {
      api.mockRejectedValueOnce(new Error('HTTP ' + step.status));
    }
    await act(async () => result.current.search(step.query));
    expect(api).toHaveBeenLastCalledWith(expect.objectContaining({ query: step.query }));
    expect(result.current.loading).toBe(false);
    expect(result.current.error).toBe(step.error ? 'HTTP ' + step.status : null);
    expect(result.current.results.map((row) => row.id)).toEqual(step.visible);
  }
});
