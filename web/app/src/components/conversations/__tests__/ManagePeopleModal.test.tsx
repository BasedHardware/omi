import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ManagePeopleModal } from '../ManagePeopleModal';

it('does not say there are no people when the list failed to load', () => {
  render(
    <ManagePeopleModal
      isOpen
      onClose={vi.fn()}
      peopleState={{
        people: [],
        loading: false,
        error: 'Failed to load people',
        refresh: vi.fn(),
        addPerson: vi.fn(),
        updatePerson: vi.fn(),
        removePerson: vi.fn(),
      }}
    />,
  );

  expect(screen.getByText('Failed to load people')).toBeInTheDocument();
  expect(screen.queryByText('No people added yet')).toBeNull();
});
