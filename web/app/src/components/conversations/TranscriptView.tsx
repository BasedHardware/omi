'use client';

import { useMemo, useRef, useEffect, useState, useCallback } from 'react';
import { Tag, HelpCircle, Play, Pencil, Check, Loader2 } from 'lucide-react';
import { cn } from '@/lib/utils';
import type { TranscriptSegment } from '@/types/conversation';
import type { Person } from '@/types/user';

interface TranscriptViewProps {
  segments: TranscriptSegment[];
  sourceRequest?: { id: string; request: number } | null;
  userName?: string;
  conversationId?: string;
  people?: Person[];
  editable?: boolean;
  /** Called with the block's first segment and the ids of every segment in the block. */
  onSpeakerClick?: (segment: TranscriptSegment, blockSegmentIds: string[]) => void;
  /**
   * Queue an edit to a single segment's text. Fire-and-forget: the parent shows
   * the change optimistically and persists it (serialized). When omitted, text
   * editing is disabled and only the speaker remains editable.
   */
  onSegmentTextChange?: (segmentId: string, text: string) => void;
  /** Id of the segment whose save is currently in flight (shows a spinner). */
  savingSegmentId?: string | null;
  /** When true, text editing is suppressed (e.g. while reprocessing). */
  editingDisabled?: boolean;
  /** Current audio playback time in seconds */
  currentTime?: number;
  /** Whether audio is available for this conversation */
  hasAudio?: boolean;
  /** Callback when user clicks on a segment to seek to that time */
  onSeekTo?: (time: number) => void;
}

/**
 * Format seconds to MM:SS
 */
function formatTimestamp(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${mins}:${secs.toString().padStart(2, '0')}`;
}

/**
 * Get speaker display name
 */
function getSpeakerName(
  segment: TranscriptSegment,
  userName?: string,
  people?: Person[],
): { name: string; isTagged: boolean } {
  // Check if has person_id and find the person
  if (segment.person_id && people) {
    const person = people.find((p) => p.id === segment.person_id);
    if (person) {
      return { name: person.name, isTagged: true };
    }
  }

  // Check if segment has a pre-populated speaker_name
  if (segment.speaker_name) {
    return { name: segment.speaker_name, isTagged: true };
  }

  // Check if it's the user
  if (segment.is_user) {
    return { name: userName || 'You', isTagged: true };
  }

  // Default: untagged speaker
  return { name: `Speaker ${(segment.speaker_id ?? 0) + 1}`, isTagged: false };
}

// Speaker avatar colors matching mobile app
const SPEAKER_COLORS = [
  'bg-white/[0.14] text-text-primary', // user
  'bg-amber-700/30 text-amber-300',
  'bg-blue-900/30 text-blue-300',
  'bg-emerald-800/30 text-emerald-300',
  'bg-rose-900/30 text-rose-300',
  'bg-cyan-700/30 text-cyan-300',
  'bg-lime-800/30 text-lime-300',
  'bg-white/[0.14] text-text-secondary',
  'bg-orange-800/30 text-orange-300',
];

/**
 * Group consecutive segments by speaker for cleaner display
 */
function groupSegmentsBySpeaker(segments: TranscriptSegment[]): TranscriptSegment[][] {
  const groups: TranscriptSegment[][] = [];
  let currentGroup: TranscriptSegment[] = [];
  let currentSpeaker: number | null = null;

  for (const segment of segments) {
    const speakerId = segment.speaker_id ?? null;
    if (speakerId !== currentSpeaker) {
      if (currentGroup.length > 0) {
        groups.push(currentGroup);
      }
      currentGroup = [segment];
      currentSpeaker = speakerId;
    } else {
      currentGroup.push(segment);
    }
  }

  if (currentGroup.length > 0) {
    groups.push(currentGroup);
  }

  return groups;
}

/**
 * Check if a time falls within a segment group's range
 */
function isActiveGroup(
  group: TranscriptSegment[],
  currentTime: number | undefined,
): boolean {
  if (currentTime === undefined) return false;
  const firstSegment = group[0];
  const lastSegment = group[group.length - 1];
  return currentTime >= firstSegment.start && currentTime <= lastSegment.end;
}

/**
 * Inline editor for a single transcript segment's text.
 *
 * The transcript is displayed as merged same-speaker blocks, but the backend
 * edits one segment at a time (keyed by `segment.id`). So in edit mode each
 * underlying segment gets its own field — the edit granularity matches the API.
 * Enter saves and closes the block, Escape cancels, and leaving a field saves it but
 * keeps the block open so the next field stays reachable.
 */
function SegmentTextEditor({
  segment,
  onEnqueueSave,
  onExitEdit,
}: {
  segment: TranscriptSegment;
  onEnqueueSave: (segmentId: string, text: string) => void;
  onExitEdit: () => void;
}) {
  const [draft, setDraft] = useState(segment.text);
  // Guard so Enter/Done (which close the editor) don't also commit a second time
  // via the blur that firing focus-loss triggers as the field unmounts.
  const committedRef = useRef(false);

  const canEdit = Boolean(segment.id);

  // Queue the edit (if changed). The parent persists it serially and
  // owns the saving/error UI, so the editor stays intentionally lightweight.
  const save = useCallback(() => {
    if (committedRef.current) return;
    const trimmed = draft.trim();
    if (segment.id && trimmed && trimmed !== segment.text) {
      onEnqueueSave(segment.id, trimmed);
    }
  }, [draft, segment.id, segment.text, onEnqueueSave]);

  const commit = useCallback(() => {
    save();
    committedRef.current = true;
    onExitEdit();
  }, [save, onExitEdit]);

  const cancel = useCallback(() => {
    committedRef.current = true; // stop the blur handler from committing
    onExitEdit();
  }, [onExitEdit]);

  const handleKeyDown = (e: React.KeyboardEvent) => {
    // Enter commits & closes; Shift+Enter inserts a newline; Escape cancels.
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      commit();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      cancel();
    }
  };

  if (!canEdit) {
    // Segments without an id cannot be targeted by the edit API.
    return (
      <p
        className="leading-relaxed text-text-primary opacity-60"
        title="This segment can't be edited"
      >
        {segment.text}
      </p>
    );
  }

  return (
    <div className="space-y-1">
      <textarea
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={handleKeyDown}
        onBlur={save}
        rows={Math.min(6, Math.max(2, Math.ceil(draft.length / 60)))}
        className={cn(
          'w-full resize-y rounded-lg px-3 py-2 text-sm leading-relaxed',
          'border border-bg-quaternary bg-bg-secondary text-text-primary',
          'outline-none focus:ring-2 focus:ring-white/20',
        )}
      />
      <div className="text-xs text-text-quaternary">Enter to save · Esc to cancel</div>
    </div>
  );
}

export function TranscriptView({
  segments,
  sourceRequest,
  userName,
  conversationId,
  people,
  editable = false,
  onSpeakerClick,
  onSegmentTextChange,
  savingSegmentId,
  editingDisabled = false,
  currentTime,
  hasAudio = false,
  onSeekTo,
}: TranscriptViewProps) {
  const groupedSegments = useMemo(() => groupSegmentsBySpeaker(segments), [segments]);
  const sourceGroupRef = useRef<HTMLDivElement>(null);
  // The block playback last scrolled to, and until when the user's own scrolling wins.
  const followedGroupRef = useRef(-1);
  const followPausedUntilRef = useRef(0);
  const sourceHighlightActive = useRef(Boolean(sourceRequest));
  const [highlightedSource, setHighlightedSource] = useState<string | null>(
    sourceRequest?.id ?? null,
  );
  useEffect(() => {
    sourceHighlightActive.current = Boolean(sourceRequest);
    if (!sourceRequest) {
      setHighlightedSource(null);
      return;
    }
    setHighlightedSource(sourceRequest.id);
    followedGroupRef.current = -1;
    sourceGroupRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    sourceGroupRef.current?.focus({ preventScroll: true });
    const timer = setTimeout(() => {
      sourceHighlightActive.current = false;
      setHighlightedSource(null);
    }, 2500);
    return () => clearTimeout(timer);
  }, [sourceRequest]);
  const activeGroupRef = useRef<HTMLDivElement>(null);
  const [editingGroupIndex, setEditingGroupIndex] = useState<number | null>(null);

  const textEditable =
    editable &&
    Boolean(conversationId) &&
    Boolean(onSegmentTextChange) &&
    !editingDisabled;

  // Close any open editor if text editing gets disabled (e.g. reprocess starts).
  useEffect(() => {
    if (editingDisabled) setEditingGroupIndex(null);
  }, [editingDisabled]);

  // Find the active group index for highlighting
  const activeGroupIndex = useMemo(() => {
    if (currentTime === undefined) return -1;
    return groupedSegments.findIndex((group) => isActiveGroup(group, currentTime));
  }, [groupedSegments, currentTime]);

  // Scroll once to each block playback reaches. currentTime is a dependency so a follow
  // held back by a source highlight or the user's own scrolling resumes afterwards.
  useEffect(() => {
    if (
      activeGroupIndex === -1 ||
      activeGroupIndex === followedGroupRef.current ||
      sourceHighlightActive.current ||
      Date.now() < followPausedUntilRef.current
    )
      return;
    followedGroupRef.current = activeGroupIndex;
    activeGroupRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
  }, [activeGroupIndex, currentTime]);

  const pauseFollow = () => {
    followPausedUntilRef.current = Date.now() + 5000;
  };

  if (!segments || segments.length === 0) {
    return (
      <div className="py-8 text-center text-text-tertiary">No transcript available</div>
    );
  }

  const handleSpeakerClick = (group: TranscriptSegment[]) => {
    if (!editable || !conversationId || !onSpeakerClick) return;
    onSpeakerClick(
      group[0],
      group.flatMap((segment) => segment.id ?? []),
    );
  };

  return (
    <div className="space-y-4" onWheel={pauseFollow} onTouchMove={pauseFollow}>
      {groupedSegments.map((group, groupIndex) => {
        const firstSegment = group[0];
        const lastSegment = group[group.length - 1];
        const { name: speakerName, isTagged } = getSpeakerName(
          firstSegment,
          userName,
          people,
        );
        const isUser = firstSegment.is_user;
        const combinedText = group.map((s) => s.text).join(' ');
        const speakerColorIndex = isUser
          ? 0
          : ((firstSegment.speaker_id ?? 0) % (SPEAKER_COLORS.length - 1)) + 1;
        const isActive = groupIndex === activeGroupIndex;
        const isEditingGroup = editingGroupIndex === groupIndex;
        const isSavingGroup =
          savingSegmentId != null && group.some((s) => s.id === savingSegmentId);

        return (
          <div
            key={groupIndex}
            tabIndex={-1}
            ref={(element) => {
              if (isActive) activeGroupRef.current = element;
              if (group.some((segment) => segment.id === sourceRequest?.id))
                sourceGroupRef.current = element;
            }}
            className={cn(
              'group/segment rounded-xl p-4 transition-all duration-200',
              isUser ? 'border border-white/25 bg-white/[0.08]' : 'bg-bg-tertiary',
              // Active segment highlighting during audio playback
              (isActive || group.some((segment) => segment.id === highlightedSource)) &&
                'bg-white/[0.08] ring-2 ring-white/25',
            )}
          >
            {/* Speaker header */}
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-2">
                {/* Avatar */}
                <div
                  className={cn(
                    'flex h-6 w-6 items-center justify-center rounded-full text-xs font-medium',
                    SPEAKER_COLORS[speakerColorIndex],
                  )}
                >
                  {speakerName.charAt(0).toUpperCase()}
                </div>

                {/* Speaker name - clickable when editable */}
                {editable && conversationId && onSpeakerClick ? (
                  <button
                    onClick={() => handleSpeakerClick(group)}
                    className={cn(
                      'flex items-center gap-1.5 text-sm font-medium',
                      'underline-offset-2 hover:underline',
                      isUser
                        ? 'text-text-primary'
                        : isTagged
                        ? 'text-text-secondary'
                        : 'text-text-tertiary',
                    )}
                  >
                    <span>{speakerName}</span>
                    {!isTagged && <HelpCircle className="h-3.5 w-3.5 text-warning" />}
                    {!isUser && <Tag className="h-3 w-3 opacity-50" />}
                  </button>
                ) : (
                  <span
                    className={cn(
                      'text-sm font-medium',
                      isUser ? 'text-text-primary' : 'text-text-secondary',
                    )}
                  >
                    {speakerName}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                {/* Timestamp - clickable when audio is available */}
                {hasAudio && onSeekTo ? (
                  <button
                    onClick={() => onSeekTo(firstSegment.start)}
                    className={cn(
                      'flex items-center gap-1.5 text-xs',
                      'text-text-quaternary transition-colors hover:text-text-primary',
                      'group',
                    )}
                    title="Click to play from here"
                  >
                    <Play className="h-3 w-3 opacity-0 transition-opacity group-hover:opacity-100" />
                    <span>
                      {formatTimestamp(firstSegment.start)} -{' '}
                      {formatTimestamp(lastSegment.end)}
                    </span>
                  </button>
                ) : (
                  <span className="text-xs text-text-quaternary">
                    {formatTimestamp(firstSegment.start)} -{' '}
                    {formatTimestamp(lastSegment.end)}
                  </span>
                )}

                {/* Per-segment saving indicator (this block's edit is in flight) */}
                {isSavingGroup && (
                  <span className="flex items-center gap-1 text-xs text-text-quaternary">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    <span>Saving…</span>
                  </span>
                )}

                {/* Edit transcript text toggle */}
                {textEditable &&
                  (isEditingGroup ? (
                    <button
                      onClick={() => setEditingGroupIndex(null)}
                      className={cn(
                        'flex items-center gap-1 text-xs font-medium',
                        'text-text-secondary transition-colors hover:text-text-primary',
                      )}
                      title="Done editing"
                    >
                      <Check className="h-3.5 w-3.5" />
                      <span>Done</span>
                    </button>
                  ) : (
                    <button
                      onClick={() => setEditingGroupIndex(groupIndex)}
                      className={cn(
                        'rounded-md p-1 text-text-quaternary',
                        'opacity-0 focus:opacity-100 group-hover/segment:opacity-100',
                        'transition-all hover:bg-bg-quaternary/50 hover:text-text-primary',
                      )}
                      title="Edit transcript text"
                      aria-label="Edit transcript text"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                  ))}
              </div>
            </div>

            {/* Transcript text */}
            {isEditingGroup && onSegmentTextChange ? (
              <div className="space-y-2">
                {group.map((segment, i) => (
                  <SegmentTextEditor
                    key={segment.id ?? `${groupIndex}-${i}`}
                    segment={segment}
                    onEnqueueSave={onSegmentTextChange}
                    onExitEdit={() => setEditingGroupIndex(null)}
                  />
                ))}
              </div>
            ) : (
              <p className="leading-relaxed text-text-primary">{combinedText}</p>
            )}
          </div>
        );
      })}
    </div>
  );
}
