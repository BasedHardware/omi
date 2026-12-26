import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ConversationActionsMenu } from '@/components/conversations/ConversationActionsMenu';
import { ConversationDetailPanel } from '@/components/conversations/ConversationDetailPanel';
import { ConversationTile } from '@/components/conversations/ConversationTile';
import type { Conversation } from '@/types/conversation';

vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@tschk/moonshine-next/dynamic', () => ({ default: () => () => null }));
vi.mock('@/hooks/usePeople', () => ({ usePeople: () => ({ people: [] }) }));
vi.mock('@/hooks/useScreenFrames', () => ({
  useScreenFrames: () => ({ frameSet: null }),
}));
vi.mock('@/lib/api', () => ({
  deleteConversation: vi.fn(),
  reprocessConversation: vi.fn(),
  getConversationAudioUrls: vi.fn(async () => []),
  precacheConversationAudio: vi.fn(),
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

const LATE = {
  wait: 'overdue',
  title: 'Not transcribed yet',
  body: 'The summary will appear once the transcript is ready.',
} as const;
const GAVE_UP = {
  wait: 'failed',
  title: "Couldn't transcribe",
  body: "This recording couldn't be transcribed.",
} as const;

function openPage(row: Conversation) {
  render(
    <ConversationDetailPanel
      conversationId={row.id}
      conversation={row}
      loading={false}
    />,
  );
}

describe('a recording without a transcript', () => {
  it.each([LATE, GAVE_UP])('offers only actions that work ($wait)', ({ wait }) => {
    openMenu(conversation(wait));
    expect(screen.queryByText('Reprocess Conversation')).not.toBeInTheDocument();
    expect(screen.queryByText(/transcri/)).not.toBeInTheDocument();
    expect(screen.getByText('Delete Conversation')).toBeInTheDocument();
  });

  it.each([LATE, GAVE_UP])(
    'explains itself on the empty page ($wait)',
    ({ wait, title, body }) => {
      openPage(conversation(wait));
      expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
      expect(screen.getByText(body)).toBeInTheDocument();
    },
  );

  it.each([LATE, GAVE_UP])(
    'uses the same words on the tile, without Retry ($wait)',
    ({ wait, title, body }) => {
      render(<ConversationTile showFailedStatus conversation={conversation(wait)} />);
      expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
      // The given-up title already says it, so the tile adds no second line.
      expect(screen.queryAllByText(body)).toHaveLength(wait === 'overdue' ? 1 : 0);
      expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument();
    },
  );

  it('keeps the title someone gave it', () => {
    const row = conversation('failed');
    row.structured.title = 'Piano lesson';
    render(<ConversationTile showFailedStatus conversation={row} />);
    expect(screen.getByRole('heading', { name: 'Piano lesson' })).toBeInTheDocument();
    expect(screen.getByText(GAVE_UP.body)).toBeInTheDocument();
  });

  it('is not given up while it is being transcribed again', () => {
    openPage({ ...conversation('failed'), status: 'processing', home_step: null });
    expect(screen.getByText(LATE.body)).toBeInTheDocument();
    expect(screen.queryByText(GAVE_UP.body)).not.toBeInTheDocument();
  });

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
