import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoriesPage } from '@/components/memories/MemoriesPage';

const mocks = vi.hoisted(() => ({
  loading: false,
  reducedMotion: false,
  hasMore: false,
  truncated: false,
  activeCategories: [] as string[],
  loadMore: vi.fn<() => Promise<void>>(),
  refresh: vi.fn<() => Promise<void>>(),
  memories: [] as unknown[],
  setContext: vi.fn(),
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
    error: null,
    hasMore: mocks.hasMore,
    truncated: mocks.truncated,
    loadMore: mocks.loadMore,
    refresh: mocks.refresh,
    addMemory: vi.fn(),
    editMemory: vi.fn(),
    removeMemory: vi.fn(),
    removeMemories: vi.fn(),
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
  useChat: () => ({ setContext: mocks.setContext }),
}));

vi.mock('@/components/layout/PageToolbar', () => ({
  PageToolbar: ({ controls }: { controls?: React.ReactNode }) => (
    <div data-testid="memories-toolbar">{controls}</div>
  ),
}));

vi.mock('@/components/memories/MemoryQuickAdd', () => ({
  MemoryQuickAdd: () => <div data-testid="memory-quick-add" />,
}));

vi.mock('@/components/memories/MemoryList', () => ({
  MemoryList: ({
    hasMore,
    memories,
    onEnterSelectionMode,
  }: {
    hasMore: boolean;
    memories: { id: string; content: string }[];
    onEnterSelectionMode?: (id: string) => void;
  }) => (
    <div data-testid="memory-list" data-has-more={hasMore}>
      {memories.map((memory) => (
        <button key={memory.id} onClick={() => onEnterSelectionMode?.(memory.id)}>
          {memory.content}
        </button>
      ))}
    </div>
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
    mocks.setContext.mockReset();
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

  it('never hands an owner-only memory to chat', () => {
    const base = { created_at: '2026-10-01T00:00:00Z', category: 'system' };
    mocks.memories = [
      { ...base, id: 'own', content: 'Allergic to penicillin', owner_only: true },
      { ...base, id: 'plain', content: 'Prefers morning meetings' },
    ];
    render(<MemoriesPage />);

    fireEvent.click(screen.getByRole('button', { name: 'Allergic to penicillin' }));
    expect(mocks.setContext).not.toHaveBeenCalledWith(
      expect.objectContaining({ id: 'own' }),
    );
  });

  it('disables copy and export while only owner-only memories are selected', () => {
    const base = { created_at: '2026-10-01T00:00:00Z', category: 'system' };
    mocks.memories = [
      { ...base, id: 'own', content: 'Allergic to penicillin', owner_only: true },
      { ...base, id: 'plain', content: 'Prefers morning meetings' },
    ];
    render(<MemoriesPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Allergic to penicillin' }));

    expect(screen.getByRole('button', { name: 'Copy' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Export' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Delete' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'More actions' }));
    for (const name of ['Copy', 'CSV', 'JSON', 'Markdown']) {
      expect(screen.getByRole('menuitem', { name })).toBeDisabled();
    }

    fireEvent.click(screen.getByRole('button', { name: 'Select All' }));
    expect(screen.getByRole('button', { name: 'Copy' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Export' })).toBeEnabled();
  });

  it('still hands an ordinary memory to chat', () => {
    mocks.memories = [
      {
        id: 'plain',
        content: 'Prefers morning meetings',
        created_at: '2026-10-01T00:00:00Z',
        category: 'system',
      },
    ];
    render(<MemoriesPage />);
    fireEvent.click(screen.getByRole('button', { name: 'Prefers morning meetings' }));
    expect(mocks.setContext).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'plain' }),
    );
  });
});
