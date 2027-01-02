import { renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ActionItem } from '@/types/conversation';

vi.mock('@/lib/api', () => ({
  getActionItems: vi.fn(),
  createActionItem: vi.fn(),
  toggleActionItemCompleted: vi.fn(),
  updateActionItemDueDate: vi.fn(),
  updateActionItemDescription: vi.fn(),
  deleteActionItem: vi.fn(),
}));

const { getActionItems } = await import('@/lib/api');
const { useActionItems } = await import('@/hooks/useActionItems');

function completedDaysAgo(days: number): ActionItem {
  return {
    id: `done-${days}`,
    description: 'Water the plants',
    completed: true,
    due_at: null,
    completed_at: new Date(2027, 0, 2 - days, 12).toISOString(),
  };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date(2027, 0, 2, 9, 0));
});

afterEach(() => vi.useRealTimers());

it.each([
  { days: [1, 2, 3], streak: 3 },
  { days: [0, 1, 2, 3], streak: 4 },
  { days: [0], streak: 1 },
  { days: [2, 3], streak: 0 },
  { days: [], streak: 0 },
])(
  'counts a streak of $streak for completions $days days ago',
  async ({ days, streak }) => {
    vi.mocked(getActionItems).mockResolvedValue({
      items: days.map(completedDaysAgo),
      status: 'complete',
    });
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.stats.streak).toBe(streak);
  },
);
