import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ConversationTile } from '../ConversationTile';
import { ConversationGallery } from '../ConversationGallery';
import { buildTimelineDayGroups } from '@/lib/conversationTimeline';
import { isTitledDeviceRecording } from '@/lib/conversationTitle';
import type { Conversation } from '@/types/conversation';

vi.mock('@/lib/analytics/posthog', () => ({ PostHogManager: { track: vi.fn() } }));
vi.mock('@/lib/api', () => ({ reprocessConversation: vi.fn() }));

const title = "Emma's birthday party";
const gist = 'Saturday at 3 in the park, Ben brings the cake';

function row(status: Conversation['status'], talking = false): Conversation {
  return {
    id: 'party',
    source: 'omi',
    status,
    created_at: '2026-12-26T18:00:00Z',
    started_at: '2026-12-26T18:00:00Z',
    finished_at: talking ? '2026-12-26T18:13:06Z' : '2026-12-26T18:12:00Z',
    structured: {
      title,
      overview: talking ? '' : gist,
      emoji: status === 'completed' ? '🎂' : '',
    },
    transcript_segments: [],
  };
}

describe('A titled device recording in the gallery', () => {
  it('keeps an untitled recording out when speech resumes', () => {
    const open = row('in_progress', true);
    expect(isTitledDeviceRecording(open)).toBe(true);
    open.structured.title = ' ';
    expect(isTitledDeviceRecording(open)).toBe(false);
  });

  it('keeps restricted and discarded recordings out', () => {
    const open = row('in_progress');
    expect(isTitledDeviceRecording({ ...open, source: 'desktop' })).toBe(false);
    expect(isTitledDeviceRecording({ ...open, home_hidden: true })).toBe(false);
    expect(isTitledDeviceRecording({ ...open, is_locked: true })).toBe(false);
    expect(isTitledDeviceRecording({ ...open, discarded: true })).toBe(false);
  });

  it('cannot open, star or enter selection before processing', () => {
    const action = vi.fn();
    render(
      <ConversationTile
        conversation={row('in_progress')}
        onClick={action}
        onEnterSelectionMode={action}
        onStarToggle={action}
      />,
    );
    const tile = screen.getByRole('group', { name: 'Conversation: ' + title });
    fireEvent.click(tile);
    fireEvent.doubleClick(tile);
    expect(screen.queryByRole('button')).toBeNull();
    expect(action).not.toHaveBeenCalled();
  });

  it('shows only the gist below the title during a pause', () => {
    render(<ConversationTile conversation={row('in_progress')} />);
    expect(screen.getByRole('img', { name: 'Listening' })).toBeInTheDocument();
    expect(screen.getByText(gist)).toHaveClass('truncate');
    expect(screen.queryByText(/12m/)).toBeNull();
  });

  it('keeps the title and shows listening time when speech resumes', () => {
    const { rerender } = render(<ConversationTile conversation={row('in_progress')} />);
    const tile = screen.getByRole('group', { name: 'Conversation: ' + title });
    rerender(<ConversationTile conversation={row('in_progress', true)} />);
    expect(tile).toHaveTextContent(title);
    expect(tile).toHaveTextContent('Listening · 13m 6s');
    expect(tile).not.toHaveTextContent(gist);
  });

  it('reuses the same gallery tile and enables opening only after handoff', () => {
    const onOpen = vi.fn();
    function gallery(status: Conversation['status']) {
      return (
        <ConversationGallery
          groups={buildTimelineDayGroups({
            conversations: [row(status)],
            recaps: [],
            pinnedId: 'party',
          })}
          selectedId={null}
          onConversationClick={onOpen}
          onRecapClick={vi.fn()}
        />
      );
    }
    const { rerender } = render(gallery('in_progress'));
    const tile = screen.getByRole('group', { name: 'Conversation: ' + title });
    fireEvent.click(tile);
    expect(onOpen).not.toHaveBeenCalled();
    for (const status of ['processing', 'completed'] as const) {
      rerender(gallery(status));
      expect(screen.getByRole('button', { name: 'Conversation: ' + title })).toBe(tile);
    }
    fireEvent.click(tile);
    expect(onOpen).toHaveBeenCalledWith(row('completed'));
  });

  it('shows the existing processing mark while keeping the name', () => {
    render(<ConversationTile conversation={row('processing')} />);
    expect(screen.getByRole('heading', { name: title })).toBeInTheDocument();
    expect(screen.getByText('Processing')).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: 'Listening' })).toBeNull();
  });

  it('finishes with the usual emoji, title and excerpt', () => {
    render(<ConversationTile conversation={row('completed')} />);
    expect(screen.getByText('🎂')).toBeInTheDocument();
    expect(screen.getByText(title)).toBeInTheDocument();
    expect(screen.getByText(gist)).toBeInTheDocument();
    expect(screen.queryByText('Processing')).toBeNull();
  });
});
