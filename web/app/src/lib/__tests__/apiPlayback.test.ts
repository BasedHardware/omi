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
