'use client';

import { useState, useCallback, useRef, useEffect } from 'react';
import dynamic from '@tschk/moonshine-next/dynamic';
import { motion, AnimatePresence } from 'framer-motion';
import {
  ArrowLeft,
  Star,
  Clock,
  Calendar,
  CheckSquare,
  MessageSquare,
  FileText,
  MapPin,
  Sparkles,
  ChevronDown,
  ChevronUp,
  RefreshCw,
} from 'lucide-react';
import { LoadError } from '@/components/ui/LoadError';
import { cn } from '@/lib/utils';
import { formatTime, formatDuration } from '@/lib/utils';
import ReactMarkdown from 'react-markdown';
import { TranscriptView } from './TranscriptView';
import { AppSummaryCard } from './AppSummaryCard';
import { ActionItemsTab, NextStepsList } from './NoteActionItems';
import { repairNoteCitations } from '@omi/note-shared/note-citations.mjs';
import { NoteInsights } from './NoteInsights';
import { NoteParticipants } from './NoteParticipants';
import { NoteSections } from './NoteSections';
import { GenerateSummaryButton } from './GenerateSummaryButton';
import { ConversationActionsMenu } from './ConversationActionsMenu';
import { EditableTitle } from './EditableTitle';
import { SpeakerTagSheet } from './SpeakerTagSheet';
import { ManagePeopleModal } from './ManagePeopleModal';
import { OriginalAudio } from './OriginalAudio';
import { AudioPlayer, AudioPlayerRef } from './AudioPlayer';
import { ConversationScreenFrameBanner } from './ConversationScreenFrameBanner';
import { ConversationScreenFrameCarousel } from './ConversationScreenFrameCarousel';
import { ScreenFrameLightbox } from './ScreenFrameLightbox';
import { ConfirmDialog } from '@/components/ui/ConfirmDialog';
import { usePeople } from '@/hooks/usePeople';
import { useScreenFrames } from '@/hooks/useScreenFrames';
import {
  BANNER_LIGHTBOX_INDEX,
  buildLightboxFrames,
  resolveIndexAfterRemoval,
  stripFrameLightboxIndex,
} from '@/lib/screenFrames';
import {
  precacheConversationAudio,
  getConversationAudioUrls,
  updateSegmentText,
  reprocessConversation,
} from '@/lib/api';
import { cacheSession } from '@/lib/cache';
import type { PlaybackFile } from '@/lib/conversationPlayback';
import { PostHogManager } from '@/lib/analytics/posthog';
import type {
  Conversation,
  AppResponse,
  TranscriptSegment,
  Geolocation,
  NoteInsight,
  StructuredActionItem,
} from '@/types/conversation';
import { mergeChanges, type ConversationChanges } from '@/lib/conversationChanges';
import { isFirstPartyNoteSelection, meetingTypeLabel } from '@/lib/meetingNotes';
import { conversationDisplayTitle } from '@/lib/conversationTitle';
import { transcriptNotice } from '@/lib/conversationHome';
import {
  selectConversationSummary,
  type SummarySection,
} from '@/lib/conversationSummarySelection';

// Code-split the location preview out of the conversation panel bundle
const SingleLocationMap = dynamic(() => import('@/components/ui/SingleLocationMap'), {
  ssr: false,
  loading: () => (
    <div className="flex h-full animate-pulse items-center justify-center rounded-r-xl bg-bg-tertiary">
      <MapPin className="h-8 w-8 text-text-quaternary" />
    </div>
  ),
});

interface ConversationDetailPanelProps {
  conversationId: string;
  conversation: Conversation | null;
  loading: boolean;
  userName?: string;
  onBack?: () => void;
  /** `changes` names what was edited. Without it the whole answer of a reprocess is new. */
  onConversationUpdate?: (
    conversation: Conversation,
    changes?: ConversationChanges,
  ) => void;
  onDelete?: () => void;
}

// Give a reprocess this long before we stop waiting and surface a failure, so a
// hung request can't leave the UI stuck on "Reprocessing…" indefinitely.
const REPROCESS_TIMEOUT_MS = 90_000;

type TabId = 'summary' | 'actions' | 'transcript';

interface Tab {
  id: TabId;
  label: string;
  icon: React.ReactNode;
  count?: number;
  disabled?: boolean;
}

/**
 * Format date for display
 */
function formatDate(dateString: string | null): string {
  if (!dateString) return '';
  const date = new Date(dateString);
  return date.toLocaleDateString('en-US', {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  });
}

/**
 * Calculate duration between two timestamps
 */
function calculateDuration(start: string | null, end: string | null): number {
  if (!start || !end) return 0;
  const startDate = new Date(start);
  const endDate = new Date(end);
  return Math.floor((endDate.getTime() - startDate.getTime()) / 1000);
}

const OVERVIEW_MARKDOWN_CLASS =
  'text-text-secondary leading-relaxed text-lg prose max-w-none prose-invert prose-headings:mt-4 prose-headings:mb-2 prose-headings:font-semibold prose-headings:text-text-primary prose-p:my-2 prose-ul:my-2 prose-ol:my-2 prose-li:my-1 prose-strong:text-text-primary first:prose-headings:mt-0';

function OverviewMarkdown({
  overview,
  transcriptIDs,
}: {
  overview: string;
  transcriptIDs: string[];
}) {
  return (
    <div className={OVERVIEW_MARKDOWN_CLASS}>
      <ReactMarkdown>{repairNoteCitations(overview, transcriptIDs).text}</ReactMarkdown>
    </div>
  );
}

/**
 * Summary tab content with app summaries and optional location map
 */
interface SummaryTabProps {
  overview: string;
  transcriptSegments?: TranscriptSegment[];
  onOpenSource?: (id: string) => void;
  sections?: SummarySection[] | null;
  insights?: NoteInsight[] | null;
  actionItems?: StructuredActionItem[];
  category?: string;
  conversationId: string;
  appResults: AppResponse[];
  suggestedAppIds: string[];
  onGenerateComplete?: (conversation: Conversation) => void;
  geolocation?: Geolocation | null;
}

export function SummaryTab({
  overview,
  transcriptSegments = [],
  onOpenSource,
  sections,
  insights,
  actionItems,
  category,
  conversationId,
  appResults,
  suggestedAppIds,
  onGenerateComplete,
  geolocation,
}: SummaryTabProps) {
  const summary = selectConversationSummary({
    structured: { overview, sections },
    apps_results: appResults,
  });
  const transcriptIDs = transcriptSegments.flatMap((segment) =>
    segment.id ? [segment.id] : [],
  );
  const isStructuredNote = isFirstPartyNoteSelection(summary.kind, sections);
  const secondaryAppResults = (appResults ?? []).filter(
    (result, index) => result.content?.trim() && index !== summary.resultIndex,
  );
  const hasAppSummaries = secondaryAppResults.length > 0;
  const hasLocation = geolocation && geolocation.latitude && geolocation.longitude;

  // State for expandable text
  const [isExpanded, setIsExpanded] = useState(false);
  const [needsTruncation, setNeedsTruncation] = useState(false);
  const [mapHeight, setMapHeight] = useState(0);
  const textRef = useRef<HTMLDivElement>(null);
  const mapRef = useRef<HTMLDivElement>(null);

  // Check if text overflows the map height
  useEffect(() => {
    const checkOverflow = () => {
      if (textRef.current && mapRef.current && hasLocation) {
        const actualMapHeight = mapRef.current.clientHeight;
        setMapHeight(actualMapHeight);
        // Only truncate if text is taller than the map (minus some padding for the button)
        setNeedsTruncation(textRef.current.scrollHeight > actualMapHeight - 40);
      }
    };

    // Small delay to ensure map has rendered
    const timer = setTimeout(checkOverflow, 100);
    window.addEventListener('resize', checkOverflow);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('resize', checkOverflow);
    };
  }, [summary.content, hasLocation]);

  return (
    <div className="space-y-6">
      {/* Summary Section with optional Map */}
      {hasLocation ? (
        <div className="noise-overlay overflow-hidden rounded-xl border border-white/[0.04]">
          <div className="grid min-h-[280px] grid-cols-1 md:grid-cols-2 md:items-start">
            {/* Left: Overview content */}
            <div className="relative p-5 pt-4">
              <div
                ref={textRef}
                className={cn(
                  'transition-all duration-300',
                  !isExpanded && needsTruncation && 'overflow-hidden',
                )}
                style={
                  !isExpanded && needsTruncation && mapHeight > 0
                    ? { maxHeight: mapHeight - 56 }
                    : undefined
                }
              >
                {category && (
                  <div className="mb-3">
                    <span className="inline-flex rounded-full bg-white/[0.08] px-3 py-1 text-xs font-medium capitalize text-text-primary">
                      {category}
                    </span>
                  </div>
                )}
                {isStructuredNote && (
                  <NoteInsights insights={insights} transcriptIDs={transcriptIDs} />
                )}
                {isStructuredNote && sections ? (
                  <NoteSections
                    sections={sections}
                    onOpenSource={onOpenSource}
                    transcriptSegments={transcriptSegments}
                  />
                ) : (
                  <OverviewMarkdown
                    overview={summary.content}
                    transcriptIDs={transcriptIDs}
                  />
                )}
                {geolocation.address && (
                  <div className="mt-4 flex items-start gap-2 text-sm text-text-tertiary">
                    <MapPin className="mt-0.5 h-4 w-4 flex-shrink-0" />
                    <span>{geolocation.address}</span>
                  </div>
                )}
              </div>

              {/* Gradient fade and Show more button */}
              {needsTruncation && (
                <div
                  className={cn(
                    'mt-2',
                    !isExpanded &&
                      'absolute bottom-0 left-0 right-0 bg-gradient-to-t from-bg-secondary via-bg-secondary/90 to-transparent px-5 pb-4 pt-12',
                  )}
                >
                  <button
                    onClick={() => setIsExpanded(!isExpanded)}
                    className="flex items-center gap-1 text-sm text-text-primary transition-colors hover:text-text-secondary"
                  >
                    {isExpanded ? (
                      <>
                        <ChevronUp className="h-4 w-4" />
                        <span>Show less</span>
                      </>
                    ) : (
                      <>
                        <ChevronDown className="h-4 w-4" />
                        <span>Show more</span>
                      </>
                    )}
                  </button>
                </div>
              )}
            </div>
            {/* Right: Map */}
            <div ref={mapRef} className="relative aspect-video overflow-hidden">
              <SingleLocationMap
                latitude={geolocation.latitude}
                longitude={geolocation.longitude}
                address={geolocation.address}
                height="100%"
              />
            </div>
          </div>
        </div>
      ) : (
        /* Full-width overview when no location */
        <div>
          {category && (
            <div className="mb-3">
              <span className="inline-flex rounded-full bg-white/[0.08] px-3 py-1 text-xs font-medium capitalize text-text-primary">
                {category}
              </span>
            </div>
          )}
          {isStructuredNote && (
            <NoteInsights insights={insights} transcriptIDs={transcriptIDs} />
          )}
          {isStructuredNote && sections ? (
            <NoteSections
              sections={sections}
              onOpenSource={onOpenSource}
              transcriptSegments={transcriptSegments}
            />
          ) : (
            <OverviewMarkdown overview={summary.content} transcriptIDs={transcriptIDs} />
          )}
        </div>
      )}

      {isStructuredNote && actionItems && actionItems.length > 0 && (
        <NextStepsList items={actionItems} transcriptIDs={transcriptIDs} />
      )}

      {/* App Summaries Section */}
      <div className="border-t border-bg-tertiary pt-4">
        {/* Section Header with Generate Button */}
        <div className="mb-4 flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Sparkles className="h-4 w-4 text-text-primary" />
            <h3 className="text-sm font-medium text-text-primary">Summary Templates</h3>
          </div>
          <GenerateSummaryButton
            conversationId={conversationId}
            suggestedAppIds={suggestedAppIds}
            existingAppResults={appResults}
            onGenerateComplete={onGenerateComplete}
          />
        </div>

        {/* App Summary Cards */}
        {hasAppSummaries && (
          <div className="space-y-3">
            {secondaryAppResults.map((appResponse, index) => (
              <AppSummaryCard
                key={`${appResponse.app_id}-${index}`}
                appResponse={appResponse}
              />
            ))}
          </div>
        )}

        {/* Empty state for templates */}
        {!hasAppSummaries && (
          <p className="mt-2 text-sm text-text-tertiary">
            No summaries yet. Click Templates above to generate one or create a custom
            template.
          </p>
        )}
      </div>
    </div>
  );
}

/**
 * Loading skeleton
 */
function DetailSkeleton() {
  return (
    <div className="animate-pulse p-6">
      {/* Header */}
      <div className="mb-6 flex items-start gap-4">
        <div className="h-14 w-14 rounded-2xl bg-bg-tertiary" />
        <div className="flex-1">
          <div className="mb-2 h-6 w-3/4 rounded bg-bg-tertiary" />
          <div className="flex gap-3">
            <div className="h-4 w-24 rounded bg-bg-tertiary" />
            <div className="h-4 w-20 rounded bg-bg-tertiary" />
          </div>
        </div>
      </div>

      {/* Tabs */}
      <div className="mb-6 flex gap-2">
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-10 w-24 rounded-lg bg-bg-tertiary" />
        ))}
      </div>

      {/* Content */}
      <div className="space-y-3">
        <div className="h-4 w-full rounded bg-bg-tertiary" />
        <div className="h-4 w-5/6 rounded bg-bg-tertiary" />
        <div className="h-4 w-4/6 rounded bg-bg-tertiary" />
      </div>
    </div>
  );
}

export function ConversationDetailPanel({
  conversationId,
  conversation,
  loading,
  userName,
  onBack,
  onConversationUpdate,
  onDelete,
}: ConversationDetailPanelProps) {
  const [sourceRequest, setSourceRequest] = useState<{
    id: string;
    request: number;
  } | null>(null);
  const [activeTab, setActiveTab] = useState<TabId>('summary');
  const [selectedSegment, setSelectedSegment] = useState<TranscriptSegment | null>(null);
  const [showTagSheet, setShowTagSheet] = useState(false);
  const [showManagePeople, setShowManagePeople] = useState(false);
  // Whether a transcript segment was edited this session (derived summary/search
  // is now stale until the conversation is reprocessed — see the nudge banner).
  const [transcriptEdited, setTranscriptEdited] = useState(false);
  const [isReprocessing, setIsReprocessing] = useState(false);
  // Set when a reprocess errors or times out, so the failure is surfaced to the
  // user (not just console) and they can retry — the summary stays stale.
  const [reprocessFailed, setReprocessFailed] = useState(false);
  // Serialized transcript-edit save queue. Segment edits are persisted one at a
  // time so concurrent PATCHes can't lose-update the backend's read-modify-write
  // of the whole segments array (each save reads the state left by the previous
  // one). `saveBatch` drives the "Saving X of N" progress UI.
  const saveQueueRef = useRef<
    Array<{ segmentId: string; text: string; prevText: string }>
  >([]);
  const processingRef = useRef(false);
  const [saveBatch, setSaveBatch] = useState<{
    total: number;
    done: number;
    savingId: string | null;
    failed: number;
  }>({ total: 0, done: 0, savingId: null, failed: 0 });
  const { people } = usePeople();

  // Meeting-note screenshots: banner + carousel + lightbox state.
  const screenFrames = useScreenFrames(conversationId);
  const [lightboxIndex, setLightboxIndex] = useState<number | null>(null);
  const [pendingFrameDelete, setPendingFrameDelete] = useState<
    { kind: 'frame'; frameId: string } | { kind: 'all' } | null
  >(null);
  const [deletingFrameId, setDeletingFrameId] = useState<string | null>(null);
  const [deletingAllFrames, setDeletingAllFrames] = useState(false);

  // The lightbox steps through the banner (if any) plus the strip, in that
  // order, as one list — see `@/lib/screenFrames` for why the banner isn't a
  // disjoint sequence from the strip.
  const lightboxFrames = buildLightboxFrames(screenFrames.frameSet);

  // If that combined list shrinks (a delete just landed) while the lightbox
  // is open, clamp its index into the new bounds or close it if nothing is
  // left. Never guess *which* frame that lands on beyond clamping — see
  // `@/lib/screenFrames` for why banner/strip promotion stays server-owned.
  useEffect(() => {
    const newLength = lightboxFrames.length;
    setLightboxIndex((current) =>
      current === null ? null : resolveIndexAfterRemoval(current, newLength),
    );
  }, [lightboxFrames.length]);

  const openScreenFrameLightboxForStripIndex = useCallback(
    (stripIndex: number) => {
      setLightboxIndex(stripFrameLightboxIndex(screenFrames.frameSet, stripIndex));
    },
    [screenFrames.frameSet],
  );

  const openScreenFrameLightboxForBanner = useCallback(() => {
    setLightboxIndex(BANNER_LIGHTBOX_INDEX);
  }, []);

  const closeScreenFrameLightbox = useCallback(() => {
    setLightboxIndex(null);
  }, []);

  const requestDeleteScreenFrame = useCallback((frameId: string) => {
    setPendingFrameDelete({ kind: 'frame', frameId });
  }, []);

  const requestDeleteAllScreenFrames = useCallback(() => {
    setPendingFrameDelete({ kind: 'all' });
  }, []);

  const confirmPendingFrameDelete = useCallback(async () => {
    const pending = pendingFrameDelete;
    if (!pending) return;
    setPendingFrameDelete(null);

    if (pending.kind === 'frame') {
      setDeletingFrameId(pending.frameId);
      try {
        await screenFrames.deleteFrame(pending.frameId);
      } finally {
        setDeletingFrameId(null);
      }
    } else {
      setDeletingAllFrames(true);
      try {
        await screenFrames.deleteAll();
        setLightboxIndex(null);
      } finally {
        setDeletingAllFrames(false);
      }
    }
  }, [pendingFrameDelete, screenFrames]);

  // Refs holding the *currently displayed* conversation id and object, so async
  // completions (segment saves, reprocess) can (a) build optimistic updates from
  // the latest state and (b) bail out if the user switched conversations while a
  // request was in flight — otherwise a stale response would clobber the new
  // conversation's UI (displayed id vs. request id divergence).
  const convIdRef = useRef(conversationId);
  const conversationRef = useRef(conversation);
  useEffect(() => {
    convIdRef.current = conversationId;
    conversationRef.current = conversation;
  }, [conversationId, conversation]);

  // Reset all edit/save state when switching to a different conversation so
  // nothing leaks across (queued saves, progress, "edited" nudge, reprocessing).
  useEffect(() => {
    saveQueueRef.current = [];
    processingRef.current = false;
    setSaveBatch({ total: 0, done: 0, savingId: null, failed: 0 });
    setTranscriptEdited(false);
    setIsReprocessing(false);
    setReprocessFailed(false);
    setLightboxIndex(null);
    setPendingFrameDelete(null);
    setDeletingFrameId(null);
    setDeletingAllFrames(false);
  }, [conversationId]);

  const isSavingSegments = saveBatch.total > saveBatch.done;

  // Audio state
  const audioPlayerRef = useRef<AudioPlayerRef>(null);
  const [originals, setOriginals] = useState<{ sourceKey: string; ids: string[] }>();
  const [audioAvailable, setAudioAvailable] = useState(false);
  const [audioFailed, setAudioFailed] = useState(false);
  const [audioAttempt, setAudioAttempt] = useState(0);
  const [playback, setPlayback] = useState<{ id: string; files: PlaybackFile[] }>();

  const [currentPlaybackTime, setCurrentPlaybackTime] = useState<number | undefined>(
    undefined,
  );

  // Check audio availability for the conversation
  const hasAudioFiles = Boolean(conversation?.audio_files?.length);
  // Do not restart a pending poll on every refresh of an unchanged conversation.
  const sourceKey =
    conversation?.id === conversationId && !conversation.is_locked
      ? JSON.stringify([
          conversationId,
          conversation.status,
          conversation.conversation_audio?.audio_files_fingerprint,
          conversation.audio_files?.map((file) => [
            file.id,
            file.source_fingerprint,
            file.duration,
          ]),
        ])
      : null;
  const fetchedAudioFiles = playback?.id === sourceKey ? playback.files : [];

  useEffect(() => {
    setOriginals(undefined);
    setPlayback(undefined);
    setAudioAvailable(false);
    setAudioFailed(false);
    setCurrentPlaybackTime(undefined);
    if (!sourceKey) return;
    const id = sourceKey;
    const abortController = new AbortController();
    const signal = abortController.signal;

    const loadUrls = () =>
      getConversationAudioUrls(conversationId, signal, (ids) => {
        if (!signal.aborted)
          setOriginals(ids.length ? { sourceKey: id, ids } : undefined);
      });

    async function checkAudioAvailability() {
      // If audio_files array has data, audio is available
      if (hasAudioFiles) {
        setAudioAvailable(true);

        // Try to get URLs immediately (might already be cached)
        const cachedUrls = await loadUrls();
        if (signal.aborted) return;

        // Check if we got valid signed URLs
        if (cachedUrls?.[0]?.signed_url || cachedUrls?.[0]?.status === 'unavailable') {
          setPlayback({ id, files: cachedUrls });
          return;
        }

        // URLs not cached - trigger precache and wait
        await precacheConversationAudio(conversationId, signal);
        if (signal.aborted) return;

        // Fetch signed URLs after precaching
        const audioUrls = await loadUrls();
        if (signal.aborted) return;

        if (audioUrls?.length) {
          setPlayback({ id, files: audioUrls });
        } else {
          setAudioAvailable(false);
        }
        return;
      }

      // Otherwise, try to fetch audio URLs with retries
      for (let attempt = 0; attempt < 3; attempt++) {
        if (signal.aborted) return;
        if (attempt > 0) {
          await new Promise((resolve) => setTimeout(resolve, 500));
        }

        const audioUrls = await loadUrls();
        if (signal.aborted) return;

        if (audioUrls && audioUrls.length > 0) {
          setAudioAvailable(true);
          setPlayback({ id, files: audioUrls });
          return;
        }
      }
      setAudioAvailable(false);
    }

    checkAudioAvailability().catch((err) => {
      if (signal.aborted) return;
      console.error('Error fetching audio URLs:', err);
      setAudioAvailable(false);
      setAudioFailed(true);
    });
    return () => abortController.abort();
  }, [conversationId, sourceKey, hasAudioFiles, audioAttempt]);

  const handleAudioTimeUpdate = useCallback((time: number | undefined) => {
    setCurrentPlaybackTime(time);
  }, []);

  const handleSeekTo = useCallback((time: number) => {
    audioPlayerRef.current?.playFromTranscript(time);
  }, []);

  // Handle speaker click from transcript
  const handleSpeakerClick = useCallback((segment: TranscriptSegment) => {
    setSelectedSegment(segment);
    setShowTagSheet(true);
  }, []);

  // Handle segment updates from transcript editing
  const handleSegmentsUpdate = useCallback(
    (segmentIds: string[], personId: string | null, isUser: boolean) => {
      if (!conversation || !onConversationUpdate) return;

      const updatedSegments = (conversation.transcript_segments ?? []).map((seg) => {
        if (seg.id && segmentIds.includes(seg.id)) {
          return {
            ...seg,
            is_user: isUser,
            person_id: isUser ? null : personId,
          };
        }
        return seg;
      });

      const changes = { transcript_segments: updatedSegments };
      onConversationUpdate({ ...conversation, ...changes }, changes);
    },
    [conversation, onConversationUpdate],
  );

  // Immutably patch a single segment's text from the *latest* conversation state
  // (via ref, not a stale closure) so overlapping edits don't drop each other.
  const applyOptimisticText = useCallback(
    (segmentId: string, text: string) => {
      const latest = conversationRef.current;
      if (!latest || !onConversationUpdate) return;
      const changes = {
        transcript_segments: (latest.transcript_segments ?? []).map((seg) =>
          seg.id === segmentId ? { ...seg, text } : seg,
        ),
      };
      onConversationUpdate({ ...latest, ...changes }, changes);
    },
    [onConversationUpdate],
  );

  // Drain the save queue one PATCH at a time. Serializing is the correctness fix:
  // the backend rewrites the whole segments array, so concurrent writes lose-update
  // — running them sequentially means each save reads the previous one's result.
  const processSaveQueue = useCallback(async () => {
    if (processingRef.current) return;
    processingRef.current = true;
    const convId = convIdRef.current;
    const isCurrentSession = cacheSession();
    try {
      while (saveQueueRef.current.length > 0) {
        // Abandon the batch if the user navigated to another conversation or signed out.
        if (convIdRef.current !== convId || !isCurrentSession()) {
          saveQueueRef.current = [];
          break;
        }
        const task = saveQueueRef.current.shift()!;
        setSaveBatch((s) => ({ ...s, savingId: task.segmentId }));
        try {
          await updateSegmentText(convId, task.segmentId, task.text);
          if (convIdRef.current === convId) {
            setTranscriptEdited(true);
            PostHogManager.track('Transcript Segment Edited', {
              conversation_id: convId,
              segment_id: task.segmentId,
            });
          }
        } catch (error) {
          console.error('Failed to save transcript segment edit:', error);
          // Revert the optimistic change so the UI reflects the persisted truth.
          if (convIdRef.current === convId)
            applyOptimisticText(task.segmentId, task.prevText);
          setSaveBatch((s) => ({ ...s, failed: s.failed + 1 }));
        } finally {
          setSaveBatch((s) => ({ ...s, done: s.done + 1, savingId: null }));
        }
      }
    } finally {
      processingRef.current = false;
      // Collapse the progress counters once the queue is fully drained (keep the
      // failure count so the error banner persists until the next edit).
      if (saveQueueRef.current.length === 0) {
        setSaveBatch((s) => ({ total: 0, done: 0, savingId: null, failed: s.failed }));
      }
    }
  }, [applyOptimisticText]);

  // Enqueue a segment edit: show it optimistically now, persist it in order.
  const enqueueSegmentSave = useCallback(
    (segmentId: string, text: string) => {
      const latest = conversationRef.current;
      if (!latest) return;
      const prevText =
        (latest.transcript_segments ?? []).find((seg) => seg.id === segmentId)?.text ??
        '';
      const trimmed = text.trim();
      if (!trimmed || trimmed === prevText) return;

      applyOptimisticText(segmentId, trimmed);
      saveQueueRef.current.push({ segmentId, text: trimmed, prevText });
      // A new edit while the queue is idle starts a fresh batch (clears old errors).
      setSaveBatch((s) => {
        const fresh = s.total === s.done;
        return {
          total: (fresh ? 0 : s.total) + 1,
          done: fresh ? 0 : s.done,
          savingId: s.savingId,
          failed: fresh ? 0 : s.failed,
        };
      });
      void processSaveQueue();
    },
    [applyOptimisticText, processSaveQueue],
  );

  // Reprocess the conversation to refresh summary/search after transcript edits.
  // Reprocessing is heavy; race it against a timeout so a hung request can't leave
  // the UI stuck on "Reprocessing…", and surface failures to the user (not console).
  const handleReprocessAfterEdit = useCallback(async () => {
    const convId = convIdRef.current;
    setIsReprocessing(true);
    setReprocessFailed(false);
    try {
      const updated = await Promise.race([
        reprocessConversation(convId),
        new Promise<never>((_, reject) =>
          setTimeout(
            () => reject(new Error('Reprocess timed out')),
            REPROCESS_TIMEOUT_MS,
          ),
        ),
      ]);
      // Ignore the response if the user has since switched conversations.
      if (convIdRef.current === convId) {
        onConversationUpdate?.(updated);
        setTranscriptEdited(false);
        PostHogManager.track('Conversation Reprocessed After Edit', {
          conversation_id: convId,
        });
      }
    } catch (error) {
      console.error('Failed to reprocess conversation after edit:', error);
      if (convIdRef.current === convId) setReprocessFailed(true);
    } finally {
      if (convIdRef.current === convId) setIsReprocessing(false);
    }
  }, [onConversationUpdate]);

  // Handle title change - update conversation with new title
  const handleTitleChange = useCallback(
    (newTitle: string) => {
      if (conversation && onConversationUpdate) {
        const changes = { structured: { title: newTitle } };
        onConversationUpdate(mergeChanges(conversation, changes), changes);
      }
    },
    [conversation, onConversationUpdate],
  );

  // Handle delete
  const handleDelete = useCallback(() => {
    if (onDelete) {
      onDelete();
    } else if (onBack) {
      onBack();
    }
  }, [onDelete, onBack]);

  if (loading || !conversation) {
    return <DetailSkeleton />;
  }

  const { structured, transcript_segments, geolocation } = conversation;
  const duration = calculateDuration(conversation.started_at, conversation.finished_at);
  const actionItems = structured.action_items || [];
  const hasActionItems = actionItems.length > 0;
  const hasTranscript = transcript_segments && transcript_segments.length > 0;
  const summarySelection = selectConversationSummary(conversation);
  const showNoteChrome = isFirstPartyNoteSelection(
    summarySelection.kind,
    structured.sections,
  );
  const noteMeetingLabel = showNoteChrome
    ? meetingTypeLabel(structured.meeting_type)
    : null;

  // Build tabs array based on available content
  const tabs: Tab[] = [
    {
      id: 'summary',
      label: 'Summary',
      icon: <FileText className="h-4 w-4" />,
      disabled: summarySelection.kind === 'empty',
    },
    {
      id: 'actions',
      label: 'Actions',
      icon: <CheckSquare className="h-4 w-4" />,
      count: actionItems.length,
      disabled: !hasActionItems,
    },
    {
      id: 'transcript',
      label: 'Transcript',
      icon: <MessageSquare className="h-4 w-4" />,
      count: transcript_segments?.length || 0,
      disabled: !hasTranscript,
    },
  ];

  // Filter to only enabled tabs
  const enabledTabs = tabs.filter((tab) => !tab.disabled);
  const notice = transcriptNotice(conversation);
  const emptyNotice = enabledTabs.length === 0 ? notice?.body : undefined;

  // Ensure active tab is valid
  if (!enabledTabs.find((t) => t.id === activeTab)) {
    const firstEnabled = enabledTabs[0];
    if (firstEnabled && activeTab !== firstEnabled.id) {
      setActiveTab(firstEnabled.id);
    }
  }

  return (
    <div className="relative flex h-full flex-col overflow-hidden">
      {/* Header */}
      <div className="flex-shrink-0 border-b border-bg-tertiary p-4 lg:p-6">
        <div className="flex items-start gap-4">
          {/* Back button (mobile only) */}
          {onBack && (
            <button
              onClick={onBack}
              className="-ml-2 rounded-lg p-2 transition-colors hover:bg-bg-tertiary lg:hidden"
              aria-label="Back to list"
            >
              <ArrowLeft className="h-5 w-5 text-text-secondary" />
            </button>
          )}

          {/* Emoji */}
          <div className="flex h-14 w-14 flex-shrink-0 items-center justify-center rounded-2xl bg-bg-tertiary text-3xl">
            {structured.emoji || '💬'}
          </div>

          <div className="min-w-0 flex-1">
            {/* Editable Title */}
            <EditableTitle
              conversationId={conversationId}
              title={
                notice
                  ? conversationDisplayTitle(conversation)
                  : structured.title || 'Untitled Conversation'
              }
              displayTitle={conversationDisplayTitle(conversation)}
              onTitleChange={handleTitleChange}
              className="mb-2 line-clamp-2 font-display text-xl font-semibold text-text-primary"
            />

            {/* Meta info */}
            <div className="flex flex-wrap items-center gap-3 text-sm text-text-tertiary">
              {conversation.started_at && (
                <div className="flex items-center gap-1.5">
                  <Calendar className="h-4 w-4" />
                  <span>{formatDate(conversation.started_at)}</span>
                </div>
              )}
              {conversation.started_at && (
                <div className="flex items-center gap-1.5">
                  <Clock className="h-4 w-4" />
                  <span>{formatTime(new Date(conversation.started_at))}</span>
                </div>
              )}
              {duration > 0 && (
                <div className="flex items-center gap-1.5">
                  <MessageSquare className="h-4 w-4" />
                  <span>{formatDuration(duration)}</span>
                </div>
              )}
              {noteMeetingLabel && (
                <div className="flex items-center gap-1.5">
                  <span>{noteMeetingLabel}</span>
                </div>
              )}
              {conversation.starred && (
                <div className="flex items-center gap-1.5 text-warning">
                  <Star className="h-4 w-4 fill-current" />
                  <span>Starred</span>
                </div>
              )}
            </div>
            {showNoteChrome && (
              <NoteParticipants participants={structured.participants} />
            )}
          </div>

          {/* Actions Menu */}
          <ConversationActionsMenu
            conversation={conversation}
            people={people}
            onConversationUpdate={onConversationUpdate}
            onDelete={handleDelete}
          />
        </div>
      </div>

      {/* Screenshot banner — renders nothing (and this wrapper isn't mounted)
          when there's no approved banner frame, leaving the header above as
          the only header treatment. */}
      {screenFrames.frameSet?.banner && (
        <div className="flex-shrink-0 px-4 pt-4 lg:px-6 lg:pt-6">
          <ConversationScreenFrameBanner
            frame={screenFrames.frameSet.banner}
            title={conversationDisplayTitle(conversation) || 'Untitled Conversation'}
            dateLabel={
              conversation.started_at ? formatDate(conversation.started_at) : undefined
            }
            onClick={openScreenFrameLightboxForBanner}
          />
        </div>
      )}

      {/* Tabs */}
      {enabledTabs.length > 0 && (
        <div className="flex-shrink-0 border-b border-bg-tertiary px-4 py-3 lg:px-6">
          <div className="flex gap-1">
            {enabledTabs.map((tab) => (
              <button
                key={tab.id}
                onClick={() => setActiveTab(tab.id)}
                className={cn(
                  'flex items-center gap-2 rounded-lg px-3 py-2',
                  'text-sm font-medium transition-all duration-150',
                  activeTab === tab.id
                    ? 'bg-text-primary text-bg-primary'
                    : 'text-text-secondary hover:bg-bg-tertiary hover:text-text-primary',
                )}
              >
                {tab.icon}
                <span>{tab.label}</span>
                {tab.count !== undefined && tab.count > 0 && (
                  <span
                    className={cn(
                      'rounded-full px-1.5 py-0.5 text-xs',
                      activeTab === tab.id ? 'bg-white/20' : 'bg-bg-tertiary',
                    )}
                  >
                    {tab.count}
                  </span>
                )}
              </button>
            ))}
          </div>
        </div>
      )}

      {/* Tab content */}
      <div
        className={cn(
          'flex-1 overflow-y-auto p-4 lg:p-6',
          emptyNotice && 'flex flex-col',
        )}
      >
        {originals?.sourceKey === sourceKey && (
          <OriginalAudio
            key={conversationId}
            conversationId={conversationId}
            ids={originals.ids}
          />
        )}
        {emptyNotice && (
          <p className="flex flex-1 items-center justify-center text-center text-sm text-text-tertiary">
            {emptyNotice}
          </p>
        )}
        <AnimatePresence mode="wait">
          <motion.div
            key={activeTab}
            initial={{ opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -10 }}
            transition={{ duration: 0.15 }}
          >
            {activeTab === 'summary' && summarySelection.kind !== 'empty' && (
              <>
                <SummaryTab
                  onOpenSource={(id) => {
                    setActiveTab('transcript');
                    setSourceRequest((previous) => ({
                      id,
                      request: (previous?.request ?? 0) + 1,
                    }));
                  }}
                  overview={structured.overview || ''}
                  transcriptSegments={conversation.transcript_segments ?? []}
                  sections={structured.sections}
                  insights={structured.insights}
                  actionItems={actionItems}
                  category={structured.category}
                  conversationId={conversationId}
                  appResults={conversation.apps_results || []}
                  suggestedAppIds={conversation.suggested_summarization_apps || []}
                  onGenerateComplete={onConversationUpdate}
                  geolocation={geolocation}
                />
                <ConversationScreenFrameCarousel
                  frames={screenFrames.frameSet?.strip ?? []}
                  onFrameClick={openScreenFrameLightboxForStripIndex}
                  onRequestDeleteFrame={requestDeleteScreenFrame}
                  onRequestDeleteAll={requestDeleteAllScreenFrames}
                  deletingFrameId={deletingFrameId}
                  className="mt-6"
                />
              </>
            )}

            {activeTab === 'actions' && hasActionItems && (
              <ActionItemsTab
                items={actionItems}
                transcriptIDs={(transcript_segments ?? []).flatMap((segment) =>
                  segment.id ? [segment.id] : [],
                )}
              />
            )}

            {activeTab === 'transcript' && hasTranscript && (
              <div className="space-y-4">
                {fetchedAudioFiles.length > 0 && (
                  <AudioPlayer
                    ref={audioPlayerRef}
                    conversationId={conversationId}
                    audioFiles={fetchedAudioFiles}
                    onTimeUpdate={handleAudioTimeUpdate}
                    className="sticky top-0 z-10"
                  />
                )}
                {audioFailed && (
                  <LoadError
                    what="the recording"
                    onRetry={() => setAudioAttempt((n) => n + 1)}
                  />
                )}
                {/* Loading state while fetching signed URLs */}
                {audioAvailable && fetchedAudioFiles.length === 0 && (
                  <div className="flex items-center gap-3 rounded-xl border border-bg-quaternary/50 bg-bg-tertiary p-3 text-sm text-text-tertiary">
                    <div className="flex h-10 w-10 items-center justify-center rounded-full bg-text-primary/90">
                      <div className="h-5 w-5 animate-spin rounded-full border-2 border-white border-t-transparent" />
                    </div>
                    <span>Loading audio...</span>
                  </div>
                )}
                {/* Save-queue progress: edits persist one at a time (serialized) */}
                {isSavingSegments && (
                  <div className="flex items-center gap-3 rounded-xl border border-bg-quaternary/50 bg-bg-tertiary p-3 text-sm text-text-secondary">
                    <div className="h-4 w-4 flex-shrink-0 animate-spin rounded-full border-2 border-text-quaternary border-t-transparent" />
                    <span>
                      Saving edit {Math.min(saveBatch.done + 1, saveBatch.total)} of{' '}
                      {saveBatch.total}…
                    </span>
                  </div>
                )}
                {/* Failed-save banner (edits were reverted to their saved value) */}
                {!isSavingSegments && saveBatch.failed > 0 && (
                  <div className="flex items-center gap-2 rounded-xl border border-error/20 bg-error/10 p-3 text-sm text-error">
                    <span>
                      Couldn&apos;t save {saveBatch.failed} edit
                      {saveBatch.failed > 1 ? 's' : ''} — reverted to the saved text.
                      Please try again.
                    </span>
                  </div>
                )}
                {/* Reprocess failed/timed out — surface it and let the user retry */}
                {reprocessFailed && !isReprocessing && !conversation.discarded && (
                  <div className="flex items-center justify-between gap-3 rounded-xl border border-error/20 bg-error/10 p-3">
                    <span className="text-sm text-error">
                      Reprocessing failed — the summary and search may be out of date.
                    </span>
                    <button
                      onClick={handleReprocessAfterEdit}
                      className={cn(
                        'flex flex-shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium',
                        'bg-white text-bg-primary transition-colors hover:bg-white/90',
                      )}
                    >
                      <RefreshCw className="h-3.5 w-3.5" />
                      <span>Retry</span>
                    </button>
                  </div>
                )}
                {/* Nudge to refresh derived summary/search after edits (once saved) */}
                {transcriptEdited &&
                  !conversation.discarded &&
                  !isSavingSegments &&
                  saveBatch.failed === 0 &&
                  !reprocessFailed && (
                    <div className="flex items-center justify-between gap-3 rounded-xl border border-bg-quaternary/50 bg-bg-tertiary p-3">
                      <div className="flex items-center gap-2 text-sm text-text-secondary">
                        <Sparkles className="h-4 w-4 flex-shrink-0 text-text-secondary" />
                        <span>
                          Transcript edited. Reprocess to update the summary and search.
                        </span>
                      </div>
                      <button
                        onClick={handleReprocessAfterEdit}
                        disabled={isReprocessing}
                        className={cn(
                          'flex flex-shrink-0 items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium',
                          'bg-white text-bg-primary transition-colors hover:bg-white/90',
                          'disabled:opacity-60',
                        )}
                      >
                        <RefreshCw
                          className={cn('h-3.5 w-3.5', isReprocessing && 'animate-spin')}
                        />
                        <span>{isReprocessing ? 'Reprocessing…' : 'Reprocess'}</span>
                      </button>
                    </div>
                  )}
                <TranscriptView
                  sourceRequest={sourceRequest}
                  segments={transcript_segments}
                  userName={userName}
                  conversationId={conversationId}
                  people={people}
                  editable={true}
                  onSpeakerClick={handleSpeakerClick}
                  onSegmentTextChange={enqueueSegmentSave}
                  savingSegmentId={saveBatch.savingId}
                  editingDisabled={isReprocessing}
                  currentTime={currentPlaybackTime}
                  hasAudio={audioAvailable}
                  onSeekTo={handleSeekTo}
                />
              </div>
            )}
          </motion.div>
        </AnimatePresence>
      </div>

      {/* Speaker Tag Sheet - positioned at panel level for proper anchoring */}
      {selectedSegment && (
        <SpeakerTagSheet
          isOpen={showTagSheet}
          onClose={() => {
            setShowTagSheet(false);
            setSelectedSegment(null);
          }}
          conversationId={conversationId}
          segment={selectedSegment}
          allSegments={transcript_segments || []}
          onAssignComplete={handleSegmentsUpdate}
          onManagePeople={() => {
            setShowTagSheet(false);
            setShowManagePeople(true);
          }}
        />
      )}

      {/* Manage People Modal */}
      <ManagePeopleModal
        isOpen={showManagePeople}
        onClose={() => {
          setShowManagePeople(false);
          // Reopen tag sheet if we have a selected segment
          if (selectedSegment) {
            setShowTagSheet(true);
          }
        }}
      />

      {/* Screenshot lightbox — steps through the banner (if any) plus the
          strip as one ordered list; see `openScreenFrameLightboxForBanner`
          / `openScreenFrameLightboxForStripIndex` above. */}
      <ScreenFrameLightbox
        open={lightboxIndex !== null}
        frames={lightboxFrames}
        index={lightboxIndex ?? 0}
        onIndexChange={setLightboxIndex}
        onClose={closeScreenFrameLightbox}
        onRequestDeleteFrame={requestDeleteScreenFrame}
        deletingFrameId={deletingFrameId}
      />

      {/* Screenshot delete confirmation — shared by the carousel's hover-X
          and the lightbox's delete button. A modal confirm (rather than the
          inline two-step reveal used for conversation delete in
          ConversationActionsMenu) because the trigger is a ~24px hover
          affordance on a 128px-wide thumbnail with no room for inline
          "Delete this? [Cancel] [Delete]" text. */}
      <ConfirmDialog
        open={pendingFrameDelete !== null}
        onOpenChange={(open) => {
          if (!open) setPendingFrameDelete(null);
        }}
        title={
          pendingFrameDelete?.kind === 'all'
            ? 'Delete all screenshots?'
            : 'Delete screenshot?'
        }
        description={
          pendingFrameDelete?.kind === 'all'
            ? "This removes every screenshot from this conversation. This can't be undone."
            : "This screenshot will be permanently removed. This can't be undone."
        }
        confirmLabel="Delete"
        variant="danger"
        onConfirm={() => {
          void confirmPendingFrameDelete();
        }}
        isLoading={deletingAllFrames}
      />
    </div>
  );
}
