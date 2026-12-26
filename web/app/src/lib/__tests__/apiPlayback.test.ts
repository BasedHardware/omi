import { afterEach, describe, expect, it, vi } from 'vitest';
import { playbackTime, transcriptTime } from '@/lib/conversationPlayback';
import { getConversationAudioUrls, getConversationAudioUrlsWithPoll } from '@/lib/api';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'test-token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));

const spans = [{ file_id: 'part', wall_offset: 10, artifact_offset: 0, len: 8 }];
const audio = {
  status: 'cached',
  signed_url: 'https://example.test/clip',
  duration: 8,
  spans,
};
const legacy = { id: 'part', status: 'cached', signed_url: 'https://example.test/part' };

function respond(body: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => Response.json(body)),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('conversation playback', () => {
  it('loads the finished conversation when the server omits individual URLs', async () => {
    respond({ audio_files: [], conversation_audio: audio });
    expect(await getConversationAudioUrls('ready')).toMatchObject([audio]);
    expect((await getConversationAudioUrlsWithPoll('ready')).files).toMatchObject([
      audio,
    ]);
  });

  it('prefers the complete recording to a single part', async () => {
    respond({ audio_files: [legacy], conversation_audio: audio });
    expect(await getConversationAudioUrls('all')).toMatchObject([audio]);
  });

  it('preserves legacy URLs when a combined recording is absent or pending', async () => {
    respond({ audio_files: [legacy] });
    expect(await getConversationAudioUrls('legacy')).toEqual([legacy]);
    respond({ audio_files: [legacy], conversation_audio: { status: 'pending' } });
    expect(await getConversationAudioUrls('building')).toEqual([legacy]);
  });

  it('waits for both sides of a reconnect instead of playing just the first part', async () => {
    const parts = [
      legacy,
      { ...legacy, id: 'second', signed_url: 'https://example.test/second' },
    ];
    respond({
      audio_files: parts,
      conversation_audio: { status: 'pending' },
      poll_after_ms: 2000,
    });
    const pending = [{ id: 'conversation', status: 'pending' }];
    expect(await getConversationAudioUrls('split')).toEqual(pending);
    expect(await getConversationAudioUrlsWithPoll('split')).toEqual({
      files: pending,
      pollAfterMs: 2000,
    });
    respond({ audio_files: parts, conversation_audio: audio });
    expect((await getConversationAudioUrlsWithPoll('split')).files).toMatchObject([
      audio,
    ]);

    respond({ audio_files: parts });
    expect(await getConversationAudioUrls('legacy')).toEqual(parts);
  });

  it('retains the poll hint and terminal unavailability without a file list', async () => {
    respond({
      audio_files: [],
      conversation_audio: { status: 'pending' },
      poll_after_ms: 4000,
    });
    expect(await getConversationAudioUrlsWithPoll('waiting')).toMatchObject({
      files: [{ status: 'pending' }],
      pollAfterMs: 4000,
    });
    respond({ audio_files: [], conversation_audio: { status: 'unavailable' } });
    expect(await getConversationAudioUrls('removed')).toMatchObject([
      { status: 'unavailable' },
    ]);
  });
});

it('does not guess a combined timeline when the server omits its spans', async () => {
  respond({ audio_files: [], conversation_audio: { ...audio, spans: undefined } });
  const [file] = await getConversationAudioUrls('no-spans');
  expect(file.signed_url).toBe(audio.signed_url);
  expect(playbackTime(file.spans, 2)).toBeNull();
  expect(transcriptTime(file.spans, 2)).toBeUndefined();
});

it('returns the combined timeline and reports the separate originals only to the active request', async () => {
  const report = vi.fn();
  respond({ audio_files: [], conversation_audio: audio, original_file_ids: ['held'] });
  expect(await getConversationAudioUrls('first', undefined, report)).toMatchObject([
    audio,
  ]);
  expect(report).toHaveBeenCalledWith(['held']);
  const controller = new AbortController();
  const late = getConversationAudioUrls('late', controller.signal, report);
  controller.abort();
  await late;
  expect(report).toHaveBeenCalledTimes(1);
  respond({ audio_files: [legacy] });
  expect(await getConversationAudioUrls('next', undefined, report)).toEqual([legacy]);
  expect(report).toHaveBeenLastCalledWith([]);
});

it('tells an unreadable answer apart from an empty one', async () => {
  respond({ audio_files: [] });
  expect(await getConversationAudioUrlsWithPoll('none')).toEqual({
    files: [],
    pollAfterMs: null,
  });
  const log = vi.spyOn(console, 'error').mockImplementation(() => {});
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
  expect((await getConversationAudioUrlsWithPoll('offline')).failed).toBe(true);
  log.mockRestore();
});
