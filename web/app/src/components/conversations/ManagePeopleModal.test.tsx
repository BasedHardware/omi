import { fireEvent, render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { getPeople } from '@/lib/api';
import { ManagePeopleModal } from './ManagePeopleModal';

vi.mock('@/lib/api', () => ({ getPeople: vi.fn() }));

it('retries a failed read instead of reporting an empty list', async () => {
  vi.mocked(getPeople)
    .mockRejectedValueOnce(new Error('offline'))
    .mockResolvedValueOnce([
      { id: 'a', name: 'Casey', created_at: '2027-01-01', speech_samples_count: 0 },
    ]);
  render(<ManagePeopleModal isOpen onClose={vi.fn()} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t load people');
  expect(screen.queryByText('No people added yet')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Casey')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
