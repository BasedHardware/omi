import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

vi.mock('@/lib/api', () => ({
  updateConversationTitle: vi.fn().mockResolvedValue(undefined),
}));
const { showToast } = vi.hoisted(() => ({ showToast: vi.fn() }));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast }) }));

import { updateConversationTitle } from '@/lib/api';
import { EditableTitle } from '../EditableTitle';

describe('EditableTitle', () => {
  it('shows the repaired title at rest but edits and saves from the stored title', () => {
    render(
      <EditableTitle conversationId="c1" title="Kickoff [s1]" displayTitle="Kickoff" />,
    );
    const heading = screen.getByRole('heading', { level: 1 });
    expect(heading.textContent).toBe('Kickoff');
    fireEvent.doubleClick(heading);
    const input = screen.getByRole('textbox') as HTMLInputElement;
    expect(input.value).toBe('Kickoff [s1]');
    // Leaving the field unchanged never writes the repaired text back.
    fireEvent.blur(input);
    expect(updateConversationTitle).not.toHaveBeenCalled();
  });

  it('a title that repairs to nothing reads as untitled, not as the raw debris', () => {
    render(<EditableTitle conversationId="c1" title="[s01234]" displayTitle="" />);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe(
      'Untitled Conversation',
    );
  });

  it('falls back to the stored title without a display title', () => {
    render(<EditableTitle conversationId="c1" title="Plain title" />);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Plain title');
  });

  it('says so when the new title could not be saved', async () => {
    vi.mocked(updateConversationTitle).mockRejectedValueOnce(new Error('offline'));
    render(<EditableTitle conversationId="c1" title="Kickoff" />);
    fireEvent.doubleClick(screen.getByRole('heading', { level: 1 }));
    const input = screen.getByRole('textbox');
    fireEvent.change(input, { target: { value: 'Planning' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'Failed to rename conversation. Please try again.',
        'error',
      ),
    );
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Kickoff');
  });
});
