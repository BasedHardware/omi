import { beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { Conversation } from '@/types/conversation';

vi.mock('@/lib/utils', () => ({
  cn: (...inputs: Array<string | false | null | undefined>) =>
    inputs.filter(Boolean).join(' '),
  formatDuration: (seconds: number) => `${Math.round(seconds / 60)}m`,
  formatTime: () => '3:00 PM',
}));

vi.mock('@/lib/api', () => ({
  fetchAudioBlob: vi.fn(),
  precacheConversationAudio: vi.fn(),
  getConversationAudioUrls: vi.fn(async () => []),
  updateSegmentText: vi.fn(),
  reprocessConversation: vi.fn(),
}));

vi.mock('@/hooks/usePeople', () => ({
  usePeople: () => ({ people: [] }),
}));

vi.mock('@/hooks/useScreenFrames', () => ({
  useScreenFrames: () => ({
    frameSet: null,
    loading: false,
    error: null,
    refresh: vi.fn(),
    deleteFrame: vi.fn(),
    deleteAll: vi.fn(),
    setSharingEnabled: vi.fn(),
  }),
}));

vi.mock('@/lib/analytics/posthog', () => ({
  PostHogManager: {
    track: vi.fn(),
    init: vi.fn(),
    identify: vi.fn(),
  },
}));

vi.mock('@tschk/moonshine-next/dynamic', () => ({
  __esModule: true,
  default: () => {
    const MockedComponent = () => <div>mock-map</div>;
    MockedComponent.displayName = 'MockedDynamicComponent';
    return MockedComponent;
  },
}));

vi.mock('../EditableTitle', () => ({
  EditableTitle: ({ title }: { title: string }) => <h1>{title}</h1>,
}));

vi.mock('../ConversationActionsMenu', () => ({
  ConversationActionsMenu: () => <button type="button">actions menu</button>,
}));

vi.mock('../SpeakerTagSheet', () => ({
  SpeakerTagSheet: () => null,
}));

vi.mock('../ManagePeopleModal', () => ({
  ManagePeopleModal: () => null,
}));

vi.mock('../TranscriptView', () => ({
  TranscriptView: ({
    onSegmentTextChange,
  }: {
    onSegmentTextChange: (id: string, text: string) => void;
  }) => (
    <>
      {['s1', 's2'].map((id) => (
        <button key={id} onClick={() => onSegmentTextChange(id, `${id} fixed`)}>
          {`fix ${id}`}
        </button>
      ))}
    </>
  ),
}));

vi.mock('../AudioPlayer', () => ({
  AudioPlayer: ({ audioFiles }: { audioFiles: { status: string }[] }) => (
    <div data-testid="player">{audioFiles[0].status}</div>
  ),
}));

vi.mock('../ConversationScreenFrameBanner', () => ({
  ConversationScreenFrameBanner: () => <div>screen-frame-banner</div>,
}));

vi.mock('../ConversationScreenFrameCarousel', () => ({
  ConversationScreenFrameCarousel: () => <div>screen-frame-carousel</div>,
}));

vi.mock('../ScreenFrameLightbox', () => ({
  ScreenFrameLightbox: () => null,
}));

vi.mock('../GenerateSummaryButton', () => ({
  GenerateSummaryButton: () => <button type="button">generate summary</button>,
}));

vi.mock('../AppSummaryCard', () => ({
  AppSummaryCard: () => <div>app summary card</div>,
}));

vi.mock('react-markdown', () => ({
  __esModule: true,
  default: ({ children }: { children?: React.ReactNode }) => <div>{children}</div>,
}));

import { updateSegmentText } from '@/lib/api';
import { ConversationDetailPanel } from '../ConversationDetailPanel';

function conversation(id: string): Conversation {
  return {
    id,
    created_at: '2025-10-01T15:00:00Z',
    started_at: '2025-10-01T15:00:00Z',
    finished_at: '2025-10-01T15:30:00Z',
    source: 'friend',
    language: 'en',
    structured: {
      title: id,
      overview: '',
      emoji: '',
      category: 'work',
      action_items: [],
      events: [],
    },
    transcript_segments: ['s1', 's2'].map((segment, start) => ({
      id: segment,
      text: `${segment} wrong`,
      speaker: 'SPEAKER_00',
      speaker_id: 0,
      is_user: false,
      start,
      end: start + 1,
    })),
    geolocation: null,
    photos: [],
    apps_results: [],
    external_data: null,
    discarded: false,
    visibility: 'private',
    status: 'completed',
  };
}

function panel(id: string) {
  return (
    <ConversationDetailPanel
      conversationId={id}
      conversation={conversation(id)}
      loading={false}
      onBack={vi.fn()}
      onConversationUpdate={vi.fn()}
      onDelete={vi.fn()}
    />
  );
}

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('transcript edits', () => {
  it('saves queued edits of both conversations when the user moves on', async () => {
    let finishFirst!: () => void;
    vi.mocked(updateSegmentText).mockImplementationOnce(
      () => new Promise<void>((resolve) => (finishFirst = resolve)),
    );
    const { rerender } = render(panel('first'));
    fireEvent.click(screen.getByText('Transcript'));
    fireEvent.click(await screen.findByText('fix s1'));
    fireEvent.click(screen.getByText('fix s2'));

    rerender(panel('second'));
    fireEvent.click(await screen.findByText('fix s1'));
    await act(async () => finishFirst());

    await waitFor(() =>
      expect(vi.mocked(updateSegmentText).mock.calls).toEqual([
        ['first', 's1', 's1 fixed'],
        ['first', 's2', 's2 fixed'],
        ['second', 's1', 's1 fixed'],
      ]),
    );
  });
});
