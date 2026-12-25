import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { TaskRow } from '@/components/tasks/TaskRow';
import { TaskCard } from '@/components/tasks/TaskCard';
import type { ActionItem } from '@/types/conversation';

function task(overrides: Partial<ActionItem> = {}): ActionItem {
  return {
    id: 'task-1',
    description: 'Preview task',
    completed: false,
    due_at: new Date().toISOString(),
    ...overrides,
  };
}

describe('TaskRow', () => {
  it('does not enter selection mode when double-clicking +1d', async () => {
    const onSnooze = vi.fn();
    const onEnterSelectionMode = vi.fn();
    const user = userEvent.setup();

    render(
      <TaskRow
        task={task()}
        onToggleComplete={vi.fn()}
        onSnooze={onSnooze}
        onDelete={vi.fn()}
        onEnterSelectionMode={onEnterSelectionMode}
      />,
    );

    await user.hover(screen.getByText('Preview task'));
    // Motion dispatches onHoverStart after rendering, beyond user.hover's events.
    await user.dblClick(await screen.findByTitle('Snooze 1 day'));

    expect(onSnooze).toHaveBeenCalledWith('task-1', 1);
    expect(onEnterSelectionMode).not.toHaveBeenCalled();
  });

  it('plays the success-check appear when a task is completed', () => {
    const { container } = render(
      <TaskRow
        task={task({ completed: true })}
        onToggleComplete={vi.fn()}
        onSnooze={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    const check = container.querySelector('.t-success-check');
    expect(check).not.toBeNull();
    expect(check).toHaveAttribute('data-state', 'in');
  });

  it.each([
    ['TaskRow', TaskRow],
    ['TaskCard', TaskCard],
  ])('%s waits for the whole year when a due date is typed', async (_name, Task) => {
    const onSetDueDate = vi.fn();
    const { container } = render(
      <Task
        task={task({ due_at: new Date(2026, 2, 1, 12).toISOString() })}
        onToggleComplete={vi.fn()}
        onSnooze={vi.fn()}
        onDelete={vi.fn()}
        onSetDueDate={onSetDueDate}
      />,
    );
    const badge = container.querySelector('.lucide-clock, .lucide-calendar');
    fireEvent.click(badge!.closest('button')!);
    const input = container.querySelector<HTMLInputElement>('input[type="date"]')!;

    fireEvent.change(input, { target: { value: '0002-03-04' } });
    expect(onSetDueDate).not.toHaveBeenCalled();
    expect(input.value).toBe('0002-03-04');

    fireEvent.change(input, { target: { value: '2027-03-04' } });
    expect(onSetDueDate).toHaveBeenCalledWith('task-1', new Date('2027-03-04T12:00:00'));
  });
});
