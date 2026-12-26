import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { Conversation, ConversationSearchResponse } from '@/types/conversation';
import { useSearchConversations } from '../useSearchConversations';
import { searchConversations } from '@/lib/api';
import { useActivityFailures } from '@/hooks/useActivityFailures';
import { isConversationProcessing } from '@/lib/conversationHome';

vi.mock('@/lib/api', () => ({ searchConversations: vi.fn() }));
beforeEach(() => vi.resetAllMocks());

describe('search retry response replacement', () => {
  it('clears a search-only failure when retry returns processing without home_step', async () => {
    const failed = {
      id: 'search-only',
      home_step: 'failed',
      status: 'processing',
    } as Conversation;
    vi.mocked(searchConversations).mockResolvedValueOnce({
      items: [failed],
      current_page: 1,
      total_pages: 1,
    } as never);
    const empty: Conversation[] = [];
    const { result } = renderHook(() => {
      const search = useSearchConversations();
      const activity = useActivityFailures(empty, search.results, 'owner');
      return { ...search, failures: activity.failures };
    });
    await act(async () => result.current.search('planning'));
    expect(result.current.failures).toEqual([failed]);
    const processing = { id: failed.id, status: 'processing' } as Conversation;
    act(() => result.current.updateConversation(processing.id, processing));
    expect(result.current.results).toEqual([processing]);
    expect(result.current.failures).toEqual([]);
    expect(isConversationProcessing(result.current.results[0])).toBe(true);
  });

  it('ignores a search response started before retry completion', async () => {
    const failed = {
      id: 'search-only',
      home_step: 'failed',
      status: 'processing',
    } as Conversation;
    const response = { items: [failed], current_page: 1, total_pages: 1 };
    vi.mocked(searchConversations).mockResolvedValueOnce(response as never);
    const { result } = renderHook(useSearchConversations);
    await act(async () => result.current.search('planning'));
    let finish!: (value: never) => void;
    vi.mocked(searchConversations).mockReturnValueOnce(
      new Promise((resolve) => {
        finish = resolve;
      }),
    );
    let pending!: Promise<void>;
    act(() => {
      pending = result.current.search('planning');
    });
    const completed = {
      ...failed,
      home_step: 'done',
      status: 'completed',
    } as Conversation;
    act(() => result.current.updateConversation(completed.id, completed));
    await act(async () => {
      finish(response as never);
      await pending;
    });
    expect(result.current.results).toEqual([completed]);
  });

  it('removes a completed failure even when the follow-up search fails', async () => {
    const failed = {
      id: 'search-only',
      home_step: 'failed',
      status: 'processing',
    } as Conversation;
    vi.mocked(searchConversations).mockResolvedValueOnce({
      items: [failed],
      current_page: 1,
      total_pages: 1,
    } as never);
    const { result } = renderHook(useSearchConversations);
    await act(async () => result.current.search('planning'));
    const completed = {
      ...failed,
      home_step: 'done',
      status: 'completed',
    } as Conversation;
    act(() => result.current.updateConversation(completed.id, completed));
    vi.mocked(searchConversations).mockRejectedValueOnce(new Error('offline'));
    await act(async () => result.current.search('planning'));
    expect(result.current.results).toEqual([completed]);
    act(() => result.current.updateConversation('other-query', completed));
    expect(result.current.results).toEqual([completed]);
  });
});

describe('search ownership', () => {
  const page = (id: string): ConversationSearchResponse => ({
    items: [{ id } as Conversation],
    current_page: 1,
    total_pages: 2,
  });
  function pending() {
    let finish!: (result: ConversationSearchResponse) => void;
    let fail!: (error: Error) => void;
    vi.mocked(searchConversations).mockReturnValueOnce(
      new Promise((resolve, reject) => {
        finish = resolve;
        fail = reject;
      }),
    );
    return { finish, fail };
  }

  it('keeps newer results when an older response arrives last', async () => {
    const first = pending();
    const { result } = renderHook(useSearchConversations);
    act(() => {
      void result.current.search('old');
    });
    vi.mocked(searchConversations).mockResolvedValueOnce(page('new'));
    await act(async () => result.current.search('new'));
    await act(async () => first.finish(page('old')));
    expect(result.current.results).toEqual([{ id: 'new' }]);
  });

  it('ignores obsolete page failures during a new query and late results after clear', async () => {
    const { result } = renderHook(useSearchConversations);
    vi.mocked(searchConversations).mockResolvedValueOnce(page('old'));
    await act(async () => result.current.search('old'));
    const more = pending();
    act(() => {
      void result.current.loadMore();
    });
    const second = pending();
    act(() => {
      void result.current.search('new');
    });
    await act(async () => more.fail(new Error('reset')));
    expect(result.current.loading).toBe(true);
    expect(result.current.results).toEqual([{ id: 'old' }]);
    expect(result.current.error).toBeNull();
    act(() => result.current.clear());
    expect(result.current.loading).toBe(false);
    await act(async () => second.finish(page('new')));
    expect(result.current.results).toEqual([]);
  });

  it('finishes a running search when a row of the last one changes', async () => {
    const { result } = renderHook(useSearchConversations);
    vi.mocked(searchConversations).mockResolvedValueOnce(page('old'));
    await act(async () => result.current.search('old'));
    const second = pending();
    act(() => {
      void result.current.search('new');
    });
    act(() => result.current.updateConversation('old', { starred: true }));
    expect(result.current.loading).toBe(true);
    await act(async () => second.finish(page('new')));
    expect(result.current.results).toEqual([{ id: 'new' }]);
    expect(result.current.loading).toBe(false);
  });

  it('keeps a change made while the next page loads', async () => {
    const { result } = renderHook(useSearchConversations);
    vi.mocked(searchConversations).mockResolvedValueOnce(page('one'));
    await act(async () => result.current.search('plan'));
    const more = pending();
    act(() => {
      void result.current.loadMore();
    });
    act(() => result.current.updateConversation('two', { starred: true }));
    await act(async () => more.finish(page('two')));
    expect(result.current.results).toEqual([{ id: 'one' }, { id: 'two', starred: true }]);
  });
});
