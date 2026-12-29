import { render, screen } from '@testing-library/react';
import { expect, it } from 'vitest';
import { formatDateInputValue } from '@/lib/dateInput';
import { MonthCalendar } from './MonthCalendar';

it('counts date-only and timed tasks on the same calendar day', () => {
  const day = new Date();
  day.setDate(15);
  const task = { description: 'Read', completed: false };
  render(
    <MonthCalendar
      items={[
        {
          ...task,
          id: 'a',
          due_at: null,
          due: { kind: 'date', date: formatDateInputValue(day), timezone: 'UTC' },
        },
        { ...task, id: 'b', due_at: day.toISOString() },
      ]}
    />,
  );
  expect(screen.getByText('15').closest('button')).toHaveTextContent(/^152$/);
});
