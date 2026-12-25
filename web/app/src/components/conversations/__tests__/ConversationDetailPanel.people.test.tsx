import { useState } from 'react';
import { beforeEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
  assignBulkTranscriptSegments: vi.fn(async () => undefined),
  getPeople: vi.fn(async () => []),
  createPerson: vi.fn(async (name: string) => ({ id: 'person-1', name })),
  reprocessConversation: vi.fn(),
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

vi.mock('../ManagePeopleModal', () => ({
  ManagePeopleModal: () => null,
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

beforeEach(() => {
  cleanup();
  vi.clearAllMocks();
});

it('shows a person added while tagging in the transcript', async () => {
  function Host() {
    const [current, setCurrent] = useState(conversation('first'));
    return (
      <ConversationDetailPanel
        conversationId="first"
        conversation={current}
        loading={false}
        onBack={vi.fn()}
        onConversationUpdate={setCurrent}
        onDelete={vi.fn()}
      />
    );
  }
  render(<Host />);
  fireEvent.click(screen.getByText('Transcript'));
  fireEvent.click(await screen.findByRole('button', { name: 'Speaker 1' }));
  fireEvent.click(await screen.findByRole('button', { name: /Add/ }));
  fireEvent.change(screen.getByPlaceholderText('Enter name...'), {
    target: { value: 'Ada' },
  });
  fireEvent.keyDown(screen.getByPlaceholderText('Enter name...'), { key: 'Enter' });
  await waitFor(() => expect(screen.queryByPlaceholderText('Enter name...')).toBeNull());
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(screen.queryByText('Tag Speaker 1')).toBeNull());
  expect(screen.getByRole('button', { name: 'Ada' })).toBeInTheDocument();
});
