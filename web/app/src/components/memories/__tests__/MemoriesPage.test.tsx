import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoriesPage } from '@/components/memories/MemoriesPage';

const mocks = vi.hoisted(() => ({
  loading: false,
  reducedMotion: false,
  hasMore: false,
  truncated: false,
  activeCategories: [] as string[],
  memories: [] as Array<{ id: string; content: string; created_at: string }>,
  error: null as string | null,
  removeMemories: vi.fn(async (ids: string[]) => ({ success: true, deletedIds: ids })),
  loadMore: vi.fn<() => Promise<void>>(),
  refresh: vi.fn<() => Promise<void>>(),
}));

vi.mock('framer-motion', async () => {
  const ReactModule = await import('react');
  const MotionDiv = ReactModule.forwardRef<
    HTMLDivElement,
    React.HTMLAttributes<HTMLDivElement> & {
      initial?: unknown;
      animate?: unknown;
      exit?: unknown;
      transition?: { duration?: number };
    }
  >(
    (
      { initial: _initial, animate: _animate, exit: _exit, transition, ...props },
      ref,
    ) => <div ref={ref} data-motion-duration={transition?.duration} {...props} />,
  );

  return {
    AnimatePresence: ({
      children,
      mode,
    }: {
      children: React.ReactNode;
      mode?: string;
    }) => (
      <div data-testid={mode ? 'memory-list-presence' : undefined} data-mode={mode}>
        {children}
      </div>
    ),
    motion: { div: MotionDiv },
    useReducedMotion: () => mocks.reducedMotion,
  };
});

vi.mock('@/hooks/useMemories', () => ({
  useMemories: () => ({
    memories: mocks.memories,
    loading: mocks.loading,
    error: mocks.error,
    hasMore: mocks.hasMore,
    truncated: mocks.truncated,
    loadMore: mocks.loadMore,
    refresh: mocks.refresh,
    addMemory: vi.fn(),
    editMemory: vi.fn(),
    removeMemory: vi.fn(),
    removeMemories: mocks.removeMemories,
    toggleVisibility: vi.fn(),
    acceptMemory: vi.fn(),
    rejectMemory: vi.fn(),
    setCategories: vi.fn(),
    activeCategories: mocks.activeCategories,
  }),
}));

vi.mock('@/hooks/useInsightsDashboard', () => ({
  useInsightsDashboard: () => ({
    lifeBalance: [],
    risingTags: [],
    fadingTags: [],
  }),
}));

vi.mock('@/components/chat/ChatContext', () => ({
  useChat: () => ({ setContext: vi.fn() }),
}));

vi.mock('@/components/layout/PageToolbar', () => ({
  PageToolbar: ({
    controls,
    search,
  }: {
    controls?: React.ReactNode;
    search?: { value: string; onChange: (value: string) => void };
  }) => (
    <div data-testid="memories-toolbar">
      {search && (
        <input
          aria-label="Search"
          value={search.value}
          onChange={(event) => search.onChange(event.target.value)}
        />
      )}
      {controls}
    </div>
  ),
}));

vi.mock('@/components/memories/MemoryQuickAdd', () => ({
  MemoryQuickAdd: () => <div data-testid="memory-quick-add" />,
}));

vi.mock('@/components/memories/MemoryList', () => ({
  MemoryList: ({ hasMore }: { hasMore: boolean }) => (
    <div data-testid="memory-list" data-has-more={hasMore} />
  ),
  MemoryListSkeleton: () => <div data-testid="memory-list-skeleton" />,
}));

describe('MemoriesPage list layout', () => {
  beforeEach(() => {
    mocks.loading = false;
    mocks.reducedMotion = false;
    mocks.hasMore = false;
    mocks.truncated = false;
    mocks.activeCategories = [];
    mocks.memories = [];
    mocks.error = null;
    mocks.removeMemories.mockClear();
    mocks.loadMore.mockReset();
    mocks.refresh.mockReset();
  });

  it('gives the desktop list column the remaining height without changing mobile flow', () => {
    render(<MemoriesPage />);

    expect(screen.getByTestId('memories-list-column')).toHaveClass(
      'flex-1',
      'min-h-0',
      'overflow-y-auto',
      'lg:overflow-hidden',
      'lg:flex',
      'lg:flex-col',
    );
    expect(screen.getByTestId('memory-list')).toBeInTheDocument();
  });

  it('crossfades the skeleton and content in the same layout cell', () => {
    mocks.loading = true;
    const { rerender } = render(<MemoriesPage />);

    expect(screen.getByTestId('memory-list-presence')).toHaveAttribute(
      'data-mode',
      'sync',
    );
    expect(screen.getByTestId('memory-list-transition')).toHaveClass('grid');
    expect(screen.getByTestId('memory-list-skeleton-state')).toHaveClass(
      'col-start-1',
      'row-start-1',
    );
    expect(screen.getByTestId('memory-list-skeleton-state')).toHaveAttribute(
      'data-motion-duration',
      '0.18',
    );

    mocks.loading = false;
    rerender(<MemoriesPage />);

    expect(screen.getByTestId('memory-list-content-state')).toHaveClass(
      'col-start-1',
      'row-start-1',
    );
    expect(screen.getByTestId('memory-list-content-state')).toHaveAttribute(
      'data-motion-duration',
      '0.18',
    );
  });

  it('shortens the opacity crossfade when reduced motion is preferred', () => {
    mocks.reducedMotion = true;
    render(<MemoriesPage />);

    expect(screen.getByTestId('memory-list-content-state')).toHaveAttribute(
      'data-motion-duration',
      '0.08',
    );
  });

  it('keeps pagination enabled while filtering categories client-side', () => {
    mocks.hasMore = true;
    mocks.activeCategories = ['system'];
    render(<MemoriesPage />);

    expect(screen.getByTestId('memory-list')).toHaveAttribute('data-has-more', 'true');
    expect(mocks.loadMore).not.toHaveBeenCalled();
  });

  it('reports a bounded partial read instead of claiming the end of history', () => {
    mocks.truncated = true;
    render(<MemoriesPage />);

    expect(screen.getByRole('status')).toHaveTextContent('memory view is partial');
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(mocks.refresh).toHaveBeenCalledOnce();
  });

  it('deletes only the selected memories a search still shows', async () => {
    const created_at = '2026-01-01T00:00:00Z';
    mocks.memories = [
      { id: 'tea', content: 'Likes tea', created_at },
      { id: 'dog', content: 'Has a dog', created_at },
    ];
    render(<MemoriesPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Select' }));
    fireEvent.click(screen.getByRole('button', { name: /Select all/i }));
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'tea' } });
    fireEvent.click(screen.getByRole('button', { name: /Delete/ }));

    const dialog = await screen.findByRole('dialog');
    expect(dialog).toHaveTextContent('delete 1 memory');
    fireEvent.click(within(dialog).getByRole('button', { name: /Delete/ }));
    await waitFor(() => expect(mocks.removeMemories).toHaveBeenCalledWith(['tea']));
  });

  it('keeps loading older memories while a search is active', () => {
    mocks.hasMore = true;
    const { rerender } = render(<MemoriesPage />);
    expect(screen.getByText('Memories loaded')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Search'), { target: { value: 'tea' } });
    expect(screen.getByTestId('memory-list')).toHaveAttribute('data-has-more', 'true');

    // A failed page must not be requested again in a loop.
    mocks.error = 'Failed to load more memories';
    rerender(<MemoriesPage />);
    expect(screen.getByTestId('memory-list')).toHaveAttribute('data-has-more', 'false');
  });
});
