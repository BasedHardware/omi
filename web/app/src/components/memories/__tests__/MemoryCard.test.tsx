import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { MemoryCard } from '@/components/memories/MemoryCard';
import type { Memory } from '@/types/conversation';

const memory = {
  id: 'memory-1',
  content: `A long memory title ${'without-breaks'.repeat(24)}`,
  created_at: '2026-08-01T00:00:00.000Z',
  updated_at: '2026-08-01T00:00:00.000Z',
  visibility: 'private',
  reviewed: true,
  user_review: true,
  category: 'system',
  tags: [`${'long-tag-'.repeat(20)}end`],
} as Memory;

const renderCard = () =>
  render(
    <MemoryCard
      memory={memory}
      onEdit={vi.fn().mockResolvedValue(true)}
      onDelete={vi.fn().mockResolvedValue(true)}
      onToggleVisibility={vi.fn().mockResolvedValue(true)}
    />,
  );

// MemoryCard formats created_at with toLocaleDateString, which renders in the
// runner's LOCAL timezone. The fixture is UTC midnight, so a hardcoded 'Aug 1, 2026'
// silently became 'Jul 31, 2026' on any runner behind UTC (e.g. America/New_York) and
// the test failed for reasons unrelated to the layout it exists to guard. Derive the
// expected label the same way the component does so the assertion is timezone-independent.
const EXPECTED_TIMESTAMP = new Date(memory.created_at).toLocaleDateString('en-US', {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
});

describe('MemoryCard layout', () => {
  it('keeps hover actions out of metadata flow', () => {
    const { container } = renderCard();
    const card = container.querySelector('#memory-memory-1');
    const timestamp = screen.getByText(EXPECTED_TIMESTAMP);
    const actions = screen.getByTestId('memory-card-actions');
    const metadata = screen.getByTestId('memory-card-metadata');

    expect(card).not.toBeNull();
    expect(actions).toHaveClass('absolute', 'right-3', 'top-3');
    expect(metadata).not.toContainElement(actions);
    expect(timestamp).toHaveClass('whitespace-nowrap');

    fireEvent.mouseEnter(card!);

    expect(screen.getByText(EXPECTED_TIMESTAMP)).toBe(timestamp);
    expect(screen.getByTestId('memory-card-actions')).toBe(actions);
  });

  it('clamps unbroken content and tags without colliding with actions', () => {
    renderCard();
    const content = screen.getByTitle('Double-click to edit');
    const tag = screen.getByText(memory.tags![0]);

    expect(content).toHaveClass('line-clamp-2', 'pr-20', '[overflow-wrap:anywhere]');
    expect(tag).toHaveClass('max-w-full', 'truncate');

    fireEvent.click(screen.getByRole('button', { name: 'Show more' }));

    expect(content).not.toHaveClass('line-clamp-2');
    expect(screen.getByRole('button', { name: 'Show less' })).toBeInTheDocument();
  });
});

describe('MemoryCard delete', () => {
  it('lets the user try again when the delete throws', async () => {
    const onDelete = vi.fn().mockRejectedValue(new Error('network down'));
    render(
      <MemoryCard
        memory={memory}
        onEdit={vi.fn().mockResolvedValue(true)}
        onDelete={onDelete}
        onToggleVisibility={vi.fn().mockResolvedValue(true)}
      />,
    );

    fireEvent.click(screen.getByTitle('Delete memory'));

    await waitFor(() => expect(onDelete).toHaveBeenCalledWith(memory.id));
    await waitFor(() => expect(screen.getByTitle('Delete memory')).not.toBeDisabled());
  });

  it('lets the user try again when the delete is rejected', async () => {
    const onDelete = vi.fn().mockResolvedValue(false);
    render(
      <MemoryCard
        memory={memory}
        onEdit={vi.fn().mockResolvedValue(true)}
        onDelete={onDelete}
        onToggleVisibility={vi.fn().mockResolvedValue(true)}
      />,
    );

    const deleteButton = screen.getByTitle('Delete memory');
    fireEvent.click(deleteButton);

    await waitFor(() => expect(onDelete).toHaveBeenCalledWith(memory.id));
    await waitFor(() => expect(screen.getByTitle('Delete memory')).not.toBeDisabled());
  });
});

describe('MemoryCard for a memory only its owner can see', () => {
  const ownerOnly = { ...memory, content: 'Allergic to penicillin', owner_only: true };
  const handlers = () => ({
    onEdit: vi.fn().mockResolvedValue(true),
    onDelete: vi.fn().mockResolvedValue(true),
    onToggleVisibility: vi.fn().mockResolvedValue(true),
  });

  it('says so and offers no way to make it public', () => {
    const { rerender } = render(<MemoryCard memory={ownerOnly} {...handlers()} />);
    expect(screen.getByText('Only you can see this')).toBeInTheDocument();
    expect(screen.queryByTitle(/make public/)).not.toBeInTheDocument();

    rerender(<MemoryCard memory={memory} {...handlers()} />);
    expect(screen.queryByText('Only you can see this')).not.toBeInTheDocument();
    expect(screen.getByTitle(/make public/)).toBeInTheDocument();
  });

  it('edits and deletes like any other memory, and keeps the mark while editing', async () => {
    const actions = handlers();
    render(<MemoryCard memory={ownerOnly} {...actions} />);
    fireEvent.click(screen.getByTitle('Edit memory'));
    expect(screen.getByText('Only you can see this')).toBeInTheDocument();
    const field = screen.getByPlaceholderText('Enter memory content...');
    fireEvent.change(field, { target: { value: 'Allergic to amoxicillin' } });
    fireEvent.keyDown(field, { key: 'Enter' });
    await waitFor(() =>
      expect(actions.onEdit).toHaveBeenCalledWith('memory-1', 'Allergic to amoxicillin'),
    );
    fireEvent.click(await screen.findByTitle('Delete memory'));
    expect(actions.onDelete).toHaveBeenCalledWith('memory-1');
  });
});
