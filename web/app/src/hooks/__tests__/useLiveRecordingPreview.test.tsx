import { act, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { getLiveRecordingPreview } from '@/lib/api';
import { setCacheOwner } from '@/lib/cache';
import { buildTimelineDayGroups } from '@/lib/conversationTimeline';
import type { LiveConversation } from '@/lib/omiApi.generated';
import type { Conversation } from '@/types/conversation';
import { useLiveRecordingPreview } from '../useLiveRecordingPreview';

vi.mock('@/lib/api', () => ({ getLiveRecordingPreview: vi.fn() }));

const getPreview = vi.mocked(getLiveRecordingPreview);
const open: LiveConversation = {
  id: 'window',
  status: 'in_progress',
  tile_state: 'live',
  created_at: '2026-12-26T23:51:00Z',
  started_at: '2026-12-26T23:51:00Z',
  finished_at: '2026-12-27T00:01:00Z',
  structured: { title: 'Party', overview: 'Saturday at three' },
};
const other: Conversation = {
  ...open,
  id: 'other',
  status: 'completed',
  started_at: '2026-12-26T23:30:00Z',
};
const newer: Conversation = { ...other, id: 'newer', started_at: '2026-12-27T00:00:30Z' };
const refresh = vi.fn(async () => true);
function mount() {
  return renderHook(
    ({ owner, enabled, rows }) => {
      const { row } = useLiveRecordingPreview(owner, enabled, refresh, rows);
      return buildTimelineDayGroups({
        conversations: row ? [row, ...rows] : rows,
        recaps: [],
      }).flatMap((group) => group.items);
    },
    { initialProps: { owner: 'a', enabled: true, rows: [other] as Conversation[] } },
  );
}

async function tick(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

describe('Live recording preview', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    setCacheOwner('a');
    getPreview.mockResolvedValue({ v3: true, conversation: open });
  });

  afterEach(() => {
    setCacheOwner(null);
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.clearAllMocks();
  });

  it('keeps the first slot through a rename, list refresh and completion across midnight', async () => {
    const { result, rerender } = mount();
    await tick();
    expect(result.current.map((item) => item.id)).toEqual(['window', 'other']);
    getPreview.mockResolvedValueOnce({
      v3: true,
      conversation: { ...open, structured: { title: 'My title' } },
    });
    await tick(60_000);
    expect(result.current[0]).toMatchObject({
      conversation: { structured: { title: 'My title' } },
    });
    getPreview.mockResolvedValueOnce({ v3: true, conversation: null });
    refresh.mockImplementationOnce(async () => {
      expect(result.current[0].id).toBe('window');
      rerender({
        owner: 'a',
        enabled: true,
        rows: [other, { ...open, status: 'processing' }],
      });
      return true;
    });
    await tick(60_000);
    expect(refresh).toHaveBeenCalledOnce();
    expect(result.current.map((item) => item.id)).toEqual(['window', 'other']);
    rerender({
      owner: 'a',
      enabled: true,
      rows: [other, { ...open, status: 'completed' }],
    });
    expect(result.current[0]).toMatchObject({ conversation: { status: 'completed' } });
    expect(result.current).toHaveLength(2);
  });

  it('keeps an ended recording until a list read answers, even when another one starts', async () => {
    const { result, rerender } = mount();
    await tick();
    refresh.mockResolvedValueOnce(false);
    getPreview.mockResolvedValue({ v3: true, conversation: { ...open, id: 'next' } });
    await tick(60_000);
    expect(result.current.map((item) => item.id)).toEqual(['window', 'other']);
    refresh.mockImplementationOnce(async () => {
      rerender({
        owner: 'a',
        enabled: true,
        rows: [{ ...open, status: 'completed' }, other],
      });
      return true;
    });
    await tick(60_000);
    expect(refresh).toHaveBeenCalledTimes(2);
    expect(result.current.map((item) => item.id).sort()).toEqual([
      'next',
      'other',
      'window',
    ]);
  });

  it('shows an open recording again after an answer that missed it', async () => {
    const { result } = mount();
    await tick();
    for (const missed of [
      { v3: false, conversation: null },
      { v3: true, conversation: null },
      { v3: true, conversation: { ...open, structured: {} } },
    ]) {
      getPreview.mockResolvedValueOnce(missed);
      await tick(60_000);
      expect(result.current.map((item) => item.id)).toEqual(['other']);
      await tick(60_000);
      expect(result.current.map((item) => item.id)).toEqual(['window', 'other']);
    }
    expect(refresh).toHaveBeenCalledTimes(2);
  });

  it('keeps newer rows above the open and the finished recording', async () => {
    const { result, rerender } = mount();
    await tick();
    rerender({ owner: 'a', enabled: true, rows: [newer, other] });
    expect(result.current.map((item) => item.id)).toEqual(['newer', 'window', 'other']);
    const finished = { ...open, status: 'completed' as const };
    rerender({ owner: 'a', enabled: true, rows: [newer, finished, other] });
    expect(result.current.map((item) => item.id)).toEqual(['newer', 'window', 'other']);
  });

  it('prefers a list row and never restores its preview after deletion', async () => {
    const { result, rerender } = mount();
    await tick();
    rerender({ owner: 'a', enabled: true, rows: [{ ...open, status: 'completed' }] });
    expect(result.current).toHaveLength(1);
    rerender({ owner: 'a', enabled: true, rows: [other] });
    await tick(60_000);
    expect(result.current.map((item) => item.id)).toEqual(['other']);
  });

  it('drops late answers from a previous account and skips signed-out reads', async () => {
    let answer!: () => void;
    getPreview.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          answer = () => resolve({ v3: true, conversation: open });
        }),
    );
    const { result, rerender } = mount();
    setCacheOwner('b');
    getPreview.mockResolvedValue({ v3: false, conversation: null });
    rerender({ owner: 'b', enabled: true, rows: [other] });
    answer();
    await tick();
    expect(result.current.map((item) => item.id)).toEqual(['other']);
    setCacheOwner(null);
    rerender({ owner: '', enabled: true, rows: [] });
    await tick(60_000);
    expect(getPreview).toHaveBeenCalledTimes(2);
  });

  it('keeps the ordinary list on an error, a deletion, or an untitled recording', async () => {
    const { result } = mount();
    await tick();
    getPreview.mockRejectedValueOnce(new Error('404'));
    getPreview.mockResolvedValueOnce({ v3: true, conversation: null });
    getPreview.mockResolvedValueOnce({
      v3: true,
      conversation: { ...open, structured: {} },
    });
    for (let i = 0; i < 3; i++) {
      await tick(60_000);
      expect(result.current.map((item) => item.id)).toEqual(['other']);
    }
  });

  it('only polls a visible, unfiltered gallery once per minute', async () => {
    const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(true);
    const { rerender, unmount } = mount();
    await tick(120_000);
    expect(getPreview).not.toHaveBeenCalled();
    hidden.mockReturnValue(false);
    act(() => {
      document.dispatchEvent(new Event('visibilitychange'));
    });
    await tick(119_999);
    expect(getPreview).toHaveBeenCalledTimes(2);
    rerender({ owner: 'a', enabled: false, rows: [other] });
    await tick(120_000);
    unmount();
    expect(getPreview).toHaveBeenCalledTimes(2);
  });
});
