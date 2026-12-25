import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ConversationActionsMenu } from '@/components/conversations/ConversationActionsMenu';
import { ConversationTile } from '@/components/conversations/ConversationTile';
import type { Conversation } from '@/types/conversation';

vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@/lib/api', () => ({
  deleteConversation: vi.fn(),
  reprocessConversation: vi.fn(),
}));

function conversation(transcription_wait?: Conversation['transcription_wait']) {
  return {
    id: 'recording',
    created_at: '2026-11-08T10:00:00Z',
    status: 'completed',
    home_step: 'failed',
    transcription_wait,
    transcript_segments: [],
    structured: {
      title: "Couldn't transcribe",
      overview: '',
      emoji: '',
      category: 'other',
    },
  } as unknown as Conversation;
}

function openMenu(row: Conversation) {
  render(<ConversationActionsMenu conversation={row} />);
  fireEvent.click(screen.getByRole('button', { name: 'Conversation actions' }));
}

describe('a recording without a transcript', () => {
  it.each(['overdue', 'failed'] as const)(
    'shows a status in the menu, not Reprocess (%s)',
    (wait) => {
      openMenu(conversation(wait));
      expect(screen.getByText('Not transcribed yet')).toBeInTheDocument();
      expect(screen.queryByText('Reprocess Conversation')).not.toBeInTheDocument();
      expect(screen.getByText('Delete Conversation')).toBeInTheDocument();
    },
  );

  it.each(['overdue', 'failed'] as const)(
    'shows a status on the Activity tile, not Retry (%s)',
    (wait) => {
      render(<ConversationTile showFailedStatus conversation={conversation(wait)} />);
      expect(
        screen.getByRole('heading', { name: 'Not transcribed yet' }),
      ).toBeInTheDocument();
      expect(
        screen.getByText('The summary will appear once the transcript is ready.'),
      ).toBeInTheDocument();
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    },
  );

  it('keeps Reprocess and Retry for any other failure', () => {
    openMenu(conversation());
    expect(screen.getByText('Reprocess Conversation')).toBeInTheDocument();
    render(<ConversationTile showFailedStatus conversation={conversation()} />);
    expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled();
    expect(
      screen.getByRole('heading', { name: "Omi couldn't finish" }),
    ).toBeInTheDocument();
  });
});
