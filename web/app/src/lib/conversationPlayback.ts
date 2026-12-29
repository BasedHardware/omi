import type {
  AudioFileUrlInfo,
  AudioUrlsResponse,
  ConversationAudioSpanInfo,
} from './omiApi.generated';

export type PlaybackFile = AudioFileUrlInfo & { spans?: ConversationAudioSpanInfo[] };

export function playbackFiles(response: AudioUrlsResponse): PlaybackFile[] {
  const combined = response.conversation_audio;
  const parts = response.audio_files ?? [];
  // V3 returns an empty part list once its single conversation MP3 is ready.
  if (combined?.status === 'cached' && combined.signed_url) {
    return [
      {
        ...combined,
        id: 'conversation',
        duration: combined.duration ?? undefined,
        spans: combined.spans ?? [],
      },
    ];
  }
  // The web player loads one file. A ready first part can end at a reconnect.
  if (combined?.status === 'pending' && parts.length > 1) {
    return [{ id: 'conversation', status: 'pending' }];
  }
  if (parts.length) return parts;
  if (combined?.status === 'pending' || combined?.status === 'unavailable') {
    return [{ id: 'conversation', status: combined.status }];
  }
  return [];
}

// The combined MP3 omits gaps. Match mobile's half-open transcript spans and
// never start a different segment when a tap falls in a gap.
export function playbackTime(spans: PlaybackFile['spans'], wall: number) {
  if (!spans) return wall; // Individual file, no gaps collapsed.
  const span = spans.find((s) => wall >= s.wall_offset && wall < s.wall_offset + s.len);
  return span ? span.artifact_offset + (wall - span.wall_offset) : null;
}

export function transcriptTime(spans: PlaybackFile['spans'], time: number) {
  if (!spans) return time;
  if (!spans.length) return undefined;
  const span = spans.find(
    (s) => time >= s.artifact_offset && time < s.artifact_offset + s.len,
  );
  if (span) return span.wall_offset + (time - span.artifact_offset);
  const last = spans[spans.length - 1];
  return time >= last.artifact_offset + last.len
    ? last.wall_offset + last.len
    : undefined;
}
