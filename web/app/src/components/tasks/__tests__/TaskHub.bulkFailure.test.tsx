import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  getActionItems: vi.fn(),
  toggleActionItemCompleted: vi.fn(),
}));
vi.mock('@/components/chat/ChatContext', () => ({
  useChat: () => ({ setContext: vi.fn() }),
}));

const { getActionItems, toggleActionItemCompleted } = await import('@/lib/api');
const { TaskHub } = await import('@/components/tasks/TaskHub');

const milk = {
  id: 'task-milk',
  description: 'Buy milk',
  completed: false,
  due_at: '2026-09-01T09:00:00.000Z',
};
const call = {
  id: 'task-call',
  description: 'Call mom',
  completed: false,
  due_at: '2026-09-02T09:00:00.000Z',
};

const list = (...items: object[]) => ({ items, status: 'complete' } as never);

/** Selects both tasks and presses Enter. The first save fails, the second waits. */
async function completeBoth() {
  let saveSecond!: () => void;
  vi.mocked(toggleActionItemCompleted)
    .mockRejectedValueOnce(new Error('Could not save'))
    .mockReturnValueOnce(new Promise((resolve) => (saveSecond = resolve as () => void)));
  const user = userEvent.setup();
  render(<TaskHub />);
  await screen.findByText('Buy milk');
  await user.keyboard('{ArrowDown}');
  await user.keyboard(' ');
  await user.keyboard('{ArrowDown}');
  await user.keyboard(' ');
  await user.keyboard('{Enter}');
  expect(toggleActionItemCompleted).toHaveBeenCalledTimes(2);
  return () => act(async () => saveSecond());
}

describe('TaskHub when one of several changes fails', () => {
  beforeAll(() => {
    Element.prototype.scrollIntoView = vi.fn();
  });

  beforeEach(() => {
    vi.stubGlobal('innerWidth', 800);
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(getActionItems).mockReset();
    vi.mocked(toggleActionItemCompleted).mockReset();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('reads the list again only when all are done, and keeps the message', async () => {
    vi.mocked(getActionItems)
      .mockResolvedValueOnce(list(milk, call))
      .mockResolvedValue(list(milk, { ...call, completed: true }));
    const saveSecond = await completeBoth();
    expect(getActionItems).toHaveBeenCalledTimes(1);

    await saveSecond();
    await waitFor(() => expect(getActionItems).toHaveBeenCalledTimes(2));
    expect(await screen.findByText('Could not save')).toBeInTheDocument();
    expect(screen.getByText('Buy milk')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Call mom')).not.toBeInTheDocument());
  });

  it('shows what was not saved as open when the list cannot be read either', async () => {
    vi.mocked(getActionItems)
      .mockResolvedValueOnce(list(milk, call))
      .mockRejectedValue(new Error('Failed to load tasks'));
    const saveSecond = await completeBoth();
    await saveSecond();

    expect(await screen.findByText('Could not save')).toBeInTheDocument();
    expect(screen.getByText('Buy milk')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText('Call mom')).not.toBeInTheDocument());
  });
});
